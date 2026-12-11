"""Real PG 16 API, immutability, concurrency, idempotency & RLS tests for M5.5."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any, cast
from unittest.mock import patch

import pytest
from django.db import DatabaseError, connection, connections, transaction
from django.test import TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession
from apps.audit.models import AppendOnlyViolationError, AuditLog
from apps.audit.services import AuditService
from apps.billing.models import IdempotencyRecord
from apps.core.exceptions import ValidationDomainError
from apps.core.models import generate_uuid7
from apps.core.tenancy import TenantContextMissingError, tenant_context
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
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import MembershipRole
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.enums import (
    FundingSourceType,
    FundingTransactionType,
    ResearchFundingStatus,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.exceptions import InvalidStateTransitionError
from apps.researchops.models import (
    FundingTransaction,
    ProjectStatusHistory,
    ResearchFunding,
    ResearchProject,
)
from apps.researchops.services import (
    FUNDING_AUDIT_ACTION_TRANSACTION_RECORDED,
    FUNDING_VIEW_PERMISSIONS,
    compute_funding_balance_summary,
    create_faculty_profile,
    create_research_funding,
    create_research_project,
    get_funding_balance_summary,
    record_funding_transaction,
    transition_research_project_status,
)
from apps.subscriptions.models import Subscription, SubscriptionStatus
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
    mfa_verified: bool = True,
) -> APIClient:
    with tenant_context(tenant_id):
        tokens = _create_session_for_user(
            user=user,
            tenant_id=tenant_id,
            membership=membership,
            mfa_verified_at=timezone.now() if mfa_verified else None,
            ip_address="127.0.0.1",
            user_agent="pytest-m55",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase5M55PostgresIntegration(TransactionTestCase):
    """Verify M5.5 APIs, ledger immutability, idempotency, concurrency & RLS."""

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

    def test_m55_pg16_funding_api_immutability_idempotency_concurrency_and_rls(
        self,
    ) -> None:
        """Exercise all AC-RES-05 API, arithmetic, idempotency & RLS contracts."""
        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context():
            tenant_a = Tenant.objects.create(
                name=f"M55 Alpha Univ {tag}",
                slug=f"m55-alpha-{tag}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name="Alpha Univ M55",
                billing_email=f"m55-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M55 Beta College {tag}",
                slug=f"m55-beta-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Beta College M55",
                billing_email=f"m55-b-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])

        provision_subscription_for_tenant(
            tenant_id=tenant_a.id, initial_status=SubscriptionStatus.ACTIVE
        )
        provision_subscription_for_tenant(
            tenant_id=tenant_b.id, initial_status=SubscriptionStatus.ACTIVE
        )

        def _mk_user(prefix: str, full_name: str, *, mfa: bool = False) -> User:
            u = User.objects.create_user(
                email=f"m55-{prefix}-{tag}@labops.internal",
                password="UserM55Pass!2026",
                full_name=full_name,
                mfa_enabled=mfa,
            )
            self._cleanup_users.append(u.id)
            return u

        u_owner = _mk_user("owner", "Tenant Owner A", mfa=True)
        u_coord = _mk_user("coord", "Dr. Research Coord ECE")
        u_hod2 = _mk_user("hod2", "Dr. HOD CSE")
        u_campus2 = _mk_user("campus2", "Dr. South Campus Coord")
        u_fac_own = _mk_user("facown", "Dr. Owned Faculty")
        u_auditor = _mk_user("auditor", "Institutional Auditor")
        u_tech = _mk_user("tech", "Lab Technician")
        u_b = _mk_user("b", "Tenant B Owner", mfa=True)

        with tenant_context(tenant_a.id):
            roles_a = seed_tenant_default_roles(tenant_id=tenant_a.id).roles_by_slug
            c1 = Campus.objects.create(
                tenant_id=tenant_a.id,
                name="North Campus",
                code="NORTH",
                is_default=True,
            )
            c2 = Campus.objects.create(
                tenant_id=tenant_a.id,
                name="South Campus",
                code="SOUTH",
                is_default=False,
            )
            d1 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="ECE", code="ECE"
            )
            d2 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c2.id, name="CSE", code="CSE"
            )

            m_owner = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_owner,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_owner.id,
                role_id=roles_a["institution_owner"].id,
            )
            m_coord = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_coord,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d1.id)],
                designation="Associate Professor",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_coord.id,
                role_id=roles_a["research_coordinator"].id,
            )
            m_hod2 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_hod2,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c2.id,
                primary_department_id=d2.id,
                scoped_campus_ids=[str(c2.id)],
                scoped_department_ids=[str(d2.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_hod2.id,
                role_id=roles_a["department_head"].id,
            )
            m_campus2 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_campus2,
                scope_level=ScopeLevel.CAMPUS,
                primary_campus_id=c2.id,
                primary_department_id=d2.id,
                scoped_campus_ids=[str(c2.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_campus2.id,
                role_id=roles_a["research_coordinator"].id,
            )
            m_fac_own = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac_own,
                scope_level=ScopeLevel.OWNED_ONLY,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d1.id)],
                designation="Assistant Professor",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_fac_own.id,
                role_id=roles_a["faculty_member"].id,
            )
            m_auditor = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_auditor,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_auditor.id,
                role_id=roles_a["auditor"].id,
            )
            m_tech = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_tech,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_tech.id,
                role_id=roles_a["lab_technician"].id,
            )

            owner_scope = ScopeResolver(m_owner)
            owner_perms = frozenset(
                {
                    "researchops.profiles.manage",
                    "researchops.projects.approve",
                    "researchops.projects.create",
                    "researchops.projects.update",
                    "researchops.projects.view",
                }
            )
            create_faculty_profile(
                tenant_id=tenant_a.id,
                membership_id=m_coord.id,
                department_id=d1.id,
                designation="Associate Professor",
                research_areas=["VLSI", "Photonics"],
                scope=owner_scope,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            create_faculty_profile(
                tenant_id=tenant_a.id,
                membership_id=m_fac_own.id,
                department_id=d1.id,
                designation="Assistant Professor",
                research_areas=["IoT"],
                scope=owner_scope,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )

            p_ece = create_research_project(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                project_code=f"RP-ECE-{tag}",
                title="Photonics Grant Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_coord.id,
                status=ResearchProjectStatus.IN_PROGRESS,
                scope=owner_scope,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            ).project
            p_cse = create_research_project(
                tenant_id=tenant_a.id,
                department_id=d2.id,
                project_code=f"RP-CSE-{tag}",
                title="South Campus Student Project",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                status=ResearchProjectStatus.IN_PROGRESS,
                scope=owner_scope,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            ).project
            p_own = create_research_project(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                project_code=f"RP-OWN-{tag}",
                title="Owned Faculty Sensor Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_fac_own.id,
                status=ResearchProjectStatus.IN_PROGRESS,
                scope=owner_scope,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            ).project
            p_canc = create_research_project(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                project_code=f"RP-CANC-{tag}",
                title="Cancelled Grant Test",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_coord.id,
                status=ResearchProjectStatus.IN_PROGRESS,
                scope=owner_scope,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            ).project
            transition_research_project_status(
                tenant_id=tenant_a.id,
                project_id=p_canc.id,
                to_status=ResearchProjectStatus.CANCELLED,
                scope=owner_scope,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )

        with tenant_context(tenant_b.id):
            roles_b = seed_tenant_default_roles(tenant_id=tenant_b.id).roles_by_slug
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="Beta", code="BETA", is_default=True
            )
            db = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=cb.id, name="ME", code="ME"
            )
            m_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=u_b,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=cb.id,
                primary_department_id=db.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_b.id,
                role_id=roles_b["institution_owner"].id,
            )

        c_owner = _auth_client_for_member(
            user=u_owner, tenant_id=tenant_a.id, membership=m_owner
        )
        c_coord = _auth_client_for_member(
            user=u_coord, tenant_id=tenant_a.id, membership=m_coord, mfa_verified=False
        )
        c_hod2 = _auth_client_for_member(
            user=u_hod2, tenant_id=tenant_a.id, membership=m_hod2, mfa_verified=False
        )
        c_campus2 = _auth_client_for_member(
            user=u_campus2,
            tenant_id=tenant_a.id,
            membership=m_campus2,
            mfa_verified=False,
        )
        c_fac_own = _auth_client_for_member(
            user=u_fac_own,
            tenant_id=tenant_a.id,
            membership=m_fac_own,
            mfa_verified=False,
        )
        c_auditor = _auth_client_for_member(
            user=u_auditor,
            tenant_id=tenant_a.id,
            membership=m_auditor,
            mfa_verified=False,
        )
        c_tech = _auth_client_for_member(
            user=u_tech, tenant_id=tenant_a.id, membership=m_tech, mfa_verified=False
        )
        c_b = _auth_client_for_member(user=u_b, tenant_id=tenant_b.id, membership=m_b)

        # ------------------------------------------------------------------
        # 1. Grant Creation, Validation, Scope & Permission Checks
        # ------------------------------------------------------------------
        assert (
            APIClient()
            .get(f"/api/v1/researchops/projects/{p_ece.id}/funding/")
            .status_code
            == 401
        )
        assert (
            c_tech.get(f"/api/v1/researchops/projects/{p_ece.id}/funding/").status_code
            == 403
        )
        assert (
            c_hod2.get(f"/api/v1/researchops/projects/{p_ece.id}/funding/").status_code
            == 403
        )
        assert (
            c_campus2.get(
                f"/api/v1/researchops/projects/{p_ece.id}/funding/"
            ).status_code
            == 403
        )
        assert (
            c_campus2.post(
                f"/api/v1/researchops/projects/{p_ece.id}/funding/",
                {
                    "funding_agency": "Cross Campus Blocked",
                    "source_type": FundingSourceType.GOVERNMENT_GRANT,
                    "allocated_amount_paise": 1000,
                },
                format="json",
            ).status_code
            == 403
        )
        r_g_cse = c_campus2.post(
            f"/api/v1/researchops/projects/{p_cse.id}/funding/",
            {
                "funding_agency": "South Campus Seed",
                "source_type": FundingSourceType.INTERNAL_INSTITUTION,
                "allocated_amount_paise": 100_000,
            },
            format="json",
        )
        assert r_g_cse.status_code == 201
        g_cse_id = uuid.UUID(r_g_cse.json()["id"])
        assert (
            c_campus2.get(
                f"/api/v1/researchops/projects/{p_cse.id}/funding/"
            ).status_code
            == 200
        )
        assert (
            c_fac_own.get(
                f"/api/v1/researchops/projects/{p_ece.id}/funding/"
            ).status_code
            == 403
        )
        assert (
            c_fac_own.get(
                f"/api/v1/researchops/projects/{p_own.id}/funding/"
            ).status_code
            == 200
        )
        assert (
            c_b.get(f"/api/v1/researchops/projects/{p_ece.id}/funding/").status_code
            == 404
        )
        assert (
            c_b.post(
                f"/api/v1/researchops/projects/{p_ece.id}/funding/",
                {
                    "funding_agency": "Cross Tenant Valid",
                    "source_type": FundingSourceType.GOVERNMENT_GRANT,
                    "allocated_amount_paise": 1000,
                },
                format="json",
            ).status_code
            == 404
        )
        assert (
            c_auditor.post(
                f"/api/v1/researchops/projects/{p_ece.id}/funding/",
                {
                    "funding_agency": "Blocked Auditor",
                    "source_type": FundingSourceType.GOVERNMENT_GRANT,
                    "allocated_amount_paise": 1000,
                },
                format="json",
            ).status_code
            == 403
        )
        assert (
            c_coord.post(
                f"/api/v1/researchops/projects/{p_canc.id}/funding/",
                {
                    "funding_agency": "Cancelled Project Grant",
                    "source_type": FundingSourceType.GOVERNMENT_GRANT,
                    "allocated_amount_paise": 1000,
                },
                format="json",
            ).status_code
            == 409
        )

        # Invalid grant payloads (float/bool/str/negative) leave DB empty
        for bad_alloc in (-100, 1000.0, 1250.75, True, "1000"):
            r_bad_g = c_coord.post(
                f"/api/v1/researchops/projects/{p_ece.id}/funding/",
                {
                    "funding_agency": "Invalid Grant",
                    "source_type": FundingSourceType.GOVERNMENT_GRANT,
                    "allocated_amount_paise": bad_alloc,
                },
                format="json",
            )
            assert r_bad_g.status_code == 400
        with tenant_context(tenant_a.id):
            assert (
                ResearchFunding.objects.for_tenant(tenant_a.id)
                .filter(research_project_id=p_ece.id)
                .count()
                == 0
            )

        # AC-RES-05 Rs 5,00,000 (50_000_000 paise) grant + 0-paise proposed grant
        r_g1 = c_coord.post(
            f"/api/v1/researchops/projects/{p_ece.id}/funding/",
            {
                "funding_agency": "ANRF-SERB",
                "source_type": FundingSourceType.GOVERNMENT_GRANT,
                "sanction_reference": "CRG/2026/00112",
                "sanctioned_date": "2026-12-01",
                "allocated_amount_paise": 50_000_000,
                "currency": "INR",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m55-grant-create-1",
        )
        assert r_g1.status_code == 201, r_g1.json()
        g1_body = r_g1.json()
        g1_id = uuid.UUID(g1_body["id"])
        assert g1_body["status"] == ResearchFundingStatus.SANCTIONED
        assert g1_body["allocated_amount_paise"] == 50_000_000
        assert g1_body["remaining_allocated_paise"] == 50_000_000
        assert g1_body["disbursed_paise"] == 0
        assert g1_body["spent_paise"] == 0
        assert g1_body["cash_in_hand_paise"] == 0

        # Replay on optional grant Idempotency-Key returns identical record
        r_g1_rep = c_coord.post(
            f"/api/v1/researchops/projects/{p_ece.id}/funding/",
            {
                "funding_agency": "ANRF-SERB",
                "source_type": FundingSourceType.GOVERNMENT_GRANT,
                "sanction_reference": "CRG/2026/00112",
                "sanctioned_date": "2026-12-01",
                "allocated_amount_paise": 50_000_000,
                "currency": "INR",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m55-grant-create-1",
        )
        assert r_g1_rep.status_code == 201
        assert r_g1_rep.get("X-Idempotent-Replay") == "true"
        assert r_g1_rep.json()["id"] == str(g1_id)

        r_g_prop = c_coord.post(
            f"/api/v1/researchops/projects/{p_ece.id}/funding/",
            {
                "funding_agency": "Internal Seed",
                "source_type": FundingSourceType.INTERNAL_INSTITUTION,
                "allocated_amount_paise": 0,
                "status": ResearchFundingStatus.PROPOSED,
            },
            format="json",
        )
        assert r_g_prop.status_code == 201
        g_prop_id = uuid.UUID(r_g_prop.json()["id"])

        # Auditor read works; filters validate cleanly
        r_aud_list = c_auditor.get(
            f"/api/v1/researchops/projects/{p_ece.id}/funding/"
            f"?source_type={FundingSourceType.GOVERNMENT_GRANT}"
        )
        assert r_aud_list.status_code == 200
        assert r_aud_list.json()["count"] == 1
        assert (
            c_auditor.get(
                f"/api/v1/researchops/projects/{p_ece.id}/funding/?bad=1"
            ).status_code
            == 400
        )

        # ------------------------------------------------------------------
        # 2. Ledger Arithmetic, Policies, Status Transitions & HTTP 405
        # ------------------------------------------------------------------
        tx_url = f"/api/v1/researchops/funding/{g1_id}/transactions/"
        assert (
            c_auditor.post(
                tx_url,
                {
                    "transaction_type": FundingTransactionType.DISBURSEMENT,
                    "budget_head": "GENERAL",
                    "amount_paise": 1000,
                    "transaction_date": "2026-12-10",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m55-aud-403",
            ).status_code
            == 403
        )
        assert c_tech.get(tx_url).status_code == 403
        assert c_hod2.get(tx_url).status_code == 403
        assert c_campus2.get(tx_url).status_code == 403
        assert c_b.get(tx_url).status_code == 404
        assert c_b.post(tx_url, {}, format="json").status_code == 404
        assert (
            c_b.post(
                tx_url,
                {
                    "transaction_type": FundingTransactionType.DISBURSEMENT,
                    "budget_head": "GENERAL",
                    "amount_paise": 1000,
                    "transaction_date": "2026-12-10",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m55-tenant-b-valid-404",
            ).status_code
            == 404
        )

        for bad_method in ("put", "patch", "delete"):
            assert (
                getattr(c_coord, method_name := bad_method)(
                    tx_url, {}, format="json"
                ).status_code
                == 405
            )
            _ = method_name

        # PROPOSED grant rejects transactions (409)
        assert (
            c_coord.post(
                f"/api/v1/researchops/funding/{g_prop_id}/transactions/",
                {
                    "transaction_type": FundingTransactionType.DISBURSEMENT,
                    "budget_head": "GENERAL",
                    "amount_paise": 1000,
                    "transaction_date": "2026-12-10",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m55-prop-409",
            ).status_code
            == 409
        )

        # Missing & malformed Idempotency-Key -> 400
        tx_disb_payload = {
            "transaction_type": FundingTransactionType.DISBURSEMENT,
            "budget_head": "EQUIPMENT",
            "amount_paise": 30_000_000,
            "transaction_date": "2026-12-05",
        }
        assert c_coord.post(tx_url, tx_disb_payload, format="json").status_code == 400
        for bad_key in ("", "   ", "bad key"):
            assert (
                c_coord.post(
                    tx_url,
                    tx_disb_payload,
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=bad_key,
                ).status_code
                == 400
            )

        # Zero/negative/non-int amounts -> 400 without adding ledger rows
        for idx, bad_amt in enumerate((0, -100, 1000.0, 999.9, True, "1000")):
            assert (
                c_coord.post(
                    tx_url,
                    {
                        "transaction_type": FundingTransactionType.DISBURSEMENT,
                        "budget_head": "EQUIPMENT",
                        "amount_paise": bad_amt,
                        "transaction_date": "2026-12-05",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"m55-bad-amt-{idx}",
                ).status_code
                == 400
            )

        # Step A: DISBURSEMENT 30,000,000 -> SANCTIONED -> ACTIVE
        r_disb = c_coord.post(
            tx_url,
            {
                "transaction_type": FundingTransactionType.DISBURSEMENT,
                "budget_head": "EQUIPMENT",
                "amount_paise": 30_000_000,
                "transaction_date": "2026-12-05",
                "voucher_reference": "TR-001",
                "description": "Tranche 1 release",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m55-tx-disb-1",
        )
        assert r_disb.status_code == 201, r_disb.json()
        d_body = r_disb.json()
        assert d_body["grant_status"] == ResearchFundingStatus.ACTIVE
        assert d_body["balance"]["disbursed_paise"] == 30_000_000
        assert d_body["balance"]["cash_in_hand_paise"] == 30_000_000
        assert d_body["balance"]["remaining_allocated_paise"] == 50_000_000

        # Idempotent replay + 422 payload mismatch on transaction endpoint
        r_disb_rep = c_coord.post(
            tx_url,
            {
                "transaction_type": FundingTransactionType.DISBURSEMENT,
                "budget_head": "EQUIPMENT",
                "amount_paise": 30_000_000,
                "transaction_date": "2026-12-05",
                "voucher_reference": "TR-001",
                "description": "Tranche 1 release",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m55-tx-disb-1",
        )
        assert r_disb_rep.status_code == 201
        assert r_disb_rep.get("X-Idempotent-Replay") == "true"
        assert r_disb_rep.json()["id"] == d_body["id"]

        r_disb_mis = c_coord.post(
            tx_url,
            {
                "transaction_type": FundingTransactionType.DISBURSEMENT,
                "budget_head": "EQUIPMENT",
                "amount_paise": 31_000_000,
                "transaction_date": "2026-12-05",
                "voucher_reference": "TR-001",
                "description": "Tranche 1 release",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m55-tx-disb-1",
        )
        assert r_disb_mis.status_code == 422

        # Out-of-scope coord reusing exact key gets 403 (never replay/422)
        for out_scope_amt in (30_000_000, 99_999):
            assert (
                c_hod2.post(
                    tx_url,
                    {
                        "transaction_type": FundingTransactionType.DISBURSEMENT,
                        "budget_head": "EQUIPMENT",
                        "amount_paise": out_scope_amt,
                        "transaction_date": "2026-12-05",
                        "voucher_reference": "TR-001",
                        "description": "Tranche 1 release",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="m55-tx-disb-1",
                ).status_code
                == 403
            )
            assert (
                c_hod2.post(
                    f"/api/v1/researchops/projects/{p_ece.id}/funding/",
                    {
                        "funding_agency": "ANRF-SERB",
                        "source_type": FundingSourceType.GOVERNMENT_GRANT,
                        "sanction_reference": "CRG/2026/00112",
                        "sanctioned_date": "2026-12-01",
                        "allocated_amount_paise": 50_000_000,
                        "currency": "INR",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="m55-grant-create-1",
                ).status_code
                == 403
            )
        assert c_coord.get(f"{tx_url}?budget_head=%20%20").status_code == 400

        # Step B: EXPENDITURE 12,000,000 + REFUND 5,000,000
        r_exp = c_coord.post(
            tx_url,
            {
                "transaction_type": FundingTransactionType.EXPENDITURE,
                "budget_head": "EQUIPMENT",
                "amount_paise": 12_000_000,
                "transaction_date": "2026-12-06",
                "voucher_reference": "BILL-101",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m55-tx-exp-1",
        )
        assert r_exp.status_code == 201
        assert r_exp.json()["balance"]["spent_paise"] == 12_000_000
        assert r_exp.json()["balance"]["remaining_allocated_paise"] == 38_000_000
        assert r_exp.json()["balance"]["cash_in_hand_paise"] == 18_000_000

        r_ref = c_coord.post(
            tx_url,
            {
                "transaction_type": FundingTransactionType.REFUND,
                "budget_head": "GENERAL",
                "amount_paise": 5_000_000,
                "transaction_date": "2026-12-07",
                "voucher_reference": "REF-01",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m55-tx-ref-1",
        )
        assert r_ref.status_code == 201
        assert r_ref.json()["balance"]["disbursed_paise"] == 25_000_000
        assert r_ref.json()["balance"]["spent_paise"] == 12_000_000
        assert r_ref.json()["balance"]["remaining_allocated_paise"] == 38_000_000
        assert r_ref.json()["balance"]["cash_in_hand_paise"] == 13_000_000

        # Refund > cash_in_hand rejected (400)
        assert (
            c_coord.post(
                tx_url,
                {
                    "transaction_type": FundingTransactionType.REFUND,
                    "budget_head": "GENERAL",
                    "amount_paise": 13_000_001,
                    "transaction_date": "2026-12-07",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m55-tx-ref-over",
            ).status_code
            == 400
        )

        # Cash-in-hand strict setting blocks expenditure 20_000_000 > 13_000_000
        with override_settings(RESEARCHOPS_FUNDING_ENFORCE_CASH_IN_HAND=True):
            assert (
                c_coord.post(
                    tx_url,
                    {
                        "transaction_type": FundingTransactionType.EXPENDITURE,
                        "budget_head": "CONSUMABLES",
                        "amount_paise": 20_000_000,
                        "transaction_date": "2026-12-08",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="m55-tx-cash-400",
                ).status_code
                == 400
            )

        # Default config permits pre-disbursement voucher within allocation
        r_exp2 = c_coord.post(
            tx_url,
            {
                "transaction_type": FundingTransactionType.EXPENDITURE,
                "budget_head": "CONSUMABLES",
                "amount_paise": 20_000_000,
                "transaction_date": "2026-12-08",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m55-tx-exp-2",
        )
        assert r_exp2.status_code == 201
        assert r_exp2.json()["balance"]["cash_in_hand_paise"] == -7_000_000
        assert r_exp2.json()["balance"]["remaining_allocated_paise"] == 18_000_000

        # Over-allocation rejected in strict mode (400)
        assert (
            c_coord.post(
                tx_url,
                {
                    "transaction_type": FundingTransactionType.EXPENDITURE,
                    "budget_head": "TRAVEL",
                    "amount_paise": 18_000_001,
                    "transaction_date": "2026-12-09",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m55-tx-over-400",
            ).status_code
            == 400
        )

        # Exhaust grant down to 0 remaining -> status == EXHAUSTED
        r_exh = c_coord.post(
            tx_url,
            {
                "transaction_type": FundingTransactionType.EXPENDITURE,
                "budget_head": "TRAVEL",
                "amount_paise": 18_000_000,
                "transaction_date": "2026-12-09",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m55-tx-exh",
        )
        assert r_exh.status_code == 201
        assert r_exh.json()["grant_status"] == ResearchFundingStatus.EXHAUSTED
        assert r_exh.json()["balance"]["remaining_allocated_paise"] == 0

        # EXHAUSTED blocks further expenditure (409), permits reimbursement DISBURSEMENT
        assert (
            c_coord.post(
                tx_url,
                {
                    "transaction_type": FundingTransactionType.EXPENDITURE,
                    "budget_head": "TRAVEL",
                    "amount_paise": 100,
                    "transaction_date": "2026-12-10",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m55-tx-exh-blk",
            ).status_code
            == 409
        )
        r_reimb = c_coord.post(
            tx_url,
            {
                "transaction_type": FundingTransactionType.DISBURSEMENT,
                "budget_head": "GENERAL",
                "amount_paise": 25_000_000,
                "transaction_date": "2026-12-10",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m55-tx-reimb",
        )
        assert r_reimb.status_code == 201
        assert r_reimb.json()["balance"]["cash_in_hand_paise"] == 0

        # Query filtering on transaction ledger
        r_flt_tx = c_auditor.get(
            f"{tx_url}?transaction_type={FundingTransactionType.EXPENDITURE}"
            "&budget_head=equipment&date_from=2026-12-01&date_to=2026-12-10"
        )
        assert r_flt_tx.status_code == 200
        assert r_flt_tx.json()["count"] == 1
        assert r_flt_tx.json()["results"][0]["recorded_by_name"] == (
            "Dr. Research Coord ECE"
        )

        # ------------------------------------------------------------------
        # 3. Simulated Crash Rollback Recovery & Non-Strict Warning Grant
        # ------------------------------------------------------------------
        r_g_nonstrict = c_coord.post(
            f"/api/v1/researchops/projects/{p_ece.id}/funding/",
            {
                "funding_agency": "Industry Seed",
                "source_type": FundingSourceType.INDUSTRY_SPONSORSHIP,
                "allocated_amount_paise": 10_000,
            },
            format="json",
        )
        assert r_g_nonstrict.status_code == 201
        g_ns_id = uuid.UUID(r_g_nonstrict.json()["id"])
        ns_tx_url = f"/api/v1/researchops/funding/{g_ns_id}/transactions/"

        with tenant_context(tenant_a.id):
            pre_tx_cnt = FundingTransaction.objects.for_tenant(tenant_a.id).count()
        with patch(
            "apps.audit.services.AuditService.log_tenant_event",
            side_effect=RuntimeError("simulated crash before commit"),
        ):
            r_crash = c_coord.post(
                ns_tx_url,
                {
                    "transaction_type": FundingTransactionType.DISBURSEMENT,
                    "budget_head": "GENERAL",
                    "amount_paise": 10_000,
                    "transaction_date": "2026-12-11",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m55-crash-retry-key",
            )
            assert r_crash.status_code == 500
        with tenant_context(tenant_a.id):
            assert (
                FundingTransaction.objects.for_tenant(tenant_a.id).count() == pre_tx_cnt
            )
            assert (
                ResearchFunding.objects.for_tenant(tenant_a.id).get(id=g_ns_id).status
                == ResearchFundingStatus.SANCTIONED
            )

        # Retry immediately after crash succeeds without poisoning key
        r_recover = c_coord.post(
            ns_tx_url,
            {
                "transaction_type": FundingTransactionType.DISBURSEMENT,
                "budget_head": "GENERAL",
                "amount_paise": 10_000,
                "transaction_date": "2026-12-11",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m55-crash-retry-key",
        )
        assert r_recover.status_code == 201
        assert r_recover.get("X-Idempotent-Replay") is None

        # Non-strict mode warning
        with override_settings(RESEARCHOPS_FUNDING_STRICT_BUDGET=False):
            r_warn = c_coord.post(
                ns_tx_url,
                {
                    "transaction_type": FundingTransactionType.EXPENDITURE,
                    "budget_head": "EQUIPMENT",
                    "amount_paise": 15_000,
                    "transaction_date": "2026-12-11",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m55-nonstrict-warn",
            )
            assert r_warn.status_code == 201
            assert r_warn.json()["balance"]["remaining_allocated_paise"] == -5_000
            assert len(r_warn.json()["warnings"]) == 1
            assert r_warn.json()["grant_status"] == ResearchFundingStatus.EXHAUSTED

        # ------------------------------------------------------------------
        # 4. PostgreSQL 16 Immutability (ORM + REVOKE + Trigger) & FORCE RLS
        # ------------------------------------------------------------------
        with tenant_context(tenant_a.id):
            sample_tx = FundingTransaction.objects.for_tenant(tenant_a.id).first()
            assert sample_tx is not None
            with pytest.raises(AppendOnlyViolationError):
                sample_tx.delete()
            with pytest.raises(AppendOnlyViolationError):
                FundingTransaction.objects.for_tenant(tenant_a.id).update(
                    amount_paise=1
                )
            with (
                pytest.raises(DatabaseError),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute(
                    "UPDATE funding_transactions SET amount_paise = 1 WHERE id = %s;",
                    [str(sample_tx.id)],
                )
            with (
                pytest.raises(DatabaseError),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute(
                    "DELETE FROM funding_transactions WHERE id = %s;",
                    [str(sample_tx.id)],
                )
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(resource_id=g1_id)
                .count()
                == 7
            )

        with pytest.raises(TenantContextMissingError):
            ResearchFunding.objects.count()
        with pytest.raises(TenantContextMissingError):
            FundingTransaction.objects.count()
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM funding_transactions;")
            assert cursor.fetchone()[0] == 0

        # ------------------------------------------------------------------
        # 5. PG16 Barrier Concurrency: Duplicate Key + Competing Overdraft
        # ------------------------------------------------------------------
        r_g_conc = c_coord.post(
            f"/api/v1/researchops/projects/{p_ece.id}/funding/",
            {
                "funding_agency": "Concurrency Grant",
                "source_type": FundingSourceType.GOVERNMENT_GRANT,
                "allocated_amount_paise": 100_000,
            },
            format="json",
        )
        assert r_g_conc.status_code == 201
        g_conc_id = uuid.UUID(r_g_conc.json()["id"])
        conc_url = f"/api/v1/researchops/funding/{g_conc_id}/transactions/"

        dup_barrier = threading.Barrier(4)

        def _dup_worker() -> tuple[int, str | None]:
            try:
                dup_barrier.wait(timeout=15)
                cli = _auth_client_for_member(
                    user=u_coord,
                    tenant_id=tenant_a.id,
                    membership=m_coord,
                    mfa_verified=False,
                )
                r = cli.post(
                    conc_url,
                    {
                        "transaction_type": FundingTransactionType.DISBURSEMENT,
                        "budget_head": "GENERAL",
                        "amount_paise": 100_000,
                        "transaction_date": "2026-12-11",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="m55-barrier-dup-disb",
                )
                return r.status_code, r.get("X-Idempotent-Replay")
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            dup_results = [
                f.result(timeout=30)
                for f in [pool.submit(_dup_worker) for _ in range(4)]
            ]
        assert all(st == 201 for st, _ in dup_results)
        assert sum(1 for _, rep in dup_results if rep is None) == 1
        assert sum(1 for _, rep in dup_results if rep == "true") == 3

        race_barrier = threading.Barrier(3)

        def _spend_worker(idx: int) -> int:
            try:
                race_barrier.wait(timeout=15)
                cli = _auth_client_for_member(
                    user=u_owner if idx == 0 else u_coord,
                    tenant_id=tenant_a.id,
                    membership=m_owner if idx == 0 else m_coord,
                    mfa_verified=(idx == 0),
                )
                r = cli.post(
                    conc_url,
                    {
                        "transaction_type": FundingTransactionType.EXPENDITURE,
                        "budget_head": "EQUIPMENT",
                        "amount_paise": 60_000,
                        "transaction_date": "2026-12-11",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"m55-race-spend-{idx}",
                )
                return r.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=3) as pool:
            spend_statuses = sorted(
                f.result(timeout=30)
                for f in [pool.submit(_spend_worker, i) for i in range(3)]
            )
        assert spend_statuses == [201, 400, 400]

        with tenant_context(tenant_a.id):
            assert (
                FundingTransaction.objects.for_tenant(tenant_a.id)
                .filter(research_funding_id=g_conc_id)
                .count()
                == 2
            )

        # Same Idempotency-Key string reused safely across two distinct grants
        r_cross_g1 = c_coord.post(
            conc_url,
            {
                "transaction_type": FundingTransactionType.DISBURSEMENT,
                "budget_head": "GENERAL",
                "amount_paise": 1_000,
                "transaction_date": "2026-12-11",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m55-cross-grant-key",
        )
        r_cross_g2 = c_campus2.post(
            f"/api/v1/researchops/funding/{g_cse_id}/transactions/",
            {
                "transaction_type": FundingTransactionType.DISBURSEMENT,
                "budget_head": "GENERAL",
                "amount_paise": 2_000,
                "transaction_date": "2026-12-11",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m55-cross-grant-key",
        )
        assert r_cross_g1.status_code == 201
        assert r_cross_g1.get("X-Idempotent-Replay") is None
        assert r_cross_g2.status_code == 201
        assert r_cross_g2.get("X-Idempotent-Replay") is None
        assert r_cross_g1.json()["id"] != r_cross_g2.json()["id"]

        # ------------------------------------------------------------------
        # 6. Grace Subscription Guard & O(1) Constant Query-Count Regression
        # ------------------------------------------------------------------
        with platform_admin_db_context():
            Subscription.objects.filter(tenant_id=tenant_a.id).update(
                status=SubscriptionStatus.GRACE_PERIOD
            )
        invalidate_subscription_cache(tenant_id=tenant_a.id)
        try:
            assert (
                c_coord.get(
                    f"/api/v1/researchops/projects/{p_ece.id}/funding/"
                ).status_code
                == 200
            )
            assert c_coord.get(conc_url).status_code == 200
            assert (
                c_coord.post(
                    f"/api/v1/researchops/projects/{p_ece.id}/funding/",
                    {
                        "funding_agency": "Grace Blocked",
                        "source_type": FundingSourceType.GOVERNMENT_GRANT,
                        "allocated_amount_paise": 1000,
                    },
                    format="json",
                ).status_code
                == 403
            )
            assert (
                c_coord.post(
                    conc_url,
                    {
                        "transaction_type": FundingTransactionType.EXPENDITURE,
                        "budget_head": "TRAVEL",
                        "amount_paise": 1000,
                        "transaction_date": "2026-12-11",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="m55-grace-403",
                ).status_code
                == 403
            )

            with platform_admin_db_context():
                Subscription.objects.filter(tenant_id=tenant_a.id).update(
                    status=SubscriptionStatus.EXPIRED_RESTRICTED
                )
            invalidate_subscription_cache(tenant_id=tenant_a.id)
            assert (
                c_coord.get(
                    f"/api/v1/researchops/projects/{p_ece.id}/funding/"
                ).status_code
                == 200
            )
            assert (
                c_coord.post(
                    f"/api/v1/researchops/projects/{p_ece.id}/funding/",
                    {
                        "funding_agency": "Expired Blocked",
                        "source_type": FundingSourceType.GOVERNMENT_GRANT,
                        "allocated_amount_paise": 1000,
                    },
                    format="json",
                ).status_code
                == 403
            )
            assert (
                c_coord.post(
                    conc_url,
                    {
                        "transaction_type": FundingTransactionType.EXPENDITURE,
                        "budget_head": "TRAVEL",
                        "amount_paise": 1000,
                        "transaction_date": "2026-12-11",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="m55-expired-403",
                ).status_code
                == 403
            )
        finally:
            with platform_admin_db_context():
                Subscription.objects.filter(tenant_id=tenant_a.id).update(
                    status=SubscriptionStatus.ACTIVE
                )
            invalidate_subscription_cache(tenant_id=tenant_a.id)

        # Query-count regression: 1 grant vs 15 grants must run identical query count
        r_own_g1 = c_coord.post(
            f"/api/v1/researchops/projects/{p_own.id}/funding/",
            {
                "funding_agency": "Seed 0",
                "source_type": FundingSourceType.INTERNAL_INSTITUTION,
                "allocated_amount_paise": 10_000,
            },
            format="json",
        )
        assert r_own_g1.status_code == 201
        own_g1_id = uuid.UUID(r_own_g1.json()["id"])
        with CaptureQueriesContext(connection) as q_one:
            r_one = c_coord.get(
                f"/api/v1/researchops/projects/{p_own.id}/funding/?page_size=25"
            )
            assert r_one.status_code == 200
            assert r_one.json()["count"] == 1
        for k in range(1, 15):
            assert (
                c_coord.post(
                    f"/api/v1/researchops/projects/{p_own.id}/funding/",
                    {
                        "funding_agency": f"Seed {k}",
                        "source_type": FundingSourceType.INTERNAL_INSTITUTION,
                        "allocated_amount_paise": 10_000,
                    },
                    format="json",
                ).status_code
                == 201
            )
        with CaptureQueriesContext(connection) as q_many:
            r_many = c_coord.get(
                f"/api/v1/researchops/projects/{p_own.id}/funding/?page_size=25"
            )
            assert r_many.status_code == 200
            assert r_many.json()["count"] == 15
        assert len(q_many) == len(q_one)
        assert len(q_many) <= 22

        # Transaction list query count stays identical regardless of row count (1 vs 10)
        own_tx_url = f"/api/v1/researchops/funding/{own_g1_id}/transactions/"
        assert (
            c_coord.post(
                own_tx_url,
                {
                    "transaction_type": FundingTransactionType.DISBURSEMENT,
                    "budget_head": "GENERAL",
                    "amount_paise": 500,
                    "transaction_date": "2026-12-11",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m55-qbudget-tx-0",
            ).status_code
            == 201
        )
        with CaptureQueriesContext(connection) as q_tx_one:
            r_tx_one = c_coord.get(f"{own_tx_url}?page_size=25")
            assert r_tx_one.status_code == 200
            assert r_tx_one.json()["count"] == 1
        for idx in range(1, 10):
            assert (
                c_coord.post(
                    own_tx_url,
                    {
                        "transaction_type": FundingTransactionType.DISBURSEMENT,
                        "budget_head": "GENERAL",
                        "amount_paise": 500,
                        "transaction_date": "2026-12-11",
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"m55-qbudget-tx-{idx}",
                ).status_code
                == 201
            )
        with CaptureQueriesContext(connection) as q_tx_many:
            r_tx_many = c_coord.get(f"{own_tx_url}?page_size=25")
            assert r_tx_many.status_code == 200
            assert r_tx_many.json()["count"] == 10
        assert len(q_tx_many) == len(q_tx_one)
        assert len(q_tx_many) <= 22

        # ValidationDomainError direct sanity import reference
        _ = ValidationDomainError
        _ = c_owner

    def test_m55_pg16_project_funding_lock_serialization_and_deadlock_safety(
        self,
    ) -> None:
        """Prove PG16 parent-first locks, deadlock safety & rollback integrity."""
        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context():
            tenant_a = Tenant.objects.create(
                name=f"M55 Lock Univ {tag}",
                slug=f"m55-lock-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Lock Univ M55",
                billing_email=f"m55-lock-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.append(tenant_a.id)
        provision_subscription_for_tenant(
            tenant_id=tenant_a.id, initial_status=SubscriptionStatus.ACTIVE
        )

        u_owner = User.objects.create_user(
            email=f"m55-lock-owner-{tag}@labops.internal",
            password="UserM55Pass!2026",
            full_name="Lock Owner",
            mfa_enabled=True,
        )
        u_coord = User.objects.create_user(
            email=f"m55-lock-coord-{tag}@labops.internal",
            password="UserM55Pass!2026",
            full_name="Lock Coord",
            mfa_enabled=False,
        )
        self._cleanup_users.extend([u_owner.id, u_coord.id])

        with tenant_context(tenant_a.id):
            roles_a = seed_tenant_default_roles(tenant_id=tenant_a.id).roles_by_slug
            c1 = Campus.objects.create(
                tenant_id=tenant_a.id, name="Main", code="MAIN", is_default=True
            )
            d1 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="ECE", code="ECE"
            )
            m_owner = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_owner,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_owner.id,
                role_id=roles_a["institution_owner"].id,
            )
            m_coord = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_coord,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d1.id)],
                designation="Professor",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_coord.id,
                role_id=roles_a["research_coordinator"].id,
            )
            owner_scope = ScopeResolver(m_owner)
            coord_scope = ScopeResolver(m_coord)
            owner_perms = frozenset(
                {
                    "researchops.profiles.manage",
                    "researchops.projects.approve",
                    "researchops.projects.create",
                    "researchops.projects.update",
                    "researchops.projects.view",
                    "researchops.funding.manage",
                }
            )
            coord_perms = frozenset(
                {"researchops.projects.view", "researchops.funding.manage"}
            )

            def _mk_proj_grant(
                suffix: str, *, amount_paise: int = 100_000
            ) -> tuple[ResearchProject, ResearchFunding]:
                proj = create_research_project(
                    tenant_id=tenant_a.id,
                    department_id=d1.id,
                    project_code=f"RP-LOCK-{suffix}-{tag}",
                    title=f"Lock Project {suffix}",
                    project_type=ResearchProjectType.STUDENT_PROJECT,
                    status=ResearchProjectStatus.IN_PROGRESS,
                    scope=owner_scope,
                    caller_permissions=owner_perms,
                    actor_user_id=u_owner.id,
                    actor_membership_id=m_owner.id,
                ).project
                grant = create_research_funding(
                    tenant_id=tenant_a.id,
                    project_id=proj.id,
                    funding_agency=f"Agency {suffix}",
                    source_type=FundingSourceType.GOVERNMENT_GRANT,
                    allocated_amount_paise=amount_paise,
                    scope=coord_scope,
                    caller_permissions=coord_perms,
                    actor_user_id=u_coord.id,
                    actor_membership_id=m_coord.id,
                )
                return proj, grant

            proj_a, grant_a = _mk_proj_grant("A")
            proj_b, grant_b = _mk_proj_grant("B")
            proj_c, grant_c = _mk_proj_grant("C")
            proj_d, grant_d = _mk_proj_grant("D", amount_paise=50_000)
            proj_e, grant_e = _mk_proj_grant("E", amount_paise=50_000)

        def _idem(suffix: str) -> dict[str, str]:
            return {"HTTP_IDEMPOTENCY_KEY": f"m55-{tag}-{suffix}"}

        # ------------------------------------------------------------------
        # Test A — Cancellation holds ResearchProject FOR UPDATE first;
        # ledger transaction waits for lock, then observes CANCELLED -> 409.
        # ------------------------------------------------------------------
        a_locked = threading.Event()
        release_a = threading.Event()
        b_about_to_lock = threading.Event()
        b_finished = threading.Event()
        b_lock_flags: list[bool] = []
        a_commit_ts: list[float] = []
        b_finish_ts: list[float] = []
        a_worker_exc: list[BaseException] = []
        b_worker_exc: list[BaseException] = []

        from apps.researchops.services.access import (
            get_project_for_scope as orig_get_project_for_scope,
        )

        orig_audit_log = AuditService.log_tenant_event

        def _spy_cancel_audit(*args: Any, **kwargs: Any) -> Any:
            res = orig_audit_log(*args, **kwargs)
            if (
                kwargs.get("action") == "researchops.project_status_changed"
                and kwargs.get("resource_id") == proj_a.id
            ):
                a_locked.set()
                if not release_a.wait(timeout=15):
                    raise TimeoutError("Test A release_a timed out")
                a_commit_ts.append(time.monotonic())
            return res

        def _spy_funding_lock(*args: Any, **kwargs: Any) -> Any:
            if (
                kwargs.get("project_id") == proj_a.id
                and kwargs.get("lock_for_update") is True
            ):
                b_lock_flags.append(True)
                b_about_to_lock.set()
            return orig_get_project_for_scope(*args, **kwargs)

        def _worker_a_cancel() -> str:
            try:
                with tenant_context(tenant_a.id):
                    res = transition_research_project_status(
                        tenant_id=tenant_a.id,
                        project_id=proj_a.id,
                        to_status=ResearchProjectStatus.CANCELLED,
                        remarks="Test A cancel first",
                        scope=owner_scope,
                        caller_permissions=owner_perms,
                        actor_user_id=u_owner.id,
                        actor_membership_id=m_owner.id,
                    )
                    return res.project.status
            except BaseException as exc:
                a_worker_exc.append(exc)
                a_locked.set()
                raise
            finally:
                connections.close_all()

        def _worker_a_funding_http() -> int:
            try:
                cli = _auth_client_for_member(
                    user=u_coord,
                    tenant_id=tenant_a.id,
                    membership=m_coord,
                    mfa_verified=False,
                )
                r = cli.post(
                    f"/api/v1/researchops/funding/{grant_a.id}/transactions/",
                    {
                        "transaction_type": FundingTransactionType.DISBURSEMENT,
                        "budget_head": "EQUIPMENT",
                        "amount_paise": 25_000,
                        "transaction_date": "2026-12-11",
                    },
                    format="json",
                    **_idem("a1"),
                )
                return r.status_code
            except BaseException as exc:
                b_worker_exc.append(exc)
                b_about_to_lock.set()
                raise
            finally:
                b_finish_ts.append(time.monotonic())
                b_finished.set()
                connections.close_all()

        with (
            patch(
                "apps.researchops.services.projects.AuditService.log_tenant_event",
                side_effect=_spy_cancel_audit,
            ),
            patch(
                "apps.researchops.services.funding.get_project_for_scope",
                side_effect=_spy_funding_lock,
            ),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            try:
                fut_a_cancel = pool.submit(_worker_a_cancel)
                assert a_locked.wait(timeout=15)
                assert not a_worker_exc, a_worker_exc
                fut_a_tx = pool.submit(_worker_a_funding_http)
                assert b_about_to_lock.wait(timeout=15)
                assert not b_worker_exc, b_worker_exc
                assert b_lock_flags == [True]
                # Must stay blocked in PG while cancellation holds project FOR UPDATE
                assert not b_finished.wait(timeout=0.5)
            finally:
                release_a.set()
            assert fut_a_cancel.result(timeout=20) == ResearchProjectStatus.CANCELLED
            assert fut_a_tx.result(timeout=20) == 409

        assert b_finish_ts and a_commit_ts and b_finish_ts[0] >= a_commit_ts[0]
        with tenant_context(tenant_a.id):
            assert (
                ResearchProject.objects.for_tenant(tenant_a.id).get(id=proj_a.id).status
                == ResearchProjectStatus.CANCELLED
            )
            assert (
                FundingTransaction.objects.for_tenant(tenant_a.id)
                .filter(research_funding_id=grant_a.id)
                .count()
                == 0
            )
            assert (
                ResearchFunding.objects.for_tenant(tenant_a.id)
                .get(id=grant_a.id)
                .status
                == ResearchFundingStatus.SANCTIONED
            )
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    resource_id=grant_a.id,
                    action=FUNDING_AUDIT_ACTION_TRANSACTION_RECORDED,
                )
                .count()
                == 0
            )
            assert (
                IdempotencyRecord.objects.for_tenant(tenant_a.id)
                .filter(idempotency_key=f"m55-{tag}-a1")
                .count()
                == 0
            )

        # ------------------------------------------------------------------
        # Test B — Funding tx acquires ResearchProject + ResearchFunding locks
        # first; concurrent cancellation waits until commit, then proceeds.
        # ------------------------------------------------------------------
        b1_locked = threading.Event()
        b1_release = threading.Event()
        b2_about_to_lock = threading.Event()
        b2_finished = threading.Event()
        b1_commit_ts: list[float] = []
        b2_finish_ts: list[float] = []
        b1_worker_exc: list[BaseException] = []
        b2_worker_exc: list[BaseException] = []

        def _spy_funding_audit(*args: Any, **kwargs: Any) -> Any:
            res = orig_audit_log(*args, **kwargs)
            if (
                kwargs.get("action") == FUNDING_AUDIT_ACTION_TRANSACTION_RECORDED
                and kwargs.get("resource_id") == grant_b.id
            ):
                b1_locked.set()
                if not b1_release.wait(timeout=15):
                    raise TimeoutError("Test B b1_release timed out")
                b1_commit_ts.append(time.monotonic())
            return res

        def _spy_proj_lock(*args: Any, **kwargs: Any) -> Any:
            if (
                kwargs.get("project_id") == proj_b.id
                and kwargs.get("lock_for_update") is True
            ):
                b2_about_to_lock.set()
            return orig_get_project_for_scope(*args, **kwargs)

        def _worker_b_funding_http() -> tuple[int, dict[str, Any]]:
            try:
                cli = _auth_client_for_member(
                    user=u_coord,
                    tenant_id=tenant_a.id,
                    membership=m_coord,
                    mfa_verified=False,
                )
                r = cli.post(
                    f"/api/v1/researchops/funding/{grant_b.id}/transactions/",
                    {
                        "transaction_type": FundingTransactionType.DISBURSEMENT,
                        "budget_head": "GENERAL",
                        "amount_paise": 50_000,
                        "transaction_date": "2026-12-11",
                    },
                    format="json",
                    **_idem("b1"),
                )
                return r.status_code, r.json()
            except BaseException as exc:
                b1_worker_exc.append(exc)
                b1_locked.set()
                raise
            finally:
                connections.close_all()

        def _worker_b_cancel() -> str:
            try:
                with tenant_context(tenant_a.id):
                    res = transition_research_project_status(
                        tenant_id=tenant_a.id,
                        project_id=proj_b.id,
                        to_status=ResearchProjectStatus.CANCELLED,
                        remarks="Test B cancel second",
                        scope=owner_scope,
                        caller_permissions=owner_perms,
                        actor_user_id=u_owner.id,
                        actor_membership_id=m_owner.id,
                    )
                    return res.project.status
            except BaseException as exc:
                b2_worker_exc.append(exc)
                b2_about_to_lock.set()
                raise
            finally:
                b2_finish_ts.append(time.monotonic())
                b2_finished.set()
                connections.close_all()

        with (
            patch(
                "apps.researchops.services.funding.AuditService.log_tenant_event",
                side_effect=_spy_funding_audit,
            ),
            patch(
                "apps.researchops.services.projects.get_project_for_scope",
                side_effect=_spy_proj_lock,
            ),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            try:
                fut_b_tx = pool.submit(_worker_b_funding_http)
                assert b1_locked.wait(timeout=15)
                assert not b1_worker_exc, b1_worker_exc
                fut_b_cancel = pool.submit(_worker_b_cancel)
                assert b2_about_to_lock.wait(timeout=15)
                assert not b2_worker_exc, b2_worker_exc
                # Cancellation must block on ResearchProject lock held by funding tx
                assert not b2_finished.wait(timeout=0.5)
            finally:
                b1_release.set()
            tx_status, tx_body = fut_b_tx.result(timeout=20)
            assert tx_status == 201
            assert tx_body["grant_status"] == ResearchFundingStatus.ACTIVE
            assert fut_b_cancel.result(timeout=20) == ResearchProjectStatus.CANCELLED

        assert b2_finish_ts and b1_commit_ts and b2_finish_ts[0] >= b1_commit_ts[0]
        with tenant_context(tenant_a.id):
            assert (
                FundingTransaction.objects.for_tenant(tenant_a.id)
                .filter(research_funding_id=grant_b.id)
                .count()
                == 1
            )
            assert (
                ResearchFunding.objects.for_tenant(tenant_a.id)
                .get(id=grant_b.id)
                .status
                == ResearchFundingStatus.ACTIVE
            )
            assert (
                ResearchProject.objects.for_tenant(tenant_a.id).get(id=proj_b.id).status
                == ResearchProjectStatus.CANCELLED
            )
            assert (
                ProjectStatusHistory.objects.for_tenant(tenant_a.id)
                .filter(
                    research_project_id=proj_b.id,
                    to_status=ResearchProjectStatus.CANCELLED,
                )
                .count()
                == 1
            )

        # Follow-up tx after Test B's committed cancellation fails 409 cleanly
        c_coord = _auth_client_for_member(
            user=u_coord, tenant_id=tenant_a.id, membership=m_coord, mfa_verified=False
        )
        assert (
            c_coord.post(
                f"/api/v1/researchops/funding/{grant_b.id}/transactions/",
                {
                    "transaction_type": FundingTransactionType.EXPENDITURE,
                    "budget_head": "TRAVEL",
                    "amount_paise": 5_000,
                    "transaction_date": "2026-12-11",
                },
                format="json",
                **_idem("b2"),
            ).status_code
            == 409
        )

        # ------------------------------------------------------------------
        # Test C — Mixed concurrent lifecycle + funding + locked read stress
        # test: zero PG deadlocks and consistent post-race invariants.
        # ------------------------------------------------------------------
        assert (
            c_coord.post(
                f"/api/v1/researchops/funding/{grant_c.id}/transactions/",
                {
                    "transaction_type": FundingTransactionType.DISBURSEMENT,
                    "budget_head": "GENERAL",
                    "amount_paise": 100_000,
                    "transaction_date": "2026-12-11",
                },
                format="json",
                **_idem("c0"),
            ).status_code
            == 201
        )
        c_barrier = threading.Barrier(6)

        def _worker_c(role_idx: int) -> str:
            try:
                c_barrier.wait(timeout=15)
                if role_idx in (0, 1, 2):
                    cli = _auth_client_for_member(
                        user=u_coord,
                        tenant_id=tenant_a.id,
                        membership=m_coord,
                        mfa_verified=False,
                    )
                    tx_map = {
                        0: (FundingTransactionType.DISBURSEMENT, 20_000, "cd"),
                        1: (FundingTransactionType.EXPENDITURE, 30_000, "ce"),
                        2: (FundingTransactionType.REFUND, 10_000, "cr"),
                    }
                    ttype, amt, key = tx_map[role_idx]
                    r = cli.post(
                        f"/api/v1/researchops/funding/{grant_c.id}/transactions/",
                        {
                            "transaction_type": ttype,
                            "budget_head": "GENERAL",
                            "amount_paise": amt,
                            "transaction_date": "2026-12-11",
                        },
                        format="json",
                        **_idem(key),
                    )
                    assert r.status_code in {201, 400, 409}
                    return f"tx-{role_idx}:{r.status_code}"
                if role_idx == 3:
                    with tenant_context(tenant_a.id):
                        try:
                            create_research_funding(
                                tenant_id=tenant_a.id,
                                project_id=proj_c.id,
                                funding_agency="Concurrent Extra Grant",
                                source_type=FundingSourceType.INTERNAL_INSTITUTION,
                                allocated_amount_paise=25_000,
                                scope=coord_scope,
                                caller_permissions=coord_perms,
                                actor_user_id=u_coord.id,
                                actor_membership_id=m_coord.id,
                            )
                            return "alloc:201"
                        except InvalidStateTransitionError:
                            return "alloc:409"
                if role_idx == 4:
                    with tenant_context(tenant_a.id):
                        transition_research_project_status(
                            tenant_id=tenant_a.id,
                            project_id=proj_c.id,
                            to_status=ResearchProjectStatus.CANCELLED,
                            remarks="Test C concurrent cancel",
                            scope=owner_scope,
                            caller_permissions=owner_perms,
                            actor_user_id=u_owner.id,
                            actor_membership_id=m_owner.id,
                        )
                        return "cancel:ok"
                with tenant_context(tenant_a.id), transaction.atomic():
                    bal = get_funding_balance_summary(
                        tenant_id=tenant_a.id,
                        funding_id=grant_c.id,
                        scope=coord_scope,
                        caller_permissions=frozenset(FUNDING_VIEW_PERMISSIONS),
                        lock_for_update=True,
                    )
                    assert bal.allocated_amount_paise == 100_000
                    return "bal:ok"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=6) as pool:
            c_outcomes = [
                f.result(timeout=30)
                for f in [pool.submit(_worker_c, i) for i in range(6)]
            ]
        assert "cancel:ok" in c_outcomes
        assert "bal:ok" in c_outcomes

        with tenant_context(tenant_a.id):
            assert (
                ResearchProject.objects.for_tenant(tenant_a.id).get(id=proj_c.id).status
                == ResearchProjectStatus.CANCELLED
            )
            fresh_grant_c = ResearchFunding.objects.for_tenant(tenant_a.id).get(
                id=grant_c.id
            )
            bal_c = compute_funding_balance_summary(
                tenant_id=tenant_a.id, funding=fresh_grant_c
            )
            assert bal_c.remaining_allocated_paise >= 0
            assert bal_c.cash_in_hand_paise >= 0
            tx_c_cnt = (
                FundingTransaction.objects.for_tenant(tenant_a.id)
                .filter(research_funding_id=grant_c.id)
                .count()
            )
            audit_c_cnt = (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    resource_id=grant_c.id,
                    action=FUNDING_AUDIT_ACTION_TRANSACTION_RECORDED,
                )
                .count()
            )
            assert tx_c_cnt == audit_c_cnt

        # ------------------------------------------------------------------
        # Test D — Rollback after acquiring locks leaves DB & grant status
        # completely clean and unpoisoned for immediate retry.
        # ------------------------------------------------------------------
        with patch(
            "apps.audit.services.AuditService.log_tenant_event",
            side_effect=RuntimeError("simulated post-lock failure"),
        ):
            r_fail = c_coord.post(
                f"/api/v1/researchops/funding/{grant_d.id}/transactions/",
                {
                    "transaction_type": FundingTransactionType.EXPENDITURE,
                    "budget_head": "CONSUMABLES",
                    "amount_paise": 50_000,
                    "transaction_date": "2026-12-11",
                },
                format="json",
                **_idem("d1"),
            )
            assert r_fail.status_code == 500
            with tenant_context(tenant_a.id), pytest.raises(RuntimeError):
                record_funding_transaction(
                    tenant_id=tenant_a.id,
                    funding_id=grant_d.id,
                    transaction_type=FundingTransactionType.DISBURSEMENT,
                    budget_head="GENERAL",
                    amount_paise=50_000,
                    transaction_date=date(2026, 12, 11),
                    scope=coord_scope,
                    caller_permissions=coord_perms,
                    actor_user_id=u_coord.id,
                    actor_membership_id=m_coord.id,
                )

        with tenant_context(tenant_a.id):
            assert (
                FundingTransaction.objects.for_tenant(tenant_a.id)
                .filter(research_funding_id=grant_d.id)
                .count()
                == 0
            )
            assert (
                ResearchFunding.objects.for_tenant(tenant_a.id)
                .get(id=grant_d.id)
                .status
                == ResearchFundingStatus.SANCTIONED
            )
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    resource_id=grant_d.id,
                    action=FUNDING_AUDIT_ACTION_TRANSACTION_RECORDED,
                )
                .count()
                == 0
            )
            assert (
                IdempotencyRecord.objects.for_tenant(tenant_a.id)
                .filter(idempotency_key=f"m55-{tag}-d1")
                .count()
                == 0
            )

        r_retry_ok = c_coord.post(
            f"/api/v1/researchops/funding/{grant_d.id}/transactions/",
            {
                "transaction_type": FundingTransactionType.DISBURSEMENT,
                "budget_head": "GENERAL",
                "amount_paise": 50_000,
                "transaction_date": "2026-12-11",
            },
            format="json",
            **_idem("d1"),
        )
        assert r_retry_ok.status_code == 201
        assert r_retry_ok.get("X-Idempotent-Replay") is None
        assert r_retry_ok.json()["grant_status"] == ResearchFundingStatus.ACTIVE

        # ------------------------------------------------------------------
        # Test E — Concurrent identical/mismatched Idempotency-Key race under
        # locked parent-first path writes exactly one ledger transaction row.
        # ------------------------------------------------------------------
        e_barrier = threading.Barrier(4)

        def _worker_e(amt: int) -> tuple[int, str | None]:
            try:
                e_barrier.wait(timeout=15)
                cli = _auth_client_for_member(
                    user=u_coord,
                    tenant_id=tenant_a.id,
                    membership=m_coord,
                    mfa_verified=False,
                )
                r = cli.post(
                    f"/api/v1/researchops/funding/{grant_e.id}/transactions/",
                    {
                        "transaction_type": FundingTransactionType.DISBURSEMENT,
                        "budget_head": "GENERAL",
                        "amount_paise": amt,
                        "transaction_date": "2026-12-11",
                    },
                    format="json",
                    **_idem("e1"),
                )
                return r.status_code, r.get("X-Idempotent-Replay")
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            e_results = [
                f.result(timeout=30)
                for f in [
                    pool.submit(_worker_e, amt)
                    for amt in (10_000, 10_000, 10_000, 15_000)
                ]
            ]
        assert sum(1 for st, rep in e_results if st == 201 and rep is None) == 1
        assert all(st in {201, 422} for st, _ in e_results)
        with tenant_context(tenant_a.id):
            assert (
                FundingTransaction.objects.for_tenant(tenant_a.id)
                .filter(research_funding_id=grant_e.id)
                .count()
                == 1
            )
            assert (
                IdempotencyRecord.objects.for_tenant(tenant_a.id)
                .filter(idempotency_key=f"m55-{tag}-e1")
                .count()
                == 1
            )
            _ = proj_e
