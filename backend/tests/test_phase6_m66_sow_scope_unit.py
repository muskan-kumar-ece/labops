"""M6.6 Stage 1 offline/unit tests for SponsoredProject org scope & SOW security."""

from __future__ import annotations

import io
import uuid
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.migrations.loader import MigrationLoader
from django.test import override_settings
from django.urls import resolve
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.quotas import SubscriptionAccessState
from apps.core.tenancy import tenant_context
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.documents.services import (
    DocumentAuthorizationContext,
    confirm_uploaded_document,
    create_download_url,
)
from apps.documents.tasks import scan_uploaded_document
from apps.documents.views import DocumentDownloadUrlView
from apps.industryops.models import (
    IndustryDocument,
    MouAgreement,
    SponsoredProject,
    StudentInternship,
)
from apps.industryops.serializers import (
    CompanyDocumentAttachSerializer,
    CompanyDocumentSerializer,
    SponsoredProjectSowConfirmRequestSerializer,
)
from apps.industryops.services import (
    COMPANY_DOCUMENT_VIEW_PERMISSIONS,
    COMPANY_DOCUMENT_WRITE_PERMISSIONS,
    SPONSORED_PROJECT_MANAGE_PERMISSIONS,
    assert_sponsored_project_in_scope,
    authorize_industryops_document_access,
    filter_sponsored_projects_by_scope,
    get_sponsored_project_for_scope,
    resolve_and_validate_sponsored_project_hierarchy,
    sponsored_project_allowed_in_scope,
    validate_mou_encloses_sponsored_project_scope,
    validate_sponsored_project_research_project_scope_match,
)
from apps.industryops.views import (
    CompanyDocumentDownloadUrlView,
    CompanyDocumentListAttachView,
    SponsoredProjectSowConfirmView,
    SponsoredProjectSowDownloadUrlView,
    SponsoredProjectSowUploadUrlView,
)
from apps.organizations.models import MembershipStatus, ScopeLevel
from apps.permissions.evaluator import ScopeResolver
from apps.subscriptions.models import SubscriptionStatus
from config.urls import urlpatterns as _urls  # noqa: F401
from tests.test_phase6_m62_unit import (
    _bind_request,
    _make_fake_qs,
    _make_scope,
    _offline_dispatch,
    generate_uuid7,
)


def _dispatch_view(
    view_cls: Any,
    req: Any,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    scope: ScopeResolver,
    perms: frozenset[str],
    sub_state: SubscriptionAccessState | None = None,
    **kwargs: Any,
) -> Any:
    active_sub = sub_state or SubscriptionAccessState(
        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
    )
    with _offline_dispatch(tenant_id=tenant_id, perms=perms, sub_state=active_sub):
        return view_cls.as_view()(
            _bind_request(req, tenant_id=tenant_id, user_id=user_id, scope=scope),
            **kwargs,
        )


def _mk_spon(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    company_id: uuid.UUID | None = None,
    created_by: uuid.UUID | None = None,
) -> SponsoredProject:
    sp = SponsoredProject(
        id=generate_uuid7(),
        tenant_id=tenant_id,
        company_id=company_id or generate_uuid7(),
        campus_id=campus_id,
        department_id=department_id,
        title="IoT Lab Grant",
        sponsorship_amount_paise=500_000,
        managed_by_membership_id=created_by or generate_uuid7(),
    )
    sp.created_by_membership_id = created_by
    return sp


def _mk_sow_record(
    *,
    tenant_id: uuid.UUID,
    uploaded_by: uuid.UUID,
    resource_type: str = "sponsored_project",
    filename: str = "sow.pdf",
    mime_type: str = "application/pdf",
    upload_status: str = FileUploadStatus.AVAILABLE,
    scan_status: str = FileScanStatus.CLEAN,
) -> FileRecord:
    fid = generate_uuid7()
    return FileRecord(
        id=fid,
        tenant_id=tenant_id,
        module=DocumentModule.INDUSTRYOPS,
        original_filename=filename,
        s3_key=f"tenants/{tenant_id}/industryops/{resource_type}/{fid}_{filename}",
        mime_type=mime_type,
        size_bytes=64,
        upload_status=upload_status,
        scan_status=scan_status,
        uploaded_by_membership_id=uploaded_by,
    )


