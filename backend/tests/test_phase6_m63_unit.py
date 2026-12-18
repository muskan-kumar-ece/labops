"""Offline unit, service, serializer, D-02, D-07, Beat sweep & API tests for M6.3."""

from __future__ import annotations

import io
import json
import uuid
from contextlib import ExitStack
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.test import override_settings
from django.urls import resolve
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from apps.accounts.models import UserStatus
from apps.audit.models import AppendOnlyViolationError
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    UnsupportedFileTypeError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.quotas import SubscriptionAccessState
from apps.core.tenancy import tenant_context
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.documents.services import (
    confirm_uploaded_document,
    create_download_url,
    create_presigned_upload,
)
from apps.documents.validators import (
    inspect_stream_and_checksum,
    verify_magic_bytes,
)
from apps.industryops.enums import CompanyStatus, MouRenewalStatus, MouStatus
from apps.industryops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.industryops.models import (
    Company,
    IndustryDocument,
    MouAgreement,
    MouStatusHistory,
)
from apps.industryops.selectors import (
    enrich_mou_status_history,
    enrich_mous,
    list_expiring_mous_queryset,
    list_mou_status_history_queryset,
    list_mous_queryset,
)
from apps.industryops.serializers import (
    MouCreateSerializer,
    MouRenewSerializer,
    MouSignedDocumentUploadUrlRequestSerializer,
)
from apps.industryops.services import (
    MOU_DOCUMENT_MANAGE_PERMISSIONS,
    MOU_VIEW_PERMISSIONS,
    MOU_WRITE_PERMISSIONS,
    assert_mou_in_scope,
    assert_pdf_only_upload_metadata,
    authorize_industryops_document_access,
    create_company_document_download_url,
    create_mou,
    create_mou_signed_document_download_url,
    create_mou_signed_document_upload_url,
    filter_mous_by_scope,
    mou_allowed_in_scope,
    mou_expiry_idempotency_key,
    renew_mou,
    resolve_and_validate_mou_hierarchy,
    resolve_mou_expiry_recipients,
    resolve_tenant_local_today,
    run_daily_mou_expiry_sweep,
    update_mou,
    validate_signed_mou_pdf_for_linking,
)
from apps.industryops.services.mous import (
    _sweep_tenant_mou_expiry,
    _threshold_for_days_left,
)
from apps.industryops.tasks import run_daily_mou_expiry_sweep_task
from apps.industryops.views import (
    MouDetailView,
    MouExpiringListView,
    MouListCreateView,
    MouRenewView,
    MouSignedDocumentDownloadUrlView,
    MouSignedDocumentUploadUrlView,
    MouStatusHistoryListView,
)
from apps.notifications.models import NotificationCategory
from apps.notifications.services import _format_event_copy, categorize_event_type
from apps.organizations.models import MembershipStatus, ScopeLevel
from apps.outbox.models import OutboxEvent
from apps.permissions.catalog import PROPOSED_PERMISSIONS_GOV_015
from apps.permissions.evaluator import EvaluatedRBAC, ScopeResolver
from apps.subscriptions.models import SubscriptionStatus

pytestmark = pytest.mark.unit


def _make_scope(
    *,
    scope_level: str,
    tenant_id: uuid.UUID | None = None,
    membership_id: uuid.UUID | None = None,
    campus_ids: list[str] | None = None,
    department_ids: list[str] | None = None,
) -> ScopeResolver:
    mid = membership_id or generate_uuid7()
    tid = tenant_id or generate_uuid7()
    cids = (
        campus_ids
        if campus_ids is not None
        else ([str(generate_uuid7())] if scope_level != ScopeLevel.TENANT else [])
    )
    dids = (
        department_ids
        if department_ids is not None
        else ([str(generate_uuid7())] if scope_level == ScopeLevel.DEPARTMENT else [])
    )
    membership = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        scope_level=scope_level,
        scoped_campus_ids=cids,
        scoped_department_ids=dids,
        primary_campus_id=uuid.UUID(cids[0]) if cids else None,
        primary_department_id=uuid.UUID(dids[0]) if dids else None,
        user=SimpleNamespace(full_name="Test Officer", status=UserStatus.ACTIVE),
        employee_code="EMP-M63",
    )
    return ScopeResolver(membership)  # type: ignore[arg-type]


def _mock_tenant_ctx(
    tenant_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None = None,
    membership_id: uuid.UUID | None = None,
    scope: ScopeResolver | None = None,
    permissions: frozenset[str] | None = None,
    write_restricted: bool = False,
) -> ExitStack:
    sub_state = SubscriptionAccessState(
        status=SubscriptionStatus.EXPIRED_RESTRICTED
        if write_restricted
        else SubscriptionStatus.ACTIVE,
        is_write_restricted=write_restricted,
    )
    perms = (
        permissions
        if permissions is not None
        else frozenset(
            {
                "industryops.companies.view",
                "industryops.companies.manage",
                "industryops.mous.manage",
            }
        )
    )
    mock_conn = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    stack = ExitStack()
    stack.enter_context(patch("apps.core.tenancy.connection", mock_conn))
    stack.enter_context(patch("apps.core.tenancy.transaction.atomic"))
    stack.enter_context(patch("apps.industryops.services.mous.transaction.atomic"))
    stack.enter_context(patch("apps.industryops.services.documents.transaction.atomic"))
    stack.enter_context(patch("apps.documents.services.transaction.atomic"))
    stack.enter_context(tenant_context(tenant_id))
    stack.enter_context(
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=EvaluatedRBAC(
                roles=("industry_relations_officer",),
                permissions=perms,
                requires_mfa=False,
            ),
        )
    )
    stack.enter_context(
        patch(
            "apps.permissions.org_views.resolve_subscription_state",
            return_value=sub_state,
        )
    )
    stack.enter_context(
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=sub_state,
        )
    )
    stack.enter_context(
        patch(
            "apps.industryops.services.access.resolve_subscription_state",
            return_value=sub_state,
        )
    )
    if scope is not None and user_id is not None and membership_id is not None:
        pass
    return stack


def _fake_qs(rows: list[Any]) -> MagicMock:
    qs = MagicMock()
    qs.filter.return_value = qs
    qs.exclude.return_value = qs
    qs.annotate.return_value = qs
    qs.order_by.return_value = qs
    qs.select_related.return_value = qs
    qs.select_for_update.return_value = qs
    qs.only.return_value = qs
    qs.values.return_value = qs
    qs.values_list.return_value = qs
    qs.__iter__.side_effect = lambda: iter(rows)
    qs.__len__.return_value = len(rows)
    qs.__getitem__.side_effect = rows.__getitem__
    qs.first.return_value = rows[0] if rows else None
    qs.exists.return_value = bool(rows)
    qs.count.return_value = len(rows)
    return qs


def _bind_req(
    req: Any,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    scope: ScopeResolver,
    permissions: frozenset[str],
) -> Any:
    bind_verified_request_context(
        req,
        tenant_id=tenant_id,
        user=SimpleNamespace(
            id=user_id,
            is_authenticated=True,
            is_platform_admin=False,
            status=UserStatus.ACTIVE,
        ),
        membership=scope.membership,
    )
    req.labops_scope = scope
    req.labops_rbac = EvaluatedRBAC(
        roles=("industry_relations_officer",),
        permissions=permissions,
        requires_mfa=False,
    )
    return req


def _mk_mou(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    predecessor_mou_id: uuid.UUID | None = None,
    reference_number: str = "MOU-2026-001",
    title: str = "Joint Research Agreement",
    start_date: date = date(2026, 1, 1),
    end_date: date | None = date(2026, 12, 31),
    status: str = MouStatus.DRAFT,
    renewal_status: str = MouRenewalStatus.NOT_STARTED,
    signed_document_id: uuid.UUID | None = None,
    created_by_membership_id: uuid.UUID | None = None,
    mou_id: uuid.UUID | None = None,
) -> MouAgreement:
    now = timezone.now()
    return MouAgreement(
        id=mou_id or generate_uuid7(),
        tenant_id=tenant_id,
        company_id=company_id or generate_uuid7(),
        campus_id=campus_id,
        department_id=department_id,
        predecessor_mou_id=predecessor_mou_id,
        reference_number=reference_number,
        title=title,
        scope_summary="Internships & lab collaboration",
        start_date=start_date,
        end_date=end_date,
        renewal_status=renewal_status,
        status=status,
        signed_document_id=signed_document_id,
        created_by_membership_id=created_by_membership_id or generate_uuid7(),
        created_at=now,
        updated_at=now,
    )


def _mk_pdf_record(
    *,
    tenant_id: uuid.UUID,
    file_id: uuid.UUID | None = None,
    filename: str = "signed-mou.pdf",
    mime_type: str = "application/pdf",
    upload_status: str = FileUploadStatus.AVAILABLE,
    scan_status: str = FileScanStatus.CLEAN,
    resource_type: str = "mou",
    uploaded_by_membership_id: uuid.UUID | None = None,
) -> FileRecord:
    fid = file_id or generate_uuid7()
    return FileRecord(
        id=fid,
        tenant_id=tenant_id,
        module=DocumentModule.INDUSTRYOPS,
        original_filename=filename,
        s3_key=f"tenants/{tenant_id}/industryops/{resource_type}/{fid}_{filename}",
        mime_type=mime_type,
        size_bytes=2048,
        upload_status=upload_status,
        scan_status=scan_status,
        uploaded_by_membership_id=uploaded_by_membership_id or generate_uuid7(),
    )


# ---------------------------------------------------------------------------
# 1. OpenAPI Schema, URLs, Settings, GOV-015, Models & Append-Only Guards
# ---------------------------------------------------------------------------


