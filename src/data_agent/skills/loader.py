"""Discover ``SKILL.md`` folders and import their bundled tool modules."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import frontmatter
from langchain_core.tools import BaseTool

from .models import SkillManifest


class SkillLoadError(RuntimeError):
    """Raised when a skill folder is malformed."""


def _parse_manifest(skill_dir: Path) -> SkillManifest:
    skill_file = skill_dir / "SKILL.md"
    post = frontmatter.load(skill_file)
    metadata = dict(post.metadata)
    try:
        manifest = SkillManifest(
            **metadata,
            body=post.content.strip(),
            directory=skill_dir,
        )
    except Exception as exc:  # noqa: BLE001 - wrap pydantic errors with context
        raise SkillLoadError(f"invalid SKILL.md in {skill_dir}: {exc}") from exc
    return manifest


def load_manifest(
    skill_dir: Path, *, name: str | None = None, description: str | None = None
) -> SkillManifest:
    """Parse a skill folder, optionally overriding ``name``/``description``.

    Managed skills treat the database row as the source of truth for those two
    fields, while the body/tools/resources still come from the on-disk folder.
    """
    manifest = _parse_manifest(skill_dir)
    updates: dict[str, object] = {}
    if name is not None:
        updates["name"] = name
    if description is not None:
        updates["description"] = description
    return manifest.model_copy(update=updates) if updates else manifest


def discover_skills(skills_dir: Path) -> dict[str, SkillManifest]:
    """Scan ``skills_dir`` for ``*/SKILL.md`` and return a name->manifest map.

    Later duplicate names are rejected so the catalog stays unambiguous.
    """
    manifests: dict[str, SkillManifest] = {}
    if not skills_dir.is_dir():
        return manifests
    for skill_dir in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
        skill_file = skill_dir / "SKILL.md"
        if not skill_file.is_file():
            continue
        manifest = _parse_manifest(skill_dir)
        if manifest.name in manifests:
            raise SkillLoadError(f"duplicate skill name: {manifest.name}")
        manifests[manifest.name] = manifest
    return manifests


def _import_module(manifest: SkillManifest, entrypoint: str) -> ModuleType:
    module_path = (manifest.directory / entrypoint).resolve()
    if not module_path.is_file():
        raise SkillLoadError(f"skill '{manifest.name}' entrypoint not found: {entrypoint}")
    module_name = f"data_agent_skill_{manifest.name}_{module_path.stem}"
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise SkillLoadError(f"could not load skill module: {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def load_bundled_tools(manifest: SkillManifest) -> list[BaseTool]:
    """Import the skill's ``entrypoints`` and collect their ``@tool`` members.

    A module may expose an explicit ``TOOLS`` list; otherwise every module-level
    :class:`~langchain_core.tools.BaseTool` is collected.
    """
    tools: list[BaseTool] = []
    seen: set[str] = set()
    for entrypoint in manifest.entrypoints:
        module = _import_module(manifest, entrypoint)
        candidates = getattr(module, "TOOLS", None)
        if candidates is None:
            candidates = [v for v in vars(module).values() if isinstance(v, BaseTool)]
        for candidate in candidates:
            if not isinstance(candidate, BaseTool):
                raise SkillLoadError(
                    f"skill '{manifest.name}' entrypoint '{entrypoint}' exposes a "
                    f"non-tool in TOOLS: {candidate!r}"
                )
            if candidate.name in seen:
                continue
            seen.add(candidate.name)
            tools.append(candidate)

    if manifest.allowed_tools:
        allowed = set(manifest.allowed_tools)
        guarded = [t for t in tools if t.name in allowed]
        # Keep the declared tools even if they are base tools supplied elsewhere;
        # only drop bundled tools not covered by the allow-list.
        tools = guarded if guarded else tools

    return tools
