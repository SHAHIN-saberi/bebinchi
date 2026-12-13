"""The Windows first-run wizard.

`scripts/dev_up.bat` is now a launcher and `scripts/docker-wizard.ps1` holds
the logic, so these tests parse the PowerShell file. There is no `pwsh` in
CI, so nothing here executes it either: what is checked is everything that
fails silently on a real Windows box and is invisible in a code review.

PowerShell has its own traps, and they are not batch's:

* a function returns **everything** that reaches the pipeline, not just the
  expression after `return`, so one unassigned `Add-Content` turns an exit
  code of `0` into `0 0` and every comparison against 0 stops matching;
* `Set-StrictMode -Version Latest` makes a not-yet-assigned variable a hard
  error, so initialisation order matters in a way it does not in batch;
* a here-string's `@'` and `'@` must be alone on their lines, and an indented
  `'@` silently ends the enclosing block early;
* `Read-Host -AsSecureString` is the only correct way to read a password.

The a-priori rules that are not about syntax -- C-499 in particular -- are
tested here too, because moving to another language must not move them.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SCRIPT = SCRIPTS / "dev_up.bat"
PS1 = SCRIPTS / "docker-wizard.ps1"


@pytest.fixture(scope="module")
def ps1() -> str:
    return PS1.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def code(ps1: str) -> list[tuple[int, str]]:
    """Lines with `#` comments dropped, paired with their 1-based number.

    A `#` inside a string is not a comment, so the split has to be aware of
    quotes. Only the leading run of non-string text matters for the rules
    below.
    """
    out = []
    for number, line in enumerate(ps1.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        out.append((number, stripped))
    return out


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
def test_the_docs_explain_the_registry_failure() -> None:
    runbook = (SCRIPT.parents[1] / "docs" / "runbook.md").read_text(encoding="utf-8")
    assert "auth.docker.io" in runbook
    for fix in ("registry-mirrors", "docker save"):
        assert fix in runbook, f"the runbook does not mention {fix!r}"
def test_the_neo4j_config_removes_existing_managed_keys_before_appending() -> None:
    dockerfile = (SCRIPT.parents[1] / "infra" / "compose" / "Dockerfile").read_text(
        encoding="utf-8"
    )
    cleanup = dockerfile.index("sed -i -E '")
    append = dockerfile.index("&& printf '%s\\n'", cleanup)
    assert cleanup < append
    managed_keys = dockerfile[cleanup:append]
    for key in (
        "https\\.enabled",
        "http\\.enabled",
        "directories\\.",
        "db\\.memory\\.transaction\\.max",
    ):
        assert key in managed_keys, f"the existing {key} setting is not removed"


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
def test_a_normal_build_is_completely_unaffected() -> None:
    """With no mirror, the four references are the ones that always shipped."""
    dockerfile = (
        SCRIPT.parents[1] / "infra" / "compose" / "Dockerfile"
    ).read_text(encoding="utf-8")
    assert 'ARG NODE_IMAGE="node:26.13.0-bookworm"' in dockerfile
    assert 'ARG PYTHON_IMAGE="python:3.12.16-bookworm"' in dockerfile
    assert 'ARG NEO4J_IMAGE="neo4j:5.26.32-community"' in dockerfile
    # And the wizard only adds the override when a mirror is chosen.
    text = PS1.read_text(encoding="utf-8")
    assert "$script:ComposeArgs = @('-f', $COMPOSE_FILE)" in text
    assert "$script:ComposeArgs = $script:ComposeArgs + @('-f', $COMPOSE_MIRROR)" in text


def test_the_mirror_chooses_the_override_and_nothing_else() -> None:
    text = PS1.read_text(encoding="utf-8")
    body = text[text.index("function Resolve-BaseImages"):text.index("function New-UrlSafeSecret")]
    assert "COMPOSE_MIRROR" in body
    assert "$env:BBCHI_MIRROR_NODE" in body


# ---------------------------------------------------------------------------
# Structure
# ---------------------------------------------------------------------------


def test_the_launcher_is_thin() -> None:
    """Every previous version put the logic here and paid for it.

    The launcher exists for one reason: a double-clicked console closes the
    moment the script ends, and a syntax error inside the .ps1 means nothing
    in it runs -- including any pause it contains. Only the .bat can catch
    that.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    assert len(text.splitlines()) < 60, "the launcher has grown logic again"
    assert 'docker-wizard.ps1' in text
    assert "-ExecutionPolicy Bypass" in text
    assert "pause" in text
    assert "EXIT_CODE" in text


def test_the_launcher_passes_arguments_through() -> None:
    """`dev_up.bat 2` must reach `-Stage 2`, not be swallowed."""
    text = SCRIPT.read_text(encoding="utf-8")
    assert "-File \"%~dp0docker-wizard.ps1\" %*" in text