def test_m63_openapi_routes_enums_beat_and_governance() -> None:
    """Verify M6.3 routes, OpenAPI enums, Beat schedule, & GOV-015 compliance."""
    assert settings.LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS is False
    enum_overrides = settings.SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]
    assert "MouStatusEnum" in enum_overrides
    assert "MouRenewalStatusEnum" in enum_overrides

    assert (
        settings.CELERY_TASK_ROUTES["industryops.run_daily_mou_expiry_sweep"]["queue"]
        == "scheduled"
    )
    assert (
        settings.CELERY_BEAT_SCHEDULE["industryops-daily-mou-expiry"]["task"]
        == "industryops.run_daily_mou_expiry_sweep"
    )
    assert (
        run_daily_mou_expiry_sweep_task.name == "industryops.run_daily_mou_expiry_sweep"
    )

    schema_path = Path(__file__).resolve().parents[1] / "schema" / "openapi-v1.yaml"
    raw_yaml = schema_path.read_text(encoding="utf-8")
    for prop in PROPOSED_PERMISSIONS_GOV_015:
        assert prop.code not in raw_yaml

    spec = yaml.safe_load(raw_yaml)
    assert "MouStatusEnum" in spec["components"]["schemas"]
    assert "MouRenewalStatusEnum" in spec["components"]["schemas"]
    expected_paths = (
        "/api/v1/industryops/mous/",
        "/api/v1/industryops/mous/expiring/",
        "/api/v1/industryops/mous/{mou_id}/",
        "/api/v1/industryops/mous/{mou_id}/renew/",
        "/api/v1/industryops/mous/{mou_id}/history/",
        "/api/v1/industryops/mous/{mou_id}/signed-document/upload-url/",
        "/api/v1/industryops/mous/{mou_id}/signed-document/download-url/",
    )
    for route_path in expected_paths:
        assert route_path in spec["paths"], route_path

    mid = generate_uuid7()

    def _cls(path: str) -> Any:
        return cast(Any, resolve(path).func).view_class

    assert _cls("/api/v1/industryops/mous/") is MouListCreateView
    assert _cls("/api/v1/industryops/mous/expiring/") is MouExpiringListView
    assert _cls(f"/api/v1/industryops/mous/{mid}/") is MouDetailView
    assert _cls(f"/api/v1/industryops/mous/{mid}/renew/") is MouRenewView
    assert _cls(f"/api/v1/industryops/mous/{mid}/history/") is MouStatusHistoryListView
    assert (
        _cls(f"/api/v1/industryops/mous/{mid}/signed-document/upload-url/")
        is MouSignedDocumentUploadUrlView
    )
    assert (
        _cls(f"/api/v1/industryops/mous/{mid}/signed-document/download-url/")
        is MouSignedDocumentDownloadUrlView
    )

    assert MOU_VIEW_PERMISSIONS == (
        "industryops.mous.manage",
        "industryops.companies.view",
    )
    assert MOU_WRITE_PERMISSIONS == ("industryops.mous.manage",)
    assert MOU_DOCUMENT_MANAGE_PERMISSIONS == ("industryops.mous.manage",)


def test_m63_mou_model_clean_and_history_append_only_guards() -> None:
    """Verify dept-requires-campus, no-self-predecessor, dates, & immutable history."""
    tid = generate_uuid7()
    valid = _mk_mou(
        tenant_id=tid,
        campus_id=generate_uuid7(),
        department_id=generate_uuid7(),
    )
    valid.clean()

    missing_campus = _mk_mou(
        tenant_id=tid,
        campus_id=None,
        department_id=generate_uuid7(),
    )
    with pytest.raises(DjangoValidationError, match="Campus is required"):
        missing_campus.clean()

    mid = generate_uuid7()
    self_ref = _mk_mou(
        tenant_id=tid,
        mou_id=mid,
        predecessor_mou_id=mid,
    )
    with pytest.raises(DjangoValidationError, match="cannot reference itself"):
        self_ref.clean()

    bad_dates = _mk_mou(
        tenant_id=tid,
        start_date=date(2026, 6, 1),
        end_date=date(2026, 5, 1),
    )
    with pytest.raises(DjangoValidationError):
        bad_dates.clean()

    hist = MouStatusHistory(
        id=generate_uuid7(),
        tenant_id=tid,
        mou_id=mid,
        from_status=None,
        to_status=MouStatus.DRAFT,
    )
    hist._state.adding = False
    with pytest.raises(AppendOnlyViolationError):
        hist.save()
    with pytest.raises(AppendOnlyViolationError):
        hist.delete()


def test_m63_serializers_validate_strictly() -> None:
    """Verify M6.3 serializers reject non-DRAFT creates, blank refs, & bad dates."""
    s_bad_status = MouCreateSerializer(
        data={
            "company_id": str(generate_uuid7()),
            "reference_number": "MOU-01",
            "title": "Valid Title",
            "start_date": "2026-01-01",
            "status": "ACTIVE",
        }
    )
    assert not s_bad_status.is_valid()
    assert "status" in s_bad_status.errors

    s_blank_ref = MouCreateSerializer(
        data={
            "company_id": str(generate_uuid7()),
            "reference_number": "   ",
            "title": "Valid Title",
            "start_date": "2026-01-01",
        }
    )
    assert not s_blank_ref.is_valid()
    assert "reference_number" in s_blank_ref.errors

    s_bad_dates = MouRenewSerializer(
        data={
            "reference_number": "MOU-02",
            "start_date": "2026-06-01",
            "end_date": "2026-05-01",
        }
    )
    assert not s_bad_dates.is_valid()
    assert "end_date" in s_bad_dates.errors

    s_ok = MouCreateSerializer(
        data={
            "company_id": str(generate_uuid7()),
            "reference_number": "  MOU-IIT-01  ",
            "title": "  IIT Partnership  ",
            "start_date": "2026-01-01",
            "end_date": "2027-01-01",
        }
    )
    assert s_ok.is_valid(), s_ok.errors
    assert s_ok.validated_data["reference_number"] == "MOU-IIT-01"
    assert s_ok.validated_data["status"] == MouStatus.DRAFT

    s_up = MouSignedDocumentUploadUrlRequestSerializer(
        data={
            "original_filename": "signed.pdf",
            "mime_type": "application/pdf",
            "size_bytes": 1024,
        }
    )
    assert s_up.is_valid()


# ---------------------------------------------------------------------------
# 2. D-07 Strict Fail-Closed Organizational Scope & Hierarchy Resolution
# ---------------------------------------------------------------------------


def test_m63_d07_strict_fail_closed_scope_rules() -> None:
    """Verify TENANT, CAMPUS, DEPARTMENT, & OWNED_ONLY scope without NULL leaks."""
    tid = generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()
    d1, d2 = generate_uuid7(), generate_uuid7()
    m_owned = generate_uuid7()
    m_other = generate_uuid7()

    tenant_scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid)
    campus_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS, tenant_id=tid, campus_ids=[str(c1)]
    )
    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    owned_scope = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        tenant_id=tid,
        membership_id=m_owned,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )

    mou_null = _mk_mou(
        tenant_id=tid,
        campus_id=None,
        department_id=None,
        created_by_membership_id=m_owned,
    )
    mou_c1 = _mk_mou(
        tenant_id=tid,
        campus_id=c1,
        department_id=None,
        created_by_membership_id=m_other,
    )
    mou_c1_d1_owned = _mk_mou(
        tenant_id=tid, campus_id=c1, department_id=d1, created_by_membership_id=m_owned
    )
    mou_c1_d1_other = _mk_mou(
        tenant_id=tid, campus_id=c1, department_id=d1, created_by_membership_id=m_other
    )
    mou_c2_d2 = _mk_mou(
        tenant_id=tid, campus_id=c2, department_id=d2, created_by_membership_id=m_owned
    )

    # TENANT sees institution-wide (NULL, NULL) + all org rows
    assert all(
        mou_allowed_in_scope(mou=m, scope=tenant_scope)
        for m in (mou_null, mou_c1, mou_c1_d1_owned, mou_c2_d2)
    )
    # CAMPUS never sees (NULL, NULL) or Campus B
    assert mou_allowed_in_scope(mou=mou_null, scope=campus_scope) is False
    assert mou_allowed_in_scope(mou=mou_c1, scope=campus_scope) is True
    assert mou_allowed_in_scope(mou=mou_c1_d1_other, scope=campus_scope) is True
    assert mou_allowed_in_scope(mou=mou_c2_d2, scope=campus_scope) is False

    # DEPARTMENT sees matching department ONLY (no campus-wide or NULL)
    assert mou_allowed_in_scope(mou=mou_null, scope=dept_scope) is False
    assert mou_allowed_in_scope(mou=mou_c1, scope=dept_scope) is False
    assert mou_allowed_in_scope(mou=mou_c1_d1_other, scope=dept_scope) is True
    assert mou_allowed_in_scope(mou=mou_c2_d2, scope=dept_scope) is False

    # OWNED_ONLY fail-closed: rejects unowned, wrong org, and NULL rows
    assert mou_allowed_in_scope(mou=mou_null, scope=owned_scope) is False
    assert mou_allowed_in_scope(mou=mou_c1, scope=owned_scope) is False
    assert mou_allowed_in_scope(mou=mou_c1_d1_other, scope=owned_scope) is False
    assert mou_allowed_in_scope(mou=mou_c2_d2, scope=owned_scope) is False
    assert mou_allowed_in_scope(mou=mou_c1_d1_owned, scope=owned_scope) is True

    with _mock_tenant_ctx(tid):
        with pytest.raises(PermissionDeniedDomainError):
            assert_mou_in_scope(tenant_id=tid, mou=mou_null, scope=campus_scope)
        with pytest.raises(ResourceNotFoundDomainError):
            assert_mou_in_scope(
                tenant_id=tid,
                mou=_mk_mou(tenant_id=generate_uuid7(), campus_id=c1),
                scope=tenant_scope,
            )

        base_qs = MagicMock()
        assert (
            filter_mous_by_scope(tenant_id=tid, queryset=base_qs, scope=tenant_scope)
            is base_qs
        )
        filter_mous_by_scope(tenant_id=tid, queryset=base_qs, scope=campus_scope)
        base_qs.filter.assert_called_with(campus_id__in=campus_scope.campus_ids)

        empty_campus = _make_scope(
            scope_level=ScopeLevel.CAMPUS, tenant_id=tid, campus_ids=[]
        )
        filter_mous_by_scope(tenant_id=tid, queryset=base_qs, scope=empty_campus)
        base_qs.none.assert_called()


def test_m63_resolve_and_validate_mou_hierarchy() -> None:
    """Verify auto campus resolution, mismatch rejection, and non-TENANT bounds."""
    tid = generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()
    d1 = generate_uuid7()
    tenant_scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid)
    campus_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS, tenant_id=tid, campus_ids=[str(c1)]
    )

    with _mock_tenant_ctx(tid):
        # 1. department_id auto-resolves campus_id when campus_id omitted
        with (
            patch(
                "apps.industryops.services.access.Department.objects.for_tenant",
                return_value=_fake_qs([SimpleNamespace(id=d1, campus_id=c1)]),
            ),
            patch(
                "apps.industryops.services.access.Campus.objects.for_tenant",
                return_value=_fake_qs([SimpleNamespace(id=c1)]),
            ),
        ):
            res_c, res_d = resolve_and_validate_mou_hierarchy(
                tenant_id=tid,
                campus_id=None,
                department_id=d1,
                scope=tenant_scope,
            )
            assert (res_c, res_d) == (c1, d1)

        # 2. Inconsistent campus_id & department_id rejected with 400
        with (
            patch(
                "apps.industryops.services.access.Department.objects.for_tenant",
                return_value=_fake_qs([SimpleNamespace(id=d1, campus_id=c1)]),
            ),
            pytest.raises(ValidationDomainError, match="specified campus"),
        ):
            resolve_and_validate_mou_hierarchy(
                tenant_id=tid,
                campus_id=c2,
                department_id=d1,
                scope=tenant_scope,
            )

        # 3. Campus officer creating in Campus B rejected with 403
        with (
            patch(
                "apps.industryops.services.access.Campus.objects.for_tenant",
                return_value=_fake_qs([SimpleNamespace(id=c2)]),
            ),
            pytest.raises(PermissionDeniedDomainError, match="authorized campus"),
        ):
            resolve_and_validate_mou_hierarchy(
                tenant_id=tid,
                campus_id=c2,
                department_id=None,
                scope=campus_scope,
            )

        # 4. OWNED_ONLY without campus rejected for institution-wide NULL placement
        owned_no_org = _make_scope(
            scope_level=ScopeLevel.OWNED_ONLY,
            tenant_id=tid,
            campus_ids=[],
            department_ids=[],
        )
        with pytest.raises(PermissionDeniedDomainError, match="TENANT scope"):
            resolve_and_validate_mou_hierarchy(
                tenant_id=tid,
                campus_id=None,
                department_id=None,
                scope=owned_no_org,
                auto_default_from_scope=False,
            )


