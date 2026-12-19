"""Middleware: CSP header and the maintenance write-block (§16.3, §16.9).

Both are deliberately tiny. The maintenance middleware is the **only** thing
that reads the flag on the request path; only `management/archive.py` and
`management/restore.py` may write it (C-457 rule 2).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone

from django.conf import settings
from django.http import JsonResponse
from django.utils import timezone
from django.utils.deprecation import MiddlewareMixin
from rest_framework import status

from .errors import MSG_MAINTENANCE

#: Paths that must keep accepting writes inside a maintenance window.
MAINTENANCE_ALLOWED_PREFIXES = (
    "/admin/",
    "/health/",
    "/api/management/archive/",
)

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


class ContentSecurityPolicyMiddleware(MiddlewareMixin):
    """Attach the single approved CSP to every response."""

    def process_response(self, request, response):
        response["Content-Security-Policy"] = settings.CONTENT_SECURITY_POLICY
        return response


class AbsoluteSessionMiddleware(MiddlewareMixin):
    """Add the 30-day absolute cap to Django's 14-day sliding expiry."""

    def process_request(self, request):
        session = getattr(request, "session", None)
        if session is None:
            return None
        raw = session.get("_bbchi_session_created_at")
        if raw is None:
            # Sessions created before this marker was introduced receive a
            # start time on their next request; all new logins write it directly.
            if session.get("_auth_user_id"):
                session["_bbchi_session_created_at"] = timezone.now().isoformat()
            return None
        try:
            started = datetime.fromisoformat(str(raw))
            if started.tzinfo is None:
                started = started.replace(tzinfo=dt_timezone.utc)
            if timezone.now() - started > timedelta(
                seconds=settings.SESSION_ABSOLUTE_MAX_AGE
            ):
                session.flush()
        except (TypeError, ValueError):
            session.flush()
        return None


class MaintenanceModeMiddleware(MiddlewareMixin):
    """Reject writes with 503 while the archive/restore flag exists (C-434).

    Reads keep working, so an operator can watch the service and the SPA can
    render a meaningful "we are updating" state instead of a dead socket.
    """

    def process_request(self, request):
        if request.path.startswith(MAINTENANCE_ALLOWED_PREFIXES):
            return None
        if not settings.MAINTENANCE_FILE.exists():
            return None
        if request.method in SAFE_METHODS:
            return None
        return JsonResponse(
            {"detail": MSG_MAINTENANCE},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
