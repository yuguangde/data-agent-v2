"""End-to-end graph routing with fake LLMs (no network)."""

from __future__ import annotations

import asyncio
import json

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool

from data_agent.graph.schemas import Plan, ReplanDecision, SkillSelection, Step
from data_agent.run_manager import RunManager


@tool("generate_bar_chart", description="Generate a bar chart from categorical data.")
def _fake_bar_chart(data: list[dict]) -> str:
    """Render a bar chart and return its image URL."""
    return "https://example.test/bar.png"


# Real chart tools get per-type Chinese synonyms attached at discovery; mirror it.
_fake_bar_chart.metadata = {"search_keywords": "柱状图 条形图 直方图 图表 趋势图 bar chart"}


class FakeRunnable:
    def __init__(self, fn):
        self.fn = fn

    async def ainvoke(self, *args, **kwargs):
        import inspect

        result = self.fn(*args, **kwargs)
        if inspect.isawaitable(result):
            result = await result
        return result


class FakeLLM:
    """Duck-types ``with_structured_output`` / ``bind_tools`` / ``ainvoke``."""

    def __init__(self, structured=None, chat=None):
        self.structured = dict(structured or {})
        self.chat = list(chat or [])
        self.chat_idx = 0
        self.bound_tools = None
        self.seen_messages: list = []

    def with_structured_output(self, schema, **kwargs):
        key = schema.__name__
        value = self.structured.get(key)

        async def run(prompt):
            if isinstance(value, list):
                if not value:
                    raise RuntimeError(f"structured queue exhausted for {key}")
                return value.pop(0)
            if callable(value):
                return value(prompt)
            if value is None:
                raise RuntimeError(f"no structured response configured for {key}")
            return value

        return FakeRunnable(run)

    def bind_tools(self, tools):
        self.bound_tools = tools
        return self

    async def ainvoke(self, messages):
        self.seen_messages.append(messages)
        if self.chat_idx < len(self.chat):
            msg = self.chat[self.chat_idx]
            self.chat_idx += 1
            return msg
        return AIMessage(content="(no more chat responses)")


def _run(graph, task="summarize data"):
    return graph.ainvoke(
        {"task": task, "messages": [HumanMessage(content=task)]},
        config={"configurable": {"thread_id": "t-test"}, "recursion_limit": 50},
    )


async def test_simple_task_answers_without_plan(build_test_graph):
    planner = FakeLLM(
        structured={
            "SkillSelection": SkillSelection(skills=[], complexity="simple", reason="trivial"),
        }
    )
    # A single direct reply is the answer; finalize must NOT call the model again.
    executor = FakeLLM(chat=[AIMessage(content="Paris")])
    graph, deps = build_test_graph(planner, executor)

    values = await _run(graph, task="What is the capital of France?")

    assert values["final_answer"] == "Paris"
    assert values["done"] is True
    assert values.get("plan") is None
    assert not values.get("step_results")
    assert values["mode"] == "simple"


async def test_simple_task_can_call_tools(build_test_graph):
    planner = FakeLLM(
        structured={
            "SkillSelection": SkillSelection(skills=[], complexity="simple", reason="one lookup"),
        }
    )
    executor = FakeLLM(
        chat=[
            AIMessage(
                content="",
                tool_calls=[{"name": "list_tables", "args": {}, "id": "call_1"}],
            ),
            AIMessage(content="There are orders and products."),
        ]
    )
    graph, deps = build_test_graph(planner, executor)

    values = await _run(graph, task="which tables exist?")

    assert values["final_answer"] == "There are orders and products."
    assert values["done"] is True
    assert values.get("plan") is None
    assert not values.get("step_results")


async def test_single_step_finishes(build_test_graph):
    planner = FakeLLM(
        structured={
            "SkillSelection": SkillSelection(reason="sql needed"),
            "Plan": Plan(
                rationale="one step",
                steps=[Step(id=1, description="compute the answer", expected_output="number")],
            ),
            "ReplanDecision": ReplanDecision(action="finish", reason="done"),
        }
    )
    # first reply feeds the execute step; the second feeds the streaming finalize.
    executor = FakeLLM(chat=[AIMessage(content="42"), AIMessage(content="42")])
    graph, deps = build_test_graph(planner, executor)

    values = await _run(graph)

    assert values["final_answer"] == "42"
    assert values["done"] is True
    # Skills are no longer chosen at triage; the executor picks per step.
    assert values["active_skills"] == []
    assert len(values["step_results"]) == 1
    assert values["iteration"] == 1
    # A non-clarify turn clears any picker left over from a previous turn.
    assert values.get("clarification") is None


