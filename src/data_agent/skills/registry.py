"""Skill registry: cheap catalog, lazy tool loading, and context rendering.

Progressive disclosure works in two parts:

* the **catalog** (name + description) is all the planner ever sees, so many
  skills stay cheap;
* **activation** (via the LLM's skill selection, a step's ``needs_skills`` or a
  forced ``activate_skills``) triggers two things: the skill's instruction body
  is injected into the executor's system prompt, and its bundled tools become
  bindable.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping
from pathlib import Path

from langchain_core.tools import BaseTool

from .loader import discover_skills, load_bundled_tools, load_manifest
from .models import SkillManifest

logger = logging.getLogger(__name__)


class SkillRegistry:
    def __init__(
        self, skills_dir: Path, catalog: Mapping[str, str] | None = None
    ) -> None:
        """Registry over the skills in ``skills_dir``.

        ``catalog`` switches the source of truth to persisted metadata (the DB):
        when given, only the skills named in it are available and their
        name/description come from the mapping (body/tools still load from disk).
        ``None`` keeps the legacy behaviour of discovering every skill on disk.
        An empty mapping means "no skills available".
        """
        self.skills_dir = Path(skills_dir)
        self._catalog: dict[str, str] | None = (
            None if catalog is None else dict(catalog)
        )
        self._manifests = self._discover()
        self._tool_cache: dict[str, list[BaseTool]] = {}
        self._lock = threading.Lock()

    def _discover(self) -> dict[str, SkillManifest]:
        if self._catalog is None:
            return discover_skills(self.skills_dir)
        manifests: dict[str, SkillManifest] = {}
        for name, description in self._catalog.items():
            skill_dir = self.skills_dir / name
            if not (skill_dir / "SKILL.md").is_file():
                logger.warning("enabled skill %r missing on disk at %s", name, skill_dir)
                continue
            try:
                manifests[name] = load_manifest(
                    skill_dir, name=name, description=description
                )
            except Exception as exc:  # noqa: BLE001 - skip a broken skill, keep others
                logger.warning("failed to load skill %r: %s", name, exc)
        return manifests

    def reload(self) -> None:
        """Re-scan the skills directory (e.g. after a sync changed files)."""
        manifests = self._discover()
        with self._lock:
            self._manifests = manifests
            self._tool_cache.clear()

    def set_catalog(self, catalog: Mapping[str, str] | None) -> None:
        """Switch the source of truth (persisted metadata) and reload."""
        self._catalog = None if catalog is None else dict(catalog)
        self.reload()

    # ------------------------------------------------------------------ catalog
    def catalog(self) -> list[dict[str, str]]:
        """All skills as ``{name, description}`` — the planner's view."""
        return [m.catalog_entry() for m in self._manifests.values()]

    def names(self) -> list[str]:
        return sorted(self._manifests)

    def get(self, name: str) -> SkillManifest | None:
        return self._manifests.get(name)

    def has(self, name: str) -> bool:
        return name in self._manifests

    # -------------------------------------------------------------------- tools
    def _load(self, name: str) -> list[BaseTool]:
        with self._lock:
            if name in self._tool_cache:
                return self._tool_cache[name]
        manifest = self._manifests.get(name)
        tools = load_bundled_tools(manifest) if manifest else []
        with self._lock:
            self._tool_cache[name] = tools
        return tools

    def tools_for(self, names: list[str], extra: list[str] | None = None) -> list[BaseTool]:
        """Return the bundled tools for ``names`` (plus optional ``extra`` skills).

        Unknown names are ignored.  Duplicates (by tool name) are removed.
        """
        requested = list(dict.fromkeys([*names, *(extra or [])]))
        collected: list[BaseTool] = []
        seen: set[str] = set()
        for name in requested:
            if not self.has(name):
                continue
            for tool in self._load(name):
                if tool.name in seen:
                    continue
                seen.add(tool.name)
                collected.append(tool)
        return collected

    def all_tools(self) -> list[BaseTool]:
        """Every bundled tool across all skills (used to build the ToolNode)."""
        return self.tools_for(self.names())

    # ------------------------------------------------------------------ context
    def render_active_skill_context(
        self, names: list[str], max_chars: int = 6000
    ) -> tuple[str, list[str]]:
        """Render injected instructions for the active skills.

        Returns ``(text, activated)`` where ``activated`` is the subset of
        ``names`` that actually exist.  Resources are appended, truncated to
        stay within ``max_chars`` overall.
        """
        activated = [n for n in dict.fromkeys(names) if self.has(n)]
        if not activated:
            return "", []

        per_skill = max(600, max_chars // len(activated))
        sections: list[str] = []
        for name in activated:
            manifest = self._manifests[name]
            budget = per_skill
            parts = [f"## Skill: {manifest.name}\n{manifest.body}".strip()]
            used = len(parts[0])
            for resource in manifest.resources:
                path = (manifest.directory / resource).resolve()
                if not path.is_file():
                    continue
                try:
                    content = path.read_text(encoding="utf-8").strip()
                except OSError:
                    continue
                remaining = budget - used
                if remaining <= 0:
                    break
                snippet = content[:remaining]
                parts.append(f"### {resource}\n{snippet}")
                used += len(snippet)
            sections.append("\n\n".join(parts))

        text = "\n\n".join(sections)
        if len(text) > max_chars:
            text = text[: max_chars - 20].rstrip() + "\n... [truncated]"
        return text, activated
