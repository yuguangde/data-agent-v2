"""The graph state.

Reducer notes:

* ``messages`` and ``step_messages`` use :func:`add_messages` so the LLM/stream
  layers can append (and the ``ToolNode`` can write tool results into the
  per-step buffer via ``messages_key="step_messages"``).
* ``step_results`` uses ``operator.add`` so each executed step accumulates.
* Everything else is single-writer "last value wins".
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages

from .schemas import Plan, StepResult


class AgentState(TypedDict, total=False):
    # user-facing conversation (final answer is appended here)
    messages: Annotated[list[AnyMessage], add_messages]

    task: str
    # Self-contained version of ``task`` produced by triage when the request is an
    # elliptical follow-up (e.g. "那总销量呢" → "哪个产品类别的总销量最高？").
    # Falls back to ``task`` when unset; the original ``task`` is kept for display.
    resolved_task: str
    active_skills: list[str]
    # "simple" answers directly (optionally with tools); "complex" plans first.
    mode: str
    plan: Plan
    current_step: int
    step_results: Annotated[list[StepResult], operator.add]

    # per-step ReAct buffer (reset between steps via RemoveMessage)
    step_messages: Annotated[list[AnyMessage], add_messages]
    tool_call_count: int

    iteration: int
    done: bool
    final_answer: str | None

    # Present only on a clarification turn that asked a finite-choice question:
    # ``{question, options, multi}``. Lets the client render an option picker and
    # lets a reload/reconnect recover it. Cleared (None) on every non-clarify turn.
    clarification: dict[str, Any] | None
