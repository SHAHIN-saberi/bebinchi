#!/usr/bin/env python3
"""Compose healthcheck against `/health/live` (§16.3, C-464).

`live` rather than `ready` on purpose: Compose restarts on *dead*, not on
*not ready yet*, and Neo4j may still be replaying its log while Django is
already answering. Readiness is what the e2e runner polls, with the 180 s
bound of C-450.

Exit codes: 0 healthy, 1 unhealthy. Standard library only.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

TIMEOUT_SECONDS = 3


def main() -> int:
    port = os.environ.get("APP_PORT", "8000")
    url = f"http://127.0.0.1:{port}/health/live"
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as response:
            body = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return 1
    return 0 if body.get("status") == "live" else 1


if __name__ == "__main__":
    sys.exit(main())
