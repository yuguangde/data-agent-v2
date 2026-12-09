"""Prompt templates for the plan/execute/replan/finalize nodes."""

from __future__ import annotations

from .schemas import Plan, Step, StepResult


def _message_text(content: object) -> str:
    """Flatten a message ``content`` (str or list of blocks) to text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and "text" in block:
                parts.append(str(block["text"]))
            elif isinstance(block, str):
                parts.append(block)
        return " ".join(parts)
    return str(content) if content is not None else ""


def _render_catalog(catalog: list[dict[str, str]] | None) -> str:
    """Render the cheap ``name: description`` skill catalog for a prompt."""
    if not catalog:
        return ""
    return "\n".join(f"- {c['name']}: {c['description']}" for c in catalog)


def _render_chart_guidance(chart_tools: list[dict[str, str]] | None) -> str:
    """A conditional instruction to render charts via the on-demand tools.

    Without this the model has only SQL/pandas in view and tends to answer a
    "draw a trend chart" request with a markdown table. The tools are lazy, so
    tell the model to discover one with ``search_tools`` then ``load_tools``.
    Kept short (no full tool list) to save prompt tokens; ``search_tools`` ranks
    the matching ``generate_*_chart`` tool.
    """
    if not chart_tools:
        return ""
    return (
        "Visualization: when — and only when — the user asks for a chart, plot, trend "
        "line or any visual (图表、趋势图、折线图、柱状图、饼图、可视化、画一张图), do NOT "
        "answer with just a table. First call `search_tools` with a chart keyword "
        "(e.g. 趋势图 / 折线图 / 柱状图 / 饼图 / chart), then `load_tools([...])` for the "
        "best-matching `generate_*_chart` tool, and on your next turn call it with the "
        "data. Include the returned URL in your answer as a markdown image: "
        "`![图表](URL)`."
    )


def _render_analytics_guidance(analytics_tools: list[dict[str, str]] | None) -> str:
    """A conditional instruction to run attribution via the lazy contribution tool.

    Without a hint the model rarely thinks to ``search_tools`` for attribution;
    it would just report the change. Point it at the on-demand operator so a
    "why did it change / who contributed" question loads it and uses it.
    """
    if not analytics_tools:
        return ""
    names = ", ".join(t["name"] for t in analytics_tools)
    return (
        "Attribution (归因分析): when the user asks why a metric changed, or which "
        "dimension/factor contributed most (归因、为什么变化、谁贡献最大、异动拆解), call "
        f"`search_tools` with a 归因/贡献度 keyword, `load_tools` for `{names}`, query the "
        "current and previous-period values with `run_sql`, then pass those values to the "
        "tool as JSON (additive/multiplicative: {label,cur,prev}; ratio: "
        "{label,curNum,prevNum,curDen,prevDen})."
    )


def summarize_history(messages: list, max_chars: int = 2000) -> str:
    """Render the prior conversation (excluding the current request) for triage."""
    if not messages:
        return ""
    # The last message is the current request, passed separately as ``task``.
    prior = messages[:-1]
    lines = []
    for message in prior:
        kind = getattr(message, "type", None)
        if kind == "human":
            role = "User"
        elif kind == "ai":
            role = "Assistant"
        else:
            continue
        text = _message_text(getattr(message, "content", "")).strip()
        if text:
            lines.append(f"{role}: {text}")
    history = "\n".join(lines)
    return history[-max_chars:] if len(history) > max_chars else history


def _render_recent_history(history: str) -> str:
    """A bounded recent-conversation block for the direct path.

    Injected only as a safety net so an elliptical follow-up the triage rewrite
    missed still has context. The current request is already self-contained.
    """
    if not history:
        return ""
    return (
        "Recent conversation (context only — the request you must answer is already "
        "self-contained; answer it directly and do not re-answer earlier questions):\n"
        + history
    )


def triage_prompt(task: str, history: str = "") -> str:
    parts = [
        "You are triaging a data-analysis request. Do three things:\n"
        "1. Judge the request's complexity. Use 'simple' when it can be answered "
        "directly — optionally with one or a few tool calls — with no multi-step "
        "reasoning. Use 'complex' when it needs several dependent steps or multi-part "
        "analysis that benefits from an explicit plan.\n"
        "2. Decide whether you must ask ONE clarifying question before acting. First try "
        "to infer any missing details (time range, metric definition, filters, Top-N, "
        "granularity, etc.) from the conversation history or a sensible default. Set "
        "needs_clarification=true ONLY when a missing detail is essential, cannot be "
        "inferred, and would materially change the result; then put a single concise "
        "question in clarifying_question. Otherwise leave it false and proceed. When the "
        "missing detail is a finite choice, also fill clarifying_options with 2-6 short, "
        "concrete options and set clarifying_multi (true if multiple choices are valid, "
        "false if exactly one); otherwise leave clarifying_options empty so the user can "
        "answer freely. Never invent options the request or context does not support.\n"
        "3. Rewrite the request into a fully self-contained task in rewritten_task. When "
        "the request is an elliptical follow-up that only makes sense with the "
        "conversation (references like 'that', 'then', 'what about X', or a bare metric "
        "with no subject), resolve it against the conversation so it can be understood "
        "with no history (e.g. '那总销量呢' after '哪个产品类别的总收入最高？' becomes "
        "'哪个产品类别的总销量最高？'). If it is already self-contained or there is no "
        "conversation history, return it unchanged. Never invent details.",
    ]
    if history:
        parts.append("Conversation so far:\n" + history)
    parts.append(f"User request:\n{task}")
    return "\n\n".join(parts)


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


def direct_system_prompt(
    skill_context: str,
    schema: str,
    tool_names: list[str],
    catalog: list[dict[str, str]] | None = None,
    chart_tools: list[dict[str, str]] | None = None,
    history: str = "",
    analytics_tools: list[dict[str, str]] | None = None,
) -> str:
    tools = ", ".join(tool_names) if tool_names else "(none)"
    parts = [
        "You are a data-analysis assistant answering the user's request directly. "
        "If you need data, call the available tools; otherwise just answer. Keep the "
        "reasoning internal and reply with a clear, concrete final answer — do not "
        "produce a plan or narrate step numbers.\n"
        f"Available tools: {tools}.",
    ]
    catalog_text = _render_catalog(catalog)
    if catalog_text:
        parts.append(
            "If you need a specialized capability, first call the `use_skill` tool with "
            "one of these skill names; that skill's tools become available on your next "
            "turn:\n" + catalog_text
        )
    parts.append(
        "More tools are available on demand. If the tools you already have are not "
        "enough, call `search_tools` to find candidates, then `load_tools([...])` to "
        "make them callable on your next turn. Prefer the tools you already have first."
    )
    chart_guidance = _render_chart_guidance(chart_tools)
    if chart_guidance:
        parts.append(chart_guidance)
    analytics_guidance = _render_analytics_guidance(analytics_tools)
    if analytics_guidance:
        parts.append(analytics_guidance)
    history_block = _render_recent_history(history)
    if history_block:
        parts.append(history_block)
    parts.append(f"Database schema:\n{schema}")
    if skill_context:
        parts.append("Skill instructions:\n" + skill_context)
    return "\n\n".join(parts)


def execute_system_prompt(
    skill_context: str,
    schema: str,
    tool_names: list[str],
    catalog: list[dict[str, str]] | None = None,
    chart_tools: list[dict[str, str]] | None = None,
    analytics_tools: list[dict[str, str]] | None = None,
) -> str:
    tools = ", ".join(tool_names) if tool_names else "(none)"
    parts = [
        "You are a careful data-analysis executor working on ONE step of a plan. "
        "Use the available tools to gather evidence, then answer the step concisely "
        "with the concrete result (numbers, tables, findings). When done, reply with "
        "plain text — do not call a tool again unless you still need data.\n"
        f"Available tools for this step: {tools}.",
    ]
    catalog_text = _render_catalog(catalog)
    if catalog_text:
        parts.append(
            "If this step needs a specialized capability, first call the `use_skill` "
            "tool with one of these skill names; that skill's tools become available on "
            "your next turn:\n" + catalog_text
        )
    parts.append(
        "More tools are available on demand. If the tools you already have are not "
        "enough, call `search_tools` to find candidates, then `load_tools([...])` to "
        "make them callable on your next turn. Prefer the tools you already have first."
    )
    chart_guidance = _render_chart_guidance(chart_tools)
    if chart_guidance:
        parts.append(chart_guidance)
    analytics_guidance = _render_analytics_guidance(analytics_tools)
    if analytics_guidance:
        parts.append(analytics_guidance)
    parts.append(f"Database schema:\n{schema}")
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
