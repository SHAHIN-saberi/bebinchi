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