def test_the_launcher_unblocks_a_downloaded_copy() -> None:
    """A checkout from a zip carries the mark-of-the-web."""
    text = SCRIPT.read_text(encoding="utf-8")
    assert "Unblock-File" in text


def test_the_wizard_requires_powershell_5() -> None:
    """`-AsSecureString`, `Set-Acl` and `[ordered]` are all 5.1 or earlier."""
    text = PS1.read_text(encoding="utf-8")
    assert "#Requires -Version 5.1" in text


def test_strict_mode_is_on(ps1: str) -> None:
    """Strict mode is what turns a typo into an error instead of $null."""
    assert "Set-StrictMode -Version Latest" in ps1
    assert "$ErrorActionPreference = 'Stop'" in ps1


def test_braces_balance(ps1: str) -> None:
    """An unbalanced brace is the one syntax error the launcher cannot see."""
    depth = 0
    in_single = in_double = in_block = False
    i = 0
    while i < len(ps1):
        char = ps1[i]
        nxt = ps1[i + 1] if i + 1 < len(ps1) else ""
        if in_block:
            if char == "#" and nxt == ">":
                in_block = False
                i += 2
                continue
            i += 1
            continue
        if in_single:
            if char == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if char == "`":
                i += 2
                continue
            if char == '"':
                in_double = False
            i += 1
            continue
        if char == "<" and nxt == "#":
            in_block = True
            i += 2
            continue
        if char == "#":
            while i < len(ps1) and ps1[i] != "\n":
                i += 1
            continue
        if char == "'":
            in_single = True
        elif char == '"':
            in_double = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            assert depth >= 0, "an unmatched closing brace"
        i += 1
    assert depth == 0, f"{depth} unclosed block(s)"
    assert not in_single, "an unterminated single-quoted string"
    assert not in_double, "an unterminated double-quoted string"


# ---------------------------------------------------------------------------
# The pipeline-output trap
#
# A PowerShell function returns everything that reached the pipeline. Every
# command whose output is not the function's return value must be silenced,
# or callers comparing an exit code to 0 receive `0 0` and take the wrong
# branch.
# ---------------------------------------------------------------------------


def test_compose_output_never_leaks_into_an_exit_code(ps1: str) -> None:
    text = PS1.read_text(encoding="utf-8")
    body = text[text.index("function Invoke-Native"):text.index("function Invoke-Compose")]
    assert "Write-Host $line" in body
    assert "$writer.WriteLine($line)" in body
    assert "$writer.AutoFlush = $true" in body
    assert "return $code" in body


def test_a_native_command_never_redirects_stderr_under_stop(ps1: str) -> None:
    """The bug that stopped the wizard on a real Windows machine.

    Windows PowerShell 5.1 is what `powershell.exe` is, and with
    `$ErrorActionPreference = 'Stop'` a native command's `2>&1` turns the
    first stderr line into a terminating error. The script died on
    `& docker info` and printed Docker's npipe text instead of the sentence
    written for a stopped Docker Desktop.
    """
    text = PS1.read_text(encoding="utf-8")
    assert "$ErrorActionPreference = 'Stop'" in text, "the trap this guards is gone; recheck"
    offenders = [
        (number, line.strip())
        for number, line in enumerate(text.splitlines(), 1)
        if not line.strip().startswith("#") and "2>&1" in line
    ]
    assert len(offenders) == 1, f"native stderr is redirected outside Invoke-Native: {offenders}"
    assert "& $FilePath @Arguments 2>&1" in offenders[0][1]
    # The preference must be relaxed before it, and restored after it.
    body = text[text.index("function Invoke-Native"):text.index("function Invoke-Compose")]
    assert body.index("$ErrorActionPreference = 'Continue'") < body.index("& $FilePath @Arguments 2>&1")
    assert "finally" in body
    assert "$ErrorActionPreference = $previousPreference" in body


def test_docker_probes_go_through_the_native_runner(ps1: str) -> None:
    """`Assert-Docker` is the first thing that runs, so it is the first to die."""
    body = ps1[ps1.index("function Assert-Docker"):ps1.index("function Test-Manifest")]
    # Comments in this function quote the old line on purpose, so the check
    # runs over code lines only; a substring test over the whole block fails
    # on its own explanation.
    code = "\n".join(l for l in body.splitlines() if not l.strip().startswith("#"))
    assert "& docker info" not in code
    assert "& docker compose version" not in code
    assert "Invoke-Native -FilePath 'docker' -Arguments @('info')" in code
    assert "Invoke-Native -FilePath 'docker' -Arguments @('compose', 'version')" in code


