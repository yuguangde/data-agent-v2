"""Skill catalog / detail / activation endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from ..security import get_current_user
from .models import ActivateRequest, ActivateResponse, SkillDetail, SkillInfo

router = APIRouter(
    prefix="/skills", tags=["skills"], dependencies=[Depends(get_current_user)]
)


def _registry(request: Request):
    return request.app.state.deps.registry


@router.get("", response_model=list[SkillInfo])
async def list_skills(request: Request) -> list[SkillInfo]:
    return [SkillInfo(**entry) for entry in _registry(request).catalog()]


@router.post("/activate", response_model=ActivateResponse)
async def activate(req: ActivateRequest, request: Request) -> ActivateResponse:
    """Preview activation: return injected context + registered tool names.

    The actual per-run activation happens by passing these names in a run
    request's ``activate_skills`` (or letting the planner pick them).
    """
    registry = _registry(request)
    activated = [s for s in dict.fromkeys(req.skills) if registry.has(s)]
    unknown = [s for s in req.skills if not registry.has(s)]
    settings = request.app.state.settings
    context, _ = registry.render_active_skill_context(
        activated, settings.skill_context_max_chars
    )
    tools = sorted({t.name for t in registry.tools_for(activated)})
    return ActivateResponse(activated=activated, unknown=unknown, context=context, tools=tools)


@router.get("/{name}", response_model=SkillDetail)
async def get_skill(name: str, request: Request) -> SkillDetail:
    manifest = _registry(request).get(name)
    if manifest is None:
        raise HTTPException(status_code=404, detail=f"unknown skill: {name}")
    return SkillDetail(
        name=manifest.name,
        description=manifest.description,
        allowed_tools=manifest.allowed_tools,
        entrypoints=manifest.entrypoints,
        resources=manifest.resources,
        body=manifest.body,
    )
