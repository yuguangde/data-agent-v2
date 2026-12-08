"""Unit tests for skill-archive parsing (no DB/MinIO contact)."""

from __future__ import annotations

import io
import zipfile

import pytest

from data_agent.config import Settings
from data_agent.platform.skills_store import SkillStore, SkillStoreError

MANIFEST = """---
name: demo-skill
description: A demo skill for tests.
---
# Demo
Do the thing.
"""


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_parse_markdown_manifest():
    store = SkillStore(Settings())
    upload = store._parse(MANIFEST.encode(), "demo.md", None, None)
    assert upload.name == "demo-skill"
    assert upload.description == "A demo skill for tests."


def test_parse_zip_with_nested_manifest():
    store = SkillStore(Settings())
    data = _zip({"demo/SKILL.md": MANIFEST, "demo/reference/x.md": "hi"})
    upload = store._parse(data, "demo.zip", None, "override desc")
    assert upload.name == "demo-skill"
    assert upload.description == "override desc"
    assert upload.file_name == "demo.zip"


def test_zip_without_manifest_is_rejected():
    store = SkillStore(Settings())
    data = _zip({"readme.txt": "nope"})
    with pytest.raises(SkillStoreError):
        store._parse(data, "bad.zip", None, None)


def test_unknown_extension_is_rejected():
    store = SkillStore(Settings())
    with pytest.raises(SkillStoreError):
        store._parse(b"hello", "skill.tar.gz", None, None)


def test_invalid_name_is_rejected():
    store = SkillStore(Settings())
    md = "---\nname: Bad Name\ndescription: x\n---\nbody\n"
    with pytest.raises(SkillStoreError):
        store._parse(md.encode(), "x.md", None, None)
