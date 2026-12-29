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
    """Persist the rendered batch before it is returned to the client.

    The user/exposure edge is explicit: the old query matched a user and then
    discarded it, so exposures could not be re-keyed or purged with their
    owner.  Each item write is checked; an empty result must never be mistaken
    for a successful exposure.
    """
    exposure_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    try:
        with _driver_session() as session:
            with session.begin_transaction() as tx:
                result = tx.run(
                    """
                    MATCH (u:User {id: $user_id})
                    CREATE (x:Exposure {
                        id: $exposure_id, snapshot_id: $snapshot_id,
                        batch_index: $batch_index, rendered_at_utc: $now,
                        surface: $surface
                    })
                    CREATE (u)-[:EXPOSED]->(x)
                    RETURN x.id AS id
                    """,
                    user_id=str(user_id), exposure_id=exposure_id,
                    snapshot_id=snapshot_id, batch_index=batch_index, now=now,
                    surface=surface,
                ).single()
                if result is None:
                    raise GraphUnavailable("exposure could not be created")
                for position, title_id in enumerate(title_ids):
                    item = tx.run(
                        """
                        MATCH (x:Exposure {id: $exposure_id})
                        MATCH (t:Title {id: $title_id})
                        CREATE (x)-[:CONTAINS {position: $position}]->(t)
                        RETURN x.id AS id
                        """,
                        exposure_id=exposure_id, title_id=str(title_id),
                        position=position,
                    ).single()
                    if item is None:
                        raise GraphWriteError(
                            "title_id", "این اثر در کاتالوگ نیست."
                        )
                tx.commit()
    except GraphWriteError:
        raise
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
                user = tx.run(
                    "MATCH (u:User {id: $user_id}) RETURN u.id AS id",
                    user_id=str(user_id),
                ).single()
                if user is None:
                    raise GraphUnavailable("user node is missing")
                for event in events:
                    if event.event_type in ("SHOWN", "SKIPPED") and not event.exposure_id:
                        raise GraphWriteError(
                            "exposure_id", "این رویداد به نمایش انتخاب‌شده مربوط نیست."
                        )
                    if event.event_type == "SHOWN" and event.list_position is None:
                        raise GraphWriteError(
                            "list_position", "جای کارت در فهرست لازم است."
                        )
                    if event.exposure_id:
                        _validate_exposure_tx(tx, event, user_id=str(user_id))
                    result = tx.run(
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
                        RETURN e.id AS id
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
                    ).single()
                    if result is None:
                        raise GraphWriteError(
                            "title_id", "این اثر در کاتالوگ نیست."
                        )
                tx.commit()
    except GraphWriteError:
        raise
    except Exception as exc:                     # pragma: no cover
        logger.exception("event_write_failed")
        raise GraphUnavailable(str(exc)) from exc


