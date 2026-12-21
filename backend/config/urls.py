"""Root URL configuration for LabOps backend."""

from django.urls import include, path, re_path
from drf_spectacular.views import SpectacularAPIView

from apps.core.health import APINotFoundView, LivenessProbeView, ReadinessProbeView

urlpatterns = [
    path("health/live/", LivenessProbeView.as_view(), name="health-live"),
    path("health/ready/", ReadinessProbeView.as_view(), name="health-ready"),
    path("api/v1/schema/", SpectacularAPIView.as_view(), name="schema-v1"),
    path("api/v1/auth/", include("apps.permissions.auth_urls")),
    path("api/v1/organization/exports/", include("apps.reports.urls")),
    path("api/v1/organization/", include("apps.permissions.org_urls")),
    path("api/v1/documents/", include("apps.documents.urls")),
    path("api/v1/billing/", include("apps.billing.urls")),
    path("api/v1/notifications/", include("apps.notifications.urls")),
    path("api/v1/labops/", include("apps.labops.urls")),
    path("api/v1/researchops/", include("apps.researchops.urls")),
    path("api/v1/industryops/", include("apps.industryops.urls")),
    path("api/v1/integrations/", include("apps.integrations.urls")),
    path("api/v1/platform/", include("apps.platform_admin.urls")),
    re_path(
        r"^api/v1/.*$",
        APINotFoundView.as_view(),
        name="api-v1-not-found",
    ),
]