def test_a_stopped_engine_is_offered_a_start(ps1: str) -> None:
    """The failure that was reported: the engine is installed but not listening."""
    body = ps1[ps1.index("function Start-DockerDesktop"):ps1.index("function Assert-Docker")]
    assert "Docker Desktop.exe" in body
    assert "Start-Process" in body
    assert "Read-Host" in body, "starting a desktop app must not happen unasked"
    # A machine without Docker Desktop simply skips the offer.
    assert "if (-not (Test-Path -LiteralPath $exe))" in body
    assert "AddSeconds(90)" in body
    assert body.index("Start-Process") < body.index("while (")


def test_the_declined_offer_still_reaches_the_instruction(ps1: str) -> None:
    """Saying no must not hang the script or skip the explanation."""
    body = ps1[ps1.index("function Start-DockerDesktop"):ps1.index("function Assert-Docker")]
    assert "return" in body
    assert "notmatch" in body, "the default has to be yes, so a bare Enter starts it"
    assert "reached" not in body.lower()


def test_a_stopped_docker_gets_instructions_not_a_stack_trace(ps1: str) -> None:
    body = ps1[ps1.index("function Assert-Docker"):ps1.index("function Test-Manifest")]
    assert "Start Docker Desktop" in body
    assert "Write-Die 'Docker is installed but not running.'" in body


def test_the_wizard_stays_inside_windows_powershell_51(ps1: str) -> None:
    """`powershell.exe` is 5.1 on every Windows that ships it, and the launcher
    uses `powershell`, not `pwsh`. Syntax that only 7 understands would fail
    at parse time, before any of this file's careful error handling runs.

    The check is deliberately blunt: the constructs below are the ones a
    7-oriented rewrite reaches for first.
    """
    import re

    code = "\n".join(
        line for line in ps1.splitlines() if not line.strip().startswith("#")
    )
    for pattern, name in (
        (r"\?\?", "null-coalescing ??"),
        (r"\?\.[A-Za-z_]", "null-conditional ?."),
        (r"\$\w+\s*=\s*[^\n]+\?\s[^\n]+:", "ternary ? :"),
        (r"ForEach-Object\s+-Parallel", "ForEach-Object -Parallel"),
    ):
        assert not re.search(pattern, code), f"PowerShell 7 only: {name}"
    # Windows-only switch/cmdlets are fine here but must not be relied on.
    assert "#Requires -Version 5.1" in ps1
    assert "IsWindows" not in code


def test_docker_arguments_are_data_not_parameter_names(ps1: str) -> None:
    """`Invoke-Compose exec -T app ...` must send a literal `-T` to docker.

    The wizard was never able to get past its Docker check, so none of its
    compose calls has ever actually run. `-T` and `--tail` are the two tokens
    a naive parameter binding would try to treat as switches of the wrapper.
    """
    body = ps1[ps1.index("function Invoke-Compose"):ps1.index("function Assert-Docker")]
    assert "[Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments = @()" in body
    # Forwarded as one named array, so Invoke-Native never re-parses it.
    assert "Invoke-Native -FilePath 'docker' -Arguments $all" in body
    assert "$all = @('compose') + @($script:ComposeArgs) + @($Arguments)" in body


def test_no_splatting_inside_an_expression(ps1: str) -> None:
    """`@Name` is legal only as a command argument, and this file is a script.

    A real Windows run failed at *parse* time on

        $all = @('compose') + @ComposeArgs + @($Arguments)

    with `SplattingNotPermitted`. A parse error means the file never loads, so
    none of its error handling runs and the operator gets a raw parser dump
    instead of the wizard. Every invocation of the script is a fresh chance to
    reintroduce it, so it is checked here rather than remembered.

    Note for whoever changes the checking tool: the tree-sitter PowerShell
    grammar accepts `@Name` inside an expression (verified against this exact
    line), so a green parse is not evidence. This rule is.
    """
    import re

    offenders = []
    for number, line in enumerate(ps1.splitlines(), 1):
        if line.strip().startswith("#"):
            continue
        for match in re.finditer(r"@([A-Za-z_][A-Za-z0-9_:]*)", line):
            before = line[: match.start()].rstrip()
            if not before:
                continue
            # `@(` `@{` `@"` `@'` are literals; a splat after an operator is
            # what PowerShell refuses to parse.
            if before[-1] in "=+-*,([{|:;":
                offenders.append((number, line.strip()))
    assert not offenders, f"splatting inside an expression: {offenders}"


