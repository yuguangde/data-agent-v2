"""FastAPI app factory. Builds LLMs / DB / skills / graph once at startup."""

from __future__ import annotations

import asyncio
import logging
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

from fastapi import FastAPI

from ..checkpoint import build_checkpointer
from ..config import get_settings
from ..deps import build_deps
from ..graph.builder import build_graph
from ..observability import AgentTracing

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()

    # Platform skill store (metadata in PostgreSQL, original files in MinIO). Treat
    # it as best-effort: the agent still works if these services are down.
    skill_store = None
    sync_service = None
    skill_catalog: dict[str, str] | None = None
    try:
        from ..platform import MinioStorage, SkillStore, SkillSyncService, ensure_schema

        ensure_schema(settings)
        storage = MinioStorage(settings)
        storage.ensure_bucket()
        skill_store = SkillStore(settings, storage)
        sync_service = SkillSyncService(settings, storage)
        # Materialise enabled skills before building the graph so their tools
        # are part of the shared ToolNode from the start.
        result = await asyncio.to_thread(sync_service.sync)
        skill_catalog = result.catalog if result.managed else None
        logger.info(
            "skill store ready: db=%s bucket=%s managed=%s skills=%s",
            settings.postgres_database,
            settings.minio_bucket,
            result.managed,
            sorted(skill_catalog) if skill_catalog is not None else "(disk discovery)",
        )
    except Exception as exc:  # noqa: BLE001 - keep the agent usable
        logger.warning("skill store unavailable at startup: %s", exc)

    # Discover the AntV chart MCP server's tools (lazy; loaded on demand). Best-
    # effort: an empty list just means no chart tools are available.
    from ..tools.mcp_tools import discover_chart_tools

    chart_tools = await discover_chart_tools(settings)

    deps = build_deps(settings, skill_catalog=skill_catalog, extra_lazy_tools=chart_tools)

    exit_stack = AsyncExitStack()
    checkpointer = await build_checkpointer(settings, exit_stack)

    graph = build_graph(deps, checkpointer=checkpointer)
    tracing = AgentTracing.from_settings(settings)

    # Supervises agent runs independently of their SSE connections so a client
    # refresh does not abort an in-flight run. Picks Redis (multi-worker) or the
    # in-process manager based on RUN_BACKEND.
    from ..run_manager import build_run_manager

    run_manager = await build_run_manager(settings, graph)

    app.state.settings = settings
    app.state.deps = deps
    app.state.graph = graph
    app.state.checkpointer = checkpointer
    app.state.run_manager = run_manager
    app.state.skill_store = skill_store
    app.state.sync_service = sync_service
    app.state.skill_catalog = skill_catalog
    app.state.chart_tools = chart_tools
    app.state.tracing = tracing
    logger.info(
        "data-agent ready: model=%s skills=%s tables_schema_chars=%d tracing=%s",
        settings.openai_model,
        deps.registry.names(),
        len(deps.schema),
        tracing.enabled,
    )

    # Periodically re-pull skills from the store (APScheduler); rebuild on change.
    scheduler: Any = None
    if sync_service is not None and settings.skill_sync_enabled:
        from ..skill_runtime import start_skill_scheduler

        scheduler = start_skill_scheduler(app)
        app.state.scheduler = scheduler

    try:
        yield
    finally:
        if scheduler is not None:
            scheduler.shutdown(wait=False)
        # Cancel detached runs before tearing down the checkpointer they write to.
        await run_manager.shutdown()
        tracing.shutdown()
        await exit_stack.aclose()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Data Agent", version="0.1.0", lifespan=lifespan)

    from fastapi.middleware.cors import CORSMiddleware

    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    from .routes_agent import router as agent_router
    from .routes_auth import router as auth_router
    from .routes_skill_store import router as skill_store_router
    from .routes_skills import router as skills_router

    app.include_router(auth_router)
    app.include_router(agent_router)
    # Register the store router first so /skills/managed is not swallowed by
    # the /skills/{name} detail route.
    app.include_router(skill_store_router)
    app.include_router(skills_router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    _mount_frontend(app, settings)

    return app


def _mount_frontend(app: FastAPI, settings) -> None:
    """Serve the built Vite frontend (single-origin deployment) when present."""
    dist = settings.resolve(settings.frontend_dist)
    if not dist.is_dir():
        return

    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

    index = dist / "index.html"

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        candidate = dist / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        if index.is_file():
            return FileResponse(index)
        return {"detail": "frontend not built; run `npm run build` in frontend/"}


app = create_app()
