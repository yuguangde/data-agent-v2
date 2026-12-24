"""Redis-backed run supervision, exercised against fakeredis (no network)."""

from __future__ import annotations

import asyncio
import json
import types

import fakeredis
import fakeredis.aioredis
import pytest
from langchain_core.messages import AIMessage, HumanMessage

from data_agent import redis_run_manager as rrm
from data_agent.config import Settings
from data_agent.graph.schemas import SkillSelection
from data_agent.redis_run_manager import RedisRunManager


class FakeLLM:
    """Duck-types ``with_structured_output`` / ``bind_tools`` / ``ainvoke``."""

    def __init__(self, structured=None, chat=None):
        self.structured = dict(structured or {})
        self.chat = list(chat or [])
        self.idx = 0

    def with_structured_output(self, schema, **kwargs):
        value = self.structured[schema.__name__]

        async def run(prompt):
            return value

        class _R:
            async def ainvoke(self, *a, **k):
                return await run(*a)

        return _R()

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages):
        if self.idx < len(self.chat):
            msg = self.chat[self.idx]
            self.idx += 1
            return msg
        return AIMessage(content="(no more chat responses)")


class _GatedExecutor:
    """An executor whose reply blocks until ``gate`` is set (a slow run)."""

    def __init__(self, gate: asyncio.Event):
        self.gate = gate

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages):
        await self.gate.wait()
        return AIMessage(content="done")


@pytest.fixture
def redis_env(monkeypatch):
    """Managers wired to a shared in-memory FakeServer; PostgreSQL is stubbed out."""
    monkeypatch.setattr(rrm, "upsert_run", lambda *a, **k: None)
    monkeypatch.setattr(rrm, "get_run_row", lambda *a, **k: None)
    # Keep the blocking-read timeout short so tailing tests finish quickly.
    monkeypatch.setattr(rrm, "_BLOCK_MS", 100)

    settings = Settings(
        _env_file=None,
        run_backend="redis",
        redis_event_ttl_seconds=120,
        redis_status_ttl_seconds=120,
    )
    server = fakeredis.FakeServer()

    def manager(graph) -> RedisRunManager:
        client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
        return RedisRunManager(settings, graph, redis_client=client)

    return manager


def _simple_planner() -> FakeLLM:
    return FakeLLM(
        structured={"SkillSelection": SkillSelection(complexity="simple", reason="plain")}
    )


def _config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": 50}


async def test_redis_manager_completes_and_replays(build_test_graph, redis_env):
    graph, _ = build_test_graph(_simple_planner(), FakeLLM(chat=[AIMessage(content="hi")]))
    manager = redis_env(graph)

    await manager.start(
        "t-rr-1", {"task": "say hi", "messages": [HumanMessage("say hi")]}, _config("t-rr-1")
    )
    frames = [frame async for frame in manager.subscribe("t-rr-1")]

    assert await manager.status("t-rr-1") == "done"
    assert frames[0]["event"] == "run_started"
    assert frames[-1]["event"] == "end"
    assert json.loads(frames[-1]["data"])["answer"] == "hi"
    assert await manager.last_event_id("t-rr-1") != "0"