# ---------------------------------------------------------------------------
# 3. D-02 Signed PDF Access Control & PDF-Only Upload Hardening
# ---------------------------------------------------------------------------


def test_m63_d02_pdf_only_and_download_exclusively_requires_mous_manage() -> None:
    """Close M6.2 gap: companies.view blocked on all MoU signed PDF routes."""
    tid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()

    with pytest.raises(UnsupportedFileTypeError, match=".pdf"):
        assert_pdf_only_upload_metadata(
            original_filename="agreement.docx", mime_type="application/pdf"
        )
    with pytest.raises(UnsupportedFileTypeError, match="application/pdf"):
        assert_pdf_only_upload_metadata(
            original_filename="agreement.pdf", mime_type="image/png"
        )
    assert_pdf_only_upload_metadata(
        original_filename="signed.PDF", mime_type="application/pdf; charset=utf-8"
    )

    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    campus1_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c1)],
    )
    view_only_perms = frozenset({"industryops.companies.view"})
    mou_perms = frozenset({"industryops.companies.view", "industryops.mous.manage"})

    rec = _mk_pdf_record(
        tenant_id=tid, resource_type="mou", uploaded_by_membership_id=mid
    )
    mou_c1 = _mk_mou(
        tenant_id=tid,
        company_id=cid,
        campus_id=c1,
        signed_document_id=rec.id,
        status=MouStatus.ACTIVE,
    )
    mou_c2 = _mk_mou(
        tenant_id=tid,
        company_id=cid,
        campus_id=c2,
        signed_document_id=rec.id,
        status=MouStatus.ACTIVE,
    )

    with _mock_tenant_ctx(tid):
        # A. companies.view-only user (even TENANT scope!) blocked on shared download
        with (
            patch(
                "apps.documents.services.FileRecord.objects.filter",
                return_value=_fake_qs([rec]),
            ),
            patch(
                "apps.industryops.services.documents.MouAgreement.objects.for_tenant",
                return_value=_fake_qs([mou_c1]),
            ),
            patch(
                "apps.industryops.services.documents.IndustryDocument.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch(
                "apps.industryops.services.documents.StudentInternship.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch(
                "apps.documents.services._MODULE_DOCUMENT_AUTHORIZERS",
                {DocumentModule.INDUSTRYOPS: authorize_industryops_document_access},
            ),
            pytest.raises(PermissionDeniedDomainError, match="industryops.mous.manage"),
        ):
            create_download_url(
                tenant_id=tid,
                file_record_id=rec.id,
                caller_permissions=view_only_perms,
                caller_scope=tenant_scope,
                caller_membership_id=mid,
            )

        # B. companies.view-only user blocked via company doc download for mou_id
        ind_doc = IndustryDocument(
            id=generate_uuid7(),
            tenant_id=tid,
            company_id=cid,
            mou_id=mou_c1.id,
            file_record_id=rec.id,
            title="Signed Annex",
        )
        with (
            patch(
                "apps.industryops.services.documents.get_company_for_scope",
                return_value=SimpleNamespace(id=cid),
            ),
            patch(
                "apps.industryops.services.documents.IndustryDocument.objects.for_tenant",
                return_value=_fake_qs([ind_doc]),
            ),
            patch(
                "apps.documents.services.FileRecord.objects.filter",
                return_value=_fake_qs([rec]),
            ),
            patch(
                "apps.industryops.services.documents.MouAgreement.objects.for_tenant",
                return_value=_fake_qs([mou_c1]),
            ),
            patch(
                "apps.industryops.services.documents.StudentInternship.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch(
                "apps.documents.services._MODULE_DOCUMENT_AUTHORIZERS",
                {DocumentModule.INDUSTRYOPS: authorize_industryops_document_access},
            ),
            pytest.raises(PermissionDeniedDomainError, match="industryops.mous.manage"),
        ):
            create_company_document_download_url(
                tenant_id=tid,
                company_id=cid,
                document_id=ind_doc.id,
                scope=tenant_scope,
                caller_permissions=view_only_perms,
                caller_membership_id=mid,
            )

        # C. Campus-1 admin WITH .mous.manage blocked on Campus-2 MoU (D-07)
        with (
            patch(
                "apps.documents.services.FileRecord.objects.filter",
                return_value=_fake_qs([rec]),
            ),
            patch(
                "apps.industryops.services.documents.MouAgreement.objects.for_tenant",
                return_value=_fake_qs([mou_c2]),
            ),
            patch(
                "apps.industryops.services.documents.IndustryDocument.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch(
                "apps.industryops.services.documents.StudentInternship.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch(
                "apps.documents.services._MODULE_DOCUMENT_AUTHORIZERS",
                {DocumentModule.INDUSTRYOPS: authorize_industryops_document_access},
            ),
            pytest.raises(PermissionDeniedDomainError, match="organizational scope"),
        ):
            create_download_url(
                tenant_id=tid,
                file_record_id=rec.id,
                caller_permissions=mou_perms,
                caller_scope=campus1_scope,
                caller_membership_id=mid,
            )

        # D. Shared upload-url for mou rejects non-PDF 415 before presign
        with (
            patch(
                "apps.documents.services._MODULE_DOCUMENT_AUTHORIZERS",
                {DocumentModule.INDUSTRYOPS: authorize_industryops_document_access},
            ),
            pytest.raises(UnsupportedFileTypeError),
        ):
            create_presigned_upload(
                tenant_id=tid,
                module=DocumentModule.INDUSTRYOPS,
                resource_type="mou",
                original_filename="draft.docx",
                mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                size_bytes=512,
                uploaded_by_membership_id=mid,
                caller_scope=tenant_scope,
                caller_permissions=mou_perms,
                actor_user_id=generate_uuid7(),
            )

        # E. Quarantined or non-PDF FileRecord rejected when linking to MoU
        quarantined = _mk_pdf_record(
            tenant_id=tid,
            upload_status=FileUploadStatus.QUARANTINED,
            scan_status=FileScanStatus.INFECTED,
        )
        with (
            patch(
                "apps.industryops.services.documents.FileRecord.objects.for_tenant",
                return_value=_fake_qs([quarantined]),
            ),
            pytest.raises(LabOpsAPIError) as exc_q,
        ):
            validate_signed_mou_pdf_for_linking(
                tenant_id=tid,
                file_record_id=quarantined.id,
                scope=tenant_scope,
                caller_membership_id=mid,
            )
        assert exc_q.value.status_code == 403

        # F. Dedicated upload-url & download-url succeed cleanly for authorized manager
        fake_s3 = MagicMock()
        fake_s3.generate_presigned_url.return_value = "https://s3.labops.test/signed"
        with (
            patch(
                "apps.industryops.services.documents.require_active_membership",
                return_value=tenant_scope.membership,
            ),
            patch(
                "apps.industryops.services.documents.get_mou_for_scope",
                return_value=mou_c1,
            ),
            patch(
                "apps.documents.services._require_configured_s3",
                return_value=(fake_s3, "bucket-labops"),
            ),
            patch("apps.documents.services.assert_entitlement_quota"),
            patch(
                "apps.documents.services.FileRecord.objects.create", return_value=rec
            ),
            patch("apps.documents.services.AuditService.log_tenant_event"),
        ):
            up_res = create_mou_signed_document_upload_url(
                tenant_id=tid,
                mou_id=mou_c1.id,
                original_filename="mou.pdf",
                mime_type="application/pdf",
                size_bytes=1024,
                scope=tenant_scope,
                caller_permissions=mou_perms,
                uploaded_by_membership_id=mid,
                actor_user_id=generate_uuid7(),
            )
            assert up_res.upload_url == "https://s3.labops.test/signed"

        with (
            patch(
                "apps.industryops.services.documents.get_mou_for_scope",
                return_value=mou_c1,
            ),
            patch(
                "apps.documents.services.FileRecord.objects.filter",
                return_value=_fake_qs([rec]),
            ),
            patch(
                "apps.industryops.services.documents.MouAgreement.objects.for_tenant",
                return_value=_fake_qs([mou_c1]),
            ),
            patch(
                "apps.industryops.services.documents.IndustryDocument.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch(
                "apps.industryops.services.documents.StudentInternship.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch(
                "apps.documents.services._require_configured_s3",
                return_value=(fake_s3, "bucket-labops"),
            ),
            patch(
                "apps.documents.services._MODULE_DOCUMENT_AUTHORIZERS",
                {DocumentModule.INDUSTRYOPS: authorize_industryops_document_access},
            ),
        ):
            dl_res = create_mou_signed_document_download_url(
                tenant_id=tid,
                mou_id=mou_c1.id,
                scope=tenant_scope,
                caller_permissions=mou_perms,
                caller_membership_id=mid,
            )
            assert dl_res.download_url == "https://s3.labops.test/signed"
            assert dl_res.file_record.id == rec.id


# ---------------------------------------------------------------------------
# 4. MoU Lifecycle, Activation PDF Guard & Atomic Successor Renewal
# ---------------------------------------------------------------------------


