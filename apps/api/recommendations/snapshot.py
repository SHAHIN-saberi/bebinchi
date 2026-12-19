"""Recommendation snapshots (§16.10, C-480/C-481).

A snapshot is an **immutable ranked list** built once and then served in
batches of 10. That immutability is what makes the cursor safe: an offset into
a list that cannot change can never duplicate or skip a title.

Lifecycle rules implemented here:

* a first call without a cursor builds a new snapshot, or reuses the open one
  if it is younger than 24 h and still has unseen items;
* excluded from every snapshot: titles the user rated, liked, disliked, saved,
  completed, or watched, plus titles already shown in the previous three
  snapshots, plus titles whose band exceeds the declared age;
* an expired or unknown snapshot is a **410**, and the client starts over;
* when the list is exhausted, the response is `has_more: false` with an empty
  `results` array — that empty array is the approved "we are done" signal,
  and it is what triggers the end-of-list copy, not an error.

The snapshot record itself lives in the cache with an explicit build time so
expiry is a fact, not an inference.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone as dt_timezone

from django.conf import settings
from django.core.cache import cache

SNAPSHOT_TTL = timedelta(hours=24)
SNAPSHOT_CACHE_PREFIX = "rec:snapshot:"
RECENT_CACHE_PREFIX = "rec:recent:"
CURRENT_CACHE_PREFIX = "rec:current:"
BATCH_SIZE = 10
RECENT_SNAPSHOT_COUNT = 3

logger = logging.getLogger("bbchi")
_GRAPH_AVAILABLE: bool | None = None


def _graph_available() -> bool:
    """Probe once per process; the supervisor has already made graph ready."""
    global _GRAPH_AVAILABLE
    if _GRAPH_AVAILABLE is None:
        from apps.api.common import neo4j
        _GRAPH_AVAILABLE = neo4j.ping()
    return _GRAPH_AVAILABLE


class SnapshotExpired(Exception):
    """Raised for an unknown or stale cursor; the view maps it to 410."""


@dataclass(slots=True)
class RecommendationItem:
    title_id: str
    score: float
    reason_codes: list[str] = field(default_factory=list)
    stage1_rank: int | None = None


@dataclass(slots=True)
class Snapshot:
    id: str
    user_id: str
    created_at: datetime
    items: list[RecommendationItem]
    model_version: str
    fallback: str | None = None          # "popular" | "stage1_only" | None

    @property
    def is_expired(self) -> bool:
        now = datetime.now(dt_timezone.utc)
        return now - self.created_at > SNAPSHOT_TTL

    def batch(self, offset: int) -> tuple[list[RecommendationItem], bool]:
        window = self.items[offset: offset + BATCH_SIZE]
        has_more = offset + BATCH_SIZE < len(self.items)
        return window, has_more


def _cache_key(snapshot_id: str, user_id: str | None = None) -> str:
    """Cache snapshots per account as well as by their wire identifier.

    Two accounts can request a snapshot in the same UTC second.  The graph
    already uses `(snapshot_id, user_key)` as its key; the cache must use the
    same scope or one account could overwrite another's immutable list.
    The optional argument keeps the old helper useful to small standalone
    callers, while all application reads and writes pass `user_id`.
    """
    scope = f"{user_id}:" if user_id is not None else ""
    return f"{SNAPSHOT_CACHE_PREFIX}{scope}{snapshot_id}"


def _recent_key(user_id: str) -> str:
    return f"{RECENT_CACHE_PREFIX}{user_id}"


def _current_key(user_id: str) -> str:
    return f"{CURRENT_CACHE_PREFIX}{user_id}"


def new_snapshot_id() -> str:
    """Return the exact UTC training/snapshot identifier from §16.4.

    The cursor and the persisted ``RecommendationRun`` both use this value;
    no random suffix is permitted in the wire format.
    """
    return datetime.now(dt_timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _unique_snapshot_id(user_id: str) -> str:
    """Keep the exact UTC wire format without reusing a cached snapshot id."""
    moment = datetime.now(dt_timezone.utc).replace(microsecond=0)
    for _ in range(24 * 60 * 60):
        candidate = moment.strftime("%Y%m%dT%H%M%SZ")
        if cache.get(_cache_key(candidate, user_id)) is None:
            return candidate
        # A same-second rebuild after exhaustion must not overwrite the list
        # its cursor refers to.  Advancing the logical UTC second preserves the
        # approved shape and, unlike a random suffix, keeps cursors opaque but
        # deterministic for the lifetime of the snapshot.
        moment += timedelta(seconds=1)
    raise RuntimeError("could not allocate a unique recommendation snapshot id")


def current_snapshot(user_id: str) -> Snapshot | None:
    """Return the open, not-yet-exhausted snapshot for this account.

    The current pointer stores the furthest served offset.  A first-call
    reload therefore reuses the same immutable list instead of creating a new
    snapshot on every page load; once the last batch is served, the next
    first-call builds a fresh one.
    """
    raw = cache.get(_current_key(user_id)) or {}
    snapshot_id = raw.get("snapshot_id") if isinstance(raw, dict) else None
    if not snapshot_id:
        return None
    try:
        current = load(snapshot_id, user_id)
    except SnapshotExpired:
        cache.delete(_current_key(user_id))
        return None
    if int(raw.get("offset", 0)) >= len(current.items):
        return None
    return current


def mark_served(user_id: str, snapshot_id: str, offset: int) -> None:
    """Remember the furthest contiguous batch served from a snapshot."""
    cache.set(
        _current_key(user_id),
        {"snapshot_id": snapshot_id, "offset": int(offset)},
        timeout=int(SNAPSHOT_TTL.total_seconds()),
    )


def recent_title_ids(user_id: str) -> set[str]:
    """Titles actually rendered in the previous three snapshots.

    A snapshot can contain several rendered batches.  The exclusion window is
    measured in snapshots, not in individual batches; the graph query and the
    locmem fallback therefore both group by ``snapshot_id``.
    """
    raw = cache.get(_recent_key(user_id)) or []
    merged: set[str] = set()
    for entry in raw:
        if isinstance(entry, dict):
            merged.update(entry.get("title_ids") or [])
        else:
            # Read the old batch-shaped cache entries without trusting them as
            # a substitute for the graph-backed snapshot history.
            merged.update(entry)
    if _graph_available():
        from apps.api.interactions import graph
        try:
            merged.update(graph.recent_shown_title_ids(str(user_id)))
        except graph.GraphUnavailable:
            logger.warning("recent_graph_history_unavailable")
    return merged


def remember_shown(user_id: str, title_ids: list[str], snapshot_id: str) -> None:
    """Record a rendered batch under its snapshot, retaining three snapshots."""
    if not title_ids:
        return
    raw = cache.get(_recent_key(user_id)) or []
    entries: list[dict] = []
    for entry in raw:
        if isinstance(entry, dict) and entry.get("snapshot_id"):
            entries.append(entry)
        elif isinstance(entry, (list, tuple)):
            # Migrate an old locmem entry to a synthetic snapshot bucket.  It
            # remains a conservative exclusion until the graph history loads.
            entries.append({"snapshot_id": f"legacy:{len(entries)}", "title_ids": list(entry)})
    current = next((entry for entry in entries if entry["snapshot_id"] == snapshot_id), None)
    if current is None:
        current = {"snapshot_id": snapshot_id, "title_ids": []}
    current["title_ids"] = sorted(set(current["title_ids"]) | set(title_ids))
    # Keep the most recently updated snapshots, not merely the last three API
    # calls (multiple calls can belong to one immutable snapshot).
    entries = [entry for entry in entries if entry["snapshot_id"] != snapshot_id]
    entries.append(current)
    cache.set(
        _recent_key(user_id), entries[-RECENT_SNAPSHOT_COUNT:],
        timeout=7 * 24 * 3600,
    )


def store(snapshot: Snapshot) -> None:
    payload = {
        "id": snapshot.id,
        "user_id": snapshot.user_id,
        "created_at": snapshot.created_at.isoformat(),
        "model_version": snapshot.model_version,
        "fallback": snapshot.fallback,
        "items": [
            {
                "title_id": item.title_id,
                "score": item.score,
                "reason_codes": item.reason_codes,
                "stage1_rank": item.stage1_rank,
            }
            for item in snapshot.items
        ],
    }
    cache.set(
        _cache_key(snapshot.id, snapshot.user_id),
        json.dumps(payload, ensure_ascii=False),
        timeout=int(SNAPSHOT_TTL.total_seconds()),
    )
    if _graph_available():
        from apps.api.interactions import graph
        try:
            graph.save_recommendation_run(
                snapshot_id=snapshot.id,
                user_key=snapshot.user_id,
                model_version=snapshot.model_version,
                created_at_utc=snapshot.created_at.isoformat(),
                items=[
                    {
                        "title_id": item.title_id,
                        "position": index,
                        "p": item.score,
                        "stage1_rank": item.stage1_rank,
                        "reason_codes": item.reason_codes,
                    }
                    for index, item in enumerate(snapshot.items)
                ],
            )
        except graph.GraphUnavailable:
            # The cache remains a usable cursor store during a graph outage;
            # the outage is logged rather than silently claiming a graph run.
            logger.warning("recommendation_run_graph_write_failed")


def load(snapshot_id: str, user_id: str) -> Snapshot:
    raw = cache.get(_cache_key(snapshot_id, user_id))
    if raw is None:
        # Locmem is only a fast path.  A process restart must not turn a valid
        # persisted recommendation run into an unknown/expired cursor.
        if not _graph_available():
            raise SnapshotExpired(snapshot_id)
        from apps.api.interactions import graph
        try:
            persisted = graph.load_recommendation_run(snapshot_id, str(user_id))
        except graph.GraphUnavailable as exc:
            raise SnapshotExpired(snapshot_id) from exc
        if persisted is None:
            raise SnapshotExpired(snapshot_id)
        data = {
            "id": snapshot_id,
            "user_id": str(user_id),
            "created_at": persisted["created_at_utc"],
            "model_version": persisted["model_version"],
            "fallback": None,
            "items": [
                {
                    "title_id": item["title_id"],
                    "score": item.get("p") or 0.0,
                    "reason_codes": item.get("reason_codes") or [],
                    "stage1_rank": item.get("stage1_rank"),
                    "position": item.get("position"),
                }
                for item in sorted(
                    persisted["items"], key=lambda item: item.get("position") or 0
                )
            ],
        }
    else:
        data = json.loads(raw)
    if data["user_id"] != user_id:
        # A snapshot belongs to exactly one account; a foreign id is a 410,
        # never a peek into someone else's list.
        raise SnapshotExpired(snapshot_id)
    snapshot = Snapshot(
        id=data["id"],
        user_id=data["user_id"],
        created_at=datetime.fromisoformat(data["created_at"]),
        items=[
            RecommendationItem(
                title_id=item["title_id"],
                score=item["score"],
                reason_codes=item.get("reason_codes") or [],
                stage1_rank=item.get("stage1_rank"),
            )
            for item in data["items"]
        ],
        model_version=data["model_version"],
        fallback=data.get("fallback"),
    )
    if snapshot.is_expired:
        cache.delete(_cache_key(snapshot_id, user_id))
        raise SnapshotExpired(snapshot_id)
    return snapshot


def age_gate(max_band: str | None):
    """Return a predicate that rejects titles above the user's band.

    An unknown age on a title is treated as the fallback band, so an
    unassessed title is never shown to a user who declared a lower age.
    """
    order = ["0+", "6+", "12+", "16+", "18+"]
    if max_band is None:
        return lambda title_band: True
    try:
        ceiling = order.index(max_band)
    except ValueError:
        ceiling = order.index("12+")
    def allow(title_band: str | None) -> bool:
        band = title_band or "12+"
        try:
            return order.index(band) <= ceiling
        except ValueError:
            return False
    return allow


def fingerprint(items: list[RecommendationItem]) -> str:
    """Stable hash of a served list, used by tests and the run audit."""
    payload = "|".join(item.title_id for item in items)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def max_band_for_age(age_years: int | None) -> str | None:
    """Declared age to the highest band the user may be shown (C-059)."""
    from apps.api.catalog.taxonomy.age import band_for_age

    return band_for_age(age_years)


def build_snapshot(user, items: list[RecommendationItem],
                   model_version: str, fallback: str | None = None) -> Snapshot:
    user_id = str(user.id)
    snapshot = Snapshot(
        id=_unique_snapshot_id(user_id),
        user_id=user_id,
        created_at=datetime.now(dt_timezone.utc),
        items=items,
        model_version=model_version,
        fallback=fallback,
    )
    cache.delete(_current_key(user_id))
    store(snapshot)
    # Recent history is updated by the view after each actual exposure.  A
    # snapshot contains up to 200 candidates, but only the rendered batch was
    # shown to the user and may be excluded from a later snapshot.
    return snapshot


def recommend_enabled() -> bool:
    return bool(getattr(settings, "RECOMMENDER_ENABLED", True))