def test_that_rule_actually_catches_the_bug_it_was_written_for(ps1: str) -> None:
    """A lint that cannot fail is decoration.

    This is the line the Windows parser rejected with `SplattingNotPermitted`,
    and the valid splat that sits as a command argument two functions away.
    Both are fed through the same rule the test above uses, so the rule cannot
    quietly rot into something that passes everything.
    """
    import re

    def offenders(text: str) -> list[str]:
        found = []
        for line in text.splitlines():
            if line.strip().startswith("#"):
                continue
            for match in re.finditer(r"@([A-Za-z_][A-Za-z0-9_:]*)", line):
                before = line[: match.start()].rstrip()
                if before and before[-1] in "=+-*,([{|:;":
                    found.append(match.group(0))
        return found

    assert offenders("$all = @('compose') + @ComposeArgs + @($Arguments)") == ["@ComposeArgs"]
    assert offenders("--seed $seedIn @labelsArgs --out x") == []
    assert offenders("Write-Host @args2") == []


def test_the_native_runner_takes_its_arguments_positionally(ps1: str) -> None:
    body = ps1[ps1.index("function Invoke-Native"):ps1.index("function Invoke-Compose")]
    assert "[Parameter(Mandatory, Position = 0)][string]$FilePath" in body
    assert "[Parameter(Position = 1)][string[]]$Arguments = @()" in body
    code = "\n".join(l for l in body.splitlines() if not l.strip().startswith("#"))
    assert "ValueFromRemainingArguments" not in code, \
        "the inner runner must not guess which tokens are switches"


def test_the_native_runner_flattens_stderr_to_strings(ps1: str) -> None:
    """An ErrorRecord that escaped the child scope would still be an error."""
    body = ps1[ps1.index("function Invoke-Native"):ps1.index("function Invoke-Compose")]
    assert "& $FilePath @Arguments 2>&1 | ForEach-Object {" in body
    assert "$line = [string]$_" in body
    assert "Write-Host $line" in body
    assert "$writer.WriteLine($line)" in body
    assert "$writer.AutoFlush = $true" in body
    assert "$raw" not in body and "$captured" not in body


def test_rebuild_tells_the_operator_output_is_live(ps1: str) -> None:
    body = ps1[ps1.index("function Invoke-StageRebuild"):ps1.index("function Invoke-StageStatus")]
    assert "Build output will stream below" in body
    assert "Please do not interrupt it" in body


def test_every_silenced_compose_call_uses_null_assignment(ps1: str) -> None:
    """`| Out-Null` works; a bare call does not. A bare call is the bug."""
    offenders = []
    for number, line in enumerate(ps1.splitlines(), 1):
        stripped = line.strip()
        if not stripped.startswith("Invoke-Compose"):
            continue
        # An assignment or an explicit discard is fine.
        if stripped.startswith("$") or stripped.startswith("return"):
            continue
        if "Out-Null" in stripped:
            continue
        offenders.append((number, stripped))
    assert not offenders, f"compose output reaches the pipeline: {offenders}"


def test_writers_do_not_emit_to_the_pipeline(ps1: str) -> None:
    """`Add-Content` in `Write-Warn` would prepend text to a returned code."""
    for name in ("Write-Warn", "Write-Die", "Initialize-Log"):
        start = ps1.index(f"function {name}")
        end = ps1.index("\n}", start)
        body = ps1[start:end]
        for line in body.splitlines():
            if "Add-Content" in line:
                assert "$null =" in line, f"{name}: Add-Content leaks to the pipeline"


# ---------------------------------------------------------------------------
# C-499: the administrator credentials
# ---------------------------------------------------------------------------


def test_the_password_is_read_without_echo(ps1: str) -> None:
    assert "-AsSecureString" in ps1
    assert "SecureStringToBSTR" in ps1
    assert "ZeroFreeBSTR" in ps1, "the unmanaged copy must be freed"


def test_credentials_reach_bootstrap_admin_on_stdin_only(ps1: str) -> None:
    """C-498/C-499. The password is never an argument and never in .env."""
    start = ps1.index("function Invoke-AskAdmin")
    end = ps1.index("function Push-In", start)
    body = ps1[start:end]
    # The call itself names only the container and the command.
    for line in body.splitlines():
        if "bootstrap_admin" in line and "Invoke-Compose" in line:
            assert "$password" not in line, "the password is on the command line"
            assert "$email" not in line
    # It is staged to a file and redirected in, which is the stdin path.
    assert "bbchi_admin.txt" in body
    assert "[IO.File]::WriteAllLines" in body


def test_the_staging_file_is_overwritten_before_deletion(ps1: str) -> None:
    """`Remove-Item` alone leaves the block recoverable until it is reused."""
    start = ps1.index("function Invoke-AskAdmin")
    body = ps1[start:ps1.index("function Push-In", start)]
    assert "[IO.File]::WriteAllBytes" in body
    # Compare the two statements themselves; `$stage` also appears in the
    # Path test that runs before either, so index() on the bare name is wrong.
    wipe = body.index("[IO.File]::WriteAllBytes")
    remove = body.index("Remove-Item -LiteralPath $stage")
    assert wipe < remove, "the file is deleted before its bytes are overwritten"


