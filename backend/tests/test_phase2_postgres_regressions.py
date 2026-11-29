"""PostgreSQL 16 + RLS + CSRF HTTP regression suite for Phase-2 security fixes."""

from __future__ import annotations

import uuid

import pytest
from django.core.cache import cache
from django.db import connection, connections
from django.test import TransactionTestCase, override_settings
from rest_framework.test import APIClient

from apps.accounts.auth_crypto import generate_totp_code
from apps.accounts.models import User, UserSession
from apps.audit.models import AuditLog, PlatformAuditLog
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.organizations.models import (
    InstitutionRelationshipType,
    InstitutionType,
    Invitation,
    Membership,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.organizations.org_services import create_invitation
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    Role,
    RolePermission,
)
from apps.platform_admin.services import onboard_tenant
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)

pytestmark = pytest.mark.postgres_rls


def _csrf_headers(client: APIClient) -> dict[str, str]:
    if "csrftoken" not in client.cookies:
        resp = client.get("/api/v1/auth/csrf/")
        assert resp.status_code == 200
    token = client.cookies["csrftoken"].value
    return {"HTTP_X_CSRFTOKEN": token}


class TestPhase2PostgreSQL16Regressions(TransactionTestCase):
    """End-to-end PG 16 + RLS + CSRF HTTP security regressions."""

    databases = ("default", "platform_admin")

    def setUp(self) -> None:
        super().setUp()
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            connections, expected_test_db_name=expected_db
        )
        cache.clear()
        self._cleanup_state: dict[str, list[uuid.UUID]] = {
            "tenant_ids": [],
            "user_ids": [],
        }

    def _fixture_teardown(self) -> None:
        """Delete mutable test rows without violating immutable audit triggers."""
        assert_disposable_postgres_test_environment(check_live_db_name=True)
        cache.clear()
        if not hasattr(self, "_cleanup_state"):
            return
        tenant_ids = list(self._cleanup_state.get("tenant_ids", []))
        user_ids = list(self._cleanup_state.get("user_ids", []))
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

    def _track_tenant(self, tenant_id: uuid.UUID) -> None:
        self._cleanup_state["tenant_ids"].append(tenant_id)

    def _track_user(self, user_id: uuid.UUID) -> None:
        self._cleanup_state["user_ids"].append(user_id)

    def _create_platform_admin(self, run_tag: str) -> tuple[User, str]:
        password = f"PlatAdmin!{run_tag}99"
        user = User.objects.create_platform_admin(
            email=f"platform.{run_tag}@labops.internal",
            password=password,
            full_name="Platform Super Admin",
        )
        self._track_user(user.id)
        return user, password

    def _login_and_enroll_mfa(
        self, client: APIClient, *, email: str, password: str
    ) -> list[str]:
        login_resp = client.post(
            "/api/v1/auth/login/",
            data={"email": email, "password": password},
            format="json",
            **_csrf_headers(client),
        )
        assert login_resp.status_code == 200, login_resp.content
        body = login_resp.json()
        assert body["mfa_enrollment_required"] is True

        enroll_resp = client.post(
            "/api/v1/auth/mfa/enroll/",
            data={},
            format="json",
            **_csrf_headers(client),
        )
        assert enroll_resp.status_code == 200, enroll_resp.content
        secret = enroll_resp.json()["secret"]

        verify_resp = client.post(
            "/api/v1/auth/mfa/verify/",
            data={"code": generate_totp_code(secret)},
            format="json",
            **_csrf_headers(client),
        )
        assert verify_resp.status_code == 200, verify_resp.content
        return list(verify_resp.json()["recovery_codes"])

    @pytest.mark.postgres_rls
    @pytest.mark.django_db(databases=("default", "platform_admin"))
    @override_settings(AUTH_LOGIN_RATE_LIMIT_MAX=50, AUTH_MFA_RATE_LIMIT_MAX=50)
    def test_c01_cross_tenant_switch_invite_accept_and_platform_bypass(self) -> None:
        """P2-PUSH-C01: middleware skips stale tenant on auth & platform routes."""
        run_tag = generate_uuid7().hex[-12:]
        plat_admin, plat_pw = self._create_platform_admin(run_tag)
        owner_email = f"owner.{run_tag}@alpha.edu"
        owner_pw = "VaultedKey!Alpha2026"

        # 1. Onboard Tenant A and Tenant B
        res_a = onboard_tenant(
            actor_user_id=plat_admin.id,
            name=f"Alpha Tech {run_tag}",
            slug=f"alpha-{run_tag}",
            institution_type=InstitutionType.PRIVATE_UNIVERSITY,
            legal_name="Alpha Trust",
            billing_email=f"billing.{run_tag}@alpha.edu",
            owner_email=owner_email,
            owner_full_name="Alice Owner",
            reason="C01 regression tenant A",
            initial_status=TenantStatus.ACTIVE,
        )
        self._track_tenant(res_a.tenant.id)

        res_b = onboard_tenant(
            actor_user_id=plat_admin.id,
            name=f"Beta Labs {run_tag}",
            slug=f"beta-{run_tag}",
            institution_type=InstitutionType.ENGINEERING_COLLEGE,
            legal_name="Beta Trust",
            billing_email=f"billing.{run_tag}@beta.edu",
            owner_email=f"other.{run_tag}@beta.edu",
            owner_full_name="Beta Initial Owner",
            reason="C01 regression tenant B",
            initial_status=TenantStatus.ACTIVE,
        )
        self._track_tenant(res_b.tenant.id)

        # Invite non-MFA staff member into Tenant A, then Tenant B
        staff_email = f"multi.staff.{run_tag}@alpha.edu"
        staff_pw = "MultiWorkspace!2026#"
        with tenant_context(res_a.tenant.id):
            ro_role_a = Role.objects.get(
                tenant_id=res_a.tenant.id, slug="read_only_user"
            )
            _inv_a, tok_a = create_invitation(
                tenant_id=res_a.tenant.id,
                email=staff_email,
                full_name="Multi Staff",
                intended_role_ids=[ro_role_a.id],
                primary_campus_id=res_a.default_campus.id,
                primary_department_id=None,
                invited_by_membership_id=None,
                actor_user_id=plat_admin.id,
            )
        with tenant_context(res_b.tenant.id):
            ro_role_b = Role.objects.get(
                tenant_id=res_b.tenant.id, slug="read_only_user"
            )
            _inv_b, tok_b = create_invitation(
                tenant_id=res_b.tenant.id,
                email=staff_email,
                full_name="Multi Staff",
                intended_role_ids=[ro_role_b.id],
                primary_campus_id=res_b.default_campus.id,
                primary_department_id=None,
                invited_by_membership_id=None,
                actor_user_id=plat_admin.id,
            )

        staff_client = APIClient(enforce_csrf_checks=True)
        accept_a = staff_client.post(
            "/api/v1/auth/invitations/accept/",
            data={"token": tok_a, "full_name": "Multi Staff", "password": staff_pw},
            format="json",
            **_csrf_headers(staff_client),
        )
        assert accept_a.status_code == 200, accept_a.content
        staff_user = User.objects.get(email=staff_email)
        self._track_user(staff_user.id)

        # Logged into Tenant A, accept Tenant B invite without stale Tenant A RLS block
        accept_b = staff_client.post(
            "/api/v1/auth/invitations/accept/",
            data={"token": tok_b},
            format="json",
            **_csrf_headers(staff_client),
        )
        assert accept_b.status_code == 200, accept_b.content
        assert accept_b.json()["active_tenant"]["id"] == str(res_b.tenant.id)

        # Switch back from Tenant B -> Tenant A while authenticated
        switch_a = staff_client.post(
            "/api/v1/auth/switch-tenant/",
            data={"tenant_id": str(res_a.tenant.id)},
            format="json",
            **_csrf_headers(staff_client),
        )
        assert switch_a.status_code == 200, switch_a.content
        assert switch_a.json()["active_tenant"]["id"] == str(res_a.tenant.id)

        prof_a = staff_client.get("/api/v1/organization/profile/")
        assert prof_a.status_code == 200
        assert prof_a.json()["id"] == str(res_a.tenant.id)

        # Grant Platform Admin a Tenant A membership, enroll MFA, call Control Plane
        with tenant_context(res_a.tenant.id):
            admin_role_a = Role.objects.get(
                tenant_id=res_a.tenant.id, slug="institution_admin"
            )
            plat_member_a = Membership.objects.create(
                tenant_id=res_a.tenant.id,
                user=plat_admin,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=res_a.default_campus.id,
                scoped_campus_ids=[str(res_a.default_campus.id)],
            )
            MembershipRole.objects.create(
                tenant_id=res_a.tenant.id,
                membership_id=plat_member_a.id,
                role_id=admin_role_a.id,
            )

        plat_client = APIClient(enforce_csrf_checks=True)
        # Accept owner invite in Tenant A cleanly, then verify plat_admin logs in
        # with Tenant A active workspace and accesses platform control plane.
        recovery = self._login_and_enroll_mfa(
            plat_client, email=plat_admin.email, password=plat_pw
        )
        assert len(recovery) == 10

        tenants_resp = plat_client.get("/api/v1/platform/tenants/")
        assert tenants_resp.status_code == 200, tenants_resp.content
        returned_ids = {t["id"] for t in tenants_resp.json()["results"]}
        assert {str(res_a.tenant.id), str(res_b.tenant.id)} <= returned_ids

        # Unused owner token check to ensure User creation works if accepted
        owner_client = APIClient(enforce_csrf_checks=True)
        owner_accept = owner_client.post(
            "/api/v1/auth/invitations/accept/",
            data={
                "token": res_a.raw_invite_token,
                "full_name": "Alice Owner",
                "password": owner_pw,
            },
            format="json",
            **_csrf_headers(owner_client),
        )
        assert owner_accept.status_code == 200
        owner_user = User.objects.get(email=owner_email)
        self._track_user(owner_user.id)

    @pytest.mark.postgres_rls
    @pytest.mark.django_db(databases=("default", "platform_admin"))
    @override_settings(
        LABOPS_ENVIRONMENT="test",
        LABOPS_STRICT_ENV_VALIDATION=False,
        AUTH_LOGIN_RATE_LIMIT_MAX=50,
        AUTH_MFA_RATE_LIMIT_MAX=50,
    )
    def test_c04_c05_h01_h03_rbac_scope_mfa_reset_and_sql_privileges(self) -> None:
        """PG16 verification of C04, C05, H01, H03, H04 & column-level SQL grants."""
        run_tag = generate_uuid7().hex[-12:]
        plat_admin, plat_pw = self._create_platform_admin(run_tag)
        owner_email = f"owner2.{run_tag}@alpha.edu"
        owner_pw = "VaultedKey!Gamma2026"

        res_a = onboard_tenant(
            actor_user_id=plat_admin.id,
            name=f"Gamma Uni {run_tag}",
            slug=f"gamma-{run_tag}",
            institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
            legal_name="Gamma Trust",
            billing_email=f"billing.{run_tag}@gamma.edu",
            owner_email=owner_email,
            owner_full_name="Gamma Owner",
            reason="C04/C05 PG16 test tenant A",
            initial_status=TenantStatus.ACTIVE,
        )
        self._track_tenant(res_a.tenant.id)

        res_b = onboard_tenant(
            actor_user_id=plat_admin.id,
            name=f"Delta College {run_tag}",
            slug=f"delta-{run_tag}",
            institution_type=InstitutionType.SCIENCE_COLLEGE,
            legal_name="Delta Trust",
            billing_email=f"billing.{run_tag}@delta.edu",
            owner_email=f"owner.{run_tag}@delta.edu",
            owner_full_name="Delta Owner",
            reason="C05 multi-tenant second tenant",
            initial_status=TenantStatus.ACTIVE,
        )
        self._track_tenant(res_b.tenant.id)

        # Owner signs in & enrolls MFA
        owner_client = APIClient(enforce_csrf_checks=True)
        owner_accept = owner_client.post(
            "/api/v1/auth/invitations/accept/",
            data={
                "token": res_a.raw_invite_token,
                "full_name": "Gamma Owner",
                "password": owner_pw,
            },
            format="json",
            **_csrf_headers(owner_client),
        )
        assert owner_accept.status_code == 200
        owner_user = User.objects.get(email=owner_email)
        self._track_user(owner_user.id)

        enroll_owner = owner_client.post(
            "/api/v1/auth/mfa/enroll/",
            data={},
            format="json",
            **_csrf_headers(owner_client),
        )
        assert enroll_owner.status_code == 200
        owner_recovery = owner_client.post(
            "/api/v1/auth/mfa/verify/",
            data={"code": generate_totp_code(enroll_owner.json()["secret"])},
            format="json",
            **_csrf_headers(owner_client),
        )
        assert owner_recovery.status_code == 200
        owner_backup_codes = list(owner_recovery.json()["recovery_codes"])

        # Create Campus B + Dept B + Institution Relationship + Profile PATCH
        campus_b_resp = owner_client.post(
            "/api/v1/organization/campuses/",
            data={"name": "North Campus", "code": f"NORTH{run_tag[:4].upper()}"},
            format="json",
            **_csrf_headers(owner_client),
        )
        assert campus_b_resp.status_code == 201, campus_b_resp.content
        campus_b_id = uuid.UUID(campus_b_resp.json()["id"])

        dept_b_resp = owner_client.post(
            "/api/v1/organization/departments/",
            data={
                "campus_id": str(campus_b_id),
                "name": "Photonics",
                "code": f"PHO{run_tag[:4].upper()}",
            },
            format="json",
            **_csrf_headers(owner_client),
        )
        assert dept_b_resp.status_code == 201, dept_b_resp.content
        dept_b_id = uuid.UUID(dept_b_resp.json()["id"])

        prof_patch = owner_client.patch(
            "/api/v1/organization/profile/",
            data={"address": "Research Drive 42"},
            format="json",
            **_csrf_headers(owner_client),
        )
        assert prof_patch.status_code == 200
        assert prof_patch.json()["address"] == "Research Drive 42"

        rel_resp = owner_client.post(
            "/api/v1/organization/relationships/",
            data={
                "related_institution_name": "National Metrology Institute",
                "relationship_type": InstitutionRelationshipType.AFFILIATED_COLLEGE,
            },
            format="json",
            **_csrf_headers(owner_client),
        )
        assert rel_resp.status_code == 201, rel_resp.content
        assert (
            rel_resp.json()["relationship_type"]
            == InstitutionRelationshipType.AFFILIATED_COLLEGE
        )

        # Custom role lifecycle (create, patch, delete) as Owner
        custom_role_resp = owner_client.post(
            "/api/v1/organization/roles/",
            data={
                "name": "Tenant Inspector",
                "slug": f"tenant_inspector_{run_tag[:6]}",
                "default_scope": ScopeLevel.TENANT,
                "permission_codes": ["labops.assets.view"],
            },
            format="json",
            **_csrf_headers(owner_client),
        )
        assert custom_role_resp.status_code == 201, custom_role_resp.content
        custom_tenant_role_id = custom_role_resp.json()["id"]

        # Create Campus Admin on Main Campus, Inst Admin (non-owner), and Staff B
        with tenant_context(res_a.tenant.id):
            roles_by_slug = {
                r.slug: r for r in Role.objects.filter(tenant_id=res_a.tenant.id)
            }

        campus_admin_email = f"cadmin.{run_tag}@gamma.edu"
        campus_admin_pw = "CampusShield!9021A"
        inv_ca = owner_client.post(
            "/api/v1/organization/invitations/",
            data={
                "email": campus_admin_email,
                "full_name": "Campus Admin A",
                "intended_role_ids": [str(roles_by_slug["campus_admin"].id)],
                "primary_campus_id": str(res_a.default_campus.id),
            },
            format="json",
            **_csrf_headers(owner_client),
        )
        assert inv_ca.status_code == 201, inv_ca.content
        tok_ca = inv_ca.json()["accept_path"].split("token=")[1]

        inst_admin_email = f"iadmin.{run_tag}@gamma.edu"
        inst_admin_pw = "InstAdminKey!8842B"
        inv_ia = owner_client.post(
            "/api/v1/organization/invitations/",
            data={
                "email": inst_admin_email,
                "full_name": "Inst Admin",
                "intended_role_ids": [str(roles_by_slug["institution_admin"].id)],
                "primary_campus_id": str(res_a.default_campus.id),
            },
            format="json",
            **_csrf_headers(owner_client),
        )
        assert inv_ia.status_code == 201, inv_ia.content
        tok_ia = inv_ia.json()["accept_path"].split("token=")[1]

        staff_b_email = f"staffb.{run_tag}@gamma.edu"
        staff_b_pw = "StaffDeltaKey!7319C"
        inv_sb = owner_client.post(
            "/api/v1/organization/invitations/",
            data={
                "email": staff_b_email,
                "full_name": "Staff B",
                "intended_role_ids": [str(roles_by_slug["lab_manager"].id)],
                "primary_campus_id": str(campus_b_id),
            },
            format="json",
            **_csrf_headers(owner_client),
        )
        assert inv_sb.status_code == 201
        tok_sb = inv_sb.json()["accept_path"].split("token=")[1]

        # Accept & enroll MFA for Campus Admin + Inst Admin + Staff B
        ca_client = APIClient(enforce_csrf_checks=True)
        assert (
            ca_client.post(
                "/api/v1/auth/invitations/accept/",
                data={
                    "token": tok_ca,
                    "full_name": "Campus Admin A",
                    "password": campus_admin_pw,
                },
                format="json",
                **_csrf_headers(ca_client),
            ).status_code
            == 200
        )
        ca_user = User.objects.get(email=campus_admin_email)
        self._track_user(ca_user.id)
        ca_enroll = ca_client.post(
            "/api/v1/auth/mfa/enroll/",
            data={},
            format="json",
            **_csrf_headers(ca_client),
        )
        assert (
            ca_client.post(
                "/api/v1/auth/mfa/verify/",
                data={"code": generate_totp_code(ca_enroll.json()["secret"])},
                format="json",
                **_csrf_headers(ca_client),
            ).status_code
            == 200
        )

        # P2-PUSH-C04 checks as Campus Admin
        assert (
            ca_client.post(
                "/api/v1/organization/invitations/",
                data={
                    "email": f"blocked.{run_tag}@gamma.edu",
                    "intended_role_ids": [str(roles_by_slug["institution_admin"].id)],
                    "primary_campus_id": str(res_a.default_campus.id),
                },
                format="json",
                **_csrf_headers(ca_client),
            ).status_code
            == 403
        )
        assert (
            ca_client.patch(
                f"/api/v1/organization/roles/{roles_by_slug['institution_admin'].id}/",
                data={"is_active": False},
                format="json",
                **_csrf_headers(ca_client),
            ).status_code
            == 403
        )
        assert (
            ca_client.patch(
                f"/api/v1/organization/roles/{roles_by_slug['auditor'].id}/",
                data={"name": "Weakened Auditor"},
                format="json",
                **_csrf_headers(ca_client),
            ).status_code
            == 403
        )
        assert (
            ca_client.delete(
                f"/api/v1/organization/roles/{custom_tenant_role_id}/",
                **_csrf_headers(ca_client),
            ).status_code
            == 403
        )
        assert ca_client.get("/api/v1/organization/audit-logs/").status_code == 403
        assert (
            ca_client.patch(
                f"/api/v1/organization/campuses/{res_a.default_campus.id}/",
                data={"is_default": False},
                format="json",
                **_csrf_headers(ca_client),
            ).status_code
            == 403
        )
        assert owner_client.get("/api/v1/organization/audit-logs/").status_code == 200
        assert (
            owner_client.delete(
                f"/api/v1/organization/roles/{custom_tenant_role_id}/",
                **_csrf_headers(owner_client),
            ).status_code
            == 204
        )

        # Accept Inst Admin & Staff B
        ia_client = APIClient(enforce_csrf_checks=True)
        assert (
            ia_client.post(
                "/api/v1/auth/invitations/accept/",
                data={
                    "token": tok_ia,
                    "full_name": "Inst Admin",
                    "password": inst_admin_pw,
                },
                format="json",
                **_csrf_headers(ia_client),
            ).status_code
            == 200
        )
        ia_user = User.objects.get(email=inst_admin_email)
        self._track_user(ia_user.id)
        ia_enroll = ia_client.post(
            "/api/v1/auth/mfa/enroll/",
            data={},
            format="json",
            **_csrf_headers(ia_client),
        )
        assert (
            ia_client.post(
                "/api/v1/auth/mfa/verify/",
                data={"code": generate_totp_code(ia_enroll.json()["secret"])},
                format="json",
                **_csrf_headers(ia_client),
            ).status_code
            == 200
        )

        sb_client = APIClient(enforce_csrf_checks=True)
        assert (
            sb_client.post(
                "/api/v1/auth/invitations/accept/",
                data={
                    "token": tok_sb,
                    "full_name": "Staff B",
                    "password": staff_b_pw,
                },
                format="json",
                **_csrf_headers(sb_client),
            ).status_code
            == 200
        )
        sb_user = User.objects.get(email=staff_b_email)
        self._track_user(sb_user.id)
        sb_enroll = sb_client.post(
            "/api/v1/auth/mfa/enroll/",
            data={},
            format="json",
            **_csrf_headers(sb_client),
        )
        assert sb_enroll.status_code == 200
        assert (
            sb_client.post(
                "/api/v1/auth/mfa/verify/",
                data={"code": generate_totp_code(sb_enroll.json()["secret"])},
                format="json",
                **_csrf_headers(sb_client),
            ).status_code
            == 200
        )
        sb_user.refresh_from_db()
        assert sb_user.mfa_enabled is True

        with tenant_context(res_a.tenant.id):
            staff_b_member = Membership.objects.get(
                tenant_id=res_a.tenant.id, user=sb_user
            )

        # P2-PUSH-H03: Campus Admin (Main) cannot manage Staff B (Campus B) or Dept B
        assert (
            ca_client.patch(
                f"/api/v1/organization/memberships/{staff_b_member.id}/",
                data={"scoped_department_ids": [str(dept_b_id)]},
                format="json",
                **_csrf_headers(ca_client),
            ).status_code
            == 403
        )

        # P2-PUSH-H01 + AUDIT-MED-01: Non-owner institution_admin CAN PUT /overrides/
        # on regular staff, CANNOT modify peer protected admin or strip DENY unheld.
        override_ok = ia_client.put(
            f"/api/v1/organization/memberships/{staff_b_member.id}/overrides/",
            data={
                "overrides": [
                    {
                        "permission_code": "labops.assets.view",
                        "effect": "GRANT",
                        "reason": "H01 regression",
                    }
                ]
            },
            format="json",
            **_csrf_headers(ia_client),
        )
        assert override_ok.status_code == 200, override_ok.content

        with tenant_context(res_a.tenant.id):
            ia_member = Membership.objects.get(tenant_id=res_a.tenant.id, user=ia_user)
            ca_member = Membership.objects.get(tenant_id=res_a.tenant.id, user=ca_user)

        # Peer institution_admin cannot deny permissions on another institution_admin
        inv_ia2 = owner_client.post(
            "/api/v1/organization/invitations/",
            data={
                "email": f"iadmin2.{run_tag}@gamma.edu",
                "full_name": "Inst Admin Two",
                "intended_role_ids": [str(roles_by_slug["institution_admin"].id)],
                "primary_campus_id": str(res_a.default_campus.id),
            },
            format="json",
            **_csrf_headers(owner_client),
        )
        assert inv_ia2.status_code == 201, inv_ia2.content
        inv_ia2_id = inv_ia2.json()["id"]
        # AUDIT-MED-02: campus_admin cannot revoke TENANT protected admin invitation
        assert (
            ca_client.delete(
                f"/api/v1/organization/invitations/{inv_ia2_id}/",
                **_csrf_headers(ca_client),
            ).status_code
            == 403
        )
        assert ca_member.id != ia_member.id

        # Second institution_admin accepts -> ia_client blocked on PUT /overrides/
        ia2_client = APIClient(enforce_csrf_checks=True)
        tok_ia2 = inv_ia2.json()["accept_path"].split("token=")[1]
        assert (
            ia2_client.post(
                "/api/v1/auth/invitations/accept/",
                data={
                    "token": tok_ia2,
                    "full_name": "Inst Admin Two",
                    "password": "SecondAdminKey!4409",
                },
                format="json",
                **_csrf_headers(ia2_client),
            ).status_code
            == 200
        )
        ia2_user = User.objects.get(email=f"iadmin2.{run_tag}@gamma.edu")
        self._track_user(ia2_user.id)
        with tenant_context(res_a.tenant.id):
            ia2_member = Membership.objects.get(
                tenant_id=res_a.tenant.id, user=ia2_user
            )
        assert (
            ia_client.put(
                f"/api/v1/organization/memberships/{ia2_member.id}/overrides/",
                data={
                    "overrides": [
                        {
                            "permission_code": "organization.roles.manage",
                            "effect": "DENY",
                            "reason": "Horizontal admin lockout attempt",
                        }
                    ]
                },
                format="json",
                **_csrf_headers(ia_client),
            ).status_code
            == 403
        )

        # Partial delegated roles admin cannot clear Owner DENY for unheld permission
        role_mgr_custom = owner_client.post(
            "/api/v1/organization/roles/",
            data={
                "name": "Scoped Role Delegate",
                "slug": f"role_delegate_{run_tag[:6]}",
                "default_scope": ScopeLevel.CAMPUS,
                "permission_codes": ["organization.roles.manage"],
            },
            format="json",
            **_csrf_headers(owner_client),
        )
        assert role_mgr_custom.status_code == 201, role_mgr_custom.content
        delegate_role_id = role_mgr_custom.json()["id"]
        delegate_email = f"delegate.{run_tag}@gamma.edu"
        inv_del = owner_client.post(
            "/api/v1/organization/invitations/",
            data={
                "email": delegate_email,
                "full_name": "Delegate Admin",
                "intended_role_ids": [delegate_role_id],
                "primary_campus_id": str(res_a.default_campus.id),
            },
            format="json",
            **_csrf_headers(owner_client),
        )
        assert inv_del.status_code == 201
        del_client = APIClient(enforce_csrf_checks=True)
        assert (
            del_client.post(
                "/api/v1/auth/invitations/accept/",
                data={
                    "token": inv_del.json()["accept_path"].split("token=")[1],
                    "full_name": "Delegate Admin",
                    "password": "DelegateKey!6190D",
                },
                format="json",
                **_csrf_headers(del_client),
            ).status_code
            == 200
        )
        del_user = User.objects.get(email=delegate_email)
        self._track_user(del_user.id)

        # Target member in Main Campus gets lab_manager + DENY(labops.assets.delete)
        victim_email = f"victim.{run_tag}@gamma.edu"
        inv_vic = owner_client.post(
            "/api/v1/organization/invitations/",
            data={
                "email": victim_email,
                "full_name": "Campus Victim",
                "intended_role_ids": [str(roles_by_slug["lab_manager"].id)],
                "primary_campus_id": str(res_a.default_campus.id),
            },
            format="json",
            **_csrf_headers(owner_client),
        )
        assert inv_vic.status_code == 201
        vic_client = APIClient(enforce_csrf_checks=True)
        assert (
            vic_client.post(
                "/api/v1/auth/invitations/accept/",
                data={
                    "token": inv_vic.json()["accept_path"].split("token=")[1],
                    "full_name": "Campus Victim",
                    "password": "VictimScopeKey!4401E",
                },
                format="json",
                **_csrf_headers(vic_client),
            ).status_code
            == 200
        )
        vic_user = User.objects.get(email=victim_email)
        self._track_user(vic_user.id)
        with tenant_context(res_a.tenant.id):
            vic_member = Membership.objects.get(
                tenant_id=res_a.tenant.id, user=vic_user
            )
        assert (
            owner_client.put(
                f"/api/v1/organization/memberships/{vic_member.id}/overrides/",
                data={
                    "overrides": [
                        {
                            "permission_code": "labops.assets.delete",
                            "effect": "DENY",
                            "reason": "Owner safety block",
                        }
                    ]
                },
                format="json",
                **_csrf_headers(owner_client),
            ).status_code
            == 200
        )
        assert (
            del_client.put(
                f"/api/v1/organization/memberships/{vic_member.id}/overrides/",
                data={"overrides": []},
                format="json",
                **_csrf_headers(del_client),
            ).status_code
            == 403
        )

        # AUDIT-MED-03: Peer campus_admin cannot reset peer campus_admin MFA;
        # Tenant-level institution_admin CAN reset peer campus_admin MFA.
        ca2_email = f"cadmin2.{run_tag}@gamma.edu"
        inv_ca2 = owner_client.post(
            "/api/v1/organization/invitations/",
            data={
                "email": ca2_email,
                "full_name": "Campus Admin Two",
                "intended_role_ids": [str(roles_by_slug["campus_admin"].id)],
                "primary_campus_id": str(res_a.default_campus.id),
            },
            format="json",
            **_csrf_headers(owner_client),
        )
        assert inv_ca2.status_code == 201
        ca2_client = APIClient(enforce_csrf_checks=True)
        assert (
            ca2_client.post(
                "/api/v1/auth/invitations/accept/",
                data={
                    "token": inv_ca2.json()["accept_path"].split("token=")[1],
                    "full_name": "Campus Admin Two",
                    "password": "CampusPeerKey!3387F",
                },
                format="json",
                **_csrf_headers(ca2_client),
            ).status_code
            == 200
        )
        ca2_user = User.objects.get(email=ca2_email)
        self._track_user(ca2_user.id)
        ca2_enroll = ca2_client.post(
            "/api/v1/auth/mfa/enroll/",
            data={},
            format="json",
            **_csrf_headers(ca2_client),
        )
        assert (
            ca2_client.post(
                "/api/v1/auth/mfa/verify/",
                data={"code": generate_totp_code(ca2_enroll.json()["secret"])},
                format="json",
                **_csrf_headers(ca2_client),
            ).status_code
            == 200
        )
        with tenant_context(res_a.tenant.id):
            ca2_member = Membership.objects.get(
                tenant_id=res_a.tenant.id, user=ca2_user
            )
        assert (
            ca_client.post(
                f"/api/v1/organization/memberships/{ca2_member.id}/reset-mfa/",
                data={},
                format="json",
                **_csrf_headers(ca_client),
            ).status_code
            == 403
        )
        assert (
            ia_client.post(
                f"/api/v1/organization/memberships/{ca2_member.id}/reset-mfa/",
                data={},
                format="json",
                **_csrf_headers(ia_client),
            ).status_code
            == 200
        )

        # AUDIT-LOW-01: campus_admin cannot assign external-campus dept head
        assert (
            ca_client.post(
                "/api/v1/organization/departments/",
                data={
                    "campus_id": str(res_a.default_campus.id),
                    "name": "Cross Campus Head Test",
                    "code": f"XHD{run_tag[:4].upper()}",
                    "head_membership_id": str(staff_b_member.id),
                },
                format="json",
                **_csrf_headers(ca_client),
            ).status_code
            == 403
        )

        # P2-PUSH-C05: Add Staff B to Tenant B -> reset from Tenant A blocked (403)
        with tenant_context(res_b.tenant.id):
            ro_b = Role.objects.get(tenant_id=res_b.tenant.id, slug="read_only_user")
            mb_b = Membership.objects.create(
                tenant_id=res_b.tenant.id,
                user=sb_user,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=res_b.default_campus.id,
                scoped_campus_ids=[str(res_b.default_campus.id)],
            )
            MembershipRole.objects.create(
                tenant_id=res_b.tenant.id, membership_id=mb_b.id, role_id=ro_b.id
            )
        assert (
            owner_client.post(
                f"/api/v1/organization/memberships/{staff_b_member.id}/reset-mfa/",
                data={},
                format="json",
                **_csrf_headers(owner_client),
            ).status_code
            == 403
        )

        # Platform Admin resets Staff B's MFA & revokes sessions (accounts/0003 check)
        plat_client = APIClient(enforce_csrf_checks=True)
        self._login_and_enroll_mfa(
            plat_client, email=plat_admin.email, password=plat_pw
        )
        plat_reset = plat_client.post(
            f"/api/v1/platform/users/{sb_user.id}/reset-mfa/",
            data={"reason": "Verified emergency lockout recovery"},
            format="json",
            **_csrf_headers(plat_client),
        )
        assert plat_reset.status_code == 200, plat_reset.content
        sb_user.refresh_from_db()
        assert sb_user.mfa_enabled is False
        assert (
            UserSession.objects.filter(
                user_id=sb_user.id, revoked_at__isnull=True
            ).count()
            == 0
        )
        with platform_admin_db_context():
            assert PlatformAuditLog.objects.filter(
                action="platform.user.mfa_reset",
                actor_user_id=plat_admin.id,
            ).exists()
        with tenant_context(res_a.tenant.id):
            assert AuditLog.objects.filter(tenant_id=res_a.tenant.id).exists()

        # Verify column-level UPDATE SQL privilege in live PG 16
        with connection.cursor() as cur:
            cur.execute(
                "SELECT has_column_privilege("
                "'labops_platform_admin', 'users', 'mfa_enabled', 'UPDATE'), "
                "has_column_privilege("
                "'labops_platform_admin', 'users', 'password_hash', 'UPDATE');"
            )
            can_mfa, can_pw = cur.fetchone()
            assert can_mfa is True
            assert can_pw is False

        # Recovery-code login & single-use replay rejection + /sessions/ + /logout-all/
        owner_client_2 = APIClient(enforce_csrf_checks=True)
        relogin = owner_client_2.post(
            "/api/v1/auth/login/",
            data={"email": owner_email, "password": owner_pw},
            format="json",
            **_csrf_headers(owner_client_2),
        )
        assert relogin.status_code == 200
        challenge_tok = relogin.json()["challenge_token"]
        verify_backup = owner_client_2.post(
            "/api/v1/auth/mfa/verify/",
            data={
                "challenge_token": challenge_tok,
                "recovery_code": owner_backup_codes[0],
            },
            format="json",
            **_csrf_headers(owner_client_2),
        )
        assert verify_backup.status_code == 200, verify_backup.content

        sessions_resp = owner_client_2.get("/api/v1/auth/sessions/")
        assert sessions_resp.status_code == 200
        assert len(sessions_resp.json()["results"]) >= 1

        # Logout all & verify stale session rejected
        assert (
            owner_client_2.post(
                "/api/v1/auth/logout-all/",
                data={},
                format="json",
                **_csrf_headers(owner_client_2),
            ).status_code
            == 200
        )
        assert owner_client_2.get("/api/v1/auth/me/").status_code == 401

        # Replay of consumed recovery code fails 401
        relogin_2 = owner_client_2.post(
            "/api/v1/auth/login/",
            data={"email": owner_email, "password": owner_pw},
            format="json",
            **_csrf_headers(owner_client_2),
        )
        replay_resp = owner_client_2.post(
            "/api/v1/auth/mfa/verify/",
            data={
                "challenge_token": relogin_2.json()["challenge_token"],
                "recovery_code": owner_backup_codes[0],
            },
            format="json",
            **_csrf_headers(owner_client_2),
        )
        assert replay_resp.status_code == 401

    @pytest.mark.postgres_rls
    @pytest.mark.django_db(databases=("default", "platform_admin"))
    @override_settings(AUTH_LOGIN_RATE_LIMIT_MAX=3)
    def test_h04_real_cache_login_rate_limit_enforced(self) -> None:
        """P2-PUSH-H04: repeated failed logins trigger HTTP 429 against real cache."""
        run_tag = generate_uuid7().hex[-12:]
        client = APIClient(enforce_csrf_checks=True)
        statuses = []
        for _ in range(4):
            resp = client.post(
                "/api/v1/auth/login/",
                data={
                    "email": f"ratelimit.{run_tag}@gamma.edu",
                    "password": "WrongPassword123!",
                },
                format="json",
                **_csrf_headers(client),
            )
            statuses.append(resp.status_code)
        assert statuses[-1] == 429