def _validate_exposure_tx(tx, event: EventPayload, *, user_id: str) -> None:
    """Validate exposure ownership, title membership and (when given) position."""
    if not event.exposure_id:
        raise GraphWriteError(
            "exposure_id", "این رویداد به نمایش انتخاب‌شده مربوط نیست."
        )
    record = tx.run(
        """
        MATCH (u:User {id: $user_id})-[:EXPOSED]->(x:Exposure {id: $exposure_id})
        MATCH (x)-[c:CONTAINS]->(t:Title {id: $title_id})
        RETURN c.position AS position
        """,
        user_id=str(user_id), exposure_id=event.exposure_id, title_id=event.title_id,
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
    """Titles with a current rating or an approved engagement event.

    Used by the snapshot builder for exclusion: a title the user has already
    engaged with is never recommended again (§16.10).  Superseded rating nodes
    remain audit history, but are not treated as the user's current rating.
    """
    # Keep the two optional patterns in separate queries.  A single OPTIONAL
    # MATCH followed by `WHERE e.event_type IN ...` removes the whole row when
    # the user has ratings but no behavioural events, incorrectly returning an
    # empty exclusion set.
    rated_query = """
        MATCH (u:User {id: $user_id})-[:SUBMITTED]->(r:Rating)-[:FOR]->(t:Title)
        WHERE r.superseded_at_utc IS NULL
        RETURN collect(DISTINCT t.id) AS ids
    """
    engaged_query = """
        MATCH (u:User {id: $user_id})-[:PERFORMED]->(e:InteractionEvent)-[:ABOUT]->(t:Title)
        WHERE e.event_type IN
              ['CLICKED', 'WATCH_STARTED', 'COMPLETED', 'SAVED', 'LIKED', 'DISLIKED', 'SKIPPED']
        RETURN collect(DISTINCT t.id) AS ids
    """
    try:
        with _driver_session() as session:
            rated = session.run(rated_query, user_id=str(user_id)).single()
            engaged = session.run(engaged_query, user_id=str(user_id)).single()
    except Exception as exc:                     # pragma: no cover
        raise GraphUnavailable(str(exc)) from exc
    ids = (rated["ids"] if rated else []) + (engaged["ids"] if engaged else [])
    return {item for item in ids if item}


def positive_preference_title_ids(user_id: str) -> set[str]:
    """Titles the user positively rated (>=6) or engaged with, minus disliked/skipped ones."""
    pos_rated = """
        MATCH (u:User {id: $user_id})-[:SUBMITTED]->(r:Rating)-[:FOR]->(t:Title)
        WHERE r.superseded_at_utc IS NULL AND r.value >= 6
        RETURN collect(DISTINCT t.id) AS ids
    """
    neg_rated = """
        MATCH (u:User {id: $user_id})-[:SUBMITTED]->(r:Rating)-[:FOR]->(t:Title)
        WHERE r.superseded_at_utc IS NULL AND r.value <= 4
        RETURN collect(DISTINCT t.id) AS ids
    """
    pos_events = """
        MATCH (u:User {id: $user_id})-[:PERFORMED]->(e:InteractionEvent)-[:ABOUT]->(t:Title)
        WHERE e.event_type IN ['CLICKED', 'WATCH_STARTED', 'COMPLETED', 'SAVED', 'LIKED']
        RETURN collect(DISTINCT t.id) AS ids
    """
    neg_events = """
        MATCH (u:User {id: $user_id})-[:PERFORMED]->(e:InteractionEvent)-[:ABOUT]->(t:Title)
        WHERE e.event_type IN ['DISLIKED', 'SKIPPED']
        RETURN collect(DISTINCT t.id) AS ids
    """
    try:
        with _driver_session() as session:
            pr = session.run(pos_rated, user_id=str(user_id)).single()
            nr = session.run(neg_rated, user_id=str(user_id)).single()
            pe = session.run(pos_events, user_id=str(user_id)).single()
            ne = session.run(neg_events, user_id=str(user_id)).single()
    except Exception as exc:                     # pragma: no cover
        raise GraphUnavailable(str(exc)) from exc
    positive = set((pr["ids"] if pr else []) + (pe["ids"] if pe else []))
    negative = set((nr["ids"] if nr else []) + (ne["ids"] if ne else []))
    return {item for item in (positive - negative) if item}


def negative_preference_title_ids(user_id: str) -> set[str]:
    """Titles carrying an explicit negative preference for live fold-in.

    This is deliberately separate from :func:`positive_preference_title_ids`:
    a title with conflicting events remains visible to the runtime so it can
    apply the configured negative-vector penalty instead of silently treating
    the title as positive history.
    """
    neg_rated = """
        MATCH (u:User {id: $user_id})-[:SUBMITTED]->(r:Rating)-[:FOR]->(t:Title)
        WHERE r.superseded_at_utc IS NULL AND r.value <= 4
        RETURN collect(DISTINCT t.id) AS ids
    """
    neg_events = """
        MATCH (u:User {id: $user_id})-[:PERFORMED]->(e:InteractionEvent)-[:ABOUT]->(t:Title)
        WHERE e.event_type IN ['DISLIKED', 'SKIPPED']
        RETURN collect(DISTINCT t.id) AS ids
    """
    try:
        with _driver_session() as session:
            rated = session.run(neg_rated, user_id=str(user_id)).single()
            events = session.run(neg_events, user_id=str(user_id)).single()
    except Exception as exc:  # pragma: no cover - depends on deployment graph
        raise GraphUnavailable(str(exc)) from exc
    ids = (rated["ids"] if rated else []) + (events["ids"] if events else [])
    return {item for item in ids if item}


# A concise alias for offline/runtime callers.
negative_history_title_ids = negative_preference_title_ids


def has_interaction_history(user_id: str) -> bool:
    """Whether this account has any ratings, events, or rendered exposures."""
    try:
        with _driver_session() as session:
            record = session.run(
                """
                MATCH (u:User {id: $user_id})
                OPTIONAL MATCH (u)-[:PERFORMED]->(e:InteractionEvent)
                WITH u, count(DISTINCT e) AS event_count
                OPTIONAL MATCH (u)-[:SUBMITTED]->(r:Rating)
                WITH u, event_count, count(DISTINCT r) AS rating_count
                OPTIONAL MATCH (u)-[:EXPOSED]->(x:Exposure)
                WITH event_count, rating_count, count(DISTINCT x) AS exposure_count
                RETURN event_count > 0 OR rating_count > 0
                       OR exposure_count > 0 AS has_history
                """,
                user_id=str(user_id),
            ).single()
    except Exception as exc:
        raise GraphUnavailable(str(exc)) from exc
    return bool(record and record["has_history"])


def save_recommendation_run(
    snapshot_id: str, user_key: str, model_version: str,
    items: list[dict], created_at_utc: str | None = None,
) -> None:
    """Persist one ranked snapshot as ``RecommendationRun``/``RANKED`` rows."""
    created_at_utc = created_at_utc or datetime.now(timezone.utc).isoformat()
    try:
        with _driver_session() as session:
            with session.begin_transaction() as tx:
                tx.run(
                    """
                    MERGE (r:RecommendationRun {
                        snapshot_id: $snapshot_id, user_key: $user_key
                    })
                    SET r.model_version = $model_version,
                        r.created_at_utc = $created_at_utc
                    """,
                    snapshot_id=snapshot_id, user_key=str(user_key),
                    model_version=model_version, created_at_utc=created_at_utc,
                ).consume()
                # Re-saving the same snapshot is an update, not a duplicate
                # set of ranked edges.
                tx.run(
                    """
                    MATCH (r:RecommendationRun {
                        snapshot_id: $snapshot_id, user_key: $user_key
                    })-[old:RANKED]->(:Title)
                    DELETE old
                    """,
                    snapshot_id=snapshot_id, user_key=str(user_key),
                ).consume()
                for item in items:
                    result = tx.run(
                        """
                        MATCH (r:RecommendationRun {
                            snapshot_id: $snapshot_id, user_key: $user_key
                        })
                        MATCH (t:Title {id: $title_id})
                        CREATE (r)-[:RANKED {
                            position: $position, p: $p,
                            stage1_rank: $stage1_rank,
                            reason_codes: $reason_codes
                        }]->(t)
                        RETURN r.snapshot_id AS snapshot_id
                        """,
                        snapshot_id=snapshot_id, user_key=str(user_key),
                        title_id=str(item["title_id"]), position=int(item["position"]),
                        p=float(item.get("p", item.get("score", 0.0))),
                        stage1_rank=item.get("stage1_rank"),
                        reason_codes=list(item.get("reason_codes") or []),
                    ).single()
                    if result is None:
                        raise GraphUnavailable("ranked title is missing from the catalogue")
                tx.commit()
    except Exception as exc:
        logger.exception("recommendation_run_write_failed")
        raise GraphUnavailable(str(exc)) from exc


def load_recommendation_run(snapshot_id: str, user_key: str) -> dict | None:
    """Load a persisted run for cursor recovery after a cache miss."""
    try:
        with _driver_session() as session:
            record = session.run(
                """
                MATCH (r:RecommendationRun {
                    snapshot_id: $snapshot_id, user_key: $user_key
                })
                OPTIONAL MATCH (r)-[edge:RANKED]->(t:Title)
                RETURN r.model_version AS model_version,
                       r.created_at_utc AS created_at_utc,
                       collect({
                           title_id: t.id, position: edge.position, p: edge.p,
                           stage1_rank: edge.stage1_rank,
                           reason_codes: edge.reason_codes
                       }) AS items
                """,
                snapshot_id=snapshot_id, user_key=str(user_key),
            ).single()
    except Exception as exc:
        raise GraphUnavailable(str(exc)) from exc
    if record is None:
        return None
    return {
        "model_version": record["model_version"],
        "created_at_utc": record["created_at_utc"],
        "items": [item for item in (record["items"] or []) if item.get("title_id")],
    }


def recent_shown_title_ids(user_id: str) -> set[str]:
    """Titles rendered in the three most recent distinct snapshots.

    Several exposure batches can belong to one immutable snapshot.  Grouping
    before ``LIMIT`` is essential: limiting exposures first would incorrectly
    turn the three-snapshot exclusion window into a three-batch window.
    """
    try:
        with _driver_session() as session:
            record = session.run(
                """
                MATCH (u:User {id: $user_id})-[:EXPOSED]->(x:Exposure)
                WITH u, x.snapshot_id AS snapshot_id, max(x.rendered_at_utc) AS last_rendered
                ORDER BY last_rendered DESC
                LIMIT 3
                WITH u, collect(snapshot_id) AS snapshot_ids
                MATCH (u)-[:EXPOSED]->(x:Exposure)-[:CONTAINS]->(t:Title)
                WHERE x.snapshot_id IN snapshot_ids
                RETURN collect(DISTINCT t.id) AS ids
                """,
                user_id=str(user_id),
            ).single()
    except Exception as exc:
        raise GraphUnavailable(str(exc)) from exc
    if record is None:
        return set()
    return set(record["ids"] or [])


def anonymize_user(user_id: str, new_key: str, retain: bool = True) -> None:
    """Re-key or purge a user and all dependent graph history atomically.

    Re-keying the node itself (rather than creating an unrelated placeholder)
    preserves every existing edge.  The new key is supplied by the account
    deletion routine as a fresh random value; it is never derived here from
    the old UUID or an email address.
    """
    old = str(user_id)
    new = str(new_key)
    if old == new:
        raise ValueError("anonymised key must differ from the account id")
    now = datetime.now(timezone.utc).isoformat()
    try:
        with _driver_session() as session:
            with session.begin_transaction() as tx:
                if retain:
                    tx.run(
                        """
                        MERGE (u:User {id: $old})
                        SET u.id = $new, u.is_deleted = true,
                            u.created_at_utc = coalesce(u.created_at_utc, $now)
                        REMOVE u.role, u.email, u.display_name, u.age_years
                        """,
                        old=old, new=new, now=now,
                    ).consume()
                    # Exposures created by older versions may have carried a
                    # denormalised user_id instead of the EXPOSED edge.
                    tx.run(
                        "MATCH (x:Exposure {user_id: $old}) SET x.user_id = $new",
                        old=old, new=new,
                    ).consume()
                    # RecommendationRun is keyed by user_key rather than by a
                    # relationship.  Re-key it in the same transaction so a
                    # deleted account's snapshots cannot retain the old UUID.
                    tx.run(
                        "MATCH (r:RecommendationRun {user_key: $old}) "
                        "SET r.user_key = $new",
                        old=old, new=new,
                    ).consume()
                else:
                    for query in (
                        """
                        MATCH (u:User {id: $old})-[:PERFORMED]->(e:InteractionEvent)
                        DETACH DELETE e
                        """,
                        """
                        MATCH (u:User {id: $old})-[:SUBMITTED]->(r:Rating)
                        DETACH DELETE r
                        """,
                        """
                        MATCH (u:User {id: $old})-[:EXPOSED]->(x:Exposure)
                        DETACH DELETE x
                        """,
                        "MATCH (x:Exposure {user_id: $old}) DETACH DELETE x",
                        "MATCH (r:RecommendationRun {user_key: $old}) DETACH DELETE r",
                        "MATCH (u:User {id: $old}) DETACH DELETE u",
                    ):
                        tx.run(query, old=old).consume()
                tx.commit()
    except Exception as exc:
        logger.exception("account_graph_anonymisation_failed")
        raise GraphUnavailable(str(exc)) from exc
