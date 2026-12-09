"""Agent run / stream / thread-inspection endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from langchain_core.messages import HumanMessage
from sse_starlette.sse import EventSourceResponse

from ..platform.db import (
    User,
    delete_conversation,
    get_conversation,
    list_conversations,
    touch_conversation,
)
from ..security import get_current_user
from ..streaming import conversation_messages, state_summary, stream_events
from .models import (
    ConversationSummary,
    RunRequest,
    RunResponse,
    ThreadMessage,
    ThreadResponse,
)

router = APIRouter(
    prefix="/agent", tags=["agent"], dependencies=[Depends(get_current_user)]
)

_TITLE_MAX = 30


def _thread_id(request: RunRequest) -> str:
    return request.thread_id or f"t-{uuid.uuid4().hex[:12]}"


def _title_of(query: str) -> str:
    title = " ".join(query.split())
    return title[:_TITLE_MAX] or "新对话"


async def _record(request: Request, thread_id: str, user: User, query: str) -> None:
    """Register/touch the conversation row (best-effort; never fail the run)."""
    settings = request.app.state.settings
    try:
        await run_in_threadpool(
            touch_conversation,
            settings,
            thread_id=thread_id,
            user_id=user.id,
            title=_title_of(query),
        )
    except Exception:  # noqa: BLE001 - conversation index is non-critical
        pass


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
    await _record(request, thread_id, user, req.query)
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
    await _record(request, thread_id, user, req.query)
    config = _config(request, thread_id, user)
    generator = stream_events(graph, _initial_state(req), config)
    return EventSourceResponse(generator)


@router.get("/conversations", response_model=list[ConversationSummary])
async def list_my_conversations(
    request: Request, user: User = Depends(get_current_user)
) -> list[ConversationSummary]:
    settings = request.app.state.settings
    rows = await run_in_threadpool(list_conversations, settings, user_id=user.id)
    return [
        ConversationSummary(
            thread_id=row.thread_id, title=row.title, updated_at=row.updated_at
        )
        for row in rows
    ]


@router.delete("/conversations/{thread_id}")
async def remove_conversation(
    thread_id: str, request: Request, user: User = Depends(get_current_user)
) -> dict[str, bool]:
    settings = request.app.state.settings
    deleted = await run_in_threadpool(
        delete_conversation, settings, thread_id=thread_id, user_id=user.id
    )
    # Best-effort: drop the checkpoint state too so no orphan data remains.
    checkpointer = getattr(request.app.state, "checkpointer", None)
    if deleted and checkpointer is not None:
        try:
            await checkpointer.adelete_thread(thread_id)
        except Exception:  # noqa: BLE001 - checkpoint cleanup is non-critical
            pass
    return {"deleted": deleted}


@router.get("/threads/{thread_id}", response_model=ThreadResponse)
async def get_thread(
    thread_id: str, request: Request, user: User = Depends(get_current_user)
) -> ThreadResponse:
    settings = request.app.state.settings
    conversation = await run_in_threadpool(get_conversation, settings, thread_id)
    if conversation is not None and conversation.user_id != user.id:
        raise HTTPException(status_code=404, detail="thread not found")
    graph = request.app.state.graph
    config = _config(request, thread_id, user)
    snapshot = await graph.aget_state(config)
    if snapshot is None or not snapshot.values:
        raise HTTPException(status_code=404, detail="thread not found")
    summary = state_summary(snapshot.values)
    return ThreadResponse(
        thread_id=thread_id,
        title=conversation.title if conversation is not None else None,
        messages=[ThreadMessage(**m) for m in conversation_messages(snapshot.values)],
        task=summary["task"],
        answer=summary["answer"],
        plan=summary["plan"],
        steps=summary["steps"] or [],
        active_skills=summary["active_skills"],
        iterations=summary["iterations"],
        done=summary["done"],
        next=list(snapshot.next),
    )
