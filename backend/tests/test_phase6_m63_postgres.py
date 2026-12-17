"""Real PostgreSQL 16 integration, RLS, concurrency & Beat tests for M6.3."""

from __future__ import annotations

import io
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from typing import Any, cast
from unittest.mock import patch

import pytest
from django.db import DatabaseError, IntegrityError, connections, transaction
from django.db.migrations.recorder import MigrationRecorder
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.industryops.enums import CompanyStatus, MouRenewalStatus, MouStatus
from apps.industryops.models import Company, MouAgreement, MouStatusHistory
from apps.industryops.services import run_daily_mou_expiry_sweep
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
from apps.outbox.models import OutboxEvent
from apps.outbox.services import dispatch_outbox_batch
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    Permission,
    PermissionOverrideEffect,
)
from apps.permissions.role_services import seed_tenant_default_roles
from apps.subscriptions.models import EntitlementKey, SubscriptionStatus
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
            user_agent="pytest-m63-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


def _fake_s3_client(
    payload_bytes: bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n",
) -> Any:
    class _FakeS3:
        def generate_presigned_url(
            self, operation: str, Params: dict[str, Any], ExpiresIn: int
        ) -> str:
            key = Params.get("Key", "object")
            return f"https://s3.labops.test/{operation}?key={key}&expires={ExpiresIn}"

        def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:
            return {"ContentLength": len(payload_bytes)}

        def get_object(
            self, Bucket: str, Key: str, Range: str | None = None
        ) -> dict[str, Any]:
            body = payload_bytes[:64] if Range else payload_bytes
            return {"Body": io.BytesIO(body)}

        def delete_object(self, Bucket: str, Key: str) -> dict[str, Any]:
            return {}

    return _FakeS3()


