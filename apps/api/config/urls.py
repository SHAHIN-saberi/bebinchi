"""URL configuration (§16.10 API contract).

The route table in §16.10 is the authority; every entry below appears there
and nothing else is exposed. `/health/live` and `/health/ready` are outside
`/api/` on purpose: the supervisor polls them, and they must stay reachable
while the API is in a maintenance window.
"""

from django.contrib import admin
from django.urls import include, path, re_path

from apps.api.common import views as common_views

urlpatterns = [
    path("health/live", common_views.health_live, name="health-live"),
    path("health/ready", common_views.health_ready, name="health-ready"),
    path("api/auth/", include("apps.api.accounts.urls")),
    path("api/", include("apps.api.catalog.urls")),
    path("api/", include("apps.api.interactions.urls")),
    path("api/", include("apps.api.comments.urls")),
    path("api/", include("apps.api.recommendations.urls")),
    path("api/management/", include("apps.api.management.urls")),
    path("admin/", admin.site.urls),
    # Catch-all SPA shell: the CSRF cookie is set while serving the document
    # (C-139), and the React router owns every path below `/`.
    path("", common_views.csrf_bootstrap, name="spa"),
    re_path(r"^(?!api/|health/|admin/|static/).*$", common_views.csrf_bootstrap),
]
