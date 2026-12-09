"""Graph node implementations: triage / plan / execute / record / replan / finalize."""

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
from ..tools.tool_catalog import ANALYTICS, VISUALIZATION
from . import prompts
from .schemas import Plan, ReplanDecision, SkillSelection, Step, StepResult
from .state import AgentState

# Bound on the recent-conversation text injected into the simple/direct prompt.
_RECENT_HISTORY_CHARS = 1200


def _resolve_task(state: AgentState) -> str:
    """The self-contained task from triage, falling back to the raw request."""
    return state.get("resolved_task") or state.get("task", "")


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
    # On-demand visualization tools (e.g. AntV chart MCP) advertised in the
    # executor prompt so a chart request loads the right tool instead of
    # falling back to a table. Names only — the tools stay lazy.
    chart_tools_meta = [
        {"name": e.name, "description": e.description}
        for e in deps.tool_catalog.by_family(VISUALIZATION)
    ]
    # On-demand analysis operators (e.g. contribution / attribution) advertised
    # in the prompts so an attribution request loads the right tool on demand.
    analytics_tools_meta = [
        {"name": e.name, "description": e.description}
        for e in deps.tool_catalog.by_family(ANALYTICS)
    ]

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

    def _requested_skills(buffer: list) -> list[str]:
        """Skills the executor asked for via ``use_skill`` calls in this step.

        Derived from the per-step buffer so it resets automatically when
        ``record_step`` clears the buffer between steps.
        """
        names: list[str] = []
        for message in buffer:
            if not isinstance(message, AIMessage):
                continue
            for call in getattr(message, "tool_calls", None) or []:
                if call.get("name") == "use_skill":
                    name = (call.get("args") or {}).get("name")
                    if name and registry.has(name):
                        names.append(name)
        return list(dict.fromkeys(names))

    def _requested_tools(buffer: list) -> list[str]:
        """Tools the executor asked for via ``load_tools`` calls in this step.

        Derived from the per-step buffer so it resets automatically when
        ``record_step`` clears the buffer between steps.
        """
        names: list[str] = []
        for message in buffer:
            if not isinstance(message, AIMessage):
                continue
            for call in getattr(message, "tool_calls", None) or []:
                if call.get("name") != "load_tools":
                    continue
                raw = (call.get("args") or {}).get("names") or []
                if isinstance(raw, str):
                    raw = [raw]
                for name in raw:
                    if isinstance(name, str) and name in deps.tools_by_name:
                        names.append(name)
        return list(dict.fromkeys(names))

    # ---------------------------------------------------------------- triage
    async def triage(state: AgentState) -> dict[str, Any]:
        task = state.get("task", "")
        forced = state.get("active_skills") or []
        # Default to the safer path (plan) if routing fails.
        mode = "complex"
        clarify_question = ""
        clarify_options: list[str] = []
        clarify_multi = False
        # Triage resolves an elliptical follow-up into a self-contained task; fall
        # back to the raw request when it does not rewrite.
        resolved_task = task
        try:
            decision: SkillSelection = await _structured(
                deps.llm_planner,
                SkillSelection,
                prompts.triage_prompt(
                    task, prompts.summarize_history(state.get("messages") or [])
                ),
            )
            mode = decision.complexity
            rewritten = (getattr(decision, "rewritten_task", "") or "").strip()
            if rewritten:
                resolved_task = rewritten
            if decision.needs_clarification:
                clarify_question = (decision.clarifying_question or "").strip()
                clarify_options = [
                    opt.strip() for opt in (decision.clarifying_options or []) if opt.strip()
                ]
                clarify_multi = bool(decision.clarifying_multi)
        except Exception:  # noqa: BLE001 - triage is best-effort
            pass
        # Skills are no longer chosen here; the executor picks per step via use_skill.
        active = [s for s in dict.fromkeys(forced) if registry.has(s)]
        # Start every run with a clean per-step buffer regardless of how the
        # previous turn on this thread ended.
        buffer = state.get("step_messages") or []
        removals = [RemoveMessage(id=m.id) for m in buffer if getattr(m, "id", None)]

        if clarify_question:
            # An essential detail could not be inferred: ask the user and end the
            # turn (their reply re-enters on the same thread). The question is
            # written to ``messages`` so the next turn's context includes it.
            # A finite-choice clarification also carries an option picker.
            clarification = {
                "question": clarify_question,
                "options": clarify_options,
                "multi": clarify_multi,
            }
            emit_event({"event": "triage", "mode": "clarify"})
            emit_event({"event": "clarification", **clarification})
            emit_event({"event": "final", "answer": clarify_question})
            return {
                "active_skills": active,
                "resolved_task": resolved_task,
                "mode": "clarify",
                "plan": None,
                "current_step": 0,
                "iteration": 0,
                "done": True,
                "final_answer": clarify_question,
                "messages": [AIMessage(content=clarify_question)],
                "tool_call_count": 0,
                "step_messages": removals,
                "clarification": clarification,
            }

        if active:
            emit_event({"event": "skill_loaded", "skills": active})
        emit_event({"event": "triage", "mode": mode})
        result: dict[str, Any] = {
            "active_skills": active,
            "resolved_task": resolved_task,
            "mode": mode,
            "tool_call_count": 0,
            "step_messages": removals,
            # Clear any picker left over from a previous clarification turn.
            "clarification": None,
        }
        if mode == "simple":
            # No plan this turn — clear any plan left over from a previous turn.
            result.update(plan=None, current_step=0, iteration=0, done=False)
        return result

    # ------------------------------------------------------------------------ plan
    async def plan(state: AgentState) -> dict[str, Any]:
        task = _resolve_task(state)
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
        buffer = state.get("step_messages") or []
        chosen = _requested_skills(buffer)
        requested = [deps.tools_by_name[name] for name in _requested_tools(buffer)]
        active = state.get("active_skills") or []
        step_skills = [s for s in step.needs_skills if registry.has(s)]
        skill_names = list(dict.fromkeys([*active, *step_skills, *chosen]))

        tools = _dedupe_tools(
            [
                *deps.resident_tools,
                *requested,
                *registry.tools_for(active),
                *registry.tools_for(step_skills),
                *registry.tools_for(chosen),
            ]
        )
        bound = deps.llm_executor.bind_tools(tools) if tools else deps.llm_executor

        skill_ctx, _ = registry.render_active_skill_context(
            skill_names, settings.skill_context_max_chars
        )
        prior = prompts.summarize_results(state.get("step_results") or [])
        system = prompts.execute_system_prompt(
            skill_ctx,
            deps.schema,
            [t.name for t in tools],
            registry.catalog(),
            chart_tools_meta,
            analytics_tools=analytics_tools_meta,
        )
        human = prompts.execute_user_prompt(step, prior)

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

    # ----------------------------------------------------------------------- direct
    async def direct(state: AgentState) -> dict[str, Any]:
        """Answer a simple request directly, calling tools only if needed.

        Same ReAct mechanics as ``execute`` but with no plan/step bookkeeping: the
        model's final text *is* the answer (streamed as ``answer_token``).
        """
        task = _resolve_task(state)
        buffer = state.get("step_messages") or []
        chosen = _requested_skills(buffer)
        requested = [deps.tools_by_name[name] for name in _requested_tools(buffer)]
        active = state.get("active_skills") or []
        tools = _dedupe_tools(
            [
                *deps.resident_tools,
                *requested,
                *registry.tools_for(active),
                *registry.tools_for(chosen),
            ]
        )
        bound = deps.llm_executor.bind_tools(tools) if tools else deps.llm_executor

        skill_ctx, _ = registry.render_active_skill_context(
            [*active, *chosen], settings.skill_context_max_chars
        )
        # Safety net (simple path): a bounded recent-conversation block so an
        # elliptical follow-up the triage rewrite missed still has context.
        history = prompts.summarize_history(
            state.get("messages") or [], max_chars=_RECENT_HISTORY_CHARS
        )
        system = prompts.direct_system_prompt(
            skill_ctx,
            deps.schema,
            [t.name for t in tools],
            registry.catalog(),
            chart_tools_meta,
            history=history,
            analytics_tools=analytics_tools_meta,
        )

        messages = [SystemMessage(content=system), HumanMessage(content=task), *buffer]
        ai: AIMessage = await bound.ainvoke(messages)

        if getattr(ai, "tool_calls", None):
            emit_event(
                {
                    "event": "tool_call",
                    "step_id": 0,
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
                prompts.replan_prompt(_resolve_task(state), plan_obj, results, remaining),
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
                fallback_desc=_resolve_task(state) or "Answer the request",
                default_skills=state.get("active_skills") or [],
            )
            new_plan = Plan(rationale=plan_obj.rationale, steps=new_steps)
            # Let the client refresh its plan list so per-step completion marks
            # and the step count stay in sync with the extended plan.
            emit_event(
                {
                    "event": "plan",
                    "rationale": new_plan.rationale,
                    "steps": [s.model_dump() for s in new_plan.steps],
                }
            )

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
        # Simple tasks were answered inline by ``direct`` (tokens already streamed),
        # so here we just promote that message to the conversation and clean up.
        if state.get("mode") == "simple":
            buffer = state.get("step_messages") or []
            last_ai = next((m for m in reversed(buffer) if isinstance(m, AIMessage)), None)
            final = _as_text(last_ai.content).strip() if last_ai is not None else ""
            final = final or "(no answer produced)"
            emit_event({"event": "final", "answer": final})
            removals = [RemoveMessage(id=m.id) for m in buffer if getattr(m, "id", None)]
            message = last_ai if last_ai is not None else AIMessage(content=final)
            return {
                "final_answer": final,
                "done": True,
                "messages": [message],
                "step_messages": removals,
                "tool_call_count": 0,
            }

        # Reaching finalize means no further steps will execute: signal that the
        # plan's step execution is complete (before the answer streams).
        plan_obj = state.get("plan")
        emit_event(
            {
                "event": "plan_completed",
                "steps": len(state.get("step_results") or []),
                "planned": len(getattr(plan_obj, "steps", []) or []),
                "iterations": state.get("iteration", 0),
            }
        )
        # The final answer is always composed here (never by the replanner) so the
        # stream layer can forward the LLM tokens to the user's answer bubble.
        try:
            response = await deps.llm_executor.ainvoke(
                [
                    SystemMessage(content=prompts.FINALIZE_SYSTEM),
                    HumanMessage(
                        content=prompts.finalize_prompt(
                            _resolve_task(state), state.get("step_results") or []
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
        "triage": triage,
        "plan": plan,
        "execute": execute,
        "direct": direct,
        "record_step": record_step,
        "replan": replan,
        "finalize": finalize,
    }
