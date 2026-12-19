"""Archive restore (§16.3, C-436, C-437).

Fail-closed by construction. The order is fixed and every step is a gate:

1. the tar exists and is readable;
2. `manifest.json` parses and its `format_version` is supported;
3. **every** listed entry exists and its SHA-256 and byte count match;
4. counts are self-consistent with the contents actually present;
5. only then is the maintenance flag set and the swap started.

A failure at steps 1–4 changes nothing: no flag, no staging directory left
behind, no partial write (C-437). The C-388 merge semantics are **not yet
implemented**: this path currently replaces SQLite and merges photos, while
leaving Neo4j untouched. Do not present it as a complete C-388 restore.
Restoring an account that was deleted since the backup needs global and
per-account confirmation, which the admin API expresses as the typed
`confirm: "بازیابی"` global confirmation plus a list of per-account
administrator confirmations.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import re
import shutil
import sqlite3
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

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


def _entry_path(root: Path, raw_path: object) -> Path:
    """Resolve one manifest path without allowing traversal or symlink escapes."""
    if not isinstance(raw_path, str) or not raw_path:
        raise ArchiveError("مسیر فایل در manifest نامعتبر است.")
    relative = PurePosixPath(raw_path)
    if relative.is_absolute() or ".." in relative.parts or "\\" in raw_path:
        raise ArchiveError("مسیر فایل در manifest نامعتبر است.")
    path = (root / Path(*relative.parts)).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ArchiveError("مسیر فایل در manifest نامعتبر است.")
    return path


def _validate_sqlite_counts(db_path: Path, counts: dict) -> None:
    """Check the copied SQL rows, never the live database."""
    from apps.api.accounts.models import User
    from apps.api.comments.models import Comment
    from django.contrib.sessions.models import Session

    try:
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise ArchiveError("پایگاه‌داده‌ی بایگانی readable نیست.") from exc
    try:
        integrity = connection.execute("PRAGMA integrity_check").fetchall()
        if integrity != [("ok",)]:
            raise ArchiveError("یکپارچگی پایگاه‌داده‌ی بایگانی نامعتبر است.")
        for key, model in (("accounts", User), ("comments", Comment)):
            if key not in counts:
                raise ArchiveError(f"شمارش {key} در manifest نیست.")
            table = model._meta.db_table
            actual = connection.execute(
                f'SELECT count(*) FROM "{table}"'
            ).fetchone()[0]
            if counts[key] != actual:
                raise ArchiveError(f"شمارش {key} با بایگانی همخوان نیست.")
        session_table = Session._meta.db_table
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (session_table,),
        ).fetchone():
            if connection.execute(
                f'SELECT count(*) FROM "{session_table}"'
            ).fetchone()[0]:
                raise ArchiveError("نشست‌ها نباید در بایگانی باشند.")
    except sqlite3.Error as exc:
        raise ArchiveError("پایگاه‌داده‌ی بایگانی قابل خواندن نیست.") from exc
    finally:
        connection.close()


def validate_archive(tar_path: Path, workdir: Path) -> dict:
    """Extract and validate the complete archive before any restore write.

    Only regular files and directories are accepted.  Links, devices, absolute
    paths, traversal, duplicate members and unlisted payload files are rejected
    rather than being trusted because their digest happens to match.
    """
    workdir.mkdir(parents=True, exist_ok=True)
    root_workdir = workdir.resolve()
    if any(workdir.iterdir()):
        raise ArchiveError("پوشهٔ موقت بازیابی باید خالی باشد.")
    seen_members: set[str] = set()
    try:
        with tarfile.open(tar_path, "r") as archive:
            members = archive.getmembers()
            for member in members:
                name = member.name
                relative = PurePosixPath(name)
                canonical = relative.as_posix()
                if (
                    not name or relative.is_absolute() or ".." in relative.parts
                    or "\\" in name or canonical in seen_members
                    or canonical in ("", ".")
                    or not (member.isfile() or member.isdir())
                ):
                    raise ArchiveError("نام فایل داخل بایگانی نامعتبر است.")
                target = (workdir / Path(*relative.parts)).resolve()
                if not target.is_relative_to(root_workdir):
                    raise ArchiveError("نام فایل داخل بایگانی نامعتبر است.")
                seen_members.add(canonical)
            # Python 3.12+ applies the data filter; the manual member checks
            # above remain the fail-closed path on older supported runtimes.
            if "filter" in inspect.signature(archive.extractall).parameters:
                archive.extractall(workdir, filter="data")  # noqa: S202
            else:  # pragma: no cover - exercised on Python 3.11 test runners
                archive.extractall(workdir)  # noqa: S202 - members checked above
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ArchiveError("بایگانی readable نیست یا ساختار آن معتبر نیست.") from exc

    manifests = list(workdir.rglob(MANIFEST_NAME))
    if len(manifests) != 1:
        raise ArchiveError("فایل manifest پیدا نشد یا بیش از یکی است.")
    manifest_path = manifests[0].resolve()
    root = manifest_path.parent
    if root.parent.resolve() != root_workdir:
        raise ArchiveError("ساختار manifest در بایگانی نامعتبر است.")
    top_level = {
        path.relative_to(root_workdir).parts[0]
        for path in root_workdir.rglob("*")
    }
    if top_level != {root.name}:
        raise ArchiveError("بایگانی باید فقط یک پوشهٔ ریشه داشته باشد.")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ArchiveError("manifest بایگانی readable نیست.") from exc
    if not isinstance(manifest, dict) or manifest.get("format_version") != FORMAT_VERSION:
        raise ArchiveError("نسخه‌ی قالب بایگانی پشتیبانی نمی‌شود.")
    archive_id = manifest.get("archive_id")
    if not isinstance(archive_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", archive_id):
        raise ArchiveError("شناسه‌ی بایگانی در manifest نامعتبر است.")
    if root.name != archive_id:
        raise ArchiveError("شناسه‌ی manifest با پوشه‌ی بایگانی یکی نیست.")

    entries = manifest.get("entries")
    counts = manifest.get("counts")
    if not isinstance(entries, list) or not isinstance(counts, dict):
        raise ArchiveError("manifest بایگانی کامل نیست.")
    listed: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ArchiveError("ورودی manifest نامعتبر است.")
        path = _entry_path(root, entry.get("path"))
        relative = path.relative_to(root.resolve()).as_posix()
        if relative in listed:
            raise ArchiveError("یک فایل در manifest چند بار آمده است.")
        listed.add(relative)
        size = entry.get("bytes")
        digest = entry.get("sha256")
        if (
            not isinstance(size, int) or isinstance(size, bool) or size < 0
            or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
        ):
            raise ArchiveError(f"ورودی {relative} در manifest نامعتبر است.")
        if not path.is_file():
            raise ArchiveError(f"فایل {relative} در بایگانی نیست.")
        actual_digest, actual_size = _digest(path)
        if actual_digest != digest or actual_size != size:
            raise ArchiveError(f"فایل {relative} سالم نیست.")

    actual_files = {
        path.relative_to(root.resolve()).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path != manifest_path
    }
    if actual_files != listed:
        raise ArchiveError("فایل‌های بایگانی با فهرست manifest یکی نیستند.")
    for required in ("db/db.sqlite3", "graph/neo4j.dump"):
        if required not in actual_files:
            raise ArchiveError(f"فایل لازم {required} در بایگانی نیست.")

    for key, value in counts.items():
        if not isinstance(key, str) or not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ArchiveError("شمارش‌های manifest نامعتبر است.")
    if counts.get("photos") != sum(
        1 for path in (root / "photos").rglob("*") if path.is_file()
    ):
        raise ArchiveError("شمارش عکس‌ها با بایگانی همخوان نیست.")
    _validate_sqlite_counts(root / "db" / "db.sqlite3", counts)
    return manifest


def _deleted_accounts_requiring_confirmation(db_source: Path) -> set[str]:
    """Archived account ids which no longer have a current SQLite row."""
    from apps.api.accounts.models import User

    connection = sqlite3.connect(f"file:{db_source}?mode=ro", uri=True)
    try:
        table = User._meta.db_table
        archived = {
            str(row[0]) for row in connection.execute(f'SELECT id FROM "{table}"')
        }
    finally:
        connection.close()
    current = {str(value) for value in User.objects.values_list("id", flat=True)}
    return archived - current


def _check_deleted_account_confirmations(
    missing: set[str],
    global_confirmation: bool,
    confirmed_accounts,
) -> None:
    """Require the global phrase and a separate id for every deleted account."""
    if not missing:
        return
    if not isinstance(global_confirmation, bool) or not global_confirmation:
        raise ArchiveError(
            "برای بازیابی حساب‌های حذف‌شده، تایید سراسری لازم است."
        )
    if confirmed_accounts is None:
        confirmed = set()
    elif isinstance(confirmed_accounts, (str, bytes)):
        raise ArchiveError("تایید حساب‌های حذف‌شده نامعتبر است.")
    else:
        try:
            confirmed = {str(value) for value in confirmed_accounts}
        except TypeError as exc:
            raise ArchiveError("تایید حساب‌های حذف‌شده نامعتبر است.") from exc
    if not missing.issubset(confirmed):
        raise ArchiveError(
            "برای هر حساب حذف‌شده، تایید جداگانه‌ی مدیر لازم است."
        )


def restore_archive(
    archive_id: str,
    actor,
    restore_deleted_accounts: bool = False,
    confirmed_deleted_accounts=None,
) -> dict:
    """Validate, check confirmations, then swap. Returns an API summary."""
    tar_path = archive_path(archive_id)
    if tar_path is None:
        raise ArchiveError("بایگانی با این شناسه موجود نیست.")

    with tempfile.TemporaryDirectory(prefix="bbchi-restore-") as tmp:
        workdir = Path(tmp)
        manifest = validate_archive(tar_path, workdir)
        staged = workdir / manifest["archive_id"]
        db_source = staged / "db" / "db.sqlite3"
        if not db_source.is_file():
            raise ArchiveError("پایگاه‌داده در بایگانی نیست.")

        missing = _deleted_accounts_requiring_confirmation(db_source)
        _check_deleted_account_confirmations(
            missing, restore_deleted_accounts, confirmed_deleted_accounts
        )

        # Only now does anything change.
        _set_maintenance(True)
        try:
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

            # Graph loading is not implemented in this restore path.  Keep
            # maintenance raised and report that explicitly; do not claim the
            # dump was loaded or that post-load counts were verified.
            return {
                "archive_id": archive_id,
                "restored_counts": manifest.get("counts", {}),
                "graph_dump_present": (staged / "graph" / "neo4j.dump").is_file(),
                "maintenance_flag_still_set": True,
                "note": "گراف در این مسیر بارگذاری نشده است؛ پرچم نگهداری تا تکمیل بارگذاری گراف و بررسی readiness روشن می‌ماند.",
            }
        except Exception:
            _set_maintenance(True)                 # stay paused on any failure
            raise
