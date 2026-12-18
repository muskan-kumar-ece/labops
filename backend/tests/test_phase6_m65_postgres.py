"""Real PostgreSQL 16 integration, RLS, timezone, RBAC & concurrency tests for M6.5."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from django.db import DatabaseError, IntegrityError, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.audit.models import AuditLog
from apps.core.tenancy import tenant_context
from apps.industryops.enums import (
    CompanyStatus,
    ExpertSessionStatus,
    IndustryVisitStatus,
)
from apps.industryops.models import Company, ExpertSession, FacultyIndustryVisit
from apps.organizations.auth import ACCESS_COOKIE_NAME
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionType,
    Membership,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.outbox.models import OutboxEvent
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    Permission,
    PermissionOverrideEffect,
    Role,
    RolePermission,
)
from apps.permissions.role_services import seed_tenant_default_roles
from apps.subscriptions.models import EntitlementKey, Subscription, SubscriptionStatus
from apps.subscriptions.services import (
    invalidate_subscription_cache,
    provision_subscription_for_tenant,
)
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)


def _auth_client_for_member(
    *,
    user: User,
    tenant_id: uuid.UUID,
    membership: Membership,
) -> APIClient:
    with tenant_context(tenant_id):
        tokens = _create_session_for_user(
            user=user,
            tenant_id=tenant_id,
            membership=membership,
            mfa_verified_at=timezone.now(),
            ip_address="127.0.0.1",
            user_agent="pytest-m65-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase6M65PostgresIntegration(TransactionTestCase):
    """Real PG 16 tests for M6.5 RBAC, scope, TZ bounds, backfill & RLS."""

    databases = {"default", "platform_admin"}

    def setUp(self) -> None:
        super().setUp()
        self._cleanup_tenants: list[uuid.UUID] = []
        self._cleanup_users: list[uuid.UUID] = []
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            cast(Mapping[str, Any], connections),
            expected_test_db_name=expected_db,
        )

    def _fixture_teardown(self) -> None:
        assert_disposable_postgres_test_environment(check_live_db_name=True)
        user_ids = getattr(self, "_cleanup_users", [])
        tenant_ids = getattr(self, "_cleanup_tenants", [])
        if user_ids:
            with platform_admin_db_context():
                UserSession.objects.filter(user_id__in=user_ids).delete()
        if tenant_ids:
            with platform_admin_db_context():
                Tenant.objects.filter(id__in=tenant_ids).update(
                    status=TenantStatus.TERMINATED
                )
        for conn in connections.all():
            conn.close()

    def _seed_tenant(
        self, *, suffix: str, tz_name: str = "Asia/Kolkata"
    ) -> dict[str, Any]:
        with platform_admin_db_context():
            tenant = Tenant.objects.create(
                name=f"M65 Inst {suffix}",
                slug=f"m65-{suffix}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name=f"M65 Legal {suffix}",
                billing_email=f"billing-{suffix}@labops.internal",
                timezone=tz_name,
                status=TenantStatus.ACTIVE,
            )
            users = {}
            for tag in (
                "iro",
                "hod",
                "fac1",
                "fac2",
                "campa",
                "aud",
                "own",
                "cmpmgr",
                "denied",
            ):
                u = User.objects.create_user(
                    email=f"{tag}-{suffix}@labops.internal",
                    password="StrongPassword!123",
                    full_name=f"{tag.upper()} {suffix}",
                    status=UserStatus.ACTIVE,
                )
                users[tag] = u
                self._cleanup_users.append(u.id)
        self._cleanup_tenants.append(tenant.id)

        provision_subscription_for_tenant(
            tenant_id=tenant.id,
            initial_status=SubscriptionStatus.ACTIVE,
            limits_override={EntitlementKey.MAX_COMPANIES: 50},
        )

        with tenant_context(tenant.id):
            roles = seed_tenant_default_roles(tenant_id=tenant.id).roles_by_slug
            c_a = Campus.objects.create(
                tenant_id=tenant.id, name="Campus A", code=f"CA{suffix[:4].upper()}"
            )
            c_b = Campus.objects.create(
                tenant_id=tenant.id, name="Campus B", code=f"CB{suffix[:4].upper()}"
            )
            d_a = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=c_a.id,
                name="CSE",
                code=f"CSE{suffix[:3].upper()}",
            )
            d_b = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=c_b.id,
                name="ECE",
                code=f"ECE{suffix[:3].upper()}",
            )

            def _mk_mem(
                tag: str,
                *,
                scope_level: str,
                cid: uuid.UUID | None = None,
                did: uuid.UUID | None = None,
            ) -> Membership:
                return cast(
                    Membership,
                    Membership.objects.create(
                        tenant_id=tenant.id,
                        user=users[tag],
                        employee_code=f"{tag.upper()}-{suffix[:6]}",
                        primary_campus_id=cid,
                        primary_department_id=did,
                        scope_level=scope_level,
                        scoped_campus_ids=[str(cid)] if cid else [],
                        scoped_department_ids=[str(did)] if did else [],
                    ),
                )

            m_iro = _mk_mem("iro", scope_level=ScopeLevel.TENANT)
            m_hod = _mk_mem(
                "hod", scope_level=ScopeLevel.DEPARTMENT, cid=c_a.id, did=d_a.id
            )
            m_fac1 = _mk_mem(
                "fac1", scope_level=ScopeLevel.DEPARTMENT, cid=c_a.id, did=d_a.id
            )
            m_fac2 = _mk_mem(
                "fac2", scope_level=ScopeLevel.DEPARTMENT, cid=c_a.id, did=d_a.id
            )
            m_campa = _mk_mem("campa", scope_level=ScopeLevel.CAMPUS, cid=c_a.id)
            m_aud = _mk_mem("aud", scope_level=ScopeLevel.TENANT)
            m_own = _mk_mem(
                "own", scope_level=ScopeLevel.OWNED_ONLY, cid=c_a.id, did=d_a.id
            )
            m_cmpmgr = _mk_mem("cmpmgr", scope_level=ScopeLevel.TENANT)
            m_denied = _mk_mem(
                "denied", scope_level=ScopeLevel.DEPARTMENT, cid=c_a.id, did=d_a.id
            )

            for mem, role_slug in (
                (m_iro, "industry_relations_officer"),
                (m_hod, "department_head"),
                (m_fac1, "faculty_member"),
                (m_fac2, "faculty_member"),
                (m_campa, "campus_admin"),
                (m_aud, "auditor"),
                (m_own, "faculty_member"),
                (m_denied, "department_head"),
            ):
                MembershipRole.objects.create(
                    tenant_id=tenant.id,
                    membership_id=mem.id,
                    role_id=roles[role_slug].id,
                )

            # Custom role holding ONLY industryops.companies.manage
            perm_cmp_manage = Permission.objects.get(
                code="industryops.companies.manage"
            )
            custom_role = Role.objects.create(
                tenant_id=tenant.id,
                name="Custom Partner Manager",
                slug="custom_partner_mgr",
                default_scope=ScopeLevel.TENANT,
            )
            RolePermission.objects.create(
                tenant_id=tenant.id,
                role_id=custom_role.id,
                permission=perm_cmp_manage,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=m_cmpmgr.id,
                role_id=custom_role.id,
            )

            # Explicit DENY overrides removing visit & company read/write permissions
            for perm_code in (
                "industryops.visits.manage",
                "industryops.companies.view",
            ):
                perm_obj = Permission.objects.get(code=perm_code)
                MembershipPermission.objects.create(
                    tenant_id=tenant.id,
                    membership_id=m_denied.id,
                    permission=perm_obj,
                    effect=PermissionOverrideEffect.DENY,
                )

        return {
            "tenant": tenant,
            "users": users,
            "campuses": (c_a, c_b),
            "departments": (d_a, d_b),
            "members": {
                "iro": m_iro,
                "hod": m_hod,
                "fac1": m_fac1,
                "fac2": m_fac2,
                "campa": m_campa,
                "aud": m_aud,
                "own": m_own,
                "cmpmgr": m_cmpmgr,
                "denied": m_denied,
            },
        }

    def test_m65_pg16_rbac_scope_backfill_corrections_tz_and_non_escalation(
        self,
    ) -> None:
        """Verify end-to-end PG 16 lifecycle, RBAC, scope, backfill, audit & TZ."""
        suf_a = uuid.uuid4().hex[:8]
        env_a = self._seed_tenant(suffix=suf_a, tz_name="Asia/Kolkata")
        t_a: Tenant = env_a["tenant"]
        c_a, _c_b = env_a["campuses"]
        d_a, d_b = env_a["departments"]
        mems = env_a["members"]
        users = env_a["users"]

        c_iro = _auth_client_for_member(
            user=users["iro"], tenant_id=t_a.id, membership=mems["iro"]
        )
        c_hod = _auth_client_for_member(
            user=users["hod"], tenant_id=t_a.id, membership=mems["hod"]
        )
        c_fac1 = _auth_client_for_member(
            user=users["fac1"], tenant_id=t_a.id, membership=mems["fac1"]
        )
        c_fac2 = _auth_client_for_member(
            user=users["fac2"], tenant_id=t_a.id, membership=mems["fac2"]
        )
        c_campa = _auth_client_for_member(
            user=users["campa"], tenant_id=t_a.id, membership=mems["campa"]
        )
        c_aud = _auth_client_for_member(
            user=users["aud"], tenant_id=t_a.id, membership=mems["aud"]
        )
        c_cmpmgr = _auth_client_for_member(
            user=users["cmpmgr"], tenant_id=t_a.id, membership=mems["cmpmgr"]
        )
        c_denied = _auth_client_for_member(
            user=users["denied"], tenant_id=t_a.id, membership=mems["denied"]
        )

        # IRO creates PROSPECT, ACTIVE & INACTIVE companies (owned by IRO)
        with tenant_context(t_a.id):
            co_active = Company.objects.create(
                tenant_id=t_a.id,
                name=f"Active Titan {suf_a}",
                status=CompanyStatus.ACTIVE,
                industry_sector="Embedded Systems",
                city="Pune",
                owner_membership_id=mems["iro"].id,
            )
            co_prospect = Company.objects.create(
                tenant_id=t_a.id,
                name=f"Prospect Horizon {suf_a}",
                status=CompanyStatus.PROSPECT,
                industry_sector="AI Hardware",
                city="Bengaluru",
                owner_membership_id=mems["iro"].id,
            )
            co_inactive = Company.objects.create(
                tenant_id=t_a.id,
                name=f"Inactive Legacy {suf_a}",
                status=CompanyStatus.INACTIVE,
                industry_sector="Legacy",
                city="Delhi",
                owner_membership_id=mems["iro"].id,
            )

        # 1. Cross-scope minimal /companies/options/ excludes INACTIVE & CRM fields
        opts_resp = c_fac1.get("/api/v1/industryops/companies/options/")
        assert opts_resp.status_code == 200
        opt_rows = opts_resp.json()["results"]
        opt_ids = {r["id"] for r in opt_rows}
        assert str(co_active.id) in opt_ids
        assert str(co_prospect.id) in opt_ids
        assert str(co_inactive.id) not in opt_ids
        for r in opt_rows:
            assert set(r.keys()) == {"id", "name", "status", "industry_sector", "city"}

        # faculty_member /members/ capped to [self]; HOD sees CSE staff
        fac_mem_resp = c_fac1.get(
            f"/api/v1/industryops/members/?campus_id={c_a.id}&department_id={d_a.id}"
        )
        assert fac_mem_resp.status_code == 200
        assert [r["id"] for r in fac_mem_resp.json()["results"]] == [
            str(mems["fac1"].id)
        ]

        hod_mem_resp = c_hod.get("/api/v1/industryops/members/")
        assert hod_mem_resp.status_code == 200
        hod_mem_ids = {r["id"] for r in hod_mem_resp.json()["results"]}
        assert str(mems["fac1"].id) in hod_mem_ids
        assert str(mems["fac2"].id) in hod_mem_ids

        # CRM Non-Escalation: faculty_member cannot upload/access company CRM docs
        assert (
            c_fac1.post("/api/v1/industryops/companies/", {}, format="json").status_code
            == 403
        )
        assert (
            c_fac1.get(
                f"/api/v1/industryops/companies/{co_active.id}/documents/"
            ).status_code
            == 403
        )

        past_utc_day = timezone.now().astimezone(UTC).date() - timedelta(days=5)
        boundary_utc = datetime(
            past_utc_day.year,
            past_utc_day.month,
            past_utc_day.day,
            19,
            30,
            tzinfo=UTC,
        )
        ist_next_day = (past_utc_day + timedelta(days=1)).isoformat()
        utc_same_day = past_utc_day.isoformat()

        # DENY overrides block m_denied from reading or writing visits
        assert c_denied.get("/api/v1/industryops/visits/").status_code == 403
        assert (
            c_denied.post(
                "/api/v1/industryops/visits/",
                {
                    "company_id": str(co_prospect.id),
                    "department_id": str(d_a.id),
                    "lead_faculty_membership_id": str(mems["denied"].id),
                    "visit_date": utc_same_day,
                    "purpose": "Denied override write",
                },
                format="json",
            ).status_code
            == 403
        )

        # 2. faculty_member creates COMPLETED visit backfill (participant_count=0,
        # zero FacultyProfile, cross-scope IRO partner) + Idempotency replay & 422
        idem_key = f"m65-visit-{uuid.uuid4()}"
        backfill_payload = {
            "company_id": str(co_prospect.id),
            "department_id": str(d_a.id),
            "lead_faculty_membership_id": str(mems["fac1"].id),
            "visit_date": utc_same_day,
            "purpose": "Historical reconnaissance site visit",
            "participant_count": 0,
            "summary": "Faculty scoped hardware lab readiness cleanly with 0 students.",
            "status": "COMPLETED",
        }
        v_resp = c_fac1.post(
            "/api/v1/industryops/visits/",
            backfill_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=idem_key,
        )
        assert v_resp.status_code == 201, v_resp.content
        v_data = v_resp.json()
        assert v_data["status"] == "COMPLETED"
        assert v_data["participant_count"] == 0

        # Idempotent replay & mismatch
        v_replay = c_fac1.post(
            "/api/v1/industryops/visits/",
            backfill_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=idem_key,
        )
        assert v_replay.status_code == 201
        assert v_replay["X-Idempotent-Replay"] == "true"
        v_mismatch = c_fac1.post(
            "/api/v1/industryops/visits/",
            {**backfill_payload, "purpose": "Different purpose"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=idem_key,
        )
        assert v_mismatch.status_code == 422

        # INACTIVE company fails 400
        assert (
            c_fac1.post(
                "/api/v1/industryops/visits/",
                {**backfill_payload, "company_id": str(co_inactive.id)},
                format="json",
            ).status_code
            == 400
        )

        # Peer faculty (fac2) & auditor cannot mutate fac1 visit (403); fac2 no read
        assert (
            c_fac2.get(f"/api/v1/industryops/visits/{v_data['id']}/").status_code == 403
        )
        assert (
            c_aud.patch(
                f"/api/v1/industryops/visits/{v_data['id']}/",
                {
                    "summary": "Unauthorized edit",
                    "expected_updated_at": v_data["updated_at"],
                },
                format="json",
            ).status_code
            == 403
        )
        assert (
            c_aud.get(f"/api/v1/industryops/visits/{v_data['id']}/").status_code == 200
        )

        # Custom .companies.manage-only denied POST /visits/, allowed POST sessions
        assert (
            c_cmpmgr.post(
                "/api/v1/industryops/visits/",
                backfill_payload,
                format="json",
            ).status_code
            == 403
        )

        # 3. Controlled COMPLETED correction (missing/stale updated_at + valid diff)
        assert (
            c_fac1.patch(
                f"/api/v1/industryops/visits/{v_data['id']}/",
                {"participant_count": 4},
                format="json",
            ).status_code
            == 400
        )
        assert (
            c_fac1.patch(
                f"/api/v1/industryops/visits/{v_data['id']}/",
                {
                    "participant_count": 4,
                    "expected_updated_at": (
                        datetime.now(UTC) - timedelta(days=2)
                    ).isoformat(),
                },
                format="json",
            ).status_code
            == 409
        )
        # Reopening COMPLETED -> PLANNED fails 409
        assert (
            c_fac1.patch(
                f"/api/v1/industryops/visits/{v_data['id']}/",
                {
                    "status": "PLANNED",
                    "expected_updated_at": v_data["updated_at"],
                },
                format="json",
            ).status_code
            == 409
        )
        # Valid COMPLETED correction succeeds + records structured audit diff
        v_corr = c_fac1.patch(
            f"/api/v1/industryops/visits/{v_data['id']}/",
            {
                "participant_count": 6,
                "summary": "Corrected count to 6 staff & faculty leads.",
                "expected_updated_at": v_data["updated_at"],
            },
            format="json",
        )
        assert v_corr.status_code == 200, v_corr.content
        assert v_corr.json()["participant_count"] == 6

        with tenant_context(t_a.id):
            corr_audit = (
                AuditLog.objects.for_tenant(t_a.id)
                .filter(
                    action="industryops.visit.corrected",
                    resource_id=str(v_data["id"]),
                )
                .order_by("-created_at")
                .first()
            )
            assert corr_audit is not None
            assert corr_audit.changes["participant_count"] == {"before": 0, "after": 6}

        # DELETE disabled 405
        assert (
            c_iro.delete(f"/api/v1/industryops/visits/{v_data['id']}/").status_code
            == 405
        )

        # Deactivating company later keeps historical COMPLETED visit access
        with tenant_context(t_a.id):
            co_prospect.status = CompanyStatus.INACTIVE
            co_prospect.save(update_fields=["status", "updated_at"])
        assert (
            c_fac1.get(f"/api/v1/industryops/visits/{v_data['id']}/").status_code == 200
        )

        # 4. ExpertSession: naive rejected, Asia/Kolkata TIMESTAMPTZ midnight boundary,
        # .companies.manage compat write & zero OutboxEvents
        assert (
            c_cmpmgr.post(
                "/api/v1/industryops/expert-sessions/",
                {
                    "company_id": str(co_active.id),
                    "department_id": str(d_a.id),
                    "coordinator_membership_id": str(mems["hod"].id),
                    "speaker_name": "Arun Nair",
                    "topic": "Naive Timestamp Reject",
                    "session_date": "2026-12-19T01:00:00",
                    "attendee_count": 10,
                    "status": "COMPLETED",
                },
                format="json",
            ).status_code
            == 400
        )

        # Missing explicit attendee_count on COMPLETED backfill -> 400
        assert (
            c_cmpmgr.post(
                "/api/v1/industryops/expert-sessions/",
                {
                    "company_id": str(co_active.id),
                    "department_id": str(d_a.id),
                    "coordinator_membership_id": str(mems["hod"].id),
                    "speaker_name": "Arun Nair",
                    "topic": "Missing attendee_count backfill",
                    "session_date": boundary_utc.isoformat().replace("+00:00", "Z"),
                    "status": "COMPLETED",
                },
                format="json",
            ).status_code
            == 400
        )

        # Past 19:30:00Z == 01:00+05:30 next calendar day in Asia/Kolkata
        es_resp = c_cmpmgr.post(
            "/api/v1/industryops/expert-sessions/",
            {
                "company_id": str(co_active.id),
                "department_id": str(d_a.id),
                "coordinator_membership_id": str(mems["hod"].id),
                "speaker_name": "Arun Nair",
                "speaker_designation": "VP Hardware",
                "topic": "Zero-Attendee Rehearsal / Midnight Boundary",
                "session_date": boundary_utc.isoformat().replace("+00:00", "Z"),
                "attendee_count": 0,
                "status": "COMPLETED",
            },
            format="json",
        )
        assert es_resp.status_code == 201, es_resp.content
        es_id = es_resp.json()["id"]
        assert es_resp.json()["attendee_count"] == 0

        # date_from/to on ist_next_day includes the Asia/Kolkata midnight boundary row
        list_kolkata_next = c_iro.get(
            f"/api/v1/industryops/expert-sessions/?date_from={ist_next_day}&date_to={ist_next_day}"
        )
        assert list_kolkata_next.status_code == 200
        assert [r["id"] for r in list_kolkata_next.json()["results"]] == [es_id]
        list_kolkata_prev = c_iro.get(
            f"/api/v1/industryops/expert-sessions/?date_from={utc_same_day}&date_to={utc_same_day}"
        )
        assert list_kolkata_prev.json()["results"] == []

        # CAMPUS admin sees Campus A session & cannot manage Campus B dept d_b (403)
        assert (
            c_campa.get(f"/api/v1/industryops/expert-sessions/{es_id}/").status_code
            == 200
        )
        assert (
            c_campa.post(
                "/api/v1/industryops/visits/",
                {
                    **backfill_payload,
                    "company_id": str(co_active.id),
                    "department_id": str(d_b.id),
                },
                format="json",
            ).status_code
            == 403
        )

        # M6-PO-09-G: zero OutboxEvents emitted
        with tenant_context(t_a.id):
            assert OutboxEvent.objects.for_tenant(t_a.id).count() == 0

        # DB CHECK constraint rejects negative attendee_count
        with tenant_context(t_a.id), pytest.raises(DatabaseError):
            ExpertSession.objects.create(
                tenant_id=t_a.id,
                company_id=co_active.id,
                department_id=d_a.id,
                speaker_name="Negative Check",
                topic="Negative Check",
                session_date=datetime(2026, 12, 18, 10, 0, tzinfo=UTC),
                attendee_count=-1,
                status=ExpertSessionStatus.SCHEDULED,
                coordinator_membership_id=mems["hod"].id,
            )

        # Grace period allows GET read (200) & blocks POST/PATCH write (403)
        with platform_admin_db_context():
            Subscription.objects.for_tenant(t_a.id).update(
                status=SubscriptionStatus.GRACE_PERIOD
            )
        invalidate_subscription_cache(t_a.id)
        assert c_iro.get("/api/v1/industryops/visits/").status_code == 200
        assert (
            c_iro.post(
                "/api/v1/industryops/visits/",
                {**backfill_payload, "company_id": str(co_active.id)},
                format="json",
            ).status_code
            == 403
        )

    def test_m65_pg16_rls_composite_fks_cross_tenant_and_concurrent_correction(
        self,
    ) -> None:
        """Verify PG16 FORCE RLS, composite FKs, cross-tenant 404 & 409 lock race."""
        suf_a = uuid.uuid4().hex[:8]
        suf_b = uuid.uuid4().hex[:8]
        env_a = self._seed_tenant(suffix=suf_a, tz_name="Asia/Kolkata")
        env_b = self._seed_tenant(suffix=suf_b, tz_name="UTC")
        t_a: Tenant = env_a["tenant"]
        t_b: Tenant = env_b["tenant"]
        d_a, _ = env_a["departments"]
        d_b, _ = env_b["departments"]
        m_iro_a = env_a["members"]["iro"]
        m_iro_b = env_b["members"]["iro"]

        with tenant_context(t_a.id):
            co_a = Company.objects.create(
                tenant_id=t_a.id, name=f"Co A {suf_a}", status=CompanyStatus.ACTIVE
            )
            visit_a = FacultyIndustryVisit.objects.create(
                tenant_id=t_a.id,
                company_id=co_a.id,
                department_id=d_a.id,
                lead_faculty_membership_id=m_iro_a.id,
                visit_date=timezone.localdate() - timedelta(days=2),
                purpose="Concurrent correction row",
                participant_count=5,
                summary="Completed baseline outcome.",
                status=IndustryVisitStatus.COMPLETED,
            )

        with tenant_context(t_b.id):
            co_b = Company.objects.create(
                tenant_id=t_b.id, name=f"Co B {suf_b}", status=CompanyStatus.ACTIVE
            )
            # Composite FK blocks referencing Tenant A's company from Tenant B
            with transaction.atomic(), pytest.raises(IntegrityError):
                FacultyIndustryVisit.objects.create(
                    tenant_id=t_b.id,
                    company_id=co_a.id,
                    department_id=d_b.id,
                    lead_faculty_membership_id=m_iro_b.id,
                    visit_date=timezone.localdate(),
                    purpose="Cross-tenant FK violation",
                )
            # UTC tenant day boundary check: 19:30Z stays on utc_day in UTC
            utc_day_b = timezone.now().astimezone(UTC).date() - timedelta(days=5)
            es_b = ExpertSession.objects.create(
                tenant_id=t_b.id,
                company_id=co_b.id,
                department_id=d_b.id,
                speaker_name="UTC Speaker",
                topic="UTC Boundary",
                session_date=datetime(
                    utc_day_b.year, utc_day_b.month, utc_day_b.day, 19, 30, tzinfo=UTC
                ),
                attendee_count=12,
                status=ExpertSessionStatus.COMPLETED,
                coordinator_membership_id=m_iro_b.id,
            )

        c_iro_b = _auth_client_for_member(
            user=env_b["users"]["iro"], tenant_id=t_b.id, membership=m_iro_b
        )
        assert c_iro_b.get(
            f"/api/v1/industryops/expert-sessions/?date_from={utc_day_b.isoformat()}&date_to={utc_day_b.isoformat()}"
        ).json()["results"][0]["id"] == str(es_b.id)
        # Cross-tenant GET/PATCH returns 404
        assert (
            c_iro_b.get(f"/api/v1/industryops/visits/{visit_a.id}/").status_code == 404
        )
        assert (
            c_iro_b.patch(
                f"/api/v1/industryops/visits/{visit_a.id}/",
                {
                    "participant_count": 99,
                    "expected_updated_at": visit_a.updated_at.isoformat(),
                },
                format="json",
            ).status_code
            == 404
        )

        # Unset app.current_tenant_id under labops_app returns 0 rows (FORCE RLS)
        with connections["default"].cursor() as cur:
            cur.execute("RESET app.current_tenant_id")
            cur.execute("SELECT COUNT(*) FROM faculty_industry_visits")
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT COUNT(*) FROM expert_sessions")
            assert cur.fetchone()[0] == 0

        # Concurrent two-thread COMPLETED correction -> 1x 200, 1x 409 CONFLICT
        expected_ts = visit_a.updated_at.isoformat()
        client_one = _auth_client_for_member(
            user=env_a["users"]["iro"], tenant_id=t_a.id, membership=m_iro_a
        )
        client_two = _auth_client_for_member(
            user=env_a["users"]["iro"], tenant_id=t_a.id, membership=m_iro_a
        )

        def _worker(args: tuple[APIClient, int]) -> int:
            client, new_count = args
            try:
                res = client.patch(
                    f"/api/v1/industryops/visits/{visit_a.id}/",
                    {
                        "participant_count": new_count,
                        "expected_updated_at": expected_ts,
                    },
                    format="json",
                )
                return res.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = sorted(pool.map(_worker, ((client_one, 11), (client_two, 22))))

        assert statuses == [200, 409]
