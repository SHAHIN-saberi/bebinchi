"""Neo4j access — the single driver owner (§16.2 rule 4).

Every other module gets a session from here. Direct `GraphDatabase.driver()`
calls elsewhere are a review defect.

The driver is optional at import time so that the Django test suite and the
markdown/API work do not require a running graph. `ping()` reports False when
the driver package or the server is unavailable, which turns `/health/ready`
into a 503 instead of a crash.
"""

from __future__ import annotations

import logging
from typing import Any

from django.conf import settings

logger = logging.getLogger("bbchi")

_driver: Any | None = None
_import_failed = False

CONSTRAINTS: tuple[str, ...] = (
    "CREATE CONSTRAINT title_id IF NOT EXISTS FOR (t:Title) REQUIRE t.id IS UNIQUE",
    "CREATE CONSTRAINT person_id IF NOT EXISTS FOR (p:Person) REQUIRE p.id IS UNIQUE",
    "CREATE CONSTRAINT user_id IF NOT EXISTS FOR (u:User) REQUIRE u.id IS UNIQUE",
    "CREATE CONSTRAINT event_id IF NOT EXISTS FOR (e:InteractionEvent) REQUIRE e.id IS UNIQUE",
    "CREATE CONSTRAINT rating_id IF NOT EXISTS FOR (r:Rating) REQUIRE r.id IS UNIQUE",
    "CREATE CONSTRAINT exposure_id IF NOT EXISTS FOR (x:Exposure) REQUIRE x.id IS UNIQUE",
    "CREATE CONSTRAINT genre_key IF NOT EXISTS FOR (g:Genre) REQUIRE g.key IS UNIQUE",
    "CREATE CONSTRAINT subgenre_key IF NOT EXISTS FOR (s:Subgenre) REQUIRE s.key IS UNIQUE",
    "CREATE CONSTRAINT mood_key IF NOT EXISTS FOR (m:Mood) REQUIRE m.key IS UNIQUE",
    "CREATE CONSTRAINT advisory_key IF NOT EXISTS FOR (a:Advisory) REQUIRE a.key IS UNIQUE",
    "CREATE CONSTRAINT age_rating_key IF NOT EXISTS FOR (a:AgeRating) REQUIRE a.key IS UNIQUE",
    "CREATE CONSTRAINT alias_unique IF NOT EXISTS FOR (a:ExternalAlias) "
    "REQUIRE (a.source, a.source_id) IS UNIQUE",
    "CREATE CONSTRAINT recommendation_run_key IF NOT EXISTS FOR (r:RecommendationRun) "
    "REQUIRE (r.snapshot_id, r.user_key) IS UNIQUE",
)

INDEXES: tuple[str, ...] = (
    "CREATE INDEX title_type IF NOT EXISTS FOR (t:Title) ON (t.content_type)",
    "CREATE INDEX title_year IF NOT EXISTS FOR (t:Title) ON (t.release_year)",
    "CREATE INDEX event_user_time IF NOT EXISTS FOR (e:InteractionEvent) ON (e.created_at_utc)",
    "CREATE INDEX event_type IF NOT EXISTS FOR (e:InteractionEvent) ON (e.event_type)",
    "CREATE INDEX alias_source IF NOT EXISTS FOR (a:ExternalAlias) ON (a.source)",
    "CREATE INDEX run_user IF NOT EXISTS FOR (r:RecommendationRun) ON (r.user_key, r.created_at_utc)",
    "CREATE INDEX rating_for_time IF NOT EXISTS FOR (r:Rating) ON (r.created_at_utc)",
)

REQUIRED_CONSTRAINT_NAMES = frozenset({
    "title_id", "person_id", "user_id", "event_id", "rating_id", "exposure_id",
    "genre_key", "subgenre_key", "mood_key", "advisory_key", "age_rating_key",
    "alias_unique", "recommendation_run_key",
})


def get_driver() -> Any | None:
    """Return the process-wide driver, creating it on first use."""
    global _driver, _import_failed
    if _driver is not None or _import_failed:
        return _driver
    try:
        from neo4j import GraphDatabase
    except ImportError:                       # driver not installed in this env
        _import_failed = True
        logger.warning("neo4j driver not installed; graph features disabled")
        return None
    try:
        _driver = GraphDatabase.driver(
            settings.NEO4J_URI,
            auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD),
            connection_timeout=2,
        )
    except Exception:                          # pragma: no cover - defensive
        _import_failed = True
        logger.warning("neo4j driver could not be created")
        return None
    return _driver


def ping() -> bool:
    """True when a trivial query succeeds within the health timeout."""
    driver = get_driver()
    if driver is None:
        return False
    try:
        with driver.session() as session:
            session.run("RETURN 1").consume()
        return True
    except Exception:
        return False


def verify_schema() -> bool:
    """Return whether every required uniqueness constraint is present."""
    driver = get_driver()
    if driver is None:
        return False
    try:
        with driver.session() as session:
            rows = list(session.run("SHOW CONSTRAINTS"))
        names = {str(row.get("name")) for row in rows}
        return REQUIRED_CONSTRAINT_NAMES.issubset(names)
    except Exception:                          # pragma: no cover - driver errors
        logger.exception("neo4j_schema_verification_failed")
        return False


def ensure_schema() -> bool:
    """Apply constraints/indexes idempotently, then verify the result."""
    driver = get_driver()
    if driver is None:
        return False
    try:
        with driver.session() as session:
            session.run("DROP CONSTRAINT run_key IF EXISTS").consume()
            for statement in CONSTRAINTS + INDEXES:
                session.run(statement).consume()
        return verify_schema()
    except Exception:                          # pragma: no cover - defensive
        logger.exception("neo4j_schema_failed")
        return False


def close() -> None:
    global _driver
    if _driver is not None:
        _driver.close()
        _driver = None