def test_m66_stage1_schema_migration_0005_and_outcomes_untouched() -> None:
    """Verify 0005 migration structure, FKs, backfill priority & Model.clean."""
    tid = generate_uuid7()
    c_id = generate_uuid7()
    d_id = generate_uuid7()
    m_id = generate_uuid7()

    # SponsoredProject gains nullable campus_id/department_id + check/index
    sp_fields = {f.name: f for f in SponsoredProject._meta.get_fields()}
    assert sp_fields["campus_id"].null is True
    assert sp_fields["department_id"].null is True
    assert "chk_spon_proj_dept_requires_campus" in {
        c.name for c in SponsoredProject._meta.constraints
    }
    assert "idx_spon_proj_org_scope" in {i.name for i in SponsoredProject._meta.indexes}

    # CollaborationOutcome gained org columns in Stage 2B (0006), NOT Stage 1 (0005)
    stage1_loader = MigrationLoader(None, ignore_no_migrations=True)
    stage1_state = stage1_loader.project_state(
        ("industryops", "0005_sponsored_project_org_scope")
    )
    co_stage1_model = stage1_state.apps.get_model("industryops", "CollaborationOutcome")
    co_field_names = {f.name for f in co_stage1_model._meta.get_fields()}
    assert "campus_id" not in co_field_names
    assert "department_id" not in co_field_names

    # SponsoredProject.clean() rejects department without campus
    bad_sp = SponsoredProject(
        tenant_id=tid,
        company_id=generate_uuid7(),
        campus_id=None,
        department_id=d_id,
        title="Bad Uncampused Project",
        sponsorship_amount_paise=1000,
        managed_by_membership_id=m_id,
    )
    with pytest.raises(DjangoValidationError, match="Campus is required"):
        bad_sp.clean()

    # Historical (NULL, NULL), campus-only, and campus+dept are all valid model states
    for cid_val, did_val in ((None, None), (c_id, None), (c_id, d_id)):
        ok_sp = SponsoredProject(
            tenant_id=tid,
            company_id=generate_uuid7(),
            campus_id=cid_val,
            department_id=did_val,
            title="Valid Sponsored Project",
            sponsorship_amount_paise=1000,
            managed_by_membership_id=m_id,
        )
        ok_sp.clean()

    # Migration 0005 graph & reversible RunSQL inspection
    loader = MigrationLoader(None, ignore_no_migrations=True)
    loader.build_graph()
    assert not loader.detect_conflicts()
    assert ("industryops", "0006_collaboration_outcome_org_scope") in (
        loader.graph.leaf_nodes("industryops")
    )
    m5 = loader.get_migration("industryops", "0005_sponsored_project_org_scope")
    m6 = loader.get_migration("industryops", "0006_collaboration_outcome_org_scope")
    assert ("industryops", "0005_sponsored_project_org_scope") in list(m6.dependencies)
    assert set(m5.dependencies) == {
        ("industryops", "0004_student_internship_offered_default"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
        ("researchops", "0004_researchops_m51_fks_rls_and_triggers"),
    }
    mig_src = (
        Path(settings.BASE_DIR)
        / "apps"
        / "industryops"
        / "migrations"
        / "0005_sponsored_project_org_scope.py"
    ).read_text(encoding="utf-8")
    for required_name in (
        "fk_spon_proj_campus",
        "fk_spon_proj_department",
        "fk_spon_proj_campus_department",
        "chk_spon_proj_dept_requires_campus",
        "idx_spon_proj_org_scope",
        "_temporary_owner_policies",
        "research_projects",
        "mou_agreements",
    ):
        assert required_name in mig_src

    # Verify RunSQL ops are reversible and state evolves cleanly across 0004 -> 0005
    state_0004 = loader.project_state(
        ("industryops", "0004_student_internship_offered_default")
    )
    state_0005 = loader.project_state(
        ("industryops", "0005_sponsored_project_org_scope")
    )
    for op in m5.operations:
        if hasattr(op, "reverse_sql"):
            assert op.reverse_sql is not None
    assert "campus_id" in {
        f.name
        for f in state_0005.apps.get_model(
            "industryops", "SponsoredProject"
        )._meta.get_fields()
    }
    assert "campus_id" not in {
        f.name
        for f in state_0004.apps.get_model(
            "industryops", "SponsoredProject"
        )._meta.get_fields()
    }


def test_m66_stage1_scope_resolver_and_b2_c1_hierarchy_rules() -> None:
    """Verify M6-PO-10-B1 hybrid org scope & B2-C1 cross-entity scope rules."""
    tid = generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()
    d1, d2, d1_alt = generate_uuid7(), generate_uuid7(), generate_uuid7()
    m_mid = generate_uuid7()

    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=m_mid
    )
    campus_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS,
        tenant_id=tid,
        membership_id=m_mid,
        campus_ids=[str(c1)],
    )
    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=m_mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    owned_scope = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        tenant_id=tid,
        membership_id=m_mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )

    sp_null = _mk_spon(
        tenant_id=tid, campus_id=None, department_id=None, created_by=m_mid
    )
    sp_c1 = _mk_spon(tenant_id=tid, campus_id=c1, department_id=None, created_by=m_mid)
    sp_c1_d1 = _mk_spon(tenant_id=tid, campus_id=c1, department_id=d1, created_by=m_mid)
    sp_c1_dalt = _mk_spon(
        tenant_id=tid, campus_id=c1, department_id=d1_alt, created_by=m_mid
    )
    sp_c2_d2 = _mk_spon(tenant_id=tid, campus_id=c2, department_id=d2, created_by=m_mid)

    # TENANT sees all incl. historical (NULL, NULL)
    assert all(
        sponsored_project_allowed_in_scope(sponsored_project=s, scope=tenant_scope)
        for s in (sp_null, sp_c1, sp_c1_d1, sp_c1_dalt, sp_c2_d2)
    )
    # CAMPUS excludes (NULL, NULL) and other campuses
    assert (
        sponsored_project_allowed_in_scope(
            sponsored_project=sp_null, scope=campus_scope
        )
        is False
    )
    assert (
        sponsored_project_allowed_in_scope(sponsored_project=sp_c1, scope=campus_scope)
        is True
    )
    assert (
        sponsored_project_allowed_in_scope(
            sponsored_project=sp_c1_d1, scope=campus_scope
        )
        is True
    )
    assert (
        sponsored_project_allowed_in_scope(
            sponsored_project=sp_c2_d2, scope=campus_scope
        )
        is False
    )

    # DEPARTMENT sees exact department ONLY
    assert (
        sponsored_project_allowed_in_scope(sponsored_project=sp_null, scope=dept_scope)
        is False
    )
    assert (
        sponsored_project_allowed_in_scope(sponsored_project=sp_c1, scope=dept_scope)
        is False
    )
    assert (
        sponsored_project_allowed_in_scope(sponsored_project=sp_c1_d1, scope=dept_scope)
        is True
    )
    assert (
        sponsored_project_allowed_in_scope(
            sponsored_project=sp_c1_dalt, scope=dept_scope
        )
        is False
    )
    assert (
        sponsored_project_allowed_in_scope(sponsored_project=sp_c2_d2, scope=dept_scope)
        is False
    )

    # OWNED_ONLY denied across every shape even when created_by == caller
    assert all(
        sponsored_project_allowed_in_scope(sponsored_project=s, scope=owned_scope)
        is False
        for s in (sp_null, sp_c1, sp_c1_d1, sp_c2_d2)
    )

    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
    ):
        # OWNED_ONLY fails closed 403 on queryset filtering & single-object assertions
        with pytest.raises(PermissionDeniedDomainError, match="OWNED_ONLY"):
            filter_sponsored_projects_by_scope(
                tenant_id=tid, queryset=MagicMock(), scope=owned_scope
            )
        with pytest.raises(PermissionDeniedDomainError, match="OWNED_ONLY"):
            assert_sponsored_project_in_scope(
                tenant_id=tid, sponsored_project=sp_c1_d1, scope=owned_scope
            )
        with pytest.raises(PermissionDeniedDomainError, match="OWNED_ONLY"):
            get_sponsored_project_for_scope(
                tenant_id=tid, sponsored_project_id=sp_c1_d1.id, scope=owned_scope
            )

        # CAMPUS excludes NULL, non-matching campus; TENANT returns base queryset intact
        qs_mock = MagicMock()
        assert (
            filter_sponsored_projects_by_scope(
                tenant_id=tid, queryset=qs_mock, scope=tenant_scope
            )
            is qs_mock
        )
        filter_sponsored_projects_by_scope(
            tenant_id=tid, queryset=qs_mock, scope=campus_scope
        )
        qs_mock.filter.assert_called_with(campus_id__in=campus_scope.campus_ids)

        # Cross-tenant record rejected 404
        with pytest.raises(ResourceNotFoundDomainError):
            assert_sponsored_project_in_scope(
                tenant_id=tid,
                sponsored_project=_mk_spon(tenant_id=generate_uuid7(), campus_id=c1),
                scope=tenant_scope,
            )

        # Hierarchy placement validation
        with (
            patch("apps.industryops.services.access.Campus.objects") as mock_camp,
            patch("apps.industryops.services.access.Department.objects") as mock_dept,
        ):
            camp_exists = mock_camp.for_tenant.return_value.filter.return_value.exists
            camp_exists.return_value = True
            dept_first = mock_dept.for_tenant.return_value.filter.return_value.first
            dept_first.return_value = SimpleNamespace(id=d1, campus_id=c1)

            # TENANT can create unscoped (None, None) & auto-resolve campus from dept
            assert resolve_and_validate_sponsored_project_hierarchy(
                tenant_id=tid,
                campus_id=None,
                department_id=None,
                scope=tenant_scope,
            ) == (None, None)
            assert resolve_and_validate_sponsored_project_hierarchy(
                tenant_id=tid,
                campus_id=None,
                department_id=d1,
                scope=tenant_scope,
            ) == (c1, d1)

            # Non-TENANT cannot create (None, None) when auto_default is disabled
            multi_camp_scope = _make_scope(
                scope_level=ScopeLevel.CAMPUS,
                tenant_id=tid,
                membership_id=m_mid,
                campus_ids=[str(c1), str(c2)],
            )
            with pytest.raises(PermissionDeniedDomainError):
                resolve_and_validate_sponsored_project_hierarchy(
                    tenant_id=tid,
                    campus_id=None,
                    department_id=None,
                    scope=multi_camp_scope,
                )
            with pytest.raises(PermissionDeniedDomainError):
                resolve_and_validate_sponsored_project_hierarchy(
                    tenant_id=tid,
                    campus_id=None,
                    department_id=None,
                    scope=campus_scope,
                    auto_default_from_scope=False,
                )
            with pytest.raises(PermissionDeniedDomainError, match="OWNED_ONLY"):
                resolve_and_validate_sponsored_project_hierarchy(
                    tenant_id=tid,
                    campus_id=c1,
                    department_id=d1,
                    scope=owned_scope,
                )

            # Mismatched department campus rejected 400
            with pytest.raises(ValidationDomainError, match="specified campus"):
                resolve_and_validate_sponsored_project_hierarchy(
                    tenant_id=tid,
                    campus_id=c2,
                    department_id=d1,
                    scope=tenant_scope,
                )

    # B2-C1 ResearchProject exact scope match
    validate_sponsored_project_research_project_scope_match(
        sponsorship_campus_id=None,
        sponsorship_department_id=None,
        research_project_campus_id=None,
        research_project_department_id=None,
    )
    validate_sponsored_project_research_project_scope_match(
        sponsorship_campus_id=c1,
        sponsorship_department_id=d1,
        research_project_campus_id=c1,
        research_project_department_id=d1,
    )
    for bad_rp in ((c1, None), (None, None), (c2, d1), (c1, d2)):
        with pytest.raises(ValidationDomainError, match="match"):
            validate_sponsored_project_research_project_scope_match(
                sponsorship_campus_id=c1,
                sponsorship_department_id=d1,
                research_project_campus_id=bad_rp[0],
                research_project_department_id=bad_rp[1],
            )

    # B2-C1 MoU enclosing scope rules
    # Tenant-wide MoU encloses everything
    for target in ((None, None), (c1, None), (c1, d1)):
        validate_mou_encloses_sponsored_project_scope(
            mou_campus_id=None,
            mou_department_id=None,
            sponsorship_campus_id=target[0],
            sponsorship_department_id=target[1],
        )
    # Campus MoU encloses same campus + its depts, rejects NULL and other campus
    validate_mou_encloses_sponsored_project_scope(
        mou_campus_id=c1,
        mou_department_id=None,
        sponsorship_campus_id=c1,
        sponsorship_department_id=d1,
    )
    for bad_sp in ((None, None), (c2, None), (c2, d2)):
        with pytest.raises(ValidationDomainError, match="enclose"):
            validate_mou_encloses_sponsored_project_scope(
                mou_campus_id=c1,
                mou_department_id=None,
                sponsorship_campus_id=bad_sp[0],
                sponsorship_department_id=bad_sp[1],
            )
    # Dept MoU encloses exact same dept ONLY
    validate_mou_encloses_sponsored_project_scope(
        mou_campus_id=c1,
        mou_department_id=d1,
        sponsorship_campus_id=c1,
        sponsorship_department_id=d1,
    )
    for bad_sp in ((None, None), (c1, None), (c1, d2)):
        with pytest.raises(ValidationDomainError, match="enclose"):
            validate_mou_encloses_sponsored_project_scope(
                mou_campus_id=c1,
                mou_department_id=d1,
                sponsorship_campus_id=bad_sp[0],
                sponsorship_department_id=bad_sp[1],
            )
    with pytest.raises(ValidationDomainError):
        validate_mou_encloses_sponsored_project_scope(
            mou_campus_id=None,
            mou_department_id=d1,
            sponsorship_campus_id=None,
            sponsorship_department_id=None,
        )


