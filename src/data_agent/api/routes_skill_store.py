"""Platform skill-store endpoints: upload, list, enable/disable, delete, download.

A skill is uploaded as a ``.zip`` (a folder with ``SKILL.md``) or a single
``.md`` manifest. The original file is stored in MinIO and its metadata row in
PostgreSQL. Must be included **before** ``routes_skills`` so that ``/skills/managed``
is not captured by ``/skills/{name}``.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from starlette.responses import Response

from ..platform import ManagedSkill, SkillStore, SkillStoreError
from ..security import get_current_user

router = APIRouter(
    prefix="/skills", tags=["skill-store"], dependencies=[Depends(get_current_user)]
)

_MAX_UPLOAD_BYTES = 30 * 1024 * 1024  # 30 MiB


class SetEnabledRequest(BaseModel):
    enabled: bool


def _store(request: Request) -> SkillStore:
    store = getattr(request.app.state, "skill_store", None)
    if store is None:
        raise HTTPException(
            status_code=503,
            detail="skill store unavailable: PostgreSQL/MinIO not reachable",
        )
    return store


def _unavailable(exc: Exception) -> HTTPException:
    return HTTPException(status_code=503, detail=f"skill store error: {exc}")


@router.post("/upload", response_model=ManagedSkill, status_code=201)
async def upload_skill(
    request: Request,
    file: UploadFile = File(..., description="A .zip skill folder or a single .md manifest"),
    name: str | None = Form(None),
    description: str | None = Form(None),
    enabled: bool = Form(True),
) -> ManagedSkill:
    store = _store(request)
    data = await file.read()
    if len(data) > _MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="file too large (max 30 MiB)")
    filename = file.filename or "skill.zip"
    try:
        return await run_in_threadpool(
            store.upload,
            data,
            file_name=filename,
            name=name,
            description=description,
            enabled=enabled,
        )
    except SkillStoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - storage/db failure
        raise _unavailable(exc) from exc


@router.post("/sync")
async def sync_skills(request: Request) -> dict:
    """Pull enabled skills from the store now and rebuild the agent if changed."""
    if getattr(request.app.state, "sync_service", None) is None:
        raise HTTPException(
            status_code=503,
            detail="skill store unavailable: PostgreSQL/MinIO not reachable",
        )
    from ..skill_runtime import sync_and_apply

    try:
        result = await sync_and_apply(request.app)
    except Exception as exc:  # noqa: BLE001
        raise _unavailable(exc) from exc
    return {
        "managed": result.managed,
        "changed": result.changed,
        "skills": sorted(result.catalog),
        "catalog": result.catalog,
    }


@router.get("/managed", response_model=list[ManagedSkill])
async def list_managed_skills(
    request: Request,
    enabled: bool | None = Query(None, description="Filter by enabled flag"),
) -> list[ManagedSkill]:
    store = _store(request)
    try:
        return await run_in_threadpool(store.list, enabled=enabled)
    except Exception as exc:  # noqa: BLE001
        raise _unavailable(exc) from exc


@router.get("/managed/{skill_id}", response_model=ManagedSkill)
async def get_managed_skill(skill_id: int, request: Request) -> ManagedSkill:
    store = _store(request)
    try:
        skill = await run_in_threadpool(store.get, skill_id)
    except Exception as exc:  # noqa: BLE001
        raise _unavailable(exc) from exc
    if skill is None:
        raise HTTPException(status_code=404, detail=f"unknown skill id: {skill_id}")
    return skill


@router.patch("/managed/{skill_id}", response_model=ManagedSkill)
async def update_managed_skill(
    skill_id: int, body: SetEnabledRequest, request: Request
) -> ManagedSkill:
    store = _store(request)
    try:
        skill = await run_in_threadpool(store.set_enabled, skill_id, body.enabled)
    except Exception as exc:  # noqa: BLE001
        raise _unavailable(exc) from exc
    if skill is None:
        raise HTTPException(status_code=404, detail=f"unknown skill id: {skill_id}")
    return skill


@router.delete("/managed/{skill_id}", response_model=ManagedSkill)
async def delete_managed_skill(skill_id: int, request: Request) -> ManagedSkill:
    store = _store(request)
    try:
        skill = await run_in_threadpool(store.delete, skill_id)
    except Exception as exc:  # noqa: BLE001
        raise _unavailable(exc) from exc
    if skill is None:
        raise HTTPException(status_code=404, detail=f"unknown skill id: {skill_id}")
    return skill


@router.get("/managed/{skill_id}/download")
async def download_managed_skill(skill_id: int, request: Request) -> Response:
    store = _store(request)
    try:
        data, file_name, content_type = await run_in_threadpool(store.download, skill_id)
    except SkillStoreError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise _unavailable(exc) from exc
    return Response(
        content=data,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
    )
