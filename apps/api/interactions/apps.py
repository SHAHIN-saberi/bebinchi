"""Interactions app configuration.

No SQLite models: events, ratings and exposures are graph nodes (§16.5).
"""

from django.apps import AppConfig


class InteractionsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.api.interactions"
    label = "interactions"
    verbose_name = "تعامل‌ها"
