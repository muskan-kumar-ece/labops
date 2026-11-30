"""URL routing for /api/v1/platform/ Control Plane endpoints."""

from __future__ import annotations

from django.urls import path

from apps.platform_admin.views import (
    PlatformAuditLogListView,
    PlatformPaymentVerifyView,
    PlatformPlanDetailView,
    PlatformPlanListCreateView,
    PlatformSupportTicketDetailView,
    PlatformSupportTicketView,
    PlatformTenantDetailView,
    PlatformTenantDocumentDownloadUrlView,
    PlatformTenantInvoiceListCreateView,
    PlatformTenantListCreateView,
    PlatformTenantSubscriptionView,
    PlatformUserResetMFAView,
)

urlpatterns = [
    path("tenants/", PlatformTenantListCreateView.as_view(), name="platform-tenants"),
    path(
        "tenants/<uuid:tenant_id>/",
        PlatformTenantDetailView.as_view(),
        name="platform-tenant-detail",
    ),
    path(
        "tenants/<uuid:tenant_id>/subscription/",
        PlatformTenantSubscriptionView.as_view(),
        name="platform-tenant-subscription",
    ),
    path(
        "tenants/<uuid:tenant_id>/invoices/",
        PlatformTenantInvoiceListCreateView.as_view(),
        name="platform-tenant-invoices",
    ),
    path(
        "tenants/<uuid:tenant_id>/documents/<uuid:file_id>/download-url/",
        PlatformTenantDocumentDownloadUrlView.as_view(),
        name="platform-tenant-document-download-url",
    ),
    path(
        "payments/<uuid:payment_id>/verify/",
        PlatformPaymentVerifyView.as_view(),
        name="platform-payment-verify",
    ),
    path("plans/", PlatformPlanListCreateView.as_view(), name="platform-plans"),
    path(
        "plans/<uuid:plan_id>/",
        PlatformPlanDetailView.as_view(),
        name="platform-plan-detail",
    ),
    path(
        "support-tickets/",
        PlatformSupportTicketView.as_view(),
        name="platform-support-tickets",
    ),
    path(
        "support-tickets/<uuid:ticket_id>/",
        PlatformSupportTicketDetailView.as_view(),
        name="platform-support-ticket-detail",
    ),
    path("audit-logs/", PlatformAuditLogListView.as_view(), name="platform-audit-logs"),
    path(
        "users/<uuid:user_id>/reset-mfa/",
        PlatformUserResetMFAView.as_view(),
        name="platform-user-reset-mfa",
    ),
]
