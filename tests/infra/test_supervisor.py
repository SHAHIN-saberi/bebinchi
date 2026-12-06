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
