"""Conversation transcript reconstruction (pure helper, no DB)."""

from __future__ import annotations

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from data_agent.streaming import conversation_messages


def test_conversation_messages_keeps_only_user_and_assistant():
    values = {
        "messages": [
            HumanMessage("hi"),
            ToolMessage("tool output", tool_call_id="c1"),
            AIMessage("hello"),
        ]
    }
    assert conversation_messages(values) == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ]


def test_conversation_messages_empty_when_missing():
    assert conversation_messages({}) == []
