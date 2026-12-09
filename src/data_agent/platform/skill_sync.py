"""Pull enabled skills from the skill store (MinIO) into the local skills dir.

The database is the source of truth for *which* skills exist and how they are
described; this service materialises each enabled skill's archive onto disk so
the loader can import its instructions and bundled tools. It is meant to be run
periodically (and once at startup), so it must be idempotent and cheap when
nothing changed.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import zipfile
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path, PurePosixPath

from ..config import Settings
from .db import list_skill_rows
from .storage import MinioStorage

logger = logging.getLogger(__name__)

_MAX_UNCOMPRESSED = 25 * 1024 * 1024  # 25 MiB
_MAX_MEMBERS = 2000
_HASH_FILE = ".sync-hash"


class SkillSyncError(RuntimeError):
    """Raised when a skill archive is malformed or unsafe to extract."""


@dataclass
class SyncResult:
    """Outcome of one sync pass."""

    # enabled skills as ``{name: description}`` (the authoritative catalog)
    catalog: dict[str, str] = field(default_factory=dict)
    # whether the store has any rows at all; False → fall back to disk discovery
    managed: bool = False
    # whether any on-disk skill folder was created/updated this pass
    changed: bool = False


def _is_zip(file_name: str | None, data: bytes) -> bool:
    if (file_name or "").lower().endswith(".zip"):
        return True
    return data[:2] == b"PK"


class SkillSyncService:
    def __init__(
        self, settings: Settings, storage: MinioStorage | None = None
    ) -> None:
        self.settings = settings
        self.storage = storage or MinioStorage(settings)
        self.skills_dir = settings.resolve(settings.skills_dir)

    # ------------------------------------------------------------------ public
    def sync(self) -> SyncResult:
        """Download and extract every enabled skill. Never raises for one skill."""
        rows = list_skill_rows(self.settings)
        if not rows:
            # No managed skills yet: let the caller keep discovering the disk.
            return SyncResult(catalog={}, managed=False, changed=False)

        enabled = {r.name: (r.description or "") for r in rows if r.enabled}
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.storage.ensure_bucket()
        except Exception as exc:  # noqa: BLE001 - keep serving the catalog
            logger.warning("skill sync: object storage unavailable: %s", exc)
            return SyncResult(catalog=enabled, managed=True, changed=False)

        changed = False
        for row in rows:
            if not row.enabled or not row.skill_path:
                continue
            try:
                data = self.storage.get_bytes(row.skill_path)
                if self._materialize(row.name, data, row.file_name):
                    changed = True
            except Exception as exc:  # noqa: BLE001 - one bad skill must not abort
                logger.warning("skill sync failed for %r: %s", row.name, exc)
        return SyncResult(catalog=enabled, managed=True, changed=changed)

    # ----------------------------------------------------------------- helpers
    def _materialize(self, name: str, data: bytes, file_name: str | None) -> bool:
        """Write one skill into ``skills_dir/<name>``; return True if it changed."""
        target = self.skills_dir / name
        digest = hashlib.sha256(data).hexdigest()
        hash_file = target / _HASH_FILE
        if (target / "SKILL.md").is_file() and hash_file.is_file():
            try:
                if hash_file.read_text(encoding="utf-8").strip() == digest:
                    return False
            except OSError:
                pass

        if _is_zip(file_name, data):
            self._extract_zip(data, target)
        else:
            target.mkdir(parents=True, exist_ok=True)
            (target / "SKILL.md").write_bytes(data)
        hash_file.write_text(digest, encoding="utf-8")
        return True

    def _extract_zip(self, data: bytes, target: Path) -> None:
        """Safely extract an archive whose contents live under a single folder."""
        try:
            zf = zipfile.ZipFile(BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise SkillSyncError("not a valid zip archive") from exc

        with zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
            if len(infos) > _MAX_MEMBERS:
                raise SkillSyncError("archive has too many files")
            if sum(i.file_size for i in infos) > _MAX_UNCOMPRESSED:
                raise SkillSyncError("archive is too large when uncompressed")
            manifests = [i for i in infos if PurePosixPath(i.filename).name == "SKILL.md"]
            if len(manifests) != 1:
                raise SkillSyncError("archive must contain exactly one SKILL.md")
            base = PurePosixPath(manifests[0].filename).parent

            tmp = target.parent / f".{target.name}.sync-tmp"
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            tmp_root = tmp.resolve()
            try:
                for info in infos:
                    src_path = PurePosixPath(info.filename)
                    if ".." in src_path.parts:
                        raise SkillSyncError(f"unsafe path in archive: {info.filename!r}")
                    rel = src_path if base == PurePosixPath(".") else _relative(src_path, base)
                    if rel is None:
                        continue  # sibling of the skill folder
                    dest = (tmp / rel.as_posix()).resolve()
                    if dest != tmp_root and tmp_root not in dest.parents:
                        raise SkillSyncError(f"unsafe path in archive: {info.filename!r}")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out)
                shutil.rmtree(target, ignore_errors=True)
                tmp.rename(target)
            except Exception:
                shutil.rmtree(tmp, ignore_errors=True)
                raise


def _relative(path: PurePosixPath, base: PurePosixPath) -> PurePosixPath | None:
    try:
        return path.relative_to(base)
    except ValueError:
        return None


__all__ = ["SkillSyncService", "SkillSyncError", "SyncResult"]
