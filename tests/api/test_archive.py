"""Archive integrity and fail-closed maintenance tests (§16.3, C-437)."""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import tarfile

import pytest
from django.contrib.sessions.models import Session
from django.utils import timezone

from apps.api.management import archive, restore

pytestmark = pytest.mark.django_db


def test_sqlite_copy_excludes_sessions_without_touching_live_rows(tmp_path):
    Session.objects.create(
        session_key="live-session",
        session_data="encoded-test-session",
        expire_date=timezone.now() + timezone.timedelta(days=1),
    )
    destination = tmp_path / "db" / "db.sqlite3"

    archive._copy_sqlite(destination)

    copied = sqlite3.connect(destination)
    try:
        session_table = Session._meta.db_table
        assert copied.execute(
            f'SELECT count(*) FROM "{session_table}"'
        ).fetchone()[0] == 0
    finally:
        copied.close()
    assert Session.objects.filter(session_key="live-session").exists()
    # Row deletion alone is insufficient: secure_delete + VACUUM must remove
    # the session values from free pages in the archived file as well.
    archived_bytes = destination.read_bytes()
    assert b"live-session" not in archived_bytes
    assert b"encoded-test-session" not in archived_bytes


@pytest.mark.parametrize("keep_maintenance", [False, True])
def test_created_archive_manifest_passes_validator(
    tmp_path, settings, monkeypatch, keep_maintenance
):
    settings.ARCHIVE_DIR = tmp_path / "archives"
    settings.MAINTENANCE_FILE = tmp_path / "maintenance.flag"
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.MEDIA_ROOT.mkdir()
    (settings.MEDIA_ROOT / "one.jpg").write_bytes(b"photo")

    def fake_dump(destination):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"synthetic-graph-dump")

    monkeypatch.setattr(archive, "_dump_graph", fake_dump)
    from apps.api.common import neo4j
    monkeypatch.setattr(neo4j, "ping", lambda: True)

    summary = archive.create_archive(
        actor=None, keep_maintenance=keep_maintenance
    )
    tar_path = settings.ARCHIVE_DIR / f"{summary['archive_id']}.tar"
    manifest = restore.validate_archive(tar_path, tmp_path / "verify-created")

    assert summary["path"] == str(tar_path)
    assert summary["counts"] == manifest["counts"]
    assert manifest["counts"]["photos"] == 1
    assert settings.MAINTENANCE_FILE.exists() is keep_maintenance


def test_failed_export_leaves_maintenance_raised(tmp_path, settings, monkeypatch):
    settings.ARCHIVE_DIR = tmp_path / "archives"
    settings.MAINTENANCE_FILE = tmp_path / "maintenance.flag"

    def fail_copy(_destination):
        raise archive.ArchiveError("synthetic export failure")

    monkeypatch.setattr(archive, "_copy_sqlite", fail_copy)
    with pytest.raises(archive.ArchiveError):
        archive.create_archive(actor=None)

    assert settings.MAINTENANCE_FILE.exists()