def test_m63_create_mou_validation_and_transitions() -> None:
    """Verify DRAFT-start, INACTIVE company guard, PDF activation, & transitions."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    perms = frozenset({"industryops.mous.manage"})

    with _mock_tenant_ctx(tid):
        # Cannot start non-DRAFT
        with (
            patch(
                "apps.industryops.services.mous.require_active_membership",
                return_value=scope.membership,
            ),
            pytest.raises(ValidationDomainError, match="DRAFT status"),
        ):
            create_mou(
                tenant_id=tid,
                company_id=cid,
                reference_number="MOU-1",
                title="Title",
                start_date=date(2026, 1, 1),
                status=MouStatus.ACTIVE,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Cannot create against INACTIVE company
        inactive_comp = Company(
            id=cid, tenant_id=tid, name="Closed Corp", status=CompanyStatus.INACTIVE
        )
        with (
            patch(
                "apps.industryops.services.mous.require_active_membership",
                return_value=scope.membership,
            ),
            patch(
                "apps.industryops.services.mous.Company.objects.for_tenant",
                return_value=_fake_qs([inactive_comp]),
            ),
            pytest.raises(ValidationDomainError, match="INACTIVE partner company"),
        ):
            create_mou(
                tenant_id=tid,
                company_id=cid,
                reference_number="MOU-1",
                title="Title",
                start_date=date(2026, 1, 1),
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # DRAFT -> ACTIVE without signed PDF raises 409 INVALID_STATE_TRANSITION
        draft = _mk_mou(
            tenant_id=tid,
            company_id=cid,
            status=MouStatus.DRAFT,
            signed_document_id=None,
        )
        with (
            patch(
                "apps.industryops.services.mous.require_active_membership",
                return_value=scope.membership,
            ),
            patch(
                "apps.industryops.services.mous.get_mou_for_scope",
                return_value=draft,
            ),
            pytest.raises(InvalidStateTransitionError, match="signed PDF"),
        ):
            update_mou(
                tenant_id=tid,
                mou_id=draft.id,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
                status=MouStatus.ACTIVE,
            )

        # Manual EXPIRING_SOON/EXPIRED/RENEWED transitions rejected 409
        active_mou = _mk_mou(
            tenant_id=tid, status=MouStatus.ACTIVE, signed_document_id=generate_uuid7()
        )
        for disallowed_target in (
            MouStatus.EXPIRING_SOON,
            MouStatus.EXPIRED,
            MouStatus.RENEWED,
        ):
            with (
                patch(
                    "apps.industryops.services.mous.require_active_membership",
                    return_value=scope.membership,
                ),
                patch(
                    "apps.industryops.services.mous.get_mou_for_scope",
                    return_value=active_mou,
                ),
                pytest.raises(InvalidStateTransitionError),
            ):
                update_mou(
                    tenant_id=tid,
                    mou_id=active_mou.id,
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    status=disallowed_target,
                )

        # EXPIRING_SOON -> ACTIVE requires end_date > tenant_local_today + 60d
        exp_soon = _mk_mou(
            tenant_id=tid,
            status=MouStatus.EXPIRING_SOON,
            signed_document_id=generate_uuid7(),
            end_date=date(2026, 2, 10),
        )
        with (
            patch(
                "apps.industryops.services.mous.require_active_membership",
                return_value=scope.membership,
            ),
            patch(
                "apps.industryops.services.mous.get_mou_for_scope",
                return_value=exp_soon,
            ),
            pytest.raises(InvalidStateTransitionError, match="60 calendar days"),
        ):
            update_mou(
                tenant_id=tid,
                mou_id=exp_soon.id,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
                end_date=date(2026, 3, 2),
                end_date_provided=True,
                status=MouStatus.ACTIVE,
                as_of_date=date(2026, 1, 1),  # 2026-03-02 is exactly +60d, not >60d!
            )

        with (
            patch(
                "apps.industryops.services.mous.require_active_membership",
                return_value=scope.membership,
            ),
            patch(
                "apps.industryops.services.mous.get_mou_for_scope",
                return_value=exp_soon,
            ),
            patch.object(MouAgreement, "save"),
            patch(
                "apps.industryops.services.mous.MouStatusHistory.objects.create"
            ) as mock_hist,
            patch("apps.industryops.services.mous.AuditService.log_tenant_event"),
        ):
            ext = update_mou(
                tenant_id=tid,
                mou_id=exp_soon.id,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
                end_date=date(2026, 3, 3),  # +61d beyond 2026-01-01!
                end_date_provided=True,
                status=MouStatus.ACTIVE,
                as_of_date=date(2026, 1, 1),
            )
            assert ext.status == MouStatus.ACTIVE
            mock_hist.assert_called_once()


def test_m63_atomic_renewal_and_concurrent_conflict() -> None:
    """Exercise successor creation, guards, INACTIVE company, & concurrency."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    perms = frozenset({"industryops.mous.manage"})

    active_comp = Company(
        id=cid, tenant_id=tid, name="Acme Lab", status=CompanyStatus.ACTIVE
    )
    active_mou = _mk_mou(
        tenant_id=tid,
        company_id=cid,
        status=MouStatus.EXPIRING_SOON,
        signed_document_id=generate_uuid7(),
    )

    with _mock_tenant_ctx(tid):
        # Reject DRAFT/RENEWED/TERMINATED renewals
        for st in (MouStatus.DRAFT, MouStatus.RENEWED, MouStatus.TERMINATED):
            bad_mou = _mk_mou(tenant_id=tid, status=st)
            with (
                patch(
                    "apps.industryops.services.mous.require_active_membership",
                    return_value=scope.membership,
                ),
                patch(
                    "apps.industryops.services.mous.get_mou_for_scope",
                    return_value=bad_mou,
                ),
                pytest.raises(InvalidStateTransitionError),
            ):
                renew_mou(
                    tenant_id=tid,
                    predecessor_mou_id=bad_mou.id,
                    reference_number="MOU-NEW",
                    start_date=date(2027, 1, 1),
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # Happy renewal: predecessor -> RENEWED, successor -> DRAFT w/ predecessor
        with (
            patch(
                "apps.industryops.services.mous.require_active_membership",
                return_value=scope.membership,
            ),
            patch(
                "apps.industryops.services.mous.get_mou_for_scope",
                return_value=active_mou,
            ),
            patch(
                "apps.industryops.services.mous.Company.objects.for_tenant",
                return_value=_fake_qs([active_comp]),
            ),
            patch(
                "apps.industryops.services.mous.MouAgreement.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch.object(MouAgreement, "save"),
            patch(
                "apps.industryops.services.mous.MouStatusHistory.objects.create"
            ) as hist_mock,
            patch(
                "apps.industryops.services.mous.AuditService.log_tenant_event"
            ) as aud_mock,
        ):
            res = renew_mou(
                tenant_id=tid,
                predecessor_mou_id=active_mou.id,
                reference_number="  MOU-2027-R1 ",
                start_date=date(2027, 1, 1),
                end_date=date(2028, 12, 31),
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert res.predecessor.status == MouStatus.RENEWED
            assert res.predecessor.renewal_status == MouRenewalStatus.RENEWED
            assert res.successor.status == MouStatus.DRAFT
            assert res.successor.predecessor_mou_id == res.predecessor.id
            assert res.successor.reference_number == "MOU-2027-R1"
            assert res.successor.signed_document_id is None
            assert hist_mock.call_count == 2
            assert aud_mock.call_count == 2

        # Concurrent DB race triggering IntegrityError on uq_mou_predecessor maps to 409
        race_mou = _mk_mou(tenant_id=tid, company_id=cid, status=MouStatus.ACTIVE)

        def _raise_uq_on_successor(self_obj: MouAgreement, *a: Any, **kw: Any) -> None:
            if self_obj.predecessor_mou_id is not None:
                raise IntegrityError(
                    'duplicate key violates unique constraint "uq_mou_predecessor"'
                )

        with (
            patch(
                "apps.industryops.services.mous.require_active_membership",
                return_value=scope.membership,
            ),
            patch(
                "apps.industryops.services.mous.get_mou_for_scope",
                return_value=race_mou,
            ),
            patch(
                "apps.industryops.services.mous.Company.objects.for_tenant",
                return_value=_fake_qs([active_comp]),
            ),
            patch(
                "apps.industryops.services.mous.MouAgreement.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch.object(MouAgreement, "save", _raise_uq_on_successor),
            patch("apps.industryops.services.mous.MouStatusHistory.objects.create"),
            pytest.raises(DuplicateResourceError, match="concurrently"),
        ):
            renew_mou(
                tenant_id=tid,
                predecessor_mou_id=race_mou.id,
                reference_number="MOU-RACE",
                start_date=date(2027, 1, 1),
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )


# ---------------------------------------------------------------------------
# 5. Tenant Timezone, Expiry Boundaries, Recipients, Idempotency & Notifications
# ---------------------------------------------------------------------------


def test_m63_timezone_resolution_and_boundary_thresholds() -> None:
    """Verify M6-PO-01 thresholds (61/60/30/7/0/-1) and IANA tenant timezone."""
    tid = generate_uuid7()
    # 2026-06-01 20:00 UTC is 2026-06-02 in Asia/Kolkata, 2026-06-01 in LA
    utc_moment = datetime(2026, 6, 1, 20, 0, tzinfo=UTC)
    assert resolve_tenant_local_today(
        tenant_id=tid, now=utc_moment, tenant_timezone="Asia/Kolkata"
    ) == date(2026, 6, 2)
    assert resolve_tenant_local_today(
        tenant_id=tid, now=utc_moment, tenant_timezone="America/Los_Angeles"
    ) == date(2026, 6, 1)

    assert _threshold_for_days_left(days_left=61) is None
    assert _threshold_for_days_left(days_left=60) == "60d"
    assert _threshold_for_days_left(days_left=45) == "60d"
    assert _threshold_for_days_left(days_left=30) == "30d"
    assert _threshold_for_days_left(days_left=12) == "30d"
    assert _threshold_for_days_left(days_left=7) == "7d"
    assert _threshold_for_days_left(days_left=0) == "7d"
    assert _threshold_for_days_left(days_left=-1) == "expired"

    mid = generate_uuid7()
    key = mou_expiry_idempotency_key(
        mou_id=mid, end_date=date(2026, 12, 31), threshold="60d"
    )
    assert key == f"mou_exp:{mid}:2026-12-31:60d"
    assert len(key) <= 63


def test_m63_expiry_sweep_lifecycle_isolation_and_empty_recipient_recovery() -> None:
    """Exercise 0d boundary, recovery, zero dupes & tenant isolation."""
    tid = generate_uuid7()
    comp_id = generate_uuid7()
    admin_mid = generate_uuid7()
    end_dt = date(2026, 6, 1)

    with _mock_tenant_ctx(tid):
        # 1. Day 0: end_date == tenant_local_today stays EXPIRING_SOON, never EXPIRED
        mou_day0 = _mk_mou(
            tenant_id=tid,
            company_id=comp_id,
            status=MouStatus.EXPIRING_SOON,
            end_date=end_dt,
            signed_document_id=generate_uuid7(),
        )
        with (
            patch(
                "apps.industryops.services.mous.MouAgreement.objects.for_tenant",
                side_effect=[
                    _fake_qs([mou_day0.id]),  # active scan values_list
                    _fake_qs([]),  # already expired values_list
                    _fake_qs([mou_day0]),  # locked chunk
                ],
            ),
            patch(
                "apps.industryops.services.mous.Company.objects.for_tenant",
                return_value=_fake_qs([(comp_id, "Acme Tech")]),
            ),
            patch(
                "apps.industryops.services.mous.OutboxEvent.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch(
                "apps.industryops.services.mous.resolve_mou_expiry_recipients",
                return_value=[admin_mid],
            ),
            patch("apps.industryops.services.mous.OutboxService.publish") as pub_mock,
        ):
            es, ex, al, sk, er = _sweep_tenant_mou_expiry(
                tenant_id=tid, tenant_local_today=end_dt
            )
            assert (es, ex, al, sk, er) == (0, 0, 1, 0, 0)
            assert mou_day0.status == MouStatus.EXPIRING_SOON
            pub_kwargs = pub_mock.call_args.kwargs
            assert pub_kwargs["event_type"] == "industryops.mou.expiring"
            assert (
                pub_kwargs["idempotency_key"] == f"mou_exp:{mou_day0.id}:2026-06-01:7d"
            )
            assert pub_kwargs["data"]["days_left"] == 0

        # 2. Empty recipients on overdue transition: transition persists, recovers later
        mou_past = _mk_mou(
            tenant_id=tid,
            company_id=comp_id,
            status=MouStatus.ACTIVE,
            end_date=end_dt,
            signed_document_id=generate_uuid7(),
        )
        with (
            patch(
                "apps.industryops.services.mous.MouAgreement.objects.for_tenant",
                side_effect=[
                    _fake_qs([mou_past.id]),
                    _fake_qs([]),
                    _fake_qs([mou_past]),
                ],
            ),
            patch(
                "apps.industryops.services.mous.Company.objects.for_tenant",
                return_value=_fake_qs([(comp_id, "Acme Tech")]),
            ),
            patch(
                "apps.industryops.services.mous.OutboxEvent.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch(
                "apps.industryops.services.mous.resolve_mou_expiry_recipients",
                return_value=[],
            ),
            patch.object(MouAgreement, "save"),
            patch(
                "apps.industryops.services.mous.MouStatusHistory.objects.create"
            ) as hist_mock,
            patch("apps.industryops.services.mous.AuditService.log_tenant_event"),
            patch("apps.industryops.services.mous.OutboxService.publish") as pub_empty,
        ):
            es, ex, al, sk, er = _sweep_tenant_mou_expiry(
                tenant_id=tid, tenant_local_today=end_dt + timedelta(days=1)
            )
            assert (es, ex, al, sk, er) == (0, 1, 0, 0, 1)
            assert mou_past.status == MouStatus.EXPIRED
            assert hist_mock.call_args.kwargs["changed_by_membership_id"] is None
            pub_empty.assert_not_called()

        # Recovery sweep finds already-EXPIRED mou_past lacking ':expired' OutboxEvent
        with (
            patch(
                "apps.industryops.services.mous.MouAgreement.objects.for_tenant",
                side_effect=[
                    _fake_qs([]),  # active scan
                    _fake_qs([(mou_past.id, end_dt)]),  # already EXPIRED scan
                    _fake_qs([mou_past]),  # locked chunk
                ],
            ),
            patch(
                "apps.industryops.services.mous.Company.objects.for_tenant",
                return_value=_fake_qs([(comp_id, "Acme Tech")]),
            ),
            patch(
                "apps.industryops.services.mous.OutboxEvent.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch(
                "apps.industryops.services.mous.resolve_mou_expiry_recipients",
                return_value=[admin_mid],
            ),
            patch(
                "apps.industryops.services.mous.OutboxService.publish"
            ) as pub_recover,
        ):
            es, ex, al, sk, er = _sweep_tenant_mou_expiry(
                tenant_id=tid, tenant_local_today=end_dt + timedelta(days=2)
            )
            assert (es, ex, al, sk, er) == (0, 0, 1, 0, 0)
            assert (
                pub_recover.call_args.kwargs["idempotency_key"]
                == f"mou_exp:{mou_past.id}:2026-06-01:expired"
            )

    # 3. Per-tenant isolation in run_daily_mou_expiry_sweep
    t_a, t_b = generate_uuid7(), generate_uuid7()
    mock_conn = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.industryops.services.mous.active_tenant_id", return_value=None),
        patch("apps.industryops.services.mous.platform_admin_db_context"),
        patch("apps.industryops.services.mous.transaction.atomic"),
        patch(
            "apps.industryops.services.mous.Tenant.objects.filter",
            side_effect=[
                _fake_qs([(t_a, "Asia/Kolkata"), (t_b, "UTC")]),
                _fake_qs([]),
            ],
        ),
        patch(
            "apps.industryops.services.mous._sweep_tenant_mou_expiry",
            side_effect=[RuntimeError("Simulated Tenant A DB outage"), (1, 0, 1, 0, 0)],
        ),
    ):
        summary = run_daily_mou_expiry_sweep(
            now=datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
        )
        assert summary["tenants_scanned"] == 1
        assert summary["tenants_failed"] == 1
        assert summary["expiring_soon_transitioned"] == 1
        assert summary["alerts_emitted"] == 1


def test_m63_expiry_recipients_and_notification_formatter() -> None:
    """Verify scoped recipient resolution & dedicated industryops.mou.expiring copy."""
    tid = generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()
    r_iro = SimpleNamespace(id=generate_uuid7(), slug="industry_relations_officer")
    r_cmp = SimpleNamespace(id=generate_uuid7(), slug="campus_admin")
    m_iro = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        scope_level=ScopeLevel.TENANT,
        primary_campus_id=None,
        primary_department_id=None,
        scoped_campus_ids=[],
        scoped_department_ids=[],
    )
    m_cmp_c1 = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        scope_level=ScopeLevel.CAMPUS,
        primary_campus_id=c1,
        primary_department_id=None,
        scoped_campus_ids=[str(c1)],
        scoped_department_ids=[],
    )
    m_cmp_c2 = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        scope_level=ScopeLevel.CAMPUS,
        primary_campus_id=c2,
        primary_department_id=None,
        scoped_campus_ids=[str(c2)],
        scoped_department_ids=[],
    )

    with _mock_tenant_ctx(tid):
        # Campus C1 MoU: includes TENANT IRO + Campus C1 admin, excludes Campus C2 admin
        with (
            patch(
                "apps.industryops.services.mous.Role.objects.filter",
                return_value=_fake_qs([r_iro, r_cmp]),
            ),
            patch(
                "apps.industryops.services.mous.MembershipRole.objects.filter",
                return_value=_fake_qs(
                    [
                        (m_iro.id, r_iro.id),
                        (m_cmp_c1.id, r_cmp.id),
                        (m_cmp_c2.id, r_cmp.id),
                    ]
                ),
            ),
            patch(
                "apps.industryops.services.mous.Membership.objects.filter",
                return_value=_fake_qs([m_iro, m_cmp_c1, m_cmp_c2]),
            ),
            patch(
                "apps.industryops.services.mous.resolve_industryops_members_with_any_permission",
                return_value={m_iro.id, m_cmp_c1.id, m_cmp_c2.id},
            ),
        ):
            recips_c1 = resolve_mou_expiry_recipients(tenant_id=tid, campus_id=c1)
            assert set(recips_c1) == {m_iro.id, m_cmp_c1.id}

        # Institution-wide (NULL, NULL) MoU excludes campus_admin roles completely
        with (
            patch(
                "apps.industryops.services.mous.Role.objects.filter",
                return_value=_fake_qs([r_iro]),
            ),
            patch(
                "apps.industryops.services.mous.MembershipRole.objects.filter",
                return_value=_fake_qs([(m_iro.id, r_iro.id)]),
            ),
            patch(
                "apps.industryops.services.mous.Membership.objects.filter",
                return_value=_fake_qs([m_iro]),
            ),
            patch(
                "apps.industryops.services.mous.resolve_industryops_members_with_any_permission",
                return_value={m_iro.id},
            ),
        ):
            recips_null = resolve_mou_expiry_recipients(tenant_id=tid, campus_id=None)
            assert recips_null == [m_iro.id]

    assert (
        categorize_event_type("industryops.mou.expiring")
        == NotificationCategory.INDUSTRY_MOUS
    )
    mou_id = str(generate_uuid7())
    evt_60 = OutboxEvent(
        tenant_id=tid,
        event_type="industryops.mou.expiring",
        aggregate_type="mou_agreement",
        aggregate_id=uuid.UUID(mou_id),
        idempotency_key=f"mou_exp:{mou_id}:2026-06-01:60d",
        payload={
            "data": {
                "mou_id": mou_id,
                "reference_number": "MOU-2026-88",
                "title": "VLSI Research",
                "company_name": "Acme Chips",
                "end_date": "2026-06-01",
                "days_left": 60,
                "threshold": "60d",
                "action_url": f"/industryops/mous/{mou_id}",
            }
        },
    )
    title, body, url, dedup = _format_event_copy(evt_60)
    assert "60d" in title and "MOU-2026-88" in title
    assert "Acme Chips" in body and "2026-06-01" in body
    assert url == f"/industryops/mous/{mou_id}"
    assert dedup == evt_60.idempotency_key


