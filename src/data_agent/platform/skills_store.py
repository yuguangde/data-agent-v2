"""Service layer for uploading and managing skills.

A skill is uploaded as either a ``.zip`` archive containing a ``SKILL.md`` (the
folder's manifest/instructions and optionally bundled tools/resources) or a
standalone ``.md`` manifest. The original bytes are persisted to MinIO and the
metadata row to PostgreSQL. Validation here is deliberately conservative: we only
*read* the manifest — uploaded Python entrypoints are never imported.
"""

from __future__ import annotations

import zipfile
from io import BytesIO
from pathlib import PurePosixPath

import frontmatter

from ..config import Settings
from .db import (
    delete_skill_row,
    find_skill_by_name,
    get_skill_row,
    insert_skill_row,
    list_skill_rows,
    set_skill_enabled,
)
from .ids import next_id
from .models import ManagedSkill, SkillUpload
from .storage import MinioStorage

_MAX_UNCOMPRESSED = 25 * 1024 * 1024  # 25 MiB
_MAX_MEMBERS = 2000


class SkillStoreError(Exception):
    """Raised for invalid uploads or store failures (maps to HTTP 4xx)."""


def _read_manifest_text(data: bytes, file_name: str) -> str:
    lowered = file_name.lower()
    if lowered.endswith(".md"):
        return data.decode("utf-8")
    if lowered.endswith(".zip"):
        try:
            with zipfile.ZipFile(BytesIO(data)) as zf:
                infos = [i for i in zf.infolist() if not i.is_dir()]
                if len(infos) > _MAX_MEMBERS:
                    raise SkillStoreError("archive has too many files")
                if sum(i.file_size for i in infos) > _MAX_UNCOMPRESSED:
                    raise SkillStoreError("archive is too large when uncompressed")
                manifests = [i for i in infos if PurePosixPath(i.filename).name == "SKILL.md"]
                if len(manifests) != 1:
                    raise SkillStoreError(
                        "archive must contain exactly one SKILL.md at its root or a single folder"
                    )
                return zf.read(manifests[0]).decode("utf-8")
        except zipfile.BadZipFile as exc:
            raise SkillStoreError("uploaded file is not a valid zip archive") from exc
    raise SkillStoreError("skill must be a .zip archive or a .md manifest")


def _content_type(file_name: str) -> str:
    if file_name.lower().endswith(".md"):
        return "text/markdown; charset=utf-8"
    return "application/zip"


class SkillStore:
    def __init__(self, settings: Settings, storage: MinioStorage | None = None) -> None:
        self.settings = settings
        self.storage = storage or MinioStorage(settings)

    def _parse(
        self, data: bytes, file_name: str, name: str | None, description: str | None
    ) -> SkillUpload:
        text = _read_manifest_text(data, file_name)
        post = frontmatter.loads(text)
        meta = dict(post.metadata)

        resolved_name = (name or meta.get("name") or "").strip()
        resolved_desc = description if description is not None else str(meta.get("description", ""))
        try:
            return SkillUpload(
                name=resolved_name,
                description=resolved_desc,
                file_name=file_name,
            )
        except Exception as exc:  # noqa: BLE001 - surface pydantic detail as 4xx
            raise SkillStoreError(
                f"invalid skill metadata (name must match ^[a-z0-9-]+$): {exc}"
            ) from exc

    def upload(
        self,
        data: bytes,
        *,
        file_name: str,
        name: str | None = None,
        description: str | None = None,
        enabled: bool = True,
    ) -> ManagedSkill:
        if not data:
            raise SkillStoreError("uploaded file is empty")
        upload = self._parse(data, file_name, name, description)

        if find_skill_by_name(self.settings, upload.name) is not None:
            raise SkillStoreError(f"skill name already exists: {upload.name}")

        skill_id = next_id()
        safe_file = PurePosixPath(file_name).name or "skill.zip"
        key = f"skills/{upload.name}/{skill_id}/{safe_file}"

        stored = self.storage.put_bytes(key, data, _content_type(file_name))
        try:
            row = insert_skill_row(
                self.settings,
                skill_id=skill_id,
                name=upload.name,
                skill_path=stored,
                description=upload.description,
                enabled=enabled,
                file_name=safe_file,
            )
        except Exception:
            self.storage.remove(stored)  # avoid orphaned object on DB failure
            raise
        return ManagedSkill.model_validate(row)

    def list(self, *, enabled: bool | None = None) -> list[ManagedSkill]:
        return [
            ManagedSkill.model_validate(row)
            for row in list_skill_rows(self.settings, enabled=enabled)
        ]

    def get(self, skill_id: int) -> ManagedSkill | None:
        row = get_skill_row(self.settings, skill_id)
        return ManagedSkill.model_validate(row) if row else None

    def set_enabled(self, skill_id: int, enabled: bool) -> ManagedSkill | None:
        row = set_skill_enabled(self.settings, skill_id, enabled)
        return ManagedSkill.model_validate(row) if row else None

    def delete(self, skill_id: int) -> ManagedSkill | None:
        row = delete_skill_row(self.settings, skill_id)
        if row is None:
            return None
        if row.skill_path:
            self.storage.remove(row.skill_path)
        return ManagedSkill.model_validate(row)

    def download(self, skill_id: int) -> tuple[bytes, str, str]:
        row = get_skill_row(self.settings, skill_id)
        if row is None:
            raise SkillStoreError(f"unknown skill id: {skill_id}")
        if not row.skill_path:
            raise SkillStoreError(f"skill {skill_id} has no stored file")
        data = self.storage.get_bytes(row.skill_path)
        file_name = row.file_name or "skill.zip"
        return data, file_name, _content_type(file_name)


__all__ = ["SkillStore", "SkillStoreError"]
