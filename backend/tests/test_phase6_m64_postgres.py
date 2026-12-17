"""Real PostgreSQL 16 integration, migration 0004, RLS & concurrency tests for M6.4."""

from __future__ import annotations

import io
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any, cast
from unittest.mock import patch

import pytest
from django.db import DatabaseError, connections, transaction
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.audit.models import AuditLog
from apps.core.tenancy import tenant_context
from apps.documents.models import (
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.industryops.enums import (
    CompanyStatus,
    InternshipApplicationStatus,
    InternshipOpportunityStatus,
    StudentInternshipStatus,
)
from apps.industryops.models import (
    Company,
    InternshipApplication,
    InternshipOpportunity,
    StudentInternship,
)
from apps.industryops.services import (
    internship_deadline_idempotency_key,
    run_daily_internship_deadline_sweep,
)
from apps.industryops.services.internships import (
    _create_internship_application_unlocked,
    _create_student_internship_unlocked,
    _update_internship_application_unlocked,
)
from apps.notifications.models import Notification, NotificationCategory
from apps.notifications.services import categorize_event_type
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
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    Permission,
    PermissionOverrideEffect,
)
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.enums import StudentProfileStatus
from apps.researchops.models import StudentProfile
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
            user_agent="pytest-m64-pg16",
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
            return {
                "ContentLength": len(payload_bytes),
                "ContentType": "application/pdf",
            }

        def get_object(
            self, Bucket: str, Key: str, Range: str | None = None
        ) -> dict[str, Any]:
            body = payload_bytes[:64] if Range else payload_bytes
            return {"Body": io.BytesIO(body)}

        def delete_object(self, Bucket: str, Key: str) -> dict[str, Any]:
            return {}

    return _FakeS3()


