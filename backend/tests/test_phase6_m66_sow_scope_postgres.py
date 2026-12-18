"""Real PostgreSQL 16 integration, RLS & security matrix tests for M6.6 Stage 1."""

from __future__ import annotations

import io
import uuid
from collections.abc import Mapping
from datetime import date
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

import pytest
from django.db import DatabaseError, connections, transaction
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.core.exceptions import PermissionDeniedDomainError
from apps.core.tenancy import tenant_context
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.documents.tasks import scan_uploaded_document
from apps.industryops.enums import (
    CompanyStatus,
    MouStatus,
    SponsoredProjectStatus,
    StudentInternshipStatus,
)
from apps.industryops.models import (
    Company,
    IndustryDocument,
    MouAgreement,
    SponsoredProject,
    StudentInternship,
)
from apps.industryops.services import (
    filter_sponsored_projects_by_scope,
    resolve_and_validate_sponsored_project_hierarchy,
)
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
from apps.permissions.models import (
    MembershipRole,
    Permission,
    Role,
    RolePermission,
)
from apps.permissions.role_services import seed_tenant_default_roles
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
            user_agent="pytest-m66-stage1-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


def _fake_s3_client(
    payload_bytes: bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n",
    *,
    content_type: str = "application/pdf",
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
                "ContentType": content_type,
                "ETag": "etag-pg16",
            }

        def get_object(
            self, Bucket: str, Key: str, Range: str | None = None
        ) -> dict[str, Any]:
            body = payload_bytes[:64] if Range else payload_bytes
            return {"Body": io.BytesIO(body), "ETag": "etag-pg16"}

        def delete_object(self, Bucket: str, Key: str) -> dict[str, Any]:
            return {}

    return _FakeS3()


