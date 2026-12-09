"""Conditional-edge routing decisions for the plan/execute loop."""

from __future__ import annotations

from langchain_core.messages import AIMessage
from langgraph.graph import END

from .state import AgentState


def route_after_select(state: AgentState) -> str:
    """Return ``END`` to ask a clarifying question, ``"direct"`` for simple requests,
    else ``"plan"`` for multi-step ones."""
    if state.get("mode") == "clarify":
        return END
    return "direct" if state.get("mode") == "simple" else "plan"


def route_after_direct(state: AgentState, *, max_tool_calls: int) -> str:
    """Keep the ReAct loop going while the direct answer still wants tools."""
    messages = state.get("step_messages") or []
    last = messages[-1] if messages else None
    has_calls = isinstance(last, AIMessage) and bool(last.tool_calls)
    if has_calls and state.get("tool_call_count", 0) < max_tool_calls:
        return "tools"
    return "finalize"


def route_after_tools(state: AgentState) -> str:
    """Return to whichever ReAct loop invoked the shared tool node."""
    return "direct" if state.get("mode") == "simple" else "execute"


def route_after_execute(state: AgentState, *, max_tool_calls: int) -> str:
    """Return ``"tools"`` to keep the ReAct loop going, else ``"record"``.

    Guards against runaway tool use: once a step has made ``max_tool_calls``
    LLM turns we force the step to be recorded even if the model still wants to
    call tools.
    """
    messages = state.get("step_messages") or []
    last = messages[-1] if messages else None
    has_calls = isinstance(last, AIMessage) and bool(last.tool_calls)
    if has_calls and state.get("tool_call_count", 0) < max_tool_calls:
        return "tools"
    return "record"


def route_after_replan(state: AgentState, *, max_iterations: int) -> str:
    """Return ``"finalize"`` when done or the iteration cap is hit, else ``"execute"``."""
    if state.get("done"):
        return "finalize"
    if state.get("iteration", 0) >= max_iterations:
        return "finalize"
    return "execute"
