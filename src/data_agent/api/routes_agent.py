"""Agent run / stream / thread-inspection endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from langchain_core.messages import HumanMessage
from sse_starlette.sse import EventSourceResponse

from ..platform.db import User
from ..security import get_current_user
from ..streaming import state_summary, stream_events
from .models import RunRequest, RunResponse, ThreadResponse

router = APIRouter(
    prefix="/agent", tags=["agent"], dependencies=[Depends(get_current_user)]
)


def _thread_id(request: RunRequest) -> str:
    return request.thread_id or f"t-{uuid.uuid4().hex[:12]}"


def _initial_state(request: RunRequest) -> dict:
    return {
        "task": request.query,
        "messages": [HumanMessage(content=request.query)],
        "active_skills": list(request.activate_skills),
    }


def _config(request: Request, thread_id: str, user: User | None = None) -> dict:
    settings = request.app.state.settings
    config: dict = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": settings.recursion_limit,
    }
    tracing = getattr(request.app.state, "tracing", None)
    if tracing is not None and tracing.enabled:
        config.update(
            tracing.config_for(
                thread_id=thread_id,
                user_id=getattr(user, "username", None),
            )
        )
    return config


@router.post("/run", response_model=RunResponse)
async def run(
    req: RunRequest, request: Request, user: User = Depends(get_current_user)
) -> RunResponse:
    graph = request.app.state.graph
    thread_id = _thread_id(req)
    values = await graph.ainvoke(
        _initial_state(req), config=_config(request, thread_id, user)
    )
    summary = state_summary(values)
    return RunResponse(
        thread_id=thread_id,
        answer=summary["answer"],
        plan=summary["plan"],
        steps=summary["steps"] or [],
        active_skills=summary["active_skills"],
        iterations=summary["iterations"],
    )


@router.post("/stream")
async def stream(
    req: RunRequest, request: Request, user: User = Depends(get_current_user)
):
    graph = request.app.state.graph
    thread_id = _thread_id(req)
    config = _config(request, thread_id, user)
    generator = stream_events(graph, _initial_state(req), config)
    return EventSourceResponse(generator)


@router.get("/threads/{thread_id}", response_model=ThreadResponse)
async def get_thread(thread_id: str, request: Request) -> ThreadResponse:
    graph = request.app.state.graph
    config = _config(request, thread_id)
    snapshot = await graph.aget_state(config)
    if snapshot is None or not snapshot.values:
        raise HTTPException(status_code=404, detail="thread not found")
    summary = state_summary(snapshot.values)
    return ThreadResponse(
        thread_id=thread_id,
        task=summary["task"],
        answer=summary["answer"],
        plan=summary["plan"],
        steps=summary["steps"] or [],
        active_skills=summary["active_skills"],
        iterations=summary["iterations"],
        done=summary["done"],
        next=list(snapshot.next),
    )
