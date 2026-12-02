"""Shared HTTP helpers: error bodies and governed error copy.

Error shape follows the approved DRF convention (§16.10):
  general  -> {"detail": "..."}         (C-304)
  field    -> {"field": ["..."]}        (C-304)
All user-facing strings are Persian and are frozen copy (§AGENTS §9).
"""

from __future__ import annotations

import logging

from django.http import JsonResponse
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler

logger = logging.getLogger("bbchi")

# Frozen user-facing copy (approved strings, §16.10/§16.11).
MSG_RATE_LIMITED = (
    "درخواست شما موقتاً محدود شده است. لطفاً بعد از پایان زمان انتظار دوباره تلاش کنید."
)
MSG_LOGIN_FAILED = "ایمیل یا رمز عبور درست نیست."
MSG_EMAIL_TAKEN = "این ایمیل قبلاً ثبت شده است."
MSG_BAD_CURSOR = "نشانی ادامه‌ی فهرست معتبر نیست."
MSG_SNAPSHOT_EXPIRED = "فهرست پیشنهادها منقضی شده است."
MSG_RECOMMENDER_NOT_READY = "سامانه‌ی پیشنهاد هنوز آماده نیست."
MSG_COMMENT_BATCH_FAILED = "دریافت نظرها ناموفق بود. دوباره تلاش کن."
MSG_MAINTENANCE = "سامانه موقتاً در حال به‌روزرسانی است. کمی بعد دوباره تلاش کن."
MSG_NOT_FOUND = "موردی پیدا نشد."
MSG_FORBIDDEN = "اجازه‌ی این کار را ندارید."
MSG_METHOD = "این روش درخواست پشتیبانی نمی‌شود."
# Graph (Neo4j) unreachable while serving the catalogue or a title detail.
# Health probes stay detail-free (C-464); a user-facing 503 still has to say
# something, and "not found" would be a lie about a title that exists.
MSG_CATALOG_UNAVAILABLE = "کاتالوگ در حال حاضر در دسترس نیست. کمی بعد دوباره تلاش کن."
MSG_BAD_REQUEST = "درخواست معتبر نیست."


class ApiError(Exception):
    """Raise from a view to return a governed JSON error body."""

    def __init__(self, detail: str, status_code: int = 400, field: str | None = None):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.field = field


def error_response(detail: str, status_code: int, headers: dict | None = None) -> Response:
    payload: dict = {"detail": detail}
    return Response(payload, status=status_code, headers=headers or {})


def field_error(field: str, message: str, status_code: int = 400) -> Response:
    return Response({field: [message]}, status=status_code)


def persian_exception_handler(exc, context):
    """DRF exception handler that keeps the approved body shape.

    `ApiError` is a plain exception rather than a DRF `APIException`, because
    views raise it directly and some call sites are outside DRF's own
    exception flow; it is translated here so every raise site produces the
    same governed body.
    """
    if isinstance(exc, ApiError):
        if exc.field:
            return Response({exc.field: [exc.detail]}, status=exc.status_code)
        return Response({"detail": exc.detail}, status=exc.status_code)

    response = exception_handler(exc, context)
    if response is None:
        logger.exception("unhandled_api_error")
        return Response({"detail": "خطای داخلی رخ داد."}, status=500)

    if isinstance(response.data, dict) and set(response.data) == {"detail"}:
        return response
    if isinstance(response.data, dict):
        return response
    if isinstance(response.data, list):
        return Response({"detail": "درخواست معتبر نیست.", "errors": response.data},
                        status=response.status_code)
    return response


def csrf_failure(request, reason: str = "") -> JsonResponse:
    """CSRF failure in the approved body shape, never an HTML page.

    The SPA sends `X-CSRFToken` on every state-changing request; when the
    token is missing or stale the client must receive JSON it can act on
    (refresh the token and retry), not a Django error page it cannot parse.
    """
    logger.info("csrf_failure path=%s", request.path)
    return JsonResponse({"detail": MSG_BAD_REQUEST}, status=403)
