"""Checkpointer factory: the memory backend short-circuits without PostgreSQL."""

from __future__ import annotations

from contextlib import AsyncExitStack

from langgraph.checkpoint.memory import MemorySaver

from data_agent.checkpoint import build_checkpointer
from data_agent.config import Settings


async def test_memory_backend_returns_memory_saver():
    settings = Settings(_env_file=None, checkpoint_backend="memory")
    async with AsyncExitStack() as stack:
        checkpointer = await build_checkpointer(settings, stack)
    assert isinstance(checkpointer, MemorySaver)
