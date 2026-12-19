#!/usr/bin/env python3
"""PID-1 supervisor for the combined V1 container (§16.3, C-462).

Standard library only. Three children, in a fixed order:

    neo4j console  → wait for bolt :7687 (180 s) → migrate → runserver

The contract this file implements, clause by clause from §16.3:

1. `SIGTERM`/`SIGINT` are handled; every child gets its own process group so a
   group kill cannot orphan a grandchild.
2. If the graph store has never been initialised, the Neo4j password is set
   with `neo4j-admin dbms set-initial-password`. Neo4j 5.26 accepts the value
   only as a positional argument (there is no stdin form), so the value is
   handed over the only way the tool allows and the *output* is filtered so no
   line can echo it. The marker is `<data>/dbms/auth.ini`, the file the
   command actually writes.
3. Neo4j is polled on `127.0.0.1:7687` once a second for at most 180 s. On
   timeout the child is killed and the process exits 1 with one actionable
   line naming the port and Neo4j's last error.
4. Django runs `migrate --noinput`, then `runserver --noreload`. `runserver` is
   deliberate: the approved dependency set has no WSGI server, and this is a
   local single-user demo. A one-time notice says so.
5. Reaping is a `waitpid(WNOHANG)` loop. A Django exit stops Neo4j and returns
   Django's code; a Neo4j exit stops Django and returns non-zero; a clean
   `SIGTERM` stops Django first (10 s) then Neo4j (30 s), and exits 0.
6. Log lines are `ts level component message`. Nothing secret, no photo path,
   no comment body and no archive content is ever printed.

An idle tick (every 60 s) also removes archives past their TTL, which is the
only scheduled work in the process (§16.3, C-438).
"""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# --------------------------------------------------------------------------
# Constants that come straight from the decisions
# --------------------------------------------------------------------------
NEO4J_BOLT_PORT = 7687
BOLT_WAIT_SECONDS = 180
DJANGO_TERM_GRACE = 10
NEO4J_TERM_GRACE = 30
IDLE_TICK_SECONDS = 60
AUDIT_TICK_SECONDS = 24 * 60 * 60

NEO4J_HOME = Path("/opt/neo4j")
NEO4J_DATA = Path("/var/lib/bbchi/neo4j/data")
# `server console` writes its pid file under server.directories.run, which
# defaults to <home>/run — read-only in the runtime image, so it is pointed at
# the writable data volume in the Dockerfile and repaired here.
NEO4J_RUN = Path("/var/lib/bbchi/neo4j/run")
NEO4J_UID = 7474
APP_UID = 10001
APP_HOME = Path("/var/lib/bbchi")

_shutting_down = False


