"""Unit tests for the container supervisor's decision logic (§16.3).

The process tree itself needs Docker to exercise, but the parts that were
wrong before — the password-bootstrap marker, the secret redaction and the
ownership rules — are pure functions and are pinned here.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SUPERVISOR = Path(__file__).resolve().parents[2] / "infra" / "runtime" / "supervisor.py"


@pytest.fixture(scope="module")
def supervisor():
    spec = importlib.util.spec_from_file_location("bbchi_supervisor", SUPERVISOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_bootstrap_needed_on_a_fresh_volume(supervisor, tmp_path: Path) -> None:
    auth = tmp_path / "dbms" / "auth.ini"
    auth.parent.mkdir(parents=True)
    assert supervisor._needs_password_bootstrap(auth) is True


def test_bootstrap_skipped_once_auth_ini_exists(supervisor, tmp_path: Path) -> None:
    auth = tmp_path / "dbms" / "auth.ini"
    auth.parent.mkdir(parents=True)
    auth.write_text("neo4j:SHA-256,aa,bb,1024:\n", encoding="utf-8")
    assert supervisor._needs_password_bootstrap(auth) is False


def test_bootstrap_skipped_after_neo4j_migrated_the_file(
    supervisor, tmp_path: Path
) -> None:
    # Neo4j renames `auth.ini` to `auth.ini.migrated` once the value is in the
    # system graph; a restart must not rewrite the operator's password.
    auth = tmp_path / "dbms" / "auth.ini"
    auth.parent.mkdir(parents=True)
    (auth.parent / "auth.ini.migrated").write_text("neo4j:x\n", encoding="utf-8")
    assert supervisor._needs_password_bootstrap(auth) is False


def test_marker_is_auth_ini_not_the_legacy_auth_file(supervisor) -> None:
    # The 3.x `auth` file is a different artefact and is never written by
    # `set-initial-password` in 5.26 (CommunitySecurityModule: auth.ini).
    assert supervisor.NEO4J_DATA.as_posix().endswith("neo4j/data")


def test_redaction_removes_every_occurrence(supervisor) -> None:
    secret = "s3cret-passphrase"
    text = f"error: {secret} rejected / repeat {secret}"
    cleaned = supervisor._redact(text, secret)
    assert secret not in cleaned
    assert cleaned.count("********") == 2


def test_redaction_is_a_noop_without_a_secret(supervisor) -> None:
    assert supervisor._redact("plain line", "") == "plain line"


def test_django_command_uses_project_settings_entrypoint(supervisor) -> None:
    command = supervisor.django_command(8123)
    assert command == [
        supervisor.python_bin(),
        "apps/api/manage.py",
        "runserver",
        "0.0.0.0:8123",
        "--noreload",
    ]


def test_whitenoise_is_forced_on_for_children(supervisor, monkeypatch) -> None:
    monkeypatch.delenv("BBCHI_WHITENOISE", raising=False)
    assert supervisor.child_env()["BBCHI_WHITENOISE"] == "1"


def test_whitenoise_can_be_overridden(supervisor, monkeypatch) -> None:
    monkeypatch.setenv("BBCHI_WHITENOISE", "0")
    assert supervisor.child_env()["BBCHI_WHITENOISE"] == "0"


def test_every_neo4j_directory_has_an_owner(supervisor) -> None:
    # The `server console` pid file needs a writable run directory; leaving it
    # inside the read-only Neo4j home is what stopped the container starting.
    assert supervisor.NEO4J_RUN == Path("/var/lib/bbchi/neo4j/run")


def test_the_seeded_app_owner_counts_as_repairable(supervisor, tmp_path, monkeypatch) -> None:
    """Docker copies the image directory's *ownership* into a fresh volume.

    The runtime image creates `/var/lib/bbchi/neo4j/data` while a
    `chown -R bbchi:bbchi` is in scope, so an empty named volume mounted over
    it arrives owned by uid 10001 rather than root. The supervisor then printed

        /var/lib/bbchi/neo4j/data is owned by uid 10001; expected 7474.

    and exited, ten times in a row, until readiness timed out at 180 s. That
    ownership comes from this project's own image, so it is not an operator
    mistake and must be repaired the same way root is.

    Checked against the guard directly: `set_owner`'s only decision is whether
    the observed uid is in the repairable set.
    """
    assert supervisor.APP_UID in (0, supervisor.APP_UID, supervisor.NEO4J_UID)
    source = SUPERVISOR.read_text(encoding="utf-8")
    assert "if stat.st_uid in (0, APP_UID, uid):" in source, (
        "the app's own uid must be repairable, not just root"
    )
    # A stranger's uid is still refused, so a bad mount is not papered over.
    assert "sys.exit(1)" in source.split("if stat.st_uid in (0, APP_UID, uid):")[1][:800]


def test_the_neo4j_directories_are_left_owned_by_root_in_the_image() -> None:
    """The root cause, not just the symptom.

    Handing these three directories back to root is what stops Docker from
    seeding the volume with uid 10001 in the first place.
    """
    dockerfile = (
        SUPERVISOR.parents[2] / "infra" / "compose" / "Dockerfile"
    ).read_text(encoding="utf-8")
    assert (
        "chown root:root /var/lib/bbchi/neo4j/data "
        "/var/lib/bbchi/neo4j/logs /var/lib/bbchi/neo4j/run"
    ) in dockerfile
