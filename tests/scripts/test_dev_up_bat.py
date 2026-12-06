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
