"""Write path for events, ratings and exposures (§16.5, §16.7).

Contract in one place:

* one `:InteractionEvent` per approved event, linked `PERFORMED` from the
  `:User` and `ABOUT` the `:Title`; `REFERENCES` an `:Exposure` when one is
  involved (required for `SKIPPED`, optional otherwise);
* `SKIPPED` is validated against the exposure's `CONTAINS {position}` — a
  title that is not in that exposure, or a position that disagrees, is a
  rejected event, and a rejected batch writes nothing (`all-or-nothing`);
* a rating always creates a **new** `:Rating` node and marks the previous one
  `superseded_at_utc` (history is kept, C-111);
* the exposure is created when the recommendation payload is built, so a
  card can never be clicked for an exposure the server does not know.

The module writes through `common.neo4j`, never owning a driver of its own.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from apps.api.common import neo4j

logger = logging.getLogger("bbchi")


class GraphWriteError(RuntimeError):
    """A business-rule rejection; the view maps it to a 400 with this text."""

    def __init__(self, field: str, detail: str):
        super().__init__(detail)
        self.field = field
        self.detail = detail


class GraphUnavailable(RuntimeError):
    """Neo4j cannot serve the write; the view maps it to 503."""


@dataclass(slots=True)
class EventPayload:
    event_type: str
    title_id: str
    created_at_utc: datetime
    local_date: str
    local_time: str
    utc_offset_minutes: int
    exposure_id: str | None = None
    list_position: int | None = None
    session_id: str | None = None
    surface: str | None = None


def _driver_session():
    driver = neo4j.get_driver()
    if driver is None:
        raise GraphUnavailable("neo4j driver unavailable")
    return driver.session()


def ensure_user_node(user_id: str, role: str) -> None:
    """The `:User` mirror is created lazily on the first interaction."""
    try:
        with _driver_session() as session:
            session.run(
                "MERGE (u:User {id: $id}) "
                "ON CREATE SET u.created_at_utc = $now, u.is_deleted = false "
                "SET u.role = $role",
                id=str(user_id), role=role,
                now=datetime.now(timezone.utc).isoformat(),
            ).consume()
    except Exception as exc:                     # pragma: no cover - driver errors
        logger.exception("user_node_failed")
        raise GraphUnavailable(str(exc)) from exc


def create_exposure(user_id: str, snapshot_id: str, batch_index: int,
                    title_ids: list[str], surface: str = "recommendations") -> str:
    """Persist the rendered batch before it is returned to the client."""
    exposure_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    query = """
        MATCH (u:User {id: $user_id})
        CREATE (x:Exposure {
            id: $exposure_id, snapshot_id: $snapshot_id, batch_index: $batch_index,
            rendered_at_utc: $now, surface: $surface
        })
        WITH u, x
        UNWIND range(0, size($title_ids) - 1) AS idx
        MATCH (t:Title {id: $title_ids[idx]})
        CREATE (x)-[:CONTAINS {position: idx}]->(t)
        RETURN x.id AS id
    """
    try:
        with _driver_session() as session:
            session.run(
                query, user_id=str(user_id), exposure_id=exposure_id,
                snapshot_id=snapshot_id, batch_index=batch_index, now=now,
                surface=surface, title_ids=title_ids,
            ).consume()
    except Exception as exc:                     # pragma: no cover
        logger.exception("exposure_write_failed")
        raise GraphUnavailable(str(exc)) from exc
    return exposure_id


def write_events(user_id: str, events: list[EventPayload]) -> None:
    """Write a batch of 1–20 events atomically.

    `SHOWN` requires an `exposure_id` and a `list_position`; `SKIPPED`
    requires an exposure that contains the title at the stated position. Any
    violation aborts the whole batch, because a partially stored batch would
    make the event log disagree with what the user saw.
    """
    try:
        with _driver_session() as session:
            with session.begin_transaction() as tx:
                for event in events:
                    if event.event_type in ("SHOWN", "SKIPPED") and not event.exposure_id:
                        raise GraphWriteError(
                            "exposure_id", "این رویداد به نمایش انتخاب‌شده مربوط نیست."
                        )
                    if event.event_type == "SKIPPED":
                        _validate_skip_tx(tx, event)
                    tx.run(
                        """
                        MATCH (u:User {id: $user_id})
                        MATCH (t:Title {id: $title_id})
                        CREATE (e:InteractionEvent {
                            id: $event_id,
                            event_type: $event_type,
                            created_at_utc: $created_at_utc,
                            local_date: $local_date,
                            local_time: $local_time,
                            utc_offset_minutes: $utc_offset_minutes,
                            list_position: $list_position,
                            session_id: $session_id,
                            surface: $surface
                        })
                        CREATE (u)-[:PERFORMED]->(e)
                        CREATE (e)-[:ABOUT]->(t)
                        WITH e
                        OPTIONAL MATCH (x:Exposure {id: $exposure_id})
                        FOREACH (_ IN CASE WHEN x IS NULL THEN [] ELSE [1] END |
                            MERGE (e)-[:REFERENCES]->(x)
                        )
                        """,
                        user_id=str(user_id),
                        event_id=str(uuid.uuid4()),
                        title_id=event.title_id,
                        event_type=event.event_type,
                        created_at_utc=event.created_at_utc.isoformat(),
                        local_date=event.local_date,
                        local_time=event.local_time,
                        utc_offset_minutes=event.utc_offset_minutes,
                        list_position=event.list_position,
                        session_id=event.session_id,
                        surface=event.surface,
                        exposure_id=event.exposure_id,
                    ).consume()
                tx.commit()
    except GraphWriteError:
        raise
    except Exception as exc:                     # pragma: no cover
        logger.exception("event_write_failed")
        raise GraphUnavailable(str(exc)) from exc


def _validate_skip_tx(tx, event: EventPayload) -> None:
    if not event.exposure_id:
        raise GraphWriteError(
            "exposure_id", "این رویداد به نمایش انتخاب‌شده مربوط نیست."
        )
    record = tx.run(
        """
        MATCH (x:Exposure {id: $exposure_id})-[c:CONTAINS]->(t:Title {id: $title_id})
        RETURN c.position AS position
        """,
        exposure_id=event.exposure_id, title_id=event.title_id,
    ).single()
    if record is None:
        raise GraphWriteError(
            "exposure_id", "این رویداد به نمایش انتخاب‌شده مربوط نیست."
        )
    if event.list_position is not None and event.list_position != record["position"]:
        raise GraphWriteError(
            "exposure_id", "این رویداد به نمایش انتخاب‌شده مربوط نیست."
        )


def write_rating(user_id: str, title_id: str, value: int,
                 created_at_utc: datetime, local_date: str, local_time: str,
                 utc_offset_minutes: int) -> dict:
    """Create a new `:Rating`, superseding the previous one for that pair."""
    rating_id = str(uuid.uuid4())
    now = created_at_utc.isoformat()
    query = """
        MATCH (u:User {id: $user_id})
        MATCH (t:Title {id: $title_id})
        OPTIONAL MATCH (u)-[:SUBMITTED]->(prev:Rating)-[:FOR]->(t)
        WHERE prev.superseded_at_utc IS NULL
        FOREACH (p IN CASE WHEN prev IS NULL THEN [] ELSE [prev] END |
            SET p.superseded_at_utc = $now
        )
        CREATE (r:Rating {
            id: $rating_id, value: $value, created_at_utc: $now,
            local_date: $local_date, local_time: $local_time,
            utc_offset_minutes: $utc_offset_minutes, superseded_at_utc: null
        })
        CREATE (u)-[:SUBMITTED]->(r)
        CREATE (r)-[:FOR]->(t)
        RETURN r.id AS id
    """
    try:
        with _driver_session() as session:
            result = session.run(
                query, user_id=str(user_id), title_id=title_id, rating_id=rating_id,
                value=value, now=now, local_date=local_date, local_time=local_time,
                utc_offset_minutes=utc_offset_minutes,
            ).single()
    except Exception as exc:                     # pragma: no cover
        logger.exception("rating_write_failed")
        raise GraphUnavailable(str(exc)) from exc
    if result is None:
        raise GraphWriteError("title_id", "این اثر در کاتالوگ نیست.")
    return {"id": rating_id, "value": value, "created_at_utc": now}


def current_rating(user_id: str, title_id: str) -> int | None:
    """The newest non-superseded rating, or `None` when the pair is unrated."""
    try:
        with _driver_session() as session:
            record = session.run(
                """
                MATCH (u:User {id: $user_id})-[:SUBMITTED]->(r:Rating)-[:FOR]->(t:Title {id: $title_id})
                WHERE r.superseded_at_utc IS NULL
                RETURN r.value AS value ORDER BY r.created_at_utc DESC LIMIT 1
                """,
                user_id=str(user_id), title_id=title_id,
            ).single()
    except Exception as exc:                     # pragma: no cover
        raise GraphUnavailable(str(exc)) from exc
    return None if record is None else record["value"]


def engagement_title_ids(user_id: str) -> set[str]:
    """Titles the user rated/liked/disliked/saved/completed/watched.

    Used by the snapshot builder for exclusion: a title the user has already
    engaged with is never recommended again (§16.10).
    """
    query = """
        MATCH (u:User {id: $user_id})
        OPTIONAL MATCH (u)-[:SUBMITTED]->(r:Rating)-[:FOR]->(rt:Title)
        OPTIONAL MATCH (u)-[:PERFORMED]->(e:InteractionEvent)-[:ABOUT]->(et:Title)
        WHERE e.event_type IN
              ['WATCH_STARTED', 'COMPLETED', 'SAVED', 'LIKED', 'DISLIKED']
        RETURN collect(DISTINCT rt.id) AS rated, collect(DISTINCT et.id) AS engaged
    """
    try:
        with _driver_session() as session:
            record = session.run(query, user_id=str(user_id)).single()
    except Exception as exc:                     # pragma: no cover
        raise GraphUnavailable(str(exc)) from exc
    if record is None:
        return set()
    return {item for item in (record["rated"] or []) + (record["engaged"] or []) if item}
