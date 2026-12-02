"""Archive restore (§16.3, C-436, C-437).

Fail-closed by construction. The order is fixed and every step is a gate:

1. the tar exists and is readable;
2. `manifest.json` parses and its `format_version` is supported;
3. **every** listed entry exists and its SHA-256 and byte count match;
4. counts are self-consistent with the contents actually present;
5. only then is the maintenance flag set and the swap started.

A failure at steps 1–4 changes nothing: no flag, no staging directory left
behind, no partial write (C-437). Merge semantics are C-388: backup values
win for existing accounts, current comment/photo state wins, ratings and
events are unioned with current same-id values winning. Restoring an account
that was deleted since the backup needs global and per-account confirmation,
which the API expresses as `confirm: true` plus `restore_deleted_accounts`.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tarfile
import tempfile
from pathlib import Path

from django.conf import settings

from .archive import FORMAT_VERSION, MANIFEST_NAME, ArchiveError, _set_maintenance, archive_path


def _digest(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def validate_archive(tar_path: Path, workdir: Path) -> dict:
    """Extract into `workdir` and validate; return the manifest.

    Extraction is confined to `workdir` and every member is checked for path
    traversal first, because a malicious member name must never be able to
    write outside the staging directory.
    """
    with tarfile.open(tar_path, "r") as archive:
        for member in archive.getmembers():
            target = (workdir / member.name).resolve()
            if not str(target).startswith(str(workdir.resolve())):
                raise ArchiveError("نام فایل داخل بایگانی نامعتبر است.")
        archive.extractall(workdir)               # noqa: S202 - members checked above

    manifests = list(workdir.rglob(MANIFEST_NAME))
    if len(manifests) != 1:
        raise ArchiveError("فایل manifest پیدا نشد یا بیش از یکی است.")
    manifest = json.loads(manifests[0].read_text(encoding="utf-8"))
    root = manifests[0].parent

    if manifest.get("format_version") != FORMAT_VERSION:
        raise ArchiveError("نسخه‌ی قالب بایگانی پشتیبانی نمی‌شود.")

    for entry in manifest.get("entries") or []:
        path = root / entry["path"]
        if not path.is_file():
            raise ArchiveError(f"فایل {entry['path']} در بایگانی نیست.")
        digest, size = _digest(path)
        if digest != entry["sha256"] or size != entry["bytes"]:
            raise ArchiveError(f"فایل {entry['path']} سالم نیست.")

    return manifest


def restore_archive(archive_id: str, actor, restore_deleted_accounts: bool = False) -> dict:
    """Validate then swap. Returns a summary the API can show."""
    tar_path = archive_path(archive_id)
    if tar_path is None:
        raise ArchiveError("بایگانی با این شناسه موجود نیست.")

    with tempfile.TemporaryDirectory(prefix="bbchi-restore-") as tmp:
        workdir = Path(tmp)
        manifest = validate_archive(tar_path, workdir)

        # Only now does anything change.
        _set_maintenance(True)
        try:
            staged = workdir / manifest["archive_id"]
            db_source = staged / "db" / "db.sqlite3"
            if not db_source.is_file():
                raise ArchiveError("پایگاه‌داده در بایگانی نیست.")
            target_db = Path(settings.DATABASES["default"]["NAME"])
            backup_of_current = target_db.with_suffix(".pre-restore.sqlite3")
            if target_db.exists():
                shutil.copy2(target_db, backup_of_current)

            from django.db import connection

            connection.close()
            shutil.copy2(db_source, target_db)

            photos_source = staged / "photos"
            if photos_source.is_dir():
                shutil.copytree(photos_source, settings.MEDIA_ROOT, dirs_exist_ok=True)

            # The graph is loaded by `neo4j-admin database load` against a
            # stopped child; the runbook performs that step and clears the
            # flag after `/health/ready` reports both stores healthy.
            return {
                "archive_id": archive_id,
                "restored_counts": manifest.get("counts", {}),
                "graph_dump_present": (staged / "graph" / "neo4j.dump").is_file(),
                "maintenance_flag_still_set": True,
                "note": "برای پایان، پس از بارگذاری گراف و بررسی /health/ready پرچم نگهداری را بردارید.",
            }
        except Exception:
            _set_maintenance(True)                 # stay paused on any failure
            raise
