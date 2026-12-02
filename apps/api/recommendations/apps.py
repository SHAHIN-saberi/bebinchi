"""Recommendations app configuration.

No SQLite models: snapshots are cache objects and served runs are
`:RecommendationRun` nodes (§16.5).
"""

from django.apps import AppConfig


class RecommendationsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.api.recommendations"
    label = "recommendations"
    verbose_name = "پیشنهادها"
