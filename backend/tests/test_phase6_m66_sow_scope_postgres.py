"""Real PostgreSQL 16 integration, RLS & security matrix tests for M6.6 Stage 1."""

from __future__ import annotations

import io
import uuid
from collections.abc import Mapping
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
from apps.industryops.enums import CompanyStatus, SponsoredProjectStatus
from apps.industryops.models import (
    Company,
    IndustryDocument,
    SponsoredProject,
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
                    scope=ScopeResolver.from_membership(t1["members"]["sp_ten"]),
                ).values_list("id", flat=True)
            )
            assert ten_ids == {p.id for p in t1["projects"].values()}

            camp_ids = set(
                filter_sponsored_projects_by_scope(
                    tenant_id=tenant1.id,
                    queryset=sp_all,
                    scope=ScopeResolver.from_membership(t1["members"]["sp_camp_a"]),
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
                    scope=ScopeResolver.from_membership(t1["members"]["sp_dept_a"]),
                ).values_list("id", flat=True)
            )
            assert dept_ids == {t1["projects"]["dept_a"].id}

            # Non-TENANT hierarchy resolution blocks institution-wide NULL placement
            sp_camp_scope = ScopeResolver.from_membership(t1["members"]["sp_camp_a"])
            assert resolve_and_validate_sponsored_project_hierarchy(
                tenant_id=tenant1.id,
                campus_id=None,
                department_id=d_a.id,
                scope=ScopeResolver.from_membership(t1["members"]["sp_ten"]),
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
