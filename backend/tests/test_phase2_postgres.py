"""Real PostgreSQL 16 HTTP end-to-end tests for Phase-2 Auth, RBAC & Control Plane."""

from __future__ import annotations

from typing import Any

import pytest
from django.core import mail
from django.db import connections
from django.test import TransactionTestCase
from rest_framework.test import APIClient

from apps.accounts.auth_crypto import generate_totp_code
from apps.accounts.models import User, UserSession
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.organizations.models import (
    Invitation,
    Tenant,
    TenantStatus,
)
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    Role,
    RolePermission,
)
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)


class TestPhase2PostgresEndToEnd(TransactionTestCase):
    """End-to-end PG16 RLS, Auth, MFA, RBAC, and Control Plane verification."""

    databases = ("default", "platform_admin")

    def _fixture_teardown(self) -> None:
        from django.core.cache import cache

        from apps.accounts.models import UserSession

        assert_disposable_postgres_test_environment(check_live_db_name=True)
        cache.clear()
        if not hasattr(self, "_cleanup_state"):
            return
        state = self._cleanup_state
        tenant_ids = list(state.get("tenant_ids", []))
        user_ids = list(state.get("user_ids", []))
        for tid in tenant_ids:
            with tenant_context(tid):
                MembershipPermission.objects.filter(tenant_id=tid).delete()
                MembershipRole.objects.filter(tenant_id=tid).delete()
                RolePermission.objects.filter(tenant_id=tid).delete()
                Invitation.objects.filter(tenant_id=tid).delete()
                Role.objects.filter(tenant_id=tid).delete()
        if tenant_ids:
            with platform_admin_db_context():
                Tenant.objects.filter(id__in=tenant_ids).update(
                    status=TenantStatus.TERMINATED
                )
            UserSession.objects.filter(active_tenant_id__in=tenant_ids).delete()
        if user_ids:
            UserSession.objects.filter(user_id__in=user_ids).delete()

    @pytest.mark.postgres_rls
    @pytest.mark.django_db(databases=("default", "platform_admin"))
    def test_phase2_platform_auth_mfa_rbac_and_cross_tenant_isolation(self) -> None:
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            connections, expected_test_db_name=expected_db
        )
        self._cleanup_state: dict[str, Any] = {"tenant_ids": []}
        run_tag = generate_uuid7().hex[-12:]

        # 1. Create Platform Super Admin without MFA yet
        admin_email = f"super-{run_tag}@labops.internal"
        admin_pass = "SuperAdminPass!2026"
        User.objects.create_platform_admin(
            admin_email, admin_pass, full_name="Platform Super Admin"
        )

        admin_client = APIClient()
        login_resp = admin_client.post(
            "/api/v1/auth/login/",
            {"email": admin_email, "password": admin_pass},
            format="json",
        )
        assert login_resp.status_code == 200
        assert login_resp.json()["mfa_enrollment_required"] is True

        # Cannot access platform APIs before MFA enrollment & verification
        blocked_resp = admin_client.get("/api/v1/platform/tenants/")
        assert blocked_resp.status_code == 403
        assert blocked_resp.json()["error"]["code"] == "MFA_ENROLLMENT_REQUIRED"

        # Complete MFA enroll & verify with RFC 6238 code
        enroll_resp = admin_client.post("/api/v1/auth/mfa/enroll/", {}, format="json")
        assert enroll_resp.status_code == 200
        admin_secret = enroll_resp.json()["secret"]
        verify_resp = admin_client.post(
            "/api/v1/auth/mfa/verify/",
            {"code": generate_totp_code(admin_secret)},
            format="json",
        )
        assert verify_resp.status_code == 200
        assert verify_resp.json()["mfa_verified"] is True
        assert len(verify_resp.json()["recovery_codes"]) == 10

        # 2. Onboard Tenant A & Tenant B via Isolated Platform Control Plane
        owner_a_email = f"owner-a-{run_tag}@iit-alpha.edu.in"
        owner_b_email = f"owner-b-{run_tag}@nit-beta.edu.in"
        onb_a = admin_client.post(
            "/api/v1/platform/tenants/",
            {
                "name": f"IIT Alpha {run_tag}",
                "slug": f"iit-alpha-{run_tag}",
                "institution_type": "ENGINEERING_COLLEGE",
                "legal_name": "IIT Alpha Trust",
                "billing_email": owner_a_email,
                "owner_email": owner_a_email,
                "owner_full_name": "Alpha Owner",
                "reason": "Phase 2 PG16 Onboarding Test A",
            },
            format="json",
        )
        assert onb_a.status_code == 201
        tenant_a_id = onb_a.json()["tenant"]["id"]
        self._cleanup_state["tenant_ids"].append(tenant_a_id)
        assert onb_a.json()["default_campus"]["code"] == "MAIN"
        assert onb_a.json()["seeded_roles_count"] == 16
        invite_a_token = onb_a.json()["owner_invitation"]["accept_path"].split(
            "token="
        )[1]

        # Duplicate slug blocked with 409
        dup_resp = admin_client.post(
            "/api/v1/platform/tenants/",
            {
                "name": "Duplicate Org",
                "slug": f"iit-alpha-{run_tag}",
                "institution_type": "ENGINEERING_COLLEGE",
                "legal_name": "Dup Trust",
                "billing_email": "d@dup.edu.in",
                "owner_email": "o@dup.edu.in",
                "owner_full_name": "Dup Owner",
                "reason": "Duplicate test",
            },
            format="json",
        )
        assert dup_resp.status_code == 409
        assert dup_resp.json()["error"]["code"] == "DUPLICATE_RESOURCE"

        onb_b = admin_client.post(
            "/api/v1/platform/tenants/",
            {
                "name": f"NIT Beta {run_tag}",
                "slug": f"nit-beta-{run_tag}",
                "institution_type": "SCIENCE_COLLEGE",
                "legal_name": "NIT Beta Society",
                "billing_email": owner_b_email,
                "owner_email": owner_b_email,
                "owner_full_name": "Beta Owner",
                "reason": "Phase 2 PG16 Onboarding Test B",
            },
            format="json",
        )
        assert onb_b.status_code == 201
        tenant_b_id = onb_b.json()["tenant"]["id"]
        self._cleanup_state["tenant_ids"].append(tenant_b_id)
        tenant_b_campus_id = onb_b.json()["default_campus"]["id"]

        # Verify PlatformAuditLog query works
        plat_logs = admin_client.get("/api/v1/platform/audit-logs/")
        assert plat_logs.status_code == 200
        assert plat_logs.json()["count"] >= 2

        # 3. Owner A verifies & accepts invite -> mandatory MFA gate -> verifies
        owner_client = APIClient()
        v_resp = owner_client.post(
            "/api/v1/auth/invitations/verify/",
            {"token": invite_a_token},
            format="json",
        )
        assert v_resp.status_code == 200
        assert v_resp.json()["email"] == owner_a_email

        acc_resp = owner_client.post(
            "/api/v1/auth/invitations/accept/",
            {"token": invite_a_token, "password": "OwnerStrongPass!2026"},
            format="json",
        )
        assert acc_resp.status_code == 200
        assert acc_resp.json()["mfa_enrollment_required"] is True

        # Blocked on org endpoints until MFA enrolled
        pre_mfa_org = owner_client.get("/api/v1/organization/campuses/")
        assert pre_mfa_org.status_code == 403
        assert pre_mfa_org.json()["error"]["code"] == "MFA_ENROLLMENT_REQUIRED"

        owner_enroll = owner_client.post("/api/v1/auth/mfa/enroll/", {}, format="json")
        assert owner_enroll.status_code == 200
        owner_verify = owner_client.post(
            "/api/v1/auth/mfa/verify/",
            {"code": generate_totp_code(owner_enroll.json()["secret"])},
            format="json",
        )
        assert owner_verify.status_code == 200
        assert owner_verify.json()["mfa_verified"] is True

        # 4. Owner A creates campus/dept/role and verifies 404 cross-tenant isolation
        c_resp = owner_client.post(
            "/api/v1/organization/campuses/",
            {"name": "North Campus", "code": "NORTH", "address": "Sector 5"},
            format="json",
        )
        assert c_resp.status_code == 201
        north_campus_id = c_resp.json()["id"]

        d_resp = owner_client.post(
            "/api/v1/organization/departments/",
            {"campus_id": north_campus_id, "name": "Computer Science", "code": "CSE"},
            format="json",
        )
        assert d_resp.status_code == 201

        # Cross-tenant access to Tenant B returns 404 (RLS non-disclosure)
        cross_resp = owner_client.get(
            f"/api/v1/organization/campuses/{tenant_b_campus_id}/"
        )
        assert cross_resp.status_code == 404

        # Malformed UUID query param returns canonical 400 VALIDATION_ERROR
        bad_q = owner_client.get("/api/v1/organization/departments/?campus_id=bad-uuid")
        assert bad_q.status_code == 400
        assert bad_q.json()["error"]["code"] == "VALIDATION_ERROR"

        # Cannot assign platform.* permissions to tenant roles
        bad_role = owner_client.post(
            "/api/v1/organization/roles/",
            {
                "name": "Evil Role",
                "slug": "evil_role",
                "default_scope": "TENANT",
                "permission_codes": ["platform.tenants.manage"],
            },
            format="json",
        )
        assert bad_role.status_code == 403

        # Owner cannot remove sole institution_owner role
        members_resp = owner_client.get("/api/v1/organization/memberships/")
        assert members_resp.status_code == 200
        owner_member_id = members_resp.json()["results"][0]["id"]
        roles_resp = owner_client.get("/api/v1/organization/roles/")
        roles_by_slug = {r["slug"]: r for r in roles_resp.json()["results"]}
        faculty_role_id = roles_by_slug["faculty_member"]["id"]

        sole_owner_err = owner_client.patch(
            f"/api/v1/organization/memberships/{owner_member_id}/",
            {"role_ids": [faculty_role_id]},
            format="json",
        )
        assert sole_owner_err.status_code == 409

        # Campus-scoped user cannot read or mutate campuses outside own scope
        main_campus_id = onb_a.json()["default_campus"]["id"]
        campus_mgr_role_id = roles_by_slug["campus_admin"]["id"]
        cm_email = f"campus-mgr-{run_tag}@shared.edu.in"
        cm_inv = owner_client.post(
            "/api/v1/organization/invitations/",
            {
                "email": cm_email,
                "full_name": "Campus Admin North",
                "intended_role_ids": [campus_mgr_role_id],
                "primary_campus_id": north_campus_id,
            },
            format="json",
        )
        assert cm_inv.status_code == 201
        cm_token = cm_inv.json()["accept_path"].split("token=")[1]
        cm_client = APIClient()
        cm_acc = cm_client.post(
            "/api/v1/auth/invitations/accept/",
            {"token": cm_token, "password": "CampusStrongPass!2026"},
            format="json",
        )
        assert cm_acc.status_code == 200
        cm_member_id = cm_acc.json()["membership"]["id"]
        # Enforce CAMPUS ceiling & verify external campus + self-escalation return 403
        owner_client.patch(
            f"/api/v1/organization/memberships/{cm_member_id}/",
            {"scope_level": "CAMPUS", "scoped_campus_ids": [north_campus_id]},
            format="json",
        )
        assert (
            cm_client.get(
                f"/api/v1/organization/campuses/{main_campus_id}/"
            ).status_code
            == 403
        )
        assert (
            cm_client.patch(
                f"/api/v1/organization/memberships/{cm_member_id}/",
                {"scope_level": "TENANT"},
                format="json",
            ).status_code
            == 403
        )

        # 5. Invite Faculty Member -> verify RBAC DENY + Refresh Reuse + Switcher
        fac_email = f"faculty-{run_tag}@shared.edu.in"
        inv_fac_a = owner_client.post(
            "/api/v1/organization/invitations/",
            {
                "email": fac_email,
                "full_name": "Dr Faculty",
                "intended_role_ids": [faculty_role_id],
                "primary_campus_id": north_campus_id,
            },
            format="json",
        )
        assert inv_fac_a.status_code == 201
        fac_token_a = inv_fac_a.json()["accept_path"].split("token=")[1]

        # Student portal role cannot be invited via staff endpoint
        with tenant_context(tenant_a_id):
            portal_role_id = Role.objects.get(
                tenant_id=tenant_a_id, slug="student_portal_user"
            ).id
        bad_inv = owner_client.post(
            "/api/v1/organization/invitations/",
            {
                "email": f"student-{run_tag}@shared.edu.in",
                "intended_role_ids": [str(portal_role_id)],
            },
            format="json",
        )
        assert bad_inv.status_code == 400

        fac_client = APIClient()
        fac_acc_a = fac_client.post(
            "/api/v1/auth/invitations/accept/",
            {"token": fac_token_a, "password": "FacultyStrongPass!2026"},
            format="json",
        )
        assert fac_acc_a.status_code == 200
        assert fac_acc_a.json()["mfa_required"] is False
        fac_member_a_id = fac_acc_a.json()["membership"]["id"]

        # Faculty cannot create campus -> 403 PERMISSION_DENIED
        fac_create_campus = fac_client.post(
            "/api/v1/organization/campuses/",
            {"name": "Illegal Campus", "code": "ILL"},
            format="json",
        )
        assert fac_create_campus.status_code == 403

        # Refresh token rotation + reuse theft detection
        old_refresh = fac_client.cookies["labops_refresh"].value
        rot_resp = fac_client.post("/api/v1/auth/refresh/", {}, format="json")
        assert rot_resp.status_code == 200
        new_refresh = fac_client.cookies["labops_refresh"].value
        assert new_refresh != old_refresh

        # Replaying rotated old refresh token revokes the entire token family!
        thief_client = APIClient()
        thief_client.cookies["labops_refresh"] = old_refresh
        reuse_resp = thief_client.post("/api/v1/auth/refresh/", {}, format="json")
        assert reuse_resp.status_code == 401
        assert reuse_resp.json()["error"]["code"] == "REFRESH_TOKEN_REUSE_DETECTED"

        # Victim's active family is now revoked too
        victim_retry = fac_client.post("/api/v1/auth/refresh/", {}, format="json")
        assert victim_retry.status_code == 401

        # Re-login Faculty & test DENY override propagation + tenant audit logs
        fac_login = fac_client.post(
            "/api/v1/auth/login/",
            {"email": fac_email, "password": "FacultyStrongPass!2026"},
            format="json",
        )
        assert fac_login.status_code == 200
        assert "researchops.projects.view" in fac_login.json()["permissions"]

        ov_resp = owner_client.put(
            f"/api/v1/organization/memberships/{fac_member_a_id}/overrides/",
            {
                "overrides": [
                    {
                        "permission_code": "researchops.projects.view",
                        "effect": "DENY",
                        "reason": "Temporarily restricted",
                    }
                ]
            },
            format="json",
        )
        assert ov_resp.status_code == 200
        fac_me = fac_client.get("/api/v1/auth/me/")
        assert fac_me.status_code == 200
        assert "researchops.projects.view" not in fac_me.json()["permissions"]

        # 6. Platform admin suspends Tenant A -> Owner A sessions immediately revoked
        susp_resp = admin_client.patch(
            f"/api/v1/platform/tenants/{tenant_a_id}/",
            {"status": "SUSPENDED", "reason": "Compliance review suspension"},
            format="json",
        )
        assert susp_resp.status_code == 200
        assert (
            UserSession.objects.filter(
                active_tenant_id=tenant_a_id, revoked_at__isnull=True
            ).count()
            == 0
        )
        owner_after_susp = owner_client.get("/api/v1/organization/campuses/")
        assert owner_after_susp.status_code == 401

        # 7. Platform admin MFA reset clears MFA fields via column grant
        owner_user = User.objects.get(email__iexact=owner_a_email)
        assert owner_user.mfa_enabled is True
        reset_resp = admin_client.post(
            f"/api/v1/platform/users/{owner_user.id}/reset-mfa/",
            {
                "reason": "Owner lost authenticator phone",
                "target_tenant_id": tenant_a_id,
            },
            format="json",
        )
        assert reset_resp.status_code == 200
        owner_user.refresh_from_db()
        assert owner_user.mfa_enabled is False
        assert owner_user.mfa_secret_encrypted is None

        # 8. Multi-tenant switcher (NIT Beta) + audit logs + password reset
        invite_b_token = onb_b.json()["owner_invitation"]["accept_path"].split(
            "token="
        )[1]
        owner_b_client = APIClient()
        owner_b_acc = owner_b_client.post(
            "/api/v1/auth/invitations/accept/",
            {"token": invite_b_token, "password": "OwnerBetaPass!2026"},
            format="json",
        )
        assert owner_b_acc.status_code == 200
        owner_b_enr = owner_b_client.post("/api/v1/auth/mfa/enroll/", {}, format="json")
        owner_b_client.post(
            "/api/v1/auth/mfa/verify/",
            {"code": generate_totp_code(owner_b_enr.json()["secret"])},
            format="json",
        )
        perms_list = owner_b_client.get("/api/v1/organization/permissions/")
        assert perms_list.status_code == 200
        assert all(
            not p["code"].startswith("platform.") for p in perms_list.json()["results"]
        )
        audit_list = owner_b_client.get("/api/v1/organization/audit-logs/")
        assert audit_list.status_code == 200
        assert audit_list.json()["count"] >= 1
        b_roles = {
            r["slug"]: r["id"]
            for r in owner_b_client.get("/api/v1/organization/roles/").json()["results"]
        }
        inv_fac_b = owner_b_client.post(
            "/api/v1/organization/invitations/",
            {
                "email": fac_email,
                "full_name": "Dr Faculty",
                "intended_role_ids": [b_roles["faculty_member"]],
            },
            format="json",
        )
        assert inv_fac_b.status_code == 201
        fac_token_b = inv_fac_b.json()["accept_path"].split("token=")[1]
        # Session was revoked when Tenant A became SUSPENDED; unauthenticated invite
        # accept for an existing user requires confirming existing password (400).
        assert (
            fac_client.post(
                "/api/v1/auth/invitations/accept/",
                {"token": fac_token_b},
                format="json",
            ).status_code
            == 400
        )
        assert (
            fac_client.post(
                "/api/v1/auth/invitations/accept/",
                {"token": fac_token_b, "password": "FacultyStrongPass!2026"},
                format="json",
            ).status_code
            == 200
        )
        memberships_resp = fac_client.get("/api/v1/auth/memberships/")
        assert len(memberships_resp.json()["results"]) >= 1
        switched = fac_client.post(
            "/api/v1/auth/switch-tenant/",
            {"tenant_id": tenant_b_id},
            format="json",
        )
        assert switched.status_code == 200
        assert switched.json()["active_tenant"]["id"] == tenant_b_id

        # Password reset revokes active sessions cleanly
        mail.outbox.clear()
        pw_req = fac_client.post(
            "/api/v1/auth/password-reset/request/",
            {"email": fac_email},
            format="json",
        )
        assert pw_req.status_code == 200
        assert len(mail.outbox) == 1
        reset_tok = mail.outbox[0].body.split("token=")[1].strip()
        pw_conf = fac_client.post(
            "/api/v1/auth/password-reset/confirm/",
            {"token": reset_tok, "new_password": "FacultyRotatedPass!2026"},
            format="json",
        )
        assert pw_conf.status_code == 200
        assert fac_client.get("/api/v1/auth/me/").status_code == 401
