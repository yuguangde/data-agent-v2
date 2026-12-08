"""Request / response models for the HTTP API."""

from __future__ import annotations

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


class ThreadResponse(BaseModel):
    thread_id: str
    task: str | None = None
    answer: str | None = None
    plan: Any | None = None
    steps: list[Any] = Field(default_factory=list)
    active_skills: list[str] = Field(default_factory=list)
    iterations: int = 0
    done: bool = False
    next: list[str] = Field(default_factory=list)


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
