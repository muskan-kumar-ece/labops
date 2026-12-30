"""Real PostgreSQL 16 integration, RLS, rollback & race tests for M6.6 Stage 2A."""

from __future__ import annotations

import io
import threading
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any, cast
from unittest.mock import patch

import pytest
from django.core import mail
from django.core.cache import cache
from django.db import connections
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.audit.models import AuditLog
from apps.billing.models import IdempotencyRecord
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.documents.models import FileRecord, FileScanStatus, FileUploadStatus
from apps.documents.tasks import scan_uploaded_document
from apps.industryops.enums import (
    CompanyStatus,
    MouStatus,
    SponsoredProjectStatus,
)
from apps.industryops.models import (
    Company,
    IndustryDocument,
    MouAgreement,
    SponsoredProject,
)
from apps.notifications.models import Notification
from apps.notifications.services import handle_outbox_event_for_notifications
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
from apps.permissions.models import MembershipRole, Permission, Role, RolePermission
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.enums import (
    IncubationStage,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.models import InnovationProject, ResearchProject
from apps.subscriptions.models import (
    EntitlementKey,
    Subscription,
    SubscriptionEntitlement,
    SubscriptionStatus,
)
from apps.subscriptions.services import (
    provision_subscription_for_tenant,
    sub_state_cache_key,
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
            user_agent="pytest-m66-stage2a-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


def _fake_s3_client(
    payload_bytes: bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n",
    *,
    content_length: int | None = None,
    content_type: str = "application/pdf",
    deleted_keys: list[str] | None = None,
) -> Any:
    effective_length = (
        len(payload_bytes) if content_length is None else int(content_length)
    )

    class _FakeS3:
        def generate_presigned_url(
            self, operation: str, Params: dict[str, Any], ExpiresIn: int
        ) -> str:
            key = Params.get("Key", "object")
            return f"https://s3.labops.test/{operation}?key={key}&expires={ExpiresIn}"

        def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:
            return {
                "ContentLength": effective_length,
                "ContentType": content_type,
                "ETag": "etag-s2a",
            }

        def get_object(
            self, Bucket: str, Key: str, Range: str | None = None
        ) -> dict[str, Any]:
            body = payload_bytes[:64] if Range else payload_bytes
            return {"Body": io.BytesIO(body), "ETag": "etag-s2a"}

        def delete_object(self, Bucket: str, Key: str) -> dict[str, Any]:
            if deleted_keys is not None:
                deleted_keys.append(Key)
            return {}

    return _FakeS3()


@pytest.mark.postgres_rls
class TestPhase6M66Stage2APostgresIntegration(TransactionTestCase):
    """Real PG16 integration for M6.6 Stage 2A SponsoredProject APIs & isolation."""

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
        self,
        *,
        suffix: str,
        max_research_projects: int = 10,
        max_student_projects: int = 10,
        max_innovation_projects: int = 10,
        max_companies: int = 50,
    ) -> dict[str, Any]:
        with platform_admin_db_context():
            tenant = Tenant.objects.create(
                name=f"M66 S2A Inst {suffix}",
                slug=f"m66s2a-{suffix}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name=f"M66 S2A Trust {suffix}",
                billing_email=f"billing-s2a-{suffix}@labops.internal",
                timezone="Asia/Kolkata",
                status=TenantStatus.ACTIVE,
            )
            users = {}
            for tag in (
                "iro",
                "res_dir",
                "sp_camp_a",
                "sp_dept_a",
                "sp_own_a",
                "comp_view",
                "out_mgr",
                "faculty",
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
            limits_override={
                EntitlementKey.MAX_COMPANIES: max_companies,
                EntitlementKey.MAX_RESEARCH_PROJECTS: max_research_projects,
                EntitlementKey.MAX_STUDENT_PROJECTS: max_student_projects,
                EntitlementKey.MAX_INNOVATION_PROJECTS: max_innovation_projects,
            },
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
                name="Computer Science",
                code=f"CS{suffix[:3].upper()}",
            )
            d_a2 = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=c_a.id,
                name="Mechanical",
                code=f"ME{suffix[:3].upper()}",
            )
            d_b = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=c_b.id,
                name="Electronics",
                code=f"EC{suffix[:3].upper()}",
            )

            def _mk_custom(slug: str, perm_code: str) -> Role:
                r = Role.objects.create(
                    tenant_id=tenant.id,
                    name=f"Role {slug}",
                    slug=slug,
                    default_scope=ScopeLevel.TENANT,
                )
                RolePermission.objects.create(
                    tenant_id=tenant.id,
                    role_id=r.id,
                    permission=Permission.objects.get(code=perm_code),
                )
                return r

            sp_role = _mk_custom(
                f"sp_{suffix[:6]}", "industryops.sponsored_projects.manage"
            )
            cv_role = _mk_custom(f"cv_{suffix[:6]}", "industryops.companies.view")
            out_role = _mk_custom(f"out_{suffix[:6]}", "industryops.outcomes.manage")

            def _mk_mem(
                tag: str,
                *,
                scope_level: str,
                role_obj: Role,
                cid: uuid.UUID | None = None,
                did: uuid.UUID | None = None,
            ) -> Membership:
                m = Membership.objects.create(
                    tenant_id=tenant.id,
                    user=users[tag],
                    employee_code=f"{tag.upper()}-{suffix[:6]}",
                    primary_campus_id=cid,
                    primary_department_id=did,
                    scope_level=scope_level,
                    scoped_campus_ids=[str(cid)] if cid else [],
                    scoped_department_ids=[str(did)] if did else [],
                )
                MembershipRole.objects.create(
                    tenant_id=tenant.id,
                    membership_id=m.id,
                    role_id=role_obj.id,
                )
                return cast(Membership, m)

            m_iro = _mk_mem(
                "iro",
                scope_level=ScopeLevel.TENANT,
                role_obj=roles["industry_relations_officer"],
            )
            m_res_dir = _mk_mem(
                "res_dir",
                scope_level=ScopeLevel.TENANT,
                role_obj=roles["research_director"],
            )
            m_camp_a = _mk_mem(
                "sp_camp_a", scope_level=ScopeLevel.CAMPUS, role_obj=sp_role, cid=c_a.id
            )
            m_dept_a = _mk_mem(
                "sp_dept_a",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=sp_role,
                cid=c_a.id,
                did=d_a.id,
            )
            m_own_a = _mk_mem(
                "sp_own_a",
                scope_level=ScopeLevel.OWNED_ONLY,
                role_obj=sp_role,
                cid=c_a.id,
                did=d_a.id,
            )
            m_comp_view = _mk_mem(
                "comp_view", scope_level=ScopeLevel.TENANT, role_obj=cv_role
            )
            m_out_mgr = _mk_mem(
                "out_mgr", scope_level=ScopeLevel.TENANT, role_obj=out_role
            )
            m_fac = _mk_mem(
                "faculty",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=roles["faculty_member"],
                cid=c_a.id,
                did=d_a.id,
            )

            comp_active = Company.objects.create(
                tenant_id=tenant.id,
                name=f"Acme Robotics {suffix}",
                status=CompanyStatus.ACTIVE,
                city="Bengaluru",
                owner_membership_id=m_iro.id,
            )
            comp_inactive = Company.objects.create(
                tenant_id=tenant.id,
                name=f"Inactive Partner {suffix}",
                status=CompanyStatus.INACTIVE,
                owner_membership_id=m_iro.id,
            )
            mou_c_a = MouAgreement.objects.create(
                tenant_id=tenant.id,
                company_id=comp_active.id,
                campus_id=c_a.id,
                department_id=None,
                reference_number=f"MOU-CA-{suffix}",
                title="Campus A Master MoU",
                start_date=date(2025, 1, 1),
                end_date=date(2028, 12, 31),
                status=MouStatus.ACTIVE,
                created_by_membership_id=m_iro.id,
            )
            mou_c_b = MouAgreement.objects.create(
                tenant_id=tenant.id,
                company_id=comp_active.id,
                campus_id=c_b.id,
                department_id=None,
                reference_number=f"MOU-CB-{suffix}",
                title="Campus B Master MoU",
                start_date=date(2025, 1, 1),
                end_date=date(2028, 12, 31),
                status=MouStatus.ACTIVE,
                created_by_membership_id=m_iro.id,
            )
            mou_expired = MouAgreement.objects.create(
                tenant_id=tenant.id,
                company_id=comp_active.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                reference_number=f"MOU-EXP-{suffix}",
                title="Legacy Expired MoU",
                start_date=date(2023, 1, 1),
                end_date=date(2024, 12, 31),
                status=MouStatus.EXPIRED,
                created_by_membership_id=m_iro.id,
            )

        return {
            "tenant": tenant,
            "users": users,
            "campuses": (c_a, c_b),
            "depts": (d_a, d_a2, d_b),
            "memberships": {
                "iro": m_iro,
                "res_dir": m_res_dir,
                "camp_a": m_camp_a,
                "dept_a": m_dept_a,
                "own_a": m_own_a,
                "comp_view": m_comp_view,
                "out_mgr": m_out_mgr,
                "faculty": m_fac,
            },
            "companies": (comp_active, comp_inactive),
            "mous": (mou_c_a, mou_c_b, mou_expired),
        }

    def test_m66_stage2a_bounded_adapter_lifecycle_sow_rls_and_outbox(self) -> None:
        """End-to-end bounded adapter, options, amendments, SOW & zero P0 alerts."""
        s1 = self._seed_tenant(suffix=uuid.uuid4().hex[:8])
        s2 = self._seed_tenant(suffix=uuid.uuid4().hex[:8])
        t1: Tenant = s1["tenant"]
        t2: Tenant = s2["tenant"]
        c_a, c_b = s1["campuses"]
        d_a, d_a2, d_b = s1["depts"]
        comp_active, _ = s1["companies"]
        mou_c_a, _, mou_expired = s1["mous"]
        m_iro = s1["memberships"]["iro"]
        m_fac = s1["memberships"]["faculty"]

        iro_client = _auth_client_for_member(
            user=s1["users"]["iro"], tenant_id=t1.id, membership=m_iro
        )
        dept_client = _auth_client_for_member(
            user=s1["users"]["sp_dept_a"],
            tenant_id=t1.id,
            membership=s1["memberships"]["dept_a"],
        )
        camp_client = _auth_client_for_member(
            user=s1["users"]["sp_camp_a"],
            tenant_id=t1.id,
            membership=s1["memberships"]["camp_a"],
        )
        own_client = _auth_client_for_member(
            user=s1["users"]["sp_own_a"],
            tenant_id=t1.id,
            membership=s1["memberships"]["own_a"],
        )
        t2_client = _auth_client_for_member(
            user=s2["users"]["iro"],
            tenant_id=t2.id,
            membership=s2["memberships"]["iro"],
        )

        # Unset tenant_context fails closed at ORM manager; non-empty RLS verified below
        with pytest.raises(TenantContextMissingError):
            SponsoredProject.objects.all().count()
        with pytest.raises(TenantContextMissingError):
            ResearchProject.objects.all().count()

        # IRO lacks researchops.projects.create, so direct ResearchOps POST -> 403
        assert (
            iro_client.post(
                "/api/v1/researchops/projects/",
                {
                    "department_id": str(d_a.id),
                    "project_code": "BYPASS-01",
                    "title": "Bypass",
                    "project_type": ResearchProjectType.FACULTY_RESEARCH,
                    "principal_investigator_id": str(m_fac.id),
                },
                format="json",
            ).status_code
            == 403
        )

        # Non-.sponsored_projects.manage roles & OWNED_ONLY get 403 across endpoints
        for denied_client in (
            own_client,
            _auth_client_for_member(
                user=s1["users"]["comp_view"],
                tenant_id=t1.id,
                membership=s1["memberships"]["comp_view"],
            ),
            _auth_client_for_member(
                user=s1["users"]["out_mgr"],
                tenant_id=t1.id,
                membership=s1["memberships"]["out_mgr"],
            ),
            _auth_client_for_member(
                user=s1["users"]["res_dir"],
                tenant_id=t1.id,
                membership=s1["memberships"]["res_dir"],
            ),
        ):
            assert (
                denied_client.get("/api/v1/industryops/sponsored-projects/").status_code
                == 403
            )
            assert (
                denied_client.get(
                    "/api/v1/industryops/research-projects/options/"
                ).status_code
                == 403
            )

        # Missing Idempotency-Key -> 400
        assert (
            iro_client.post(
                "/api/v1/industryops/sponsored-projects/",
                {
                    "company_id": str(comp_active.id),
                    "title": "Missing Idem",
                    "sponsorship_amount_paise": 500_000,
                    "create_research_project": {
                        "department_id": str(d_a.id),
                        "project_code": "SP-NOIDEM",
                        "title": "Missing Idem RP",
                        "project_type": ResearchProjectType.STUDENT_PROJECT,
                        "initial_status": ResearchProjectStatus.DRAFT,
                    },
                },
                format="json",
            ).status_code
            == 400
        )

        # Inline INNOVATION in DRAFT + idempotent replay + 422 payload mismatch
        create_payload = {
            "company_id": str(comp_active.id),
            "mou_id": str(mou_c_a.id),
            "title": "IoT Substation Monitoring Grant",
            "sponsorship_amount_paise": 1_500_000,
            "start_date": "2026-01-15",
            "end_date": "2027-01-15",
            "status": SponsoredProjectStatus.PROPOSED,
            "create_research_project": {
                "department_id": str(d_a.id),
                "project_code": "RP-IOT-2026",
                "title": "IoT Substation Node",
                "project_type": ResearchProjectType.INNOVATION,
                "initial_status": ResearchProjectStatus.DRAFT,
                "innovation": {
                    "problem_statement": "Substation thermal fault telemetry",
                    "trl_level": 4,
                    "incubation_stage": IncubationStage.PROTOTYPING,
                    "target_sector": "Power",
                },
            },
        }
        r_create = iro_client.post(
            "/api/v1/industryops/sponsored-projects/",
            create_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="s2a-create-iot-1",
            HTTP_X_REQUEST_ID="req-s2a-create-01",
        )
        assert r_create.status_code == 201
        sp_id = r_create.data["id"]
        rp_id = r_create.data["research_project_id"]
        assert r_create.data["campus_id"] == str(c_a.id)
        assert r_create.data["department_id"] == str(d_a.id)
        assert r_create.data["status"] == SponsoredProjectStatus.PROPOSED
        assert r_create.data["research_project"]["project_type"] == (
            ResearchProjectType.INNOVATION
        )

        # Populated PG16 tables under FORCE RLS (labops_app, !rolbypassrls):
        # unset GUC sees 0 committed rows while tenant_context(t1.id) sees the row.
        with connections["default"].cursor() as cur:
            cur.execute("SELECT current_user")
            assert cur.fetchone()[0] == "labops_app"
            cur.execute(
                "SELECT COALESCE(current_setting('app.current_tenant_id', true), '')"
            )
            assert cur.fetchone()[0] == ""
            cur.execute(
                "SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user"
            )
            assert cur.fetchone()[0] is False
            cur.execute(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE relname IN ('sponsored_projects', 'research_projects')"
            )
            rls_flags = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
            assert rls_flags == {
                "sponsored_projects": (True, True),
                "research_projects": (True, True),
            }
            cur.execute("SELECT COUNT(*) FROM sponsored_projects")
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT COUNT(*) FROM research_projects")
            assert cur.fetchone()[0] == 0

        with tenant_context(t1.id), connections["default"].cursor() as cur:
            cur.execute("SELECT current_setting('app.current_tenant_id', true)")
            assert cur.fetchone()[0] == str(t1.id)
            cur.execute("SELECT COUNT(*) FROM sponsored_projects")
            assert cur.fetchone()[0] == 1
            cur.execute("SELECT COUNT(*) FROM research_projects")
            assert cur.fetchone()[0] == 1

        with tenant_context(t2.id), connections["default"].cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM sponsored_projects")
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT COUNT(*) FROM research_projects")
            assert cur.fetchone()[0] == 0

        r_replay = iro_client.post(
            "/api/v1/industryops/sponsored-projects/",
            create_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="s2a-create-iot-1",
        )
        assert r_replay.status_code == 201
        assert r_replay["X-Idempotent-Replay"] == "true"
        assert r_replay.data["id"] == sp_id

        mismatch_payload = dict(create_payload)
        mismatch_payload["sponsorship_amount_paise"] = 1_600_000
        assert (
            iro_client.post(
                "/api/v1/industryops/sponsored-projects/",
                mismatch_payload,
                format="json",
                HTTP_IDEMPOTENCY_KEY="s2a-create-iot-1",
            ).status_code
            == 422
        )

        # PROPOSED -> ACTIVE -> audited amendment + concurrency conflict -> COMPLETED
        r_act = iro_client.patch(
            f"/api/v1/industryops/sponsored-projects/{sp_id}/",
            {"status": SponsoredProjectStatus.ACTIVE},
            format="json",
        )
        assert r_act.status_code == 200
        updated_ts = r_act.data["updated_at"]

        # Omitting amendment_reason on ACTIVE amount change -> 400
        assert (
            iro_client.patch(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/",
                {
                    "sponsorship_amount_paise": 2_000_000,
                    "expected_updated_at": updated_ts,
                },
                format="json",
            ).status_code
            == 400
        )

        r_amend = iro_client.patch(
            f"/api/v1/industryops/sponsored-projects/{sp_id}/",
            {
                "sponsorship_amount_paise": 2_000_000,
                "amendment_reason": "Phase-2 thermal sensor hardware add-on",
                "expected_updated_at": updated_ts,
            },
            format="json",
        )
        assert r_amend.status_code == 200
        assert r_amend.data["sponsorship_amount_paise"] == 2_000_000

        # Stale expected_updated_at -> 409 CONFLICT
        assert (
            iro_client.patch(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/",
                {
                    "sponsorship_amount_paise": 2_100_000,
                    "amendment_reason": "Stale attempt",
                    "expected_updated_at": updated_ts,
                },
                format="json",
            ).status_code
            == 409
        )

        # Dedicated SOW upload / confirm / download on Stage 2A project + optional idem
        with patch(
            "apps.documents.services._require_configured_s3",
            return_value=(_fake_s3_client(), "bucket-labops"),
        ):
            r_up = dept_client.post(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/upload-url/",
                {
                    "original_filename": "sow-iot.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 38,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-up-s2a-1",
            )
            assert r_up.status_code == 201
            fid = r_up.data["file_record_id"]
            r_up_rep = dept_client.post(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/upload-url/",
                {
                    "original_filename": "sow-iot.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 38,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-up-s2a-1",
            )
            assert r_up_rep.status_code == 201
            assert r_up_rep["X-Idempotent-Replay"] == "true"

            r_cf = dept_client.post(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/",
                {"file_record_id": fid, "title": "Signed IoT SOW"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-cf-s2a-1",
            )
            assert r_cf.status_code == 200
            r_dl = dept_client.get(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/download-url/"
            )
            assert r_dl.status_code == 200
            assert "download_url" in r_dl.data

        # Deactivating partner company later preserves existing sponsorship transitions
        with tenant_context(t1.id):
            Company.objects.for_tenant(t1.id).filter(id=comp_active.id).update(
                status=CompanyStatus.INACTIVE
            )
        r_done = iro_client.patch(
            f"/api/v1/industryops/sponsored-projects/{sp_id}/",
            {"status": SponsoredProjectStatus.COMPLETED},
            format="json",
        )
        assert r_done.status_code == 200
        assert r_done.data["status"] == SponsoredProjectStatus.COMPLETED
        assert r_done.data["sow_document"]["file_record_id"] == fid

        # Options API respects scope, excludes sponsored, allows COMPLETED backfill
        with tenant_context(t1.id):
            Company.objects.for_tenant(t1.id).filter(id=comp_active.id).update(
                status=CompanyStatus.ACTIVE
            )
            rp_open = ResearchProject.objects.create(
                tenant_id=t1.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                project_code="RP-OPEN-A",
                title="Open Dept A Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_fac.id,
                created_by_membership_id=m_fac.id,
                status=ResearchProjectStatus.APPROVED,
            )
            rp_done_cand = ResearchProject.objects.create(
                tenant_id=t1.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                project_code="RP-DONE-A",
                title="Completed Dept A Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_fac.id,
                created_by_membership_id=m_fac.id,
                status=ResearchProjectStatus.COMPLETED,
            )
            rp_cancel = ResearchProject.objects.create(
                tenant_id=t1.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                project_code="RP-CAN-A",
                title="Cancelled Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_fac.id,
                created_by_membership_id=m_fac.id,
                status=ResearchProjectStatus.CANCELLED,
            )
            rp_cb = ResearchProject.objects.create(
                tenant_id=t1.id,
                campus_id=c_b.id,
                department_id=d_b.id,
                project_code="RP-OPEN-B",
                title="Campus B Project",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                created_by_membership_id=m_iro.id,
                status=ResearchProjectStatus.PROPOSED,
            )
            # Legacy unscoped (NULL, NULL) sponsorship visible ONLY to TENANT
            sp_legacy = SponsoredProject.objects.create(
                tenant_id=t1.id,
                company_id=comp_active.id,
                campus_id=None,
                department_id=None,
                title="Legacy TENANT-Only Sponsorship",
                sponsorship_amount_paise=400_000,
                status=SponsoredProjectStatus.ACTIVE,
                managed_by_membership_id=m_iro.id,
            )

        opts_default = camp_client.get("/api/v1/industryops/research-projects/options/")
        assert opts_default.status_code == 200
        opt_ids = {r["id"] for r in opts_default.data["results"]}
        assert str(rp_open.id) in opt_ids
        assert rp_id not in opt_ids
        assert str(rp_done_cand.id) not in opt_ids
        assert str(rp_cancel.id) not in opt_ids
        assert str(rp_cb.id) not in opt_ids

        opts_bf = camp_client.get(
            "/api/v1/industryops/research-projects/options/?target_status=COMPLETED"
        )
        assert opts_bf.status_code == 200
        assert str(rp_done_cand.id) in {r["id"] for r in opts_bf.data["results"]}

        # Historical COMPLETED backfill linking COMPLETED RP & EXPIRED MoU
        r_bf = dept_client.post(
            "/api/v1/industryops/sponsored-projects/",
            {
                "company_id": str(comp_active.id),
                "mou_id": str(mou_expired.id),
                "title": "Retrospective Sponsorship",
                "sponsorship_amount_paise": 900_000,
                "start_date": "2024-01-01",
                "end_date": "2024-12-31",
                "status": SponsoredProjectStatus.COMPLETED,
                "research_project_id": str(rp_done_cand.id),
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="s2a-backfill-1",
        )
        assert r_bf.status_code == 201

        # Cross-tenant isolation -> 404; D-07 NULL visibility -> TENANT sees, CAMPUS 403
        assert (
            t2_client.get(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/"
            ).status_code
            == 404
        )
        assert (
            iro_client.get(
                f"/api/v1/industryops/sponsored-projects/{sp_legacy.id}/"
            ).status_code
            == 200
        )
        assert (
            camp_client.get(
                f"/api/v1/industryops/sponsored-projects/{sp_legacy.id}/"
            ).status_code
            == 403
        )
        assert (
            dept_client.get(
                f"/api/v1/industryops/sponsored-projects/{sp_legacy.id}/"
            ).status_code
            == 403
        )

        # Cancel sponsorship on rp_open leaves linked ResearchProject intact
        r_link = iro_client.post(
            "/api/v1/industryops/sponsored-projects/",
            {
                "company_id": str(comp_active.id),
                "title": "Cancellable Grant",
                "sponsorship_amount_paise": 550_000,
                "research_project_id": str(rp_open.id),
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="s2a-cancel-link-1",
        )
        assert r_link.status_code == 201
        r_can = iro_client.patch(
            f"/api/v1/industryops/sponsored-projects/{r_link.data['id']}/",
            {"status": SponsoredProjectStatus.CANCELLED},
            format="json",
        )
        assert r_can.status_code == 200
        with tenant_context(t1.id):
            rp_open.refresh_from_db()
            assert rp_open.status == ResearchProjectStatus.APPROVED

            # Telemetry-only outbox events: ZERO notifications & ZERO emails dispatched
            mail.outbox.clear()
            events = list(
                OutboxEvent.objects.for_tenant(t1.id).filter(
                    event_type__startswith="industryops.sponsored_project."
                )
            )
            assert {e.event_type for e in events} == {
                "industryops.sponsored_project.created",
                "industryops.sponsored_project.completed",
                "industryops.sponsored_project.cancelled",
            }
            for ev in events:
                assert ev.payload["data"]["recipient_membership_ids"] == []
                assert "sponsorship_amount_paise" not in ev.payload["data"]
                handle_outbox_event_for_notifications(ev)
            assert Notification.objects.for_tenant(t1.id).count() == 0
            assert len(mail.outbox) == 0

            audits = list(
                AuditLog.objects.for_tenant(t1.id)
                .filter(resource_id=sp_id)
                .values_list("action", "request_id")
            )
            audit_actions = [a for a, _ in audits]
            assert "industryops.sponsored_project.created" in audit_actions
            assert "industryops.sponsored_project.amount_amended" in audit_actions
            assert "industryops.sponsored_project.status_changed" in audit_actions
            assert all(bool(req_id) for _, req_id in audits)
            created_req_ids = [
                req_id
                for action, req_id in audits
                if action == "industryops.sponsored_project.created"
            ]
            assert created_req_ids == ["req-s2a-create-01"]

        # DELETE stays 405
        assert (
            iro_client.delete(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/"
            ).status_code
            == 405
        )
        _ = d_a2, FileRecord, IndustryDocument, FileScanStatus, FileUploadStatus

    def test_m66_stage2a_atomic_rollback_and_concurrency_races_pg16(self) -> None:
        """Verify mid-tx rollback & multi-thread PG16 quota/link/amendment races."""
        seed = self._seed_tenant(
            suffix=uuid.uuid4().hex[:8],
            max_research_projects=1,
            max_innovation_projects=0,
        )
        t: Tenant = seed["tenant"]
        c_a, _ = seed["campuses"]
        d_a, d_a2, _ = seed["depts"]
        comp_active, comp_inactive = seed["companies"]
        _, mou_c_b, _ = seed["mous"]
        m_iro = seed["memberships"]["iro"]
        m_fac = seed["memberships"]["faculty"]
        iro_client = _auth_client_for_member(
            user=seed["users"]["iro"], tenant_id=t.id, membership=m_iro
        )

        # Rollback 1: inline INNOVATION in PROPOSED hits max_innovation_projects=0
        # -> 403 QUOTA_EXCEEDED with 0 RPs and 0 SPs created
        r_gov = iro_client.post(
            "/api/v1/industryops/sponsored-projects/",
            {
                "company_id": str(comp_active.id),
                "title": "Rollback Innovation Quota",
                "sponsorship_amount_paise": 300_000,
                "create_research_project": {
                    "department_id": str(d_a.id),
                    "project_code": "RB-INN-QUOTA0",
                    "title": "Over Quota Innovation Proposed",
                    "project_type": ResearchProjectType.INNOVATION,
                    "initial_status": ResearchProjectStatus.PROPOSED,
                    "innovation": {
                        "problem_statement": "Quota Blocked",
                        "trl_level": 3,
                        "incubation_stage": IncubationStage.IDEATION,
                        "target_sector": "Agri",
                    },
                },
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="rb-inn-quota",
        )
        assert r_gov.status_code == 403
        assert r_gov.json()["error"]["code"] == "QUOTA_EXCEEDED"

        # Rollback 2: inline RP succeeds BEFORE hitting INACTIVE company / bad MoU
        for idx, extra in enumerate(
            (
                {"company_id": str(comp_inactive.id)},
                {"company_id": str(comp_active.id), "mou_id": str(mou_c_b.id)},
                {
                    "company_id": str(comp_active.id),
                    "department_id": str(d_a2.id),
                },
            )
        ):
            r_rb = iro_client.post(
                "/api/v1/industryops/sponsored-projects/",
                {
                    "title": f"Rollback Atomic {idx}",
                    "sponsorship_amount_paise": 200_000,
                    **extra,
                    "create_research_project": {
                        "department_id": str(d_a.id),
                        "project_code": f"RB-ATOM-{idx}",
                        "title": f"Atomic RP {idx}",
                        "project_type": ResearchProjectType.FACULTY_RESEARCH,
                        "principal_investigator_id": str(m_fac.id),
                        "initial_status": ResearchProjectStatus.PROPOSED,
                    },
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"rb-atom-{idx}",
            )
            assert r_rb.status_code == 400

        with tenant_context(t.id):
            assert ResearchProject.objects.for_tenant(t.id).count() == 0
            assert InnovationProject.objects.for_tenant(t.id).count() == 0
            assert SponsoredProject.objects.for_tenant(t.id).count() == 0
            assert OutboxEvent.objects.for_tenant(t.id).count() == 0

        # Race 1: Concurrent inline FACULTY_RESEARCH PROPOSED with final quota slot = 1
        quota_barrier = threading.Barrier(2, timeout=15)

        def _race_quota(worker_idx: int) -> int:
            cli = _auth_client_for_member(
                user=seed["users"]["iro"], tenant_id=t.id, membership=m_iro
            )
            try:
                quota_barrier.wait()
                resp = cli.post(
                    "/api/v1/industryops/sponsored-projects/",
                    {
                        "company_id": str(comp_active.id),
                        "title": f"Quota Race Grant {worker_idx}",
                        "sponsorship_amount_paise": 450_000,
                        "create_research_project": {
                            "department_id": str(d_a.id),
                            "project_code": f"RACE-Q-{worker_idx}",
                            "title": f"Race Fac RP {worker_idx}",
                            "project_type": ResearchProjectType.FACULTY_RESEARCH,
                            "principal_investigator_id": str(m_fac.id),
                            "initial_status": ResearchProjectStatus.PROPOSED,
                        },
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"race-q-{worker_idx}",
                )
                return int(resp.status_code)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            quota_statuses = sorted(pool.map(_race_quota, [1, 2]))
        assert quota_statuses == [201, 403]
        with tenant_context(t.id):
            assert ResearchProject.objects.for_tenant(t.id).count() == 1
            assert SponsoredProject.objects.for_tenant(t.id).count() == 1

        # Race 2: Concurrent link of the same existing ResearchProject -> [201, 409]
        with tenant_context(t.id):
            rp_target = ResearchProject.objects.create(
                tenant_id=t.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                project_code="RP-RACE-LINK",
                title="Target For Concurrent Link",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                created_by_membership_id=m_iro.id,
                status=ResearchProjectStatus.DRAFT,
            )

        link_barrier = threading.Barrier(2, timeout=15)

        def _race_link(worker_idx: int) -> int:
            cli = _auth_client_for_member(
                user=seed["users"]["iro"], tenant_id=t.id, membership=m_iro
            )
            try:
                link_barrier.wait()
                resp = cli.post(
                    "/api/v1/industryops/sponsored-projects/",
                    {
                        "company_id": str(comp_active.id),
                        "title": f"Concurrent Link {worker_idx}",
                        "sponsorship_amount_paise": 600_000,
                        "status": SponsoredProjectStatus.ACTIVE,
                        "research_project_id": str(rp_target.id),
                    },
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"race-link-{worker_idx}",
                )
                return int(resp.status_code)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            link_statuses = sorted(pool.map(_race_link, [1, 2]))
        assert link_statuses == [201, 409]

        # Race 3: Concurrent ACTIVE financial amendment with same expected_updated_at
        with tenant_context(t.id):
            sp_active = SponsoredProject.objects.for_tenant(t.id).get(
                research_project_id=rp_target.id
            )
        stale_ts = sp_active.updated_at.isoformat()
        amend_barrier = threading.Barrier(2, timeout=15)

        def _race_amend(worker_idx: int) -> int:
            cli = _auth_client_for_member(
                user=seed["users"]["iro"], tenant_id=t.id, membership=m_iro
            )
            try:
                amend_barrier.wait()
                resp = cli.patch(
                    f"/api/v1/industryops/sponsored-projects/{sp_active.id}/",
                    {
                        "sponsorship_amount_paise": 700_000 + worker_idx * 10_000,
                        "amendment_reason": f"Concurrent amend {worker_idx}",
                        "expected_updated_at": stale_ts,
                    },
                    format="json",
                )
                return int(resp.status_code)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            amend_statuses = sorted(pool.map(_race_amend, [1, 2]))
        assert amend_statuses == [200, 409]

        # Race 4: Concurrent duplicate Idempotency-Key creation -> advisory lock replay
        idem_barrier = threading.Barrier(2, timeout=15)
        idem_payload = {
            "company_id": str(comp_active.id),
            "title": "Concurrent Idem Grant",
            "sponsorship_amount_paise": 425_000,
            "create_research_project": {
                "department_id": str(d_a.id),
                "project_code": "RACE-IDEM-1",
                "title": "Concurrent Idem RP",
                "project_type": ResearchProjectType.STUDENT_PROJECT,
                "initial_status": ResearchProjectStatus.DRAFT,
            },
        }

        def _race_idem(_worker_idx: int) -> tuple[int, str, str, str | None]:
            cli = _auth_client_for_member(
                user=seed["users"]["iro"], tenant_id=t.id, membership=m_iro
            )
            try:
                idem_barrier.wait()
                resp = cli.post(
                    "/api/v1/industryops/sponsored-projects/",
                    idem_payload,
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="race-idem-concurrent-1",
                )
                return (
                    int(resp.status_code),
                    str(resp.data["id"]),
                    str(resp.data["research_project_id"]),
                    resp.get("X-Idempotent-Replay"),
                )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            idem_results = list(pool.map(_race_idem, [1, 2]))
        assert [row[0] for row in idem_results] == [201, 201]
        assert len({row[1] for row in idem_results}) == 1
        assert len({row[2] for row in idem_results}) == 1
        assert sorted(row[3] is not None for row in idem_results) == [False, True]
        idem_sp_id = uuid.UUID(idem_results[0][1])
        with tenant_context(t.id):
            assert (
                SponsoredProject.objects.for_tenant(t.id).filter(id=idem_sp_id).count()
                == 1
            )
            assert (
                ResearchProject.objects.for_tenant(t.id)
                .filter(project_code="RACE-IDEM-1")
                .count()
                == 1
            )
            assert (
                OutboxEvent.objects.for_tenant(t.id)
                .filter(
                    aggregate_id=idem_sp_id,
                    event_type="industryops.sponsored_project.created",
                )
                .count()
                == 1
            )
            assert (
                IdempotencyRecord.objects.for_tenant(t.id)
                .filter(idempotency_key="race-idem-concurrent-1")
                .count()
                == 1
            )

        # GOV-005 GRACE_PERIOD write restriction blocks POST & PATCH with 403
        with platform_admin_db_context():
            Subscription.objects.filter(tenant_id=t.id).update(
                status=SubscriptionStatus.GRACE_PERIOD,
                starts_at=timezone.now() - timedelta(days=366),
                expires_at=timezone.now() - timedelta(days=1),
                grace_period_days=5,
            )
        cache.delete(sub_state_cache_key(t.id))
        assert (
            iro_client.get(
                f"/api/v1/industryops/sponsored-projects/{sp_active.id}/"
            ).status_code
            == 200
        )
        assert (
            iro_client.post(
                "/api/v1/industryops/sponsored-projects/",
                {
                    "company_id": str(comp_active.id),
                    "title": "Blocked In Grace",
                    "sponsorship_amount_paise": 500_000,
                    "research_project_id": str(rp_target.id),
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="grace-block-post",
            ).status_code
            == 403
        )
        assert (
            iro_client.patch(
                f"/api/v1/industryops/sponsored-projects/{sp_active.id}/",
                {"title": "Blocked In Grace"},
                format="json",
            ).status_code
            == 403
        )
        _ = SubscriptionEntitlement

    def test_m66_stage2a_sow_idempotency_quarantine_and_av_pg16(self) -> None:
        """Verify SOW confirm persists quarantine on 413/415 & skips PENDING cache."""
        seed = self._seed_tenant(suffix=uuid.uuid4().hex[:8])
        t: Tenant = seed["tenant"]
        d_a, _, _ = seed["depts"]
        comp_active, _ = seed["companies"]
        m_iro = seed["memberships"]["iro"]
        iro_client = _auth_client_for_member(
            user=seed["users"]["iro"], tenant_id=t.id, membership=m_iro
        )

        def _create_sp(code: str, title: str) -> str:
            resp = iro_client.post(
                "/api/v1/industryops/sponsored-projects/",
                {
                    "company_id": str(comp_active.id),
                    "title": title,
                    "sponsorship_amount_paise": 500_000,
                    "create_research_project": {
                        "department_id": str(d_a.id),
                        "project_code": code,
                        "title": f"RP {code}",
                        "project_type": ResearchProjectType.STUDENT_PROJECT,
                        "initial_status": ResearchProjectStatus.DRAFT,
                    },
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"s2a-sow-sp-{code}",
            )
            assert resp.status_code == 201
            return str(resp.data["id"])

        sp_quarantine = _create_sp("SOWQ-01", "Quarantine SOW Project")
        sp_av_clean = _create_sp("SOWAV-01", "AV Clean SOW Project")
        sp_av_inf = _create_sp("SOWAV-02", "AV Infected SOW Project")

        valid_pdf = b"%PDF-1.4\n1 0 obj\n<< /Title (Valid SOW) >>\nendobj\n%%EOF\n"
        bad_magic = b"MZ\x90\x00renamed-executable-not-pdf"
        s3_settings = {
            "S3_BUCKET_NAME": "labops-test-bucket",
            "S3_ACCESS_KEY_ID": "test-access-key",
            "S3_SECRET_ACCESS_KEY": "test-secret-key",
            "S3_ENDPOINT_URL": "https://s3.labops.test",
            "MALWARE_SCAN_ENABLED": False,
        }

        # Case 1: Invalid non-PDF (415) + Idempotency-Key -> quarantine, uncached
        deleted_non_pdf: list[str] = []
        s3_bad_magic = _fake_s3_client(bad_magic, deleted_keys=deleted_non_pdf)
        with (
            override_settings(**s3_settings),
            patch(
                "apps.documents.services.create_s3_client",
                return_value=s3_bad_magic,
            ),
        ):
            up_bad = iro_client.post(
                f"/api/v1/industryops/sponsored-projects/{sp_quarantine}/sow/upload-url/",
                {
                    "original_filename": "fake-sow.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(bad_magic),
                },
                format="json",
            )
            assert up_bad.status_code == 201
            f_bad_id = up_bad.data["file_record_id"]
            f_bad_key = up_bad.data["s3_key"]

            cf_bad = iro_client.post(
                f"/api/v1/industryops/sponsored-projects/{sp_quarantine}/sow/confirm/",
                {"file_record_id": f_bad_id, "title": "Bad Magic SOW"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-idem-bad-magic",
                HTTP_X_REQUEST_ID="req-sow-bad-magic-01",
            )
            assert cf_bad.status_code == 415
            assert deleted_non_pdf == [f_bad_key]

            with tenant_context(t.id):
                f_bad = FileRecord.objects.for_tenant(t.id).get(id=f_bad_id)
                assert f_bad.upload_status == FileUploadStatus.QUARANTINED
                assert f_bad.scan_status == FileScanStatus.INFECTED
                assert (
                    IdempotencyRecord.objects.for_tenant(t.id)
                    .filter(idempotency_key="sow-idem-bad-magic")
                    .count()
                    == 0
                )
                assert (
                    AuditLog.objects.for_tenant(t.id)
                    .filter(
                        resource_type="file_record",
                        resource_id=uuid.UUID(str(f_bad_id)),
                        action="document.quarantined",
                    )
                    .exists()
                )

            # Retry with same Idempotency-Key runs live and rejects QUARANTINED -> 409
            cf_bad_retry = iro_client.post(
                f"/api/v1/industryops/sponsored-projects/{sp_quarantine}/sow/confirm/",
                {"file_record_id": f_bad_id, "title": "Bad Magic SOW"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-idem-bad-magic",
            )
            assert cf_bad_retry.status_code == 409

        # Case 2: Oversized S3 upload (413) with Idempotency-Key -> quarantine commits
        deleted_oversized: list[str] = []
        s3_oversized = _fake_s3_client(
            valid_pdf,
            content_length=100 * 1024 * 1024,
            deleted_keys=deleted_oversized,
        )
        with (
            override_settings(**s3_settings),
            patch(
                "apps.documents.services.create_s3_client",
                return_value=s3_oversized,
            ),
        ):
            up_big = iro_client.post(
                f"/api/v1/industryops/sponsored-projects/{sp_quarantine}/sow/upload-url/",
                {
                    "original_filename": "oversized-sow.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(valid_pdf),
                },
                format="json",
            )
            assert up_big.status_code == 201
            f_big_id = up_big.data["file_record_id"]
            f_big_key = up_big.data["s3_key"]

            cf_big = iro_client.post(
                f"/api/v1/industryops/sponsored-projects/{sp_quarantine}/sow/confirm/",
                {"file_record_id": f_big_id, "title": "Oversized SOW"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-idem-oversized",
            )
            assert cf_big.status_code == 413
            assert deleted_oversized == [f_big_key]

            with tenant_context(t.id):
                f_big = FileRecord.objects.for_tenant(t.id).get(id=f_big_id)
                assert f_big.upload_status == FileUploadStatus.QUARANTINED
                assert f_big.scan_status == FileScanStatus.SKIPPED
                assert (
                    IdempotencyRecord.objects.for_tenant(t.id)
                    .filter(idempotency_key="sow-idem-oversized")
                    .count()
                    == 0
                )
                assert (
                    AuditLog.objects.for_tenant(t.id)
                    .filter(
                        resource_type="file_record",
                        resource_id=uuid.UUID(str(f_big_id)),
                        action="document.quarantined",
                    )
                    .exists()
                )

            assert (
                iro_client.post(
                    f"/api/v1/industryops/sponsored-projects/{sp_quarantine}/sow/confirm/",
                    {"file_record_id": f_big_id, "title": "Oversized SOW"},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="sow-idem-oversized",
                ).status_code
                == 409
            )

        # Case 3: MALWARE_SCAN_ENABLED=True -> PENDING uncached -> AV -> replay
        deleted_av: list[str] = []
        s3_av = _fake_s3_client(valid_pdf, deleted_keys=deleted_av)
        av_settings = {**s3_settings, "MALWARE_SCAN_ENABLED": True}
        with (
            override_settings(**av_settings),
            patch("apps.documents.services.create_s3_client", return_value=s3_av),
            patch("apps.documents.tasks.create_s3_client", return_value=s3_av),
        ):
            up_av = iro_client.post(
                f"/api/v1/industryops/sponsored-projects/{sp_av_clean}/sow/upload-url/",
                {
                    "original_filename": "av-clean-sow.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(valid_pdf),
                },
                format="json",
            )
            assert up_av.status_code == 201
            f_clean_id = up_av.data["file_record_id"]

            cf_pending = iro_client.post(
                f"/api/v1/industryops/sponsored-projects/{sp_av_clean}/sow/confirm/",
                {"file_record_id": f_clean_id, "title": "AV Pending SOW"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-idem-av-clean",
            )
            assert cf_pending.status_code == 200
            assert cf_pending.data["upload_status"] == FileUploadStatus.PENDING_UPLOAD
            assert cf_pending.data["scan_status"] == FileScanStatus.PENDING
            assert "X-Idempotent-Replay" not in cf_pending

            with tenant_context(t.id):
                assert (
                    IdempotencyRecord.objects.for_tenant(t.id)
                    .filter(idempotency_key="sow-idem-av-clean")
                    .count()
                    == 0
                )

            with patch(
                "apps.documents.tasks.scan_stream_with_clamav",
                return_value=(True, "OK"),
            ):
                assert scan_uploaded_document(str(t.id), str(f_clean_id)) == "CLEAN"

            # Same key post-scan hits live handler -> AVAILABLE (200) & caches record
            cf_live_avail = iro_client.post(
                f"/api/v1/industryops/sponsored-projects/{sp_av_clean}/sow/confirm/",
                {"file_record_id": f_clean_id, "title": "AV Pending SOW"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-idem-av-clean",
            )
            assert cf_live_avail.status_code == 200
            assert cf_live_avail.data["upload_status"] == FileUploadStatus.AVAILABLE
            assert cf_live_avail.data["scan_status"] == FileScanStatus.CLEAN
            assert "X-Idempotent-Replay" not in cf_live_avail

            with tenant_context(t.id):
                assert (
                    IdempotencyRecord.objects.for_tenant(t.id)
                    .filter(idempotency_key="sow-idem-av-clean")
                    .count()
                    == 1
                )

            # Next identical retry replays cached AVAILABLE response with header
            cf_avail_replay = iro_client.post(
                f"/api/v1/industryops/sponsored-projects/{sp_av_clean}/sow/confirm/",
                {"file_record_id": f_clean_id, "title": "AV Pending SOW"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-idem-av-clean",
            )
            assert cf_avail_replay.status_code == 200
            assert cf_avail_replay.data["upload_status"] == FileUploadStatus.AVAILABLE
            assert cf_avail_replay["X-Idempotent-Replay"] == "true"

            # Same key + changed payload -> 422 IdempotencyKeyMismatchError
            assert (
                iro_client.post(
                    f"/api/v1/industryops/sponsored-projects/{sp_av_clean}/sow/confirm/",
                    {"file_record_id": f_clean_id, "title": "Tampered SOW Title"},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="sow-idem-av-clean",
                ).status_code
                == 422
            )

            # Infected AV scan after PENDING_UPLOAD confirm -> QUARANTINED + retry 409
            up_inf = iro_client.post(
                f"/api/v1/industryops/sponsored-projects/{sp_av_inf}/sow/upload-url/",
                {
                    "original_filename": "av-infected-sow.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(valid_pdf),
                },
                format="json",
            )
            assert up_inf.status_code == 201
            f_inf_id = up_inf.data["file_record_id"]
            f_inf_key = up_inf.data["s3_key"]

            cf_inf_pending = iro_client.post(
                f"/api/v1/industryops/sponsored-projects/{sp_av_inf}/sow/confirm/",
                {"file_record_id": f_inf_id, "title": "AV Infected SOW"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-idem-av-inf",
            )
            assert cf_inf_pending.status_code == 200
            assert (
                cf_inf_pending.data["upload_status"] == FileUploadStatus.PENDING_UPLOAD
            )

            with patch(
                "apps.documents.tasks.scan_stream_with_clamav",
                return_value=(False, "Win.Test.EICAR_HDB-1"),
            ):
                assert scan_uploaded_document(str(t.id), str(f_inf_id)) == "QUARANTINED"
            assert deleted_av == [f_inf_key]

            with tenant_context(t.id):
                f_inf = FileRecord.objects.for_tenant(t.id).get(id=f_inf_id)
                assert f_inf.upload_status == FileUploadStatus.QUARANTINED
                assert f_inf.scan_status == FileScanStatus.INFECTED
                assert (
                    IdempotencyRecord.objects.for_tenant(t.id)
                    .filter(idempotency_key="sow-idem-av-inf")
                    .count()
                    == 0
                )
                assert (
                    AuditLog.objects.for_tenant(t.id)
                    .filter(
                        resource_type="file_record",
                        resource_id=uuid.UUID(str(f_inf_id)),
                        action="document.quarantined",
                    )
                    .exists()
                )

            assert (
                iro_client.post(
                    f"/api/v1/industryops/sponsored-projects/{sp_av_inf}/sow/confirm/",
                    {"file_record_id": f_inf_id, "title": "AV Infected SOW"},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY="sow-idem-av-inf",
                ).status_code
                == 409
            )
            assert (
                iro_client.get(
                    f"/api/v1/industryops/sponsored-projects/{sp_av_inf}/sow/download-url/",
                ).status_code
                == 403
            )
