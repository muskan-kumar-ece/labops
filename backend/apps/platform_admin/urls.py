"""URL routing for /api/v1/platform/ Control Plane endpoints."""

from __future__ import annotations

from django.urls import path

from apps.platform_admin.views import (
    PlatformAuditLogListView,
    PlatformTenantDetailView,
    PlatformTenantListCreateView,
    PlatformUserResetMFAView,
)

urlpatterns = [
    path("tenants/", PlatformTenantListCreateView.as_view(), name="platform-tenants"),
    path(
        "tenants/<uuid:tenant_id>/",
        PlatformTenantDetailView.as_view(),
        name="platform-tenant-detail",
    ),
    path("audit-logs/", PlatformAuditLogListView.as_view(), name="platform-audit-logs"),
    path(
        "users/<uuid:user_id>/reset-mfa/",
        PlatformUserResetMFAView.as_view(),
        name="platform-user-reset-mfa",
    ),
]
