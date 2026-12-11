"""Write `.env` from `.env.example`, replacing the two generated secrets.

Kept as a file rather than a `python3 - <<PY` heredoc inside `dev_up.sh`
because the heredoc has to be re-indented when the block moves into a
function, and an indented `PY` no longer terminates it. A file has no such
constraint and is directly testable.
"""

from __future__ import annotations

import secrets
import sys
from pathlib import Path

SECRET_PREFIX = "BBCHI_SECRET_KEY="
PASSWORD_PREFIX = "BBCHI_NEO4J_PASSWORD="


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: _write_env.py TEMPLATE TARGET", file=sys.stderr)
        return 2
    template, target = Path(sys.argv[1]), Path(sys.argv[2])
    secret_key = secrets.token_urlsafe(50)
    graph_password = secrets.token_urlsafe(24)

    lines = []
    for line in template.read_text(encoding="utf-8").splitlines():
        if line.startswith(SECRET_PREFIX):
            line = SECRET_PREFIX + secret_key
        elif line.startswith(PASSWORD_PREFIX):
            line = PASSWORD_PREFIX + graph_password
        lines.append(line)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    target.chmod(0o600)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
