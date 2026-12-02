"""Comments app configuration (C-457 backend app, §16.5 tables)."""

from django.apps import AppConfig


class CommentsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.api.comments"
    label = "comments"
    verbose_name = "نظرها"
