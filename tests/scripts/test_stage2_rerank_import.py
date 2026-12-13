"""Stage-2 training helpers must be importable without booting Django."""

import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_stage2_rerank_import_does_not_require_django_settings():
    env = os.environ.copy()
    env.pop("DJANGO_SETTINGS_MODULE", None)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from apps.api.ml.stage2_rerank import _min_max, jaccard, mood_alignment; "
            "assert _min_max([2.0, 2.0]) == [0.5, 0.5]; "
            "assert jaccard({'drama'}, {'drama'}) == 1.0; "
            "assert mood_alignment({'joy': 5}, {'joy': 5}) == 1.0",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