async def test_redis_manager_replays_from_offset(build_test_graph, redis_env):
    graph, _ = build_test_graph(_simple_planner(), FakeLLM(chat=[AIMessage(content="hi")]))
    manager = redis_env(graph)

    await manager.start(
        "t-rr-2", {"task": "say hi", "messages": [HumanMessage("say hi")]}, _config("t-rr-2")
    )
    full = [frame async for frame in manager.subscribe("t-rr-2")]
    midpoint = full[len(full) // 2]["id"]

    resumed = [
        frame async for frame in manager.subscribe("t-rr-2", last_event_id=midpoint)
    ]
    assert all(frame["id"] > midpoint for frame in resumed)
    assert resumed[-1]["event"] == "end"


async def test_redis_manager_survives_subscriber_disconnect(build_test_graph, redis_env):
    gate = asyncio.Event()
    graph, _ = build_test_graph(_simple_planner(), _GatedExecutor(gate))
    manager = redis_env(graph)

    await manager.start(
        "t-rr-3", {"task": "say hi", "messages": [HumanMessage("say hi")]}, _config("t-rr-3")
    )

    # Consume one event, then drop the subscriber — as a browser refresh would.
    sub = manager.subscribe("t-rr-3")
    first = await sub.__anext__()
    assert first["event"] == "run_started"
    await sub.aclose()

    # Still executing in the background; the dropped connection did not cancel it.
    assert await manager.running("t-rr-3")
    gate.set()
    rest = [frame async for frame in manager.subscribe("t-rr-3")]
    assert rest[-1]["event"] == "end"
    assert await manager.status("t-rr-3") == "done"


async def test_redis_manager_second_worker_can_attach(build_test_graph, redis_env):
    """A different manager (worker) replays a run another one is driving."""
    gate = asyncio.Event()
    graph, _ = build_test_graph(_simple_planner(), _GatedExecutor(gate))
    owner = redis_env(graph)
    watcher = redis_env(graph)

    await owner.start(
        "t-rr-4", {"task": "say hi", "messages": [HumanMessage("say hi")]}, _config("t-rr-4")
    )
    # The watcher sees liveness through the shared status hash, not a local task.
    assert await watcher.running("t-rr-4")

    gate.set()
    frames = [frame async for frame in watcher.subscribe("t-rr-4")]
    assert frames[0]["event"] == "run_started"
    assert frames[-1]["event"] == "end"
    assert await watcher.status("t-rr-4") == "done"


async def test_redis_manager_cancel_emits_terminal_end(build_test_graph, redis_env):
    gate = asyncio.Event()
    graph, _ = build_test_graph(_simple_planner(), _GatedExecutor(gate))
    manager = redis_env(graph)

    await manager.start(
        "t-rr-5", {"task": "say hi", "messages": [HumanMessage("say hi")]}, _config("t-rr-5")
    )
    sub = manager.subscribe("t-rr-5")
    assert (await sub.__anext__())["event"] == "run_started"

    assert await manager.cancel("t-rr-5") is True
    frames = [frame async for frame in manager.subscribe("t-rr-5")]

    assert await manager.status("t-rr-5") == "cancelled"
    ends = [f for f in frames if f["event"] == "end"]
    assert ends and json.loads(ends[-1]["data"]).get("cancelled") is True


async def test_redis_manager_cross_worker_cancel(build_test_graph, redis_env):
    """A manager with no local task cancels another worker's run via the flag."""
    gate = asyncio.Event()
    graph, _ = build_test_graph(_simple_planner(), _GatedExecutor(gate))
    owner = redis_env(graph)
    watcher = redis_env(graph)

    await owner.start(
        "t-rr-7", {"task": "say hi", "messages": [HumanMessage("say hi")]}, _config("t-rr-7")
    )
    sub = owner.subscribe("t-rr-7")
    assert (await sub.__anext__())["event"] == "run_started"
    await sub.aclose()

    # The watcher owns no task, so this only raises the Redis flag; the owner's
    # cancel-watcher must turn it into a real task.cancel() of the blocked run.
    assert await watcher.cancel("t-rr-7") is True
    frames = await asyncio.wait_for(_drain(owner.subscribe("t-rr-7")), timeout=5)

    assert await owner.status("t-rr-7") == "cancelled"
    ends = [f for f in frames if f["event"] == "end"]
    assert ends and json.loads(ends[-1]["data"]).get("cancelled") is True


async def _drain(agen):
    return [frame async for frame in agen]


async def test_redis_manager_status_falls_back_to_postgres(
    build_test_graph, redis_env, monkeypatch
):
    """When the Redis keys have expired, durable status comes from PostgreSQL."""
    row = types.SimpleNamespace(status="done", last_event_id="1700000000000-0")
    monkeypatch.setattr(rrm, "get_run_row", lambda *a, **k: row)

    graph, _ = build_test_graph(_simple_planner(), FakeLLM())
    manager = redis_env(graph)

    assert await manager.status("t-rr-6") == "done"
    assert await manager.last_event_id("t-rr-6") == "1700000000000-0"
    assert await manager.running("t-rr-6") is False
