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
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone as dt_timezone

from django.conf import settings
from django.core.cache import cache

SNAPSHOT_TTL = timedelta(hours=24)
SNAPSHOT_CACHE_PREFIX = "rec:snapshot:"
RECENT_CACHE_PREFIX = "rec:recent:"
BATCH_SIZE = 10
RECENT_SNAPSHOT_COUNT = 3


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


def _cache_key(snapshot_id: str) -> str:
    return f"{SNAPSHOT_CACHE_PREFIX}{snapshot_id}"


def _recent_key(user_id: str) -> str:
    return f"{RECENT_CACHE_PREFIX}{user_id}"


def new_snapshot_id() -> str:
    """`YYYYMMDDTHHMMSSZ` plus a short random suffix.

    The timestamp prefix makes a snapshot id sortable in logs; the suffix
    keeps two snapshots built in the same second distinct.
    """
    stamp = datetime.now(dt_timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{uuid.uuid4().hex[:6]}"


def recent_title_ids(user_id: str) -> set[str]:
    """Titles shown in the previous `RECENT_SNAPSHOT_COUNT` snapshots."""
    raw = cache.get(_recent_key(user_id)) or []
    merged: set[str] = set()
    for entry in raw:
        merged.update(entry)
    return merged


def remember_shown(user_id: str, title_ids: list[str]) -> None:
    raw = cache.get(_recent_key(user_id)) or []
    raw.append(list(title_ids))
    cache.set(_recent_key(user_id), raw[-RECENT_SNAPSHOT_COUNT:], timeout=7 * 24 * 3600)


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
        _cache_key(snapshot.id),
        json.dumps(payload, ensure_ascii=False),
        timeout=int(SNAPSHOT_TTL.total_seconds()),
    )


def load(snapshot_id: str, user_id: str) -> Snapshot:
    raw = cache.get(_cache_key(snapshot_id))
    if raw is None:
        raise SnapshotExpired(snapshot_id)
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
        cache.delete(_cache_key(snapshot_id))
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
    snapshot = Snapshot(
        id=new_snapshot_id(),
        user_id=str(user.id),
        created_at=datetime.now(dt_timezone.utc),
        items=items,
        model_version=model_version,
        fallback=fallback,
    )
    store(snapshot)
    remember_shown(str(user.id), [item.title_id for item in items[:BATCH_SIZE]])
    return snapshot


def recommend_enabled() -> bool:
    return bool(getattr(settings, "RECOMMENDER_ENABLED", True))
