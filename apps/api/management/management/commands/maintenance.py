"""`manage.py maintenance on|off|status` — the C-465 write window.

Only `management/archive.py` and `management/restore.py` may raise the flag;
this command is the operator's hand on the same switch, and it refuses to do
anything else (no export, no restore, no migration). A bare `status` prints the
flag and the two readiness components, which is what the runbook's recovery
step needs.
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Raise, clear, or inspect the maintenance flag (C-465)."

    def add_arguments(self, parser):
        parser.add_argument(
            "action",
            choices=("on", "off", "status"),
            help="`on` pauses every write route; `off` resumes; `status` reports",
        )

    def handle(self, *args, **options):
        action = options["action"]
        flag = settings.MAINTENANCE_FILE

        if action == "on":
            flag.parent.mkdir(parents=True, exist_ok=True)
            flag.write_text("maintenance\n", encoding="utf-8")
            self.stdout.write("maintenance flag raised: writes answer 503, reads continue")
            return

        if action == "off":
            if flag.exists():
                flag.unlink()
                self.stdout.write("maintenance flag cleared: writes resumed")
            else:
                self.stdout.write("maintenance flag was not set; nothing to do")
            return

        # status: the flag plus the two store probes, no configuration detail
        from django.db import connection

        from apps.api.common import neo4j

        db_ok = True
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
        except Exception:                        # noqa: BLE001 - reported, not raised
            db_ok = False

        self.stdout.write(f"maintenance flag: {'set' if flag.exists() else 'clear'}")
        self.stdout.write(f"database: {'ok' if db_ok else 'unavailable'}")
        self.stdout.write(f"graph: {'ok' if neo4j.ping() else 'unavailable'}")
        if flag.exists():
            self.stdout.write(
                "writes are paused; clear with `manage.py maintenance off` "
                "after /health/ready reports ready"
            )
