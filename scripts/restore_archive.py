#!/usr/bin/env python3
"""Restore an archive produced by `scripts/export_archive.py` (C-437).

    python scripts/restore_archive.py <archive-id>
    python scripts/restore_archive.py <archive-id> --allow-deleted-accounts

Order of operations, all of which matter:

1. **Validate first, change nothing.** Every entry in `manifest.json` is
   checked for presence, size and SHA-256, `format_version` must be supported,
   and the counts must agree with the files. One mismatch rejects the whole
   archive; validation failure causes no partial import. The later graph
   restore is not implemented, so a successful SQL/photo swap is not a
   complete C-388 restore.
2. Raise the maintenance flag, copy the current SQLite aside as
   `<name>.pre-restore.sqlite3`, replace it, and merge the photo directory.
3. Leave the flag **raised**. This restore path does **not** load the Neo4j
   dump or verify post-load graph counts; graph restore and service recovery
   remain unimplemented/unvalidated. Do not restart expecting the supervisor
   to perform that load, and do not clear the flag as a complete restore.

Restoring an account deleted since the backup needs both the global
`--allow-deleted-accounts` switch and a per-account administrator
confirmation; this CLI only sets the global half.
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
    parser.add_argument("archive_id", help="archive id, as printed by the export")
    parser.add_argument(
        "--actor",
        default="cli",
        help="audit actor (default: cli); use the administrator's email in the panel",
    )
    parser.add_argument(
        "--allow-deleted-accounts",
        action="store_true",
        help="the global half of the C-388 confirmation for deleted accounts",
    )
    parser.add_argument("--json", action="store_true", help="machine-readable summary")
    args = parser.parse_args(argv)

    _bootstrap()

    from apps.api.management import restore

    try:
        summary = restore.restore_archive(
            args.archive_id,
            args.actor,
            restore_deleted_accounts=args.allow_deleted_accounts,
        )
    except restore.ArchiveError as exc:
        print(f"restore refused: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(f"restored database and photos from {args.archive_id}")
        for name, count in (summary.get("restored_counts") or {}).items():
            print(f"  {name}: {count}")
        print(f"graph dump present: {summary.get('graph_dump_present')}")
        print(
            "\nSQLite and photos were swapped, but the graph was NOT loaded.\n"
            "The maintenance flag remains raised. Graph dump/load and "
            "post-load counts are still unimplemented; do not treat this as "
            "a complete restore or clear maintenance as ready."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
