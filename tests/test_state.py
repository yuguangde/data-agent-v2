"""Reducer behavior for the graph state."""

from __future__ import annotations

import operator

from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage
from langgraph.graph.message import add_messages


def test_add_messages_merges():
    left = [HumanMessage(content="hi")]
    right = [AIMessage(content="yo")]
    assert len(add_messages(left, right)) == 2


def test_remove_message_clears():
    msg = AIMessage(content="x")
    merged = add_messages([], [msg])
    assert add_messages(merged, [RemoveMessage(id=msg.id)]) == []


def test_step_results_accumulate():
    assert operator.add([{"step_id": 1}], [{"step_id": 2}]) == [
        {"step_id": 1},
        {"step_id": 2},
    ]