async def test_replan_continue_adds_a_step(build_test_graph):
    planner = FakeLLM(
        structured={
            "SkillSelection": SkillSelection(skills=[], reason="none"),
            "Plan": Plan(
                rationale="two steps",
                steps=[Step(id=1, description="first step", expected_output="a")],
            ),
            "ReplanDecision": [
                ReplanDecision(
                    action="continue",
                    updated_steps=[Step(id=2, description="second step")],
                ),
                ReplanDecision(action="finish", reason="complete"),
            ],
        }
    )
    # two execute replies, then the finalize reply.
    executor = FakeLLM(
        chat=[AIMessage(content="a"), AIMessage(content="b"), AIMessage(content="done")]
    )
    graph, deps = build_test_graph(planner, executor)

    values = await _run(graph)

    assert values["final_answer"] == "done"
    assert len(values["step_results"]) == 2
    assert values["iteration"] == 2


async def test_max_iterations_guard(build_test_graph):
    def always_continue(_prompt):
        return ReplanDecision(action="continue", reason="keep going")

    planner = FakeLLM(
        structured={
            "SkillSelection": SkillSelection(skills=[], reason="none"),
            "Plan": Plan(
                rationale="many steps",
                steps=[
                    Step(id=1, description="one"),
                    Step(id=2, description="two"),
                    Step(id=3, description="three"),
                ],
            ),
            "ReplanDecision": always_continue,
        }
    )
    executor = FakeLLM(chat=[AIMessage(content=f"ok{i}") for i in range(10)])
    graph, deps = build_test_graph(planner, executor, max_iterations=1)

    values = await _run(graph)

    # The iteration guard forces finalization even though steps remain.
    assert values["done"] is True
    assert values["iteration"] == 1
    assert len(values["step_results"]) == 1


async def test_step_skill_activation_binds_tools(build_test_graph):
    planner = FakeLLM(
        structured={
            "SkillSelection": SkillSelection(skills=[], reason="none"),
            "Plan": Plan(
                rationale="pandas step",
                steps=[
                    Step(
                        id=1,
                        description="load and profile",
                        needs_skills=["pandas-profiling"],
                    )
                ],
            ),
            "ReplanDecision": ReplanDecision(action="finish", reason="done"),
        }
    )
    executor = FakeLLM(chat=[AIMessage(content="profiled"), AIMessage(content="profiled")])
    graph, deps = build_test_graph(planner, executor)

    await _run(graph, task="profile the CSV")

    bound_names = {t.name for t in executor.bound_tools} if executor.bound_tools else set()
    assert "profile_frame" in bound_names
    assert "run_pandas" in bound_names


async def test_step_use_skill_activates_tools(build_test_graph):
    planner = FakeLLM(
        structured={
            "SkillSelection": SkillSelection(reason="none"),
            "Plan": Plan(
                rationale="profile",
                steps=[Step(id=1, description="profile the frame", expected_output="profile")],
            ),
            "ReplanDecision": ReplanDecision(action="finish", reason="done"),
        }
    )
    executor = FakeLLM(
        chat=[
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "use_skill", "args": {"name": "pandas-profiling"}, "id": "call_1"}
                ],
            ),
            AIMessage(content="profiled"),
            AIMessage(content="profiled"),
        ]
    )
    graph, deps = build_test_graph(planner, executor)

    values = await _run(graph, task="profile the uploaded frame")

    # After use_skill, the next execute turn re-binds that skill's bundled tools.
    bound_names = {t.name for t in executor.bound_tools} if executor.bound_tools else set()
    assert "profile_frame" in bound_names
    assert "run_pandas" in bound_names
    assert values["done"] is True
    assert values["final_answer"] == "profiled"


def test_tool_catalog_search_and_load(build_test_graph):
    graph, deps = build_test_graph(FakeLLM(), FakeLLM())

    found = deps.tools_by_name["search_tools"].invoke({"query": "profile a dataframe"})
    assert "profile_frame" in found

    loaded = deps.tools_by_name["load_tools"].invoke({"names": ["profile_frame", "no_such_tool"]})
    assert "profile_frame" in loaded
    assert "no_such_tool" in loaded  # unknown names are reported, not fatal


