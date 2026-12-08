"""Optional Langfuse tracing for agent runs.

Everything here is a no-op unless ``LANGFUSE_ENABLED`` is true and keys are
configured, so the agent behaves identically when tracing is off. When
enabled, each run gets a fresh ``CallbackHandler`` (one trace per request) plus
metadata that Langfuse surfaces as session / user / trace name.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .config import Settings

logger = logging.getLogger(__name__)


class AgentTracing:
    """Holds the optional Langfuse client and builds per-run tracing config."""

    def __init__(self, *, enabled: bool, public_key: str | None = None) -> None:
        self.enabled = enabled
        self._public_key = public_key
        self._client: Any | None = None

    @classmethod
    def from_settings(cls, settings: Settings) -> AgentTracing:
        """Create the tracer from settings. Never raises; degrades to disabled."""
        if not settings.langfuse_enabled:
            return cls(enabled=False)
        if not settings.langfuse_public_key or not settings.langfuse_secret_key:
            logger.warning(
                "LANGFUSE_ENABLED is set but public/secret key is missing; tracing disabled."
            )
            return cls(enabled=False)
        try:
            from langfuse import Langfuse

            # Instantiating registers a process-wide singleton keyed by public
            # key; CallbackHandler() later resolves it via get_client().
            client = Langfuse(
                public_key=settings.langfuse_public_key,
                secret_key=settings.langfuse_secret_key,
                host=settings.langfuse_host,
            )
        except Exception as exc:  # noqa: BLE001 - observability must not break app startup
            logger.warning("Langfuse init failed; tracing disabled: %s", exc)
            return cls(enabled=False)

        logger.info("Langfuse tracing enabled: host=%s", settings.langfuse_host)
        tracer = cls(enabled=True, public_key=settings.langfuse_public_key)
        tracer._client = client
        return tracer

    def config_for(
        self,
        *,
        thread_id: str,
        user_id: str | None = None,
        trace_name: str = "data-agent run",
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Return keys to merge into a LangGraph run config (callbacks+metadata).

        Returns an empty dict when tracing is disabled or the handler cannot be
        built, so callers can ``config.update(...)`` unconditionally.
        """
        if not self.enabled:
            return {}
        try:
            from langfuse.langchain import CallbackHandler

            handler = CallbackHandler(public_key=self._public_key or None)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Langfuse callback init failed: %s", exc)
            return {}

        metadata: dict[str, Any] = {
            "langfuse_session_id": thread_id,
            "langfuse_trace_name": trace_name,
        }
        if user_id:
            metadata["langfuse_user_id"] = user_id
        if tags:
            metadata["langfuse_tags"] = tags
        return {"callbacks": [handler], "metadata": metadata}

    def shutdown(self) -> None:
        """Flush pending spans and stop the exporter thread."""
        if self._client is None:
            return
        try:
            self._client.flush()
            self._client.shutdown()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Langfuse shutdown failed: %s", exc)


__all__ = ["AgentTracing"]
