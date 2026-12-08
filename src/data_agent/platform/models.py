"""Pydantic models for the platform skill store."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator


class ManagedSkill(BaseModel):
    """A row of ``data_agent_skill`` as returned by the management API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    skill_path: str | None = None
    description: str = ""
    enabled: bool = True
    file_name: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @field_serializer("id")
    def _serialize_id(self, value: int) -> str:
        # Snowflake ids exceed JS's safe-integer range; emit as a string so the
        # browser never rounds them.
        return str(value)


class SkillUpload(BaseModel):
    """Metadata parsed out of an uploaded skill archive."""

    name: str = Field(pattern=r"^[a-z0-9-]{1,500}$")
    description: str = Field(default="", max_length=3000)
    file_name: str = Field(max_length=255)

    @field_validator("description")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


__all__ = ["ManagedSkill", "SkillUpload"]
