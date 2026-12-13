"""The first-run wizard's data menu.

`scripts/dev_up.sh` is the only path most operators will ever take through this
project, and it cannot be run in CI: it needs Docker, a build, and a network.
What can be pinned without any of that is the part that decides *what it
invokes and with which paths* — which is exactly where a silent bug costs an
operator an evening.

The tests below run the real functions from the real file. They stub the three
boundaries (`docker compose exec`, `docker compose cp`, and the menu prompt), so
a wrong argument, a path that only exists on the host, or prompt text leaking
into a captured value fails here.

Nothing in this file asserts that the scripts the wizard calls *work*; the
runbook and `tests/scripts/test_load_catalogue.py` cover those. This covers the
wiring between them.
"""

from __future__ import annotations

import os
import subprocess
import textwrap
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "dev_up.sh"


def bash(body: str, stdin: str = "", env: dict[str, str] | None = None) -> str:
    """Source the wizard's functions and run `body` against stubbed boundaries."""
    preamble = textwrap.dedent(
        """
        set -uo pipefail
        ROOT=/repo
        APP_SERVICE=app
        IN_CONTAINER_DATA=/var/lib/bbchi
        COMPOSE_FILE=/repo/infra/compose/compose.yaml
        APP_PORT=8000

        # Every prompt and every command is recorded, so a test can assert on
        # what was requested rather than on human-facing decoration.
        say()  { printf 'SAY %s\\n' "$*"; }
        warn() { printf 'WARN %s\\n' "$*" >&2; }
        die()  { printf 'DIE %s\\n' "$*" >&2; exit 1; }

        in_container() { printf 'EXEC %s\\n' "$*"; }
        # The download step runs the host's python, not the container's.
        python3() {
          printf 'PYTHON %s\\n' "$*"
          return "${STUB_DOWNLOAD_RC:-0}"
        }
        docker() {
          printf 'DOCKER %s\\n' "$*"
          # `compose cp` and `exec ... mkdir` are the only uses that matter.
          return 0
        }
        """
    )
    script = textwrap.dedent(
        f"""
        {preamble}
        source <(sed -n '/^# The prompt goes to stderr/,/^}}/p' {SCRIPT})
        source <(sed -n '/^default_if_exists()/,/^}}/p' {SCRIPT})
        source <(sed -n '/^push_in()/,/^}}/p' {SCRIPT})
        source <(sed -n '/^pull_out()/,/^}}/p' {SCRIPT})
        source <(sed -n '/^step_wikidata/,/^}}/p' {SCRIPT})
        source <(sed -n '/^step_download/,/^}}/p' {SCRIPT})
        source <(sed -n '/^step_verify/,/^}}/p' {SCRIPT})
        source <(sed -n '/^find_ratings/,/^}}/p' {SCRIPT})
        source <(sed -n '/^step_import/,/^}}/p' {SCRIPT})
        source <(sed -n '/^step_load/,/^}}/p' {SCRIPT})
        source <(sed -n '/^step_train/,/^}}/p' {SCRIPT})
        source <(sed -n '/^# The menu/,/^}}/p' {SCRIPT})
        """
    ) + body
    result = subprocess.run(
        ["bash", "-c", script],
        input=stdin,
        capture_output=True,
        text=True,
        env={**os.environ, **(env or {})},
        timeout=30,
    )
    return result.stdout + result.stderr


@pytest.fixture(scope="module")
def wizard() -> str:
    text = SCRIPT.read_text(encoding="utf-8")
    for name in (
        "run_menu",
        "step_wikidata",
        "step_import",
        "step_load",
        "step_train",
        "push_in",
        "ask_path",
        "default_if_exists",
    ):
        assert name in text, f"{name} disappeared from the wizard"
    return text


def test_the_menu_offers_every_pipeline_step(wizard: str) -> None:
    """A step that exists but is not offered may as well not exist."""
    menu = wizard[wizard.index("# The menu"):]
    for label in (
        "Download the MovieLens ratings",
        "Collect the Wikidata seed",
        "Import the seed into catalogue.json",
        "Load catalogue.json into the graph",
        "Train the models",
        "Verify manually downloaded MovieLens files",
    ):
        assert label in menu, label


def test_menu_eight_runs_nothing() -> None:
    out = bash("run_menu", stdin="8\n")
    assert "Nothing else to do." in out
    assert "EXEC" not in out
    assert "DOCKER" not in out
    assert "PYTHON" not in out


def test_the_download_is_a_menu_choice() -> None:
    """The operator should not have to leave the wizard to get the data."""
    out = bash("run_menu", stdin="1\n1\n")
    assert "fetch_data.py" in out
    assert "--set ml-latest-small" in out


def test_wikidata_copy_uses_collector_workdir_and_does_not_claim_failed_copy() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    assert 'pull_out "/app/datasets/raw/wikidata"' in text
    assert 'pull_out "$IN_CONTAINER_DATA/datasets/raw/wikidata"' not in text
    body = text[text.index("pull_out() {"):text.index("# Ask for a path")]
    assert 'mkdir -p "$parent"' in body
    assert '"$staged"' in body
    assert "existing host files were left untouched" in body


