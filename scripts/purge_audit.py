#!/usr/bin/env python3
"""Delete management/archive audit rows beyond the approved 90-day retention."""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "apps.api.config.settings")


def main() -> int:
    import django
    django.setup()
    from apps.api.management.models import purge_audit
    print(f"purged audit rows: {purge_audit()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
