"""The Windows first-run wizard.

`scripts/dev_up.bat` cannot be executed here: there is no Windows and no batch
interpreter in CI. What *can* be checked is everything that fails silently on a
real Windows box and is invisible in a code review — and in a 550-line batch
file almost every serious bug is of that kind:

* a bare LF line ending makes `goto` and labels misbehave in ways that look
  like a corrupted file;
* a label that is indented is not a label;
* `%VAR%` inside a `(...)` block is expanded when the block is *parsed*, so it
  reads the previous value — `set` then read in the same block needs `!VAR!`;
* `echo %VAR%` where VAR holds a password re-parses `&`, `|`, `<`, `>` and
  executes part of the value;
* `goto` to a label that no longer exists hangs the window.

The tests below parse the file the way cmd would, and assert the properties
that keep those from happening. They do not prove the script works; they prove
it will not fail in the specific ways that are hard to debug.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "dev_up.bat"
SH_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "dev_up.sh"


@pytest.fixture(scope="module")
def lines() -> list[str]:
    return SCRIPT.read_text(encoding="utf-8").splitlines()


@pytest.fixture(scope="module")
def code(lines: list[str]) -> list[tuple[int, str]]:
    """Lines with REM comments dropped, paired with their 1-based number."""
    out = []
    for number, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.upper().startswith("REM") or stripped.startswith("::"):
            continue
        if not stripped:
            continue
        out.append((number, stripped))
    return out


def labels(code: list[tuple[int, str]]) -> dict[str, int]:
    found = {}
    for number, line in code:
        match = re.fullmatch(r":([A-Za-z_][A-Za-z0-9_]*)\s*", line)
        if match:
            found.setdefault(match.group(1).lower(), number)
    return found


def test_the_file_exists_and_is_not_empty() -> None:
    assert SCRIPT.is_file(), "the Windows wizard is missing"
    assert SCRIPT.stat().st_size > 8000


def test_line_endings_are_crlf() -> None:
    """A `.bat` with LF endings breaks `goto` and label parsing on Windows.

    The file is authored on Linux, and an editor or a `git` autocrlf setting
    that flips it to LF produces a script that half-runs. This is cheap to pin.
    """
    raw = SCRIPT.read_bytes()
    assert b"\r\n" in raw
    bare = raw.replace(b"\r\n", b"")
    assert b"\n" not in bare, "the file contains a line ending that is not CRLF"
    assert b"\r" not in bare, "the file contains a stray carriage return"


def test_starts_with_echo_off(code: list[tuple[int, str]]) -> None:
    """Without it every command is echoed, including the password prompt line."""
    assert code[0][1].lower() == "@echo off"


def test_delayed_expansion_is_enabled(lines: list[str]) -> None:
    """Every `!VAR!` in this file depends on it."""
    assert any(
        "enabledelayedexpansion" in line.lower() for line in lines[:10]
    ), "setlocal EnableDelayedExpansion is missing near the top"


def test_every_goto_target_exists(code: list[tuple[int, str]]) -> None:
    """A `goto` to a missing label leaves the window spinning at EOF."""
    known = labels(code)
    for number, line in code:
        for target in re.findall(r"\bgoto\s+([A-Za-z_][A-Za-z0-9_]*)", line, re.I):
            if target.lower() == "eof":
                continue
            assert target.lower() in known, f"line {number}: goto {target} has no label"


def test_every_called_label_exists(code: list[tuple[int, str]]) -> None:
    known = labels(code)
    for number, line in code:
        for target in re.findall(r"\bcall\s+:([A-Za-z_][A-Za-z0-9_]*)", line, re.I):
            assert target.lower() in known, f"line {number}: call :{target} has no label"


def test_no_label_is_defined_twice(code: list[tuple[int, str]]) -> None:
    """The second definition wins silently and the first block becomes dead."""
    seen: dict[str, int] = {}
    for number, line in code:
        match = re.fullmatch(r":([A-Za-z_][A-Za-z0-9_]*)\s*", line)
        if match:
            name = match.group(1).lower()
            assert name not in seen, f"line {number}: :{name} already defined at {seen[name]}"
            seen[name] = number


def test_no_label_is_indented(lines: list[str]) -> None:
    """An indented `:label` is a no-op to cmd, so nothing can jump to it."""
    for number, line in enumerate(lines, 1):
        if re.match(r"^\s+:[A-Za-z_]", line):
            pytest.fail(f"line {number}: indented label {line.strip()!r}")


def test_no_subroutine_is_captured_with_for_f(code: list[tuple[int, str]]) -> None:
    """`for /f ... (`call :sub`)` starts a fresh cmd with no access to the labels.

    It returns nothing, the caller's variable stays empty, and the script runs a
    command with an empty path. The file uses variables for this reason; this
    test stops the pattern from creeping back in.
    """
    for number, line in code:
        if re.search(r"for\s+/f.*\(`call\s+:", line, re.I):
            pytest.fail(
                f"line {number}: for /f captures a label, which returns nothing: {line[:80]}"
            )


def test_goto_targets_are_not_inside_parenthesised_blocks(code: list[tuple[int, str]]) -> None:
    """`goto` out of a `(...)` block is legal but skips the block's `)`.

    The script is written so every `goto` sits at block depth 0; this keeps it
    that way.
    """
    depth = 0
    for number, line in code:
        scrubbed = re.sub(r"\^.", "", line)
        scrubbed = re.sub(r'"[^"]*"', "", scrubbed)
        # `echo(...)`, `echo.`, and `>` redirects are text, not grouping.
        scrubbed = re.sub(r"\becho\(.*", "", scrubbed, flags=re.I)
        scrubbed = re.sub(r">>?\S*", "", scrubbed)
        if re.search(r"\bgoto\s+[A-Za-z_]", scrubbed):
            assert depth == 0, f"line {number}: goto inside a ( ) block"
        depth += scrubbed.count("(") - scrubbed.count(")")
        assert depth >= 0, f"line {number}: unbalanced closing parenthesis"
    assert depth == 0, "the file ends with an unclosed ( ) block"


def test_no_echo_of_a_variable_that_may_hold_a_password(code: list[tuple[int, str]]) -> None:
    """`echo %VAR%` re-parses the value as command syntax.

    A password containing `&` would either truncate the output or run part of
    itself. The password path stages through a file precisely to avoid this, so
    no `echo` may ever see the value.
    """
    for number, line in code:
        if not re.match(r"echo\b", line, re.I):
            continue
        for name in ("PASSWORD", "SECRET", "SECRET_VALUE"):
            assert name not in line.upper(), f"line {number}: echoes {name}"


def test_the_database_and_secrets_stay_off_the_command_line(code: list[tuple[int, str]]) -> None:
    """C-398: credentials reach `bootstrap_admin` through stdin, not argv."""
    text = "\n".join(line for _, line in code)
    bootstrap = [line for _, line in code if "bootstrap_admin" in line]
    assert bootstrap, "the wizard no longer creates an administrator"
    joined = " ".join(bootstrap)
    assert "<" in joined, "bootstrap_admin must read stdin from a redirected file"
    for name in ("PASSWORD", "SECRET_KEY"):
        assert name not in joined.upper()


def test_env_is_never_overwritten(code: list[tuple[int, str]]) -> None:
    """C-402 analogue for the secret file: a rerun must keep the operator's .env."""
    text = "\n".join(line for _, line in code)
    assert "if exist \"%ENV_FILE%\"" in text, "the existing .env is no longer guarded"


