"""Dependency container built once at startup and shared by the graph."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langchain_core.tools import BaseTool
from langgraph.prebuilt import ToolNode

from .config import Settings
from .events import emit_event
from .skills.registry import SkillRegistry
from .tools.pandas_tools import FrameStore, build_pandas_tools, default_frame_store
from .tools.sql_tools import build_sql_tools, schema_summary

logger = logging.getLogger(__name__)

# Pydantic state objects that the checkpoint serializer must (de)serialize.
_MSGPACK_ALLOWLIST = [
    ("data_agent.graph.schemas", name)
    for name in ("Step", "Plan", "StepResult", "ReplanDecision", "SkillSelection")
]


def make_checkpoint_serde():
    """A serializer that allows our Pydantic state models through msgpack."""
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

    return JsonPlusSerializer(allowed_msgpack_modules=_MSGPACK_ALLOWLIST)


@dataclass
class Deps:
    settings: Settings
    llm_planner: Any
    llm_executor: Any
    registry: SkillRegistry
    frame_store: FrameStore
    base_tools: list[BaseTool]
    all_tools: list[BaseTool]
    tools_by_name: dict[str, BaseTool]
    tool_node: ToolNode
    db_path: Path
    schema: str


def _make_chat_model(settings: Settings):
    from langchain_openai import ChatOpenAI

    kwargs: dict[str, Any] = {
        "model": settings.openai_model,
        "temperature": settings.openai_temperature,
    }
    if settings.openai_base_url:
        kwargs["base_url"] = settings.openai_base_url
    if settings.openai_api_key:
        kwargs["api_key"] = settings.openai_api_key
    else:
        logger.warning("OPENAI_API_KEY is not set; agent calls will fail until it is configured.")
        kwargs["api_key"] = "sk-local-placeholder"
    return ChatOpenAI(**kwargs)


def _dedupe_tools(tools: list[BaseTool]) -> list[BaseTool]:
    """Dedupe by tool name, first occurrence wins (base tools win over skills)."""
    seen: set[str] = set()
    out: list[BaseTool] = []
    for tool in tools:
        if tool.name in seen:
            continue
        seen.add(tool.name)
        out.append(tool)
    return out


async def _awrap_tool_call(request, execute):
    """Emit a ``tool_result`` custom event and run the tool."""
    result = await execute(request)
    content = getattr(result, "content", result)
    call = request.tool_call or {}
    emit_event(
        {
            "event": "tool_result",
            "name": call.get("name"),
            "tool_call_id": call.get("id"),
            "content": str(content)[:800],
        }
    )
    return result


def build_deps(
    settings: Settings,
    *,
    llm_planner: Any | None = None,
    llm_executor: Any | None = None,
    skills_dir: Path | None = None,
    skill_catalog: dict[str, str] | None = None,
) -> Deps:
    db_path = settings.resolve(settings.sqlite_path)
    uploads_dir = settings.resolve(settings.uploads_dir)
    uploads_dir.mkdir(parents=True, exist_ok=True)

    registry = SkillRegistry(
        skills_dir or settings.resolve(settings.skills_dir), catalog=skill_catalog
    )
    frame_store: FrameStore = default_frame_store

    base_tools: list[BaseTool] = [
        *build_sql_tools(db_path, settings.run_sql_max_limit),
        *build_pandas_tools(uploads_dir, frame_store),
    ]

    planner = llm_planner or _make_chat_model(settings)
    executor = llm_executor or _make_chat_model(settings)

    # Import every skill's bundled tools once so the ToolNode can execute any of
    # them; progressive disclosure is enforced by what we *bind* per step.
    all_tools = _dedupe_tools([*base_tools, *registry.all_tools()])
    tools_by_name = {t.name: t for t in all_tools}

    tool_node = ToolNode(
        all_tools,
        messages_key="step_messages",
        handle_tool_errors=True,
        awrap_tool_call=_awrap_tool_call,
    )

    return Deps(
        settings=settings,
        llm_planner=planner,
        llm_executor=executor,
        registry=registry,
        frame_store=frame_store,
        base_tools=base_tools,
        all_tools=all_tools,
        tools_by_name=tools_by_name,
        tool_node=tool_node,
        db_path=db_path,
        schema=schema_summary(db_path),
    )


__all__ = ["Deps", "build_deps"]