async def test_load_tools_binds_on_next_turn(build_test_graph):
    planner = FakeLLM(
        structured={"SkillSelection": SkillSelection(complexity="simple", reason="profiling")}
    )
    executor = FakeLLM(
        chat=[
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "search_tools", "args": {"query": "profile dataframe"}, "id": "c1"}
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "load_tools", "args": {"names": ["profile_frame"]}, "id": "c2"}
                ],
            ),
            AIMessage(content="profiled"),
        ]
    )
    graph, deps = build_test_graph(planner, executor)

    values = await _run(graph, task="profile my dataframe")

    bound_names = {t.name for t in executor.bound_tools} if executor.bound_tools else set()
    # The lazy tool was discovered via search_tools, loaded, and bound on the next turn.
    assert "profile_frame" in bound_names
    assert "search_tools" in bound_names
    assert "load_tools" in bound_names
    assert values["final_answer"] == "profiled"
    assert values["mode"] == "simple"


async def test_lazy_tools_not_bound_by_default(build_test_graph):
    planner = FakeLLM(
        structured={"SkillSelection": SkillSelection(complexity="simple", reason="plain")}
    )
    executor = FakeLLM(chat=[AIMessage(content="ok")])
    graph, deps = build_test_graph(planner, executor)

    await _run(graph, task="say hi")

    bound_names = {t.name for t in executor.bound_tools} if executor.bound_tools else set()
    assert "search_tools" in bound_names
    assert "load_tools" in bound_names
    assert "profile_frame" not in bound_names


def test_chart_tools_registered_as_lazy(build_test_graph):
    graph, deps = build_test_graph(FakeLLM(), FakeLLM(), extra_lazy_tools=[_fake_bar_chart])

    # Chart tools are lazy: searchable + executable, but never bound by default.
    resident = {t.name for t in deps.resident_tools}
    assert "generate_bar_chart" not in resident
    assert "generate_bar_chart" in deps.tools_by_name
    assert deps.tool_catalog.has("generate_bar_chart")
    assert "visualization" in deps.tool_catalog.families()

    found = deps.tools_by_name["search_tools"].invoke({"query": "bar chart"})
    assert "generate_bar_chart" in found
    # Chinese queries must also surface chart tools (CJK tokenisation + keywords).
    found_cn = deps.tools_by_name["search_tools"].invoke({"query": "按日绘制趋势图"})
    assert "generate_bar_chart" in found_cn
    loaded = deps.tools_by_name["load_tools"].invoke({"names": ["generate_bar_chart"]})
    assert "generate_bar_chart" in loaded


async def test_direct_prompt_advertises_chart_tools(build_test_graph):
    planner = FakeLLM(
        structured={"SkillSelection": SkillSelection(complexity="simple", reason="chart")}
    )
    executor = FakeLLM(chat=[AIMessage(content="ok")])
    graph, deps = build_test_graph(planner, executor, extra_lazy_tools=[_fake_bar_chart])

    await _run(graph, task="按日绘制成趋势图")

    system = executor.seen_messages[0][0]
    assert system.type == "system"
    # The chart capability reaches the model up front via search_tools → load_tools
    # (no full tool list is embedded, to save prompt tokens).
    assert "search_tools" in system.content
    assert "load_tools" in system.content
    assert "趋势图" in system.content


async def test_load_chart_tool_binds_next_turn(build_test_graph):
    planner = FakeLLM(
        structured={"SkillSelection": SkillSelection(complexity="simple", reason="chart")}
    )
    executor = FakeLLM(
        chat=[
            AIMessage(
                content="",
                tool_calls=[{"name": "search_tools", "args": {"query": "bar chart"}, "id": "c1"}],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "load_tools",
                        "args": {"names": ["generate_bar_chart"]},
                        "id": "c2",
                    }
                ],
            ),
            AIMessage(content="Here is your chart: https://example.test/bar.png"),
        ]
    )
    graph, deps = build_test_graph(planner, executor, extra_lazy_tools=[_fake_bar_chart])

    values = await _run(graph, task="make a bar chart of revenue by region")

    bound_names = {t.name for t in executor.bound_tools} if executor.bound_tools else set()
    # The chart tool was discovered via search_tools, loaded, and bound next turn.
    assert "generate_bar_chart" in bound_names
    assert values["final_answer"].startswith("Here is your chart")
    assert values["mode"] == "simple"


