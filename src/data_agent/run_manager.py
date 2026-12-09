"""Supervise LangGraph runs independently of their SSE connections.

A run keeps executing in a background asyncio task even if the client that
started it disconnects (e.g. a browser refresh). Each run retains a
sequence-numbered event log so a reconnecting client can replay what it missed
and then continue from wherever execution is now.

This module holds the common manager interface (see :class:`RunManagerBase`)
plus an **in-process** implementation that assumes a single server worker. A
:class:`~data_agent.redis_run_manager.RedisRunManager` implements the same
interface on top of Redis Streams for multi-worker deployments; callers depend
only on the interface, so switching backends is a deployment concern.
"""

from __future__ import annotations

import asyncio
import logging
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from .config import Settings
from .streaming import sse_frame, translate_events

logger = logging.getLogger(__name__)

# Terminal runs are kept this long so a late reconnect can still replay them.
_TERMINAL_TTL_SECONDS = 600.0


class RunManagerBase(ABC):
    """Backend-agnostic supervision interface used by the API layer.

    Event ids are opaque strings: the in-process manager uses ``"<seq>"`` while
    the Redis manager uses Redis Stream ids (``"<ms>-<seq>"``). Clients echo the
    last id they saw back via ``Last-Event-ID`` and :meth:`subscribe` replays
    everything after it.
    """

    @abstractmethod
    async def start(
        self,
        thread_id: str,
        input_state: dict | None,
        config: dict,
        *,
        user_id: int | None = None,
    ) -> None:
        """Start a run (or resume with ``input_state=None``); idempotent."""

    @abstractmethod
    async def resume(
        self, thread_id: str, config: dict, *, user_id: int | None = None
    ) -> None:
        """Continue an interrupted run from its checkpoint."""

    @abstractmethod
    async def adopt_done(self, thread_id: str, summary: dict[str, Any]) -> None:
        """Record an already-finished run so a late client still gets ``end``."""

    @abstractmethod
    def subscribe(
        self, thread_id: str, last_event_id: str = "0"
    ) -> AsyncIterator[dict[str, str]]:
        """Replay events after ``last_event_id`` then tail live ones."""

    @abstractmethod
    async def status(self, thread_id: str) -> str | None:
        """Current/last run status, or ``None`` if this thread never ran."""

    @abstractmethod
    async def last_event_id(self, thread_id: str) -> str:
        """Id of the most recent emitted event (``"0"`` if never ran)."""

    @abstractmethod
    async def running(self, thread_id: str) -> bool:
        """Whether a run is currently executing for this thread."""

    @abstractmethod
    async def cancel(self, thread_id: str) -> bool:
        """Request cancellation; returns whether a live run was signalled."""

    @abstractmethod
    async def shutdown(self) -> None:
        """Cancel every live run owned by this process."""


@dataclass
class Run:
    """One supervised agent execution for a thread (in-process bookkeeping)."""

    thread_id: str
    status: str = "running"  # running | done | error | cancelled
    events: list[tuple[int, dict[str, str]]] = field(default_factory=list)
    seq: int = 0
    error: str | None = None
    started_at: float = field(default_factory=time.time)
    cond: asyncio.Condition = field(default_factory=asyncio.Condition)
    task: asyncio.Task | None = None

    @property
    def terminal(self) -> bool:
        return self.status != "running"


