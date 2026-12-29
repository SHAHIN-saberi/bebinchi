"""Ranking service: stage 1 → cascade → snapshot (§16.12, C-478–C-481).

This module is the only place the API talks to the model artefacts. Three
degradation states, in order:

1. **both stages available** — cascade order, `reason_codes` from features;
2. **stage 2 missing** — stage-1 order, `reason_codes: ["stage1_only"]`;
3. **no model at all** — 503, never an empty list that looks like "no
   recommendations for you".

A zero-event user gets popularity order with `reason_codes: ["popular"]`.
No human-readable reason text is generated here: `reason_codes` are stable
machine codes and the SPA maps them to the approved Persian phrases.
"""

from __future__ import annotations

import logging

from django.conf import settings

from apps.api.catalog import repository
from apps.api.catalog.taxonomy.age import band_for_age
from apps.api.interactions import graph

from .snapshot import (
    RecommendationItem,
    age_gate,
    recent_title_ids,
)
from .explain import explain_recommendations  # re-exported public helper

logger = logging.getLogger("bbchi")

POPULARITY_CODE = "popular"
STAGE1_ONLY_CODE = "stage1_only"
MAX_REASON_CODES = 3


class RecommenderNotReady(RuntimeError):
    """No model artefact is available; the view returns 503."""


def _reason_codes(genres: list[str], moods: list[str]) -> list[str]:
    """Stable codes: `genre:<key>` and `mood:<key>`, capped at three."""
    codes = [f"genre:{key}" for key in genres] + [f"mood:{key}" for key in moods]
    return codes[:MAX_REASON_CODES]


def _candidate_reason_codes(candidate) -> list[str]:
    """Use two-hop codes when available, capped by the wire contract."""
    codes = getattr(candidate, "reason_codes", None)
    if codes:
        return list(dict.fromkeys(str(code) for code in codes))[:MAX_REASON_CODES]
    return _reason_codes(candidate.genre_keys, candidate.mood_keys)


def _catalogue_records():
    """Read the complete catalogue for pre-cut eligibility and popularity."""
    total = repository.count_titles({})
    if not total:
        return []
    return repository.list_titles({}, sort="year_desc", skip=0, limit=total)


def catalogue_popularity(limit: int, exclude_ids: set[str] | None = None,
                         allow_band=None) -> list[str]:
    """Popularity order with all eligibility rules applied before the cut."""
    excluded = exclude_ids or set()
    allow_band = allow_band or (lambda _band: True)
    return [
        record.id for record in _catalogue_records()
        if record.id not in excluded and allow_band(record.age_band)
    ][:limit]


def _popularity_items(records, excluded: set[str], allow_band) -> list[RecommendationItem]:
    eligible = [
        record for record in records
        if record.id not in excluded and allow_band(record.age_band)
    ][:settings.RECOMMENDATION_MAX_TITLES]
    return [
        RecommendationItem(
            title_id=record.id,
            score=0.0,
            reason_codes=[POPULARITY_CODE],
            stage1_rank=rank,
        )
        for rank, record in enumerate(eligible)
    ]


def build_for_user(user) -> tuple[list[RecommendationItem], str, str | None]:
    """Return `(items, model_version, fallback_kind)` for a fresh snapshot.

    Exclusions happen **before** the pool cut, so an ineligible title can
    never occupy a slot in the top 200 (C-480).
    """
    if not settings.RECOMMENDER_ENABLED:
        raise RecommenderNotReady("recommender disabled")
    # `_load_engine` is the only sanctioned entry point: it maps a missing
    # artefact to `None`, which becomes the approved 503. Calling the ML
    # loader directly would leak a `FileNotFoundError` as a 500.
    engine = _load_engine()
    if engine is None:
        raise RecommenderNotReady("no model artefact")

    excluded = graph.engagement_title_ids(str(user.id))
    excluded |= recent_title_ids(str(user.id))
    allow_band = age_gate(band_for_age(user.age_years))
    records = _catalogue_records()

    # Age ineligibility is an exclusion, not a post-processing filter.  Add it
    # to the engine's exclusion set so an ineligible high-scoring title cannot
    # consume one of the 200 candidate slots (C-480).
    excluded |= {
        record.id for record in records if not allow_band(record.age_band)
    }

    # A genuinely new account gets the approved popularity fallback directly;
    # it must not need a stage-1 interaction row merely to reach that branch.
    if not graph.has_interaction_history(str(user.id)):
        return _popularity_items(records, excluded, allow_band), engine.model_version, "popular"

    pool = engine.stage1_pool(
        user_id=str(user.id),
        exclude_ids=excluded,
        limit=settings.RECOMMENDATION_MAX_TITLES,
    )
    # Keep this as defense in depth for custom engine implementations; the
    # exclusion set above is the rule that governs the actual top-200 cut.
    pool = [candidate for candidate in pool if allow_band(candidate.age_band)]

    if not pool:
        return _popularity_items(records, excluded, allow_band), engine.model_version, "popular"

    if not engine.has_stage2:
        items = [
            RecommendationItem(
                title_id=candidate.title_id,
                score=candidate.stage1_score,
                reason_codes=[STAGE1_ONLY_CODE] + _reason_codes(
                    candidate.genre_keys, candidate.mood_keys
                )[:2],
                stage1_rank=candidate.rank,
            )
            for candidate in pool
        ]
        return items, engine.model_version, "stage1_only"

    ranked = engine.rerank(user_id=str(user.id), candidates=pool)
    items = [
        RecommendationItem(
            title_id=item.title_id,
            score=item.probability,
            reason_codes=_candidate_reason_codes(item),
            # `Candidate` carries `rank` (the stage-1 position); the response
            # model calls it `stage1_rank`. Reading `item.stage1_rank` raised
            # AttributeError on every request that reached the cascade path —
            # which is exactly the case this branch runs, so stage 2 could
            # never have served a single recommendation.
            stage1_rank=item.rank,
        )
        for item in ranked
    ]
    return items, engine.model_version, None


def _load_engine():
    """Load the model bundle once per process.

    Imported lazily so a missing LightFM/torch install degrades to a 503
    instead of breaking every other endpoint at import time.
    """
    from apps.api.ml.inference import load_engine

    try:
        return load_engine()
    except FileNotFoundError:
        logger.warning("recommender_disabled_no_artefact")
        return None