async def test_discover_chart_tools_disabled():
    from data_agent.config import Settings
    from data_agent.tools.mcp_tools import discover_chart_tools

    settings = Settings(_env_file=None, chart_mcp_enabled=False)
    assert await discover_chart_tools(settings) == []


async def test_clarification_asks_and_ends_turn(build_test_graph):
    question = "Which time range should I use for revenue?"
    planner = FakeLLM(
        structured={
            "SkillSelection": SkillSelection(
                skills=["sql-analysis"],
                complexity="complex",
                needs_clarification=True,
                clarifying_question=question,
                reason="missing time range",
            ),
        }
    )
    # The executor must never run on a clarification turn.
    executor = FakeLLM(chat=[AIMessage(content="should not be called")])
    graph, deps = build_test_graph(planner, executor)

    values = await _run(graph, task="what was revenue?")

    assert values["mode"] == "clarify"
    assert values["done"] is True
    assert values["final_answer"] == question
    assert values.get("plan") is None
    assert not values.get("step_results")
    assert executor.chat_idx == 0
    # The question is persisted to the conversation so the next turn sees it.
    assert values["messages"][-1].content == question
    assert values["messages"][-1].type == "ai"


async def test_clarification_with_options(build_test_graph):
    question = "Which time range should I use for revenue?"
    # Options are stripped and blanks dropped before being exposed to the client.
    raw_options = ["过去7天", "  过去30天 ", ""]
    planner = FakeLLM(
        structured={
            "SkillSelection": SkillSelection(
                complexity="complex",
                needs_clarification=True,
                clarifying_question=question,
                clarifying_options=raw_options,
                clarifying_multi=False,
                reason="missing time range",
            ),
        }
    )
    executor = FakeLLM(chat=[AIMessage(content="should not be called")])
    graph, deps = build_test_graph(planner, executor)

    values = await _run(graph, task="what was revenue?")

    assert values["clarification"] == {
        "question": question,
        "options": ["过去7天", "过去30天"],
        "multi": False,
    }
    assert values["mode"] == "clarify"
    assert values["done"] is True
    assert executor.chat_idx == 0


async def test_skill_selection_prompt_includes_history(build_test_graph):
    def selection(prompt: str) -> SkillSelection:
        # Prior turns are handed to the triage LLM so it can infer, not re-ask.
        assert "use the last 30 days" in prompt
        return SkillSelection(skills=[], complexity="simple", reason="inferred from history")

    planner = FakeLLM(structured={"SkillSelection": selection})
    executor = FakeLLM(chat=[AIMessage(content="ok")])
    graph, deps = build_test_graph(planner, executor)

    values = await graph.ainvoke(
        {
            "task": "now show revenue",
            "messages": [
                HumanMessage(content="please use the last 30 days"),
                AIMessage(content="understood"),
                HumanMessage(content="now show revenue"),
            ],
        },
        config={"configurable": {"thread_id": "t-history"}, "recursion_limit": 50},
    )

    assert values["final_answer"] == "ok"
    assert values["mode"] == "simple"


async def test_followup_rewritten_into_standalone_task(build_test_graph):
    planner = FakeLLM(
        structured={
            "SkillSelection": SkillSelection(
                complexity="simple",
                reason="elliptical follow-up",
                rewritten_task="哪个产品类别的总销量最高？",
            )
        }
    )
    executor = FakeLLM(chat=[AIMessage(content="Clothing 78 件，最高")])
    graph, deps = build_test_graph(planner, executor)

    values = await graph.ainvoke(
        {
            "task": "那总销量呢",
            "messages": [
                HumanMessage(content="哪个产品类别的总收入最高？"),
                AIMessage(content="Clothing 最高"),
                HumanMessage(content="那总销量呢"),
            ],
        },
        config={"configurable": {"thread_id": "t-rewrite"}, "recursion_limit": 50},
    )

    # The executor sees the self-contained task, not the raw fragment.
    human = executor.seen_messages[0][1]
    assert human.content == "哪个产品类别的总销量最高？"
    assert values["resolved_task"] == "哪个产品类别的总销量最高？"
    # The original request is preserved for display.
    assert values["task"] == "那总销量呢"
    assert values["final_answer"] == "Clothing 78 件，最高"
    assert values["mode"] == "simple"


