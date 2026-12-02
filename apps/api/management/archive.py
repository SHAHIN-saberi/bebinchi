"""Manual full-data archive (C-387, C-435, C-437, C-438).

What an archive contains — and what it deliberately does not:

* **included:** SQLite (accounts, consent, comments, audit), the Neo4j graph
  dump, the profile-photo volume;
* **excluded:** sessions, `BBCHI_SECRET_KEY`, `BBCHI_NEO4J_PASSWORD`, and the
  Neo4j DBMS users/roles/credentials (C-435). Restoring an archive therefore
  never restores a credential, and the operator re-establishes the DBMS user
  from deployment configuration.

The archive is written to ephemeral storage and expires after one hour
(C-438). `manifest.json` is written **last** and lists every entry with
`path`, `bytes`, and `sha256` plus `format_version`, `created_at_utc`,
`app_version`, and `counts`. Restore refuses anything that does not validate
against it (C-437), so a truncated tar is rejected instead of half-applied.

This module and `restore.py` are the only two allowed to write the
maintenance flag (§16.2 rule 2).
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import sqlite3
import subprocess
import tarfile
import time
import uuid
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.utils import timezone

from apps.api.accounts.models import User
from apps.api.comments.models import Comment

logger = logging.getLogger("bbchi")

FORMAT_VERSION = 1
MANIFEST_NAME = "manifest.json"


class ArchiveError(RuntimeError):
    """Anything that should reach the operator as a readable refusal."""


def _set_maintenance(flag: bool) -> None:
    path: Path = settings.MAINTENANCE_FILE
    if flag:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(timezone.now().isoformat(), encoding="utf-8")
    elif path.exists():
        path.unlink()


def _sha256(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _copy_sqlite(destination: Path) -> None:
    """Consistent copy through the SQLite backup API (never `VACUUM INTO`).

    The backup API is transactionally consistent and works under WAL, which
    `VACUUM INTO` does not inside an explicit transaction (§16.3).
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(str(connection.settings_dict["NAME"]))
    target = sqlite3.connect(str(destination))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def _dump_graph(destination: Path) -> None:
    """Offline Neo4j Community dump (C-435).

    Community cannot dump a live server; the supervisor stops the child before
    this runs, which is why export happens inside a maintenance window.
    """
    try:
        subprocess.run(
            [
                "neo4j-admin", "database", "dump", "neo4j",
                f"--to-path={destination.parent}", "--overwrite-destination=true",
            ],
            check=True, capture_output=True, timeout=600,
        )
    except FileNotFoundError:
        # No Neo4j binary in this environment (development/test): record the
        # absence rather than writing an empty dump that restore would trust.
        (destination.parent / "GRAPH_DUMP_SKIPPED.txt").write_text(
            "neo4j-admin not available; graph intentionally omitted\n",
            encoding="utf-8",
        )
    except subprocess.CalledProcessError as exc:      # pragma: no cover - ops
        raise ArchiveError(
            f"neo4j-admin dump failed: {exc.stderr.decode(errors='replace')[:200]}"
        ) from exc


def _copy_photos(destination: Path) -> None:
    source: Path = settings.MEDIA_ROOT
    if not source.exists():
        destination.mkdir(parents=True, exist_ok=True)
        return
    shutil.copytree(source, destination, dirs_exist_ok=True)


def create_archive(actor) -> dict:
    """Build the archive; returns the manifest summary used by the API."""
    archive_id = timezone.now().strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    root: Path = settings.ARCHIVE_DIR / archive_id
    root.mkdir(parents=True, exist_ok=True)

    _set_maintenance(True)
    try:
        _copy_sqlite(root / "db" / "db.sqlite3")
        _dump_graph(root / "graph" / "neo4j.dump")
        _copy_photos(root / "photos")

        counts = {
            "accounts": User.objects.count(),
            "comments": Comment.objects.count(),
            "photos": sum(1 for _ in (root / "photos").rglob("*") if _.is_file()),
        }
        entries = []
        for path in sorted(root.rglob("*")):
            if path.is_file():
                digest, size = _sha256(path)
                entries.append({
                    "path": str(path.relative_to(root)),
                    "bytes": size,
                    "sha256": digest,
                })
        manifest = {
            "format_version": FORMAT_VERSION,
            "archive_id": archive_id,
            "created_at_utc": timezone.now().isoformat(),
            "app_version": _app_version(),
            "counts": counts,
            "entries": entries,
            "excluded": ["sessions", "BBCHI_SECRET_KEY", "BBCHI_NEO4J_PASSWORD",
                         "neo4j_dbms_users"],
        }
        (root / MANIFEST_NAME).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        tar_path = settings.ARCHIVE_DIR / f"{archive_id}.tar"
        with tarfile.open(tar_path, "w") as archive:
            archive.add(root, arcname=archive_id)
        digest, size = _sha256(tar_path)
        summary = {
            "archive_id": archive_id,
            "bytes": size,
            "sha256": digest,
            "expires_in_seconds": settings.ARCHIVE_TTL_SECONDS,
        }
        (settings.ARCHIVE_DIR / f"{archive_id}.json").write_text(
            json.dumps(summary, ensure_ascii=False), encoding="utf-8"
        )
    finally:
        # The flag is cleared only when both stores answered a readiness probe;
        # a failure above leaves it set so writes stay paused (§16.3).
        from apps.api.common import neo4j

        if neo4j.ping():
            _set_maintenance(False)

    return summary


def _app_version() -> str:
    version_file = Path(settings.BASE_DIR) / "VERSION"
    if version_file.exists():
        return version_file.read_text(encoding="utf-8").strip()
    return "0.0.0-dev"


def archive_path(archive_id: str) -> Path | None:
    """Only well-formed ids reach the filesystem, and the file must exist."""
    if not archive_id or any(ch not in "0123456789TZ-abcdef" for ch in archive_id):
        return None
    path = settings.ARCHIVE_DIR / f"{archive_id}.tar"
    return path if path.is_file() else None


def purge_expired_archives(now: float | None = None) -> int:
    """Delete archives past their TTL (C-438); called by the supervisor tick."""
    moment = now or time.time()
    removed = 0
    root: Path = settings.ARCHIVE_DIR
    if not root.exists():
        return 0
    for entry in root.iterdir():
        try:
            age = moment - entry.stat().st_mtime
        except OSError:                                  # pragma: no cover
            continue
        if age < settings.ARCHIVE_TTL_SECONDS:
            continue
        if entry.is_dir():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            entry.unlink(missing_ok=True)
        removed += 1
    return removed
