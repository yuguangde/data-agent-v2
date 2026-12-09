"""Runtime glue keeping the agent's skills in sync with the skill store.

The DB is the source of truth for which skills exist and how they are described;
:class:`~data_agent.platform.skill_sync.SkillSyncService` materialises them on
disk. After a sync that changed anything (files or the enabled catalog) we
rebuild the dependency container and graph so the catalog, bundled tools and
the shared ``ToolNode`` all reflect the new state. Rebuilding is cheap and only
happens when something actually changed.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from .deps import build_deps
from .graph.builder import build_graph
from .platform.skill_sync import SyncResult

logger = logging.getLogger(__name__)

SKILL_SYNC_JOB_ID = "skill-sync"


def _catalog_of(result: SyncResult) -> dict[str, str] | None:
    """``None`` (disk discovery) until at least one managed skill row exists."""
    return result.catalog if result.managed else None


async def sync_and_apply(app: Any) -> SyncResult:
    """Run one sync pass and rebuild the graph if the skill set changed."""
    service = getattr(app.state, "sync_service", None)
    if service is None:
        return SyncResult()

    result = await asyncio.to_thread(service.sync)
    new_catalog = _catalog_of(result)
    if not result.changed and new_catalog == getattr(app.state, "skill_catalog", None):
        return result

    deps = app.state.deps
    new_deps = await asyncio.to_thread(
        build_deps,
        app.state.settings,
        llm_planner=deps.llm_planner,
        llm_executor=deps.llm_executor,
        skill_catalog=new_catalog,
        extra_lazy_tools=getattr(app.state, "chart_tools", None),
    )
    new_graph = build_graph(new_deps, checkpointer=app.state.checkpointer)

    app.state.deps = new_deps
    app.state.graph = new_graph
    app.state.skill_catalog = new_catalog
    logger.info("skills reloaded: %s", new_deps.registry.names())
    return result


async def _sync_job(app: Any) -> None:
    """Scheduler entry point — logs failures so the schedule keeps running."""
    try:
        await sync_and_apply(app)
    except Exception:  # noqa: BLE001 - one bad pass must not kill the schedule
        logger.exception("scheduled skill sync failed")


def start_skill_scheduler(app: Any) -> AsyncIOScheduler:
    """Start the periodic skill-sync job; shut it down with ``scheduler.shutdown()``."""
    interval = max(30, int(app.state.settings.skill_sync_interval_seconds))
    scheduler = AsyncIOScheduler()
    scheduler.add_job(
        _sync_job,
        trigger=IntervalTrigger(seconds=interval),
        args=[app],
        id=SKILL_SYNC_JOB_ID,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=interval,
        replace_existing=True,
    )
    scheduler.start()
    logger.info("skill sync scheduler started (every %ss)", interval)
    return scheduler


__all__ = ["SKILL_SYNC_JOB_ID", "start_skill_scheduler", "sync_and_apply"]
