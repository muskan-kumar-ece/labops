"""Real PG16 Workflow A connected acceptance & quota rollback tests (FND-P77-01/03)."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.db import connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.audit.models import AuditLog
from apps.billing.models import IdempotencyRecord
from apps.core.models import generate_uuid7
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.industryops.enums import (
    CollaborationOutcomeType,
    CompanyStatus,
    MouStatus,
    SponsoredProjectStatus,
)
from apps.industryops.models import (
    CollaborationOutcome,
    Company,
    MouAgreement,
    SponsoredProject,
)
from apps.labops.enums import (
    AssetOperationalStatus,
    BookingResourceType,
    StockTransactionType,
)
from apps.labops.models import (
    Asset,
    AssetCategory,
    Booking,
    Consumable,
    InventoryBalance,
    InventoryCategory,
    InventoryLocation,
    Laboratory,
    LaboratoryType,
    StockTransaction,
)
from apps.notifications.models import Notification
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
from apps.outbox.models import OutboxEvent, OutboxProcessingStatus
from apps.outbox.services import dispatch_outbox_batch
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.models import MembershipRole
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.enums import (
    IncubationStage,
    PatentStatus,
    ResearchMilestoneStatus,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.models import (
    FacultyProfile,
    Patent,
    ResearchMilestone,
    ResearchProject,
    StudentProfile,
)
from apps.subscriptions.models import (
    EntitlementKey,
    SubscriptionEntitlement,
    SubscriptionStatus,
)
from apps.subscriptions.services import provision_subscription_for_tenant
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
            user_agent="pytest-p77-workflow-a",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase7P77WorkflowAPostgres(TransactionTestCase):
    """Connected Workflow A acceptance & quota rollback verification on PG16."""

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
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            OutboxEvent.objects.using("platform_admin").filter(
                processing_status__in=(
                    OutboxProcessingStatus.PENDING,
                    OutboxProcessingStatus.FAILED,
                    OutboxProcessingStatus.PROCESSING,
                )
            ).update(
                processing_status=OutboxProcessingStatus.PROCESSED,
                processed_at=timezone.now(),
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
        self,
        *,
        suffix: str,
        max_research_projects: int = 10,
        max_student_projects: int = 10,
        max_innovation_projects: int = 10,
        max_staff_users: int = 25,
    ) -> dict[str, Any]:
        with platform_admin_db_context():
            tenant = Tenant.objects.create(
                name=f"P77 WFA Inst {suffix}",
                slug=f"p77-wfa-{suffix}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name=f"P77 WFA Trust {suffix}",
                billing_email=f"billing-p77wfa-{suffix}@labops.internal",
                timezone="Asia/Kolkata",
                status=TenantStatus.ACTIVE,
            )
            users: dict[str, User] = {}
            for tag in (
                "iro",
                "hod_d1",
                "fac_d1",
                "fac_d2",
                "lab_tech",
                "own_d1",
            ):
                u = User.objects.create_user(
                    email=f"{tag}-{suffix}@labops.internal",
                    password="StrongPassword!123",
                    full_name=f"P77 {tag.upper()} {suffix}",
                    status=UserStatus.ACTIVE,
                )
                users[tag] = u
                self._cleanup_users.append(u.id)
        self._cleanup_tenants.append(tenant.id)

        provision_subscription_for_tenant(
            tenant_id=tenant.id,
            initial_status=SubscriptionStatus.ACTIVE,
            limits_override={
                EntitlementKey.MAX_STAFF_USERS: max_staff_users,
                EntitlementKey.MAX_LABORATORIES: 20,
                EntitlementKey.MAX_ASSETS: 50,
                EntitlementKey.MAX_COMPANIES: 50,
                EntitlementKey.MAX_RESEARCH_PROJECTS: max_research_projects,
                EntitlementKey.MAX_STUDENT_PROJECTS: max_student_projects,
                EntitlementKey.MAX_INNOVATION_PROJECTS: max_innovation_projects,
            },
        )

        with tenant_context(tenant.id):
            roles = seed_tenant_default_roles(tenant_id=tenant.id).roles_by_slug
            c1 = Campus.objects.create(
                tenant_id=tenant.id,
                name="North Tech Campus",
                code=f"NC{suffix[:4].upper()}",
                is_default=True,
            )
            c2 = Campus.objects.create(
                tenant_id=tenant.id,
                name="South Science Campus",
                code=f"SC{suffix[:4].upper()}",
            )
            d1 = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                name="IoT & Embedded Systems",
                code=f"IOT{suffix[:3].upper()}",
            )
            d2 = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=c2.id,
                name="Biotechnology",
                code=f"BIO{suffix[:3].upper()}",
            )

            def _mk_member(
                tag: str,
                *,
                role_slug: str,
                scope_level: str,
                cid: uuid.UUID,
                did: uuid.UUID,
            ) -> Membership:
                m = Membership.objects.create(
                    tenant_id=tenant.id,
                    user=users[tag],
                    employee_code=f"{tag.upper()}-{suffix[:6]}",
                    primary_campus_id=cid,
                    primary_department_id=did,
                    scope_level=scope_level,
                    scoped_campus_ids=(
                        [] if scope_level == ScopeLevel.TENANT else [str(cid)]
                    ),
                    scoped_department_ids=(
                        [str(did)]
                        if scope_level in (ScopeLevel.DEPARTMENT, ScopeLevel.OWNED_ONLY)
                        else []
                    ),
                )
                MembershipRole.objects.create(
                    tenant_id=tenant.id,
                    membership_id=m.id,
                    role_id=roles[role_slug].id,
                )
                return cast(Membership, m)

            m_iro = _mk_member(
                "iro",
                role_slug="industry_relations_officer",
                scope_level=ScopeLevel.TENANT,
                cid=c1.id,
                did=d1.id,
            )
            m_hod = _mk_member(
                "hod_d1",
                role_slug="department_head",
                scope_level=ScopeLevel.DEPARTMENT,
                cid=c1.id,
                did=d1.id,
            )
            m_fac_d1 = _mk_member(
                "fac_d1",
                role_slug="faculty_member",
                scope_level=ScopeLevel.DEPARTMENT,
                cid=c1.id,
                did=d1.id,
            )
            m_fac_d2 = _mk_member(
                "fac_d2",
                role_slug="faculty_member",
                scope_level=ScopeLevel.DEPARTMENT,
                cid=c2.id,
                did=d2.id,
            )
            m_tech = _mk_member(
                "lab_tech",
                role_slug="lab_technician",
                scope_level=ScopeLevel.DEPARTMENT,
                cid=c1.id,
                did=d1.id,
            )
            m_own = _mk_member(
                "own_d1",
                role_slug="auditor",
                scope_level=ScopeLevel.OWNED_ONLY,
                cid=c1.id,
                did=d1.id,
            )
            FacultyProfile.objects.create(
                tenant_id=tenant.id,
                membership_id=m_fac_d1.id,
                campus_id=c1.id,
                department_id=d1.id,
                designation="Associate Professor",
                highest_qualification="Ph.D.",
                research_areas=["Embedded Systems", "IoT"],
            )

            lab_type = LaboratoryType.objects.create(
                tenant_id=tenant.id,
                code=f"LTP{suffix[:4]}",
                name="Electronics Lab",
            )
            asset_cat = AssetCategory.objects.create(
                tenant_id=tenant.id,
                code=f"CAT{suffix[:4]}",
                name="Oscilloscopes",
            )
            lab = Laboratory.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_type_id=lab_type.id,
                name="IoT Hardware Bench",
                code=f"IOTL{suffix[:4]}",
                incharge_membership_id=m_hod.id,
            )
            asset = Asset.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab.id,
                category_id=asset_cat.id,
                asset_code=f"OSC-{suffix[:4]}",
                name="Mixed Signal Oscilloscope",
                operational_status=AssetOperationalStatus.ACTIVE,
                qr_identifier=f"QR-WFA-{suffix}",
                created_by_membership_id=m_hod.id,
            )
            inv_cat = InventoryCategory.objects.create(
                tenant_id=tenant.id, code=f"IC{suffix[:4]}", name="Sensor Modules"
            )
            inv_loc = InventoryLocation.objects.create(
                tenant_id=tenant.id,
                campus_id=c1.id,
                department_id=d1.id,
                laboratory_id=lab.id,
                code=f"LOC-{suffix[:4]}",
                name="Embedded Crib",
            )
            consumable = Consumable.objects.create(
                tenant_id=tenant.id,
                category_id=inv_cat.id,
                sku=f"ESP32-{suffix[:4]}",
                name="ESP32-S3 Telemetry Node",
                unit_of_measure="UNITS",
                minimum_threshold=Decimal("2.000"),
            )
            InventoryBalance.objects.create(
                tenant_id=tenant.id,
                consumable_id=consumable.id,
                location_id=inv_loc.id,
                current_quantity=Decimal("20.000"),
            )

        return {
            "tenant": tenant,
            "campuses": (c1, c2),
            "depts": (d1, d2),
            "users": users,
            "memberships": {
                "iro": m_iro,
                "hod_d1": m_hod,
                "fac_d1": m_fac_d1,
                "fac_d2": m_fac_d2,
                "lab_tech": m_tech,
                "own_d1": m_own,
            },
            "lab": lab,
            "asset": asset,
            "inv_loc": inv_loc,
            "consumable": consumable,
        }

    def test_p77_workflow_a_connected_faculty_and_student_paths_rbac_and_rls(
        self,
    ) -> None:
        """Exercise connected 4-module Workflow A + STUDENT_PROJECT path on PG16."""
        tag = generate_uuid7().hex[:8]
        s1 = self._seed_tenant(suffix=f"t1-{tag}")
        s2 = self._seed_tenant(suffix=f"t2-{tag}")
        t1: Tenant = s1["tenant"]
        t2: Tenant = s2["tenant"]
        c1, _ = s1["campuses"]
        d1, _ = s1["depts"]
        mems = s1["memberships"]
        users = s1["users"]

        c_iro = _auth_client_for_member(
            user=users["iro"], tenant_id=t1.id, membership=mems["iro"]
        )
        c_hod = _auth_client_for_member(
            user=users["hod_d1"], tenant_id=t1.id, membership=mems["hod_d1"]
        )
        c_fac = _auth_client_for_member(
            user=users["fac_d1"], tenant_id=t1.id, membership=mems["fac_d1"]
        )
        c_fac_d2 = _auth_client_for_member(
            user=users["fac_d2"], tenant_id=t1.id, membership=mems["fac_d2"]
        )
        c_tech = _auth_client_for_member(
            user=users["lab_tech"], tenant_id=t1.id, membership=mems["lab_tech"]
        )
        c_own = _auth_client_for_member(
            user=users["own_d1"], tenant_id=t1.id, membership=mems["own_d1"]
        )
        c_t2_iro = _auth_client_for_member(
            user=s2["users"]["iro"],
            tenant_id=t2.id,
            membership=s2["memberships"]["iro"],
        )

        # Preserve governance blockers unmodified
        assert (
            getattr(settings, "LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS", False) is False
        )

        # 1. IndustryOps: Partner Company + ACTIVE MoU in D1
        r_comp = c_iro.post(
            "/api/v1/industryops/companies/",
            {
                "name": f"VoltEdge Robotics {tag}",
                "status": CompanyStatus.ACTIVE,
                "industry_sector": "Industrial IoT",
                "city": "Bengaluru",
            },
            format="json",
        )
        assert r_comp.status_code == 201, r_comp.json()
        comp_id = r_comp.json()["id"]

        with tenant_context(t1.id):
            mou = MouAgreement.objects.create(
                tenant_id=t1.id,
                company_id=comp_id,
                campus_id=c1.id,
                department_id=d1.id,
                reference_number=f"MOU-WFA-{tag}",
                title="IoT Edge Co-Innovation MoU",
                start_date=date(2026, 1, 1),
                end_date=date(2028, 12, 31),
                status=MouStatus.ACTIVE,
                created_by_membership_id=mems["iro"].id,
            )

        # 2. IndustryOps -> ResearchOps adapter (IRO lacks researchops.projects.create)
        assert (
            c_iro.post(
                "/api/v1/researchops/projects/",
                {
                    "project_type": ResearchProjectType.FACULTY_RESEARCH,
                    "department_id": str(d1.id),
                    "project_code": f"BYP-{tag}",
                    "title": "Blocked Direct Create",
                    "principal_investigator_id": str(mems["fac_d1"].id),
                },
                format="json",
            ).status_code
            == 403
        )
        assert (
            c_iro.post(
                "/api/v1/industryops/internship-applications/",
                {
                    "opportunity_id": str(generate_uuid7()),
                    "student_profile_id": str(generate_uuid7()),
                },
                format="json",
            ).status_code
            == 403
        )

        r_sp = c_iro.post(
            "/api/v1/industryops/sponsored-projects/",
            {
                "company_id": comp_id,
                "mou_id": str(mou.id),
                "campus_id": str(c1.id),
                "department_id": str(d1.id),
                "title": f"Substation Telemetry Grant {tag}",
                "sponsorship_amount_paise": 2_400_000,
                "start_date": "2026-01-15",
                "end_date": "2027-01-15",
                "status": SponsoredProjectStatus.PROPOSED,
                "create_research_project": {
                    "department_id": str(d1.id),
                    "project_code": f"WFA-FAC-{tag[:4]}",
                    "title": f"IoT Telemetry Mesh {tag}",
                    "project_type": ResearchProjectType.FACULTY_RESEARCH,
                    "principal_investigator_id": str(mems["fac_d1"].id),
                    "initial_status": ResearchProjectStatus.PROPOSED,
                },
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"wfa-sp-create-{tag}",
        )
        assert r_sp.status_code == 201, r_sp.json()
        sp_id = r_sp.json()["id"]
        rp_id = r_sp.json()["research_project_id"]

        # Transition SponsoredProject PROPOSED -> ACTIVE
        r_sp_act = c_iro.patch(
            f"/api/v1/industryops/sponsored-projects/{sp_id}/",
            {"status": SponsoredProjectStatus.ACTIVE},
            format="json",
        )
        assert r_sp_act.status_code == 200

        # 3. ResearchOps lifecycle: Approve, Start, Guide, 0-seat Team, Milestone
        r_rp_prop = c_hod.get(f"/api/v1/researchops/projects/{rp_id}/")
        assert r_rp_prop.status_code == 200
        r_rp_app = c_hod.patch(
            f"/api/v1/researchops/projects/{rp_id}/",
            {
                "status": ResearchProjectStatus.APPROVED,
                "expected_updated_at": r_rp_prop.json()["updated_at"],
            },
            format="json",
        )
        assert r_rp_app.status_code == 200, r_rp_app.json()
        r_rp_prog = c_hod.patch(
            f"/api/v1/researchops/projects/{rp_id}/",
            {
                "status": ResearchProjectStatus.IN_PROGRESS,
                "expected_updated_at": r_rp_app.json()["updated_at"],
            },
            format="json",
        )
        assert r_rp_prog.status_code == 200, r_rp_prog.json()

        # Assign faculty guide (HOD has projects.approve; target holds faculty role)
        r_guide = c_hod.post(
            f"/api/v1/researchops/projects/{rp_id}/guides/",
            {
                "guide_membership_id": str(mems["fac_d1"].id),
                "guide_role": "PRIMARY_GUIDE",
            },
            format="json",
        )
        assert r_guide.status_code == 201, r_guide.json()

        # Create student profile (consumes 0 staff seats) and add to team
        with tenant_context(t1.id):
            staff_count_before = Membership.objects.for_tenant(t1.id).count()
        r_stu = c_fac.post(
            "/api/v1/researchops/student-profiles/",
            {
                "department_id": str(d1.id),
                "roll_number": f"24EC{tag[:4]}",
                "full_name": "Aarav Student Lead",
                "program": "B.Tech ECE",
                "current_semester": 6,
                "graduation_year": 2027,
            },
            format="json",
        )
        assert r_stu.status_code == 201, r_stu.json()
        stu_id = r_stu.json()["id"]
        with tenant_context(t1.id):
            assert Membership.objects.for_tenant(t1.id).count() == staff_count_before
            assert StudentProfile.objects.for_tenant(t1.id).filter(id=stu_id).exists()

        r_mem = c_fac.post(
            f"/api/v1/researchops/projects/{rp_id}/members/",
            {"student_profile_id": stu_id, "member_role": "STUDENT_LEAD"},
            format="json",
        )
        assert r_mem.status_code == 201, r_mem.json()

        r_ms = c_fac.post(
            f"/api/v1/researchops/projects/{rp_id}/milestones/",
            {"title": "Hardware Bring-Up", "due_date": "2026-06-30"},
            format="json",
        )
        assert r_ms.status_code == 201, r_ms.json()
        ms_id = r_ms.json()["id"]

        # 4. LabOps execution linked via research_project_id: Booking + Stock Issue
        now = timezone.now()
        r_bk = c_fac.post(
            "/api/v1/labops/bookings/",
            {
                "resource_type": BookingResourceType.ASSET,
                "asset_id": str(s1["asset"].id),
                "research_project_id": rp_id,
                "starts_at": (now + timedelta(hours=1)).isoformat(),
                "ends_at": (now + timedelta(hours=3)).isoformat(),
                "purpose": "Signal integrity bench testing",
            },
            format="json",
        )
        assert r_bk.status_code == 201, r_bk.json()
        bk_id = r_bk.json()["id"]
        assert (
            c_hod.post(
                f"/api/v1/labops/bookings/{bk_id}/approve/", {}, format="json"
            ).status_code
            == 200
        )
        assert (
            c_hod.post(
                f"/api/v1/labops/bookings/{bk_id}/check-in/", {}, format="json"
            ).status_code
            == 200
        )
        assert (
            c_hod.post(
                f"/api/v1/labops/bookings/{bk_id}/complete/", {}, format="json"
            ).status_code
            == 200
        )

        r_stk = c_hod.post(
            "/api/v1/labops/stock-transactions/",
            {
                "consumable_id": str(s1["consumable"].id),
                "location_id": str(s1["inv_loc"].id),
                "transaction_type": StockTransactionType.ISSUE,
                "delta_quantity": "-4.000",
                "research_project_id": rp_id,
                "reference_note": "Issued sensor nodes for WFA bench",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"wfa-stk-{tag}",
        )
        assert r_stk.status_code == 201, r_stk.json()

        # 5. Complete milestone, verify Patent (HOD != Faculty), complete RP & SP
        assert (
            c_fac.patch(
                f"/api/v1/researchops/projects/{rp_id}/milestones/{ms_id}/",
                {"status": ResearchMilestoneStatus.COMPLETED},
                format="json",
            ).status_code
            == 200
        )

        r_pat = c_fac.post(
            "/api/v1/researchops/patents/",
            {
                "campus_id": str(c1.id),
                "department_id": str(d1.id),
                "research_project_id": rp_id,
                "title": f"Adaptive Substation Relay Method {tag}",
                "application_number": f"IN2026WFA{tag[:4].upper()}",
                "jurisdiction": "IN",
                "filing_date": "2026-04-01",
                "status": PatentStatus.GRANTED,
                "lead_inventor_membership_id": str(mems["fac_d1"].id),
            },
            format="json",
        )
        assert r_pat.status_code == 201, r_pat.json()
        pat_id = r_pat.json()["id"]

        r_pat_ver = c_hod.post(
            f"/api/v1/researchops/patents/{pat_id}/verify/",
            {"decision": "VERIFIED", "remarks": "Verified independent IP filing"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"wfa-pat-ver-{tag}",
        )
        assert r_pat_ver.status_code == 200, r_pat_ver.json()

        r_rp_cur = c_hod.get(f"/api/v1/researchops/projects/{rp_id}/")
        r_rp_done = c_hod.patch(
            f"/api/v1/researchops/projects/{rp_id}/",
            {
                "status": ResearchProjectStatus.COMPLETED,
                "actual_end_date": "2026-05-01",
                "outcome_summary": ("Delivered verified relay patent & field test."),
                "expected_updated_at": r_rp_cur.json()["updated_at"],
            },
            format="json",
        )
        assert r_rp_done.status_code == 200, r_rp_done.json()

        assert (
            c_iro.patch(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/",
                {"status": SponsoredProjectStatus.COMPLETED},
                format="json",
            ).status_code
            == 200
        )

        # 6. IndustryOps CollaborationOutcome linking entire chain (B2-C1)
        r_out = c_iro.post(
            "/api/v1/industryops/outcomes/",
            {
                "company_id": comp_id,
                "mou_id": str(mou.id),
                "sponsored_project_id": sp_id,
                "research_project_id": rp_id,
                "patent_id": pat_id,
                "outcome_type": CollaborationOutcomeType.JOINT_PATENT,
                "title": f"IoT Joint Patent Outcome {tag}",
                "achieved_date": "2026-05-10",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"wfa-out-{tag}",
        )
        assert r_out.status_code == 201, r_out.json()
        assert r_out.json()["campus_id"] == str(c1.id)
        assert r_out.json()["department_id"] == str(d1.id)

        # 7. Public integration summary contract: RBAC, confidentiality & isolation
        r_sum_hod = c_hod.get(
            f"/api/v1/integrations/research-projects/{rp_id}/summary/"
        )
        assert r_sum_hod.status_code == 200, r_sum_hod.json()
        hod_data = r_sum_hod.json()
        assert "sponsorship_amount_paise" not in str(hod_data)
        assert "2400000" not in str(hod_data)
        assert hod_data["sponsorship"]["is_sponsored"] is True
        assert hod_data["sponsorship"]["company_name"] == f"VoltEdge Robotics {tag}"
        assert hod_data["sponsorship"]["mou_reference_number"] == mou.reference_number
        assert hod_data["bookings_permitted"] is True
        assert hod_data["bookings"]["completed_bookings"] == 1
        assert hod_data["inventory_permitted"] is True
        assert hod_data["inventory"]["total_issued_quantity"] == "4.000"
        assert hod_data["outcomes_permitted"] is True
        assert hod_data["outcomes"]["total_outcomes"] == 1
        assert hod_data["outcomes"]["by_type"] == {
            CollaborationOutcomeType.JOINT_PATENT: 1
        }

        # Faculty D1 sees sponsorship, bookings & inventory; outcomes masked (A3)
        r_sum_fac = c_fac.get(
            f"/api/v1/integrations/research-projects/{rp_id}/summary/"
        )
        assert r_sum_fac.status_code == 200
        fac_data = r_sum_fac.json()
        assert fac_data["sponsorship"]["is_sponsored"] is True
        assert fac_data["bookings_permitted"] is True
        assert fac_data["inventory_permitted"] is True
        assert fac_data["outcomes_permitted"] is False
        assert fac_data["outcomes"] is None
        assert "sponsorship_amount_paise" not in str(fac_data)

        # Permission & Scope denials + Cross-Tenant 404 + RLS zero-row guarantee
        assert (
            c_tech.get(
                f"/api/v1/integrations/research-projects/{rp_id}/summary/"
            ).status_code
            == 403
        )
        assert (
            c_fac_d2.get(
                f"/api/v1/integrations/research-projects/{rp_id}/summary/"
            ).status_code
            == 403
        )
        assert (
            c_own.get(
                f"/api/v1/integrations/research-projects/{rp_id}/summary/"
            ).status_code
            == 403
        )
        assert (
            c_t2_iro.get(
                f"/api/v1/integrations/research-projects/{rp_id}/summary/"
            ).status_code
            == 404
        )
        with pytest.raises(TenantContextMissingError):
            SponsoredProject.objects.count()
        with connections["default"].cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM collaboration_outcomes;")
            assert cur.fetchone()[0] == 0

        # 8. Real dispatch_outbox_batch() drains M6.6 + LabOps/ResearchOps events
        mail.outbox.clear()
        batch_res = dispatch_outbox_batch(limit=50, jitter=False)
        assert batch_res.claimed >= 4
        assert batch_res.failed == 0
        with tenant_context(t1.id):
            m66_events = list(
                OutboxEvent.objects.for_tenant(t1.id).filter(
                    event_type__in=(
                        "industryops.sponsored_project.created",
                        "industryops.sponsored_project.completed",
                        "industryops.outcome.recorded",
                    )
                )
            )
            assert len(m66_events) == 3
            for ev in m66_events:
                assert ev.processing_status == OutboxProcessingStatus.PROCESSED
                assert ev.payload["data"]["recipient_membership_ids"] == []
                assert "sponsorship_amount_paise" not in str(ev.payload)
            assert (
                Notification.objects.for_tenant(t1.id)
                .filter(event_type__startswith="industryops.sponsored_project.")
                .count()
                == 0
            )
            assert (
                Notification.objects.for_tenant(t1.id)
                .filter(event_type="industryops.outcome.recorded")
                .count()
                == 0
            )

        # 9. Verify eligible STUDENT_PROJECT sponsorship path + LabOps attribution
        r_stu_sp = c_iro.post(
            "/api/v1/industryops/sponsored-projects/",
            {
                "company_id": comp_id,
                "campus_id": str(c1.id),
                "department_id": str(d1.id),
                "title": f"Student Embedded Sponsorship {tag}",
                "sponsorship_amount_paise": 500_000,
                "status": SponsoredProjectStatus.PROPOSED,
                "create_research_project": {
                    "department_id": str(d1.id),
                    "project_code": f"WFA-STU-{tag[:4]}",
                    "title": f"Autonomous Campus Bot {tag}",
                    "project_type": ResearchProjectType.STUDENT_PROJECT,
                    "initial_status": ResearchProjectStatus.PROPOSED,
                },
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"wfa-stu-sp-{tag}",
        )
        assert r_stu_sp.status_code == 201, r_stu_sp.json()
        stu_rp_id = r_stu_sp.json()["research_project_id"]
        stu_sp_id = r_stu_sp.json()["id"]

        r_stu_get = c_hod.get(f"/api/v1/researchops/projects/{stu_rp_id}/")
        assert (
            c_hod.patch(
                f"/api/v1/researchops/projects/{stu_rp_id}/",
                {
                    "status": ResearchProjectStatus.APPROVED,
                    "expected_updated_at": r_stu_get.json()["updated_at"],
                },
                format="json",
            ).status_code
            == 200
        )
        # Cancelling student sponsorship preserves approved ResearchProject
        assert (
            c_iro.patch(
                f"/api/v1/industryops/sponsored-projects/{stu_sp_id}/",
                {"status": SponsoredProjectStatus.CANCELLED},
                format="json",
            ).status_code
            == 200
        )
        with tenant_context(t1.id):
            stu_rp = ResearchProject.objects.for_tenant(t1.id).get(id=stu_rp_id)
            assert stu_rp.status == ResearchProjectStatus.APPROVED
            assert Patent.objects.for_tenant(t1.id).filter(id=pat_id).exists()
            assert ResearchMilestone.objects.for_tenant(t1.id).filter(id=ms_id).exists()
            assert Booking.objects.for_tenant(t1.id).filter(id=bk_id).exists()
            assert (
                StockTransaction.objects.for_tenant(t1.id)
                .filter(id=r_stk.json()["id"])
                .exists()
            )
            assert (
                CollaborationOutcome.objects.for_tenant(t1.id)
                .filter(id=r_out.json()["id"])
                .exists()
            )

    def test_p77_fnd_p77_03_researchops_quota_exhaustion_atomic_rollback_and_rls(
        self,
    ) -> None:
        """Exhaust FACULTY_RESEARCH & STUDENT_PROJECT quotas -> zero partial writes."""
        tag = generate_uuid7().hex[:8]
        s1 = self._seed_tenant(
            suffix=f"qt1-{tag}",
            max_research_projects=1,
            max_student_projects=1,
            max_innovation_projects=1,
        )
        s2 = self._seed_tenant(
            suffix=f"qt2-{tag}",
            max_research_projects=1,
            max_student_projects=1,
            max_innovation_projects=1,
        )
        t1: Tenant = s1["tenant"]
        t2: Tenant = s2["tenant"]
        _, d1 = s1["campuses"][0], s1["depts"][0]
        _, d1_t2 = s2["campuses"][0], s2["depts"][0]
        m_iro = s1["memberships"]["iro"]
        m_fac = s1["memberships"]["fac_d1"]

        c_iro_t1 = _auth_client_for_member(
            user=s1["users"]["iro"], tenant_id=t1.id, membership=m_iro
        )
        c_hod_t1 = _auth_client_for_member(
            user=s1["users"]["hod_d1"],
            tenant_id=t1.id,
            membership=s1["memberships"]["hod_d1"],
        )
        c_iro_t2 = _auth_client_for_member(
            user=s2["users"]["iro"],
            tenant_id=t2.id,
            membership=s2["memberships"]["iro"],
        )

        with tenant_context(t1.id):
            comp1 = Company.objects.create(
                tenant_id=t1.id,
                name=f"Quota Sponsor Co {tag}",
                status=CompanyStatus.ACTIVE,
                owner_membership_id=m_iro.id,
            )
            # Exhaust FACULTY_RESEARCH (1/1), STUDENT_PROJECT (1/1),
            # and INNOVATION (1/1) in T1
            ResearchProject.objects.create(
                tenant_id=t1.id,
                campus_id=d1.campus_id,
                department_id=d1.id,
                project_code=f"QT-FAC-{tag[:4]}",
                title="Existing Faculty Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_fac.id,
                created_by_membership_id=m_fac.id,
                status=ResearchProjectStatus.PROPOSED,
            )
            ResearchProject.objects.create(
                tenant_id=t1.id,
                campus_id=d1.campus_id,
                department_id=d1.id,
                project_code=f"QT-STU-{tag[:4]}",
                title="Existing Student Project",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                created_by_membership_id=m_fac.id,
                status=ResearchProjectStatus.PROPOSED,
            )
            ResearchProject.objects.create(
                tenant_id=t1.id,
                campus_id=d1.campus_id,
                department_id=d1.id,
                project_code=f"QT-INN0-{tag[:3]}",
                title="Existing Innovation Project",
                project_type=ResearchProjectType.INNOVATION,
                created_by_membership_id=m_fac.id,
                status=ResearchProjectStatus.PROPOSED,
            )
            outbox_before = OutboxEvent.objects.for_tenant(t1.id).count()
            audit_before = AuditLog.objects.for_tenant(t1.id).count()

        with tenant_context(t2.id):
            comp2 = Company.objects.create(
                tenant_id=t2.id,
                name=f"T2 Independent Co {tag}",
                status=CompanyStatus.ACTIVE,
                owner_membership_id=s2["memberships"]["iro"].id,
            )

        # 1. FACULTY_RESEARCH quota exhaustion -> 403 QUOTA_EXCEEDED + atomic rollback
        fac_idem_key = f"qt-fac-retry-{tag}"
        fac_payload = {
            "company_id": str(comp1.id),
            "campus_id": str(d1.campus_id),
            "department_id": str(d1.id),
            "title": f"Quota Blocked Faculty Sponsorship {tag}",
            "sponsorship_amount_paise": 800_000,
            "status": SponsoredProjectStatus.PROPOSED,
            "create_research_project": {
                "department_id": str(d1.id),
                "project_code": f"QT-NEW-F-{tag[:3]}",
                "title": "Should Roll Back Completely",
                "project_type": ResearchProjectType.FACULTY_RESEARCH,
                "principal_investigator_id": str(m_fac.id),
                "initial_status": ResearchProjectStatus.PROPOSED,
            },
        }
        r_fac_fail = c_iro_t1.post(
            "/api/v1/industryops/sponsored-projects/",
            fac_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=fac_idem_key,
        )
        assert r_fac_fail.status_code == 403, r_fac_fail.json()
        assert r_fac_fail.json()["error"]["code"] == "QUOTA_EXCEEDED"

        # 2. STUDENT_PROJECT quota exhaustion -> 403 QUOTA_EXCEEDED + atomic rollback
        r_stu_fail = c_iro_t1.post(
            "/api/v1/industryops/sponsored-projects/",
            {
                "company_id": str(comp1.id),
                "campus_id": str(d1.campus_id),
                "department_id": str(d1.id),
                "title": f"Quota Blocked Student Sponsorship {tag}",
                "sponsorship_amount_paise": 300_000,
                "status": SponsoredProjectStatus.PROPOSED,
                "create_research_project": {
                    "department_id": str(d1.id),
                    "project_code": f"QT-NEW-S-{tag[:3]}",
                    "title": "Blocked Student Grant",
                    "project_type": ResearchProjectType.STUDENT_PROJECT,
                    "initial_status": ResearchProjectStatus.PROPOSED,
                },
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"qt-stu-fail-{tag}",
        )
        assert r_stu_fail.status_code == 403, r_stu_fail.json()
        assert r_stu_fail.json()["error"]["code"] == "QUOTA_EXCEEDED"

        # 3. INNOVATION non-DRAFT enforces max_innovation_projects (no bypass)
        inn_idem_key = f"qt-inn-fail-{tag}"
        inn_payload = {
            "company_id": str(comp1.id),
            "campus_id": str(d1.campus_id),
            "department_id": str(d1.id),
            "title": f"Quota Blocked Innovation Grant {tag}",
            "sponsorship_amount_paise": 900_000,
            "create_research_project": {
                "department_id": str(d1.id),
                "project_code": f"QT-INN-{tag[:4]}",
                "title": "Over Quota Innovation",
                "project_type": ResearchProjectType.INNOVATION,
                "initial_status": ResearchProjectStatus.PROPOSED,
                "innovation": {
                    "problem_statement": "Grid fault detection",
                    "trl_level": 3,
                    "incubation_stage": IncubationStage.IDEATION,
                    "target_sector": "Energy",
                },
            },
        }
        r_inn_fail = c_iro_t1.post(
            "/api/v1/industryops/sponsored-projects/",
            inn_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=inn_idem_key,
        )
        assert r_inn_fail.status_code == 403, r_inn_fail.json()
        assert r_inn_fail.json()["error"]["code"] == "QUOTA_EXCEEDED"

        # Verify ZERO partial writes & ZERO poisoned IdempotencyRecord in T1
        with tenant_context(t1.id):
            assert SponsoredProject.objects.for_tenant(t1.id).count() == 0
            assert ResearchProject.objects.for_tenant(t1.id).count() == 3
            assert OutboxEvent.objects.for_tenant(t1.id).count() == outbox_before
            assert AuditLog.objects.for_tenant(t1.id).count() == audit_before
            assert (
                IdempotencyRecord.objects.for_tenant(t1.id)
                .filter(
                    idempotency_key__in=(
                        fac_idem_key,
                        f"qt-stu-fail-{tag}",
                        inn_idem_key,
                    )
                )
                .count()
                == 0
            )

        # 4. Tenant T2 quota remains strictly isolated & succeeds independently
        r_t2_ok = c_iro_t2.post(
            "/api/v1/industryops/sponsored-projects/",
            {
                "company_id": str(comp2.id),
                "campus_id": str(d1_t2.campus_id),
                "department_id": str(d1_t2.id),
                "title": f"T2 Succeeds Under T1 Exhaustion {tag}",
                "sponsorship_amount_paise": 600_000,
                "status": SponsoredProjectStatus.PROPOSED,
                "create_research_project": {
                    "department_id": str(d1_t2.id),
                    "project_code": f"QT-T2-{tag[:4]}",
                    "title": "Independent T2 Project",
                    "project_type": ResearchProjectType.FACULTY_RESEARCH,
                    "principal_investigator_id": str(s2["memberships"]["fac_d1"].id),
                    "initial_status": ResearchProjectStatus.PROPOSED,
                },
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"qt-t2-ok-{tag}",
        )
        assert r_t2_ok.status_code == 201, r_t2_ok.json()

        # 5. DRAFT inline creation consumes 0 student quota, while promotion blocks
        r_stu_draft = c_iro_t1.post(
            "/api/v1/industryops/sponsored-projects/",
            {
                "company_id": str(comp1.id),
                "campus_id": str(d1.campus_id),
                "department_id": str(d1.id),
                "title": f"Draft Student Sponsorship {tag}",
                "sponsorship_amount_paise": 250_000,
                "create_research_project": {
                    "department_id": str(d1.id),
                    "project_code": f"QT-DRF-S-{tag[:3]}",
                    "title": "Non-Quota Draft Student Project",
                    "project_type": ResearchProjectType.STUDENT_PROJECT,
                    "initial_status": ResearchProjectStatus.DRAFT,
                },
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"qt-stu-draft-{tag}",
        )
        assert r_stu_draft.status_code == 201, r_stu_draft.json()
        draft_rp_id = r_stu_draft.json()["research_project_id"]

        r_draft_cur = c_hod_t1.get(f"/api/v1/researchops/projects/{draft_rp_id}/")
        assert r_draft_cur.status_code == 200
        r_promote_blocked = c_hod_t1.patch(
            f"/api/v1/researchops/projects/{draft_rp_id}/",
            {
                "status": ResearchProjectStatus.PROPOSED,
                "expected_updated_at": r_draft_cur.json()["updated_at"],
            },
            format="json",
        )
        assert r_promote_blocked.status_code == 403
        assert r_promote_blocked.json()["error"]["code"] == "QUOTA_EXCEEDED"

        # 6. Raising T1 capacity allows exact same Idempotency-Key retries to succeed
        with (
            platform_admin_db_context(),
            transaction.atomic(using="platform_admin"),
        ):
            SubscriptionEntitlement.objects.for_tenant(t1.id).filter(
                entitlement_key__in=(
                    EntitlementKey.MAX_RESEARCH_PROJECTS,
                    EntitlementKey.MAX_INNOVATION_PROJECTS,
                )
            ).update(limit_value=2)
        cache.clear()

        r_fac_retry = c_iro_t1.post(
            "/api/v1/industryops/sponsored-projects/",
            fac_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=fac_idem_key,
        )
        assert r_fac_retry.status_code == 201, r_fac_retry.json()
        r_inn_retry = c_iro_t1.post(
            "/api/v1/industryops/sponsored-projects/",
            inn_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=inn_idem_key,
        )
        assert r_inn_retry.status_code == 201, r_inn_retry.json()
        with tenant_context(t1.id):
            assert SponsoredProject.objects.for_tenant(t1.id).count() == 3
            assert (
                ResearchProject.objects.for_tenant(t1.id)
                .filter(id=r_fac_retry.json()["research_project_id"])
                .exists()
            )
            assert (
                ResearchProject.objects.for_tenant(t1.id)
                .filter(id=r_inn_retry.json()["research_project_id"])
                .exists()
            )

    def test_p77_concurrent_sponsorship_inline_project_quota_race(self) -> None:
        """Concurrent inline project creations racing for 1 quota slot yield 201+403."""
        tag = generate_uuid7().hex[:8]
        seeded = self._seed_tenant(
            suffix=f"rc-{tag}",
            max_research_projects=1,
            max_student_projects=1,
        )
        tenant: Tenant = seeded["tenant"]
        _, dept = seeded["campuses"][0], seeded["depts"][0]
        m_iro = seeded["memberships"]["iro"]
        m_fac = seeded["memberships"]["fac_d1"]

        c1 = _auth_client_for_member(
            user=seeded["users"]["iro"], tenant_id=tenant.id, membership=m_iro
        )
        c2 = _auth_client_for_member(
            user=seeded["users"]["iro"], tenant_id=tenant.id, membership=m_iro
        )

        with tenant_context(tenant.id):
            comp = Company.objects.create(
                tenant_id=tenant.id,
                name=f"Race Co {tag}",
                status=CompanyStatus.ACTIVE,
                owner_membership_id=m_iro.id,
            )

        def _payload(label: str) -> dict[str, Any]:
            return {
                "company_id": str(comp.id),
                "campus_id": str(dept.campus_id),
                "department_id": str(dept.id),
                "title": f"Concurrent Sponsorship {label} {tag}",
                "sponsorship_amount_paise": 500_000,
                "status": SponsoredProjectStatus.PROPOSED,
                "create_research_project": {
                    "department_id": str(dept.id),
                    "project_code": f"RC-{label}-{tag[:4]}",
                    "title": f"Concurrent Research Project {label}",
                    "project_type": ResearchProjectType.FACULTY_RESEARCH,
                    "principal_investigator_id": str(m_fac.id),
                    "initial_status": ResearchProjectStatus.PROPOSED,
                },
            }

        connections.close_all()
        barrier = threading.Barrier(2)

        def _submit(client: APIClient, label: str, idem_key: str) -> Any:
            try:
                barrier.wait(timeout=10)
                return client.post(
                    "/api/v1/industryops/sponsored-projects/",
                    _payload(label),
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=idem_key,
                )
            finally:
                connections.close_all()

        key_a = f"race-a-{tag}"
        key_b = f"race-b-{tag}"
        with ThreadPoolExecutor(max_workers=2) as pool:
            fa = pool.submit(_submit, c1, "A", key_a)
            fb = pool.submit(_submit, c2, "B", key_b)
            resps = [(key_a, fa.result()), (key_b, fb.result())]

        winners = [(k, r) for k, r in resps if r.status_code == 201]
        losers = [(k, r) for k, r in resps if r.status_code == 403]
        assert len(winners) == 1, [r.status_code for _, r in resps]
        assert len(losers) == 1, [r.status_code for _, r in resps]
        assert losers[0][1].json()["error"]["code"] == "QUOTA_EXCEEDED"

        winner_key, winner_resp = winners[0]
        loser_key, _ = losers[0]
        winner_data = winner_resp.json()

        with tenant_context(tenant.id):
            assert SponsoredProject.objects.for_tenant(tenant.id).count() == 1
            assert ResearchProject.objects.for_tenant(tenant.id).count() == 1
            assert (
                SponsoredProject.objects.for_tenant(tenant.id)
                .filter(
                    id=winner_data["id"],
                    research_project_id=winner_data["research_project_id"],
                )
                .exists()
            )
            assert (
                IdempotencyRecord.objects.for_tenant(tenant.id)
                .filter(idempotency_key=winner_key)
                .exists()
            )
            assert (
                IdempotencyRecord.objects.for_tenant(tenant.id)
                .filter(idempotency_key=loser_key)
                .count()
                == 0
            )