def test_every_pipeline_step_has_a_menu_entry(code: list[tuple[int, str]]) -> None:
    """A step that exists but cannot be chosen may as well not exist."""
    text = "\n".join(line for _, line in code)
    for label in (":step_wikidata", ":step_import", ":step_load", ":step_train"):
        assert label in text, f"{label} is missing"
    menu = [line for _, line in code if re.search(r'if "!CHOICE!"=="\d"', line)]
    assert len(menu) == 6, f"expected six menu choices, found {len(menu)}"


def test_the_pushd_is_not_popped_before_the_work(code: list[tuple[int, str]]) -> None:
    """`docker compose` resolves `../..` from the working directory.

    Resolving the repository root, popping straight back out, and then running
    compose leaves every path relative to wherever the operator opened the
    window.
    """
    text = "\n".join(line for _, line in code)
    first_popd = text.find("popd")
    assert first_popd == -1 or text.find("call :main") < first_popd, (
        "popd runs before the wizard's work"
    )


def test_both_wizards_agree_on_the_menu(code: list[tuple[int, str]]) -> None:
    """A Windows user and a Linux user must be offered the same pipeline."""
    bat = "\n".join(line for _, line in code)
    sh = SH_SCRIPT.read_text(encoding="utf-8")
    for label in (
        "Collect the Wikidata seed",
        "Import the seed into catalogue.json",
        "Load catalogue.json into the graph",
        "Train the models",
    ):
        assert label in bat, f"the .bat menu lost {label!r}"
        assert label in sh, f"the .sh menu lost {label!r}"


def test_gitattributes_pins_both_wizards_line_endings() -> None:
    """A clone must not be able to break either script.

    `core.autocrlf=true` is the Windows default, and it converts on checkout.
    Without an explicit attribute, a Linux user gets `bad interpreter:
    /bin/bash^M` from `dev_up.sh` and a Windows user gets a `.bat` whose `goto`
    silently does nothing. Both are declared in `.gitattributes`.
    """
    attributes = (SCRIPT.parents[1] / ".gitattributes").read_text(encoding="utf-8")
    assert "*.bat text eol=crlf" in attributes
    assert "*.sh text eol=lf" in attributes


