"""Read-only catalog API (§16.10).

Route contract:

    GET /api/titles/        200 envelope, 400 on a malformed page/page_size,
                            404 when the page is beyond the last one
    GET /api/titles/{id}/   detail, 404 `{"detail": ...}` when unknown

Unknown *filter* values are ignored (§16.10). That is deliberate: a stale
bookmarked filter should show the catalogue, not an error page.
"""

from __future__ import annotations

import math

from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.api.common.errors import MSG_CATALOG_UNAVAILABLE, MSG_NOT_FOUND, ApiError
from apps.api.common.pagination import StandardPagination

from . import repository
from .serializers import (
    TitleDetailSerializer,
    TitleListSerializer,
    detail_context,
)
from .taxonomy import genres as genre_vocab
from .taxonomy import moods as mood_vocab
from .taxonomy.age import AGE_BANDS

VALID_BANDS = set(AGE_BANDS)


def _parse_positive_int(raw: str | None, name: str) -> int | None:
    if raw is None or raw == "":
        return None
    if not raw.lstrip("-").isdigit():
        raise ApiError(f"{name} باید عدد صحیح باشد.", status.HTTP_400_BAD_REQUEST)
    value = int(raw)
    if value <= 0:
        raise ApiError(f"{name} باید عدد صحیح مثبت باشد.", status.HTTP_400_BAD_REQUEST)
    return value


def _known(raw: str | None, predicate) -> str:
    """Return the value only when the vocabulary knows it; else empty."""
    value = (raw or "").strip()
    return value if value and predicate(value) else ""


def _parse_int(raw: str | None) -> int | None:
    if raw is None or raw == "":
        return None
    if not raw.lstrip("-").isdigit():
        return None                     # unknown filter values are ignored
    return int(raw)


class TitleListView(APIView):
    permission_classes = [AllowAny]
    pagination_class = StandardPagination

    def get(self, request):
        params = request.query_params
        page = _parse_positive_int(params.get("page"), "page")
        page_size = _parse_positive_int(params.get("page_size"), "page_size")
        page = page or 1
        page_size = min(page_size or 20, 100)

        filters = {
            "q": params.get("q") or "",
            "content_type": params.get("content_type") or params.get("type") or "",
            # Unknown vocabulary values are dropped here rather than filtered
            # on: a stale bookmark should show the catalogue (§16.10).
            "genre": _known(params.get("genre"), genre_vocab.layer_for),
            "mood": _known(params.get("mood"), lambda key: key in mood_vocab.MOODS),
            "age_bands": self._bands(params.get("age_band_max")),
            "year_min": _parse_int(params.get("year_min")),
            "year_max": _parse_int(params.get("year_max")),
        }
        sort = (params.get("sort") or "title").strip()

        try:
            total = repository.count_titles(filters)
        except repository.GraphUnavailable:
            raise ApiError(MSG_CATALOG_UNAVAILABLE, status.HTTP_503_SERVICE_UNAVAILABLE)
        last_page = max(1, math.ceil(total / page_size))
        if page > last_page:
            raise ApiError(MSG_NOT_FOUND, status.HTTP_404_NOT_FOUND)

        try:
            records = repository.list_titles(
                filters, sort=sort, skip=(page - 1) * page_size, limit=page_size
            )
        except repository.GraphUnavailable:
            raise ApiError(MSG_CATALOG_UNAVAILABLE, status.HTTP_503_SERVICE_UNAVAILABLE)
        results = TitleListSerializer(records, many=True).data

        base = request.build_absolute_uri(request.path)
        next_url = self._page_url(base, params, page + 1) if page < last_page else None
        prev_url = self._page_url(base, params, page - 1) if page > 1 else None
        return Response({
            "count": total,
            "next": next_url,
            "previous": prev_url,
            "results": results,
        })

    @staticmethod
    def _bands(raw: str | None) -> list[str]:
        """`age_band_max` means "this band and everything below it" (§16.10)."""
        if not raw:
            return []
        if raw not in VALID_BANDS:
            return []
        order = ["0+", "6+", "12+", "16+", "18+"]
        return order[: order.index(raw) + 1]

    @staticmethod
    def _page_url(base: str, params, page: int) -> str:
        query = params.copy()
        query["page"] = str(page)
        encoded = "&".join(f"{key}={value}" for key, value in query.items())
        return f"{base}?{encoded}"


class TitleDetailView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, title_id):
        try:
            record = repository.get_title(str(title_id))
        except repository.GraphUnavailable:
            raise ApiError(MSG_CATALOG_UNAVAILABLE, status.HTTP_503_SERVICE_UNAVAILABLE)
        if record is None:
            raise ApiError(MSG_NOT_FOUND, status.HTTP_404_NOT_FOUND)

        similar = repository.similar_titles(record.id)
        payload = TitleDetailSerializer(
            record, context=detail_context(record, similar)
        ).data
        payload["age_warning_fa"] = record.age_warning
        return Response(payload)


class TitlePosterView(APIView):
    """Serve cached local poster bytes over same-origin (/api/titles/<id>/poster/)."""

    permission_classes = [AllowAny]

    def get(self, request, title_id):
        from django.http import HttpResponse

        from .serializers import poster_file_for

        path = poster_file_for(str(title_id))
        if path is None:
            raise ApiError(MSG_NOT_FOUND, status.HTTP_404_NOT_FOUND)
        ext = path.suffix.lower()
        content_type = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".webp": "image/webp",
        }.get(ext, "image/jpeg")
        response = HttpResponse(path.read_bytes(), content_type=content_type)
        response["Cache-Control"] = "public, max-age=86400"
        return response