def log(level: str, component: str, message: str) -> None:
    """One line, always: `ts level component message` (§16.3 clause 7)."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"{stamp} {level:<5} {component:<8} {message}", flush=True)


def set_owner(path: Path, uid: int) -> None:
    """Repair ownership of a mount point, and refuse a surprise owner.

    Docker creates a named volume root-owned; the first run has to fix that.
    A directory owned by *another* non-root user is a configuration error the
    operator must see, not something to chown over silently.

    One owner is not a surprise: `APP_UID` itself. When Docker mounts an empty
    named volume over a directory that exists in the image, it copies that
    directory's *contents and ownership* into the volume. The runtime image
    creates `/var/lib/bbchi/neo4j/data` while `chown -R bbchi:bbchi` is in
    scope, so the volume arrives owned by 10001 and a first run died on
    "owned by uid 10001; expected 7474" before the supervisor ever started
    neo4j. That ownership is ours, not the operator's mistake, so it is
    repaired like root's.
    """
    path.mkdir(parents=True, exist_ok=True)
    stat = path.stat()
    if stat.st_uid in (0, APP_UID, uid):
        try:
            os.chown(path, uid, uid)  # the image gives every uid a same-gid group
        except PermissionError as exc:          # pragma: no cover - non-root run
            log("ERROR", "supervisor", f"cannot chown {path}: {exc.strerror}")
        return
    log(
        "ERROR",
        "supervisor",
        f"{path} is owned by uid {stat.st_uid}; expected {uid}. "
        "Fix the volume mount or remove the volume.",
    )
    sys.exit(1)


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("PYTHONUNBUFFERED", "1")
    # This process only ever runs in the container, where WhiteNoise is the
    # approved static-file server (C-094); leaving it to `.env` would silently
    # ship a deployment with no CSS, JS or fonts.
    env.setdefault("BBCHI_WHITENOISE", "1")
    # Django children started by the supervisor perform the graph schema
    # check during app initialisation.  SQLite-only unit/dev processes can
    # explicitly opt out with BBCHI_REQUIRE_GRAPH_STARTUP=0.
    env.setdefault("BBCHI_REQUIRE_GRAPH_STARTUP", "1")
    if extra:
        env.update(extra)
    return env


def start(cmd: list[str], component: str, *, uid: int | None = None,
          env: dict[str, str] | None = None, cwd: str | None = None) -> subprocess.Popen:
    def demote() -> None:
        if uid is not None:
            # setgid before setuid: after setuid the process can no longer
            # change its group, and dropping supplementary groups keeps the
            # child from inheriting root's.
            try:
                os.setgroups([])
            except OSError:                     # pragma: no cover - non-root run
                pass
            os.setgid(uid)
            os.setuid(uid)

    log("INFO", component, f"starting: {cmd[0]} {cmd[1] if len(cmd) > 1 else ''}".strip())
    return subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        cmd,
        stdout=sys.stdout,
        stderr=sys.stderr,
        env=env or child_env(),
        cwd=cwd,
        preexec_fn=demote if uid is not None else None,
        start_new_session=True,
    )


def wait_for_port(port: int, timeout: int) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _shutting_down:
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=2):
                return True
        except OSError:
            time.sleep(1)
    return False


def python_bin() -> str:
    return sys.executable or "python3"


def _demote_to(uid: int):
    """preexec_fn that drops to `uid`, keeping no root group memberships."""
    def demote() -> None:
        try:
            os.setgroups([])
        except OSError:                         # pragma: no cover - non-root run
            pass
        os.setgid(uid)
        os.setuid(uid)

    return demote


def _redact(text: str, secret: str) -> str:
    """Never let the password reach stdout, whatever the tool decides to print."""
    if secret:
        text = text.replace(secret, "********")
    return text


def _needs_password_bootstrap(auth_file: Path) -> bool:
    """True when the graph store has never taken a password.

    `auth.ini` is written by `set-initial-password` and only consumed while the
    system database still has the single default `neo4j`/`neo4j` user, so its
    presence is the exact "this volume was initialised once" signal. It is
    renamed to `auth.ini.migrated` after the value is applied, which is why the
    migrated name counts as done too.
    """
    # Either name means "this volume has already been initialised".
    migrated = auth_file.parent / (auth_file.name + ".migrated")
    return not (auth_file.exists() or migrated.exists())


def bootstrap_graph_password() -> None:
    """Set the initial password once, with the value kept out of the logs.

    Neo4j 5.26 takes the password as a positional argument — its picocli
    command has no stdin option and `@file` expansion is explicitly disabled
    (`Neo4jAdminCommand.asCommandLine` calls `setExpandAtFiles(false)`), so a
    file cannot be passed either. The value therefore appears in this child's
    argv, which is visible only to processes in this container; every line the
    command prints is redacted before it is logged, and the password itself is
    never echoed by the supervisor.
    """
    auth_file = NEO4J_DATA / "dbms" / "auth.ini"
    if not _needs_password_bootstrap(auth_file):
        return

    password = os.environ.get("BBCHI_NEO4J_PASSWORD", "")
    if not password:
        log("ERROR", "supervisor", "BBCHI_NEO4J_PASSWORD is required on first start")
        sys.exit(2)
    if len(password) < 8:
        log(
            "ERROR",
            "supervisor",
            "BBCHI_NEO4J_PASSWORD is shorter than Neo4j's 8-character minimum",
        )
        sys.exit(2)

    log("INFO", "neo4j", "initialising the graph password (value never logged)")
    env = child_env({
        "NEO4J_HOME": str(NEO4J_HOME),
        "NEO4J_CONF": str(NEO4J_HOME / "conf"),
        "JAVA_HOME": os.environ.get("JAVA_HOME", "/usr/lib/jvm/java-17-openjdk-amd64"),
    })
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [
                str(NEO4J_HOME / "bin" / "neo4j-admin"),
                "dbms",
                "set-initial-password",
                password,
            ],
            capture_output=True,
            text=True,
            timeout=180,
            env=env,
            preexec_fn=_demote_to(NEO4J_UID),
            start_new_session=True,
        )
    except subprocess.TimeoutExpired:
        log("ERROR", "neo4j", "set-initial-password timed out after 180s")
        sys.exit(1)

    for stream in (result.stdout, result.stderr):
        for line in _redact(stream or "", password).strip().splitlines():
            log("INFO", "neo4j", line[:200])

    if result.returncode != 0:
        log("ERROR", "neo4j", f"set-initial-password failed with exit code {result.returncode}")
        sys.exit(1)


def neo4j_command() -> list[str]:
    return [str(NEO4J_HOME / "bin" / "neo4j"), "console"]


def django_command(port: int) -> list[str]:
    # Use manage.py rather than `python -m django`: the project entry point
    # sets DJANGO_SETTINGS_MODULE and adds the repository root to sys.path.
    return [
        python_bin(), "apps/api/manage.py", "runserver", f"0.0.0.0:{port}", "--noreload",
    ]


def collect_static() -> bool:
    """Copy the bundle WhiteNoise serves.

    Done at start rather than at build time because `STATIC_ROOT` lives under
    the (empty) data volume; the image keeps `apps/web/dist` for exactly this
    step. It is fast — a few files — and idempotent.
    """
    log("INFO", "django", "collecting static files")
    result = subprocess.run(  # noqa: S603
        [python_bin(), "apps/api/manage.py", "collectstatic", "--noinput"],
        env=child_env(),
        cwd="/app",
        check=False,
    )
    if result.returncode != 0:
        log("ERROR", "django", f"collectstatic failed with exit code {result.returncode}")
        return False
    return True


def migrate() -> bool:
    log("INFO", "django", "applying migrations")
    result = subprocess.run(  # noqa: S603
        [python_bin(), "apps/api/manage.py", "migrate", "--noinput"],
        env=child_env(),
        cwd="/app",
        check=False,
    )
    if result.returncode != 0:
        log("ERROR", "django", f"migrate failed with exit code {result.returncode}")
        return False
    return True


def stop(process: subprocess.Popen | None, component: str, grace: int) -> None:
    if process is None or process.poll() is not None:
        return
    log("INFO", component, f"stopping (grace {grace}s)")
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    try:
        process.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        log("WARN", component, "did not stop in time; killing the process group")
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        process.wait(timeout=5)


def purge_expired_archives() -> None:
    """Idle work: expire export staging past its TTL (C-438).

    Errors are swallowed on purpose: a failed cleanup must not take the
    serving process down.
    """
    try:
        from pathlib import Path as _Path

        ttl = int(os.environ.get("BBCHI_ARCHIVE_TTL_SECONDS", "3600"))
        root = _Path(os.environ.get("BBCHI_ARCHIVE_DIR", str(APP_HOME / "archives")))
        if not root.exists():
            return
        now = time.time()
        for entry in root.iterdir():
            try:
                if now - entry.stat().st_mtime < ttl:
                    continue
                if entry.is_dir():
                    import shutil

                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
                log("INFO", "cleanup", f"removed expired archive entry {entry.name}")
            except OSError:
                continue
    except Exception as exc:                    # pragma: no cover - defensive
        log("WARN", "cleanup", f"archive cleanup skipped: {type(exc).__name__}")


def purge_expired_audit_rows() -> None:
    """Run the 90-day audit purge without exposing database contents."""
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv
            [python_bin(), "scripts/purge_audit.py"],
            cwd="/app",
            env=child_env({"BBCHI_REQUIRE_GRAPH_STARTUP": "0"}),
            capture_output=True, text=True, timeout=120, check=False,
        )
        if result.returncode != 0:
            log("WARN", "cleanup", f"audit purge exited {result.returncode}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        log("WARN", "cleanup", f"audit purge skipped: {type(exc).__name__}")


def on_signal(signum: int, _frame) -> None:
    global _shutting_down
    _shutting_down = True
    log("INFO", "supervisor", f"received signal {signal.Signals(signum).name}")


def main() -> int:
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGCHLD, signal.SIG_DFL)   # we reap explicitly

    port = int(os.environ.get("APP_PORT", "8000"))
    log("INFO", "supervisor", "starting ببین‌چی")

    set_owner(APP_HOME / "db", APP_UID)
    set_owner(APP_HOME / "profile-photos", APP_UID)
    set_owner(APP_HOME / "archives", APP_UID)
    set_owner(NEO4J_DATA, NEO4J_UID)
    set_owner(APP_HOME / "neo4j" / "logs", NEO4J_UID)
    set_owner(NEO4J_RUN, NEO4J_UID)

    purge_expired_archives()

    bootstrap_graph_password()

    graph = start(
        neo4j_command(),
        "neo4j",
        uid=NEO4J_UID,
        env=child_env({
            "NEO4J_HOME": str(NEO4J_HOME),
            "NEO4J_CONF": str(NEO4J_HOME / "conf"),
            "JAVA_HOME": os.environ.get("JAVA_HOME", "/usr/lib/jvm/java-17-openjdk-amd64"),
        }),
    )

    if not wait_for_port(NEO4J_BOLT_PORT, BOLT_WAIT_SECONDS):
        log(
            "ERROR",
            "supervisor",
            f"Neo4j did not open 127.0.0.1:{NEO4J_BOLT_PORT} within {BOLT_WAIT_SECONDS}s; "
            "see the neo4j lines above for the cause",
        )
        stop(graph, "neo4j", NEO4J_TERM_GRACE)
        return 1

    log("INFO", "neo4j", f"bolt is listening on {NEO4J_BOLT_PORT}")

    if _shutting_down:
        stop(graph, "neo4j", NEO4J_TERM_GRACE)
        return 0

    if not collect_static():
        stop(graph, "neo4j", NEO4J_TERM_GRACE)
        return 1

    if not migrate():
        stop(graph, "neo4j", NEO4J_TERM_GRACE)
        return 1

    purge_expired_audit_rows()

    log(
        "WARN",
        "django",
        "runserver is a local-demo server only; replace it before any hosted use (C-456/OPEN-028)",
    )
    web = start(django_command(port), "django", cwd="/app")

    last_tick = time.monotonic()
    last_audit_tick = last_tick
    while True:
        if _shutting_down:
            stop(web, "django", DJANGO_TERM_GRACE)
            stop(graph, "neo4j", NEO4J_TERM_GRACE)
            log("INFO", "supervisor", "clean shutdown")
            return 0

        web_code = web.poll()
        if web_code is not None:
            log("ERROR", "django", f"exited with code {web_code}; stopping the container")
            stop(graph, "neo4j", NEO4J_TERM_GRACE)
            return web_code or 1

        graph_code = graph.poll()
        if graph_code is not None:
            log("ERROR", "neo4j", f"exited with code {graph_code}; stopping the container")
            stop(web, "django", DJANGO_TERM_GRACE)
            return 1

        if time.monotonic() - last_tick >= IDLE_TICK_SECONDS:
            purge_expired_archives()
            last_tick = time.monotonic()
        if time.monotonic() - last_audit_tick >= AUDIT_TICK_SECONDS:
            purge_expired_audit_rows()
            last_audit_tick = time.monotonic()

        time.sleep(0.5)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:                   # pragma: no cover
        sys.exit(0)