@pytest.mark.postgres_rls
class TestPhase6M63PostgresIntegration(TransactionTestCase):
    """Exercise M6.3 migration 0003, D-02, D-07, renewal races, RLS & Beat on PG16."""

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
                name=f"M63 Inst {suffix}",
                slug=f"m63-{suffix}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name=f"M63 Legal {suffix}",
                billing_email=f"billing-{suffix}@labops.internal",
                timezone=tz_name,
                status=TenantStatus.ACTIVE,
            )
            admin_u = User.objects.create_user(
                email=f"admin-{suffix}@labops.internal",
                password="StrongPassword!123",
                full_name=f"Admin {suffix}",
                status=UserStatus.ACTIVE,
            )
            iro_u = User.objects.create_user(
                email=f"iro-{suffix}@labops.internal",
                password="StrongPassword!123",
                full_name=f"IRO {suffix}",
                status=UserStatus.ACTIVE,
            )
            campus_a_u = User.objects.create_user(
                email=f"cmpa-{suffix}@labops.internal",
                password="StrongPassword!123",
                full_name=f"Campus A Admin {suffix}",
                status=UserStatus.ACTIVE,
            )
            campus_b_u = User.objects.create_user(
                email=f"cmpb-{suffix}@labops.internal",
                password="StrongPassword!123",
                full_name=f"Campus B Admin {suffix}",
                status=UserStatus.ACTIVE,
            )
            dept_u = User.objects.create_user(
                email=f"dept-{suffix}@labops.internal",
                password="StrongPassword!123",
                full_name=f"Dept Head {suffix}",
                status=UserStatus.ACTIVE,
            )
            fac_u = User.objects.create_user(
                email=f"fac-{suffix}@labops.internal",
                password="StrongPassword!123",
                full_name=f"Faculty Reader {suffix}",
                status=UserStatus.ACTIVE,
            )
        self._cleanup_tenants.append(tenant.id)
        self._cleanup_users.extend(
            [admin_u.id, iro_u.id, campus_a_u.id, campus_b_u.id, dept_u.id, fac_u.id]
        )

        _sub, _ents = provision_subscription_for_tenant(
            tenant_id=tenant.id,
            initial_status=SubscriptionStatus.ACTIVE,
            limits_override={EntitlementKey.MAX_COMPANIES: 50},
        )

        with tenant_context(tenant.id):
            roles = seed_tenant_default_roles(tenant_id=tenant.id).roles_by_slug
            c_a = Campus.objects.create(
                tenant_id=tenant.id, name="Campus Alpha", code=f"CA{suffix[:4].upper()}"
            )
            c_b = Campus.objects.create(
                tenant_id=tenant.id, name="Campus Beta", code=f"CB{suffix[:4].upper()}"
            )
            d_a = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=c_a.id,
                name="ECE",
                code=f"ECE{suffix[:3].upper()}",
            )
            d_b = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=c_b.id,
                name="ME",
                code=f"ME{suffix[:3].upper()}",
            )

            m_admin = Membership.objects.create(
                tenant_id=tenant.id,
                user=admin_u,
                employee_code=f"ADM-{suffix[:6]}",
                scope_level=ScopeLevel.TENANT,
            )
            m_iro = Membership.objects.create(
                tenant_id=tenant.id,
                user=iro_u,
                employee_code=f"IRO-{suffix[:6]}",
                scope_level=ScopeLevel.TENANT,
            )
            m_cmp_a = Membership.objects.create(
                tenant_id=tenant.id,
                user=campus_a_u,
                employee_code=f"CMA-{suffix[:6]}",
                primary_campus_id=c_a.id,
                scope_level=ScopeLevel.CAMPUS,
                scoped_campus_ids=[str(c_a.id)],
            )
            m_cmp_b = Membership.objects.create(
                tenant_id=tenant.id,
                user=campus_b_u,
                employee_code=f"CMB-{suffix[:6]}",
                primary_campus_id=c_b.id,
                scope_level=ScopeLevel.CAMPUS,
                scoped_campus_ids=[str(c_b.id)],
            )
            m_dept = Membership.objects.create(
                tenant_id=tenant.id,
                user=dept_u,
                employee_code=f"DPT-{suffix[:6]}",
                primary_campus_id=c_a.id,
                primary_department_id=d_a.id,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(c_a.id)],
                scoped_department_ids=[str(d_a.id)],
            )
            m_fac = Membership.objects.create(
                tenant_id=tenant.id,
                user=fac_u,
                employee_code=f"FAC-{suffix[:6]}",
                primary_campus_id=c_a.id,
                primary_department_id=d_a.id,
                scope_level=ScopeLevel.TENANT,
            )

            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=m_admin.id,
                role_id=roles["institution_admin"].id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=m_iro.id,
                role_id=roles["industry_relations_officer"].id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=m_cmp_a.id,
                role_id=roles["campus_admin"].id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=m_cmp_b.id,
                role_id=roles["campus_admin"].id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=m_dept.id,
                role_id=roles["department_head"].id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=m_fac.id,
                role_id=roles["faculty_member"].id,
            )

            company_active = Company.objects.create(
                tenant_id=tenant.id,
                name=f"Acme Robotics {suffix}",
                status=CompanyStatus.ACTIVE,
                owner_membership_id=m_iro.id,
            )
            company_inactive = Company.objects.create(
                tenant_id=tenant.id,
                name=f"Retired Corp {suffix}",
                status=CompanyStatus.INACTIVE,
                owner_membership_id=m_iro.id,
            )

        return {
            "tenant": tenant,
            "roles": roles,
            "campus_a": c_a,
            "campus_b": c_b,
            "dept_a": d_a,
            "dept_b": d_b,
            "admin_user": admin_u,
            "iro_user": iro_u,
            "campus_a_user": campus_a_u,
            "campus_b_user": campus_b_u,
            "dept_user": dept_u,
            "fac_user": fac_u,
            "m_admin": m_admin,
            "m_iro": m_iro,
            "m_cmp_a": m_cmp_a,
            "m_cmp_b": m_cmp_b,
            "m_dept": m_dept,
            "m_fac": m_fac,
            "company_active": company_active,
            "company_inactive": company_inactive,
        }

    def test_m63_schema_constraints_rls_and_reversibility(self) -> None:
        """Verify 0003 PG constraints, FORCE RLS, cross-tenant FK, & immutability."""
        tag = generate_uuid7().hex[-8:]
        env_a = self._seed_tenant(suffix=f"a-{tag}", tz_name="Asia/Kolkata")
        env_b = self._seed_tenant(suffix=f"b-{tag}", tz_name="America/Los_Angeles")
        t_a: Tenant = env_a["tenant"]
        t_b: Tenant = env_b["tenant"]

        # Verify PG constraints & role attributes
        with connections["default"].cursor() as cur:
            cur.execute("SELECT current_user;")
            assert cur.fetchone()[0] == "labops_app"

            cur.execute(
                "SELECT c.conname, c.confdeltype "
                "FROM pg_constraint c "
                "JOIN pg_class tbl ON tbl.oid = c.conrelid "
                "WHERE tbl.relname = 'mou_agreements' "
                "  AND c.conname = 'fk_mous_predecessor';"
            )
            fk_row = cur.fetchone()
            assert fk_row == ("fk_mous_predecessor", "r")

            # Unbound labops_app query returns 0 rows under FORCE RLS
            cur.execute("SELECT COUNT(*) FROM mou_agreements;")
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT COUNT(*) FROM mou_status_history;")
            assert cur.fetchone()[0] == 0

        # DB-level constraints inside tenant context
        with tenant_context(t_a.id):
            with pytest.raises(IntegrityError), transaction.atomic():
                MouAgreement.objects.create(
                    tenant_id=t_a.id,
                    company_id=env_a["company_active"].id,
                    campus_id=None,
                    department_id=env_a["dept_a"].id,
                    reference_number="CHK-DEPT-NO-CAMPUS",
                    title="Invalid Org Scope",
                    start_date=date(2026, 1, 1),
                    created_by_membership_id=env_a["m_iro"].id,
                )

            mou_a = MouAgreement.objects.create(
                tenant_id=t_a.id,
                company_id=env_a["company_active"].id,
                campus_id=env_a["campus_a"].id,
                department_id=env_a["dept_a"].id,
                reference_number="  MOU-NORM-101  ",
                title="Original Alpha",
                start_date=date(2026, 1, 1),
                created_by_membership_id=env_a["m_iro"].id,
            )
            # Case/whitespace collision rejected by uq_mou_tenant_ref_lower
            with pytest.raises(IntegrityError), transaction.atomic():
                MouAgreement.objects.create(
                    tenant_id=t_a.id,
                    company_id=env_a["company_active"].id,
                    reference_number="mou-norm-101",
                    title="Duplicate Collision",
                    start_date=date(2026, 2, 1),
                    created_by_membership_id=env_a["m_iro"].id,
                )

            # Self-predecessor rejected by chk_mou_no_self_predecessor
            self_id = generate_uuid7()
            with pytest.raises(IntegrityError), transaction.atomic():
                MouAgreement.objects.create(
                    id=self_id,
                    tenant_id=t_a.id,
                    company_id=env_a["company_active"].id,
                    predecessor_mou_id=self_id,
                    reference_number="MOU-SELF-REF",
                    title="Self Cycle",
                    start_date=date(2026, 1, 1),
                    created_by_membership_id=env_a["m_iro"].id,
                )

            # Immutable mou_status_history rejects UPDATE/DELETE under PG rules
            hist = MouStatusHistory.objects.create(
                tenant_id=t_a.id,
                mou_id=mou_a.id,
                from_status=None,
                to_status=MouStatus.DRAFT,
                changed_by_membership_id=env_a["m_iro"].id,
                remarks="Initial draft",
            )
            with (
                pytest.raises(DatabaseError),
                transaction.atomic(),
                connections["default"].cursor() as cur,
            ):
                cur.execute(
                    "UPDATE mou_status_history SET remarks = 'x' WHERE id = %s;",
                    [str(hist.id)],
                )
            with (
                pytest.raises(DatabaseError),
                transaction.atomic(),
                connections["default"].cursor() as cur,
            ):
                cur.execute(
                    "DELETE FROM mou_status_history WHERE id = %s;",
                    [str(hist.id)],
                )

        # Tenant B can reuse identical ref; cannot link Tenant A predecessor
        with tenant_context(t_b.id):
            mou_b = MouAgreement.objects.create(
                tenant_id=t_b.id,
                company_id=env_b["company_active"].id,
                reference_number="mou-norm-101",
                title="Beta Separate Tenant",
                start_date=date(2026, 1, 1),
                created_by_membership_id=env_b["m_iro"].id,
            )
            assert mou_b.reference_number == "mou-norm-101"

            with pytest.raises(IntegrityError), transaction.atomic():
                MouAgreement.objects.create(
                    tenant_id=t_b.id,
                    company_id=env_b["company_active"].id,
                    predecessor_mou_id=mou_a.id,
                    reference_number="MOU-CROSS-TENANT-LINK",
                    title="Cross Tenant Injection",
                    start_date=date(2026, 3, 1),
                    created_by_membership_id=env_b["m_iro"].id,
                )

        # Verify 0003 catalog state, FORCE RLS & runtime DDL denial under labops_app
        applied_migs = set(
            MigrationRecorder.Migration.objects.filter(app="industryops").values_list(
                "name", flat=True
            )
        )
        assert "0003_mou_predecessor_and_org_scope" in applied_migs
        with connections["default"].cursor() as cur:
            cur.execute(
                "SELECT c.conname FROM pg_constraint c "
                "JOIN pg_class tbl ON tbl.oid = c.conrelid "
                "WHERE tbl.relname = 'mou_agreements';"
            )
            con_names = {row[0] for row in cur.fetchall()}
            assert {
                "chk_mou_dept_requires_campus",
                "chk_mou_no_self_predecessor",
                "fk_mous_predecessor",
            } <= con_names

            cur.execute(
                "SELECT indexname, indexdef FROM pg_indexes "
                "WHERE schemaname = 'public' AND tablename = 'mou_agreements' "
                "  AND indexname IN ('uq_mou_tenant_ref_lower', 'uq_mou_predecessor');"
            )
            idx_defs = {row[0]: str(row[1]).lower() for row in cur.fetchall()}
            assert "uq_mou_tenant_ref_lower" in idx_defs
            ref_idx = idx_defs["uq_mou_tenant_ref_lower"]
            assert "create unique index" in ref_idx
            assert (
                "lower(trim(both from reference_number))" in ref_idx
                or "lower(btrim(" in ref_idx
            )
            assert "uq_mou_predecessor" in idx_defs
            assert "create unique index" in idx_defs["uq_mou_predecessor"]
            assert "predecessor_mou_id is not null" in idx_defs["uq_mou_predecessor"]

            cur.execute(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE relname IN ('mou_agreements', 'mou_status_history');"
            )
            assert set(cur.fetchall()) == {
                ("mou_agreements", True, True),
                ("mou_status_history", True, True),
            }
            cur.execute(
                "SELECT COUNT(*) FROM pg_policies "
                "WHERE policyname LIKE '\\_tmp\\_m63\\_%' ESCAPE '\\';"
            )
            assert cur.fetchone()[0] == 0

            with pytest.raises(DatabaseError), transaction.atomic():
                cur.execute(
                    "ALTER TABLE mou_agreements "
                    "DROP CONSTRAINT chk_mou_dept_requires_campus;"
                )

        with tenant_context(t_a.id):
            assert MouAgreement.objects.for_tenant(t_a.id).filter(id=mou_a.id).exists()

    def test_m63_api_lifecycle_d02_d07_and_concurrent_renewal_race(self) -> None:
        """Exercise REST API, PDF-only D-02, D-07 scope, & renewal race."""
        tag = generate_uuid7().hex[-8:]
        env = self._seed_tenant(suffix=f"api-{tag}")
        env_other = self._seed_tenant(suffix=f"oth-{tag}")
        tenant: Tenant = env["tenant"]

        iro_client = _auth_client_for_member(
            user=env["iro_user"], tenant_id=tenant.id, membership=env["m_iro"]
        )
        cmp_a_client = _auth_client_for_member(
            user=env["campus_a_user"], tenant_id=tenant.id, membership=env["m_cmp_a"]
        )
        cmp_b_client = _auth_client_for_member(
            user=env["campus_b_user"], tenant_id=tenant.id, membership=env["m_cmp_b"]
        )
        dept_client = _auth_client_for_member(
            user=env["dept_user"], tenant_id=tenant.id, membership=env["m_dept"]
        )
        fac_client = _auth_client_for_member(
            user=env["fac_user"], tenant_id=tenant.id, membership=env["m_fac"]
        )
        other_tenant_client = _auth_client_for_member(
            user=env_other["iro_user"],
            tenant_id=env_other["tenant"].id,
            membership=env_other["m_iro"],
        )

        # Reject INACTIVE company & explicit non-DRAFT create
        assert (
            iro_client.post(
                "/api/v1/industryops/mous/",
                {
                    "company_id": str(env["company_inactive"].id),
                    "reference_number": f"MOU-INACT-{tag}",
                    "title": "Blocked Inactive",
                    "start_date": "2026-01-01",
                },
                format="json",
            ).status_code
            == 400
        )
        assert (
            iro_client.post(
                "/api/v1/industryops/mous/",
                {
                    "company_id": str(env["company_active"].id),
                    "reference_number": f"MOU-ACT-{tag}",
                    "title": "Must Start Draft",
                    "start_date": "2026-01-01",
                    "status": "ACTIVE",
                },
                format="json",
            ).status_code
            == 400
        )

        # Campus A Admin creates a Campus A MoU on IRO-owned active company
        create_res = cmp_a_client.post(
            "/api/v1/industryops/mous/",
            {
                "company_id": str(env["company_active"].id),
                "department_id": str(env["dept_a"].id),
                "reference_number": f"  MOU-CMPA-{tag} ",
                "title": "Campus A VLSI Lab MoU",
                "start_date": "2026-01-01",
                "end_date": "2026-07-01",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"mou-create-{tag}",
        )
        assert create_res.status_code == 201
        mou_id = create_res.json()["id"]
        assert create_res.json()["campus_id"] == str(env["campus_a"].id)
        assert create_res.json()["status"] == "DRAFT"

        # Case/whitespace collision returns 409 DUPLICATE_RESOURCE
        dup_res = iro_client.post(
            "/api/v1/industryops/mous/",
            {
                "company_id": str(env["company_active"].id),
                "reference_number": f"mou-cmpa-{tag.lower()}",
                "title": "Duplicate",
                "start_date": "2026-01-01",
            },
            format="json",
        )
        assert dup_res.status_code == 409

        # Cannot activate DRAFT without signed PDF
        no_pdf_act = cmp_a_client.patch(
            f"/api/v1/industryops/mous/{mou_id}/",
            {"status": "ACTIVE"},
            format="json",
        )
        assert no_pdf_act.status_code == 409

        # Institution-wide (NULL, NULL) MoU stays hidden from CAMPUS & DEPT
        null_res = iro_client.post(
            "/api/v1/industryops/mous/",
            {
                "company_id": str(env["company_active"].id),
                "reference_number": f"MOU-TENANT-{tag}",
                "title": "Institution-Wide MoU",
                "start_date": "2026-01-01",
                "end_date": "2026-08-01",
            },
            format="json",
        )
        assert null_res.status_code == 201
        null_mou_id = null_res.json()["id"]

        assert (
            cmp_a_client.get(f"/api/v1/industryops/mous/{null_mou_id}/").status_code
            == 403
        )
        assert (
            cmp_b_client.get(f"/api/v1/industryops/mous/{mou_id}/").status_code == 403
        )
        assert (
            dept_client.get(f"/api/v1/industryops/mous/{null_mou_id}/").status_code
            == 403
        )
        assert (
            other_tenant_client.get(f"/api/v1/industryops/mous/{mou_id}/").status_code
            == 404
        )

        # Upload & confirm real PDF bytes (non-PDF & truncated/spoofed PDFs rejected)
        valid_pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
        spoofed_png = b"\x89PNG\r\n\x1a\nfake-pdf-payload"
        truncated_pdf = b"%PDF-1.4\n1 0 obj\n<< /Truncated"
        current_payload = {"data": valid_pdf}

        class _MutableS3:
            def generate_presigned_url(
                self, operation: str, Params: dict[str, Any], ExpiresIn: int
            ) -> str:
                key = Params.get("Key", "object")
                return (
                    f"https://s3.labops.test/{operation}?key={key}&expires={ExpiresIn}"
                )

            def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:
                return {"ContentLength": len(current_payload["data"])}

            def get_object(
                self, Bucket: str, Key: str, Range: str | None = None
            ) -> dict[str, Any]:
                raw = current_payload["data"]
                body = raw[:64] if Range else raw
                return {"Body": io.BytesIO(body)}

            def delete_object(self, Bucket: str, Key: str) -> dict[str, Any]:
                return {}

        fake_s3 = _MutableS3()
        with (
            override_settings(
                S3_BUCKET_NAME="labops-test-bucket",
                MALWARE_SCAN_ENABLED=False,
            ),
            patch(
                "apps.documents.services._require_configured_s3",
                return_value=(fake_s3, "labops-test-bucket"),
            ),
        ):
            bad_up = cmp_a_client.post(
                f"/api/v1/industryops/mous/{mou_id}/signed-document/upload-url/",
                {
                    "original_filename": "not-a-pdf.docx",
                    "mime_type": (
                        "application/vnd.openxmlformats-officedocument"
                        ".wordprocessingml.document"
                    ),
                    "size_bytes": 1024,
                },
                format="json",
            )
            assert bad_up.status_code == 415

            bad_shared = iro_client.post(
                "/api/v1/documents/upload-url/",
                {
                    "module": "industryops",
                    "resource_type": "mou",
                    "resource_id": mou_id,
                    "original_filename": "img.png",
                    "mime_type": "image/png",
                    "size_bytes": 512,
                },
                format="json",
            )
            assert bad_shared.status_code == 415

            # Spoofed PNG renamed as .pdf gets quarantined cleanly with 415
            current_payload["data"] = spoofed_png
            up_spoof = cmp_a_client.post(
                f"/api/v1/industryops/mous/{mou_id}/signed-document/upload-url/",
                {
                    "original_filename": "renamed-image.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(spoofed_png),
                },
                format="json",
            )
            assert up_spoof.status_code == 201
            spoof_file_id = up_spoof.json()["file_record_id"]
            assert (
                cmp_a_client.post(
                    f"/api/v1/documents/{spoof_file_id}/confirm/", {}, format="json"
                ).status_code
                == 415
            )

            # Truncated PDF missing %%EOF gets quarantined cleanly with 415
            current_payload["data"] = truncated_pdf
            up_trunc = cmp_a_client.post(
                f"/api/v1/industryops/mous/{mou_id}/signed-document/upload-url/",
                {
                    "original_filename": "truncated.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(truncated_pdf),
                },
                format="json",
            )
            assert up_trunc.status_code == 201
            trunc_file_id = up_trunc.json()["file_record_id"]
            assert (
                cmp_a_client.post(
                    f"/api/v1/documents/{trunc_file_id}/confirm/", {}, format="json"
                ).status_code
                == 415
            )

            current_payload["data"] = valid_pdf
            up_ok = cmp_a_client.post(
                f"/api/v1/industryops/mous/{mou_id}/signed-document/upload-url/",
                {
                    "original_filename": "mou-signed.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(valid_pdf),
                },
                format="json",
            )
            assert up_ok.status_code == 201
            file_id = up_ok.json()["file_record_id"]

            conf_ok = cmp_a_client.post(
                f"/api/v1/documents/{file_id}/confirm/", {}, format="json"
            )
            assert conf_ok.status_code == 200
            assert conf_ok.json()["upload_status"] == FileUploadStatus.AVAILABLE

            # Attach & activate DRAFT -> ACTIVE
            act_ok = cmp_a_client.patch(
                f"/api/v1/industryops/mous/{mou_id}/",
                {"signed_document_id": file_id, "status": "ACTIVE"},
                format="json",
            )
            assert act_ok.status_code == 200
            assert act_ok.json()["status"] == "ACTIVE"

            # D-02: dept_head / faculty read metadata 200, blocked 403 on PDF routes
            assert (
                dept_client.get(f"/api/v1/industryops/mous/{mou_id}/").status_code
                == 200
            )
            assert (
                fac_client.get(f"/api/v1/industryops/mous/{mou_id}/").status_code == 200
            )
            assert (
                dept_client.get(
                    f"/api/v1/industryops/mous/{mou_id}/signed-document/download-url/"
                ).status_code
                == 403
            )
            assert (
                fac_client.get(
                    f"/api/v1/industryops/mous/{mou_id}/signed-document/download-url/"
                ).status_code
                == 403
            )
            assert (
                fac_client.get(f"/api/v1/documents/{file_id}/download-url/").status_code
                == 403
            )

            # Authorized Campus A Admin downloads; Campus B blocked 403
            assert (
                cmp_a_client.get(
                    f"/api/v1/industryops/mous/{mou_id}/signed-document/download-url/"
                ).status_code
                == 200
            )
            assert (
                cmp_a_client.get(
                    f"/api/v1/documents/{file_id}/download-url/"
                ).status_code
                == 200
            )
            assert (
                cmp_b_client.get(
                    f"/api/v1/documents/{file_id}/download-url/"
                ).status_code
                == 403
            )

        # Concurrent renewal race: strictly 1 x 201 + 1 x 409 via uq_mou_predecessor
        def _run_renew(idx: int) -> int:
            try:
                c = _auth_client_for_member(
                    user=env["iro_user"], tenant_id=tenant.id, membership=env["m_iro"]
                )
                r = c.post(
                    f"/api/v1/industryops/mous/{mou_id}/renew/",
                    {
                        "reference_number": f"MOU-SUCC-{idx}-{tag}",
                        "start_date": "2026-07-02",
                        "end_date": "2028-07-01",
                    },
                    format="json",
                )
                return int(r.status_code)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(_run_renew, [1, 2]))
        assert sorted(statuses) == [201, 409]
        with tenant_context(tenant.id):
            assert (
                MouAgreement.objects.for_tenant(tenant.id)
                .filter(predecessor_mou_id=mou_id)
                .count()
                == 1
            )
            pred_row = MouAgreement.objects.for_tenant(tenant.id).get(id=mou_id)
            assert pred_row.status == MouStatus.RENEWED
            assert pred_row.renewal_status == MouRenewalStatus.RENEWED

    def test_m63_beat_expiry_timezone_idempotency_recipients_and_recovery(
        self,
    ) -> None:
        """Exercise Beat sweep across timezones, concurrency & outbox dispatch."""
        tag = generate_uuid7().hex[-8:]
        # LA is UTC-7 during DST (2026-06-02 02:00 UTC = LA 2026-06-01, IST 2026-06-02)
        env_ist = self._seed_tenant(suffix=f"ist-{tag}", tz_name="Asia/Kolkata")
        env_la = self._seed_tenant(suffix=f"la-{tag}", tz_name="America/Los_Angeles")
        t_ist: Tenant = env_ist["tenant"]
        t_la: Tenant = env_la["tenant"]

        with tenant_context(t_ist.id):
            fr_ist = FileRecord.objects.create(
                tenant_id=t_ist.id,
                module=DocumentModule.INDUSTRYOPS,
                original_filename="ist.pdf",
                s3_key=f"tenants/{t_ist.id}/industryops/mou/{generate_uuid7()}_ist.pdf",
                mime_type="application/pdf",
                size_bytes=256,
                upload_status=FileUploadStatus.AVAILABLE,
                scan_status=FileScanStatus.CLEAN,
                uploaded_by_membership_id=env_ist["m_iro"].id,
            )
            # end_date = 2026-08-01 -> IST today=2026-06-02 -> 60d left
            mou_ist_campus_a = MouAgreement.objects.create(
                tenant_id=t_ist.id,
                company_id=env_ist["company_active"].id,
                campus_id=env_ist["campus_a"].id,
                reference_number=f"MOU-IST-60-{tag}",
                title="IST 60d Campus A",
                start_date=date(2026, 1, 1),
                end_date=date(2026, 8, 1),
                status=MouStatus.ACTIVE,
                signed_document_id=fr_ist.id,
                created_by_membership_id=env_ist["m_iro"].id,
            )
            # Institution-wide NULL MoU: must exclude campus_admin!
            mou_ist_null = MouAgreement.objects.create(
                tenant_id=t_ist.id,
                company_id=env_ist["company_active"].id,
                campus_id=None,
                department_id=None,
                reference_number=f"MOU-IST-NULL-{tag}",
                title="IST Null Scope Expired",
                start_date=date(2025, 1, 1),
                end_date=date(2026, 6, 1),
                status=MouStatus.ACTIVE,  # scheduler recovery -> EXPIRED
                signed_document_id=fr_ist.id,
                created_by_membership_id=env_ist["m_iro"].id,
            )
            # Explicit DENY override on institution_admin verifies DENY exclusions
            perm_manage = Permission.objects.get(code="industryops.mous.manage")
            MembershipPermission.objects.create(
                tenant_id=t_ist.id,
                membership_id=env_ist["m_admin"].id,
                permission=perm_manage,
                effect=PermissionOverrideEffect.DENY,
            )

        with tenant_context(t_la.id):
            # In LA at UTC 2026-06-02 02:00, local today=2026-06-01 -> 61d left
            mou_la_61 = MouAgreement.objects.create(
                tenant_id=t_la.id,
                company_id=env_la["company_active"].id,
                reference_number=f"MOU-LA-61-{tag}",
                title="LA 61d Untouched",
                start_date=date(2026, 1, 1),
                end_date=date(2026, 8, 1),
                status=MouStatus.ACTIVE,
                created_by_membership_id=env_la["m_iro"].id,
            )

        moment = datetime(2026, 6, 2, 2, 0, tzinfo=UTC)

        # Concurrent Beat sweeps -> zero duplicates!
        def _run_sweep(_idx: int) -> dict[str, int]:
            try:
                return run_daily_mou_expiry_sweep(now=moment)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(_run_sweep, [0, 1]))

        with tenant_context(t_ist.id):
            mou_ist_campus_a.refresh_from_db()
            mou_ist_null.refresh_from_db()
            assert mou_ist_campus_a.status == MouStatus.EXPIRING_SOON
            assert mou_ist_null.status == MouStatus.EXPIRED
            assert (
                OutboxEvent.objects.for_tenant(t_ist.id)
                .filter(event_type="industryops.mou.expiring")
                .count()
                == 2
            )

        for _ in range(5):
            if dispatch_outbox_batch(limit=50, jitter=False).claimed == 0:
                break

        with tenant_context(t_ist.id):
            notifs = list(
                Notification.objects.for_tenant(t_ist.id).filter(
                    event_type="industryops.mou.expiring"
                )
            )
            # Campus A 60d goes ONLY to IRO & Campus A Admin
            c_recips = {
                n.recipient_membership_id
                for n in notifs
                if mou_ist_campus_a.reference_number in n.title
            }
            assert c_recips == {env_ist["m_iro"].id, env_ist["m_cmp_a"].id}
            # NULL scope EXPIRED goes ONLY to IRO (campus_admin excluded, admin denied)
            null_recips = {
                n.recipient_membership_id
                for n in notifs
                if mou_ist_null.reference_number in n.title
            }
            assert null_recips == {env_ist["m_iro"].id}

        with tenant_context(t_la.id):
            mou_la_61.refresh_from_db()
            assert mou_la_61.status == MouStatus.ACTIVE
            assert (
                OutboxEvent.objects.for_tenant(t_la.id)
                .filter(event_type="industryops.mou.expiring")
                .count()
                == 0
            )
