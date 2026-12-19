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
        # The backup API copies the whole database, including Django's session
        # table.  Sessions are explicitly outside the archive (C-435); remove
        # only the copy, never the live database.
        from django.contrib.sessions.models import Session

        session_table = Session._meta.db_table
        has_sessions = target.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (session_table,),
        ).fetchone()
        if has_sessions:
            # The table name comes from Django's own model metadata, never
            # from archive input; quote it before using it as an identifier.
            # DELETE alone can leave session bytes in SQLite free pages.
            target.execute("PRAGMA secure_delete=ON")
            target.execute(f'DELETE FROM "{session_table}"')
            target.commit()
            target.execute("VACUUM")
            target.commit()
    finally:
        target.close()
        source.close()


def _sqlite_counts(db_path: Path) -> dict[str, int]:
    """Count SQL rows in the consistent copy, not in the live database."""
    from apps.api.accounts.models import User
    from apps.api.comments.models import Comment

    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return {
            key: connection.execute(f'SELECT count(*) FROM "{model._meta.db_table}"').fetchone()[0]
            for key, model in (("accounts", User), ("comments", Comment))
        }
    finally:
        connection.close()


def _dump_graph(destination: Path) -> None:
    """Offline Neo4j Community dump (C-435).

    Community cannot dump a live server. The caller/operator must ensure the
    child is offline; this function does not stop it. A failed dump leaves the
    maintenance window raised rather than producing a marker-only archive.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    binary = shutil.which("neo4j-admin")
    if binary is None and Path("/opt/neo4j/bin/neo4j-admin").is_file():
        binary = "/opt/neo4j/bin/neo4j-admin"
    if binary is None:
        # An archive without its graph is not a full-data archive.  Never
        # turn a missing helper into a successful archive with a marker file.
        raise ArchiveError("neo4j-admin is required for a complete graph archive")
    try:
        subprocess.run(
            [
                binary, "database", "dump", "neo4j",
                f"--to-path={destination.parent}", "--overwrite-destination=true",
            ],
            check=True, capture_output=True, timeout=600,
        )
    except FileNotFoundError as exc:
        raise ArchiveError("neo4j-admin could not be executed") from exc
    except subprocess.CalledProcessError as exc:      # pragma: no cover - ops
        raise ArchiveError(
            f"neo4j-admin dump failed: {exc.stderr.decode(errors='replace')[:200]}"
        ) from exc
    if not destination.is_file():
        candidates = sorted(destination.parent.glob("*.dump"))
        if len(candidates) != 1:
            raise ArchiveError("neo4j-admin did not produce the expected graph dump")
        candidates[0].replace(destination)


def _copy_photos(destination: Path) -> None:
    source: Path = settings.MEDIA_ROOT
    if not source.exists():
        destination.mkdir(parents=True, exist_ok=True)
        return
    shutil.copytree(source, destination, dirs_exist_ok=True)


def create_archive(actor, keep_maintenance: bool = False) -> dict:
    """Build the archive; returns the manifest summary used by the API/CLI."""
    archive_id = timezone.now().strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    root: Path = settings.ARCHIVE_DIR / archive_id
    root.mkdir(parents=True, exist_ok=True)

    _set_maintenance(True)
    completed = False
    try:
        _copy_sqlite(root / "db" / "db.sqlite3")
        _dump_graph(root / "graph" / "neo4j.dump")
        _copy_photos(root / "photos")

        counts = {
            **_sqlite_counts(root / "db" / "db.sqlite3"),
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
            "path": str(tar_path),
            "bytes": size,
            "sha256": digest,
            "counts": counts,
            "expires_in_seconds": settings.ARCHIVE_TTL_SECONDS,
        }
        (settings.ARCHIVE_DIR / f"{archive_id}.json").write_text(
            json.dumps(summary, ensure_ascii=False), encoding="utf-8"
        )
        completed = True
    finally:
        # Never clear the write window after a failed export.  A successful
        # export clears it only when the graph is reachable again; if the dump
        # required an offline graph, the operator restarts it and clears the
        # window after the readiness probe instead.
        if completed and not keep_maintenance:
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
