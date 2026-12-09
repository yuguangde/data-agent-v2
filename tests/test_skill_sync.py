"""Skill sync: pull skill archives from the store into the skills dir.

No DB/MinIO contact — a fake storage and a monkeypatched row query are injected.
"""

from __future__ import annotations

import io
import zipfile
from types import SimpleNamespace

from data_agent.config import Settings
from data_agent.platform import skill_sync as sync_mod
from data_agent.platform.skill_sync import SkillSyncService

MANIFEST = """---
name: demo
description: A demo skill.
---
# Demo
body
"""


class FakeStorage:
    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = objects

    def ensure_bucket(self) -> None:
        pass

    def get_bytes(self, key: str) -> bytes:
        return self.objects[key]


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _row(name, *, enabled=True, path="skills/k.zip", desc="desc", file_name="k.zip"):
    return SimpleNamespace(
        name=name, enabled=enabled, skill_path=path, description=desc, file_name=file_name
    )


def _service(tmp_path, rows, objects, monkeypatch):
    service = SkillSyncService(
        Settings(_env_file=None, skills_dir=str(tmp_path)), FakeStorage(objects)
    )
    monkeypatch.setattr(sync_mod, "list_skill_rows", lambda settings: rows)
    return service


def test_no_rows_falls_back_to_disk(tmp_path, monkeypatch):
    service = _service(tmp_path, [], {}, monkeypatch)
    result = service.sync()
    assert result.managed is False
    assert result.catalog == {}
    assert result.changed is False


def test_markdown_manifest_materialized(tmp_path, monkeypatch):
    service = _service(
        tmp_path,
        [_row("demo", path="skills/demo.md", desc="A demo skill.", file_name="demo.md")],
        {"skills/demo.md": MANIFEST.encode()},
        monkeypatch,
    )
    result = service.sync()
    assert result.managed is True
    assert result.changed is True
    assert result.catalog == {"demo": "A demo skill."}
    assert (tmp_path / "demo" / "SKILL.md").read_text() == MANIFEST


def test_nested_zip_extracted(tmp_path, monkeypatch):
    data = _zip({"demo/SKILL.md": MANIFEST, "demo/tools.py": "x = 1\n"})
    service = _service(tmp_path, [_row("demo", desc="d")], {"skills/k.zip": data}, monkeypatch)
    result = service.sync()
    assert result.changed is True
    assert (tmp_path / "demo" / "SKILL.md").is_file()
    assert (tmp_path / "demo" / "tools.py").is_file()


def test_same_archive_is_a_noop(tmp_path, monkeypatch):
    data = _zip({"demo/SKILL.md": MANIFEST})
    service = _service(tmp_path, [_row("demo")], {"skills/k.zip": data}, monkeypatch)
    assert service.sync().changed is True
    assert service.sync().changed is False


def test_zip_slip_is_rejected(tmp_path, monkeypatch):
    data = _zip({"demo/SKILL.md": MANIFEST, "demo/../../evil.txt": "pwn"})
    service = _service(tmp_path, [_row("demo")], {"skills/k.zip": data}, monkeypatch)
    result = service.sync()
    # The bad skill is skipped; nothing escapes the skills dir.
    assert result.changed is False
    assert not (tmp_path / "demo").exists()
    assert not (tmp_path.parent / "evil.txt").exists()


def test_disabled_rows_are_not_materialized_or_listed(tmp_path, monkeypatch):
    data = _zip({"demo/SKILL.md": MANIFEST})
    service = _service(
        tmp_path, [_row("demo", enabled=False)], {"skills/k.zip": data}, monkeypatch
    )
    result = service.sync()
    assert result.managed is True
    assert result.catalog == {}
    assert not (tmp_path / "demo").exists()


async def test_scheduler_registers_interval_job():
    from types import SimpleNamespace

    from data_agent.config import Settings
    from data_agent.skill_runtime import SKILL_SYNC_JOB_ID, start_skill_scheduler

    app = SimpleNamespace(
        state=SimpleNamespace(settings=Settings(_env_file=None, skill_sync_interval_seconds=60))
    )
    scheduler = start_skill_scheduler(app)
    try:
        jobs = scheduler.get_jobs()
        assert [j.id for j in jobs] == [SKILL_SYNC_JOB_ID]
        assert jobs[0].trigger.interval.total_seconds() == 60
    finally:
        scheduler.shutdown(wait=False)