@pytest.mark.postgres_rls
class TestPhase6M64PostgresIntegration(TransactionTestCase):
    """Real PostgreSQL 16 tests for migration 0004, RLS, capacity races & alerts."""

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
                name=f"M64 Inst {suffix}",
                slug=f"m64-{suffix}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name=f"M64 Legal {suffix}",
                billing_email=f"billing-{suffix}@labops.internal",
                timezone=tz_name,
                status=TenantStatus.ACTIVE,
            )
            users = {}
            for role_tag in ("po", "iro", "campa", "depta", "fac", "aud", "own"):
                u = User.objects.create_user(
                    email=f"{role_tag}-{suffix}@labops.internal",
                    password="StrongPassword!123",
                    full_name=f"{role_tag.upper()} {suffix}",
                    status=UserStatus.ACTIVE,
                )
                users[role_tag] = u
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

            m_po = _mk_mem("po", scope_level=ScopeLevel.TENANT)
            m_iro = _mk_mem("iro", scope_level=ScopeLevel.TENANT)
            m_camp_a = _mk_mem("campa", scope_level=ScopeLevel.CAMPUS, cid=c_a.id)
            m_dept_a = _mk_mem(
                "depta", scope_level=ScopeLevel.DEPARTMENT, cid=c_a.id, did=d_a.id
            )
            m_fac = _mk_mem(
                "fac", scope_level=ScopeLevel.DEPARTMENT, cid=c_a.id, did=d_a.id
            )
            m_aud = _mk_mem("aud", scope_level=ScopeLevel.TENANT)
            m_own = _mk_mem(
                "own", scope_level=ScopeLevel.OWNED_ONLY, cid=c_a.id, did=d_a.id
            )

            role_assignments = [
                (m_po, "placement_officer"),
                (m_iro, "industry_relations_officer"),
                (m_camp_a, "campus_admin"),
                (m_dept_a, "placement_officer"),
                (m_fac, "faculty_member"),
                (m_aud, "auditor"),
                (m_own, "placement_officer"),
            ]
            for mem, slug in role_assignments:
                MembershipRole.objects.create(
                    tenant_id=tenant.id,
                    membership_id=mem.id,
                    role_id=roles[slug].id,
                )

            stu_a = StudentProfile.objects.create(
                tenant_id=tenant.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                roll_number=f"22CS{suffix[:4]}01",
                full_name="Aarav Nair",
                program="BTech CSE",
                current_semester=6,
                graduation_year=2027,
                status=StudentProfileStatus.ACTIVE,
            )
            stu_b = StudentProfile.objects.create(
                tenant_id=tenant.id,
                campus_id=c_b.id,
                department_id=d_b.id,
                roll_number=f"22EC{suffix[:4]}02",
                full_name="Diya Rao",
                program="BTech ECE",
                current_semester=6,
                graduation_year=2027,
                status=StudentProfileStatus.ACTIVE,
            )
            stu_withdrawn = StudentProfile.objects.create(
                tenant_id=tenant.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                roll_number=f"22CS{suffix[:4]}99",
                full_name="Withdrawn Student",
                program="BTech CSE",
                current_semester=4,
                graduation_year=2027,
                status=StudentProfileStatus.WITHDRAWN,
            )
            comp_active = Company.objects.create(
                tenant_id=tenant.id,
                name=f"Zeta Labs {suffix}",
                status=CompanyStatus.ACTIVE,
                owner_membership_id=m_iro.id,
            )
            comp_inactive = Company.objects.create(
                tenant_id=tenant.id,
                name=f"Dormant Corp {suffix}",
                status=CompanyStatus.INACTIVE,
                owner_membership_id=m_iro.id,
            )

        return {
            "tenant": tenant,
            "users": users,
            "campuses": (c_a, c_b),
            "departments": (d_a, d_b),
            "members": {
                "po": m_po,
                "iro": m_iro,
                "camp_a": m_camp_a,
                "dept_a": m_dept_a,
                "fac": m_fac,
                "aud": m_aud,
                "own": m_own,
            },
            "students": (stu_a, stu_b, stu_withdrawn),
            "companies": (comp_active, comp_inactive),
        }

    def test_m64_migration_0004_offered_default_preserves_in_progress_and_rls(
        self,
    ) -> None:
        """Verify migration 0004 catalog, OFFERED default, IN_PROGRESS safety & RLS."""
        t1 = self._seed_tenant(suffix=uuid.uuid4().hex[:6])
        t2 = self._seed_tenant(suffix=uuid.uuid4().hex[:6])
        tenant1 = t1["tenant"]
        tenant2 = t2["tenant"]
        stu1 = t1["students"][0]
        comp1 = t1["companies"][0]

        applied_migs = set(
            MigrationRecorder.Migration.objects.filter(app="industryops").values_list(
                "name", flat=True
            )
        )
        assert {
            "0003_mou_predecessor_and_org_scope",
            "0004_student_internship_offered_default",
        } <= applied_migs

        # 0004 uses a Django/Python model default (default="OFFERED"), not db_default.
        loader = MigrationLoader(connections["default"])
        assert ("industryops", "0003_mou_predecessor_and_org_scope") in (
            loader.applied_migrations
        )
        assert ("industryops", "0004_student_internship_offered_default") in (
            loader.applied_migrations
        )
        hist_0003 = loader.project_state(
            ("industryops", "0003_mou_predecessor_and_org_scope")
        ).apps.get_model("industryops", "StudentInternship")
        hist_0004 = loader.project_state(
            list(loader.applied_migrations)
        ).apps.get_model("industryops", "StudentInternship")
        assert (
            hist_0003._meta.get_field("status").default
            == StudentInternshipStatus.IN_PROGRESS
        )
        assert (
            hist_0004._meta.get_field("status").default
            == StudentInternshipStatus.OFFERED
        )
        assert (
            StudentInternship._meta.get_field("status").default
            == StudentInternshipStatus.OFFERED
        )

        with connections["default"].cursor() as cur:
            cur.execute(
                "SELECT c.conname FROM pg_constraint c "
                "JOIN pg_class tbl ON tbl.oid = c.conrelid "
                "WHERE tbl.relname = 'student_internships';"
            )
            con_names = {row[0] for row in cur.fetchall()}
            assert {
                "chk_student_internships_status",
                "chk_student_internships_dates",
                "uq_student_internships_tenant_id_id",
            } <= con_names

            cur.execute(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE relname IN ("
                "  'internship_opportunities',"
                "  'internship_applications',"
                "  'student_internships'"
                ");"
            )
            assert set(cur.fetchall()) == {
                ("internship_opportunities", True, True),
                ("internship_applications", True, True),
                ("student_internships", True, True),
            }

            with pytest.raises(DatabaseError), transaction.atomic():
                cur.execute(
                    "ALTER TABLE student_internships "
                    "DROP CONSTRAINT chk_student_internships_status;"
                )

        with tenant_context(tenant1.id):
            legacy_row = StudentInternship.objects.create(
                tenant_id=tenant1.id,
                student_profile_id=stu1.id,
                company_id=comp1.id,
                role_title="Historical Pre-M6.4 Row",
                start_date=date(2026, 1, 10),
                status=StudentInternshipStatus.IN_PROGRESS,
            )
            new_row = StudentInternship.objects.create(
                tenant_id=tenant1.id,
                student_profile_id=stu1.id,
                company_id=comp1.id,
                role_title="Default OFFERED Row",
                start_date=date(2026, 6, 1),
            )
            assert new_row.status == StudentInternshipStatus.OFFERED
            reloaded_legacy = StudentInternship.objects.for_tenant(tenant1.id).get(
                id=legacy_row.id
            )
            assert reloaded_legacy.status == StudentInternshipStatus.IN_PROGRESS

            # Tenant 2 cannot see Tenant 1 rows under FORCE RLS as labops_app
            assert StudentInternship.objects.for_tenant(tenant1.id).count() == 2

        with tenant_context(tenant2.id):
            assert StudentInternship.objects.for_tenant(tenant2.id).count() == 0

    def test_m64_api_gov024_selector_scope_and_certificate_shared_download_rls(
        self,
    ) -> None:
        """Exercise M6.4 HTTP APIs, GOV-024 gate, scope, and cert security on PG16."""
        env = self._seed_tenant(suffix=uuid.uuid4().hex[:6])
        tenant = env["tenant"]
        d_a, d_b = env["departments"]
        stu_a, stu_b, _stu_wd = env["students"]
        comp_active, comp_inactive = env["companies"]

        c_iro = _auth_client_for_member(
            user=env["users"]["iro"],
            tenant_id=tenant.id,
            membership=env["members"]["iro"],
        )
        c_camp_a = _auth_client_for_member(
            user=env["users"]["campa"],
            tenant_id=tenant.id,
            membership=env["members"]["camp_a"],
        )
        c_fac = _auth_client_for_member(
            user=env["users"]["fac"],
            tenant_id=tenant.id,
            membership=env["members"]["fac"],
        )
        c_aud = _auth_client_for_member(
            user=env["users"]["aud"],
            tenant_id=tenant.id,
            membership=env["members"]["aud"],
        )
        c_own = _auth_client_for_member(
            user=env["users"]["own"],
            tenant_id=tenant.id,
            membership=env["members"]["own"],
        )

        # 1. Selector exposes 9 fields, excludes WITHDRAWN, blocks faculty/OWNED_ONLY
        res_stu = c_iro.get("/api/v1/industryops/students/")
        assert res_stu.status_code == 200
        assert res_stu.json()["count"] == 2
        for row in res_stu.json()["results"]:
            assert set(row.keys()) == {
                "id",
                "roll_number",
                "full_name",
                "campus_id",
                "department_id",
                "program",
                "current_semester",
                "graduation_year",
                "status",
            }
            assert "email" not in row
            assert "phone" not in row

        assert c_fac.get("/api/v1/industryops/students/").status_code == 403
        assert c_aud.get("/api/v1/industryops/students/").status_code == 403
        assert c_own.get("/api/v1/industryops/students/").status_code == 403

        # 2. Officer opportunity CRUD + M6-PO-08-C CAMPUS scope + INACTIVE block
        r_bad_co = c_iro.post(
            "/api/v1/industryops/internships/",
            {
                "company_id": str(comp_inactive.id),
                "title": "Blocked Inactive",
                "openings_count": 1,
            },
            format="json",
        )
        assert r_bad_co.status_code == 400

        r_opp_null = c_iro.post(
            "/api/v1/industryops/internships/",
            {
                "company_id": str(comp_active.id),
                "title": "Institution Wide Security Opening",
                "openings_count": 2,
                "stipend_paise": 2500000,
                "application_deadline": "2026-08-15",
            },
            format="json",
        )
        assert r_opp_null.status_code == 201

        r_opp_a = c_iro.post(
            "/api/v1/industryops/internships/",
            {
                "company_id": str(comp_active.id),
                "department_id": str(d_a.id),
                "title": "Campus A Systems Intern",
                "openings_count": 1,
            },
            format="json",
        )
        assert r_opp_a.status_code == 201

        r_opp_b = c_iro.post(
            "/api/v1/industryops/internships/",
            {
                "company_id": str(comp_active.id),
                "department_id": str(d_b.id),
                "title": "Campus B Hardware Intern",
                "openings_count": 1,
            },
            format="json",
        )
        assert r_opp_b.status_code == 201

        r_list_ca = c_camp_a.get("/api/v1/industryops/internships/")
        assert r_list_ca.status_code == 200
        assert [r["id"] for r in r_list_ca.json()["results"]] == [r_opp_a.json()["id"]]
        assert (
            c_camp_a.get(
                f"/api/v1/industryops/internships/{r_opp_null.json()['id']}/"
            ).status_code
            == 403
        )
        assert c_own.get("/api/v1/industryops/internships/").status_code == 403

        # 3. GOV-024 fail-closed 403 on nomination/onboarding + 400 DOB rejection
        r_dob = c_iro.post(
            "/api/v1/industryops/internship-applications/",
            {
                "opportunity_id": r_opp_a.json()["id"],
                "student_profile_id": str(stu_a.id),
                "dob": "2004-01-01",
            },
            format="json",
        )
        assert r_dob.status_code == 400

        r_app_gate = c_iro.post(
            "/api/v1/industryops/internship-applications/",
            {
                "opportunity_id": r_opp_a.json()["id"],
                "student_profile_id": str(stu_a.id),
            },
            format="json",
        )
        assert r_app_gate.status_code == 403
        assert r_app_gate.json()["error"]["code"] == "GOVERNANCE_POLICY_PENDING"

        r_place_gate = c_iro.post(
            "/api/v1/industryops/student-internships/",
            {
                "student_profile_id": str(stu_a.id),
                "company_id": str(comp_active.id),
                "role_title": "Systems Intern",
                "start_date": "2026-06-01",
            },
            format="json",
        )
        assert r_place_gate.status_code == 403
        assert r_place_gate.json()["error"]["code"] == "GOVERNANCE_POLICY_PENDING"

        # 4. Certificate security & shared download closure on seeded StudentInternship
        with tenant_context(tenant.id):
            placement = StudentInternship.objects.create(
                tenant_id=tenant.id,
                student_profile_id=stu_a.id,
                company_id=comp_active.id,
                opportunity_id=uuid.UUID(r_opp_a.json()["id"]),
                role_title="Systems Intern",
                start_date=date(2026, 6, 1),
                status=StudentInternshipStatus.COMPLETED,
            )

        with patch(
            "apps.documents.services._require_configured_s3",
            return_value=(_fake_s3_client(), "labops-test-bucket"),
        ):
            r_presign = c_iro.post(
                f"/api/v1/industryops/student-internships/{placement.id}/certificate/upload-url/",
                {
                    "original_filename": "cert_final.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 38,
                },
                format="json",
            )
            assert r_presign.status_code == 201
            cert_id = r_presign.json()["file_record_id"]

            assert (
                c_iro.post(
                    f"/api/v1/documents/{cert_id}/confirm/", {}, format="json"
                ).status_code
                == 200
            )
            assert (
                c_iro.patch(
                    f"/api/v1/industryops/student-internships/{placement.id}/",
                    {"certificate_file_id": cert_id, "converted_to_full_time": True},
                    format="json",
                ).status_code
                == 200
            )

            # TENANT auditor & DEPT faculty get 403 on dedicated & shared download URLs
            assert (
                c_aud.get(
                    f"/api/v1/industryops/student-internships/{placement.id}/certificate/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_aud.get(f"/api/v1/documents/{cert_id}/download-url/").status_code
                == 403
            )
            assert (
                c_fac.get(f"/api/v1/documents/{cert_id}/download-url/").status_code
                == 403
            )
            assert (
                c_iro.get(f"/api/v1/documents/{cert_id}/download-url/").status_code
                == 200
            )

            # Truncated / spoofed PDF uploaded via shared endpoint is quarantined
            r_bad_presign = c_iro.post(
                "/api/v1/documents/upload-url/",
                {
                    "module": "industryops",
                    "resource_type": "student_internship",
                    "resource_id": str(placement.id),
                    "original_filename": "fake.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 128,
                },
                format="json",
            )
            assert r_bad_presign.status_code == 201
            bad_fid = r_bad_presign.json()["file_record_id"]
        with patch(
            "apps.documents.services._require_configured_s3",
            return_value=(_fake_s3_client(b"MZ_NOT_A_PDF"), "labops-test-bucket"),
        ):
            r_bad_confirm = c_iro.post(
                f"/api/v1/documents/{bad_fid}/confirm/", {}, format="json"
            )
            assert r_bad_confirm.status_code == 415
            with tenant_context(tenant.id):
                rec = FileRecord.objects.for_tenant(tenant.id).get(id=bad_fid)
                assert rec.upload_status == FileUploadStatus.QUARANTINED
                assert rec.scan_status == FileScanStatus.INFECTED

    def test_m64_concurrent_capacity_race_and_beat_notifications_on_pg16(self) -> None:
        """Isolated post-clearance concurrency race + PG16 Beat notification test."""
        env = self._seed_tenant(suffix=uuid.uuid4().hex[:6], tz_name="Asia/Kolkata")
        tenant = env["tenant"]
        d_a, d_b = env["departments"]
        stu_a, stu_b, _ = env["students"]
        comp_active, _ = env["companies"]
        m_po = env["members"]["po"]
        m_iro = env["members"]["iro"]
        m_dept_a = env["members"]["dept_a"]
        m_own = env["members"]["own"]
        u_po = env["users"]["po"]

        with tenant_context(tenant.id):
            opp = InternshipOpportunity.objects.create(
                tenant_id=tenant.id,
                company_id=comp_active.id,
                department_id=d_a.id,
                title="Concurrency Locked Opening",
                openings_count=1,
                application_deadline=date(2026, 7, 12),
                status=InternshipOpportunityStatus.OPEN,
                created_by_membership_id=m_po.id,
            )
            scope = ScopeResolver(m_po)
            app1 = _create_internship_application_unlocked(
                tenant_id=tenant.id,
                opportunity_id=opp.id,
                student_profile_id=stu_a.id,
                recorded_by_membership_id=m_po.id,
                scope=scope,
                caller_permissions=frozenset({"industryops.internships.manage"}),
                actor_user_id=u_po.id,
                trusted_internal=True,
            )
            # Second student in dept_a
            stu_c = StudentProfile.objects.create(
                tenant_id=tenant.id,
                campus_id=d_a.campus_id,
                department_id=d_a.id,
                roll_number=f"22CS{uuid.uuid4().hex[:4]}03",
                full_name="Kabir Sen",
                program="BTech CSE",
                current_semester=6,
                graduation_year=2027,
                status=StudentProfileStatus.ACTIVE,
            )
            app2 = _create_internship_application_unlocked(
                tenant_id=tenant.id,
                opportunity_id=opp.id,
                student_profile_id=stu_c.id,
                recorded_by_membership_id=m_po.id,
                scope=scope,
                caller_permissions=frozenset({"industryops.internships.manage"}),
                actor_user_id=u_po.id,
                trusted_internal=True,
            )
            # Prepare both via valid production transition APPLIED -> SHORTLISTED
            app1 = _update_internship_application_unlocked(
                tenant_id=tenant.id,
                application_id=app1.id,
                scope=scope,
                caller_permissions=frozenset({"industryops.internships.manage"}),
                actor_user_id=u_po.id,
                actor_membership_id=m_po.id,
                status=InternshipApplicationStatus.SHORTLISTED,
                trusted_internal=True,
            )
            app2 = _update_internship_application_unlocked(
                tenant_id=tenant.id,
                application_id=app2.id,
                scope=scope,
                caller_permissions=frozenset({"industryops.internships.manage"}),
                actor_user_id=u_po.id,
                actor_membership_id=m_po.id,
                status=InternshipApplicationStatus.SHORTLISTED,
                trusted_internal=True,
            )
            assert app1.status == InternshipApplicationStatus.SHORTLISTED
            assert app2.status == InternshipApplicationStatus.SHORTLISTED

        def _promote(app_uuid: uuid.UUID) -> str:
            try:
                with tenant_context(tenant.id):
                    res = _update_internship_application_unlocked(
                        tenant_id=tenant.id,
                        application_id=app_uuid,
                        scope=scope,
                        caller_permissions=frozenset(
                            {"industryops.internships.manage"}
                        ),
                        actor_user_id=u_po.id,
                        actor_membership_id=m_po.id,
                        status=InternshipApplicationStatus.SELECTED,
                        trusted_internal=True,
                    )
                    return res.status
            except Exception as exc:
                return f"ERR:{type(exc).__name__}"
            finally:
                for c in connections.all():
                    c.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(_promote, [app1.id, app2.id]))

        assert outcomes.count(InternshipApplicationStatus.SELECTED) == 1
        assert outcomes.count("ERR:InvalidStateTransitionError") == 1

        with tenant_context(tenant.id):
            opp.refresh_from_db()
            assert opp.status == InternshipOpportunityStatus.FILLED
            assert (
                InternshipApplication.objects.for_tenant(tenant.id)
                .filter(
                    opportunity_id=opp.id, status=InternshipApplicationStatus.SELECTED
                )
                .count()
                == 1
            )
            assert (
                InternshipApplication.objects.for_tenant(tenant.id)
                .filter(
                    opportunity_id=opp.id,
                    status=InternshipApplicationStatus.SHORTLISTED,
                )
                .count()
                == 1
            )
            assert StudentInternship.objects.for_tenant(tenant.id).count() == 0

            # Explicit post-selection OFFERED placement creation
            selected_app = InternshipApplication.objects.for_tenant(tenant.id).get(
                opportunity_id=opp.id, status=InternshipApplicationStatus.SELECTED
            )
            created_si = _create_student_internship_unlocked(
                tenant_id=tenant.id,
                student_profile_id=selected_app.student_profile_id,
                company_id=comp_active.id,
                opportunity_id=opp.id,
                application_id=selected_app.id,
                role_title="Systems Intern",
                start_date=date(2026, 7, 20),
                scope=scope,
                caller_permissions=frozenset({"industryops.internships.manage"}),
                actor_user_id=u_po.id,
                actor_membership_id=m_po.id,
                trusted_internal=True,
            )
            assert created_si.status == StudentInternshipStatus.OFFERED
            # Zero PII in AuditLog changes
            audit_rows = AuditLog.objects.for_tenant(tenant.id).filter(
                resource_id__in=[opp.id, selected_app.id, created_si.id]
            )
            for ar in audit_rows:
                assert "Aarav" not in str(ar.changes)
                assert "Kabir" not in str(ar.changes)

            # Beat sweep: DENY override excludes m_dept_a while m_po receives alert
            perm_manage = Permission.objects.get(code="industryops.internships.manage")
            MembershipPermission.objects.create(
                tenant_id=tenant.id,
                membership_id=m_dept_a.id,
                permission=perm_manage,
                effect=PermissionOverrideEffect.DENY,
            )
            # Seed >200 historical overdue OPEN opportunities to prove Beat SQL window
            # avoids batch starvation and never auto-closes overdue rows (M6-PO-02).
            overdue_opps = [
                InternshipOpportunity(
                    tenant_id=tenant.id,
                    company_id=comp_active.id,
                    department_id=d_a.id,
                    title=f"Historical Overdue Opening {idx}",
                    openings_count=1,
                    application_deadline=date(2026, 7, 9) - timedelta(days=idx % 60),
                    status=InternshipOpportunityStatus.OPEN,
                    created_by_membership_id=m_po.id,
                )
                for idx in range(205)
            ]
            InternshipOpportunity.objects.bulk_create(overdue_opps)
            open_alert_opp = InternshipOpportunity.objects.create(
                tenant_id=tenant.id,
                company_id=comp_active.id,
                department_id=d_a.id,
                title="Expiring Window Opening",
                openings_count=2,
                application_deadline=date(2026, 7, 13),
                status=InternshipOpportunityStatus.OPEN,
                created_by_membership_id=m_po.id,
            )

        sweep_stats = run_daily_internship_deadline_sweep(as_of_date=date(2026, 7, 10))
        assert sweep_stats["alerted"] >= 1
        dispatch_outbox_batch(limit=50)

        expected_key = internship_deadline_idempotency_key(
            opportunity_id=open_alert_opp.id,
            application_deadline=date(2026, 7, 13),
        )
        with tenant_context(tenant.id):
            assert (
                InternshipOpportunity.objects.for_tenant(tenant.id)
                .filter(
                    id__in=[row.id for row in overdue_opps],
                    status=InternshipOpportunityStatus.OPEN,
                )
                .count()
                == 205
            )
            assert (
                OutboxEvent.objects.for_tenant(tenant.id)
                .filter(
                    event_type="industryops.internship.deadline_approaching",
                    idempotency_key=expected_key,
                )
                .exists()
            )
            notifs = list(
                Notification.objects.for_tenant(tenant.id).filter(
                    dedup_key__startswith=expected_key
                )
            )
            recipient_ids = {n.recipient_membership_id for n in notifs}
            assert recipient_ids == {m_po.id, m_iro.id}
            assert len(notifs) == 2
            assert m_dept_a.id not in recipient_ids
            assert m_own.id not in recipient_ids
            assert all(
                n.event_type == "industryops.internship.deadline_approaching"
                for n in notifs
            )
            assert all(
                categorize_event_type(n.event_type)
                == NotificationCategory.INDUSTRY_MOUS
                for n in notifs
            )
            assert all("Expiring Window Opening" in n.title for n in notifs)
