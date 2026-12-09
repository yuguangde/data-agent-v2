"""Request / response models for the HTTP API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class RunRequest(BaseModel):
    query: str = Field(description="The natural-language task for the agent.")
    thread_id: str | None = Field(
        default=None, description="Existing thread to continue; a new one is created if omitted."
    )
    activate_skills: list[str] = Field(
        default_factory=list, description="Skills to force-activate for this run."
    )


class RunResponse(BaseModel):
    thread_id: str
    answer: str | None
    plan: Any | None = None
    steps: list[Any] = Field(default_factory=list)
    active_skills: list[str] = Field(default_factory=list)
    iterations: int = 0


class ThreadMessage(BaseModel):
    role: str
    content: str


class ThreadResponse(BaseModel):
    thread_id: str
    title: str | None = None
    messages: list[ThreadMessage] = Field(default_factory=list)
    task: str | None = None
    answer: str | None = None
    plan: Any | None = None
    steps: list[Any] = Field(default_factory=list)
    active_skills: list[str] = Field(default_factory=list)
    iterations: int = 0
    done: bool = False
    next: list[str] = Field(default_factory=list)
    # Finite-choice clarification still awaiting an answer: ``{question, options, multi}``.
    # Lets a reloading client re-render the option picker.
    clarification: dict[str, Any] | None = None
    # Live run state so a reloaded client knows whether to reattach, and from
    # which event id to resume. Event ids are opaque strings (Redis uses
    # "<ms>-<seq>" ids; the in-process manager uses "<seq>").
    status: str | None = None
    last_event_id: str = "0"


class ConversationSummary(BaseModel):
    thread_id: str
    title: str = ""
    updated_at: datetime | None = None


class SkillInfo(BaseModel):
    name: str
    description: str


class SkillDetail(SkillInfo):
    allowed_tools: list[str] = Field(default_factory=list)
    entrypoints: list[str] = Field(default_factory=list)
    resources: list[str] = Field(default_factory=list)
    body: str = ""


class ActivateRequest(BaseModel):
    skills: list[str] = Field(description="Skill names to activate.")


class ActivateResponse(BaseModel):
    activated: list[str]
    unknown: list[str] = Field(default_factory=list)
    context: str = ""
    tools: list[str] = Field(default_factory=list)