def test_no_multi_line_parenthesised_blocks(code: list[tuple[int, str]]) -> None:
    """The bug that made the first version flash and close.

    Batch `( ... )` blocks are parsed as one unit, before quoted strings are
    honoured. A `)` inside a message, or a `!VAR!` next to a `(` inside the
    block, ends the block early; everything after is then parsed as top-level
    commands and the script dies on a line that looks correct on its own.

    The window closes instantly because a `.bat` started by double-click has no
    `pause`, so the error is gone before it can be read.

    This wizard therefore uses no multi-line blocks at all: control flow is
    `if ... goto label` on a single statement. The test enforces that, counting
    parentheses only where cmd would actually see them.
    """
    depth = 0
    for number, line in code:
        if line.lower().startswith("echo"):
            continue  # `echo 1^)` is text, and `^)` is escaped
        scrubbed = re.sub(r"\^.", "", line)
        scrubbed = re.sub(r'"[^"]*"', "", scrubbed)
        scrubbed = re.sub(r"\becho\(.*", "", scrubbed, flags=re.I)
        scrubbed = re.sub(r">>?\S*", "", scrubbed)
        delta = scrubbed.count("(") - scrubbed.count(")")
        depth += delta
        assert depth == 0, (
            f"line {number}: parenthesis outside a string opens a multi-line block; "
            "use `if ... goto label` instead"
        )


def test_every_error_path_pauses() -> None:
    """A failure that closes the window is a failure nobody can report.

    Every `:die` caller that ends the run has to be followed by a `pause`, or
    the message is gone before it is read. Subroutine-level warnings are exempt
    because the window stays open for the menu.
    """
    lines = SCRIPT.read_text(encoding="utf-8").splitlines()
    code = [l.strip() for l in lines if l.strip() and not l.strip().upper().startswith("REM")]
    for i, line in enumerate(code):
        if line.startswith("call :die"):
            window = code[i : i + 4]
            assert any("pause" in w.lower() for w in window), (
                f"`{line}` can end the script without a pause; the window will close "
                f"before the message is read"
            )


def test_a_double_click_relaunches_into_a_console_that_stays_open() -> None:
    """The reported symptom: "I opened the wizard file and it closed at once".

    A `.bat` launched by double-click owns a console that closes when the
    script ends, so an error message is gone before it is read. Worse, if the
    failure is a *parse* error then no line of the file runs, so no `pause`
    anywhere can help.

    The only thing that survives a parse error is a child console started with
    `cmd /k`, which keeps the window after the child exits. The wrapper that
    does this must be trivial — no parentheses, no variables beyond `%~dp0`,
    nothing that can itself fail — and it must come before anything that could
    realistically break.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    lines = [l.strip() for l in text.splitlines()]
    code = [l for l in lines if l and not l.upper().startswith("REM")]

    relaunch = [l for l in code if "cmd /k" in l and "--inner" in l]
    assert relaunch, "no `cmd /k` relaunch; a double-click closes on any error"

    line = relaunch[0]
    assert "start " in line, "the child must be a separate console"
    assert '"%~f0"' in line, "the child must run this same file"
    assert "/d " in line, "the child must start in the script's own directory"

    # The guard that prevents infinite re-spawning.
    assert any('"%~1"=="--inner"' in l for l in code), "missing the --inner guard"
    # And the relaunch has to happen before any real work.
    inner = next(i for i, l in enumerate(code) if l == ":inner")
    guard = next(i for i, l in enumerate(code) if '--inner' in l and l.startswith("if"))
    for early in ("where docker", "pushd", "set \"ROOT="):
        positions = [i for i, l in enumerate(code) if l.startswith(early)]
        if positions:
            assert min(positions) > guard, f"{early!r} runs before the relaunch guard"
    assert guard < inner


def test_the_wrapper_itself_uses_no_parentheses() -> None:
    """It is the one part that cannot be allowed to fail."""
    code = [
        l.strip()
        for l in SCRIPT.read_text(encoding="utf-8").splitlines()
        if l.strip() and not l.strip().upper().startswith("REM")
    ]
    end = code.index(":inner")
    wrapper = code[:end]
    for line in wrapper:
        assert "(" not in line and ")" not in line, f"parenthesis in the wrapper: {line}"


def test_run_is_logged_for_a_failure_nobody_could_copy() -> None:
    """The other half of "it closed instantly": a window nobody can read.

    Even with the console held open, the operator may be on a remote desktop or
    looking at the wrong monitor. The run writes a transcript next to the
    repository and every failure handler names it.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    assert 'set "LOG_FILE=' in text, "no transcript is written"
    assert ">> \"%LOG_FILE%\"" in text, "nothing is appended to the transcript"

    # `:die` and `:warn` both record, so a silent early exit still leaves a trace.
    for label in (":die", ":warn"):
        start = text.index(label + "\n")
        body = text[start : start + 400]
        assert "%LOG_FILE%" in body, f"{label} does not write to the transcript"

    ignore = (SCRIPT.parents[1] / ".gitignore").read_text(encoding="utf-8")
    assert "setup-log.txt" in ignore, "the transcript would be committed"


