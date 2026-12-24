"""Redis-backed run supervision for multi-worker deployments.

The agent run still executes inside one worker process (a LangGraph run cannot
be migrated mid-flight), but everything a *reconnecting client* needs is kept
outside the process:

* **Events** — each emitted SSE frame is appended to a Redis Stream
  (``run:events:<thread>``). Any worker can replay from a client's last id and
  then tail live events with ``XREAD BLOCK``.
* **Liveness** — a status hash (``run:status:<thread>``) carries the current
  status and last event id. While running, a heartbeat refreshes its TTL; if the
  worker dies the key simply expires, so a stale "running" never sticks.
* **Ownership** — a short-lived lock (``run:lock:<thread>``) with ``SET NX``
  ensures only one worker actually executes a given run.
* **Cancellation** — a flag (``run:cancel:<thread>``) lets any worker request a
  stop; the owning worker notices it between events.
* **Durability** — the :class:`~data_agent.platform.db.AgentRun` PostgreSQL table keeps
  the terminal status queryable even after the Redis keys expire.

The reader-facing contract is identical to the in-process :class:`RunManager`,
so the API layer is backend-agnostic.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import redis.asyncio as aioredis

from .config import Settings
from .platform.db import get_run_row, upsert_run
from .run_manager import RunManagerBase
from .streaming import translate_events

# Events that unblock a tailing subscriber and end the run.
_TERMINAL_EVENTS = {"end", "error"}
# How long a blocking XREAD waits before re-checking liveness.
_BLOCK_MS = 15_000


def _events_key(thread_id: str) -> str:
    return f"run:events:{thread_id}"


def _status_key(thread_id: str) -> str:
    return f"run:status:{thread_id}"


def _lock_key(thread_id: str) -> str:
    return f"run:lock:{thread_id}"


def _cancel_key(thread_id: str) -> str:
    return f"run:cancel:{thread_id}"


class RedisRunManager(RunManagerBase):
    """Supervises runs with Redis Streams + a PostgreSQL status row."""

    def __init__(
        self, settings: Settings, graph: Any, *, redis_client: Any | None = None
    ) -> None:
        self._settings = settings
        self._graph = graph
        self._worker_id = uuid.uuid4().hex[:12]
        self._event_ttl = settings.redis_event_ttl_seconds
        self._status_ttl = settings.redis_status_ttl_seconds
        # ``redis_client`` lets tests inject a fakeredis instance. When absent we
        # open a real connection from the configured URL.
        self._redis = redis_client or aioredis.from_url(
            settings.redis_url, decode_responses=True
        )
        # Tasks driven by *this* process: thread_id -> drive task.
        self._active: dict[str, asyncio.Task] = {}
        self._heartbeats: dict[str, asyncio.Task] = {}
        # Per-run pollers that turn a cross-worker cancel flag into a local
        # task.cancel() (which can interrupt a run blocked inside a node).
        self._cancellers: dict[str, asyncio.Task] = {}

    async def ping(self) -> None:
        """Verify the Redis connection (used by the factory before committing)."""
        await self._redis.ping()

    # ---- introspection -----------------------------------------------------
    async def status(self, thread_id: str) -> str | None:
        status = await self._redis.hget(_status_key(thread_id), "status")
        if status is not None:
            return status
        row = await asyncio.to_thread(get_run_row, self._settings, thread_id)
        return row.status if row is not None else None

    async def last_event_id(self, thread_id: str) -> str:
        last = await self._redis.hget(_status_key(thread_id), "last_event_id")
        if last is not None:
            return last
        row = await asyncio.to_thread(get_run_row, self._settings, thread_id)
        return row.last_event_id if row is not None else "0"

    async def running(self, thread_id: str) -> bool:
        # Liveness is purely the (TTL-bound) status hash: a dead worker's key
        # expires and stops reporting "running".
        return await self._redis.hget(_status_key(thread_id), "status") == "running"

    # ---- lifecycle ---------------------------------------------------------
    async def start(
        self,
        thread_id: str,
        input_state: dict | None,
        config: dict,
        *,
        user_id: int | None = None,
    ) -> None:
        """Start a *fresh* run (prior stream is cleared). Idempotent per thread."""
        await self._launch(
            thread_id, input_state, config, user_id=user_id, fresh=True
        )

    async def resume(
        self, thread_id: str, config: dict, *, user_id: int | None = None
    ) -> None:
        """Continue an interrupted run, keeping its already-emitted events."""
        await self._launch(thread_id, None, config, user_id=user_id, fresh=False)

    async def adopt_done(self, thread_id: str, summary: dict[str, Any]) -> None:
        """Make an already-finished run replayable for a late reconnecting client."""
        stream = _events_key(thread_id)
        if not await self._redis.exists(stream):
            # Nothing buffered (expired / never streamed); synthesise one end.
            await self._emit(thread_id, "end", summary)
        last = await self._redis.hget(_status_key(thread_id), "last_event_id") or "0"
        await self._mark_terminal(thread_id, "done", last, None)
        await self._persist(thread_id, None, "done", last, None)

    async def cancel(self, thread_id: str) -> bool:
        task = self._active.get(thread_id)
        # Flag lets a run owned by another worker stop at its next event.
        await self._redis.set(
            _cancel_key(thread_id), "1", ex=self._status_ttl
        )
        if task is not None and not task.done():
            task.cancel()
            return True
        return await self.running(thread_id)

    async def shutdown(self) -> None:
        tasks = [t for t in self._active.values() if not t.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for hb in self._heartbeats.values():
            hb.cancel()
        for watcher in self._cancellers.values():
            watcher.cancel()
        aux = list(self._heartbeats.values()) + list(self._cancellers.values())
        if aux:
            await asyncio.gather(*aux, return_exceptions=True)
        await self._redis.aclose()

    # ---- internals ---------------------------------------------------------
    async def _launch(
        self,
        thread_id: str,
        input_state: dict | None,
        config: dict,
        *,
        user_id: int | None,
        fresh: bool,
    ) -> None:
        if thread_id in self._active:
            return
        if await self.running(thread_id):
            return  # a run is already live (this worker or another)
        claimed = await self._redis.set(
            _lock_key(thread_id), self._worker_id, nx=True, ex=self._status_ttl
        )
        if not claimed:
            return  # another worker won the race; the client will attach instead
        if fresh:
            await self._redis.delete(_events_key(thread_id))
        await self._redis.delete(_cancel_key(thread_id))
        start_id = "0" if fresh else (
            await self._redis.hget(_status_key(thread_id), "last_event_id") or "0"
        )
        await self._redis.hset(
            _status_key(thread_id),
            mapping={
                "status": "running",
                "last_event_id": start_id,
                "user_id": "" if user_id is None else str(user_id),
                "worker_id": self._worker_id,
                "error": "",
            },
        )
        await self._redis.expire(_status_key(thread_id), self._status_ttl)
        await self._persist(thread_id, user_id, "running", start_id, None)

        self._heartbeats[thread_id] = asyncio.create_task(
            self._heartbeat(thread_id), name=f"agent-heartbeat:{thread_id}"
        )
        drive = asyncio.create_task(
            self._drive(thread_id, input_state, config, user_id),
            name=f"agent-run:{thread_id}",
        )
        self._active[thread_id] = drive
        self._cancellers[thread_id] = asyncio.create_task(
            self._watch_cancel(thread_id, drive), name=f"agent-cancel:{thread_id}"
        )

    async def _watch_cancel(self, thread_id: str, drive: asyncio.Task) -> None:
        """Cancel ``drive`` as soon as another worker raises the cancel flag.

        Needed because the in-loop check only fires between events; a run blocked
        inside a node emits nothing, so only a real task cancellation can stop it.
        """
        try:
            while not drive.done():
                if await self._cancelled(thread_id):
                    drive.cancel()
                    return
                await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            return

    async def _heartbeat(self, thread_id: str) -> None:
        interval = max(1.0, self._status_ttl / 3)
        while True:
            await asyncio.sleep(interval)
            try:
                await self._redis.expire(_status_key(thread_id), self._status_ttl)
                await self._redis.expire(_lock_key(thread_id), self._status_ttl)
            except Exception:  # noqa: BLE001 - heartbeat is best-effort
                return

    async def _emit(self, thread_id: str, event: str, payload: dict[str, Any]) -> str:
        stream = _events_key(thread_id)
        entry_id = await self._redis.xadd(
            stream,
            {"event": event, "data": json.dumps(payload, default=str)},
        )
        await self._redis.expire(stream, self._event_ttl)
        await self._redis.hset(_status_key(thread_id), "last_event_id", entry_id)
        return entry_id

    async def _cancelled(self, thread_id: str) -> bool:
        return bool(await self._redis.exists(_cancel_key(thread_id)))

    async def _drive(
        self,
        thread_id: str,
        input_state: dict | None,
        config: dict,
        user_id: int | None,
    ) -> None:
        status = "done"
        error: str | None = None
        try:
            async for event, payload in translate_events(
                self._graph, input_state, config
            ):
                if await self._cancelled(thread_id):
                    raise asyncio.CancelledError
                await self._emit(thread_id, event, payload)
                if event == "error":
                    status = "error"
                    error = payload.get("message")
        except asyncio.CancelledError:
            status = "cancelled"
            try:
                await self._emit(thread_id, "end", {"cancelled": True})
            except Exception:  # noqa: BLE001 - best-effort terminal frame
                pass
        except Exception as exc:  # noqa: BLE001 - surface as a terminal error
            status = "error"
            error = f"{type(exc).__name__}: {exc}"
            try:
                await self._emit(thread_id, "error", {"message": error})
            except Exception:  # noqa: BLE001
                pass
        finally:
            await self._finish(thread_id, user_id, status, error)

    async def _finish(
        self,
        thread_id: str,
        user_id: int | None,
        status: str,
        error: str | None,
    ) -> None:
        hb = self._heartbeats.pop(thread_id, None)
        if hb is not None:
            hb.cancel()
        watcher = self._cancellers.pop(thread_id, None)
        if watcher is not None:
            watcher.cancel()
        self._active.pop(thread_id, None)
        last = "0"
        try:
            last = await self._redis.hget(_status_key(thread_id), "last_event_id") or "0"
            await self._mark_terminal(thread_id, status, last, error)
            # Lock/flag removal is what lets the next message start immediately.
            await self._redis.delete(_lock_key(thread_id))
            await self._redis.delete(_cancel_key(thread_id))
        except Exception:  # noqa: BLE001 - Redis may be gone during shutdown
            pass
        await self._persist(thread_id, user_id, status, last, error)

    async def _mark_terminal(
        self, thread_id: str, status: str, last_event_id: str, error: str | None
    ) -> None:
        await self._redis.hset(
            _status_key(thread_id),
            mapping={
                "status": status,
                "last_event_id": last_event_id,
                "error": "" if error is None else error,
            },
        )
        # Keep the terminal status around long enough to answer reconnects.
        await self._redis.expire(_status_key(thread_id), self._event_ttl)

    async def _persist(
        self,
        thread_id: str,
        user_id: int | None,
        status: str,
        last_event_id: str,
        error: str | None,
    ) -> None:
        try:
            await asyncio.to_thread(
                upsert_run,
                self._settings,
                thread_id=thread_id,
                user_id=user_id,
                status=status,
                last_event_id=last_event_id,
                error=error,
                worker_id=self._worker_id,
            )
        except Exception:  # noqa: BLE001 - durable status is best-effort here
            pass

    async def subscribe(
        self, thread_id: str, last_event_id: str = "0"
    ) -> AsyncIterator[dict[str, str]]:
        """Replay events after ``last_event_id`` from the stream, then tail live."""
        stream = _events_key(thread_id)
        cursor = last_event_id or "0"
        while True:
            batch = await self._redis.xread({stream: cursor}, count=256, block=_BLOCK_MS)
            if batch:
                for _name, entries in batch:
                    for entry_id, fields in entries:
                        cursor = entry_id
                        event = fields.get("event", "message")
                        data = fields.get("data", "{}")
                        yield {"id": entry_id, "event": event, "data": data}
                        if event in _TERMINAL_EVENTS:
                            return
                continue
            # Timed out with no new data: either idle-but-alive, or finished.
            if not await self.running(thread_id):
                # Drain anything that landed as the status flipped, then stop.
                tail = await self._redis.xread({stream: cursor}, count=256)
                if not tail:
                    return
