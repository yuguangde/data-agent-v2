"""Best-effort emission of LangGraph ``custom`` stream events.

``get_stream_writer()`` only has a sink when a stream with ``stream_mode``
including ``"custom"`` is active. Outside that context (e.g. a plain
``ainvoke``) calling the writer raises or is a no-op depending on version, so we
guard defensively.
"""

from __future__ import annotations

from typing import Any


def emit_event(payload: dict[str, Any]) -> None:
    try:
        from langgraph.config import get_stream_writer

        get_stream_writer()(payload)
    except Exception:  # noqa: BLE001 - never let telemetry break the run
        pass
