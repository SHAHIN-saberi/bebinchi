#!/usr/bin/env python3
"""Fetch the pinned LightFM source archive into the build stage (C-182, C-183).

    python fetch_lightfm.py <commit> <dest.tar.gz> <extract-into>

This exists as a file rather than as a heredoc inside the Dockerfile.

A `RUN python - <<PY ... PY` heredoc is a BuildKit feature that needs a
*dockerfile frontend* -- the `# syntax=docker/dockerfile:1.7` directive that
used to sit at the top of the Dockerfile, which makes BuildKit pull
`docker/dockerfile` from Docker Hub before it reads a single instruction. That
extra pull was the first thing to fail on a real Windows build:

    failed to solve: failed to fetch anonymous token: ... 403 Forbidden

Removing the directive fixes the pull, but then the heredoc is only available
if the Docker version in use ships a new-enough built-in frontend. A plain
`COPY` of this file plus a normal `RUN python /build/fetch_lightfm.py` works on
every version, needs no frontend, and is easier to read and to run by hand
when someone is debugging the build.

`urllib` is the standard library on purpose: C-182 forbids `git`, `curl`, and
any new package for this fetch. TLS validation stays on (C-183); the commit
pin is the integrity anchor, so no separate checksum file is added.
"""

from __future__ import annotations

import sys
import tarfile
import urllib.request

URL_TEMPLATE = "https://github.com/lyst/lightfm/archive/{commit}.tar.gz"


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print(__doc__.strip().splitlines()[0], file=sys.stderr)
        print("usage: fetch_lightfm.py <commit> <archive> <dest>", file=sys.stderr)
        return 2

    commit, archive_path, dest = argv[1], argv[2], argv[3]
    url = URL_TEMPLATE.format(commit=commit)

    # A 120 s ceiling: the archive is about 1.5 MB, so anything slower is a
    # network problem and failing early beats a hung build.
    with urllib.request.urlopen(url, timeout=120) as response:   # TLS verified
        payload = response.read()

    with open(archive_path, "wb") as handle:
        handle.write(payload)

    # `filter="data"` rejects absolute paths and traversal. It also refuses
    # symlinks, which the LightFM archive does not contain.
    with tarfile.open(archive_path) as archive:
        archive.extractall(dest, filter="data")

    print(f"fetched {len(payload)} bytes for commit {commit}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
