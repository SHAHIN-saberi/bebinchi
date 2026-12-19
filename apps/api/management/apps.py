"""Management app configuration and serving-time graph checks."""

import os

from django.apps import AppConfig


class ManagementConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.api.management"
    label = "management"
    verbose_name = "مدیریت"

    def ready(self):
        # Do not query SQLite here. `ready()` also runs while Django is
        # bootstrapping migrations, when the audit tables may not exist yet.
        # The supervisor runs the 90-day purge after `migrate` and then daily;
        # management writes/dashboard reads also purge on their normal path.

        # The combined supervisor sets this flag for its Django children.  A
        # plain local `manage.py` process remains usable for SQLite-only tests,
        # while the actual serving startup fails closed if graph constraints
        # cannot be created and verified.
        if os.environ.get("BBCHI_REQUIRE_GRAPH_STARTUP") != "1":
            return
        from apps.api.common import neo4j
        if not neo4j.ping() or not neo4j.ensure_schema():
            raise RuntimeError("Neo4j startup schema validation failed")