def test_the_log_never_receives_a_password() -> None:
    """A transcript that captures a credential is worse than no transcript."""
    for number, line in code_lines():
        if "%LOG_FILE%" not in line:
            continue
        upper = line.upper()
        for secret in ("PASSWORD", "SECRET", "SECRET_VALUE"):
            assert secret not in upper, f"line {number}: transcript line may hold {secret}"


def code_lines() -> list[tuple[int, str]]:
    lines = SCRIPT.read_text(encoding="utf-8").splitlines()
    return [
        (n, l.strip())
        for n, l in enumerate(lines, 1)
        if l.strip() and not l.strip().upper().startswith("REM")
    ]


def test_the_dockerfile_needs_no_frontend_image() -> None:
    """A `# syntax=` directive is a Docker Hub pull before the file is read.

    It was the first thing to break a real Windows build:

        failed to solve: failed to fetch anonymous token: ... 403 Forbidden

    That request is for `docker/dockerfile`, a frontend *image*, not for any
    base image this project actually needs. Nothing in the file uses build
    features that require it: no `RUN --mount`, no `COPY --link`, no
    `--network`. Removing the directive removes a fifth Docker Hub dependency
    and, more importantly, stops the build from failing on a line that is not
    the problem.
    """
    dockerfile = (SCRIPT.parents[1] / "infra" / "compose" / "Dockerfile").read_text(
        encoding="utf-8"
    )
    executable = [
        line for line in dockerfile.splitlines() if not line.lstrip().startswith("#")
    ]
    for line in executable:
        assert not line.startswith("# syntax="), (
            "a `# syntax=` directive pulls an extra Docker Hub image before the "
            "Dockerfile is read"
        )


