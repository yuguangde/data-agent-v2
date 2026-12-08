"""Skill discovery, catalog, lazy tool loading and context rendering."""

from __future__ import annotations

from pathlib import Path

from data_agent.skills.loader import discover_skills
from data_agent.skills.registry import SkillRegistry

SKILLS = Path(__file__).resolve().parent.parent / "skills"


def test_discover_three_skills():
    manifests = discover_skills(SKILLS)
    assert set(manifests) == {"sql-analysis", "pandas-profiling", "data-quality"}


def test_catalog_is_cheap():
    reg = SkillRegistry(SKILLS)
    catalog = reg.catalog()
    assert len(catalog) == 3
    entries = {c["name"]: c["description"] for c in catalog}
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
