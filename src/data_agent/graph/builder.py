"""Assemble and compile the plan/execute StateGraph."""

from __future__ import annotations

from functools import partial
from typing import Any

from langgraph.graph import END, START, StateGraph

from ..deps import Deps
from .nodes import build_nodes
from .routing import route_after_execute, route_after_replan
from .state import AgentState


def build_graph(deps: Deps, checkpointer: Any | None = None):
    """Wire the plan/execute loop and compile it.

    Topology::

        START -> select_skills -> plan -> execute
        execute -> (tool_calls) -> executor_tools -> execute   (ReAct inner loop)
        execute -> (no tool_calls) -> record_step -> replan
        replan -> (continue)  -> execute
        replan -> (finish)    -> finalize -> END
    """
    nodes = build_nodes(deps)
    graph = StateGraph(AgentState)

    graph.add_node("select_skills", nodes["select_skills"])
    graph.add_node("plan", nodes["plan"])
    graph.add_node("execute", nodes["execute"])
    graph.add_node("executor_tools", deps.tool_node)
    graph.add_node("record_step", nodes["record_step"])
    graph.add_node("replan", nodes["replan"])
    graph.add_node("finalize", nodes["finalize"])

    graph.add_edge(START, "select_skills")
    graph.add_edge("select_skills", "plan")
    graph.add_edge("plan", "execute")

    graph.add_conditional_edges(
        "execute",
        partial(route_after_execute, max_tool_calls=deps.settings.max_tool_calls_per_step),
        {"tools": "executor_tools", "record": "record_step"},
    )
    graph.add_edge("executor_tools", "execute")
    graph.add_edge("record_step", "replan")

    graph.add_conditional_edges(
        "replan",
        partial(route_after_replan, max_iterations=deps.settings.max_iterations),
        {"execute": "execute", "finalize": "finalize"},
    )
    graph.add_edge("finalize", END)

    return graph.compile(checkpointer=checkpointer)
