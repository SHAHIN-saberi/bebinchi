"""Small shared view helpers."""

from __future__ import annotations

from django.http import HttpResponse, JsonResponse
from rest_framework.response import Response

from .errors import ApiError


def client_ip(request) -> str:
    """Best-effort source IP; the approved throttles key on it (C-430).

    Only the immediate peer address is used by default. `X-Forwarded-For` is
    honoured only when the trusted-proxy switch is on, so a client cannot
    spoof its way around a throttle by setting a header.
    """
    from django.conf import settings

    if getattr(settings, "BBCHI_TRUST_PROXY", False):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "0.0.0.0")


def handle_api_error(exc: ApiError) -> Response:
    if exc.field:
        return Response({exc.field: [exc.detail]}, status=exc.status_code)
    return Response({"detail": exc.detail}, status=exc.status_code)


def health_live(request):
    """Liveness: the Django process answers (§16.3)."""
    return JsonResponse({"status": "live"})


def health_ready(request):
    """Readiness: SQLite writable, Neo4j reachable, no maintenance flag.

    Three distinct failure reasons (`maintenance`, `db`, `graph`) so the
    supervisor's startup poll can log why it is still waiting instead of a
    bare 503.
    """
    from django.conf import settings
    from django.db import connection

    if settings.MAINTENANCE_FILE.exists():
        return JsonResponse({"status": "not_ready", "reason": "maintenance"}, status=503)

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:                       # pragma: no cover - defensive
        return JsonResponse({"status": "not_ready", "reason": "db"}, status=503)

    from apps.api.common import neo4j as neo4j_module

    if not neo4j_module.ping():
        return JsonResponse({"status": "not_ready", "reason": "graph"}, status=503)

    return JsonResponse({"status": "ready"})


def csrf_bootstrap(request):
    """Set the CSRF cookie when Django serves the SPA document (C-139).

    C-139 forbids adding a separate CSRF API route, so this is not an endpoint
    the client calls: it is the view that renders the app shell, and setting
    the cookie is a side effect of loading the page. React reads the cookie
    and sends `X-CSRFToken` on every state-changing request.

    The shell is a minimal HTML document in V1's local build: the React bundle
    is self-hosted and mounted on `#root`, and the document carries no inline
    script, which is what lets the CSP stay strict.
    """
    from django.middleware.csrf import get_token
    from django.templatetags.static import static
    from django.template.loader import render_to_string

    get_token(request)                       # writes the cookie
    html = render_to_string(
        "index.html",
        {
            # `static()` resolves the hashed name from the manifest storage;
            # with the plain storage it degrades to the unhashed path, which is
            # what the dev server serves.
            "static_css": static("assets/index.css"),
            "static_js": static("assets/app.js"),
            "static_font": static("fonts/vazirmatn-arabic-wght-normal.woff2"),
        },
    )
    return HttpResponse(html, content_type="text/html; charset=utf-8")