def test_manual_movie_lens_verification_is_a_menu_option(tmp_path: Path) -> None:
    source = tmp_path / "ml-25m.zip"
    source.write_bytes(b"test placeholder")
    out = bash(f'ROOT={tmp_path}; run_menu', stdin=f"7\n2\n{source}\n")
    assert "verify_movielens.py" in out
    assert f"--set ml-25m --source {source}" in out
    assert "https://files.grouplens.org/datasets/movielens/ml-25m.zip" in out


def test_the_download_offers_the_big_dataset_too() -> None:
    out = bash("run_menu", stdin="1\n2\n")
    assert "--set ml-25m" in out


def test_the_download_menu_passes_a_ca_bundle_path_as_one_argument() -> None:
    ca_bundle = "/tmp/corporate certs/root-ca.pem"
    out = bash("run_menu", stdin=f"1\n2\n{ca_bundle}\n")
    assert f"--ca-bundle {ca_bundle}" in out


def test_cancelling_the_download_runs_nothing() -> None:
    out = bash("run_menu", stdin="1\n3\n")
    assert "Nothing downloaded." in out
    assert "PYTHON" not in out


def test_a_failed_download_is_reported_and_does_not_abort_the_menu() -> None:
    out = bash("run_menu", stdin="1\n1\n", env={"STUB_DOWNLOAD_RC": "1"})
    assert "did not finish" in out


def test_train_finds_the_small_dataset_when_it_is_the_one_present(tmp_path) -> None:
    """`fetch_data.py` defaults to ml-latest-small; the trainer must follow it."""
    root = tmp_path / "repo"
    (root / "data/raw/ml-latest-small").mkdir(parents=True)
    (root / "data/raw/ml-latest-small/ratings.csv").write_text("userId\n")
    out = bash(f'ROOT={root}; find_ratings', stdin="")
    assert "ml-latest-small/ratings.csv" in out


def test_a_preset_skips_the_prompt() -> None:
    """`dev_up.sh 4 download` is the non-interactive form of the menu."""
    out = bash('run_menu download', stdin="")
    assert "fetch_data.py" in out
    assert "What would you like to do?" not in out


def test_host_only_movie_lens_steps_skip_docker_entirely() -> None:
    """Manual downloads and verification work before the app starts."""
    text = SCRIPT.read_text(encoding="utf-8")
    guard = text[text.index("needs_docker() {"):text.index("prepare_build() {")]
    assert '"${2:-}" == "download" || "${2:-}" == "verify"' in guard
    body = text[text.index('if needs_docker "${1:-}" "${2:-}"; then'):]
    assert body.index("docker compose version") < body.index("fi")

def test_a_preset_still_downloads_the_chosen_size() -> None:
    out = bash('run_menu 1', stdin="2\n")
    assert "--set ml-25m" in out


def test_an_unknown_choice_runs_nothing_and_says_so() -> None:
    out = bash("run_menu", stdin="9\n")
    assert "Not a menu option" in out
    assert "EXEC" not in out


def test_empty_input_finishes_setup() -> None:
    """Pressing Enter at the menu must not silently start a network download."""
    out = bash("run_menu", stdin="\n")
    assert "Nothing else to do." in out
    assert "EXEC" not in out


def test_existing_env_with_blank_graph_password_stops_before_compose(tmp_path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "BBCHI_SECRET_KEY=present-secret\nBBCHI_NEO4J_PASSWORD=\n",
        encoding="utf-8",
    )
    script = textwrap.dedent(f"""
        set -uo pipefail
        ENV_FILE={str(env_file)!r}
        say() {{ printf 'SAY %s\\n' "$*"; }}
        warn() {{ printf 'WARN %s\\n' "$*" >&2; }}
        die() {{ printf 'DIE %s\\n' "$*" >&2; exit 1; }}
        source <(sed -n '/^validate_required_env()/,/^}}/p' {SCRIPT})
        validate_required_env
    """)
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=10)
    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert "BBCHI_NEO4J_PASSWORD" in output
    assert "Required .env settings are incomplete" in output
    assert "present-secret" not in output


def test_a_valid_existing_env_passes_validation(tmp_path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "BBCHI_SECRET_KEY=secret-value\nBBCHI_NEO4J_PASSWORD=graph-password-long\n",
        encoding="utf-8",
    )
    script = textwrap.dedent(f"""
        set -uo pipefail
        ENV_FILE={str(env_file)!r}
        say() {{ printf 'SAY %s\\n' "$*"; }}
        warn() {{ printf 'WARN %s\\n' "$*" >&2; }}
        die() {{ printf 'DIE %s\\n' "$*" >&2; exit 1; }}
        source <(sed -n '/^validate_required_env()/,/^}}/p' {SCRIPT})
        validate_required_env
    """)
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_collector_runs_inside_the_container() -> None:
    """The collector imports `requests`; on the host it may not exist."""
    out = bash("step_wikidata", stdin="")
    assert "EXEC python google_drive/collect_wikidata_seed.py" in out