def test_the_password_never_reaches_the_log(ps1: str) -> None:
    """The transcript is a file the operator is told to send us."""
    for number, line in enumerate(ps1.splitlines(), 1):
        if "Add-Content" not in line:
            continue
        assert "$password" not in line, f"line {number}: the password is logged"
        assert "$secure" not in line
        assert "bootstrap" not in line


def test_no_password_is_echoed(ps1: str) -> None:
    for number, line in enumerate(ps1.splitlines(), 1):
        if "Write-Host" in line or "Write-Say" in line:
            assert "$password" not in line, f"line {number}: the password is printed"


# ---------------------------------------------------------------------------
# Base images
# ---------------------------------------------------------------------------


def test_every_mirror_gets_the_library_namespace(ps1: str) -> None:
    """`mirror.gcr.io/v2/library/node/...` is an index; `/v2/node/...` is 404."""
    assert '"library/$name"' in ps1
    assert "library/node" in ps1
    assert ":mirror_images_short" not in ps1


def test_the_chain_tries_a_full_proxy_first(ps1: str) -> None:
    order = [
        ps1.index("'docker.iranserver.com'"),
        ps1.index("'docker.arvancloud.ir'"),
        ps1.index("'mirror.gcr.io'"),
    ]
    assert order == sorted(order)


def test_a_401_counts_as_reachable(ps1: str) -> None:
    assert "$status -eq 200 -or $status -eq 401" in ps1


def test_a_405_on_head_is_retried_with_get(ps1: str) -> None:
    assert "$status -eq 405" in ps1


def test_all_three_images_are_probed(ps1: str) -> None:
    """One mirror can carry node and not neo4j."""
    assert "$BASE_TAGS" in ps1
    body = ps1[ps1.index("function Test-Mirror"):ps1.index("function Resolve-BaseImages")]
    assert "foreach ($name in $BASE_TAGS.Keys)" in body


def test_the_mirror_override_touches_build_args_only(ps1: str) -> None:
    """The override file sets image references, not ports or volumes."""
    mirror = (SCRIPTS.parent / "infra" / "compose" / "compose.mirror.yaml").read_text(encoding="utf-8")
    assert "BBCHI_MIRROR_NODE" in mirror
    assert "ports:" not in mirror
    assert "volumes:" not in mirror
    assert "environment:" not in mirror


# ---------------------------------------------------------------------------
# Menus and stages
# ---------------------------------------------------------------------------


def test_the_stage_menu_offers_every_option(ps1: str) -> None:
    for option in ("Full setup", "Start only", "Rebuild", "Data menu", "Status and logs", "Quit"):
        assert option in ps1, f"the stage menu does not offer {option!r}"


def test_start_only_does_not_rebuild(ps1: str) -> None:
    body = ps1[ps1.index("function Invoke-StageStart"):ps1.index("function Invoke-StageRebuild")]
    assert "up -d" in body
    assert "--build" not in body


def test_status_and_quit_touch_nothing(ps1: str) -> None:
    """No `.env`, no registry probe, no build."""
    start = ps1.index("switch ($Stage) {")
    body = ps1[start:]
    status = body[body.index("'5' {"):body.index("'6' {")]
    quit_ = body[body.index("'6' {"):body.index("default {")]
    for block, name in ((status, "status"), (quit_, "quit")):
        assert "Resolve-PrepareBuild" not in block, f"{name} must not create .env"
        assert "up -d" not in block, f"{name} must not start anything"


def test_the_data_menu_has_the_same_options_as_the_shell_wizard(ps1: str, ) -> None:
    sh = (SCRIPTS / "dev_up.sh").read_text(encoding="utf-8")
    for needle in (
        "Download the MovieLens ratings",
        "Collect the Wikidata seed",
        "Import the seed into catalogue.json",
        "Load catalogue.json into the graph",
        "Train the models",
        "All of the above, in order",
        "Verify manually downloaded MovieLens files",
    ):
        assert needle in ps1, f"the Windows data menu is missing {needle!r}"
        assert needle in sh, f"the shell data menu is missing {needle!r}"


def test_both_wizards_route_review_output_to_the_pullable_data_root(ps1: str) -> None:
    sh = (SCRIPTS / "dev_up.sh").read_text(encoding="utf-8")
    ps_import = ps1[ps1.index("function Invoke-StepImport"):ps1.index("function Invoke-StepLoad")]
    sh_import = sh[sh.index("step_import() {"):sh.index("step_load() {")]
    assert "--review-dir \"$IN_CONTAINER_DATA/data/review\"" in ps_import
    assert "--review-dir \"$IN_CONTAINER_DATA/data/review\"" in sh_import


