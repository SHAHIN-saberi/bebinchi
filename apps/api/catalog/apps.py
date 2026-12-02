"""Catalog app configuration.

The catalog has no SQLite models: titles live in Neo4j (§16.5). The app
exists for its API views, its taxonomy modules, and its importers.
"""

from django.apps import AppConfig


class CatalogConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.api.catalog"
    label = "catalog"
    verbose_name = "کاتالوگ"