def test_m66_stage1_sow_isolation_fail_closed_matrix() -> None:
    """Verify A5/D4-A SOW isolation, no TENANT bypass, & company boundary."""
    assert (
        "industryops.sponsored_projects.manage" not in COMPANY_DOCUMENT_VIEW_PERMISSIONS
    )
    assert (
        "industryops.sponsored_projects.manage"
        not in COMPANY_DOCUMENT_WRITE_PERMISSIONS
    )
    assert SPONSORED_PROJECT_MANAGE_PERMISSIONS == (
        "industryops.sponsored_projects.manage",
    )

    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()
    d1 = generate_uuid7()
    sp_id = generate_uuid7()

    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    campus1_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c1)],
    )
    dept1_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    owned_scope = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )

    sp_perms = frozenset({"industryops.sponsored_projects.manage"})
    comp_view_perms = frozenset({"industryops.companies.view"})
    comp_manage_perms = frozenset(
        {"industryops.companies.manage", "industryops.companies.view"}
    )
    mou_perms = frozenset({"industryops.mous.manage", "industryops.companies.view"})

    factory = APIRequestFactory()

    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
    ):
        # 1. Generic upload-url & confirm reject EVERY SOW alias for TENANT too
        for sow_alias in (
            "sow",
            "sows",
            "sow_document",
            "sow_documents",
            "statement_of_work",
            "sponsored_project",
            "sponsored_projects",
            "sponsored_project_sow",
        ):
            with pytest.raises(ValidationDomainError, match="dedicated"):
                authorize_industryops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.INDUSTRYOPS,
                        caller_membership_id=mid,
                        caller_scope=tenant_scope,
                        write=True,
                        resource_type=sow_alias,
                        resource_id=sp_id,
                        original_filename="sow.pdf",
                        mime_type="application/pdf",
                        caller_permissions=sp_perms,
                        dedicated_module_route=False,
                    )
                )

            pending_sow = _mk_sow_record(
                tenant_id=tid,
                uploaded_by=mid,
                resource_type=sow_alias,
                upload_status=FileUploadStatus.PENDING_UPLOAD,
                scan_status=FileScanStatus.PENDING,
            )
            with (
                patch("apps.documents.services._require_configured_s3") as mock_s3_req,
                patch("apps.documents.services.FileRecord.objects") as mock_fr,
                patch(
                    "apps.documents.services.resolve_subscription_state",
                    return_value=SubscriptionAccessState(
                        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
                    ),
                ),
                patch(
                    "apps.documents.services._MODULE_DOCUMENT_AUTHORIZERS",
                    {DocumentModule.INDUSTRYOPS: authorize_industryops_document_access},
                ),
            ):
                mock_fr.filter.return_value.first.return_value = pending_sow
                with pytest.raises(ValidationDomainError, match="dedicated"):
                    confirm_uploaded_document(
                        tenant_id=tid,
                        file_record_id=pending_sow.id,
                        caller_membership_id=mid,
                        caller_permissions=sp_perms,
                        caller_scope=tenant_scope,
                    )
                mock_s3_req.assert_not_called()

        # 2. Unknown, outcome, visit, session fail closed on write & read for TENANT
        for blocked_rtype in (
            "outcome",
            "collaboration_outcome",
            "visit",
            "expert_session",
            "unknown_bucket",
        ):
            with pytest.raises(ValidationDomainError, match="Unsupported"):
                authorize_industryops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.INDUSTRYOPS,
                        caller_membership_id=mid,
                        caller_scope=tenant_scope,
                        write=True,
                        resource_type=blocked_rtype,
                        caller_permissions=sp_perms | comp_manage_perms,
                    )
                )
            bad_read_rec = _mk_sow_record(
                tenant_id=tid, uploaded_by=mid, resource_type=blocked_rtype
            )
            with pytest.raises(ValidationDomainError, match="Unsupported"):
                authorize_industryops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.INDUSTRYOPS,
                        caller_membership_id=mid,
                        caller_scope=tenant_scope,
                        write=False,
                        file_record=bad_read_rec,
                        caller_permissions=sp_perms | comp_manage_perms,
                    )
                )

        # 3. Unlinked file read ALWAYS denied 403 EVEN for TENANT + uploader
        for unlinked_rtype in ("company", "sow", "mou", "student_internship"):
            unlinked = _mk_sow_record(
                tenant_id=tid, uploaded_by=mid, resource_type=unlinked_rtype
            )
            with (
                patch(
                    "apps.industryops.services.documents.IndustryDocument.objects"
                ) as mock_idoc,
                patch(
                    "apps.industryops.services.documents.MouAgreement.objects"
                ) as mock_mou,
                patch(
                    "apps.industryops.services.documents.StudentInternship.objects"
                ) as mock_si,
            ):
                mock_idoc.for_tenant.return_value = _make_fake_qs([])
                mock_mou.for_tenant.return_value = _make_fake_qs([])
                mock_si.for_tenant.return_value = _make_fake_qs([])
                with pytest.raises(PermissionDeniedDomainError, match="Unlinked"):
                    authorize_industryops_document_access(
                        DocumentAuthorizationContext(
                            tenant_id=tid,
                            module=DocumentModule.INDUSTRYOPS,
                            caller_membership_id=mid,
                            caller_scope=tenant_scope,
                            write=False,
                            file_record=unlinked,
                            caller_permissions=sp_perms
                            | comp_manage_perms
                            | mou_perms
                            | frozenset({"industryops.internships.manage"}),
                        )
                    )

        # 4. Shared download /documents/{file_id}/download-url/ for linked SOW:
        # enforces .sponsored_projects.manage + project org scope (never Company scope)
        sow_file = _mk_sow_record(
            tenant_id=tid, uploaded_by=mid, resource_type="sponsored_project"
        )
        sp_c1_d1 = _mk_spon(
            tenant_id=tid, campus_id=c1, department_id=d1, company_id=cid
        )
        sp_null = _mk_spon(
            tenant_id=tid, campus_id=None, department_id=None, company_id=cid
        )

        with (
            patch(
                "apps.industryops.services.documents.IndustryDocument.objects"
            ) as mock_idoc,
            patch(
                "apps.industryops.services.documents.MouAgreement.objects"
            ) as mock_mou,
            patch(
                "apps.industryops.services.documents.StudentInternship.objects"
            ) as mock_si,
            patch(
                "apps.industryops.services.access.SponsoredProject.objects"
            ) as mock_sp,
        ):
            mock_mou.for_tenant.return_value = _make_fake_qs([])
            mock_si.for_tenant.return_value = _make_fake_qs([])
            idoc_vals = (
                mock_idoc.for_tenant.return_value.filter.return_value.values_list
            )
            idoc_vals.return_value = [sp_c1_d1.id]

            # Unauthorized roles denied 403
            for bad_perms in (
                comp_view_perms,
                comp_manage_perms,
                mou_perms,
                frozenset({"industryops.outcomes.manage"}),
                frozenset({"industryops.visits.manage"}),
            ):
                mock_sp.for_tenant.return_value = _make_fake_qs([sp_c1_d1])
                with pytest.raises(
                    PermissionDeniedDomainError, match="sponsored_projects.manage"
                ):
                    authorize_industryops_document_access(
                        DocumentAuthorizationContext(
                            tenant_id=tid,
                            module=DocumentModule.INDUSTRYOPS,
                            caller_membership_id=mid,
                            caller_scope=tenant_scope,
                            write=False,
                            file_record=sow_file,
                            caller_permissions=bad_perms,
                        )
                    )

            # OWNED_ONLY / out-of-scope Campus / Dept denied 403; in-scope passes
            mock_sp.for_tenant.return_value = _make_fake_qs([sp_c1_d1])
            with pytest.raises(PermissionDeniedDomainError, match="OWNED_ONLY"):
                authorize_industryops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.INDUSTRYOPS,
                        caller_membership_id=mid,
                        caller_scope=owned_scope,
                        write=False,
                        file_record=sow_file,
                        caller_permissions=sp_perms,
                    )
                )
            campus2_scope = _make_scope(
                scope_level=ScopeLevel.CAMPUS,
                tenant_id=tid,
                membership_id=mid,
                campus_ids=[str(c2)],
            )
            mock_sp.for_tenant.return_value = _make_fake_qs([sp_c1_d1])
            with pytest.raises(
                PermissionDeniedDomainError, match="organizational scope"
            ):
                authorize_industryops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.INDUSTRYOPS,
                        caller_membership_id=mid,
                        caller_scope=campus2_scope,
                        write=False,
                        file_record=sow_file,
                        caller_permissions=sp_perms,
                    )
                )
            mock_sp.for_tenant.return_value = _make_fake_qs([sp_c1_d1])
            authorize_industryops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.INDUSTRYOPS,
                    caller_membership_id=mid,
                    caller_scope=dept1_scope,
                    write=False,
                    file_record=sow_file,
                    caller_permissions=sp_perms,
                )
            )

            # Historical (NULL, NULL) SOW: TENANT allowed, CAMPUS/DEPARTMENT denied 403
            idoc_vals.return_value = [sp_null.id]
            mock_sp.for_tenant.return_value = _make_fake_qs([sp_null])
            with pytest.raises(
                PermissionDeniedDomainError, match="organizational scope"
            ):
                authorize_industryops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.INDUSTRYOPS,
                        caller_membership_id=mid,
                        caller_scope=campus1_scope,
                        write=False,
                        file_record=sow_file,
                        caller_permissions=sp_perms,
                    )
                )
            mock_sp.for_tenant.return_value = _make_fake_qs([sp_null])
            authorize_industryops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.INDUSTRYOPS,
                    caller_membership_id=mid,
                    caller_scope=tenant_scope,
                    write=False,
                    file_record=sow_file,
                    caller_permissions=sp_perms,
                )
            )

        # 5. Company doc endpoints isolate SOW & exclude .sponsored_projects.manage
        assert "sponsored_project_id" not in CompanyDocumentSerializer().fields
        assert not CompanyDocumentAttachSerializer(
            data={
                "file_record_id": str(sow_file.id),
                "sponsored_project_id": str(sp_id),
                "title": "Sneaky SOW",
            }
        ).is_valid()

        for method_req in (
            factory.get(f"/api/v1/industryops/companies/{cid}/documents/"),
            factory.post(
                f"/api/v1/industryops/companies/{cid}/documents/",
                {"file_record_id": str(sow_file.id), "title": "T"},
                format="json",
            ),
        ):
            r_sp_denied = _dispatch_view(
                CompanyDocumentListAttachView,
                method_req,
                tenant_id=tid,
                user_id=uid,
                scope=tenant_scope,
                perms=sp_perms,
                company_id=cid,
            )
            assert r_sp_denied.status_code == 403

        r_sp_dl_denied = _dispatch_view(
            CompanyDocumentDownloadUrlView,
            factory.get(
                f"/api/v1/industryops/companies/{cid}/documents/"
                f"{generate_uuid7()}/download-url/"
            ),
            tenant_id=tid,
            user_id=uid,
            scope=tenant_scope,
            perms=sp_perms,
            company_id=cid,
            document_id=generate_uuid7(),
        )
        assert r_sp_dl_denied.status_code == 403

        # ?sponsored_project_id= rejected 400 on GET /companies/{id}/documents/
        r_bad_q = _dispatch_view(
            CompanyDocumentListAttachView,
            factory.get(
                f"/api/v1/industryops/companies/{cid}/documents/"
                f"?sponsored_project_id={sp_id}"
            ),
            tenant_id=tid,
            user_id=uid,
            scope=tenant_scope,
            perms=comp_manage_perms | sp_perms,
            company_id=cid,
        )
        assert r_bad_q.status_code == 400


