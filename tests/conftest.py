"""Shared test fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest

from data_agent.config import Settings
from data_agent.deps import build_deps
from data_agent.graph.builder import build_graph

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def build_test_graph():
    def _build(planner, executor, extra_lazy_tools=None, **settings_overrides):
        settings = Settings(
            _env_file=None,
            sqlite_path=str(REPO_ROOT / "data" / "sample.db"),
            skills_dir=str(REPO_ROOT / "skills"),
            uploads_dir=str(REPO_ROOT / "data" / "uploads"),
            **settings_overrides,
        )
        deps = build_deps(
            settings,
            llm_planner=planner,
            llm_executor=executor,
            extra_lazy_tools=extra_lazy_tools,
        )
        from langgraph.checkpoint.memory import MemorySaver

        graph = build_graph(deps, checkpointer=MemorySaver())
        return graph, deps

    return _build
