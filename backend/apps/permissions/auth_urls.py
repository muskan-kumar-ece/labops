"""URL routing for /api/v1/auth/ authentication, MFA, sessions & invitations."""

from __future__ import annotations

from django.urls import path

from apps.permissions.auth_views import (
    AuthCSRFView,
    AuthMembershipsView,
    AuthMeView,
    InvitationAcceptView,
    InvitationVerifyView,
    LoginView,
    LogoutAllView,
    LogoutView,
    MFAEnrollView,
    MFAVerifyView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    RefreshTokenView,
    SessionListView,
    SessionRevokeView,
    SwitchTenantView,
)

urlpatterns = [
    path("csrf/", AuthCSRFView.as_view(), name="auth-csrf"),
    path("login/", LoginView.as_view(), name="auth-login"),
    path("mfa/enroll/", MFAEnrollView.as_view(), name="auth-mfa-enroll"),
    path("mfa/verify/", MFAVerifyView.as_view(), name="auth-mfa-verify"),
    path("refresh/", RefreshTokenView.as_view(), name="auth-refresh"),
    path("logout/", LogoutView.as_view(), name="auth-logout"),
    path("logout-all/", LogoutAllView.as_view(), name="auth-logout-all"),
    path("me/", AuthMeView.as_view(), name="auth-me"),
    path("memberships/", AuthMembershipsView.as_view(), name="auth-memberships"),
    path("switch-tenant/", SwitchTenantView.as_view(), name="auth-switch-tenant"),
    path(
        "invitations/verify/", InvitationVerifyView.as_view(), name="auth-invite-verify"
    ),
    path(
        "invitations/accept/", InvitationAcceptView.as_view(), name="auth-invite-accept"
    ),
    path(
        "password-reset/request/",
        PasswordResetRequestView.as_view(),
        name="auth-password-reset-request",
    ),
    path(
        "password-reset/confirm/",
        PasswordResetConfirmView.as_view(),
        name="auth-password-reset-confirm",
    ),
    path("sessions/", SessionListView.as_view(), name="auth-sessions"),
    path(
        "sessions/<uuid:session_id>/",
        SessionRevokeView.as_view(),
        name="auth-session-revoke",
    ),
]