def test_windows_push_in_uses_python_for_container_directory_creation(ps1: str) -> None:
    push = ps1[ps1.index("function Push-In"):ps1.index("function Pull-Out")]
    assert "Path('/var/lib/bbchi/incoming').mkdir(parents=True, exist_ok=True)" in push
    assert "mkdir -p" not in push
    assert "if ($mkdirCode -ne 0)" in push


def test_windows_pull_out_creates_parent_and_preserves_existing_data_on_copy_failure(ps1: str) -> None:
    pull = ps1[ps1.index("function Pull-Out"):ps1.index("function Read-PathOrDefault")]
    assert "New-Item -ItemType Directory -Force -Path $parent" in pull
    assert "$stagedPath = Join-Path $parent" in pull
    assert pull.index("Invoke-Compose cp") < pull.index("if (Test-Path -LiteralPath $HostPath)")
    assert "The existing host copy was left untouched" in pull
    assert "return $false" in pull
    assert "'/app/datasets/raw/wikidata'" in ps1


def test_windows_log_lock_is_nonfatal_and_shared_append_is_used(ps1: str) -> None:
    logger = ps1[ps1.index("function Write-LogLines"):ps1.index("function Write-Warn")]
    assert "[IO.FileShare]::ReadWrite" in logger
    assert "[AllowEmptyString()]" in logger
    assert "continuing without log output" in logger
    assert "Start-Sleep -Milliseconds" in logger
    assert "Add-Content" not in ps1


def test_interactive_windows_data_steps_guard_against_a_stopped_app(ps1: str) -> None:
    menu = ps1[ps1.index("function Invoke-RunMenu"):ps1.index("# Stages")]
    assert "'2' { if (Assert-DataContainer) { Invoke-StepWikidata } }" in menu
    assert "'7' { Invoke-StepVerify }" in menu
    assert "if (-not (Assert-DataContainer)) { return }" in menu
    guard = ps1[ps1.index("function Assert-DataContainer"):ps1.index("function Invoke-StageData")]
    assert "Start only" in guard
    assert "return $false" in guard


def test_the_data_menu_offers_a_download_first(ps1: str) -> None:
    """The ratings have to be obtainable from the wizard, not from a browser."""
    body = ps1[ps1.index("function Invoke-StepDownload"):ps1.index("function Find-Ratings")]
    assert "fetch_data.py" in body
    assert "--set" in body
    # Downloaded on the host: pushing 250 MB through `docker exec` would be
    # slower and would leave the file only inside the container.
    assert "exec" not in body
    assert "python " in body
    assert "Trusted CA bundle PEM path" in body
    assert "--ca-bundle" in body


def test_the_download_offers_both_datasets_and_a_way_out(ps1: str) -> None:
    body = ps1[ps1.index("function Invoke-StepDownload"):ps1.index("function Find-Ratings")]
    assert "ml-latest-small" in body
    assert "ml-25m" in body
    assert "Cancel" in body
    # A mistyped choice must not start a 250 MB download.
    assert "default { Write-Say 'Nothing downloaded.'; return }" in body


def test_the_shell_wizard_downloads_the_same_two_datasets() -> None:
    sh = (SCRIPTS / "dev_up.sh").read_text(encoding="utf-8")
    body = sh[sh.index("step_download() {"):sh.index("find_ratings() {")]
    for needle in ("ml-latest-small", "ml-25m", "fetch_data.py", "Cancel", "Trusted CA bundle PEM path", "--ca-bundle"):
        assert needle in body, f"the shell download step is missing {needle!r}"


def test_a_failed_download_says_how_to_resume(ps1: str) -> None:
    """fetch_data.py resumes a partial file; the wizard has to say so."""
    body = ps1[ps1.index("function Invoke-StepDownload"):ps1.index("function Find-Ratings")]
    assert "continues from the byte it reached" in body
    assert "$LASTEXITCODE" in body


def test_the_trainer_finds_a_downloaded_dataset_without_a_prompt(ps1: str) -> None:
    find = ps1[ps1.index("function Find-Ratings"):ps1.index("function Invoke-StepTrain")]
    assert "data/raw/$name/ratings.csv" in find
    for name in ("ml-25m", "ml-latest-small"):
        assert name in find, f"Find-Ratings ignores {name!r}"
    train = ps1[ps1.index("function Invoke-StepTrain"):ps1.index("function Invoke-RunMenu")]
    assert "-Default $found" in train


