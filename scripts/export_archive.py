#!/usr/bin/env python3
"""Create an archive of the local V1 deployment (C-465, C-437).

This is the CLI half of the export/restore pair. It is never reachable from an
HTTP route.

    python scripts/export_archive.py
    python scripts/export_archive.py --keep-maintenance   # stays paused

What happens, in order:

1. the maintenance flag is raised, so every write route answers 503 while
   reads keep working;
2. SQLite is copied with `sqlite3.Connection.backup()` — transactionally
   consistent, and the only primitive that is safe under WAL;
3. `neo4j-admin database dump` is attempted, because Community requires an
   offline dump; stopping the child is an operator responsibility and the
   real offline procedure remains unverified here;
4. the photo directory is copied file by file;
5. `manifest.json` is written **last**, listing every entry with its size and
   SHA-256, so a truncated archive cannot look complete;
6. after a completed export, the flag is cleared only if the graph answers a
   readiness ping; `--keep-maintenance` always leaves it raised. A failed
   export also leaves it raised.

The archive lives under `/var/lib/bbchi/archives/<id>/` and is **not** on a
volume: copy it out before the one-hour cleanup, or it is gone (C-438).

Needs the Neo4j helper that the container image provides. Running this outside
the image fails at step 1 with a clear message rather than producing a partial
archive.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))


def _bootstrap():
    import os

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "apps.api.config.settings")
    import django

    django.setup()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--actor",
        default="cli",
        help="audit actor written into the archive record (default: cli)",
    )
    parser.add_argument(
        "--keep-maintenance",
        action="store_true",
        help="leave the maintenance flag raised after the export",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print the archive summary as JSON instead of a short table",
    )
    args = parser.parse_args(argv)

    _bootstrap()

    from apps.api.management import archive

    try:
        summary = archive.create_archive(
            args.actor, keep_maintenance=args.keep_maintenance
        )
    except archive.ArchiveError as exc:
        print(f"export failed: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(f"archive:  {summary.get('archive_id')}")
        print(f"path:     {summary.get('path')}")
        print(f"bytes:    {summary.get('bytes')}")
        for name, count in (summary.get("counts") or {}).items():
            print(f"  {name}: {count}")
        print(
            "\nCopy it out now: the directory is not a volume and is purged "
            "one hour after creation."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
