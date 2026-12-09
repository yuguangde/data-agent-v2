"""Translate a LangGraph ``astream`` run into SSE-friendly event dicts."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from pydantic import BaseModel


def _chunk_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for block in content:
            if isinstance(block, dict):
                if "text" in block:
                    out.append(str(block["text"]))
            elif isinstance(block, str):
                out.append(block)
        return "".join(out)
    return ""


def sse_frame(seq: int | str, event: str, payload: dict[str, Any]) -> dict[str, str]:
    """A single SSE frame carrying a monotonic ``id`` for reconnect/resume."""
    return {"event": event, "data": json.dumps(payload, default=str), "id": str(seq)}


def dump(value: Any) -> Any:
    """Serialize pydantic models (recursively-ish) for JSON responses."""
    if isinstance(value, BaseModel):
        return value.model_dump()
    if isinstance(value, list):
        return [dump(v) for v in value]
    if isinstance(value, dict):
        return {k: dump(v) for k, v in value.items()}
    return value


def conversation_messages(values: dict[str, Any]) -> list[dict[str, str]]:
    """Reconstruct the user/assistant transcript from checkpoint state.

    Only the top-level ``messages`` channel is used (final answers), so the
    per-step reasoning buffer never leaks into the rendered conversation.
    """
    out: list[dict[str, str]] = []
    for message in values.get("messages") or []:
        kind = getattr(message, "type", None)
        if kind == "human":
            role = "user"
        elif kind == "ai":
            role = "assistant"
        else:
            continue
        out.append({"role": role, "content": _chunk_text(getattr(message, "content", ""))})
    return out


def state_summary(values: dict[str, Any]) -> dict[str, Any]:
    plan = values.get("plan")
    steps = values.get("step_results") or []
    return {
        "task": values.get("task"),
        "answer": values.get("final_answer"),
        "plan": dump(plan),
        "steps": dump(steps),
        "active_skills": values.get("active_skills") or [],
        "iterations": values.get("iteration", 0),
        "done": bool(values.get("done")),
        "clarification": values.get("clarification"),
    }


async def translate_events(
    graph, input_state: dict | None, config: dict
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """Yield ``(event, payload)`` pairs for one agent run.

    Structured events come from ``custom`` stream writes emitted inside nodes;
    assistant tokens come from the ``messages`` stream: ``execute`` reasoning is
    tagged ``token`` (process panel), while ``direct`` and ``finalize`` output are
    tagged ``answer_token`` (the streamed final answer). The terminal ``end``
    event carries the run summary. Passing ``input_state=None`` resumes an
    interrupted run from its checkpoint.
    """
    yield "run_started", {"thread_id": config.get("configurable", {}).get("thread_id")}
    try:
        async for mode, chunk in graph.astream(
            input_state,
            config=config,
            stream_mode=["messages", "updates", "custom"],
        ):
            if mode == "messages":
                message_chunk, metadata = chunk
                node = metadata.get("langgraph_node")
                if node == "execute":
                    # Per-step reasoning → shown in the process panel.
                    if getattr(message_chunk, "tool_call_chunks", None):
                        continue
                    if getattr(message_chunk, "tool_calls", None):
                        continue
                    text = _chunk_text(getattr(message_chunk, "content", ""))
                    if text:
                        yield "token", {"text": text}
                elif node == "direct":
                    # A simple request's own reply → streamed into the answer.
                    if getattr(message_chunk, "tool_call_chunks", None):
                        continue
                    text = _chunk_text(getattr(message_chunk, "content", ""))
                    if text:
                        yield "answer_token", {"text": text}
                elif node == "finalize":
                    # The final answer → streamed into the assistant message.
                    text = _chunk_text(getattr(message_chunk, "content", ""))
                    if text:
                        yield "answer_token", {"text": text}
            elif mode == "custom":
                if isinstance(chunk, dict) and "event" in chunk:
                    yield chunk["event"], chunk
            # "updates" intentionally ignored: structured events come from custom.
    except Exception as exc:  # noqa: BLE001 - surface as an SSE error event
        yield "error", {"message": f"{type(exc).__name__}: {exc}"}
        return

    try:
        snapshot = await graph.aget_state(config)
        summary = state_summary(snapshot.values if snapshot else {})
    except Exception as exc:  # noqa: BLE001
        summary = {"error": str(exc)}
    yield "end", summary
