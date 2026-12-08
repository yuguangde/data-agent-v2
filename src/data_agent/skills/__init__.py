"""Skill discovery, loading and the activation registry."""

from .models import SkillManifest
from .registry import SkillRegistry

__all__ = ["SkillManifest", "SkillRegistry"]