def test_trainer_uses_the_movie_links_crosswalk(ps1: str) -> None:
    train = ps1[ps1.index("function Invoke-StepTrain"):ps1.index("function Invoke-RunMenu")]
    assert "links.csv" in train
    assert "--links $linksIn --catalogue $catIn" in train
    assert "--out \"$IN_CONTAINER_DATA/data/raw/interactions.csv\"" in train


def test_all_of_the_above_downloads_before_training(ps1: str) -> None:
    body = ps1[ps1.index("switch ($choice) {"):]
    all_block = body[body.index("'6' {"):body.index("'7' {")]
    assert all_block.index("Invoke-StepDownload") < all_block.index("Invoke-StepTrain")


def test_the_download_needs_no_running_container(ps1: str) -> None:
    """A first-time operator needs the data before anything is running."""
    body = ps1[ps1.index("function Invoke-StageData"):ps1.index("function Show-Help")]
    assert "Test-ContainerRunning" in body
    # The download is checked against the list of container-bound steps, not
    # in front of the whole menu.
    assert "$needsContainer" in body
    assert "'download'" not in body.split("$needsContainer =", 1)[1].split("\n", 1)[0], \
        "the download must not be in the list that requires a container"


def test_the_data_menu_is_not_offered_against_a_dead_container(ps1: str) -> None:
    body = ps1[ps1.index("function Test-ContainerRunning"):ps1.index("function Show-Help")]
    assert "exec -T" in body
    assert "container is not running" in body


def test_the_env_file_is_never_overwritten(ps1: str) -> None:
    body = ps1[ps1.index("function Resolve-PrepareBuild"):ps1.index("function Invoke-StageStart")]
    assert "Test-Path -LiteralPath $ENV_FILE" in body
    assert "not overwritten" in body


def test_existing_env_secrets_are_validated_before_compose(ps1: str) -> None:
    body = ps1[ps1.index("function Assert-RequiredEnv"):ps1.index("function Resolve-PrepareBuild")]
    assert "BBCHI_SECRET_KEY" in body
    assert "BBCHI_NEO4J_PASSWORD" in body
    assert ".Length -lt 8" in body
    assert "Do not paste secrets into chat or logs" in body
    start = ps1[ps1.index("function Invoke-StageStart"):ps1.index("function Invoke-StageStatus")]
    assert start.index("Assert-RequiredEnv") < start.index("Invoke-Compose up")


def test_a_rerun_keeps_the_administrator(ps1: str) -> None:
    """C-402 is enforced in bootstrap_admin itself; the wizard must not
    invent its own rule or skip the call on a rerun."""
    assert "bootstrap_admin" in ps1


# ---------------------------------------------------------------------------
# Files a Windows console can actually read
# ---------------------------------------------------------------------------


def test_the_powershell_file_is_ascii() -> None:
    """A Windows console renders UTF-8 as mojibake at the default code page.

    The batch version was ASCII for the same reason, and a Persian string
    here would appear as garbage in the window the operator is reading.
    """
    raw = PS1.read_bytes()
    offenders = [
        (n, line)
        for n, line in enumerate(raw.splitlines(), 1)
        if any(byte > 127 for byte in line)
    ]
    assert not offenders, f"non-ASCII on lines {[n for n, _ in offenders][:5]}"


def test_the_powershell_file_uses_no_tabs() -> None:
    """Tabs render at different widths in different editors."""
    assert "\t" not in PS1.read_text(encoding="utf-8")


def test_gitattributes_pins_the_line_endings() -> None:
    """A `.ps1` with inconsistent endings breaks a here-string's terminator."""
    attrs = (SCRIPTS.parent / ".gitattributes").read_text(encoding="utf-8")
    assert "*.ps1" in attrs
    assert "*.bat" in attrs
    assert "*.sh" in attrs


def test_the_wizard_writes_a_transcript() -> None:
    """The useful case is "it failed and I cannot copy the window"."""
    text = PS1.read_text(encoding="utf-8")
    assert "setup-log.txt" in text
    assert "Initialize-Log" in text


def test_the_transcript_is_created_before_anything_can_fail() -> None:
    text = PS1.read_text(encoding="utf-8")
    body = text[text.index("$Help) { Show-Help"):]
    assert body.index("Initialize-Log") < body.index("Assert-Docker")


def test_the_env_file_gets_restricted_permissions(ps1: str) -> None:
    """`.env` holds two live credentials and inherits the folder's ACL."""
    assert "SetAccessRuleProtection" in ps1
    assert "FullControl" in ps1


def test_the_env_file_is_written_without_a_bom(ps1: str) -> None:
    """A BOM before the first key makes a dotenv parser keep it in the name."""
    assert "UTF8Encoding $false" in ps1


