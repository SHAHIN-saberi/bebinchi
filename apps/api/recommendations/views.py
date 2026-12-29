"""`GET /api/recommendations/` (§16.10).

Three response states, each with its own approved copy:

* **200 with items** — `results`, `next_cursor` (only while more exist),
  `snapshot_id`, `has_more`;
* **410** — the snapshot expired: `{"detail": "فهرست پیشنهادها منقضی شده است."}`,
  and the SPA silently starts over with a toast;
* **503** — no model artefact at all: `{"detail": "سامانه‌ی پیشنهاد هنوز آماده نیست."}`,
  never an empty list that would read as "nothing to suggest".

Throttle: 60 requests per user per minute (a fixed rolling minute), returning
the generic 429 body with `Retry-After`.
"""

from __future__ import annotations

import math
import time

from django.conf import settings
from django.core.cache import cache
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.api.accounts.permissions import IsAuthenticatedOptIn
from apps.api.common.errors import (
    MSG_BAD_CURSOR,
    MSG_RATE_LIMITED,
    MSG_RECOMMENDER_NOT_READY,
    MSG_SNAPSHOT_EXPIRED,
    ApiError,
)
from apps.api.common.pagination import decode_cursor, encode_cursor
from apps.api.interactions import graph

from . import service
from .snapshot import (
    BATCH_SIZE,
    SnapshotExpired,
    build_snapshot,
    current_snapshot,
    load,
    mark_served,
    max_band_for_age,
    remember_shown,
)

THROTTLE_LIMIT = 60
THROTTLE_WINDOW = 60


class RecommendationThrottled(Exception):
    pass


def _enforce_throttle(user_id: str) -> None:
    key = f"rec:tpm:{user_id}"
    now = time.monotonic()
    hits = [t for t in (cache.get(key) or []) if now - t < THROTTLE_WINDOW]
    if len(hits) >= THROTTLE_LIMIT:
        raise RecommendationThrottled()
    hits.append(now)
    cache.set(key, hits, timeout=THROTTLE_WINDOW + 1)


class RecommendationView(APIView):
    permission_classes = [IsAuthenticatedOptIn]

    def get(self, request):
        # The kill switch applies to both a fresh request and a cursor
        # continuation; no model or snapshot work may happen while disabled.
        if not settings.RECOMMENDER_ENABLED:
            raise ApiError(MSG_RECOMMENDER_NOT_READY, status.HTTP_503_SERVICE_UNAVAILABLE)
        try:
            _enforce_throttle(str(request.user.id))
        except RecommendationThrottled:
            retry_after = max(1, math.ceil(THROTTLE_WINDOW))
            return Response(
                {"detail": MSG_RATE_LIMITED},
                status=429,
                headers={"Retry-After": str(retry_after)},
            )

        raw_cursor = request.query_params.get("cursor")
        if raw_cursor:
            return self._continue(request, raw_cursor)
        return self._first(request)

    # -- first batch --------------------------------------------------------
    def _first(self, request):
        user_id = str(request.user.id)
        snapshot = current_snapshot(user_id)
        if snapshot is None:
            try:
                items, model_version, fallback = service.build_for_user(request.user)
            except service.RecommenderNotReady:
                raise ApiError(MSG_RECOMMENDER_NOT_READY, status.HTTP_503_SERVICE_UNAVAILABLE)
            except graph.GraphUnavailable:
                raise ApiError(MSG_RECOMMENDER_NOT_READY, status.HTTP_503_SERVICE_UNAVAILABLE)
            snapshot = build_snapshot(request.user, items, model_version, fallback)

        window, has_more = snapshot.batch(0)
        exposure_id = None
        if window:
            try:
                graph.ensure_user_node(user_id, request.user.role)
                exposure_id = graph.create_exposure(
                    user_id=user_id,
                    snapshot_id=snapshot.id,
                    batch_index=0,
                    title_ids=[item.title_id for item in window],
                )
            except graph.GraphUnavailable:
                raise ApiError(MSG_RECOMMENDER_NOT_READY, status.HTTP_503_SERVICE_UNAVAILABLE)
            remember_shown(user_id, [item.title_id for item in window], snapshot.id)
        # The first call is also the reload/hydration path.  Reuse an open
        # snapshot, but advance its marker so an exhausted one is replaced on
        # the next first-call rather than being served forever.
        mark_served(user_id, snapshot.id, len(window))
        return Response(self._payload(snapshot, window, 0, has_more, exposure_id))

    # -- continuation -------------------------------------------------------
    def _continue(self, request, raw_cursor: str):
        try:
            scope, offset = decode_cursor(raw_cursor)
        except Exception:
            raise ApiError(MSG_BAD_CURSOR, status.HTTP_400_BAD_REQUEST)

        try:
            snapshot = load(scope, str(request.user.id))
        except SnapshotExpired:
            raise ApiError(MSG_SNAPSHOT_EXPIRED, status.HTTP_410_GONE)

        if offset % BATCH_SIZE != 0:
            raise ApiError(MSG_BAD_CURSOR, status.HTTP_400_BAD_REQUEST)

        window, has_more = snapshot.batch(offset)
        exposure_id = None
        if window:
            try:
                graph.ensure_user_node(str(request.user.id), request.user.role)
                exposure_id = graph.create_exposure(
                    user_id=str(request.user.id),
                    snapshot_id=snapshot.id,
                    batch_index=offset // BATCH_SIZE,
                    title_ids=[item.title_id for item in window],
                )
            except graph.GraphUnavailable:
                raise ApiError(MSG_RECOMMENDER_NOT_READY, status.HTTP_503_SERVICE_UNAVAILABLE)
            remember_shown(
                str(request.user.id), [item.title_id for item in window], snapshot.id
            )
        mark_served(str(request.user.id), snapshot.id, offset + len(window))
        return Response(self._payload(snapshot, window, offset, has_more, exposure_id))

    # -- shared payload -----------------------------------------------------
    def _payload(self, snapshot, window, offset: int, has_more: bool,
                 exposure_id: str | None) -> dict:
        next_cursor = None
        if has_more:
            next_cursor = encode_cursor(snapshot.id, offset + BATCH_SIZE)
        return {
            "results": [
                {
                    "title_id": item.title_id,
                    "position": offset + index,
                    "reason_codes": list(dict.fromkeys(item.reason_codes or []))[:3],
                    "score_bucket": self._bucket(item.score),
                }
                for index, item in enumerate(window)
            ],
            "next_cursor": next_cursor,
            "snapshot_id": snapshot.id,
            "has_more": has_more,
            "exposure_id": exposure_id,
            "model_version": snapshot.model_version,
        }

    @staticmethod
    def _bucket(score: float) -> str:
        """`high|medium|low` from the served list's own quantiles.

        A raw score is never returned: it looks precise and is not comparable
        across snapshots.
        """
        if score >= 0.66:
            return "high"
        if score >= 0.33:
            return "medium"
        return "low"


def declared_max_band(user) -> str | None:
    """Exposed for the contract test that an age gate is actually applied."""
    return max_band_for_age(user.age_years)
