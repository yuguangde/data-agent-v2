"""End-to-end graph routing with fake LLMs (no network)."""

from __future__ import annotations

from langchain_core.messages import AIMessage, HumanMessage

from data_agent.graph.schemas import Plan, ReplanDecision, SkillSelection, Step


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
            "SkillSelection": SkillSelection(skills=["sql-analysis"], reason="sql needed"),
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
    assert "sql-analysis" in values["active_skills"]
    assert len(values["step_results"]) == 1
    assert values["iteration"] == 1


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
