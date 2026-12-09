"""Agent run / stream / thread-inspection endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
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
from ..streaming import conversation_messages, state_summary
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
    manager = request.app.state.run_manager
    thread_id = _thread_id(req)
    if await manager.running(thread_id):
        # A run is already executing for this thread. Reconnects use the GET
        # attach endpoint, so a POST here means a duplicate submission.
        raise HTTPException(status_code=409, detail="a run is already in progress")
    await _record(request, thread_id, user, req.query)
    config = _config(request, thread_id, user)
    # The run is supervised by the manager, so it keeps going even if this
    # response's connection drops (e.g. a browser refresh). The SSE body only
    # subscribes to the run's replayable event log.
    await manager.start(thread_id, _initial_state(req), config, user_id=user.id)
    return EventSourceResponse(manager.subscribe(thread_id, last_event_id="0"))


@router.get("/runs/{thread_id}/stream")
async def attach_run(
    thread_id: str,
    request: Request,
    last_event_id: str = Query("0"),
    user: User = Depends(get_current_user),
):
    """Reattach to an in-flight (or just-finished) run and replay missed events.

    If no live run is buffered but the checkpoint shows unfinished work, the run
    is resumed from where it stopped; if it finished, a single ``end`` summary is
    emitted so the client can settle its UI.
    """
    settings = request.app.state.settings
    conversation = await run_in_threadpool(get_conversation, settings, thread_id)
    if conversation is not None and conversation.user_id != user.id:
        raise HTTPException(status_code=404, detail="thread not found")

    manager = request.app.state.run_manager
    if not await manager.running(thread_id):
        graph = request.app.state.graph
        config = _config(request, thread_id, user)
        snapshot = await graph.aget_state(config)
        if snapshot is not None and snapshot.next:
            await manager.resume(thread_id, config, user_id=user.id)
        elif snapshot is not None and snapshot.values:
            await manager.adopt_done(thread_id, state_summary(snapshot.values))
        else:
            raise HTTPException(status_code=404, detail="thread not found")
    return EventSourceResponse(manager.subscribe(thread_id, last_event_id=last_event_id))


@router.post("/runs/{thread_id}/cancel")
async def cancel_run(
    thread_id: str, request: Request, user: User = Depends(get_current_user)
) -> dict[str, bool]:
    manager = request.app.state.run_manager
    return {"cancelled": await manager.cancel(thread_id)}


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

    # Expose live run state so a reloaded client can decide whether to reattach.
    manager = getattr(request.app.state, "run_manager", None)
    status = await manager.status(thread_id) if manager is not None else None
    last_event_id = (
        await manager.last_event_id(thread_id) if manager is not None else "0"
    )
    if status is None:
        if summary["done"]:
            status = "done"
        elif snapshot.next:
            status = "interrupted"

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
        clarification=summary.get("clarification"),
        status=status,
        last_event_id=last_event_id,
    )
