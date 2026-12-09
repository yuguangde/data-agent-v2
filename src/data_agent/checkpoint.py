"""LangGraph checkpointer factory.

Conversation checkpoints are persisted in MySQL — the same instance the skill
store uses — so threads survive restarts and can be served by any worker. The
async saver reads the running event loop at construction time, so it must be
built inside the lifespan coroutine; the caller passes an ``AsyncExitStack`` so
the underlying aiomysql connection is closed on shutdown. If MySQL is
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
    if settings.checkpoint_backend != "mysql":
        return _memory_saver()

    import aiomysql
    from langgraph.checkpoint.mysql.aio import AIOMySQLSaver

    try:
        conn = await aiomysql.connect(
            host=settings.mysql_host,
            port=settings.mysql_port,
            user=settings.mysql_user,
            password=settings.mysql_password,
            db=settings.mysql_database,
            charset="utf8mb4",
            autocommit=True,
            connect_timeout=5,
        )
        exit_stack.push_async_callback(conn.ensure_closed)
        # The tables are created with the database default (utf8mb4_general_ci),
        # but MySQL 8's utf8mb4 charset default is utf8mb4_0900_ai_ci. The saver
        # builds a JSON_TABLE declaring `CHARACTER SET utf8mb4` with no COLLATE,
        # so that column would otherwise be 0900_ai_ci and joining it against
        # checkpoint_blobs.channel (general_ci) raises "Illegal mix of
        # collations". Pin both the connection and the unqualified-utf8mb4
        # default to general_ci so every comparison agrees.
        async with conn.cursor() as cur:
            await cur.execute("SET NAMES utf8mb4 COLLATE utf8mb4_general_ci")
            await cur.execute("SET default_collation_for_utf8mb4 = utf8mb4_general_ci")
        saver = AIOMySQLSaver(conn=conn, serde=make_checkpoint_serde())
        await saver.setup()
    except Exception as exc:  # noqa: BLE001 - keep the agent usable
        logger.warning(
            "mysql checkpointer unavailable (%s); using in-memory checkpointer", exc
        )
        return _memory_saver()

    logger.info(
        "checkpointer: mysql host=%s db=%s", settings.mysql_host, settings.mysql_database
    )
    return saver


__all__ = ["build_checkpointer"]
