"""Pagination primitives (§16.10).

Two contracts coexist by design:

* `StandardPagination` — page numbers for `GET /api/titles/` only (C-140–C-148),
  with the approved `count/next/previous/results` envelope.
* `CursorPagination` — the opaque, snapshot-bound cursor used by the
  recommendation and comment lists (C-481, C-500). The cursor is base64 of
  `{"s": snapshot_or_scope, "o": offset}`; a list is immutable for the life of
  a snapshot, so a cursor can never duplicate or skip an item.
"""

from __future__ import annotations

import base64
import binascii
import json

from rest_framework.exceptions import ParseError
from rest_framework.pagination import PageNumberPagination

from apps.api.common.errors import MSG_BAD_CURSOR


class StandardPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100

    def get_page_size(self, request):
        """C-143: a requested `page_size` above 100 is clamped, not rejected."""
        raw = request.query_params.get("page_size")
        if raw is None:
            return self.page_size
        try:
            value = int(raw)
        except (TypeError, ValueError):
            raise ParseError("page_size باید عدد صحیح مثبت باشد.")
        if value <= 0:
            raise ParseError("page_size باید عدد صحیح مثبت باشد.")
        return min(value, self.max_page_size)

    def get_page_number(self, request, paginator):
        """C-145/C-146: omitted page means 1; bad page is a 400."""
        raw = request.query_params.get("page")
        if raw is None:
            return 1
        try:
            value = int(raw)
        except (TypeError, ValueError):
            raise ParseError("page باید عدد صحیح مثبت باشد.")
        if value <= 0:
            raise ParseError("page باید عدد صحیح مثبت باشد.")
        return value


def encode_cursor(scope: str, offset: int) -> str:
    payload = json.dumps({"s": scope, "o": int(offset)}, separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def decode_cursor(raw: str) -> tuple[str, int]:
    """Decode an opaque cursor or raise the approved 400 body."""
    try:
        padded = raw + "=" * (-len(raw) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()).decode())
        scope = str(payload["s"])
        offset = int(payload["o"])
        if offset < 0 or not scope:
            raise ValueError
        return scope, offset
    except (KeyError, ValueError, TypeError, binascii.Error, json.JSONDecodeError):
        raise ParseError(MSG_BAD_CURSOR)


class PageNumberPagination20(StandardPagination):
    """Explicit 20-per-page paginator used by the catalog list view."""


class CursorPaginationMixin:
    """Shared plumbing for the snapshot/scope cursor lists (C-481, C-500).

    Subclasses provide `batch_size` and `scope_from_request()`; the mixin
    owns the `cursor`/`has_more`/`next_cursor` envelope so the recommendation
    and comment endpoints cannot drift apart.
    """

    batch_size = 10

    def scope_from_request(self) -> str:  # pragma: no cover - overridden
        raise NotImplementedError

    def parse_offset(self, request, scope: str) -> int:
        raw = request.query_params.get("cursor")
        if not raw:
            return 0
        cursor_scope, offset = decode_cursor(raw)
        if cursor_scope != scope:
            raise ParseError(MSG_BAD_CURSOR)
        return offset
