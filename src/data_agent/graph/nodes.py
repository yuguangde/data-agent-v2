"""Graph node implementations: select_skills / plan / execute / record / replan / finalize."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import BaseTool

from ..deps import Deps
from ..events import emit_event
from . import prompts
from .schemas import Plan, ReplanDecision, SkillSelection, Step, StepResult
from .state import AgentState


def _as_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                parts.append(str(block.get("text", block)))
            else:
                parts.append(str(block))
        return " ".join(parts)
    return str(content) if content is not None else ""


def _dedupe_tools(tools: list[BaseTool]) -> list[BaseTool]:
    seen: set[str] = set()
    out: list[BaseTool] = []
    for tool in tools:
        if tool.name in seen:
            continue
        seen.add(tool.name)
        out.append(tool)
    return out


def build_nodes(deps: Deps) -> dict[str, Any]:
    settings = deps.settings
    registry = deps.registry

    async def _structured(llm: Any, schema: type, prompt: str, retries: int = 2) -> Any:
        last_exc: Exception | None = None
        for _ in range(retries):
            try:
                runnable = llm.with_structured_output(
                    schema,
                    method=settings.llm_structured_method,
                    strict=False,
                )
                return await runnable.ainvoke(prompt)
            except Exception as exc:  # noqa: BLE001 - retry then fall back
                last_exc = exc
        assert last_exc is not None
        raise last_exc

    def _sanitize_steps(
        steps: list[Step], fallback_desc: str, default_skills: list[str]
    ) -> list[Step]:
        cleaned: list[Step] = []
        for i, step in enumerate(steps[:12], start=1):
            desc = (step.description or "").strip() or f"Step {i}"
            needs = [s for s in step.needs_skills if registry.has(s)]
            cleaned.append(
                Step(
                    id=i,
                    description=desc,
                    needs_skills=needs,
                    expected_output=step.expected_output or "",
                )
            )
        if not cleaned:
            cleaned = [
                Step(
                    id=1,
                    description=fallback_desc,
                    needs_skills=list(default_skills),
                    expected_output="final answer",
                )
            ]
        return cleaned

    # ---------------------------------------------------------------- select_skills
    async def select_skills(state: AgentState) -> dict[str, Any]:
        task = state.get("task", "")
        forced = state.get("active_skills") or []
        catalog = registry.catalog()
        chosen: list[str] = []
        if catalog:
            try:
                decision: SkillSelection = await _structured(
                    deps.llm_planner, SkillSelection, prompts.select_skills_prompt(task, catalog)
                )
                chosen = decision.skills
            except Exception:  # noqa: BLE001 - selection is best-effort
                chosen = []
        active = [s for s in dict.fromkeys([*forced, *chosen]) if registry.has(s)]
        if active:
            emit_event({"event": "skill_loaded", "skills": active})
        return {"active_skills": active}

    # ------------------------------------------------------------------------ plan
    async def plan(state: AgentState) -> dict[str, Any]:
        task = state.get("task", "")
        active = state.get("active_skills") or []
        skill_ctx, _ = registry.render_active_skill_context(
            active, settings.skill_context_max_chars
        )
        try:
            plan_obj: Plan = await _structured(
                deps.llm_planner, Plan, prompts.plan_prompt(task, skill_ctx, deps.schema)
            )
        except Exception:  # noqa: BLE001 - fall back to a single broad step
            plan_obj = Plan(rationale="fallback", steps=[Step(id=1, description=task)])

        steps = _sanitize_steps(plan_obj.steps, task or "Answer the request", active)
        plan_obj = Plan(rationale=plan_obj.rationale or "", steps=steps)
        emit_event(
            {
                "event": "plan",
                "rationale": plan_obj.rationale,
                "steps": [s.model_dump() for s in plan_obj.steps],
            }
        )
        return {
            "plan": plan_obj,
            "current_step": 0,
            "iteration": 0,
            "done": False,
            "final_answer": None,
            "step_results": [],
            "step_messages": [],
            "tool_call_count": 0,
        }

    # --------------------------------------------------------------------- execute
    async def execute(state: AgentState) -> dict[str, Any]:
        plan_obj: Plan = state["plan"]
        idx = state.get("current_step", 0)
        if idx >= len(plan_obj.steps):
            return {}
        step = plan_obj.steps[idx]
        active = state.get("active_skills") or []
        step_skills = [s for s in step.needs_skills if registry.has(s)]
        skill_names = list(dict.fromkeys([*active, *step_skills]))

        tools = _dedupe_tools(
            [*deps.base_tools, *registry.tools_for(active), *registry.tools_for(step_skills)]
        )
        bound = deps.llm_executor.bind_tools(tools) if tools else deps.llm_executor

        skill_ctx, _ = registry.render_active_skill_context(
            skill_names, settings.skill_context_max_chars
        )
        prior = prompts.summarize_results(state.get("step_results") or [])
        system = prompts.execute_system_prompt(skill_ctx, deps.schema, [t.name for t in tools])
        human = prompts.execute_user_prompt(step, prior)

        buffer = state.get("step_messages") or []
        if not buffer:
            emit_event(
                {
                    "event": "step_started",
                    "step_id": step.id,
                    "description": step.description,
                }
            )
        messages = [SystemMessage(content=system), HumanMessage(content=human), *buffer]
        ai: AIMessage = await bound.ainvoke(messages)

        if getattr(ai, "tool_calls", None):
            emit_event(
                {
                    "event": "tool_call",
                    "step_id": step.id,
                    "calls": [
                        {
                            "id": tc.get("id"),
                            "name": tc["name"],
                            "args": tc.get("args", {}),
                        }
                        for tc in ai.tool_calls
                    ],
                }
            )
        return {
            "step_messages": [ai],
            "tool_call_count": state.get("tool_call_count", 0) + 1,
        }

    # ----------------------------------------------------------------- record_step
    async def record_step(state: AgentState) -> dict[str, Any]:
        plan_obj: Plan = state["plan"]
        idx = state.get("current_step", 0)
        if idx >= len(plan_obj.steps):
            return {"current_step": idx}
        step = plan_obj.steps[idx]
        buffer = state.get("step_messages") or []

        last_ai = next((m for m in reversed(buffer) if isinstance(m, AIMessage)), None)
        output = _as_text(last_ai.content).strip() if last_ai is not None else ""
        tools_used = sorted(
            {m.name for m in buffer if isinstance(m, ToolMessage) and getattr(m, "name", None)}
        )
        ok = bool(output) and not output.lower().startswith("error:")

        result = StepResult(
            step_id=step.id,
            description=step.description,
            output=output[:4000],
            ok=ok,
            tools_used=tools_used,
        )
        emit_event(
            {
                "event": "step_done",
                "step_id": step.id,
                "ok": ok,
                "tools_used": tools_used,
                "output": output[:600],
            }
        )
        removals = [RemoveMessage(id=m.id) for m in buffer if getattr(m, "id", None)]
        return {
            "step_results": [result],
            "current_step": idx + 1,
            "step_messages": removals,
            "tool_call_count": 0,
        }

    # ----------------------------------------------------------------------- replan
    async def replan(state: AgentState) -> dict[str, Any]:
        plan_obj: Plan = state["plan"]
        results = state.get("step_results") or []
        idx = state.get("current_step", 0)
        iteration = state.get("iteration", 0) + 1
        remaining = plan_obj.steps[idx:]

        try:
            decision: ReplanDecision = await _structured(
                deps.llm_planner,
                ReplanDecision,
                prompts.replan_prompt(state.get("task", ""), plan_obj, results, remaining),
            )
        except Exception:  # noqa: BLE001
            decision = ReplanDecision(action="finish", reason="replanner call failed")

        done = False
        new_plan = plan_obj

        if decision.action == "finish":
            done = True
        elif decision.updated_steps:
            done_steps = plan_obj.steps[:idx]
            new_steps = _sanitize_steps(
                [*done_steps, *decision.updated_steps],
                fallback_desc=state.get("task", "Answer the request"),
                default_skills=state.get("active_skills") or [],
            )
            new_plan = Plan(rationale=plan_obj.rationale, steps=new_steps)

        if idx >= len(new_plan.steps):
            done = True
        if iteration >= settings.max_iterations:
            done = True

        return {
            "plan": new_plan,
            "iteration": iteration,
            "done": done,
        }

    # --------------------------------------------------------------------- finalize
    async def finalize(state: AgentState) -> dict[str, Any]:
        # The final answer is always composed here (never by the replanner) so the
        # stream layer can forward the LLM tokens to the user's answer bubble.
        try:
            response = await deps.llm_executor.ainvoke(
                [
                    SystemMessage(content=prompts.FINALIZE_SYSTEM),
                    HumanMessage(
                        content=prompts.finalize_prompt(
                            state.get("task", ""), state.get("step_results") or []
                        )
                    ),
                ]
            )
            final = _as_text(getattr(response, "content", response))
            # Reuse the streamed message object: rebuilding it would make the
            # ``messages`` stream re-emit the whole answer and duplicate tokens.
            message = response
        except Exception as exc:  # noqa: BLE001
            final = f"I could not complete the task: {exc}"
            message = AIMessage(content=final)
        final = (final or "").strip() or "(no answer produced)"
        emit_event({"event": "final", "answer": final})
        return {"final_answer": final, "done": True, "messages": [message]}

    return {
        "select_skills": select_skills,
        "plan": plan,
        "execute": execute,
        "record_step": record_step,
        "replan": replan,
        "finalize": finalize,
    }