async def test_direct_injects_recent_history(build_test_graph):
    planner = FakeLLM(
        structured={"SkillSelection": SkillSelection(complexity="simple", reason="follow-up")}
    )
    executor = FakeLLM(chat=[AIMessage(content="ok")])
    graph, deps = build_test_graph(planner, executor)

    await graph.ainvoke(
        {
            "task": "那画成图呢",
            "messages": [
                HumanMessage(content="看看营收"),
                AIMessage(content="营收是 100 万"),
                HumanMessage(content="那画成图呢"),
            ],
        },
        config={"configurable": {"thread_id": "t-history-inject"}, "recursion_limit": 50},
    )

    # Safety net: bounded prior turns are injected even without a rewrite.
    system = executor.seen_messages[0][0]
    assert "Recent conversation" in system.content
    assert "营收是 100 万" in system.content


async def test_direct_omits_history_on_first_turn(build_test_graph):
    planner = FakeLLM(
        structured={"SkillSelection": SkillSelection(complexity="simple", reason="plain")}
    )
    executor = FakeLLM(chat=[AIMessage(content="ok")])
    graph, deps = build_test_graph(planner, executor)

    await _run(graph, task="say hi")

    system = executor.seen_messages[0][0]
    assert "Recent conversation" not in system.content


class _GatedExecutor:
    """An executor whose reply blocks until ``gate`` is set (a slow run)."""

    def __init__(self, gate: asyncio.Event):
        self.gate = gate

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages):
        await self.gate.wait()
        return AIMessage(content="done")


async def test_run_manager_completes_and_replays(build_test_graph):
    planner = FakeLLM(
        structured={"SkillSelection": SkillSelection(complexity="simple", reason="plain")}
    )
    executor = FakeLLM(chat=[AIMessage(content="hi")])
    graph, deps = build_test_graph(planner, executor)

    manager = RunManager(graph)
    config = {"configurable": {"thread_id": "t-rm-1"}, "recursion_limit": 50}
    await manager.start(
        "t-rm-1", {"task": "say hi", "messages": [HumanMessage("say hi")]}, config
    )

    frames = [frame async for frame in manager.subscribe("t-rm-1")]

    assert await manager.status("t-rm-1") == "done"
    assert frames[0]["event"] == "run_started"
    assert frames[-1]["event"] == "end"
    # Event ids are monotonic, so a client can resume from any of them.
    ids = [int(f["id"]) for f in frames]
    assert ids == sorted(ids) and ids[0] == 1
    assert json.loads(frames[-1]["data"])["answer"] == "hi"


async def test_run_manager_survives_subscriber_disconnect(build_test_graph):
    gate = asyncio.Event()
    planner = FakeLLM(
        structured={"SkillSelection": SkillSelection(complexity="simple", reason="plain")}
    )
    graph, deps = build_test_graph(planner, _GatedExecutor(gate))

    manager = RunManager(graph)
    config = {"configurable": {"thread_id": "t-rm-2"}, "recursion_limit": 50}
    await manager.start(
        "t-rm-2", {"task": "say hi", "messages": [HumanMessage("say hi")]}, config
    )

    # Consume one event, then drop the subscriber — as a browser refresh would.
    sub = manager.subscribe("t-rm-2")
    first = await sub.__anext__()
    assert first["event"] == "run_started"
    await sub.aclose()

    # The run is still blocked on the executor: the dropped connection did not
    # cancel it. Releasing the gate lets it finish normally.
    assert await manager.running("t-rm-2")
    gate.set()
    rest = [frame async for frame in manager.subscribe("t-rm-2")]
    assert rest[-1]["event"] == "end"
    assert await manager.status("t-rm-2") == "done"


async def test_run_manager_replays_from_offset(build_test_graph):
    planner = FakeLLM(
        structured={"SkillSelection": SkillSelection(complexity="simple", reason="plain")}
    )
    executor = FakeLLM(chat=[AIMessage(content="hi")])
    graph, deps = build_test_graph(planner, executor)

    manager = RunManager(graph)
    config = {"configurable": {"thread_id": "t-rm-3"}, "recursion_limit": 50}
    await manager.start(
        "t-rm-3", {"task": "say hi", "messages": [HumanMessage("say hi")]}, config
    )
    full = [frame async for frame in manager.subscribe("t-rm-3")]

    midpoint = full[len(full) // 2]["id"]
    resumed = [
        frame async for frame in manager.subscribe("t-rm-3", last_event_id=midpoint)
    ]
    assert all(int(f["id"]) > int(midpoint) for f in resumed)
    assert resumed[-1]["event"] == "end"