class RunManager(RunManagerBase):
    """In-process manager: owns detached tasks and their replayable logs."""

    def __init__(self, graph: Any) -> None:
        self._graph = graph
        self._runs: dict[str, Run] = {}

    # ---- introspection -----------------------------------------------------
    async def status(self, thread_id: str) -> str | None:
        run = self._runs.get(thread_id)
        return run.status if run else None

    async def last_event_id(self, thread_id: str) -> str:
        run = self._runs.get(thread_id)
        return str(run.seq) if run else "0"

    async def running(self, thread_id: str) -> bool:
        run = self._runs.get(thread_id)
        return run is not None and not run.terminal

    # ---- lifecycle ---------------------------------------------------------
    async def start(
        self,
        thread_id: str,
        input_state: dict | None,
        config: dict,
        *,
        user_id: int | None = None,
    ) -> None:
        """Start a run, or keep the one already in flight for this thread."""
        existing = self._runs.get(thread_id)
        if existing is not None and not existing.terminal:
            return
        self._prune()
        run = Run(thread_id=thread_id)
        self._runs[thread_id] = run
        run.task = asyncio.create_task(
            self._drive(run, input_state, config), name=f"agent-run:{thread_id}"
        )

    async def resume(
        self, thread_id: str, config: dict, *, user_id: int | None = None
    ) -> None:
        """Continue an interrupted run from its checkpoint (``None`` input)."""
        await self.start(thread_id, None, config, user_id=user_id)

    async def adopt_done(self, thread_id: str, summary: dict[str, Any]) -> None:
        """Replay a single ``end`` for an already-finished run.

        Lets a client that reconnects after completion receive the summary even
        though no live run is buffered.
        """
        run = Run(thread_id=thread_id, status="done")
        run.seq = 1
        run.events.append((1, sse_frame("1", "end", summary)))
        self._runs[thread_id] = run

    async def cancel(self, thread_id: str) -> bool:
        run = self._runs.get(thread_id)
        if run is None or run.task is None or run.task.done():
            return False
        run.task.cancel()
        return True

    async def shutdown(self) -> None:
        tasks = [r.task for r in self._runs.values() if r.task and not r.task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    # ---- internals ---------------------------------------------------------
    def _prune(self) -> None:
        now = time.time()
        stale = [
            tid
            for tid, run in self._runs.items()
            if run.terminal and now - run.started_at > _TERMINAL_TTL_SECONDS
        ]
        for tid in stale:
            self._runs.pop(tid, None)

    async def _append(self, run: Run, event: str, payload: dict[str, Any]) -> None:
        async with run.cond:
            run.seq += 1
            run.events.append((run.seq, sse_frame(str(run.seq), event, payload)))
            run.cond.notify_all()

    async def _drive(self, run: Run, input_state: dict | None, config: dict) -> None:
        try:
            async for event, payload in translate_events(
                self._graph, input_state, config
            ):
                await self._append(run, event, payload)
            run.status = "done"
        except asyncio.CancelledError:
            run.status = "cancelled"
            raise
        except Exception as exc:  # noqa: BLE001 - record, then end the run
            run.error = f"{type(exc).__name__}: {exc}"
            await self._append(run, "error", {"message": run.error})
            run.status = "error"
        finally:
            # Wake any subscribers so they observe the terminal state.
            async with run.cond:
                run.cond.notify_all()

    async def subscribe(
        self, thread_id: str, last_event_id: str = "0"
    ) -> AsyncIterator[dict[str, str]]:
        """Replay buffered frames (``seq > last_event_id``), then tail live ones."""
        run = self._runs.get(thread_id)
        if run is None:
            return
        try:
            last = int(last_event_id)
        except (TypeError, ValueError):
            last = 0
        cursor = 0
        while True:
            async with run.cond:
                while cursor < len(run.events) and run.events[cursor][0] <= last:
                    cursor += 1
                while cursor >= len(run.events) and not run.terminal:
                    await run.cond.wait()
                batch = run.events[cursor:]
                cursor += len(batch)
                done = run.terminal
            for _seq, frame in batch:
                yield frame
            if done and cursor >= len(run.events):
                return


async def build_run_manager(settings: Settings, graph: Any) -> RunManagerBase:
    """Pick a run manager based on ``RUN_BACKEND``.

    ``memory`` always uses the in-process manager. ``redis`` uses Redis and
    raises if it is unreachable. ``auto`` prefers Redis and silently falls back
    to the in-process manager when Redis is not available.
    """
    backend = (settings.run_backend or "auto").strip().lower()
    if backend == "memory":
        return RunManager(graph)

    try:
        from .redis_run_manager import RedisRunManager

        manager = RedisRunManager(settings, graph)
        await manager.ping()
        return manager
    except Exception as exc:  # noqa: BLE001 - connection/bootstrap failures
        if backend == "redis":
            raise
        logger.warning(
            "Redis run backend unavailable (%s); falling back to in-process "
            "manager (single worker only)",
            exc,
        )
        return RunManager(graph)
