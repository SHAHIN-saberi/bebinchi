"""Management app configuration: audit records only (§16.5)."""

from django.apps import AppConfig


class ManagementConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.api.management"
    label = "management"
    verbose_name = "مدیریت"
