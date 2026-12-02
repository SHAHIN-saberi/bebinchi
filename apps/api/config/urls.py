"""URL configuration (§16.10 API contract).

The route table in §16.10 is the authority; every entry below appears there
and nothing else is exposed. `/health/live` and `/health/ready` are outside
`/api/` on purpose: the supervisor polls them, and they must stay reachable
while the API is in a maintenance window.
"""

from django.contrib import admin
from django.urls import include, path, re_path
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.api.common import views as common_views
from apps.api.common.errors import MSG_NOT_FOUND, ApiError


class ApiNotFoundView(APIView):
    """Unmatched `/api/` path, in the governed JSON shape.

    Without this route Django's answer is an HTML 404 page, which the SPA's
    error parser cannot read (it would report «HTTP 404» instead of the
    approved sentence). Only unknown *paths* land here: a bad `page` is still
    the view's own 400, and an unknown id is still a 404 with the same body.
    """

    authentication_classes: list = []
    permission_classes: list = []

    def get(self, request, *args, **kwargs):
        raise ApiError(MSG_NOT_FOUND, status.HTTP_404_NOT_FOUND)

    post = get
    put = get
    patch = get
    delete = get


def api_not_found(request, *args, **kwargs):
    """Function wrapper so `re_path` works with both sync and test clients."""
    return ApiNotFoundView.as_view()(request, *args, **kwargs)

urlpatterns = [
    path("health/live", common_views.health_live, name="health-live"),
    path("health/ready", common_views.health_ready, name="health-ready"),
    path("api/auth/", include("apps.api.accounts.urls")),
    path("api/", include("apps.api.catalog.urls")),
    path("api/", include("apps.api.interactions.urls")),
    path("api/", include("apps.api.comments.urls")),
    path("api/", include("apps.api.recommendations.urls")),
    path("api/management/", include("apps.api.management.urls")),
    # Any other `/api/…` path answers JSON rather than Django's HTML 404.
    re_path(r"^api/.*$", api_not_found),
    path("admin/", admin.site.urls),
    # Catch-all SPA shell: the CSRF cookie is set while serving the document
    # (C-139), and the React router owns every path below `/`.
    path("", common_views.csrf_bootstrap, name="spa"),
    re_path(r"^(?!api/|health/|admin/|static/).*$", common_views.csrf_bootstrap),
]
