"""Skill discovery, catalog, lazy tool loading and context rendering."""

from __future__ import annotations

from pathlib import Path

from data_agent.skills.loader import discover_skills
from data_agent.skills.registry import SkillRegistry

SKILLS = Path(__file__).resolve().parent.parent / "skills"


BUILTINS = {"sql-analysis", "pandas-profiling", "data-quality"}


def test_discover_builtin_skills():
    # ``skills/`` is runtime-managed (sync may add more), so only assert the
    # built-ins are present rather than an exact set.
    manifests = discover_skills(SKILLS)
    assert BUILTINS <= set(manifests)


def test_catalog_is_cheap():
    reg = SkillRegistry(SKILLS)
    entries = {c["name"]: c["description"] for c in reg.catalog()}
    assert BUILTINS <= set(entries)
    assert entries["sql-analysis"]
    assert entries["pandas-profiling"]
    assert entries["data-quality"]


def test_bundled_tools_load_on_demand():
    reg = SkillRegistry(SKILLS)
    tools = reg.tools_for(["pandas-profiling"])
    names = {t.name for t in tools}
    assert "profile_frame" in names


def test_context_renders_body_and_unknowns_dropped():
    reg = SkillRegistry(SKILLS)
    text, activated = reg.render_active_skill_context(
        ["sql-analysis", "does-not-exist"], max_chars=6000
    )
    assert activated == ["sql-analysis"]
    assert "SQL Analysis" in text


def test_catalog_metadata_is_the_source_of_truth():
    reg = SkillRegistry(SKILLS, catalog={"sql-analysis": "DB description"})
    catalog = reg.catalog()
    assert catalog == [{"name": "sql-analysis", "description": "DB description"}]
    # A skill on disk but absent from the metadata is not available.
    assert reg.has("pandas-profiling") is False
    assert reg.tools_for(["pandas-profiling"]) == []


def test_empty_catalog_means_no_skills():
    reg = SkillRegistry(SKILLS, catalog={})
    assert reg.catalog() == []
    assert reg.names() == []


def test_reload_reflects_catalog_changes():
    reg = SkillRegistry(SKILLS, catalog={"sql-analysis": "a"})
    assert reg.names() == ["sql-analysis"]
    reg.set_catalog({"pandas-profiling": "b"})
    assert reg.names() == ["pandas-profiling"]
    assert reg.catalog() == [{"name": "pandas-profiling", "description": "b"}]