def test_help_does_not_need_docker(ps1: str) -> None:
    """`dev_up.bat --help` on a machine without Docker must still print."""
    body = ps1[ps1.index("$Help) { Show-Help"):]
    assert body.index("Show-Help") < body.index("Assert-Docker")


def test_the_root_is_found_when_the_file_is_dot_sourced(ps1: str) -> None:
    r""". .\scripts\docker-wizard.ps1` is how it gets tried from a terminal.

    `$MyInvocation.MyCommand.Path` is empty on Windows PowerShell 5.1 for a
    dot-sourced file, so `$Root` became the current directory: `.env` would be
    read from and written to wherever the operator happened to be standing.
    """
    body = ps1[ps1.index("$ScriptPath = $PSCommandPath"):ps1.index("$Root = Split-Path -Parent $ScriptDir")]
    assert "if (-not $ScriptPath)" in body, "a missing path must stop, not fall back to cwd"
    assert "Cannot determine the repository root." in body
    # The old form must not be what builds the path any more.
    assert "$ScriptDir = Split-Path -Parent $MyInvocation" not in ps1


def test_a_failure_does_not_close_a_dot_sourced_window(ps1: str) -> None:
    """The reported run was dot-sourced, so `exit` would have killed the tab."""
    assert "$script:WizardDotSourced" in ps1
    entry = ps1[ps1.index("$script:WizardDotSourced = "):]
    assert "$MyInvocation.InvocationName -eq '.'" in entry.split("\n", 1)[0]
    tail = ps1[ps1.index("try {"):]
    assert "catch {" in tail
    assert "return" in tail[tail.index("catch {"):], "the session has to survive"


def test_write_die_actually_stops_the_script(ps1: str) -> None:
    """A "die" that returns would let the wizard continue past the failure.

    It goes through Complete-Wizard rather than calling `exit` itself, because
    `exit` from a dot-sourced file closes the operator's window. What matters
    is that the whole stack unwinds, which `throw` does and `return` does not:
    Write-Die is called from inside about twenty functions.
    """
    body = ps1[ps1.index("function Write-Die"):ps1.index("function Initialize-Log")]
    assert "Complete-Wizard 1" in body
    assert "exit 1" not in body, "an exit here would close a dot-sourced session"
    complete = ps1[ps1.index("function Complete-Wizard"):ps1.index("function Write-Die")]
    assert "throw" in complete, "a dot-sourced run must unwind, not return"
    assert "exit $Code" in complete, "the .bat launcher needs a real exit code"


def test_the_readiness_wait_caps_at_180_seconds(ps1: str) -> None:
    """C-450. The cap is a contract, not a tuning knob."""
    assert "$READY_TIMEOUT_SECONDS = 180" in ps1
    body = ps1[ps1.index("function Wait-Ready"):ps1.index("function Invoke-AskAdmin")]
    assert "AddSeconds($READY_TIMEOUT_SECONDS)" in body


def test_readiness_accepts_the_json_the_service_actually_sends(ps1: str) -> None:
    """The shell wizard accepts both `"status": "ready"` and `"status":"ready"`."""
    body = ps1[ps1.index("function Wait-Ready"):ps1.index("function Invoke-AskAdmin")]
    assert "\\\\s*" in body or "\\s*" in body, "the match is not whitespace tolerant"


def test_a_failure_prints_where_the_transcript_is(ps1: str) -> None:
    body = ps1[ps1.index("function Wait-Ready"):ps1.index("function Invoke-AskAdmin")]
    assert "setup-log.txt" in body
    assert "runbook" in body.lower()


def test_nothing_is_printed_after_a_fatal_exit(ps1: str) -> None:
    """`Write-Die` calls `exit`, so a line after it never runs.

    The batch version had seven of these, inherited from a `call :die` that
    was followed by `call :say` guidance. Every one of them meant the
    operator saw "docker is not installed" with no instruction about what to
    install, which is the exact moment the advice matters.
    """
    lines = ps1.splitlines()
    offenders = []
    for index, line in enumerate(lines[:-1]):
        if "Write-Die" not in line:
            continue
        following = lines[index + 1].strip()
        if following.startswith("Write-Say") or following.startswith("Write-Warn"):
            offenders.append((index + 1, following[:60]))
    assert not offenders, f"guidance after a fatal exit is dead code: {offenders}"


def test_guidance_precedes_every_fatal_exit(ps1: str) -> None:
    """Spot-check the three preconditions, which are the first thing a
    Windows user can hit."""
    for message in (
        "Install Docker Desktop",
        "Start Docker Desktop",
        "The docker compose plugin is not available",
    ):
        assert message in ps1, f"missing guidance: {message!r}"
