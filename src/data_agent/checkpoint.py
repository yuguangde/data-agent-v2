"""LangGraph checkpointer factory.

Conversation checkpoints are persisted in PostgreSQL — the same instance the
skill store uses — so threads survive restarts and can be served by any worker.
The async saver reads the running event loop at construction time, so it must be
built inside the lifespan coroutine; the caller passes an ``AsyncExitStack`` so
the underlying psycopg connection pool is closed on shutdown. If PostgreSQL is
unreachable we degrade to an in-memory saver rather than failing to start.
"""

from __future__ import annotations

import logging
from contextlib import AsyncExitStack
from typing import Any

from .config import Settings
from .deps import make_checkpoint_serde

logger = logging.getLogger(__name__)


def _memory_saver() -> Any:
    from langgraph.checkpoint.memory import MemorySaver

    return MemorySaver(serde=make_checkpoint_serde())


async def build_checkpointer(settings: Settings, exit_stack: AsyncExitStack) -> Any:
    """Return the configured checkpointer, falling back to memory on failure."""
    if settings.checkpoint_backend != "postgres":
        return _memory_saver()

    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg.conninfo import make_conninfo

    try:
        conninfo = make_conninfo(
            host=settings.postgres_host,
            port=settings.postgres_port,
            user=settings.postgres_user,
            password=settings.postgres_password,
            dbname=settings.postgres_database,
        )
        # The context manager yields a ready saver (it manages autocommit /
        # prepare_threshold internally) and closes the pool on exit. Pass the
        # app serde so our Pydantic state models still round-trip through msgpack.
        cm = AsyncPostgresSaver.from_conn_string(
            conninfo, serde=make_checkpoint_serde()
        )
        saver = await exit_stack.enter_async_context(cm)
        await saver.setup()
    except Exception as exc:  # noqa: BLE001 - keep the agent usable
        logger.warning(
            "postgres checkpointer unavailable (%s); using in-memory checkpointer", exc
        )
        return _memory_saver()

    logger.info(
        "checkpointer: postgres host=%s db=%s",
        settings.postgres_host,
        settings.postgres_database,
    )
    return saver


__all__ = ["build_checkpointer"]
