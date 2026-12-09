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
from .tools.contribution_tool import build_contribution_tool
from .tools.pandas_tools import FrameStore, build_pandas_tools, default_frame_store
from .tools.skill_tools import build_use_skill_tool
from .tools.sql_tools import build_sql_tools, schema_summary
from .tools.tool_catalog import (
    ANALYTICS,
    VISUALIZATION,
    ToolCatalog,
    ToolEntry,
    build_load_tools_tool,
    build_search_tools_tool,
)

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
    # Always-bound tools (base + the search_tools/load_tools meta-tools).
    resident_tools: list[BaseTool]
    all_tools: list[BaseTool]
    tools_by_name: dict[str, BaseTool]
    # Discoverable, on-demand tools (bound only after load_tools names them).
    tool_catalog: ToolCatalog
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
    extra_lazy_tools: list[BaseTool] | None = None,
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
        # Meta-tool letting the executor pick a skill per step (progressive disclosure).
        build_use_skill_tool(registry, settings.skill_context_max_chars),
    ]

    # On-demand (lazy) tools: everything a skill bundles. Discoverable via
    # search_tools, but only bound once load_tools names them.
    lazy_entries: list[ToolEntry] = []
    seen_lazy: set[str] = set()
    for skill_name in registry.names():
        for bundled in registry.tools_for([skill_name]):
            if bundled.name in seen_lazy:
                continue
            seen_lazy.add(bundled.name)
            lazy_entries.append(ToolEntry(bundled.name, bundled.description or "", skill_name))
    # Externally-supplied lazy tools (e.g. the AntV chart MCP server) live in the
    # same catalog under a dedicated family so search_tools can surface them. A
    # tool may carry extra ``search_keywords`` in its metadata (e.g. Chinese
    # synonyms) that are indexed but never shown to the model.
    external_lazy = list(extra_lazy_tools or [])
    for tool in external_lazy:
        if tool.name in seen_lazy:
            continue
        seen_lazy.add(tool.name)
        keywords = (getattr(tool, "metadata", None) or {}).get("search_keywords", "")
        lazy_entries.append(
            ToolEntry(tool.name, tool.description or "", VISUALIZATION, keywords=keywords)
        )
    # Built-in on-demand analysis operator: attribution / contribution. Not
    # resident — the model discovers it via search_tools when a "why did it
    # change / who contributed" question calls for it, then load_tools it.
    contribution_tool = build_contribution_tool()
    if contribution_tool.name not in seen_lazy:
        seen_lazy.add(contribution_tool.name)
        lazy_entries.append(
            ToolEntry(
                contribution_tool.name,
                contribution_tool.description or "",
                ANALYTICS,
                keywords=(
                    "归因 归因分析 贡献度 贡献 异动 异动归因 拆解 分解 因子 加法 乘法 除法 "
                    "contribution attribution LMDI shift-share 环比 定位主因"
                ),
            )
        )
    tool_catalog = ToolCatalog(lazy_entries)

    resident_tools: list[BaseTool] = [
        *base_tools,
        build_search_tools_tool(tool_catalog, settings.tool_search_k),
        build_load_tools_tool(tool_catalog),
    ]

    planner = llm_planner or _make_chat_model(settings)
    executor = llm_executor or _make_chat_model(settings)

    # Import every tool once so the ToolNode can execute any of them; what the
    # model *sees* is controlled per step by what we bind (resident + loaded).
    all_tools = _dedupe_tools(
        [*resident_tools, *registry.all_tools(), *external_lazy, contribution_tool]
    )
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
        resident_tools=resident_tools,
        all_tools=all_tools,
        tools_by_name=tools_by_name,
        tool_catalog=tool_catalog,
        tool_node=tool_node,
        db_path=db_path,
        schema=schema_summary(db_path),
    )


__all__ = ["Deps", "build_deps"]