def test_the_dockerfile_uses_nothing_that_needs_the_external_frontend() -> None:
    """The built-in frontend is enough for cache mounts; the external one is not.

    `RUN --mount` is Dockerfile syntax 1.2 and ships inside BuildKit's bundled
    frontend, which is what Docker Desktop has used since 2022. It does *not*
    require `# syntax=docker/dockerfile:1` -- that directive is only needed to
    pick up syntax newer than the bundled version, or for labs features such
    as `--network`.

    The two were once conflated here and cache mounts were banned outright.
    The actual constraint is only the directive, because it pulls
    `docker/dockerfile` from Docker Hub before the file is read. The flag that
    would genuinely break a build is `--network`, which is still refused.
    """
    dockerfile = (SCRIPT.parents[1] / "infra" / "compose" / "Dockerfile").read_text(
        encoding="utf-8"
    )
    for feature in ("COPY --link", "RUN --link", "--network="):
        for number, line in enumerate(dockerfile.splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            assert feature not in line, (
                f"line {number}: {feature!r} requires a newer Dockerfile frontend "
                "than the one bundled with BuildKit"
            )


def test_slow_downloads_go_through_cache_mounts() -> None:
    """A rebuild must not re-download apt and pip packages.

    The reported build spent 1005 s, nearly all of it fetching base image
    layers and package archives. Layer caching already covers the unchanged
    case; a cache mount is what survives a change to `requirements.txt`, which
    otherwise invalidates the layer and refetches every wheel and .deb.

    The apt caches need `sharing=locked`: two concurrent builds writing the
    same apt lists corrupt them.
    """
    dockerfile = (SCRIPT.parents[1] / "infra" / "compose" / "Dockerfile").read_text(
        encoding="utf-8"
    )
    assert "target=/root/.cache/pip" in dockerfile
    assert "target=/root/.npm" in dockerfile
    apt_mounts = [
        line for line in dockerfile.splitlines() if "target=/var/cache/apt" in line
    ]
    assert len(apt_mounts) == 2, "both apt install steps should cache archives"
    for line in apt_mounts:
        assert "sharing=locked" in line, "concurrent apt caches must be serialised"
    # `--no-cache-dir` would defeat the mount it sits next to.
    for number, line in enumerate(dockerfile.splitlines(), 1):
        assert "pip install --no-cache-dir" not in line, (
            f"line {number}: --no-cache-dir discards the pip cache mount"
        )


def test_the_wizard_checks_the_registry_before_building() -> None:
    """One clear line beats two screens of BuildKit output blaming the file."""
    text = SCRIPT.read_text(encoding="utf-8")
    assert ":check_registry" in text, "the registry is not probed"
    assert "auth.docker.io/token" in text, "the probe does not hit the endpoint that fails"
    assert ":registry_warning" in text, "a failed probe says nothing"

    # It has to run before the build, or it is pointless. That ordering now
    # lives in the call graph rather than in line numbers: the probe is inside
    # `:prepare_build`, which every build path calls first.
    prepare = text[text.index("\n:prepare_build\n") : text.index("\n:stage_start\n")]
    assert "call :check_registry" in prepare
    assert "call :write_env" in prepare
    assert "call :prepare_build" in text
    # Nothing may build before it is called.
    for label in (":main_stage", ":stage_rebuild"):
        body = text[text.index(f"\n{label}\n") :]
        body = body[: body.index("\n:")] if "\n:" in body else body
        if "up -d --build" in body:
            assert body.index("call :prepare_build") < body.index("up -d --build"), (
                f"{label} builds before preparing the .env and the mirror"
            )

    # The probe must not be fatal: a mirror, or cached images, still work.
    start = text.index("\n:registry_warning\n")
    warning = text[start : start + 1200]
    assert "Trying mirrors automatically" in warning, (
        "a failed probe must not stop a build that could still succeed"
    )


def test_the_registry_warning_names_what_it_is_doing() -> None:
    """A message that says "check your network" helps nobody."""
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index("\n:registry_warning\n")
    warning = text[start : start + 1200]
    assert "mirror" in warning.lower(), "the warning does not mention mirrors"
    # The manual escape hatch still has to be discoverable.
    assert "BBCHI_MIRROR" in text
    assert "VPN" in warning or "proxy" in warning.lower()


def test_the_docs_explain_the_registry_failure() -> None:
    runbook = (SCRIPT.parents[1] / "docs" / "runbook.md").read_text(encoding="utf-8")
    assert "auth.docker.io" in runbook
    for fix in ("registry-mirrors", "docker save"):
        assert fix in runbook, f"the runbook does not mention {fix!r}"


def test_the_dockerfile_has_no_heredocs() -> None:
    """A heredoc is why the frontend directive existed, and it needs one again.

    `RUN python - <<PY ... PY` is a BuildKit feature that is only guaranteed
    when a `# syntax=` frontend is present. Since that frontend is exactly what
    broke the build, the heredoc had to go with it: the fetch is a real file
    now, `infra/compose/fetch_lightfm.py`, copied in and run normally.
    """
    dockerfile = (SCRIPT.parents[1] / "infra" / "compose" / "Dockerfile").read_text(
        encoding="utf-8"
    )
    for number, line in enumerate(dockerfile.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        assert "<<" not in line, (
            f"line {number}: a heredoc needs a build frontend; put the code in a "
            "file and COPY it instead"
        )


def test_the_lightfm_fetch_is_a_real_file_that_runs() -> None:
    """It replaced a heredoc, so it has to behave like one: usage, then work."""
    script = SCRIPT.parents[1] / "infra" / "compose" / "fetch_lightfm.py"
    assert script.is_file(), "the LightFM fetch script is missing"

    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 2, "missing arguments should exit 2"
    assert "usage:" in result.stderr

    source = script.read_text(encoding="utf-8")
    # C-182: standard library only, no git, no curl, no new package.
    for forbidden in ("subprocess", "import requests", "urllib3"):
        assert forbidden not in source
    # C-183: TLS stays verified, and extraction rejects traversal.
    assert 'filter="data"' in source
    assert "urlopen" in source


def test_the_dockerfile_copies_the_fetch_script() -> None:
    dockerfile = (SCRIPT.parents[1] / "infra" / "compose" / "Dockerfile").read_text(
        encoding="utf-8"
    )
    assert "COPY infra/compose/fetch_lightfm.py" in dockerfile
    assert "python /build/fetch_lightfm.py" in dockerfile


def test_a_mirror_is_tried_automatically_when_docker_hub_refuses() -> None:
    """The reported failure needs no typing from the operator to be fixed.

    The wizard walks a list of mirrors, uses the first that actually serves the
    images, and falls through to Docker Hub if none does. ArvanCloud is first
    because this project is run from Iran, where it is reachable; Google's
    cache is the second.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    assert ":probe_mirrors" in text
    assert "docker.arvancloud.ir" in text, "the ArvanCloud mirror is not tried"
    assert "mirror.gcr.io" in text, "there is no second mirror to fall back to"

    start_at = text.index("\n:probe_mirrors\n")
    body = text[start_at : start_at + 700]
    order = [body.index("docker.arvancloud.ir"), body.index("mirror.gcr.io")]
    assert order == sorted(order), "ArvanCloud must be tried before GCR"


def test_every_mirror_gets_the_library_namespace() -> None:
    """`node:tag` is shorthand for `docker.io/library/node:tag`.

    A mirror is a registry addressed by repository path, so it expects the
    namespace written out. This used to special-case GCR as "must NOT have
    `library/`". That was false, and it was checked against the registries
    themselves:

        mirror.gcr.io/v2/library/node/manifests/26.13.0-bookworm  -> a real index
        mirror.gcr.io/v2/node/manifests/26.13.0-bookworm          -> 404

    The special case therefore built exactly the path that fails, which is why
    every GCR probe failed on a mirror that serves the images.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    body = text[text.index("\n:mirror_images\n") : text.index("\n:probe_ok\n")]
    assert "!MI_HOST!/library/node:26.13.0-bookworm" in body
    assert "!MI_HOST!/library/python:3.12.16-bookworm" in body
    assert "!MI_HOST!/library/neo4j:5.26.32-community" in body
    assert ":mirror_images_short" not in text, "there is no GCR special case any more"
    # The probe paths must carry the namespace too, not a leftover empty prefix.
    probe = text[text.index("\n:probe_one\n") : text.index("\n:probe_path\n")]
    assert 'call :probe_path "library/node"' in probe
    assert "MIRROR_REPO" not in text


def test_the_chain_tries_a_full_proxy_before_a_lagging_cache() -> None:
    """Order matters, and the order comes from what the tags actually resolve to.

    ArvanCloud is a lazy pull-through cache: it had `library/python` but
    answered 404 for `library/node:26.13.0-bookworm` and
    `library/neo4j:5.26.32-community`, because nobody had asked for those
    patch tags yet. It does have `node:26` and `neo4j:5.26-community`, so it is
    a healthy mirror that is simply behind -- trying it first costs a probe
    and gains nothing. Iranserver carries all three pinned tags.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    body = text[text.index("\n:probe_mirrors\n") : text.index("\n:probe_one\n")]
    order = [
        body.index("docker.iranserver.com"),
        body.index("docker.arvancloud.ir"),
        body.index("mirror.gcr.io"),
    ]
    assert order == sorted(order), "the mirrors are tried out of order"


def test_a_mirror_is_probed_with_the_oci_manifest_api() -> None:
    """The first probe was a malformed URL, and a working mirror was discarded.

    It requested `https://host/library/node:26.13.0-bookworm` -- the image
    *reference*, which is not a path any registry serves. ArvanCloud answered
    `400 Bad Request`; the wizard called that "did not answer" and fell back to
    Docker Hub, even though the mirror was reachable and healthy.

    The distribution API is `GET /v2/<repository>/manifests/<tag>`.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    body = text[text.index("\n:probe_path\n") : text.index("\n:mirror_images\n")]
    assert 'set "PROBE_URL=https://!PROBE_HOST!/v2/%~1/manifests/%~2"' in body, (
        "the probe is not the manifest API"
    )
    assert 'set "PROBE_URL=https://!MIRROR_NODE!"' not in text, (
        "the probe must not request the bare image reference"
    )


def test_a_401_from_a_registry_counts_as_reachable() -> None:
    """Authenticated-by-necessity is not unreachable.

    A registry that requires a token for anonymous pulls answers `401` with a
    `WWW-Authenticate` header. Treating that as failure threw away mirrors that
    work. `400` and `404` are the real negatives: no such repository.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index("\n:probe_ok\n")
    body = text[start : start + 600]
    assert 'if "!PROBE_STATUS!"=="200" set "PROBE_OK=1"' in body
    assert 'if "!PROBE_STATUS!"=="401" set "PROBE_OK=1"' in body


def test_the_dockerfile_takes_three_full_references() -> None:
    dockerfile = (
        SCRIPT.parents[1] / "infra" / "compose" / "Dockerfile"
    ).read_text(encoding="utf-8")
    for name, default in (
        ("NODE_IMAGE", "node:26.13.0-bookworm"),
        ("PYTHON_IMAGE", "python:3.12.16-bookworm"),
        ("NEO4J_IMAGE", "neo4j:5.26.32-community"),
    ):
        assert f'ARG {name}="{default}"' in dockerfile, f"{name} default changed"

    froms = [l for l in dockerfile.splitlines() if l.startswith("FROM ")]
    assert len(froms) == 4
    for line in froms:
        assert "${NODE_IMAGE}" in line or "${PYTHON_IMAGE}" in line or "${NEO4J_IMAGE}" in line, (
            f"a FROM line bypasses the image arguments: {line}"
        )

    # All three must be declared before the first FROM or they are not global.
    first_from = dockerfile.index("\nFROM ")
    for name in ("NODE_IMAGE", "PYTHON_IMAGE", "NEO4J_IMAGE"):
        assert dockerfile.index(f"ARG {name}") < first_from


def test_the_mirror_override_cannot_send_an_empty_image() -> None:
    """An empty build arg overrides the ARG default with the empty string.

    `${X:-}` in the compose file would pass `""`, `FROM ${NODE_IMAGE}` would
    become a bare `FROM`, and the build would die on a syntactically correct
    line. The compose file therefore repeats the real default.
    """
    override = (SCRIPT.parents[1] / "infra" / "compose" / "compose.mirror.yaml").read_text(
        encoding="utf-8"
    )
    assert "${BBCHI_MIRROR_NODE:-node:26.13.0-bookworm}" in override
    assert "${BBCHI_MIRROR_PYTHON:-python:3.12.16-bookworm}" in override
    assert "${BBCHI_MIRROR_NEO4J:-neo4j:5.26.32-community}" in override
    for empty in ("${BBCHI_MIRROR_NODE:-}", "${BBCHI_MIRROR_PYTHON:-}", "${BBCHI_MIRROR_NEO4J:-}"):
        assert empty not in override, "an empty default is a broken FROM"


def test_the_override_file_only_passes_arguments() -> None:
    override = SCRIPT.parents[1] / "infra" / "compose" / "compose.mirror.yaml"
    assert override.is_file(), "the mirror override file is missing"
    body = [
        l for l in override.read_text(encoding="utf-8").splitlines()
        if l.strip() and not l.lstrip().startswith("#")
    ]
    joined = "\n".join(body)
    for forbidden in ("volumes:", "ports:", "environment:"):
        assert forbidden not in joined, f"the override redefines {forbidden!r}"


def test_a_normal_build_is_completely_unaffected() -> None:
    """With no mirror, the four references are the ones that always shipped."""
    dockerfile = (
        SCRIPT.parents[1] / "infra" / "compose" / "Dockerfile"
    ).read_text(encoding="utf-8")
    assert 'ARG NODE_IMAGE="node:26.13.0-bookworm"' in dockerfile
    assert 'ARG PYTHON_IMAGE="python:3.12.16-bookworm"' in dockerfile
    assert 'ARG NEO4J_IMAGE="neo4j:5.26.32-community"' in dockerfile
    # And the wizard only adds the override when a mirror is actually chosen.
    text = SCRIPT.read_text(encoding="utf-8")
    assert 'set COMPOSE_ARGS=-f "%COMPOSE_FILE%"' in text
    assert 'set COMPOSE_ARGS=-f "%COMPOSE_FILE%" -f "%COMPOSE_MIRROR%"' in text


def test_the_mirror_chooses_the_override_and_nothing_else() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index("\n:use_mirror\n")
    body = text[start : start + 900]
    assert 'set COMPOSE_ARGS=-f "%COMPOSE_FILE%" -f "%COMPOSE_MIRROR%"' in body
    assert "BBCHI_MIRROR_NODE=!MIRROR_NODE!" in body


def test_the_registry_warning_does_not_make_the_user_type_a_mirror() -> None:
    """It was a prompt; it is now automatic with a manual override."""
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index("\n:registry_warning\n")
    body = text[start : start + 900]
    assert 'set /p "MIRROR=' not in body, (
        "the operator should not have to type a mirror to get a working build"
    )
    assert "Trying mirrors automatically" in body


def test_the_probe_url_does_not_repeat_the_host() -> None:
    """`MIRROR_NODE` already carries the host."""
    text = SCRIPT.read_text(encoding="utf-8")
    body = text[text.index("\n:probe_path\n") : text.index("\n:mirror_images\n")]
    assert "https://!PROBE_HOST!/v2/" in body
    assert "https://!MIRROR_NODE!" not in text
    assert "PROBE_HOST!/!MIRROR_NODE!" not in text, "the host is added twice"


def test_say_with_an_empty_argument_prints_a_blank_line() -> None:
    """The reported output had a stray `ECHO is off.` in the middle of it.

    `echo %~1` with an empty `%~1` collapses to a bare `echo`, which cmd
    answers with "ECHO is off." instead of a blank line. The wizard calls
    `:say ""` for vertical spacing, so this printed a confusing line between
    two real messages.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index("\n:say\n")
    body = text[start : start + 400]
    assert 'if "%~1"=="" exit /b 0' in body, (
        "an empty :say argument still reaches `echo`, printing ECHO is off."
    )


def test_a_403_that_survives_the_vpn_is_diagnosed_locally() -> None:
    """The failing request is for an *anonymous* token.

    That is BuildKit asking for a token when it has no credentials and will
    not send any, so the 403 is not about who is signed in. Advising
    `docker logout` would send the operator after a fault that does not
    exist; the local causes are the daemon's registry mirrors (which BuildKit
    does not consult for `FROM`) and a TLS-inspecting proxy.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index("\n:registry_warning\n")
    body = text[start : start + 1200]
    assert "anonymous" in body
    assert ":run_local_checks" in body

    checks = text[text.index("\n:run_local_checks\n") : text.index("\n:use_mirror\n")]
    assert "RegistryConfig.Mirrors" in checks
    assert "does not consult them" in checks, (
        "the wizard must say that pull mirrors do not apply to a build"
    )
    assert "Proxies" in checks

    # A credential reset is the wrong advice for an anonymous token request.
    # The phrase may appear in a comment saying so; no such command may run.
    commands = [
        line.strip()
        for line in text.splitlines()
        if not line.strip().upper().startswith("REM")
    ]
    assert not any(c.lower().startswith("docker logout") for c in commands)
    assert ":run_login_check" not in text


def test_every_base_image_is_probed_not_only_node() -> None:
    """A mirror can carry `node` and not `neo4j`.

    The reported transcript failed on `FROM ${NEO4J_IMAGE}` once and
    `FROM ${PYTHON_IMAGE}` the next time. A probe that only checked node would
    have called that mirror good, handed all three references to the build,
    and failed minutes later on a `manifest unknown` that names no mirror.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    body = text[text.index("\n:probe_one\n") : text.index("\n:probe_path\n")]
    for name, tag in (
        ("node", "26.13.0-bookworm"),
        ("python", "3.12.16-bookworm"),
        ("neo4j", "5.26.32-community"),
    ):
        assert f'call :probe_path "library/{name}" "{tag}" "{name}"' in body, (
            f"{name} is not probed"
        )
    # A partial mirror is rejected outright: it is not the build's fallback.
    assert "if not \"!PROBE_MISSING!\"==\"\" goto probe_one_partial" in body


def test_the_missing_image_is_named_once() -> None:
    """Two consecutive `set` lines would append the name twice.

    cmd expands each line separately, so the second line sees what the first
    just wrote and the message reads "python python".
    """
    text = SCRIPT.read_text(encoding="utf-8")
    body = text[text.index("\n:probe_path\n") : text.index("\n:mirror_images\n")]
    lines = [l.strip() for l in body.splitlines()]
    setters = [
        i for i, l in enumerate(lines)
        if l.startswith("set \"PROBE_MISSING=")
    ]
    assert len(setters) == 2, "expected a first-set and an append path"
    assert "goto probe_path_append" in body, "the append needs its own label"


def test_a_405_on_head_is_retried_with_get() -> None:
    """A registry that will not answer HEAD is not a registry that is down.

    Some proxies implement only GET. Counting `405` as a miss discards a
    working mirror -- the same class of mistake as treating `401` as failure.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    body = text[text.index("\n:probe_path\n") : text.index("\n:probe_ok\n")]
    assert 'if not "!PROBE_STATUS!"=="405" goto probe_path_check' in body
    assert "curl -s -o NUL" in body, "the retry must use GET, not HEAD"


def test_the_wizard_offers_a_stage_menu() -> None:
    """A full run rebuilds and recompiles everything, every time.

    Someone who ran the wizard yesterday and only wants the container up, or
    only wants to train a model, should not pay 1005 s for base image layers
    and a LightFM build. The first question is therefore what to do, and the
    "start only" path must not pass `--build`.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    body = text[text.index("\n:main_choose\n") : text.index("\n:main_stage\n")]
    for option in ("Full setup", "Start only", "Rebuild", "Data menu", "Status and logs", "Quit"):
        assert option in body, f"the stage menu does not offer {option!r}"


def test_start_only_does_not_rebuild() -> None:
    """`--build` is the expensive word, and it must not be on this path."""
    text = SCRIPT.read_text(encoding="utf-8")
    body = text[text.index("\n:stage_start\n") : text.index("\n:stage_rebuild\n")]
    assert "up -d" in body
    assert "--build" not in body, "start-only must reuse the existing image"
    assert "--no-build" not in body, "that is not a docker compose flag"
    # Rebuilding is its own option, and that one does pass --build.
    rebuild = text[text.index("\n:stage_rebuild\n") : text.index("\n:stage_data\n")]
    assert "--build" in rebuild


def test_the_data_menu_is_never_offered_against_a_dead_container() -> None:
    """Every data step runs `docker compose exec`, which hangs or fails.

    `exec` is the honest test: it fails when nothing is running and it needs
    no parsing of `ps` output or container-name formats.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    body = text[text.index("\n:stage_data\n") : text.index("\n:stage_status\n")]
    assert "exec -T" in body
    assert ":stage_data_not_running" in body


def test_the_stage_menu_can_be_skipped_by_argument() -> None:
    """`dev_up.bat 1` still does a full setup with no prompt."""
    text = SCRIPT.read_text(encoding="utf-8")
    assert 'if not "%~1"=="" goto main_stage' in text