def _make_archive(tmp_path, archived_user=None):
    """Build a small, structurally complete archive using the test database."""
    archive_id = "20261218T000000Z-abc123"
    root = tmp_path / "stage" / archive_id
    (root / "db").mkdir(parents=True)
    (root / "graph").mkdir()
    (root / "photos").mkdir()
    archive._copy_sqlite(root / "db" / "db.sqlite3")
    (root / "graph" / "neo4j.dump").write_bytes(b"synthetic-graph-dump")
    (root / "photos" / "one.jpg").write_bytes(b"photo")

    connection = sqlite3.connect(root / "db" / "db.sqlite3")
    try:
        if archived_user is not None:
            connection.execute(
                """
                INSERT INTO accounts_user (
                    id, email, password, last_login, is_superuser, display_name,
                    age_years, role, personalization_opt_in,
                    personalization_consent_at, is_active, is_staff, date_joined
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(archived_user.id), archived_user.email, archived_user.password,
                    archived_user.last_login, int(archived_user.is_superuser),
                    archived_user.display_name, archived_user.age_years,
                    archived_user.role, int(archived_user.personalization_opt_in),
                    archived_user.personalization_consent_at,
                    int(archived_user.is_active), int(archived_user.is_staff),
                    archived_user.date_joined,
                ),
            )
            connection.commit()
        counts = {
            "accounts": connection.execute("SELECT count(*) FROM accounts_user").fetchone()[0],
            "comments": connection.execute("SELECT count(*) FROM comments_comment").fetchone()[0],
            "photos": 1,
        }
    finally:
        connection.close()
    entries = []
    for path in sorted(root.rglob("*")):
        if path.is_file():
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            entries.append({
                "path": path.relative_to(root).as_posix(),
                "bytes": path.stat().st_size,
                "sha256": digest,
            })
    manifest = {
        "format_version": archive.FORMAT_VERSION,
        "archive_id": archive_id,
        "counts": counts,
        "entries": entries,
    }
    (root / archive.MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    tar_path = tmp_path / f"{archive_id}.tar"
    with tarfile.open(tar_path, "w") as output:
        output.add(root, arcname=archive_id)
    return tar_path, root


def _rewrite_tar(tar_path, root, archive_id):
    with tarfile.open(tar_path, "w") as output:
        output.add(root, arcname=archive_id)


def test_validate_archive_accepts_consistent_complete_archive(tmp_path):
    tar_path, _ = _make_archive(tmp_path)
    manifest = restore.validate_archive(tar_path, tmp_path / "verify")
    assert manifest["archive_id"].endswith("abc123")


def test_validate_archive_rejects_changed_payload_before_restore(tmp_path):
    tar_path, root = _make_archive(tmp_path)
    (root / "photos" / "one.jpg").write_bytes(b"changed")
    _rewrite_tar(tar_path, root, "20261218T000000Z-abc123")
    with pytest.raises(archive.ArchiveError):
        restore.validate_archive(tar_path, tmp_path / "verify")


def test_validate_archive_rejects_unlisted_files_and_traversal(tmp_path):
    tar_path, root = _make_archive(tmp_path)
    (root / "unlisted.txt").write_text("not covered by the manifest", encoding="utf-8")
    _rewrite_tar(tar_path, root, "20261218T000000Z-abc123")
    with pytest.raises(archive.ArchiveError):
        restore.validate_archive(tar_path, tmp_path / "verify-unlisted")

    evil = tmp_path / "evil.tar"
    with tarfile.open(evil, "w") as output:
        member = tarfile.TarInfo("../escape.txt")
        payload = b"escape"
        member.size = len(payload)
        output.addfile(member, io.BytesIO(payload))
    with pytest.raises(archive.ArchiveError):
        restore.validate_archive(evil, tmp_path / "verify-traversal")
    assert not (tmp_path / "escape.txt").exists()


def test_archive_rejects_duplicate_canonical_paths_and_extra_roots(tmp_path):
    tar_path, root = _make_archive(tmp_path)
    archive_id = "20261218T000000Z-abc123"
    payload = (root / "photos" / "one.jpg").read_bytes()
    with tarfile.open(tar_path, "w") as output:
        for path in sorted(root.rglob("*")):
            if path.is_file():
                output.add(path, arcname=f"{archive_id}/{path.relative_to(root).as_posix()}")
        duplicate = tarfile.TarInfo(f"{archive_id}/./photos/one.jpg")
        duplicate.size = len(payload)
        output.addfile(duplicate, io.BytesIO(payload))
    with pytest.raises(archive.ArchiveError):
        restore.validate_archive(tar_path, tmp_path / "verify-duplicate")

    tar_path, root = _make_archive(tmp_path / "extra")
    with tarfile.open(tar_path, "a") as output:
        extra = tarfile.TarInfo("outside.txt")
        payload = b"outside"
        extra.size = len(payload)
        output.addfile(extra, io.BytesIO(payload))
    with pytest.raises(archive.ArchiveError):
        restore.validate_archive(tar_path, tmp_path / "verify-extra")


def test_deleted_account_confirmation_is_global_plus_each_account_id():
    missing = {"11111111-1111-4111-8111-111111111111"}
    with pytest.raises(archive.ArchiveError):
        restore._check_deleted_account_confirmations(missing, False, missing)
    with pytest.raises(archive.ArchiveError):
        restore._check_deleted_account_confirmations(missing, True, [])
    with pytest.raises(archive.ArchiveError):
        restore._check_deleted_account_confirmations(missing, True, "not-a-list")
    restore._check_deleted_account_confirmations(missing, True, missing)


def test_restore_requires_global_and_per_account_deleted_confirmation(
    tmp_path, settings, user_factory
):
    user = user_factory()
    tar_path, _ = _make_archive(tmp_path, archived_user=user)
    settings.ARCHIVE_DIR = tmp_path
    settings.MAINTENANCE_FILE = tmp_path / "maintenance.flag"
    archive_id = "20261218T000000Z-abc123"
    assert tar_path.is_file()
    user.delete()

    with pytest.raises(archive.ArchiveError):
        restore.restore_archive(archive_id, actor=None)
    assert not settings.MAINTENANCE_FILE.exists()

    with pytest.raises(archive.ArchiveError):
        restore.restore_archive(
            archive_id, actor=None, restore_deleted_accounts=True
        )
    assert not settings.MAINTENANCE_FILE.exists()
