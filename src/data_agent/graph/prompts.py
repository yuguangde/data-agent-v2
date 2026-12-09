"""Prompt templates for the plan/execute/replan/finalize nodes."""

from __future__ import annotations

from .schemas import Plan, Step, StepResult


def select_skills_prompt(task: str, catalog: list[dict[str, str]]) -> str:
    lines = [f"- {c['name']}: {c['description']}" for c in catalog]
    catalog_text = "\n".join(lines) if lines else "(no skills available)"
    return (
        "You are routing a data-analysis request. Do two things:\n"
        "1. Select optional capability packs (skills) that are clearly useful; return "
        "an empty list when none apply. Use the exact skill names from the catalog.\n"
        "2. Judge the request's complexity. Use 'simple' when it can be answered "
        "directly — optionally with one or a few tool calls — with no multi-step "
        "reasoning. Use 'complex' when it needs several dependent steps or multi-part "
        "analysis that benefits from an explicit plan.\n\n"
        f"Available skills:\n{catalog_text}\n\n"
        f"User request:\n{task}"
    )


def plan_prompt(task: str, skill_context: str, schema: str) -> str:
    parts = [
        "You are a data-analysis planner. Break the user's request into a short, "
        "ordered plan of concrete steps (1-12). Each step should be independently "
        "executable with the available tools (read-only SQL over SQLite, and pandas "
        "over loaded CSVs). Do not include trivial narration steps.",
        f"Database schema:\n{schema}",
    ]
    if skill_context:
        parts.append("Active skill instructions:\n" + skill_context)
    parts.append(f"User request:\n{task}")
    return "\n\n".join(parts)


def direct_system_prompt(skill_context: str, schema: str, tool_names: list[str]) -> str:
    tools = ", ".join(tool_names) if tool_names else "(none)"
    parts = [
        "You are a data-analysis assistant answering the user's request directly. "
        "If you need data, call the available tools; otherwise just answer. Keep the "
        "reasoning internal and reply with a clear, concrete final answer — do not "
        "produce a plan or narrate step numbers.\n"
        f"Available tools: {tools}.",
        f"Database schema:\n{schema}",
    ]
    if skill_context:
        parts.append("Skill instructions:\n" + skill_context)
    return "\n\n".join(parts)


def execute_system_prompt(skill_context: str, schema: str, tool_names: list[str]) -> str:
    tools = ", ".join(tool_names) if tool_names else "(none)"
    parts = [
        "You are a careful data-analysis executor working on ONE step of a plan. "
        "Use the available tools to gather evidence, then answer the step concisely "
        "with the concrete result (numbers, tables, findings). When done, reply with "
        "plain text — do not call a tool again unless you still need data.\n"
        f"Available tools for this step: {tools}.",
        f"Database schema:\n{schema}",
    ]
    if skill_context:
        parts.append("Skill instructions:\n" + skill_context)
    return "\n\n".join(parts)


def execute_user_prompt(step: Step, prior: str) -> str:
    parts = [f"Current step {step.id}: {step.description}"]
    if step.expected_output:
        parts.append(f"Expected output: {step.expected_output}")
    if prior:
        parts.append("Results of previous steps:\n" + prior)
    return "\n\n".join(parts)


def summarize_results(results: list[StepResult], max_chars: int = 3000) -> str:
    if not results:
        return ""
    lines = [f"[step {r.step_id}] {r.description}\n{r.output}" for r in results]
    text = "\n\n".join(lines)
    return text[:max_chars]


def replan_prompt(task: str, plan: Plan, results: list[StepResult], remaining: list[Step]) -> str:
    done = summarize_results(results)
    remaining_text = (
        "\n".join(f"- ({s.id}) {s.description}" for s in remaining) or "(none remaining)"
    )
    return (
        "You are the replanner of a data-analysis agent. Review the original task, "
        "the plan, and what has been executed so far. Decide whether to continue "
        "with more steps or finish. Only ask for more steps when the task is not yet "
        "answered; when it is answered, set action to 'finish'. Do not write the "
        "final answer yourself — it is composed separately from the executed results.\n\n"
        f"Original task:\n{task}\n\n"
        f"Remaining planned steps:\n{remaining_text}\n\n"
        f"Executed so far:\n{done or '(nothing yet)'}"
    )


def finalize_prompt(task: str, results: list[StepResult]) -> str:
    return (
        "Write a clear, complete final answer to the user's request using the "
        "executed step results. Be concrete; include key numbers/findings.\n\n"
        f"Original request:\n{task}\n\n"
        f"Executed results:\n{summarize_results(results, max_chars=6000) or '(none)'}"
    )


FINALIZE_SYSTEM = (
    "You are a data-analysis assistant. Summarize the findings into a direct answer "
    "for the user. Do not mention internal plans or step numbers."
)