@pytest.mark.postgres_rls
class TestPhase6M66Stage1PostgresIntegration(TransactionTestCase):
    """Real PG16 integration for migration 0005, org FKs/RLS, and SOW security."""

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

    def _seed_tenant(self, *, suffix: str) -> dict[str, Any]:
        with platform_admin_db_context():
            tenant = Tenant.objects.create(
                name=f"M66 Inst {suffix}",
                slug=f"m66-{suffix}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name=f"M66 Legal {suffix}",
                billing_email=f"billing-{suffix}@labops.internal",
                timezone="Asia/Kolkata",
                status=TenantStatus.ACTIVE,
            )
            users = {}
            for role_tag in (
                "iro",
                "sp_ten",
                "sp_camp_a",
                "sp_dept_a",
                "sp_own_a",
                "comp_view",
                "comp_mgr",
                "mou_mgr",
                "out_mgr",
            ):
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

            def _mk_custom_role(slug: str, perm_code: str) -> Role:
                role = Role.objects.create(
                    tenant_id=tenant.id,
                    name=f"Role {slug}",
                    slug=slug,
                    default_scope=ScopeLevel.TENANT,
                )
                RolePermission.objects.create(
                    tenant_id=tenant.id,
                    role_id=role.id,
                    permission=Permission.objects.get(code=perm_code),
                )
                return role

            sp_only_role = _mk_custom_role(
                f"sp_only_{suffix[:6]}", "industryops.sponsored_projects.manage"
            )
            comp_view_role = _mk_custom_role(
                f"comp_view_{suffix[:6]}", "industryops.companies.view"
            )
            comp_mgr_role = _mk_custom_role(
                f"comp_mgr_{suffix[:6]}", "industryops.companies.manage"
            )
            mou_mgr_role = _mk_custom_role(
                f"mou_mgr_{suffix[:6]}", "industryops.mous.manage"
            )
            out_mgr_role = _mk_custom_role(
                f"out_mgr_{suffix[:6]}", "industryops.outcomes.manage"
            )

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
            m_sp_ten = _mk_mem(
                "sp_ten", scope_level=ScopeLevel.TENANT, role_obj=sp_only_role
            )
            m_sp_camp_a = _mk_mem(
                "sp_camp_a",
                scope_level=ScopeLevel.CAMPUS,
                role_obj=sp_only_role,
                cid=c_a.id,
            )
            m_sp_dept_a = _mk_mem(
                "sp_dept_a",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=sp_only_role,
                cid=c_a.id,
                did=d_a.id,
            )
            m_sp_own_a = _mk_mem(
                "sp_own_a",
                scope_level=ScopeLevel.OWNED_ONLY,
                role_obj=sp_only_role,
                cid=c_a.id,
                did=d_a.id,
            )
            m_comp_view = _mk_mem(
                "comp_view", scope_level=ScopeLevel.TENANT, role_obj=comp_view_role
            )
            m_comp_mgr = _mk_mem(
                "comp_mgr", scope_level=ScopeLevel.TENANT, role_obj=comp_mgr_role
            )
            m_mou_mgr = _mk_mem(
                "mou_mgr", scope_level=ScopeLevel.TENANT, role_obj=mou_mgr_role
            )
            m_out_mgr = _mk_mem(
                "out_mgr", scope_level=ScopeLevel.TENANT, role_obj=out_mgr_role
            )

            comp_a = Company.objects.create(
                tenant_id=tenant.id,
                name=f"Partner A {suffix}",
                status=CompanyStatus.ACTIVE,
                owner_membership_id=m_iro.id,
            )
            sp_null = SponsoredProject.objects.create(
                tenant_id=tenant.id,
                company_id=comp_a.id,
                campus_id=None,
                department_id=None,
                title="Historical Unscoped Grant",
                sponsorship_amount_paise=1_000_000,
                status=SponsoredProjectStatus.ACTIVE,
                managed_by_membership_id=m_iro.id,
            )
            sp_camp_a = SponsoredProject.objects.create(
                tenant_id=tenant.id,
                company_id=comp_a.id,
                campus_id=c_a.id,
                department_id=None,
                title="Campus A Research Grant",
                sponsorship_amount_paise=2_000_000,
                status=SponsoredProjectStatus.ACTIVE,
                managed_by_membership_id=m_sp_camp_a.id,
            )
            sp_dept_a = SponsoredProject.objects.create(
                tenant_id=tenant.id,
                company_id=comp_a.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                title="Dept A IoT Lab",
                sponsorship_amount_paise=3_000_000,
                status=SponsoredProjectStatus.ACTIVE,
                managed_by_membership_id=m_sp_own_a.id,
            )
            sp_dept_b = SponsoredProject.objects.create(
                tenant_id=tenant.id,
                company_id=comp_a.id,
                campus_id=c_b.id,
                department_id=d_b.id,
                title="Campus B ECE Grant",
                sponsorship_amount_paise=4_000_000,
                status=SponsoredProjectStatus.ACTIVE,
                managed_by_membership_id=m_iro.id,
            )

        return {
            "tenant": tenant,
            "users": users,
            "campuses": (c_a, c_b),
            "departments": (d_a, d_b),
            "company": comp_a,
            "projects": {
                "null": sp_null,
                "camp_a": sp_camp_a,
                "dept_a": sp_dept_a,
                "dept_b": sp_dept_b,
            },
            "members": {
                "iro": m_iro,
                "sp_ten": m_sp_ten,
                "sp_camp_a": m_sp_camp_a,
                "sp_dept_a": m_sp_dept_a,
                "sp_own_a": m_sp_own_a,
                "comp_view": m_comp_view,
                "comp_mgr": m_comp_mgr,
                "mou_mgr": m_mou_mgr,
                "out_mgr": m_out_mgr,
            },
        }

    def test_m66_stage1_migration_0005_constraints_rls_and_scope(self) -> None:
        """Verify 0005 constraints, FORCE RLS, RESTRICT FKs & ScopeResolver on PG16."""
        applied = set(
            MigrationRecorder.Migration.objects.filter(app="industryops").values_list(
                "name", flat=True
            )
        )
        assert "0005_sponsored_project_org_scope" in applied
        loader = MigrationLoader(connections["default"])
        assert ("industryops", "0005_sponsored_project_org_scope") in (
            loader.applied_migrations
        )

        with connections["default"].cursor() as cur:
            cur.execute("SELECT current_user")
            assert cur.fetchone()[0] == "labops_app"

            cur.execute(
                """
                SELECT c.relrowsecurity, c.relforcerowsecurity
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relname = 'sponsored_projects'
                """
            )
            rls_row = cur.fetchone()
            assert rls_row == (True, True)

            cur.execute(
                """
                SELECT conname
                FROM pg_constraint
                WHERE conrelid = 'public.sponsored_projects'::regclass
                """
            )
            con_names = {row[0] for row in cur.fetchall()}
            assert {
                "chk_spon_proj_dept_requires_campus",
                "fk_spon_proj_campus",
                "fk_spon_proj_department",
                "fk_spon_proj_campus_department",
            } <= con_names

        t1 = self._seed_tenant(suffix=uuid.uuid4().hex[:6])
        t2 = self._seed_tenant(suffix=uuid.uuid4().hex[:6])
        tenant1 = t1["tenant"]
        c_a, c_b = t1["campuses"]
        d_a, d_b = t1["departments"]
        comp1 = t1["company"]
        c_b_t2 = t2["campuses"][0]
        iro1 = t1["members"]["iro"]

        # CHECK constraint blocks dept without campus; composite FK blocks mismatch
        with tenant_context(tenant1.id):
            with pytest.raises(DatabaseError), transaction.atomic():
                SponsoredProject.objects.create(
                    tenant_id=tenant1.id,
                    company_id=comp1.id,
                    campus_id=None,
                    department_id=d_a.id,
                    title="Invalid Uncampused",
                    sponsorship_amount_paise=1000,
                    managed_by_membership_id=iro1.id,
                )
            with pytest.raises(DatabaseError), transaction.atomic():
                SponsoredProject.objects.create(
                    tenant_id=tenant1.id,
                    company_id=comp1.id,
                    campus_id=c_b.id,
                    department_id=d_a.id,
                    title="Cross-Campus Dept Mismatch",
                    sponsorship_amount_paise=1000,
                    managed_by_membership_id=iro1.id,
                )
            with pytest.raises(DatabaseError), transaction.atomic():
                SponsoredProject.objects.create(
                    tenant_id=tenant1.id,
                    company_id=comp1.id,
                    campus_id=c_b_t2.id,
                    department_id=None,
                    title="Cross-Tenant Campus FK",
                    sponsorship_amount_paise=1000,
                    managed_by_membership_id=iro1.id,
                )
            # ON DELETE RESTRICT prevents deleting in-use campus
            with pytest.raises(DatabaseError), transaction.atomic():
                Campus.objects.filter(id=c_a.id).delete()

            # ScopeResolver queryset filtering on PG16
            sp_all = SponsoredProject.objects.for_tenant(tenant1.id)
            ten_ids = set(
                filter_sponsored_projects_by_scope(
                    tenant_id=tenant1.id,
                    queryset=sp_all,
                    scope=ScopeResolver(t1["members"]["sp_ten"]),
                ).values_list("id", flat=True)
            )
            assert ten_ids == {p.id for p in t1["projects"].values()}

            camp_ids = set(
                filter_sponsored_projects_by_scope(
                    tenant_id=tenant1.id,
                    queryset=sp_all,
                    scope=ScopeResolver(t1["members"]["sp_camp_a"]),
                ).values_list("id", flat=True)
            )
            assert camp_ids == {
                t1["projects"]["camp_a"].id,
                t1["projects"]["dept_a"].id,
            }
            assert t1["projects"]["null"].id not in camp_ids

            dept_ids = set(
                filter_sponsored_projects_by_scope(
                    tenant_id=tenant1.id,
                    queryset=sp_all,
                    scope=ScopeResolver(t1["members"]["sp_dept_a"]),
                ).values_list("id", flat=True)
            )
            assert dept_ids == {t1["projects"]["dept_a"].id}

            # Non-TENANT hierarchy resolution blocks institution-wide NULL placement
            sp_camp_scope = ScopeResolver(t1["members"]["sp_camp_a"])
            assert resolve_and_validate_sponsored_project_hierarchy(
                tenant_id=tenant1.id,
                campus_id=None,
                department_id=d_a.id,
                scope=ScopeResolver(t1["members"]["sp_ten"]),
            ) == (c_a.id, d_a.id)
            with pytest.raises(PermissionDeniedDomainError):
                resolve_and_validate_sponsored_project_hierarchy(
                    tenant_id=tenant1.id,
                    campus_id=None,
                    department_id=None,
                    scope=sp_camp_scope,
                    auto_default_from_scope=False,
                )

        # FORCE RLS isolates tenant 2 from tenant 1 rows
        with tenant_context(t2["tenant"].id):
            assert (
                SponsoredProject.objects.for_tenant(t2["tenant"].id)
                .filter(id=t1["projects"]["dept_a"].id)
                .count()
                == 0
            )

    def test_m66_stage1_sow_end_to_end_isolation_and_legacy_workflows(self) -> None:
        """Verify SOW HTTP pipeline, RBAC/scope isolation & company/MoU safety."""
        t1 = self._seed_tenant(suffix=uuid.uuid4().hex[:6])
        t2 = self._seed_tenant(suffix=uuid.uuid4().hex[:6])
        ten1 = t1["tenant"]
        comp1 = t1["company"]
        sp_null = t1["projects"]["null"]
        sp_dept_a = t1["projects"]["dept_a"]
        sp_dept_b = t1["projects"]["dept_b"]

        c_iro = _auth_client_for_member(
            user=t1["users"]["iro"], tenant_id=ten1.id, membership=t1["members"]["iro"]
        )
        c_sp_ten = _auth_client_for_member(
            user=t1["users"]["sp_ten"],
            tenant_id=ten1.id,
            membership=t1["members"]["sp_ten"],
        )
        c_sp_camp_a = _auth_client_for_member(
            user=t1["users"]["sp_camp_a"],
            tenant_id=ten1.id,
            membership=t1["members"]["sp_camp_a"],
        )
        c_sp_dept_a = _auth_client_for_member(
            user=t1["users"]["sp_dept_a"],
            tenant_id=ten1.id,
            membership=t1["members"]["sp_dept_a"],
        )
        c_sp_own_a = _auth_client_for_member(
            user=t1["users"]["sp_own_a"],
            tenant_id=ten1.id,
            membership=t1["members"]["sp_own_a"],
        )
        c_comp_view = _auth_client_for_member(
            user=t1["users"]["comp_view"],
            tenant_id=ten1.id,
            membership=t1["members"]["comp_view"],
        )
        c_comp_mgr = _auth_client_for_member(
            user=t1["users"]["comp_mgr"],
            tenant_id=ten1.id,
            membership=t1["members"]["comp_mgr"],
        )
        c_mou_mgr = _auth_client_for_member(
            user=t1["users"]["mou_mgr"],
            tenant_id=ten1.id,
            membership=t1["members"]["mou_mgr"],
        )
        c_out_mgr = _auth_client_for_member(
            user=t1["users"]["out_mgr"],
            tenant_id=ten1.id,
            membership=t1["members"]["out_mgr"],
        )
        c_t2_iro = _auth_client_for_member(
            user=t2["users"]["iro"],
            tenant_id=t2["tenant"].id,
            membership=t2["members"]["iro"],
        )

        valid_pdf = b"%PDF-1.4\n1 0 obj\n<< /Title (SOW) >>\nendobj\n%%EOF\n"
        with (
            override_settings(MALWARE_SCAN_ENABLED=False),
            patch(
                "apps.documents.services._require_configured_s3",
                return_value=(_fake_s3_client(valid_pdf), "labops-test-bucket"),
            ),
        ):
            # 1. Generic /documents/upload-url/ MUST reject SOW even for TENANT IRO
            for sow_rtype in ("sow", "sponsored_project", "statement_of_work"):
                r_blk = c_sp_ten.post(
                    "/api/v1/documents/upload-url/",
                    {
                        "module": DocumentModule.INDUSTRYOPS,
                        "resource_type": sow_rtype,
                        "resource_id": str(sp_dept_a.id),
                        "original_filename": "sow.pdf",
                        "mime_type": "application/pdf",
                        "size_bytes": len(valid_pdf),
                    },
                    format="json",
                )
                assert r_blk.status_code == 400

            # 2. Dedicated SOW upload-url rejects OWNED_ONLY, wrong roles & non-PDF
            sp_base = "/api/v1/industryops/sponsored-projects"
            sow_upload_path_a = f"{sp_base}/{sp_dept_a.id}/sow/upload-url/"
            sow_upload_path_b = f"{sp_base}/{sp_dept_b.id}/sow/upload-url/"
            sow_upload_path_null = f"{sp_base}/{sp_null.id}/sow/upload-url/"
            docx_mime = (
                "application/vnd.openxmlformats-officedocument."
                + "wordprocessingml.document"
            )
            assert (
                c_sp_own_a.post(
                    sow_upload_path_a,
                    {
                        "original_filename": "sow.pdf",
                        "mime_type": "application/pdf",
                        "size_bytes": len(valid_pdf),
                    },
                    format="json",
                ).status_code
                == 403
            )
            assert (
                c_sp_dept_a.post(
                    sow_upload_path_b,
                    {
                        "original_filename": "sow.pdf",
                        "mime_type": "application/pdf",
                        "size_bytes": len(valid_pdf),
                    },
                    format="json",
                ).status_code
                == 403
            )
            assert (
                c_sp_camp_a.post(
                    sow_upload_path_null,
                    {
                        "original_filename": "sow.pdf",
                        "mime_type": "application/pdf",
                        "size_bytes": len(valid_pdf),
                    },
                    format="json",
                ).status_code
                == 403
            )
            for unauth in (c_comp_view, c_comp_mgr, c_mou_mgr, c_out_mgr):
                assert (
                    unauth.post(
                        sow_upload_path_a,
                        {
                            "original_filename": "sow.pdf",
                            "mime_type": "application/pdf",
                            "size_bytes": len(valid_pdf),
                        },
                        format="json",
                    ).status_code
                    == 403
                )
            assert (
                c_sp_dept_a.post(
                    sow_upload_path_a,
                    {
                        "original_filename": "sow.docx",
                        "mime_type": docx_mime,
                        "size_bytes": 128,
                    },
                    format="json",
                ).status_code
                == 415
            )

            # 3. Happy SOW upload -> generic /confirm/ blocks -> /sow/confirm/ succeeds
            r_up_a = c_sp_dept_a.post(
                sow_upload_path_a,
                {
                    "original_filename": "dept_a_sow.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(valid_pdf),
                },
                format="json",
            )
            assert r_up_a.status_code == 201
            sow_file_id = r_up_a.json()["file_record_id"]

            # Unlinked SOW download fails closed 403 even for TENANT sp_ten & uploader
            assert (
                c_sp_dept_a.get(
                    f"/api/v1/documents/{sow_file_id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_sp_ten.get(
                    f"/api/v1/documents/{sow_file_id}/download-url/"
                ).status_code
                == 403
            )

            # Generic /confirm/ blocked 400 and keeps PENDING_UPLOAD
            assert (
                c_sp_dept_a.post(
                    f"/api/v1/documents/{sow_file_id}/confirm/", {}, format="json"
                ).status_code
                == 400
            )
            with tenant_context(ten1.id):
                assert (
                    FileRecord.objects.get(id=sow_file_id).upload_status
                    == FileUploadStatus.PENDING_UPLOAD
                )

            # Cross-project SOW confirm using file from sp_dept_a fails 403
            sow_confirm_path_a = (
                f"/api/v1/industryops/sponsored-projects/{sp_dept_a.id}/sow/confirm/"
            )
            sow_confirm_path_b = (
                f"/api/v1/industryops/sponsored-projects/{sp_dept_b.id}/sow/confirm/"
            )
            assert (
                c_sp_ten.post(
                    sow_confirm_path_b,
                    {"file_record_id": sow_file_id},
                    format="json",
                ).status_code
                == 403
            )

            # Dedicated confirm succeeds 200 and attaches company_id=None doc
            r_conf_a = c_sp_dept_a.post(
                sow_confirm_path_a,
                {"file_record_id": sow_file_id, "title": "Dept A SOW Signed"},
                format="json",
            )
            assert r_conf_a.status_code == 200
            sow_doc_id = r_conf_a.json()["document_id"]
            assert "sponsorship_amount_paise" not in r_conf_a.json()
            with tenant_context(ten1.id):
                sow_doc = IndustryDocument.objects.get(id=sow_doc_id)
                assert sow_doc.company_id is None
                assert sow_doc.mou_id is None
                assert sow_doc.sponsored_project_id == sp_dept_a.id

            # 4. SOW download matrix (dedicated /sow/download-url/ AND shared)
            sow_dl_path_a = (
                f"/api/v1/industryops/sponsored-projects/{sp_dept_a.id}"
                "/sow/download-url/"
            )
            assert c_sp_dept_a.get(sow_dl_path_a).status_code == 200
            assert c_sp_camp_a.get(sow_dl_path_a).status_code == 200
            assert (
                c_sp_ten.get(
                    f"/api/v1/documents/{sow_file_id}/download-url/"
                ).status_code
                == 200
            )
            assert (
                c_sp_dept_a.get(
                    f"/api/v1/documents/{sow_file_id}/download-url/"
                ).status_code
                == 200
            )
            for forbidden in (
                c_sp_own_a,
                c_comp_view,
                c_comp_mgr,
                c_mou_mgr,
                c_out_mgr,
            ):
                assert (
                    forbidden.get(
                        f"/api/v1/documents/{sow_file_id}/download-url/"
                    ).status_code
                    == 403
                )
                assert forbidden.get(sow_dl_path_a).status_code == 403
            # Cross-tenant gets 404
            assert (
                c_t2_iro.get(
                    f"/api/v1/documents/{sow_file_id}/download-url/"
                ).status_code
                == 404
            )
            assert c_t2_iro.get(sow_dl_path_a).status_code == 404

            # Historical (NULL, NULL) SOW: TENANT allowed, CAMPUS/DEPT denied
            r_up_null = c_sp_ten.post(
                sow_upload_path_null,
                {
                    "original_filename": "legacy_sow.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(valid_pdf),
                },
                format="json",
            )
            assert r_up_null.status_code == 201
            null_fid = r_up_null.json()["file_record_id"]
            sow_confirm_path_null = (
                f"/api/v1/industryops/sponsored-projects/{sp_null.id}/sow/confirm/"
            )
            assert (
                c_sp_ten.post(
                    sow_confirm_path_null,
                    {"file_record_id": null_fid},
                    format="json",
                ).status_code
                == 200
            )
            assert (
                c_sp_camp_a.get(
                    f"/api/v1/documents/{null_fid}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_sp_ten.get(f"/api/v1/documents/{null_fid}/download-url/").status_code
                == 200
            )

            # 5. Company docs strictly isolate SOW & exclude .sponsored_projects.manage
            comp_docs_url = f"/api/v1/industryops/companies/{comp1.id}/documents/"
            comp_sow_dl = f"{comp_docs_url}{sow_doc_id}/download-url/"
            assert c_sp_ten.get(comp_docs_url).status_code == 403
            assert (
                c_sp_ten.post(
                    comp_docs_url,
                    {"file_record_id": sow_file_id, "title": "Leak"},
                    format="json",
                ).status_code
                == 403
            )
            assert c_sp_ten.get(comp_sow_dl).status_code == 403
            assert (
                c_iro.get(
                    f"{comp_docs_url}?sponsored_project_id={sp_dept_a.id}"
                ).status_code
                == 400
            )
            assert (
                c_iro.post(
                    comp_docs_url,
                    {
                        "file_record_id": sow_file_id,
                        "sponsored_project_id": str(sp_dept_a.id),
                        "title": "Blocked",
                    },
                    format="json",
                ).status_code
                == 400
            )
            # Company doc listing excludes SOW, and company download 404s on SOW
            r_comp_list = c_comp_view.get(comp_docs_url)
            assert r_comp_list.status_code == 200
            assert r_comp_list.json()["results"] == []
            assert c_comp_view.get(comp_sow_dl).status_code == 404

            # 6. Legitimate Company document workflow still succeeds cleanly
            r_comp_up = c_comp_mgr.post(
                f"{comp_docs_url}upload-url/",
                {
                    "original_filename": "profile.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(valid_pdf),
                },
                format="json",
            )
            assert r_comp_up.status_code == 201
            comp_fid = r_comp_up.json()["file_record_id"]
            assert (
                c_comp_mgr.post(
                    f"/api/v1/documents/{comp_fid}/confirm/", {}, format="json"
                ).status_code
                == 200
            )
            r_comp_att = c_comp_mgr.post(
                comp_docs_url,
                {"file_record_id": comp_fid, "title": "Partner Profile"},
                format="json",
            )
            assert r_comp_att.status_code == 201
            assert "sponsored_project_id" not in r_comp_att.json()
            assert (
                c_comp_view.get(
                    f"{comp_docs_url}{r_comp_att.json()['id']}/download-url/"
                ).status_code
                == 200
            )
            assert (
                c_comp_view.get(
                    f"/api/v1/documents/{comp_fid}/download-url/"
                ).status_code
                == 200
            )

            # 7. Malformed PDF on /sow/confirm/ quarantines without attaching
            r_bad_up = c_sp_dept_a.post(
                sow_upload_path_a,
                {
                    "original_filename": "bad.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 16,
                },
                format="json",
            )
            assert r_bad_up.status_code == 201
            bad_fid = r_bad_up.json()["file_record_id"]
            with patch(
                "apps.documents.services._require_configured_s3",
                return_value=(
                    _fake_s3_client(b"NOT_A_PDF_HEADER"),
                    "labops-test-bucket",
                ),
            ):
                r_bad_conf = c_sp_dept_a.post(
                    sow_confirm_path_a,
                    {"file_record_id": bad_fid},
                    format="json",
                )
            assert r_bad_conf.status_code == 415
            with tenant_context(ten1.id):
                bad_rec = FileRecord.objects.get(id=bad_fid)
                assert bad_rec.upload_status == FileUploadStatus.QUARANTINED
                assert bad_rec.scan_status == FileScanStatus.INFECTED
                assert not IndustryDocument.objects.filter(
                    file_record_id=bad_fid
                ).exists()

            # 8. Unknown / outcome / visit resources fail closed on generic routes
            bad_s3_key = "/".join(
                [
                    "tenants",
                    str(ten1.id),
                    "industryops",
                    "outcome",
                    f"{uuid.uuid4()}_outcome.pdf",
                ]
            )
            with tenant_context(ten1.id):
                outcome_rec = FileRecord.objects.create(
                    tenant_id=ten1.id,
                    module=DocumentModule.INDUSTRYOPS,
                    original_filename="outcome.pdf",
                    s3_key=bad_s3_key,
                    mime_type="application/pdf",
                    size_bytes=len(valid_pdf),
                    upload_status=FileUploadStatus.AVAILABLE,
                    scan_status=FileScanStatus.CLEAN,
                    uploaded_by_membership_id=t1["members"]["iro"].id,
                )
            assert (
                c_iro.get(
                    f"/api/v1/documents/{outcome_rec.id}/download-url/"
                ).status_code
                == 400
            )

    def test_m66_stage1_sow_av_scan_lifecycle_and_mixed_legacy_isolation_pg16(
        self,
    ) -> None:
        """Verify AV-enabled SOW lifecycle & mixed-target download isolation on PG16."""
        suffix = uuid.uuid4().hex[:6]
        t1 = self._seed_tenant(suffix=suffix)
        t2 = self._seed_tenant(suffix=f"x{suffix[:5]}")
        ten1 = t1["tenant"]
        c_a, c_b = t1["campuses"]
        d_a, d_b = t1["departments"]
        comp1 = t1["company"]
        sp_dept_a = t1["projects"]["dept_a"]
        sp_dept_b = t1["projects"]["dept_b"]

        valid_pdf = b"%PDF-1.4\n1 0 obj\n<< /Title (SOW PG16 AV) >>\nendobj\n%%EOF\n"
        truncated_pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"
        deleted_keys: list[str] = []

        class _TrackingFakeS3:
            def __init__(self, payload: bytes) -> None:
                self._payload = payload

            def generate_presigned_url(
                self, operation: str, Params: dict[str, Any], ExpiresIn: int
            ) -> str:
                key = Params.get("Key", "object")
                return (
                    f"https://s3.labops.test/{operation}?key={key}&expires={ExpiresIn}"
                )

            def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:
                del Bucket, Key
                return {
                    "ContentLength": len(self._payload),
                    "ContentType": "application/pdf",
                    "ETag": "etag-av-pg16",
                }

            def get_object(
                self, Bucket: str, Key: str, Range: str | None = None
            ) -> dict[str, Any]:
                del Bucket, Key
                body = self._payload[:64] if Range else self._payload
                return {"Body": io.BytesIO(body), "ETag": "etag-av-pg16"}

            def delete_object(self, Bucket: str, Key: str) -> dict[str, Any]:
                del Bucket
                deleted_keys.append(Key)
                return {}

        c_iro = _auth_client_for_member(
            user=t1["users"]["iro"], tenant_id=ten1.id, membership=t1["members"]["iro"]
        )
        c_sp_dept_a = _auth_client_for_member(
            user=t1["users"]["sp_dept_a"],
            tenant_id=ten1.id,
            membership=t1["members"]["sp_dept_a"],
        )
        c_mou_mgr = _auth_client_for_member(
            user=t1["users"]["mou_mgr"],
            tenant_id=ten1.id,
            membership=t1["members"]["mou_mgr"],
        )
        c_t2_iro = _auth_client_for_member(
            user=t2["users"]["iro"],
            tenant_id=t2["tenant"].id,
            membership=t2["members"]["iro"],
        )

        storage_cfg = SimpleNamespace(
            is_configured=True, bucket_name="labops-test-bucket"
        )
        sow_upload_path_a = (
            f"/api/v1/industryops/sponsored-projects/{sp_dept_a.id}/sow/upload-url/"
        )
        sow_confirm_path_a = (
            f"/api/v1/industryops/sponsored-projects/{sp_dept_a.id}/sow/confirm/"
        )
        sow_dl_path_a = (
            f"/api/v1/industryops/sponsored-projects/{sp_dept_a.id}/sow/download-url/"
        )

        # Part A: MALWARE_SCAN_ENABLED=True Safe Pending-Association SOW lifecycle
        s3_valid = _TrackingFakeS3(valid_pdf)
        with (
            override_settings(MALWARE_SCAN_ENABLED=True),
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=storage_cfg,
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_valid),
            patch(
                "apps.documents.tasks.get_object_storage_config",
                return_value=storage_cfg,
            ),
            patch("apps.documents.tasks.create_s3_client", return_value=s3_valid),
            patch("apps.documents.services._enqueue_av_scan") as mock_enqueue,
        ):
            r_up = c_sp_dept_a.post(
                sow_upload_path_a,
                {
                    "original_filename": "av_sow.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(valid_pdf),
                },
                format="json",
            )
            assert r_up.status_code == 201
            sow_fid = r_up.json()["file_record_id"]

            r_conf = c_sp_dept_a.post(
                sow_confirm_path_a,
                {"file_record_id": sow_fid, "title": "AV Pending SOW"},
                format="json",
            )
            assert r_conf.status_code == 200
            conf_data = r_conf.json()
            assert conf_data["upload_status"] == FileUploadStatus.PENDING_UPLOAD
            assert conf_data["scan_status"] == FileScanStatus.PENDING
            assert conf_data["sponsored_project_id"] == str(sp_dept_a.id)
            mock_enqueue.assert_called_once_with(ten1.id, uuid.UUID(sow_fid))

            with tenant_context(ten1.id):
                assert (
                    IndustryDocument.objects.for_tenant(ten1.id)
                    .filter(sponsored_project_id=sp_dept_a.id, file_record_id=sow_fid)
                    .count()
                    == 1
                )

            # Pending downloads fail closed 409 on dedicated and shared endpoints
            assert c_sp_dept_a.get(sow_dl_path_a).status_code == 409
            assert (
                c_sp_dept_a.get(
                    f"/api/v1/documents/{sow_fid}/download-url/"
                ).status_code
                == 409
            )

            # Repeated /sow/confirm/ while still PENDING_UPLOAD is idempotent
            r_conf_dup = c_sp_dept_a.post(
                sow_confirm_path_a,
                {"file_record_id": sow_fid, "title": "AV Pending SOW"},
                format="json",
            )
            assert r_conf_dup.status_code == 200
            with tenant_context(ten1.id):
                assert (
                    IndustryDocument.objects.for_tenant(ten1.id)
                    .filter(sponsored_project_id=sp_dept_a.id, file_record_id=sow_fid)
                    .count()
                    == 1
                )

            # Clean ClamAV scan promotes PENDING_UPLOAD -> AVAILABLE/CLEAN
            with patch(
                "apps.documents.tasks.scan_stream_with_clamav",
                return_value=(True, "ok"),
            ):
                assert scan_uploaded_document(str(ten1.id), sow_fid) == "CLEAN"
                assert scan_uploaded_document(str(ten1.id), sow_fid) == "NOOP"

            with tenant_context(ten1.id):
                promoted = FileRecord.objects.for_tenant(ten1.id).get(id=sow_fid)
                assert promoted.upload_status == FileUploadStatus.AVAILABLE
                assert promoted.scan_status == FileScanStatus.CLEAN

            # Post-scan /sow/confirm/ remains idempotent with zero duplicate links
            assert (
                c_sp_dept_a.post(
                    sow_confirm_path_a,
                    {"file_record_id": sow_fid},
                    format="json",
                ).status_code
                == 200
            )
            with tenant_context(ten1.id):
                assert (
                    IndustryDocument.objects.for_tenant(ten1.id)
                    .filter(sponsored_project_id=sp_dept_a.id, file_record_id=sow_fid)
                    .count()
                    == 1
                )

            # Both dedicated and shared downloads succeed 200 once AVAILABLE/CLEAN
            assert c_sp_dept_a.get(sow_dl_path_a).status_code == 200
            assert (
                c_sp_dept_a.get(
                    f"/api/v1/documents/{sow_fid}/download-url/"
                ).status_code
                == 200
            )

            # Infected SOW upload confirms pending, then AV task quarantines
            with tenant_context(ten1.id):
                sp_inf_a = SponsoredProject.objects.create(
                    tenant_id=ten1.id,
                    company_id=comp1.id,
                    campus_id=c_a.id,
                    department_id=d_a.id,
                    title="Dept A Infected SOW Test Grant",
                    sponsorship_amount_paise=1_500_000,
                    status=SponsoredProjectStatus.ACTIVE,
                    managed_by_membership_id=t1["members"]["iro"].id,
                )
            inf_upload_path = (
                f"/api/v1/industryops/sponsored-projects/{sp_inf_a.id}/sow/upload-url/"
            )
            inf_confirm_path = (
                f"/api/v1/industryops/sponsored-projects/{sp_inf_a.id}/sow/confirm/"
            )
            inf_dl_path = (
                "/api/v1/industryops/sponsored-projects/"
                f"{sp_inf_a.id}/sow/download-url/"
            )
            r_inf_up = c_sp_dept_a.post(
                inf_upload_path,
                {
                    "original_filename": "infected_sow.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(valid_pdf),
                },
                format="json",
            )
            assert r_inf_up.status_code == 201
            inf_fid = r_inf_up.json()["file_record_id"]
            assert (
                c_sp_dept_a.post(
                    inf_confirm_path,
                    {"file_record_id": inf_fid, "title": "Infected Candidate"},
                    format="json",
                ).status_code
                == 200
            )
            with patch(
                "apps.documents.tasks.scan_stream_with_clamav",
                return_value=(False, "stream: Eicar-Test-Signature FOUND"),
            ):
                assert scan_uploaded_document(str(ten1.id), inf_fid) == "QUARANTINED"

            with tenant_context(ten1.id):
                inf_rec = FileRecord.objects.for_tenant(ten1.id).get(id=inf_fid)
                assert inf_rec.upload_status == FileUploadStatus.QUARANTINED
                assert inf_rec.scan_status == FileScanStatus.INFECTED
                assert inf_rec.s3_key in deleted_keys

            assert c_sp_dept_a.get(inf_dl_path).status_code == 403
            assert (
                c_sp_dept_a.get(
                    f"/api/v1/documents/{inf_fid}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_sp_dept_a.post(
                    inf_confirm_path,
                    {"file_record_id": inf_fid},
                    format="json",
                ).status_code
                == 409
            )

        # Truncated-EOF PDF rejected 415 during /sow/confirm/ under AV enabled
        s3_trunc = _TrackingFakeS3(truncated_pdf)
        with (
            override_settings(MALWARE_SCAN_ENABLED=True),
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=storage_cfg,
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_trunc),
        ):
            r_tr_up = c_sp_dept_a.post(
                sow_upload_path_a,
                {
                    "original_filename": "trunc.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(truncated_pdf),
                },
                format="json",
            )
            assert r_tr_up.status_code == 201
            tr_fid = r_tr_up.json()["file_record_id"]
            assert (
                c_sp_dept_a.post(
                    sow_confirm_path_a,
                    {"file_record_id": tr_fid},
                    format="json",
                ).status_code
                == 415
            )
            with tenant_context(ten1.id):
                tr_rec = FileRecord.objects.for_tenant(ten1.id).get(id=tr_fid)
                assert tr_rec.upload_status == FileUploadStatus.QUARANTINED
                assert tr_rec.scan_status == FileScanStatus.INFECTED
                assert not IndustryDocument.objects.filter(
                    file_record_id=tr_fid
                ).exists()
            assert (
                c_sp_dept_a.get(f"/api/v1/documents/{tr_fid}/download-url/").status_code
                == 403
            )

        # Part B: All 9 AUD-M66S1-02 shared download scenarios against real PG16 & RLS
        with platform_admin_db_context():
            extra_users: dict[str, User] = {}
            for utag in (
                "dual_a",
                "dual_b",
                "dual_own_a",
                "mou_a",
                "intern_a",
                "intern_b",
            ):
                u = User.objects.create_user(
                    email=f"{utag}-{suffix}@labops.internal",
                    password="StrongPassword!123",
                    full_name=f"{utag.upper()} {suffix}",
                    status=UserStatus.ACTIVE,
                )
                extra_users[utag] = u
                self._cleanup_users.append(u.id)

        with tenant_context(ten1.id):
            role_dual = Role.objects.create(
                tenant_id=ten1.id,
                name="Dual MoU+SP",
                slug=f"dual_{suffix}",
                default_scope=ScopeLevel.DEPARTMENT,
            )
            for code in (
                "industryops.mous.manage",
                "industryops.sponsored_projects.manage",
            ):
                RolePermission.objects.create(
                    tenant_id=ten1.id,
                    role_id=role_dual.id,
                    permission=Permission.objects.get(code=code),
                )
            role_mou_only = Role.objects.create(
                tenant_id=ten1.id,
                name="Dept MoU",
                slug=f"mou_only_{suffix}",
                default_scope=ScopeLevel.DEPARTMENT,
            )
            RolePermission.objects.create(
                tenant_id=ten1.id,
                role_id=role_mou_only.id,
                permission=Permission.objects.get(code="industryops.mous.manage"),
            )
            role_intern = Role.objects.create(
                tenant_id=ten1.id,
                name="Dept Intern",
                slug=f"intern_{suffix}",
                default_scope=ScopeLevel.DEPARTMENT,
            )
            RolePermission.objects.create(
                tenant_id=ten1.id,
                role_id=role_intern.id,
                permission=Permission.objects.get(
                    code="industryops.internships.manage"
                ),
            )

            def _mk_extra_mem(
                utag: str,
                *,
                scope_level: str,
                role_obj: Role,
                cid: uuid.UUID,
                did: uuid.UUID,
            ) -> Membership:
                m = Membership.objects.create(
                    tenant_id=ten1.id,
                    user=extra_users[utag],
                    employee_code=f"{utag.upper()}-{suffix}",
                    primary_campus_id=cid,
                    primary_department_id=did,
                    scope_level=scope_level,
                    scoped_campus_ids=[str(cid)],
                    scoped_department_ids=[str(did)],
                )
                MembershipRole.objects.create(
                    tenant_id=ten1.id,
                    membership_id=m.id,
                    role_id=role_obj.id,
                )
                return cast(Membership, m)

            m_dual_a = _mk_extra_mem(
                "dual_a",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=role_dual,
                cid=c_a.id,
                did=d_a.id,
            )
            m_dual_b = _mk_extra_mem(
                "dual_b",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=role_dual,
                cid=c_b.id,
                did=d_b.id,
            )
            m_dual_own_a = _mk_extra_mem(
                "dual_own_a",
                scope_level=ScopeLevel.OWNED_ONLY,
                role_obj=role_dual,
                cid=c_a.id,
                did=d_a.id,
            )
            m_mou_a = _mk_extra_mem(
                "mou_a",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=role_mou_only,
                cid=c_a.id,
                did=d_a.id,
            )
            m_intern_a = _mk_extra_mem(
                "intern_a",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=role_intern,
                cid=c_a.id,
                did=d_a.id,
            )
            m_intern_b = _mk_extra_mem(
                "intern_b",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=role_intern,
                cid=c_b.id,
                did=d_b.id,
            )

            def _mk_avail_file(rtype: str, fname: str) -> FileRecord:
                fid = uuid.uuid4()
                return cast(
                    FileRecord,
                    FileRecord.objects.create(
                        id=fid,
                        tenant_id=ten1.id,
                        module=DocumentModule.INDUSTRYOPS,
                        original_filename=fname,
                        s3_key=f"tenants/{ten1.id}/industryops/{rtype}/{fid}_{fname}",
                        mime_type="application/pdf",
                        size_bytes=len(valid_pdf),
                        sha256_checksum="a" * 64,
                        upload_status=FileUploadStatus.AVAILABLE,
                        scan_status=FileScanStatus.CLEAN,
                        uploaded_by_membership_id=t1["members"]["iro"].id,
                    ),
                )

            f_mou_only = _mk_avail_file("mou", "mou_only.pdf")
            f_sp_only = _mk_avail_file("sponsored_project", "sp_only.pdf")
            f_mixed_d1 = _mk_avail_file("mou", "legacy_mixed_d1.pdf")
            f_mixed_bad_mou = _mk_avail_file("mou", "legacy_mixed_bad_mou.pdf")
            f_mixed_bad_sp = _mk_avail_file("mou", "legacy_mixed_bad_sp.pdf")
            f_cert = _mk_avail_file("student_internship", "cert_d1.pdf")

            mou_a = MouAgreement.objects.create(
                tenant_id=ten1.id,
                company_id=comp1.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                reference_number=f"MOU-D1-{suffix}",
                title="Dept A MoU",
                start_date=date(2026, 1, 1),
                status=MouStatus.ACTIVE,
                signed_document_id=f_mou_only.id,
                created_by_membership_id=t1["members"]["iro"].id,
            )
            mou_mix_a = MouAgreement.objects.create(
                tenant_id=ten1.id,
                company_id=comp1.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                reference_number=f"MOU-MIX-{suffix}",
                title="Dept A Mixed MoU",
                start_date=date(2026, 1, 1),
                status=MouStatus.ACTIVE,
                created_by_membership_id=t1["members"]["iro"].id,
            )
            mou_b = MouAgreement.objects.create(
                tenant_id=ten1.id,
                company_id=comp1.id,
                campus_id=c_b.id,
                department_id=d_b.id,
                reference_number=f"MOU-D2-{suffix}",
                title="Dept B MoU",
                start_date=date(2026, 1, 1),
                status=MouStatus.ACTIVE,
                created_by_membership_id=t1["members"]["iro"].id,
            )
            IndustryDocument.objects.create(
                tenant_id=ten1.id,
                mou_id=mou_a.id,
                file_record_id=f_mou_only.id,
                title="MoU Only",
            )
            IndustryDocument.objects.create(
                tenant_id=ten1.id,
                sponsored_project_id=sp_dept_a.id,
                file_record_id=f_sp_only.id,
                title="SP Only",
            )
            IndustryDocument.objects.create(
                tenant_id=ten1.id,
                mou_id=mou_mix_a.id,
                sponsored_project_id=sp_dept_a.id,
                file_record_id=f_mixed_d1.id,
                title="Legacy Mixed D1",
            )
            IndustryDocument.objects.create(
                tenant_id=ten1.id,
                mou_id=mou_b.id,
                sponsored_project_id=sp_dept_a.id,
                file_record_id=f_mixed_bad_mou.id,
                title="Legacy Mixed Out-Of-Scope MoU",
            )
            IndustryDocument.objects.create(
                tenant_id=ten1.id,
                mou_id=mou_mix_a.id,
                sponsored_project_id=sp_dept_b.id,
                file_record_id=f_mixed_bad_sp.id,
                title="Legacy Mixed Out-Of-Scope SOW",
            )
            stu_a = StudentProfile.objects.create(
                tenant_id=ten1.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                roll_number=f"22CS{suffix[:4]}77",
                full_name="Meera Krishnan",
                program="BTech CSE",
                current_semester=6,
                graduation_year=2027,
            )
            StudentInternship.objects.create(
                tenant_id=ten1.id,
                student_profile_id=stu_a.id,
                company_id=comp1.id,
                role_title="Research Intern",
                start_date=date(2026, 6, 1),
                status=StudentInternshipStatus.COMPLETED,
                certificate_file_id=f_cert.id,
            )

        c_dual_a = _auth_client_for_member(
            user=extra_users["dual_a"], tenant_id=ten1.id, membership=m_dual_a
        )
        c_dual_b = _auth_client_for_member(
            user=extra_users["dual_b"], tenant_id=ten1.id, membership=m_dual_b
        )
        c_dual_own_a = _auth_client_for_member(
            user=extra_users["dual_own_a"],
            tenant_id=ten1.id,
            membership=m_dual_own_a,
        )
        c_mou_a = _auth_client_for_member(
            user=extra_users["mou_a"], tenant_id=ten1.id, membership=m_mou_a
        )
        c_intern_a = _auth_client_for_member(
            user=extra_users["intern_a"], tenant_id=ten1.id, membership=m_intern_a
        )
        c_intern_b = _auth_client_for_member(
            user=extra_users["intern_b"], tenant_id=ten1.id, membership=m_intern_b
        )

        with patch(
            "apps.documents.services._require_configured_s3",
            return_value=(_TrackingFakeS3(valid_pdf), "labops-test-bucket"),
        ):
            # 1. MoU-only remains intact
            assert (
                c_mou_a.get(
                    f"/api/v1/documents/{f_mou_only.id}/download-url/"
                ).status_code
                == 200
            )
            assert (
                c_sp_dept_a.get(
                    f"/api/v1/documents/{f_mou_only.id}/download-url/"
                ).status_code
                == 403
            )
            # 2. SponsoredProject-only
            assert (
                c_sp_dept_a.get(
                    f"/api/v1/documents/{f_sp_only.id}/download-url/"
                ).status_code
                == 200
            )
            assert (
                c_dual_b.get(
                    f"/api/v1/documents/{f_sp_only.id}/download-url/"
                ).status_code
                == 403
            )
            # 3 & 4. Legacy mixed blocked for single-perm callers (.mous or .sp only)
            assert (
                c_mou_mgr.get(
                    f"/api/v1/documents/{f_mixed_d1.id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_mou_a.get(
                    f"/api/v1/documents/{f_mixed_d1.id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_sp_dept_a.get(
                    f"/api/v1/documents/{f_mixed_d1.id}/download-url/"
                ).status_code
                == 403
            )
            # 5. Legacy mixed blocked for OWNED_ONLY even with dual perms
            assert (
                c_dual_own_a.get(
                    f"/api/v1/documents/{f_mixed_d1.id}/download-url/"
                ).status_code
                == 403
            )
            # 6. Legacy mixed blocked when either SOW or MoU lies outside scope
            assert (
                c_dual_b.get(
                    f"/api/v1/documents/{f_mixed_d1.id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_dual_a.get(
                    f"/api/v1/documents/{f_mixed_bad_mou.id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_dual_a.get(
                    f"/api/v1/documents/{f_mixed_bad_sp.id}/download-url/"
                ).status_code
                == 403
            )
            # 7. Legacy mixed succeeds when both perms and both scopes match
            assert (
                c_dual_a.get(
                    f"/api/v1/documents/{f_mixed_d1.id}/download-url/"
                ).status_code
                == 200
            )
            assert (
                c_iro.get(
                    f"/api/v1/documents/{f_mixed_d1.id}/download-url/"
                ).status_code
                == 200
            )
            # 8. Cross-tenant isolation returns 404
            assert (
                c_t2_iro.get(
                    f"/api/v1/documents/{f_mixed_d1.id}/download-url/"
                ).status_code
                == 404
            )
            # 9. Internship certificate download remains intact
            assert (
                c_intern_a.get(
                    f"/api/v1/documents/{f_cert.id}/download-url/"
                ).status_code
                == 200
            )
            assert (
                c_intern_b.get(
                    f"/api/v1/documents/{f_cert.id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_mou_mgr.get(
                    f"/api/v1/documents/{f_cert.id}/download-url/"
                ).status_code
                == 403
            )
            assert (
                c_iro.get(f"/api/v1/documents/{f_cert.id}/download-url/").status_code
                == 200
            )