# ---------------------------------------------------------------------------
# 6. API Views, Expiring Overdue Query Validation & Batch Enrichment
# ---------------------------------------------------------------------------


def test_m63_views_selectors_and_api_contracts() -> None:
    """Exercise /mous/, /mous/expiring/, /mous/{id}/, /renew/, & enrichment."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    comp_id = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    mou_perms = frozenset({"industryops.mous.manage", "industryops.companies.view"})
    view_perms = frozenset({"industryops.companies.view"})
    factory = APIRequestFactory()

    mou = _mk_mou(
        tenant_id=tid,
        company_id=comp_id,
        status=MouStatus.EXPIRING_SOON,
        end_date=date(2026, 6, 1),
    )

    with _mock_tenant_ctx(tid):
        # Unsupported param rejected on /mous/expiring/ & /mous/{id}/
        req_bad_param = _bind_req(
            factory.get("/api/v1/industryops/mous/expiring/?bogus=1"),
            tenant_id=tid,
            user_id=uid,
            scope=scope,
            permissions=view_perms,
        )
        resp_bad_param = MouExpiringListView.as_view()(req_bad_param)
        assert resp_bad_param.status_code == 400

        # Negative days rejected 400
        req_neg_days = _bind_req(
            factory.get("/api/v1/industryops/mous/expiring/?days=-5"),
            tenant_id=tid,
            user_id=uid,
            scope=scope,
            permissions=view_perms,
        )
        resp_neg = MouExpiringListView.as_view()(req_neg_days)
        assert resp_neg.status_code == 400

        # Valid expiring query returns overdue + upcoming active MoUs with enrichment
        with (
            patch(
                "apps.industryops.views.list_expiring_mous_queryset",
                return_value=[mou],
            ),
            patch(
                "apps.industryops.selectors.Company.objects.for_tenant",
                return_value=_fake_qs([(comp_id, "Acme Robotics", "ACTIVE")]),
            ),
            patch(
                "apps.industryops.selectors.MouAgreement.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch(
                "apps.industryops.selectors.Membership.objects.select_related",
                return_value=_fake_qs([(mid, "Priya Officer", "EMP-1")]),
            ),
            patch(
                "apps.industryops.selectors.resolve_tenant_local_today",
                return_value=date(2026, 6, 5),  # 4 days overdue!
            ),
        ):
            req_exp = _bind_req(
                factory.get("/api/v1/industryops/mous/expiring/?days=60"),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
                permissions=view_perms,
            )
            resp_exp = MouExpiringListView.as_view()(req_exp)
            assert resp_exp.status_code == 200
            assert resp_exp.data["results"][0]["days_remaining"] == -4

        # POST /mous/{id}/renew/ returns 201 {predecessor, successor}
        succ = _mk_mou(
            tenant_id=tid,
            company_id=comp_id,
            predecessor_mou_id=mou.id,
            reference_number="MOU-2026-001-R1",
            status=MouStatus.DRAFT,
        )
        pred = _mk_mou(
            tenant_id=tid,
            company_id=comp_id,
            mou_id=mou.id,
            status=MouStatus.RENEWED,
            renewal_status=MouRenewalStatus.RENEWED,
        )
        with (
            patch(
                "apps.industryops.views.renew_mou",
                return_value=SimpleNamespace(predecessor=pred, successor=succ),
            ),
            patch(
                "apps.industryops.views.enrich_mous",
                return_value=[
                    {
                        "id": pred.id,
                        "tenant_id": tid,
                        "company_id": comp_id,
                        "company_name": "Acme Robotics",
                        "company_status": "ACTIVE",
                        "campus_id": None,
                        "campus_name": None,
                        "department_id": None,
                        "department_name": None,
                        "predecessor_mou_id": None,
                        "predecessor_reference_number": None,
                        "successor_mou_id": succ.id,
                        "successor_reference_number": succ.reference_number,
                        "successor_status": "DRAFT",
                        "reference_number": pred.reference_number,
                        "title": pred.title,
                        "scope_summary": pred.scope_summary,
                        "start_date": pred.start_date,
                        "end_date": pred.end_date,
                        "days_remaining": -4,
                        "renewal_status": MouRenewalStatus.RENEWED,
                        "status": MouStatus.RENEWED,
                        "signed_document_id": None,
                        "signed_document_filename": None,
                        "signed_document_upload_status": None,
                        "created_by_membership_id": mid,
                        "created_by_name": "Priya Officer",
                        "created_at": pred.created_at,
                        "updated_at": pred.updated_at,
                    },
                    {
                        "id": succ.id,
                        "tenant_id": tid,
                        "company_id": comp_id,
                        "company_name": "Acme Robotics",
                        "company_status": "ACTIVE",
                        "campus_id": None,
                        "campus_name": None,
                        "department_id": None,
                        "department_name": None,
                        "predecessor_mou_id": pred.id,
                        "predecessor_reference_number": pred.reference_number,
                        "successor_mou_id": None,
                        "successor_reference_number": None,
                        "successor_status": None,
                        "reference_number": succ.reference_number,
                        "title": succ.title,
                        "scope_summary": succ.scope_summary,
                        "start_date": succ.start_date,
                        "end_date": succ.end_date,
                        "days_remaining": 365,
                        "renewal_status": MouRenewalStatus.NOT_STARTED,
                        "status": MouStatus.DRAFT,
                        "signed_document_id": None,
                        "signed_document_filename": None,
                        "signed_document_upload_status": None,
                        "created_by_membership_id": mid,
                        "created_by_name": "Priya Officer",
                        "created_at": succ.created_at,
                        "updated_at": succ.updated_at,
                    },
                ],
            ),
        ):
            req_renew = _bind_req(
                factory.post(
                    f"/api/v1/industryops/mous/{mou.id}/renew/",
                    data=json.dumps(
                        {
                            "reference_number": "MOU-2026-001-R1",
                            "start_date": "2027-01-01",
                        }
                    ),
                    content_type="application/json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
                permissions=mou_perms,
            )
            resp_renew = MouRenewView.as_view()(req_renew, mou_id=mou.id)
            assert resp_renew.status_code == 201
            assert resp_renew.data["predecessor"]["status"] == MouStatus.RENEWED
            assert resp_renew.data["successor"]["predecessor_mou_id"] == str(pred.id)

        # Read-only companies.view user gets 403 on signed-document/download-url/
        with patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=EvaluatedRBAC(
                roles=("faculty_member",),
                permissions=view_perms,
                requires_mfa=False,
            ),
        ):
            req_dl_denied = _bind_req(
                factory.get(
                    f"/api/v1/industryops/mous/{mou.id}/signed-document/download-url/"
                ),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
                permissions=view_perms,
            )
            resp_dl_denied = MouSignedDocumentDownloadUrlView.as_view()(
                req_dl_denied, mou_id=mou.id
            )
            assert resp_dl_denied.status_code == 403

        with pytest.raises(
            PermissionDeniedDomainError, match="industryops.mous.manage"
        ):
            create_mou_signed_document_download_url(
                tenant_id=tid,
                mou_id=mou.id,
                scope=scope,
                caller_permissions=view_perms,
                caller_membership_id=mid,
            )

        # Empty enrichment helpers return [] without touching DB
        assert enrich_mous(tenant_id=tid, rows=[]) == []
        assert enrich_mou_status_history(tenant_id=tid, rows=[]) == []

        # Query list & history permission checks fail closed
        with (
            patch(
                "apps.industryops.selectors.MouAgreement.objects.for_tenant",
                return_value=_fake_qs([mou]),
            ),
            patch(
                "apps.industryops.selectors.resolve_tenant_local_today",
                return_value=date(2026, 6, 1),
            ),
        ):
            assert list(
                list_mous_queryset(
                    tenant_id=tid, scope=scope, caller_permissions=view_perms
                )
            ) == [mou]
            assert list(
                list_expiring_mous_queryset(
                    tenant_id=tid, scope=scope, caller_permissions=view_perms, days=30
                )
            ) == [mou]
        with pytest.raises(PermissionDeniedDomainError):
            list_mou_status_history_queryset(
                tenant_id=tid,
                mou_id=mou.id,
                scope=scope,
                caller_permissions=frozenset(),
            )


def test_m63_additional_views_task_and_enrichment_branches() -> None:
    """Exercise MoU list/detail/history/signed-doc views & Celery Beat task."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    campus_id = generate_uuid7()
    dept_id = generate_uuid7()
    pred_id = generate_uuid7()
    succ_id = generate_uuid7()
    doc_id = generate_uuid7()
    scope = _make_scope(
        scope_level=ScopeLevel.TENANT,
        tenant_id=tid,
        membership_id=mid,
    )
    mou_perms = frozenset({"industryops.mous.manage", "industryops.companies.view"})
    factory = APIRequestFactory()

    mou = _mk_mou(
        tenant_id=tid,
        company_id=cid,
        campus_id=campus_id,
        department_id=dept_id,
        predecessor_mou_id=pred_id,
        signed_document_id=doc_id,
        status=MouStatus.ACTIVE,
        created_by_membership_id=mid,
    )
    hist_user = MouStatusHistory(
        id=generate_uuid7(),
        tenant_id=tid,
        mou_id=mou.id,
        from_status=MouStatus.DRAFT,
        to_status=MouStatus.ACTIVE,
        changed_by_membership_id=mid,
        remarks="Activated",
        changed_at=timezone.now(),
    )
    hist_beat = MouStatusHistory(
        id=generate_uuid7(),
        tenant_id=tid,
        mou_id=mou.id,
        from_status=MouStatus.ACTIVE,
        to_status=MouStatus.EXPIRING_SOON,
        changed_by_membership_id=None,
        remarks="Sweep",
        changed_at=timezone.now(),
    )

    with (
        patch(
            "apps.industryops.tasks.run_daily_mou_expiry_sweep",
            return_value={"tenants_scanned": 2, "alerts_emitted": 1},
        ) as task_mock,
    ):
        assert run_daily_mou_expiry_sweep_task() == {
            "tenants_scanned": 2,
            "alerts_emitted": 1,
        }
        task_mock.assert_called_once()

    with _mock_tenant_ctx(tid):
        with (
            patch(
                "apps.industryops.selectors.Company.objects.for_tenant",
                return_value=_fake_qs([(cid, "Acme Partner", "ACTIVE")]),
            ),
            patch(
                "apps.industryops.selectors.Campus.objects.for_tenant",
                return_value=_fake_qs([(campus_id, "North Campus")]),
            ),
            patch(
                "apps.industryops.selectors.Department.objects.for_tenant",
                return_value=_fake_qs([(dept_id, "ECE Dept")]),
            ),
            patch(
                "apps.industryops.selectors.MouAgreement.objects.for_tenant",
                side_effect=[
                    _fake_qs([(pred_id, "MOU-PRED", "RENEWED")]),
                    _fake_qs([(mou.id, succ_id, "MOU-SUCC", "DRAFT")]),
                ],
            ),
            patch(
                "apps.industryops.selectors.FileRecord.objects.filter",
                return_value=_fake_qs([(doc_id, "signed.pdf", "AVAILABLE")]),
            ),
            patch(
                "apps.industryops.selectors.Membership.objects.select_related",
                return_value=_fake_qs([(mid, "Priya Officer", "EMP-1")]),
            ),
            patch(
                "apps.industryops.selectors.resolve_tenant_local_today",
                return_value=date(2026, 6, 1),
            ),
        ):
            enriched_rows = enrich_mous(tenant_id=tid, rows=[mou])
            assert len(enriched_rows) == 1
            row = enriched_rows[0]
            assert row["company_name"] == "Acme Partner"
            assert row["campus_name"] == "North Campus"
            assert row["department_name"] == "ECE Dept"
            assert row["predecessor_reference_number"] == "MOU-PRED"
            assert row["successor_reference_number"] == "MOU-SUCC"
            assert row["signed_document_filename"] == "signed.pdf"

        with patch(
            "apps.industryops.selectors.Membership.objects.select_related",
            return_value=_fake_qs([(mid, "Priya Officer", "EMP-1")]),
        ):
            h_rows = enrich_mou_status_history(
                tenant_id=tid, rows=[hist_user, hist_beat]
            )
            assert h_rows[0]["changed_by_name"] == "Priya Officer"
            assert h_rows[1]["changed_by_name"] == "Automated Beat Sweep"

        # List, Create, Detail GET/PATCH, History GET, SignedDoc Upload/Download views
        with (
            patch(
                "apps.industryops.views.list_mous_queryset",
                return_value=[mou],
            ),
            patch(
                "apps.industryops.views.enrich_mous",
                return_value=enriched_rows,
            ),
        ):
            r_list = MouListCreateView.as_view()(
                _bind_req(
                    factory.get("/api/v1/industryops/mous/?status=ACTIVE"),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                    permissions=mou_perms,
                )
            )
            assert r_list.status_code == 200

        with (
            patch("apps.industryops.views.create_mou", return_value=mou),
            patch("apps.industryops.views.enrich_mous", return_value=enriched_rows),
        ):
            r_post = MouListCreateView.as_view()(
                _bind_req(
                    factory.post(
                        "/api/v1/industryops/mous/",
                        data=json.dumps(
                            {
                                "company_id": str(cid),
                                "reference_number": "MOU-API-1",
                                "title": "API MoU",
                                "start_date": "2026-01-01",
                            }
                        ),
                        content_type="application/json",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                    permissions=mou_perms,
                )
            )
            assert r_post.status_code == 201

        with (
            patch("apps.industryops.views.get_mou_for_scope", return_value=mou),
            patch("apps.industryops.views.enrich_mous", return_value=enriched_rows),
        ):
            r_get = MouDetailView.as_view()(
                _bind_req(
                    factory.get(f"/api/v1/industryops/mous/{mou.id}/"),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                    permissions=mou_perms,
                ),
                mou_id=mou.id,
            )
            assert r_get.status_code == 200

        with (
            patch("apps.industryops.views.update_mou", return_value=mou),
            patch("apps.industryops.views.enrich_mous", return_value=enriched_rows),
        ):
            r_patch = MouDetailView.as_view()(
                _bind_req(
                    factory.patch(
                        f"/api/v1/industryops/mous/{mou.id}/",
                        data=json.dumps({"title": "Updated MoU"}),
                        content_type="application/json",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                    permissions=mou_perms,
                ),
                mou_id=mou.id,
            )
            assert r_patch.status_code == 200

        with (
            patch(
                "apps.industryops.views.list_mou_status_history_queryset",
                return_value=[hist_user, hist_beat],
            ),
            patch(
                "apps.industryops.views.enrich_mou_status_history",
                return_value=h_rows,
            ),
        ):
            r_hist = MouStatusHistoryListView.as_view()(
                _bind_req(
                    factory.get(f"/api/v1/industryops/mous/{mou.id}/history/"),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                    permissions=mou_perms,
                ),
                mou_id=mou.id,
            )
            assert r_hist.status_code == 200
            assert len(r_hist.data["results"]) == 2

        rec_pdf = _mk_pdf_record(tenant_id=tid, file_id=doc_id)
        with (
            patch("apps.industryops.views.enforce_rate_limit"),
            patch(
                "apps.industryops.views.create_mou_signed_document_upload_url",
                return_value=SimpleNamespace(
                    file_record=rec_pdf,
                    upload_url="https://s3.labops.test/up",
                    headers={"Content-Type": "application/pdf"},
                    expires_in=300,
                ),
            ),
        ):
            r_up = MouSignedDocumentUploadUrlView.as_view()(
                _bind_req(
                    factory.post(
                        f"/api/v1/industryops/mous/{mou.id}/signed-document/upload-url/",
                        data=json.dumps(
                            {
                                "original_filename": "signed.pdf",
                                "mime_type": "application/pdf",
                                "size_bytes": 512,
                            }
                        ),
                        content_type="application/json",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                    permissions=mou_perms,
                ),
                mou_id=mou.id,
            )
            assert r_up.status_code == 201

        with patch(
            "apps.industryops.views.create_mou_signed_document_download_url",
            return_value=SimpleNamespace(
                file_record=rec_pdf,
                download_url="https://s3.labops.test/dl",
                expires_in=120,
            ),
        ):
            r_dl = MouSignedDocumentDownloadUrlView.as_view()(
                _bind_req(
                    factory.get(
                        f"/api/v1/industryops/mous/{mou.id}/signed-document/download-url/"
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                    permissions=mou_perms,
                ),
                mou_id=mou.id,
            )
            assert r_dl.status_code == 200
            assert r_dl.data["expires_in_seconds"] == 120


def test_m63_deep_service_and_rbac_branch_coverage() -> None:
    """Exercise create_mou, update_mou, access, & bound-tenant sweep branches."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    c1 = generate_uuid7()
    d1 = generate_uuid7()
    doc_id = generate_uuid7()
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
    owned_scope = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    perms = frozenset({"industryops.mous.manage"})
    active_comp = Company(
        id=cid, tenant_id=tid, name="Deep Robotics", status=CompanyStatus.ACTIVE
    )
    rec = _mk_pdf_record(tenant_id=tid, file_id=doc_id, uploaded_by_membership_id=mid)

    from apps.industryops.services.access import (
        resolve_industryops_members_with_any_permission,
    )

    with _mock_tenant_ctx(tid):
        # Happy create_mou + IntegrityError fallback + validation errors
        with (
            patch(
                "apps.industryops.services.mous.require_active_membership",
                return_value=tenant_scope.membership,
            ),
            patch(
                "apps.industryops.services.mous.Company.objects.for_tenant",
                return_value=_fake_qs([active_comp]),
            ),
            patch(
                "apps.industryops.services.mous.MouAgreement.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch(
                "apps.industryops.services.mous.validate_signed_mou_pdf_for_linking",
                return_value=rec,
            ),
            patch.object(MouAgreement, "save"),
            patch("apps.industryops.services.mous.MouStatusHistory.objects.create"),
            patch("apps.industryops.services.mous.AuditService.log_tenant_event"),
        ):
            created = create_mou(
                tenant_id=tid,
                company_id=cid,
                reference_number="  MOU-CREATE-OK ",
                title="  Created MoU  ",
                start_date=date(2026, 1, 1),
                end_date=date(2026, 12, 31),
                signed_document_id=rec.id,
                scope=tenant_scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert created.reference_number == "MOU-CREATE-OK"
            assert created.status == MouStatus.DRAFT

        with (
            patch(
                "apps.industryops.services.mous.require_active_membership",
                return_value=tenant_scope.membership,
            ),
            patch(
                "apps.industryops.services.mous.Company.objects.for_tenant",
                return_value=_fake_qs([active_comp]),
            ),
            patch(
                "apps.industryops.services.mous.MouAgreement.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch.object(MouAgreement, "save", side_effect=IntegrityError("uq")),
            pytest.raises(DuplicateResourceError),
        ):
            create_mou(
                tenant_id=tid,
                company_id=cid,
                reference_number="MOU-DUP-RACE",
                title="Dup Race",
                start_date=date(2026, 1, 1),
                scope=tenant_scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        with (
            patch(
                "apps.industryops.services.mous.require_active_membership",
                return_value=tenant_scope.membership,
            ),
            pytest.raises(ValidationDomainError),
        ):
            create_mou(
                tenant_id=tid,
                company_id=cid,
                reference_number="   ",
                title="Bad Ref",
                start_date=date(2026, 1, 1),
                scope=tenant_scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        with (
            patch(
                "apps.industryops.services.mous.require_active_membership",
                return_value=tenant_scope.membership,
            ),
            pytest.raises(ValidationDomainError),
        ):
            create_mou(
                tenant_id=tid,
                company_id=cid,
                reference_number="MOU-X",
                title="Bad Renewal",
                start_date=date(2026, 1, 1),
                renewal_status=MouRenewalStatus.RENEWED,
                scope=tenant_scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # update_mou metadata, activation with PDF, termination, & terminal lock
        draft = _mk_mou(
            tenant_id=tid,
            company_id=cid,
            status=MouStatus.DRAFT,
            signed_document_id=None,
            end_date=date(2026, 12, 31),
        )
        with (
            patch(
                "apps.industryops.services.mous.require_active_membership",
                return_value=tenant_scope.membership,
            ),
            patch(
                "apps.industryops.services.mous.get_mou_for_scope",
                return_value=draft,
            ),
            patch(
                "apps.industryops.services.mous.MouAgreement.objects.for_tenant",
                return_value=_fake_qs([]),
            ),
            patch(
                "apps.industryops.services.mous.validate_signed_mou_pdf_for_linking",
                return_value=rec,
            ),
            patch.object(MouAgreement, "save"),
            patch("apps.industryops.services.mous.MouStatusHistory.objects.create"),
            patch(
                "apps.industryops.services.mous.AuditService.log_tenant_event"
            ) as aud_mock,
        ):
            activated = update_mou(
                tenant_id=tid,
                mou_id=draft.id,
                scope=tenant_scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
                reference_number="MOU-ACTIVATED",
                title="Activated Agreement",
                scope_summary="Full scope",
                start_date=date(2026, 2, 1),
                signed_document_id=rec.id,
                signed_document_provided=True,
                status=MouStatus.ACTIVE,
                renewal_status=MouRenewalStatus.IN_RENEWAL,
            )
            assert activated.status == MouStatus.ACTIVE
            assert aud_mock.call_count == 2

            term = update_mou(
                tenant_id=tid,
                mou_id=activated.id,
                scope=tenant_scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
                status=MouStatus.TERMINATED,
                remarks="Ended mutually",
            )
            assert term.status == MouStatus.TERMINATED

            # No-op on DRAFT & terminal lock on TERMINATED
            with pytest.raises(InvalidStateTransitionError):
                update_mou(
                    tenant_id=tid,
                    mou_id=term.id,
                    scope=tenant_scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    title="Attempt mutate terminal",
                )

        # Cannot detach signed PDF from ACTIVE MoU
        active_with_pdf = _mk_mou(
            tenant_id=tid, status=MouStatus.ACTIVE, signed_document_id=rec.id
        )
        with (
            patch(
                "apps.industryops.services.mous.require_active_membership",
                return_value=tenant_scope.membership,
            ),
            patch(
                "apps.industryops.services.mous.get_mou_for_scope",
                return_value=active_with_pdf,
            ),
            pytest.raises(ValidationDomainError, match="detach"),
        ):
            update_mou(
                tenant_id=tid,
                mou_id=active_with_pdf.id,
                scope=tenant_scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
                signed_document_id=None,
                signed_document_provided=True,
            )

        # DEPARTMENT & OWNED_ONLY queryset filters + hierarchy auto-defaulting
        qs_mock = MagicMock()
        qs_mock.filter.return_value = qs_mock
        filter_mous_by_scope(tenant_id=tid, queryset=qs_mock, scope=dept_scope)
        filter_mous_by_scope(tenant_id=tid, queryset=qs_mock, scope=owned_scope)
        with (
            patch(
                "apps.industryops.services.access.Department.objects.for_tenant",
                return_value=_fake_qs([SimpleNamespace(id=d1, campus_id=c1)]),
            ),
            patch(
                "apps.industryops.services.access.Campus.objects.for_tenant",
                return_value=_fake_qs([SimpleNamespace(id=c1)]),
            ),
        ):
            auto_c, auto_d = resolve_and_validate_mou_hierarchy(
                tenant_id=tid,
                campus_id=None,
                department_id=None,
                scope=dept_scope,
                auto_default_from_scope=True,
            )
            assert (auto_c, auto_d) == (c1, d1)

        # RBAC override evaluator honors GRANT & strips DENY
        m_role, m_grant, m_deny = generate_uuid7(), generate_uuid7(), generate_uuid7()
        r_id = generate_uuid7()
        with (
            patch(
                "apps.industryops.services.access.Role.objects.filter",
                return_value=_fake_qs([r_id]),
            ),
            patch(
                "apps.industryops.services.access.RolePermission.objects.filter",
                return_value=_fake_qs([(r_id, "industryops.mous.manage")]),
            ),
            patch(
                "apps.industryops.services.access.MembershipRole.objects.filter",
                return_value=_fake_qs([(m_role, r_id), (m_deny, r_id)]),
            ),
            patch(
                "apps.industryops.services.access.MembershipPermission.objects.filter",
                side_effect=[
                    _fake_qs([(m_grant, "industryops.mous.manage")]),
                    _fake_qs([(m_deny, "industryops.mous.manage")]),
                ],
            ),
        ):
            resolved_ids = resolve_industryops_members_with_any_permission(
                tenant_id=tid,
                membership_ids={m_role, m_grant, m_deny},
                permission_codes=MOU_WRITE_PERMISSIONS,
            )
            assert resolved_ids == {m_role, m_grant}

        # Bound-tenant run_daily_mou_expiry_sweep exercises single-tenant branch
        with (
            patch(
                "apps.industryops.services.mous.resolve_tenant_local_today",
                return_value=date(2026, 6, 1),
            ),
            patch(
                "apps.industryops.services.mous._sweep_tenant_mou_expiry",
                return_value=(1, 0, 1, 2, 0),
            ),
        ):
            single_res = run_daily_mou_expiry_sweep(as_of_date=date(2026, 6, 1))
            assert single_res["tenants_scanned"] == 1
            assert single_res["deduplicated_skipped"] == 2


def test_m63_signed_pdf_magic_bytes_mime_extension_and_truncation() -> None:
    """Verify signed PDF pipeline rejects spoofed, mismatched-MIME, & truncated PDFs."""
    # 1. Header magic-byte validation rejects truncated/malformed/spoofed headers
    assert verify_magic_bytes(".pdf", b"%PDF-1.4\n")[0] is True
    assert verify_magic_bytes(".pdf", b"%PDF-2.0\n%bin")[0] is True
    for bad_header in (
        b"",
        b"%PDF-",
        b"%PDF-1",
        b"%PDF-1.",
        b"%PDF-1.4",
        b"%PDF-9.9\n",
        b"%PDF-not-a-pdf\n",
        b"MZ\x90\x00%PDF-1.7\n",
        b"\x89PNG\r\n\x1a\n%PDF-1.7\n",
        b"PK\x03\x04doc",
        b"<svg onload=alert(1)>",
        b"Plain ASCII text renamed to pdf",
    ):
        assert verify_magic_bytes(".pdf", bad_header)[0] is False

    # 2. Strict PDF stream validation rejects truncated & non-object spoofed streams
    valid_pdf = b"%PDF-1.4\n1 0 obj\n<< /Title (MoU) >>\nendobj\ntrailer\n<<>>\n%%EOF\n"
    ok_valid, msg_valid, sz_valid, sha_valid = inspect_stream_and_checksum(
        io.BytesIO(valid_pdf),
        extension=".pdf",
        max_bytes=1024 * 1024,
        require_complete_pdf=True,
    )
    assert ok_valid is True, msg_valid
    assert sz_valid == len(valid_pdf)
    assert len(sha_valid) == 64

    for malformed_stream in (
        b"%PDF-1.4\nrenamed text without objects or eof",
        b"%PDF-1.4\nfake body\n%%EOF\n",
        b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog",
        b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n",
        b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n2 0 obj\n<< /Broken",
        b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\ntruncated incremental bytes",
    ):
        bad_ok, _, _, _ = inspect_stream_and_checksum(
            io.BytesIO(malformed_stream),
            extension=".pdf",
            max_bytes=1024 * 1024,
            require_complete_pdf=True,
        )
        assert bad_ok is False

    # 3. End-to-end confirm_uploaded_document pipeline for MoU signed PDFs
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    mou_id = generate_uuid7()
    mou_perms = frozenset({"industryops.mous.manage", "industryops.companies.view"})
    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )

    with (
        patch("apps.core.tenancy.active_tenant_id", return_value=tid),
        patch("apps.documents.services.active_tenant_id", return_value=tid),
        _mock_tenant_ctx(tid),
        patch(
            "apps.documents.services.resolve_subscription_state",
            return_value=None,
        ),
        patch(
            "apps.industryops.services.documents.require_active_membership",
            return_value=tenant_scope.membership,
        ),
        patch(
            "apps.industryops.services.documents.get_mou_for_scope",
            return_value=_mk_mou(tenant_id=tid, mou_id=mou_id),
        ),
    ):
        # Reject bad extension (.docx) and bad MIME (image/png / text/plain) at presign
        for fname, mime in (
            ("agreement.docx", "application/pdf"),
            ("agreement.pdf.exe", "application/pdf"),
            ("noext", "application/pdf"),
            ("agreement.pdf", "text/plain"),
            ("agreement.pdf", "image/png"),
            ("agreement.pdf", "application/octet-stream"),
        ):
            with pytest.raises(UnsupportedFileTypeError):
                create_mou_signed_document_upload_url(
                    tenant_id=tid,
                    mou_id=mou_id,
                    original_filename=fname,
                    mime_type=mime,
                    size_bytes=1024,
                    scope=tenant_scope,
                    caller_permissions=mou_perms,
                    uploaded_by_membership_id=mid,
                    actor_user_id=uid,
                )

        # Spoofed/malformed/truncated uploads and Content-Type mismatches fail closed
        for bad_name, bad_payload, s3_head in (
            (
                "renamed-exe.pdf",
                b"MZ\x90\x00not-a-pdf",
                {"ContentLength": 15, "ETag": "e1"},
            ),
            (
                "renamed-png.pdf",
                b"\x89PNG\r\n\x1a\nfake",
                {"ContentLength": 12, "ETag": "e2"},
            ),
            (
                "renamed-svg.pdf",
                b"<svg onload=alert(1)>",
                {"ContentLength": 21, "ETag": "e3"},
            ),
            (
                "truncated-header.pdf",
                b"%PDF-",
                {"ContentLength": 5, "ETag": "e4"},
            ),
            (
                "truncated-body.pdf",
                b"%PDF-1.4\n1 0 obj\n<< /Catalog",
                {"ContentLength": 28, "ETag": "e5"},
            ),
            (
                "no-eof.pdf",
                b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n",
                {"ContentLength": 29, "ETag": "e6"},
            ),
            (
                "truncated-stream-vs-head.pdf",
                valid_pdf,
                {"ContentLength": len(valid_pdf) + 200, "ETag": "e7"},
            ),
            (
                "wrong-s3-content-type.pdf",
                valid_pdf,
                {
                    "ContentLength": len(valid_pdf),
                    "ETag": "e8",
                    "ContentType": "text/plain",
                },
            ),
        ):
            pending_bad = _mk_pdf_record(
                tenant_id=tid,
                filename=bad_name,
                mime_type="application/pdf",
                upload_status=FileUploadStatus.PENDING_UPLOAD,
                scan_status=FileScanStatus.PENDING,
                uploaded_by_membership_id=mid,
            )
            pending_bad.size_bytes = len(bad_payload)
            s3_bad = MagicMock()
            s3_bad.head_object.return_value = s3_head
            s3_bad.get_object.return_value = {
                "Body": io.BytesIO(bad_payload),
                "ETag": s3_head["ETag"],
            }
            with (
                patch(
                    "apps.documents.services._MODULE_DOCUMENT_AUTHORIZERS",
                    {DocumentModule.INDUSTRYOPS: authorize_industryops_document_access},
                ),
                patch(
                    "apps.documents.services._require_configured_s3",
                    return_value=(s3_bad, "bucket-labops"),
                ),
                patch(
                    "apps.documents.services.get_object_storage_config",
                    return_value=SimpleNamespace(is_configured=True, bucket_name="bkt"),
                ),
                patch("apps.documents.services.create_s3_client", return_value=s3_bad),
                patch("apps.documents.services.FileRecord.objects") as mock_fr,
                patch.object(pending_bad, "save"),
                patch("apps.documents.services.AuditService.log_tenant_event"),
                pytest.raises(UnsupportedFileTypeError),
            ):
                mock_fr.filter.return_value.first.return_value = pending_bad
                confirm_uploaded_document(
                    tenant_id=tid,
                    file_record_id=pending_bad.id,
                    caller_membership_id=mid,
                    caller_permissions=mou_perms,
                    caller_scope=tenant_scope,
                    actor_user_id=uid,
                )
            assert pending_bad.upload_status == FileUploadStatus.QUARANTINED
            assert pending_bad.scan_status == FileScanStatus.INFECTED

        # Quarantined record cannot link to an MoU
        quarantined_zero = _mk_pdf_record(
            tenant_id=tid,
            upload_status=FileUploadStatus.QUARANTINED,
            scan_status=FileScanStatus.INFECTED,
        )
        with (
            patch(
                "apps.industryops.services.documents.FileRecord.objects.for_tenant",
                return_value=_fake_qs([quarantined_zero]),
            ),
            pytest.raises(LabOpsAPIError) as exc_q,
        ):
            validate_signed_mou_pdf_for_linking(
                tenant_id=tid,
                file_record_id=quarantined_zero.id,
                scope=tenant_scope,
                caller_membership_id=mid,
            )
        assert exc_q.value.status_code == 403

        # Valid complete PDF confirms cleanly to AVAILABLE
        pending_ok = _mk_pdf_record(
            tenant_id=tid,
            filename="EXECUTED_MOU.PDF",
            mime_type="application/pdf",
            upload_status=FileUploadStatus.PENDING_UPLOAD,
            scan_status=FileScanStatus.PENDING,
            uploaded_by_membership_id=mid,
        )
        pending_ok.size_bytes = len(valid_pdf)
        s3_ok = MagicMock()
        s3_ok.head_object.return_value = {
            "ContentLength": len(valid_pdf),
            "ETag": "etag-ok",
            "ContentType": "application/pdf",
        }
        s3_ok.get_object.return_value = {
            "Body": io.BytesIO(valid_pdf),
            "ETag": "etag-ok",
        }
        with (
            override_settings(MALWARE_SCAN_ENABLED=False),
            patch(
                "apps.documents.services._MODULE_DOCUMENT_AUTHORIZERS",
                {DocumentModule.INDUSTRYOPS: authorize_industryops_document_access},
            ),
            patch(
                "apps.documents.services._require_configured_s3",
                return_value=(s3_ok, "bucket-labops"),
            ),
            patch("apps.documents.services.assert_entitlement_quota"),
            patch("apps.documents.services.FileRecord.objects") as mock_fr,
            patch.object(pending_ok, "save"),
            patch("apps.documents.services.AuditService.log_tenant_event"),
        ):
            mock_fr.filter.return_value.first.return_value = pending_ok
            lock_qs = mock_fr.select_for_update.return_value
            lock_qs.filter.return_value.first.return_value = pending_ok
            confirmed = confirm_uploaded_document(
                tenant_id=tid,
                file_record_id=pending_ok.id,
                caller_membership_id=mid,
                caller_permissions=mou_perms,
                caller_scope=tenant_scope,
                actor_user_id=uid,
            )
        assert confirmed.upload_status == FileUploadStatus.AVAILABLE
        assert len(confirmed.sha256_checksum) == 64
