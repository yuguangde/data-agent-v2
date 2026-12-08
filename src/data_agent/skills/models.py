"""Pydantic model for a skill's ``SKILL.md`` frontmatter."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SkillManifest(BaseModel):
    """Parsed representation of one skill folder.

    The YAML frontmatter supplies ``name``/``description`` and optional
    ``allowed-tools``, ``entrypoints`` and ``resources``.  The Markdown body
    after the frontmatter is the instruction text injected into the executor
    when the skill is activated.
    """

    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(pattern=r"^[a-z0-9-]+$")
    description: str
    allowed_tools: list[str] = Field(default_factory=list, alias="allowed-tools")
    entrypoints: list[str] = Field(default_factory=list)
    resources: list[str] = Field(default_factory=list)
    body: str = ""
    directory: Path = Field(exclude=True)

    @field_validator("description")
    @classmethod
    def _strip_description(cls, value: str) -> str:
        return value.strip()

    def catalog_entry(self) -> dict[str, str]:
        """Cheap description used when advertising the skill to the planner."""
        return {"name": self.name, "description": self.description}