def test_import_fails_loudly_without_a_seed() -> None:
    """No seed and no existing default must stop, not run with an empty path."""
    out = bash("step_import", stdin="\n\n")
    assert "A seed CSV is required" in out
    assert "import_catalogue.py" not in out


def test_import_uses_container_paths_for_both_sides(tmp_path: Path) -> None:
    """The image has no `data/` or `datasets/`, so a host path cannot be passed.

    A host path would either not exist in the container or be resolved against
    the wrong root, and the operator would see a file-not-found for a file they
    can see on their own disk.
    """
    seed = tmp_path / "seed.csv"
    seed.write_text("qid,title_en\nQ1,A\n", encoding="utf-8")
    out = bash("step_import", stdin=f"{seed}\n\n")
    assert "/var/lib/bbchi/incoming/catalog_seed.csv" in out
    assert f"--seed {seed}" not in out


def test_load_requires_a_catalogue() -> None:
    out = bash("step_load", stdin="\n")
    assert "A catalogue is required" in out
    assert "load_catalogue.py" not in out


def test_train_without_ratings_skips_instead_of_failing() -> None:
    """A missing download is an expected state, not an error."""
    out = bash("step_train", stdin="\n")
    assert "Skipping the trainers" in out
    assert "DIE" not in out
    assert "prepare_movielens" not in out


def test_train_step_requires_and_passes_movielens_links_crosswalk() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    train = source[source.index("step_train() {"):source.index("# The menu. Each entry")]
    assert '"$(dirname "$ratings")/links.csv"' in train
    assert "--links \"$links_in\" --catalogue \"$catalogue_in\"" in train


def test_prompts_never_pollute_a_captured_value() -> None:
    """`push_in`/`ask_path` output is captured into a variable.

    Anything decorative that reaches stdout becomes part of a path, and the
    failure is a confusing "file not found" for a path nobody typed.
    """
    out = bash(
        textwrap.dedent(
            """
            captured="$(ask_path 'Seed CSV' '')"
            printf 'CAPTURED=[%s]\\n' "$captured"
            """
        ),
        stdin="typed.csv\n",
    )
    assert "CAPTURED=[typed.csv]" in out
    assert "CAPTURED=[Seed CSV" not in out


def test_a_missing_default_is_not_offered() -> None:
    out = bash(
        'value="$(default_if_exists /nonexistent/file.csv)"; printf "V=[%s]\\n" "$value"'
    )
    assert "V=[]" in out


def test_an_existing_default_is_offered(tmp_path: Path) -> None:
    real = tmp_path / "present.csv"
    real.write_text("x", encoding="utf-8")
    out = bash(f'value="$(default_if_exists {real})"; printf "V=[%s]\\n" "$value"')
    assert f"V=[{real}]" in out


def test_the_shell_wizard_has_the_same_mirror_chain() -> None:
    """The two wizards drifted: only the Windows one had a fallback.

    A shell run failed on `FROM` where a Windows run on the same machine
    succeeded, because the Windows wizard had grown a mirror chain and this
    one never did.
    """
    text = SCRIPT.read_text(encoding="utf-8")
    for host in (
        "docker.iranserver.com",
        "docker.arvancloud.ir",
        "mirror.gcr.io",
    ):
        assert host in text, f"the shell wizard never tries {host}"
    assert "library/node:26.13.0-bookworm" in text


def test_a_shell_mirror_must_serve_all_three_images() -> None:
    """Same rule as the Windows wizard, for the same reason."""
    text = SCRIPT.read_text(encoding="utf-8")
    body = text[text.index("mirror_serves_all()") : text.index("compose_args=(")]
    assert "for image in" in body
    assert '"200"' in body and '"401"' in body, (
        "a token challenge is a healthy registry, not a failure"
    )
    assert 'return 1' in body


def test_the_shell_wizard_defines_run_menu_before_calling_it() -> None:
    """bash defines functions as it executes, so order is load-bearing.

    The stage menu was inserted above `run_menu`'s definition and called it;
    bash reports "command not found" and the data menu never appears.
    """
    lines = SCRIPT.read_text(encoding="utf-8").splitlines()
    def_line = next(i for i, l in enumerate(lines, 1) if l.startswith("run_menu() {"))
    calls = [i for i, l in enumerate(lines, 1) if l.strip().startswith("run_menu") and not l.startswith("run_menu() {")]
    assert calls, "run_menu is never called"
    for call_line in calls:
        assert def_line < call_line, (
            f"run_menu is called on line {call_line} but defined on {def_line}"
        )


def test_status_and_quit_do_not_write_an_env_file() -> None:
    """Choosing "status" must not leave a new `.env` behind."""
    text = SCRIPT.read_text(encoding="utf-8")
    menu = text[text.index('stage="${1:-}"') : text.index("case \"$stage\" in")]
    after_case = text[text.index("case \"$stage\" in") :]
    status = after_case[after_case.index("  5)") : after_case.index("  6)")]
    quit_ = after_case[after_case.index("  6)") : after_case.index("  *)")]
    for block, name in ((status, "status"), (quit_, "quit")):
        assert "prepare_build" not in block, f"{name} must not create a .env"
        assert "resolve_images" not in block, f"{name} must not probe registries"
