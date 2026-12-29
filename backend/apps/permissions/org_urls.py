"""URL routing for /api/v1/organization/ institution & RBAC management."""

from __future__ import annotations

from django.urls import path

from apps.permissions.org_views import (
    CampusDetailView,
    CampusListCreateView,
    DepartmentDetailView,
    DepartmentListCreateView,
    InstitutionRelationshipDetailView,
    InstitutionRelationshipListCreateView,
    InvitationListCreateView,
    InvitationRevokeView,
    MembershipDetailView,
    MembershipListView,
    MembershipOverridesView,
    MembershipResetMFAView,
    OrganizationProfileView,
    PermissionCatalogView,
    RoleDetailView,
    RoleListCreateView,
    TenantAuditLogListView,
)

urlpatterns = [
    path("profile/", OrganizationProfileView.as_view(), name="org-profile"),
    path("campuses/", CampusListCreateView.as_view(), name="org-campuses"),
    path(
        "campuses/<uuid:campus_id>/",
        CampusDetailView.as_view(),
        name="org-campus-detail",
    ),
    path("departments/", DepartmentListCreateView.as_view(), name="org-departments"),
    path(
        "departments/<uuid:department_id>/",
        DepartmentDetailView.as_view(),
        name="org-department-detail",
    ),
    path("invitations/", InvitationListCreateView.as_view(), name="org-invitations"),
    path(
        "invitations/<uuid:invitation_id>/",
        InvitationRevokeView.as_view(),
        name="org-invitation-revoke",
    ),
    path("permissions/", PermissionCatalogView.as_view(), name="org-permissions"),
    path("roles/", RoleListCreateView.as_view(), name="org-roles"),
    path("roles/<uuid:role_id>/", RoleDetailView.as_view(), name="org-role-detail"),
    path("memberships/", MembershipListView.as_view(), name="org-memberships"),
    path(
        "memberships/<uuid:membership_id>/",
        MembershipDetailView.as_view(),
        name="org-membership-detail",
    ),
    path(
        "memberships/<uuid:membership_id>/overrides/",
        MembershipOverridesView.as_view(),
        name="org-membership-overrides",
    ),
    path(
        "memberships/<uuid:membership_id>/reset-mfa/",
        MembershipResetMFAView.as_view(),
        name="org-membership-reset-mfa",
    ),
    path(
        "relationships/",
        InstitutionRelationshipListCreateView.as_view(),
        name="org-relationships",
    ),
    path(
        "relationships/<uuid:relationship_id>/",
        InstitutionRelationshipDetailView.as_view(),
        name="org-relationship-detail",
    ),
    path("audit-logs/", TenantAuditLogListView.as_view(), name="org-audit-logs"),
]