def test_m66_stage1_dedicated_sow_endpoints_and_openapi_contract() -> None:
    """Verify dedicated SOW upload/confirm/download routes & OpenAPI YAML."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    sp_id = generate_uuid7()
    c1 = generate_uuid7()
    d1 = generate_uuid7()

    # Route resolution & HTTP method matrix (DELETE/PUT/PATCH -> 405)
    assert (
        getattr(
            resolve(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/upload-url/"
            ).func,
            "view_class",
            None,
        )
        is SponsoredProjectSowUploadUrlView
    )
    assert (
        getattr(
            resolve(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/"
            ).func,
            "view_class",
            None,
        )
        is SponsoredProjectSowConfirmView
    )
    assert (
        getattr(
            resolve(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/download-url/"
            ).func,
            "view_class",
            None,
        )
        is SponsoredProjectSowDownloadUrlView
    )

    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    sp_perms = frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS)
    factory = APIRequestFactory()
    active_sub = SubscriptionAccessState(
        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
    )
    actor = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )
    proj = _mk_spon(tenant_id=tid, campus_id=c1, department_id=d1)
    proj.id = sp_id

    for method_call in (
        factory.delete(
            f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/upload-url/"
        ),
        factory.delete(f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/"),
        factory.delete(
            f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/download-url/"
        ),
    ):
        view_cls = resolve(method_call.path).func.view_class
        r_405 = _dispatch_view(
            view_cls,
            method_call,
            tenant_id=tid,
            user_id=uid,
            scope=tenant_scope,
            perms=sp_perms,
            sponsored_project_id=sp_id,
        )
        assert r_405.status_code == 405

    # Dedicated SOW serializer validates blank title
    assert not SponsoredProjectSowConfirmRequestSerializer(
        data={"file_record_id": str(generate_uuid7()), "title": "   "}
    ).is_valid()
    assert SponsoredProjectSowConfirmRequestSerializer(
        data={"file_record_id": str(generate_uuid7())}
    ).is_valid()

    valid_pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
    sow_file = _mk_sow_record(
        tenant_id=tid,
        uploaded_by=mid,
        resource_type="sponsored_project",
        upload_status=FileUploadStatus.PENDING_UPLOAD,
        scan_status=FileScanStatus.PENDING,
    )
    sow_file.size_bytes = len(valid_pdf)

    s3_mock = MagicMock()
    s3_mock.generate_presigned_url.return_value = "https://s3.labops.test/put"
    s3_mock.head_object.return_value = {
        "ContentLength": len(valid_pdf),
        "ETag": "etag-sow",
        "ContentType": "application/pdf",
    }
    s3_mock.get_object.side_effect = lambda **kw: {
        "Body": io.BytesIO(valid_pdf),
        "ETag": "etag-sow",
    }
    cfg = SimpleNamespace(is_configured=True, bucket_name="bucket-labops")

    with ExitStack() as stack:
        stack.enter_context(patch("apps.core.tenancy.connection", MagicMock()))
        stack.enter_context(patch("apps.core.tenancy.transaction.atomic"))
        stack.enter_context(
            patch("apps.industryops.services.documents.transaction.atomic")
        )
        stack.enter_context(patch("apps.documents.services.transaction.atomic"))
        stack.enter_context(override_settings(MALWARE_SCAN_ENABLED=False))
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch(
                "apps.industryops.services.access.resolve_subscription_state",
                return_value=active_sub,
            )
        )
        stack.enter_context(
            patch(
                "apps.documents.services.resolve_subscription_state",
                return_value=active_sub,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.documents.require_active_membership",
                return_value=actor,
            )
        )
        mock_sp = stack.enter_context(
            patch("apps.industryops.services.access.SponsoredProject.objects")
        )
        stack.enter_context(
            patch("apps.documents.services.get_object_storage_config", return_value=cfg)
        )
        stack.enter_context(
            patch("apps.documents.services.create_s3_client", return_value=s3_mock)
        )
        stack.enter_context(patch("apps.documents.services.assert_entitlement_quota"))
        stack.enter_context(patch("apps.documents.views.enforce_rate_limit"))
        stack.enter_context(patch("apps.industryops.views.enforce_rate_limit"))
        mock_fr = stack.enter_context(
            patch("apps.documents.services.FileRecord.objects")
        )
        mock_audit_log = stack.enter_context(
            patch("apps.industryops.services.documents.AuditLog.objects")
        )
        stack.enter_context(
            patch("apps.documents.services.AuditService.log_tenant_event")
        )
        stack.enter_context(
            patch("apps.industryops.services.documents.AuditService.log_tenant_event")
        )
        mock_idoc = stack.enter_context(
            patch("apps.industryops.services.documents.IndustryDocument.objects")
        )
        mock_mou = stack.enter_context(
            patch("apps.industryops.services.documents.MouAgreement.objects")
        )
        mock_si = stack.enter_context(
            patch("apps.industryops.services.documents.StudentInternship.objects")
        )
        mock_sp.for_tenant.return_value = _make_fake_qs([proj])
        audit_order_mock = (
            mock_audit_log.for_tenant.return_value.filter.return_value.order_by
        )
        audit_order_mock.return_value = []
        mock_mou.for_tenant.return_value = _make_fake_qs([])
        mock_si.for_tenant.return_value = _make_fake_qs([])
        mock_fr.create.return_value = sow_file

        # Non-PDF extension rejected 415 on dedicated upload-url BEFORE S3 presign
        docx_mime = (
            "application/vnd.openxmlformats-officedocument."
            + "wordprocessingml.document"
        )
        r_non_pdf = _dispatch_view(
            SponsoredProjectSowUploadUrlView,
            factory.post(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/upload-url/",
                {
                    "original_filename": "notes.docx",
                    "mime_type": docx_mime,
                    "size_bytes": 512,
                },
                format="json",
            ),
            tenant_id=tid,
            user_id=uid,
            scope=dept_scope,
            perms=sp_perms,
            sponsored_project_id=sp_id,
        )
        assert r_non_pdf.status_code == 415
        mock_fr.create.assert_not_called()

        # Valid SOW upload-url succeeds 201 for in-scope officer
        mock_sp.for_tenant.return_value = _make_fake_qs([proj])
        r_up = _dispatch_view(
            SponsoredProjectSowUploadUrlView,
            factory.post(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/upload-url/",
                {
                    "original_filename": "sow.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": len(valid_pdf),
                },
                format="json",
            ),
            tenant_id=tid,
            user_id=uid,
            scope=dept_scope,
            perms=sp_perms,
            sponsored_project_id=sp_id,
        )
        assert r_up.status_code == 201
        assert "/industryops/sponsored_project/" in r_up.data["s3_key"]

        # Confirm rejects AuditLog target mismatch (initiated for another project)
        other_sp_id = generate_uuid7()
        audit_order_mock.return_value = [
            SimpleNamespace(
                changes={
                    "resource_type": "sponsored_project",
                    "resource_id": str(other_sp_id),
                }
            )
        ]
        mock_sp.for_tenant.return_value = _make_fake_qs([proj])
        r_swap = _dispatch_view(
            SponsoredProjectSowConfirmView,
            factory.post(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/",
                {"file_record_id": str(sow_file.id)},
                format="json",
            ),
            tenant_id=tid,
            user_id=uid,
            scope=dept_scope,
            perms=sp_perms,
            sponsored_project_id=sp_id,
        )
        assert r_swap.status_code == 403

        # Malformed PDF on confirm quarantines record and returns 415 without attach
        bad_pdf_rec = _mk_sow_record(
            tenant_id=tid,
            uploaded_by=mid,
            upload_status=FileUploadStatus.PENDING_UPLOAD,
            scan_status=FileScanStatus.PENDING,
        )
        bad_pdf_rec.size_bytes = 24
        s3_bad = MagicMock()
        s3_bad.head_object.return_value = {
            "ContentLength": 24,
            "ETag": "etag-bad",
            "ContentType": "application/pdf",
        }
        s3_bad.get_object.return_value = {
            "Body": io.BytesIO(b"MZ_NOT_REALLY_A_PDF_DATA"),
            "ETag": "etag-bad",
        }
        audit_order_mock.return_value = []
        mock_fr.filter.return_value.first.return_value = bad_pdf_rec
        with (
            patch("apps.documents.services.create_s3_client", return_value=s3_bad),
            patch.object(bad_pdf_rec, "save"),
        ):
            mock_sp.for_tenant.return_value = _make_fake_qs([proj])
            r_bad_confirm = _dispatch_view(
                SponsoredProjectSowConfirmView,
                factory.post(
                    f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/",
                    {"file_record_id": str(bad_pdf_rec.id)},
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=dept_scope,
                perms=sp_perms,
                sponsored_project_id=sp_id,
            )
        assert r_bad_confirm.status_code == 415
        assert bad_pdf_rec.upload_status == FileUploadStatus.QUARANTINED
        assert bad_pdf_rec.scan_status == FileScanStatus.INFECTED

        # Valid complete PDF confirm + attach (company_id=None)
        mock_fr.filter.return_value.first.return_value = sow_file
        select_fr = mock_fr.select_for_update.return_value
        select_fr.filter.return_value.first.return_value = sow_file
        mock_fr.for_tenant.return_value = _make_fake_qs([sow_file])
        saved_docs: list[IndustryDocument] = []

        def _capture_save(self_doc: IndustryDocument, *a: Any, **kw: Any) -> None:
            saved_docs.append(self_doc)

        mock_idoc.for_tenant.side_effect = lambda *_a, **_k: _make_fake_qs([])
        mock_sp.for_tenant.side_effect = lambda *_a, **_k: _make_fake_qs([proj])
        with (
            patch.object(sow_file, "save"),
            patch.object(IndustryDocument, "save", _capture_save),
        ):
            r_conf_ok = _dispatch_view(
                SponsoredProjectSowConfirmView,
                factory.post(
                    f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/",
                    {"file_record_id": str(sow_file.id), "title": "Executed SOW 2026"},
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=dept_scope,
                perms=sp_perms,
                sponsored_project_id=sp_id,
            )
        assert r_conf_ok.status_code == 200
        assert sow_file.upload_status == FileUploadStatus.AVAILABLE
        assert len(saved_docs) == 1
        assert saved_docs[0].company_id is None
        assert saved_docs[0].mou_id is None
        assert saved_docs[0].sponsored_project_id == proj.id
        assert "sponsorship_amount_paise" not in r_conf_ok.data

        # Dedicated SOW download-url returns signed URL with TTL in [60, 300]
        mock_idoc.for_tenant.side_effect = None
        sow_dl_qs = _make_fake_qs(
            [
                IndustryDocument(
                    id=generate_uuid7(),
                    tenant_id=tid,
                    company_id=None,
                    mou_id=None,
                    sponsored_project_id=proj.id,
                    file_record_id=sow_file.id,
                    title="Executed SOW 2026",
                    created_at=timezone.now(),
                )
            ]
        )
        sow_dl_qs.filter.return_value.values_list.side_effect = lambda *fields, **kw: (
            [proj.id] if "sponsored_project_id" in fields else []
        )
        mock_idoc.for_tenant.return_value = sow_dl_qs
        mock_fr.filter.return_value = _make_fake_qs([sow_file])
        with patch(
            "apps.documents.services._require_configured_s3",
            return_value=(
                MagicMock(
                    generate_presigned_url=lambda *a, **kw: "https://s3.labops.test/dl"
                ),
                "bucket-labops",
            ),
        ):
            r_dl_ok = _dispatch_view(
                SponsoredProjectSowDownloadUrlView,
                factory.get(
                    f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/download-url/?expires_in=120"
                ),
                tenant_id=tid,
                user_id=uid,
                scope=dept_scope,
                perms=sp_perms,
                sponsored_project_id=sp_id,
            )
        assert r_dl_ok.status_code == 200
        assert r_dl_ok.data["download_url"] == "https://s3.labops.test/dl"
        assert r_dl_ok.data["expires_in"] == 120
        assert "sponsorship_amount_paise" not in r_dl_ok.data

    # Committed OpenAPI schema sync verification
    spec = yaml.safe_load(
        (Path(settings.BASE_DIR) / "schema" / "openapi-v1.yaml").read_text(
            encoding="utf-8"
        )
    )
    paths = spec["paths"]
    for sow_path in (
        "/api/v1/industryops/sponsored-projects/{sponsored_project_id}/sow/upload-url/",
        "/api/v1/industryops/sponsored-projects/{sponsored_project_id}/sow/confirm/",
        "/api/v1/industryops/sponsored-projects/{sponsored_project_id}/sow/download-url/",
    ):
        assert sow_path in paths
        assert "delete" not in paths[sow_path]
    comp_doc_get_params = [
        p["name"]
        for p in paths["/api/v1/industryops/companies/{company_id}/documents/"][
            "get"
        ].get("parameters", [])
    ]
    assert "sponsored_project_id" not in comp_doc_get_params
    comp_doc_props = spec["components"]["schemas"]["CompanyDocument"]["properties"]
    assert "sponsored_project_id" not in comp_doc_props
    attach_props = spec["components"]["schemas"]["CompanyDocumentAttachRequest"][
        "properties"
    ]
    assert "sponsored_project_id" not in attach_props


class _FakeIndustryDocQS:
    """In-memory QuerySet semantics for offline IndustryDocument checks."""

    def __init__(self, rows: list[IndustryDocument]) -> None:
        self._rows = list(rows)

    def _matches(self, row: IndustryDocument, key: str, val: Any) -> bool:
        if key.endswith("__isnull"):
            field = key[:-8]
            return (getattr(row, field) is None) is bool(val)
        if key.endswith("__in"):
            field = key[:-4]
            return getattr(row, field) in val
        return bool(getattr(row, key) == val)

    def filter(self, **kwargs: Any) -> _FakeIndustryDocQS:
        matched = [
            row
            for row in self._rows
            if all(self._matches(row, k, v) for k, v in kwargs.items())
        ]
        return _FakeIndustryDocQS(matched)

    def exclude(self, **kwargs: Any) -> _FakeIndustryDocQS:
        kept = [
            row
            for row in self._rows
            if not all(self._matches(row, k, v) for k, v in kwargs.items())
        ]
        return _FakeIndustryDocQS(kept)

    def order_by(self, *_args: Any) -> _FakeIndustryDocQS:
        return self

    def select_for_update(self) -> _FakeIndustryDocQS:
        return self

    def values_list(self, field: str, flat: bool = False) -> list[Any]:
        del flat
        return [getattr(row, field) for row in self._rows]

    def first(self) -> IndustryDocument | None:
        return self._rows[0] if self._rows else None

    def exists(self) -> bool:
        return bool(self._rows)

    def count(self) -> int:
        return len(self._rows)

    def __iter__(self) -> Any:
        return iter(self._rows)


def test_m66_stage1_sow_av_pending_confirm_scan_retry_and_quarantine_unit() -> None:
    """Verify AUD-M66S1-01 AV-enabled Safe Pending-Association SOW lifecycle offline."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    sp_id = generate_uuid7()
    c1 = generate_uuid7()
    d1 = generate_uuid7()
    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    sp_perms = frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS)
    factory = APIRequestFactory()
    active_sub = SubscriptionAccessState(
        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
    )
    actor = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )
    proj = _mk_spon(tenant_id=tid, campus_id=c1, department_id=d1)
    proj.id = sp_id

    valid_pdf = b"%PDF-1.4\n1 0 obj\n<< /Title (SOW AV) >>\nendobj\n%%EOF\n"
    truncated_pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"

    sow_file = _mk_sow_record(
        tenant_id=tid,
        uploaded_by=mid,
        resource_type="sponsored_project",
        upload_status=FileUploadStatus.PENDING_UPLOAD,
        scan_status=FileScanStatus.PENDING,
    )
    sow_file.size_bytes = len(valid_pdf)

    s3_ok = MagicMock()
    s3_ok.generate_presigned_url.return_value = "https://s3.labops.test/dl"
    s3_ok.head_object.return_value = {
        "ContentLength": len(valid_pdf),
        "ETag": "etag-av-1",
        "ContentType": "application/pdf",
    }
    s3_ok.get_object.side_effect = lambda **kw: {
        "Body": io.BytesIO(valid_pdf),
        "ETag": "etag-av-1",
    }
    cfg = SimpleNamespace(is_configured=True, bucket_name="bucket-labops")

    saved_docs: list[IndustryDocument] = []

    def _capture_save(self_doc: IndustryDocument, *a: Any, **kw: Any) -> None:
        saved_docs.append(self_doc)

    with ExitStack() as stack:
        stack.enter_context(patch("apps.core.tenancy.connection", MagicMock()))
        stack.enter_context(patch("apps.core.tenancy.transaction.atomic"))
        stack.enter_context(
            patch("apps.industryops.services.documents.transaction.atomic")
        )
        stack.enter_context(patch("apps.documents.services.transaction.atomic"))
        stack.enter_context(patch("apps.documents.tasks.transaction.atomic"))
        stack.enter_context(
            patch(
                "apps.documents.services.transaction.on_commit",
                side_effect=lambda fn: fn(),
            )
        )
        stack.enter_context(
            patch(
                "apps.documents.tasks.transaction.on_commit",
                side_effect=lambda fn: fn(),
            )
        )
        stack.enter_context(override_settings(MALWARE_SCAN_ENABLED=True))
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch(
                "apps.documents.services._MODULE_DOCUMENT_AUTHORIZERS",
                {DocumentModule.INDUSTRYOPS: authorize_industryops_document_access},
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.access.resolve_subscription_state",
                return_value=active_sub,
            )
        )
        stack.enter_context(
            patch(
                "apps.documents.services.resolve_subscription_state",
                return_value=active_sub,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.documents.require_active_membership",
                return_value=actor,
            )
        )
        mock_sp = stack.enter_context(
            patch("apps.industryops.services.access.SponsoredProject.objects")
        )
        stack.enter_context(
            patch("apps.documents.services.get_object_storage_config", return_value=cfg)
        )
        stack.enter_context(
            patch("apps.documents.services.create_s3_client", return_value=s3_ok)
        )
        stack.enter_context(
            patch("apps.documents.tasks.get_object_storage_config", return_value=cfg)
        )
        stack.enter_context(
            patch("apps.documents.tasks.create_s3_client", return_value=s3_ok)
        )
        mock_enqueue = stack.enter_context(
            patch("apps.documents.services._enqueue_av_scan")
        )
        mock_delete_s3 = stack.enter_context(
            patch("apps.documents.tasks._delete_s3_object_safely")
        )
        stack.enter_context(patch("apps.documents.services.assert_entitlement_quota"))
        stack.enter_context(patch("apps.documents.views.enforce_rate_limit"))
        stack.enter_context(patch("apps.industryops.views.enforce_rate_limit"))
        mock_fr = stack.enter_context(
            patch("apps.documents.services.FileRecord.objects")
        )
        mock_audit_log = stack.enter_context(
            patch("apps.industryops.services.documents.AuditLog.objects")
        )
        stack.enter_context(
            patch("apps.documents.services.AuditService.log_tenant_event")
        )
        stack.enter_context(
            patch("apps.industryops.services.documents.AuditService.log_tenant_event")
        )
        stack.enter_context(patch("apps.documents.tasks.AuditService.log_tenant_event"))
        mock_idoc = stack.enter_context(
            patch("apps.industryops.services.documents.IndustryDocument.objects")
        )
        mock_mou = stack.enter_context(
            patch("apps.industryops.services.documents.MouAgreement.objects")
        )
        mock_si = stack.enter_context(
            patch("apps.industryops.services.documents.StudentInternship.objects")
        )

        mock_sp.for_tenant.side_effect = lambda *_a, **_k: _make_fake_qs([proj])
        audit_filter = mock_audit_log.for_tenant.return_value.filter.return_value
        audit_filter.order_by.return_value = []
        mock_mou.for_tenant.return_value = _make_fake_qs([])
        mock_si.for_tenant.return_value = _make_fake_qs([])
        mock_idoc.for_tenant.side_effect = lambda *_a, **_k: _FakeIndustryDocQS(
            saved_docs
        )
        mock_fr.filter.return_value.first.return_value = sow_file
        fr_locked = mock_fr.select_for_update.return_value.filter.return_value
        fr_locked.first.return_value = sow_file
        mock_fr.for_tenant.return_value = _make_fake_qs([sow_file])

        with (
            patch.object(sow_file, "save"),
            patch.object(IndustryDocument, "save", _capture_save),
        ):
            r_conf = _dispatch_view(
                SponsoredProjectSowConfirmView,
                factory.post(
                    f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/",
                    {"file_record_id": str(sow_file.id), "title": "AV SOW"},
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=dept_scope,
                perms=sp_perms,
                sponsored_project_id=sp_id,
            )
            assert r_conf.status_code == 200
            assert r_conf.data["upload_status"] == FileUploadStatus.PENDING_UPLOAD
            assert r_conf.data["scan_status"] == FileScanStatus.PENDING
            assert sow_file.sha256_checksum != ""
            mock_enqueue.assert_called_once_with(tid, sow_file.id)
            assert len(saved_docs) == 1
            assert saved_docs[0].sponsored_project_id == sp_id

            # Pending download fails closed 409 on both dedicated and shared routes
            r_dl_pending = _dispatch_view(
                SponsoredProjectSowDownloadUrlView,
                factory.get(
                    f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/download-url/"
                ),
                tenant_id=tid,
                user_id=uid,
                scope=dept_scope,
                perms=sp_perms,
                sponsored_project_id=sp_id,
            )
            assert r_dl_pending.status_code == 409

            r_dl_shared_pending = _dispatch_view(
                DocumentDownloadUrlView,
                factory.get(f"/api/v1/documents/{sow_file.id}/download-url/"),
                tenant_id=tid,
                user_id=uid,
                scope=dept_scope,
                perms=sp_perms,
                file_id=str(sow_file.id),
            )
            assert r_dl_shared_pending.status_code == 409

            # Repeated confirm while still PENDING_UPLOAD is idempotent (no duplicate)
            r_conf_dup = _dispatch_view(
                SponsoredProjectSowConfirmView,
                factory.post(
                    f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/",
                    {"file_record_id": str(sow_file.id), "title": "AV SOW"},
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=dept_scope,
                perms=sp_perms,
                sponsored_project_id=sp_id,
            )
            assert r_conf_dup.status_code == 200
            assert len(saved_docs) == 1

            # AV task clean promotion -> AVAILABLE + CLEAN -> downloads succeed
            with patch(
                "apps.documents.tasks.scan_stream_with_clamav",
                return_value=(True, "ok"),
            ):
                assert scan_uploaded_document(str(tid), str(sow_file.id)) == "CLEAN"
                assert sow_file.upload_status == FileUploadStatus.AVAILABLE
                assert sow_file.scan_status == FileScanStatus.CLEAN
                assert scan_uploaded_document(str(tid), str(sow_file.id)) == "NOOP"

            r_conf_after = _dispatch_view(
                SponsoredProjectSowConfirmView,
                factory.post(
                    f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/",
                    {"file_record_id": str(sow_file.id)},
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=dept_scope,
                perms=sp_perms,
                sponsored_project_id=sp_id,
            )
            assert r_conf_after.status_code == 200
            assert len(saved_docs) == 1

            r_dl_clean = _dispatch_view(
                SponsoredProjectSowDownloadUrlView,
                factory.get(
                    f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/download-url/"
                ),
                tenant_id=tid,
                user_id=uid,
                scope=dept_scope,
                perms=sp_perms,
                sponsored_project_id=sp_id,
            )
            assert r_dl_clean.status_code == 200
            r_dl_shared_clean = _dispatch_view(
                DocumentDownloadUrlView,
                factory.get(f"/api/v1/documents/{sow_file.id}/download-url/"),
                tenant_id=tid,
                user_id=uid,
                scope=dept_scope,
                perms=sp_perms,
                file_id=str(sow_file.id),
            )
            assert r_dl_shared_clean.status_code == 200

            # Infected AV scan quarantines, deletes S3, blocks download & reconfirm
            sow_file.upload_status = FileUploadStatus.PENDING_UPLOAD
            sow_file.scan_status = FileScanStatus.PENDING
            with patch(
                "apps.documents.tasks.scan_stream_with_clamav",
                return_value=(False, "stream: Eicar-Test-Signature FOUND"),
            ):
                assert (
                    scan_uploaded_document(str(tid), str(sow_file.id)) == "QUARANTINED"
                )
            assert sow_file.upload_status == FileUploadStatus.QUARANTINED
            assert sow_file.scan_status == FileScanStatus.INFECTED
            mock_delete_s3.assert_called_once_with(sow_file.s3_key)

            r_dl_inf = _dispatch_view(
                SponsoredProjectSowDownloadUrlView,
                factory.get(
                    f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/download-url/"
                ),
                tenant_id=tid,
                user_id=uid,
                scope=dept_scope,
                perms=sp_perms,
                sponsored_project_id=sp_id,
            )
            assert r_dl_inf.status_code == 403
            r_reconf_inf = _dispatch_view(
                SponsoredProjectSowConfirmView,
                factory.post(
                    f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/",
                    {"file_record_id": str(sow_file.id)},
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=dept_scope,
                perms=sp_perms,
                sponsored_project_id=sp_id,
            )
            assert r_reconf_inf.status_code == 409

        # Truncated-EOF PDF fails at /sow/confirm/ (415, quarantined, 0 links)
        trunc_file = _mk_sow_record(
            tenant_id=tid,
            uploaded_by=mid,
            resource_type="sponsored_project",
            upload_status=FileUploadStatus.PENDING_UPLOAD,
            scan_status=FileScanStatus.PENDING,
        )
        trunc_file.size_bytes = len(truncated_pdf)
        s3_trunc = MagicMock()
        s3_trunc.head_object.return_value = {
            "ContentLength": len(truncated_pdf),
            "ETag": "etag-trunc",
            "ContentType": "application/pdf",
        }
        s3_trunc.get_object.side_effect = lambda **kw: {
            "Body": io.BytesIO(truncated_pdf),
            "ETag": "etag-trunc",
        }
        trunc_saved: list[IndustryDocument] = []
        mock_idoc.for_tenant.side_effect = lambda *_a, **_k: _FakeIndustryDocQS(
            trunc_saved
        )
        mock_fr.filter.return_value.first.return_value = trunc_file
        mock_fr.for_tenant.return_value = _make_fake_qs([trunc_file])
        with (
            patch("apps.documents.services.create_s3_client", return_value=s3_trunc),
            patch.object(trunc_file, "save"),
            patch.object(
                IndustryDocument,
                "save",
                lambda self_d, *a, **k: trunc_saved.append(self_d),
            ),
        ):
            r_trunc = _dispatch_view(
                SponsoredProjectSowConfirmView,
                factory.post(
                    f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/",
                    {"file_record_id": str(trunc_file.id)},
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=dept_scope,
                perms=sp_perms,
                sponsored_project_id=sp_id,
            )
        assert r_trunc.status_code == 415
        assert trunc_file.upload_status == FileUploadStatus.QUARANTINED
        assert trunc_file.scan_status == FileScanStatus.INFECTED
        assert len(trunc_saved) == 0


def test_m66_stage1_shared_download_legacy_mixed_target_matrix_unit() -> None:
    """Verify AUD-M66S1-02 all 9 shared download authorization scenarios offline."""
    tid = generate_uuid7()
    other_tid = generate_uuid7()
    mid = generate_uuid7()
    c1 = generate_uuid7()
    d1 = generate_uuid7()
    c2 = generate_uuid7()
    d2 = generate_uuid7()
    comp_id = generate_uuid7()

    dept1_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    dept2_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c2)],
        department_ids=[str(d2)],
    )
    owned_scope = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    mou_perms = frozenset({"industryops.mous.manage"})
    sp_perms = frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS)
    dual_perms = mou_perms | sp_perms
    intern_perms = frozenset({"industryops.internships.manage"})

    mou_d1 = MouAgreement(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        campus_id=c1,
        department_id=d1,
        reference_number="MOU-D1",
        title="Dept 1 MoU",
        start_date=date(2026, 1, 1),
        created_by_membership_id=mid,
    )
    mou_d2 = MouAgreement(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        campus_id=c2,
        department_id=d2,
        reference_number="MOU-D2",
        title="Dept 2 MoU",
        start_date=date(2026, 1, 1),
        created_by_membership_id=mid,
    )
    sp_d1 = _mk_spon(tenant_id=tid, campus_id=c1, department_id=d1, company_id=comp_id)
    sp_d2 = _mk_spon(tenant_id=tid, campus_id=c2, department_id=d2, company_id=comp_id)

    mou_file = _mk_sow_record(tenant_id=tid, uploaded_by=mid, resource_type="mou")
    sp_file = _mk_sow_record(
        tenant_id=tid, uploaded_by=mid, resource_type="sponsored_project"
    )
    mixed_file = _mk_sow_record(tenant_id=tid, uploaded_by=mid, resource_type="mou")
    mixed_wrong_mou_file = _mk_sow_record(
        tenant_id=tid, uploaded_by=mid, resource_type="mou"
    )
    cert_file = _mk_sow_record(
        tenant_id=tid,
        uploaded_by=mid,
        resource_type="student_internship",
    )
    stu_id = generate_uuid7()
    cert_internship = StudentInternship(
        id=generate_uuid7(),
        tenant_id=tid,
        student_profile_id=stu_id,
        company_id=comp_id,
        role_title="Research Intern",
        start_date=date(2026, 5, 1),
        certificate_file_id=cert_file.id,
    )

    records_by_id = {
        mou_file.id: mou_file,
        sp_file.id: sp_file,
        mixed_file.id: mixed_file,
        mixed_wrong_mou_file.id: mixed_wrong_mou_file,
        cert_file.id: cert_file,
    }
    sp_by_id = {sp_d1.id: sp_d1, sp_d2.id: sp_d2}

    idoc_mou_only = IndustryDocument(
        id=generate_uuid7(),
        tenant_id=tid,
        mou_id=mou_d1.id,
        file_record_id=mou_file.id,
        title="MoU Only",
    )
    idoc_sp_only = IndustryDocument(
        id=generate_uuid7(),
        tenant_id=tid,
        sponsored_project_id=sp_d1.id,
        file_record_id=sp_file.id,
        title="SP Only",
    )
    idoc_mixed = IndustryDocument(
        id=generate_uuid7(),
        tenant_id=tid,
        mou_id=mou_d1.id,
        sponsored_project_id=sp_d1.id,
        file_record_id=mixed_file.id,
        title="Legacy Mixed D1",
    )
    idoc_mixed_wrong_mou = IndustryDocument(
        id=generate_uuid7(),
        tenant_id=tid,
        mou_id=mou_d2.id,
        sponsored_project_id=sp_d1.id,
        file_record_id=mixed_wrong_mou_file.id,
        title="Legacy Mixed Cross-Scope",
    )
    idoc_rows_by_file = {
        mou_file.id: [idoc_mou_only],
        sp_file.id: [idoc_sp_only],
        mixed_file.id: [idoc_mixed],
        mixed_wrong_mou_file.id: [idoc_mixed_wrong_mou],
        cert_file.id: [],
    }
    mou_rows_by_file = {
        mou_file.id: [mou_d1],
        sp_file.id: [],
        mixed_file.id: [mou_d1],
        mixed_wrong_mou_file.id: [mou_d2],
        cert_file.id: [],
    }
    active_file_id: dict[str, uuid.UUID] = {"current": mou_file.id}
    s3_dl = MagicMock()
    s3_dl.generate_presigned_url.return_value = "https://s3.labops.test/shared-dl"

    def _run_dl(
        target_rec: FileRecord,
        *,
        perms: frozenset[str],
        scope: ScopeResolver,
        tenant: uuid.UUID = tid,
    ) -> Any:
        active_file_id["current"] = target_rec.id
        return create_download_url(
            tenant_id=tenant,
            file_record_id=target_rec.id,
            caller_permissions=perms,
            caller_scope=scope,
            caller_membership_id=mid,
        )

    with ExitStack() as stack:
        stack.enter_context(patch("apps.core.tenancy.connection", MagicMock()))
        stack.enter_context(patch("apps.core.tenancy.transaction.atomic"))
        stack.enter_context(
            patch(
                "apps.documents.services._MODULE_DOCUMENT_AUTHORIZERS",
                {DocumentModule.INDUSTRYOPS: authorize_industryops_document_access},
            )
        )
        stack.enter_context(
            patch(
                "apps.documents.services._require_configured_s3",
                return_value=(s3_dl, "bucket-labops"),
            )
        )
        mock_fr = stack.enter_context(
            patch("apps.documents.services.FileRecord.objects")
        )
        mock_idoc = stack.enter_context(
            patch("apps.industryops.services.documents.IndustryDocument.objects")
        )
        mock_mou = stack.enter_context(
            patch("apps.industryops.services.documents.MouAgreement.objects")
        )
        mock_si = stack.enter_context(
            patch("apps.industryops.services.documents.StudentInternship.objects")
        )
        mock_sp = stack.enter_context(
            patch("apps.industryops.services.access.SponsoredProject.objects")
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.access."
                "map_student_profiles_scope_info_for_industryops",
                return_value={stu_id: (c1, d1)},
            )
        )

        mock_fr.filter.side_effect = lambda **kw: _make_fake_qs(
            [records_by_id[kw["id"]]]
            if kw.get("id") in records_by_id
            and kw.get("tenant_id") == records_by_id[kw["id"]].tenant_id
            else []
        )
        mock_idoc.for_tenant.side_effect = lambda *_a, **_k: _FakeIndustryDocQS(
            idoc_rows_by_file[active_file_id["current"]]
        )
        mock_mou.for_tenant.side_effect = lambda *_a, **_k: _make_fake_qs(
            mou_rows_by_file[active_file_id["current"]]
        )
        mock_si.for_tenant.side_effect = lambda *_a, **_k: _make_fake_qs(
            [cert_internship] if active_file_id["current"] == cert_file.id else []
        )

        def _sp_filter(**kw: Any) -> Any:
            target = sp_by_id.get(kw.get("id"))
            return _make_fake_qs([target] if target else [])

        sp_for_t = mock_sp.for_tenant.return_value
        sp_for_t.filter.side_effect = _sp_filter
        sp_for_t.select_for_update.return_value.filter.side_effect = _sp_filter

        # 1-7 & 9 under active tenant_context(tid)
        with tenant_context(tid):
            # 1. MoU-only remains intact for in-scope .mous.manage
            assert (
                _run_dl(mou_file, perms=mou_perms, scope=dept1_scope).download_url
                == "https://s3.labops.test/shared-dl"
            )
            # 2. SponsoredProject-only allows in-scope, blocks wrong scope
            assert (
                _run_dl(sp_file, perms=sp_perms, scope=dept1_scope).download_url
                == "https://s3.labops.test/shared-dl"
            )
            with pytest.raises(PermissionDeniedDomainError):
                _run_dl(sp_file, perms=sp_perms, scope=dept2_scope)
            # 3 & 4. Legacy mixed fails for .mous.manage-only or .sp.manage-only
            with pytest.raises(PermissionDeniedDomainError):
                _run_dl(mixed_file, perms=mou_perms, scope=dept1_scope)
            with pytest.raises(PermissionDeniedDomainError):
                _run_dl(mixed_file, perms=sp_perms, scope=dept1_scope)
            # 5. Legacy mixed fails for OWNED_ONLY even with dual permissions
            with pytest.raises(PermissionDeniedDomainError):
                _run_dl(mixed_file, perms=dual_perms, scope=owned_scope)
            # 6. Legacy mixed fails for right perms on wrong SOW or wrong MoU scope
            with pytest.raises(PermissionDeniedDomainError):
                _run_dl(mixed_file, perms=dual_perms, scope=dept2_scope)
            with pytest.raises(PermissionDeniedDomainError):
                _run_dl(mixed_wrong_mou_file, perms=dual_perms, scope=dept1_scope)
            # 7. Legacy mixed succeeds only when BOTH perms and BOTH scopes match
            assert (
                _run_dl(mixed_file, perms=dual_perms, scope=dept1_scope).download_url
                == "https://s3.labops.test/shared-dl"
            )
            # 9. Internship certificate download remains intact
            assert (
                _run_dl(cert_file, perms=intern_perms, scope=dept1_scope).download_url
                == "https://s3.labops.test/shared-dl"
            )
            with pytest.raises(PermissionDeniedDomainError):
                _run_dl(cert_file, perms=mou_perms, scope=dept1_scope)
            with pytest.raises(PermissionDeniedDomainError):
                _run_dl(cert_file, perms=intern_perms, scope=dept2_scope)

        # 8. Cross-tenant lookup fails closed (ResourceNotFoundDomainError / HTTP 404)
        with pytest.raises(ResourceNotFoundDomainError), tenant_context(other_tid):
            _run_dl(
                mixed_file,
                perms=dual_perms,
                scope=_make_scope(
                    scope_level=ScopeLevel.TENANT,
                    tenant_id=other_tid,
                    membership_id=generate_uuid7(),
                ),
                tenant=other_tid,
            )
