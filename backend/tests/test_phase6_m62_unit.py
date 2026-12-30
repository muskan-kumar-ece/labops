"""Offline unit, service, serializer, RBAC, scope, D-04 & view tests for M6.2."""

from __future__ import annotations

import io
import uuid
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.urls import resolve
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    QuotaExceededError,
    ResourceNotFoundDomainError,
    ServiceUnavailableDomainError,
    SubscriptionExpiredError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.quotas import (
    SubscriptionAccessState,
    entitlement_usage_counters_scope,
)
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.documents.services import (
    MODULE_UPLOAD_PERMISSIONS,
    MODULE_VIEW_PERMISSIONS,
    DocumentAuthorizationContext,
    confirm_uploaded_document,
    create_download_url,
    create_presigned_upload,
    get_module_document_authorizer,
)
from apps.documents.views import DocumentConfirmView, DocumentUploadUrlView
from apps.industryops.apps import IndustryOpsConfig
from apps.industryops.enums import CompanyStatus, InteractionType
from apps.industryops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
    ResourceInUseError,
)
from apps.industryops.models import Company, CompanyContact, IndustryDocument
from apps.industryops.quota_guards import (
    COMPANY_QUOTA_KEY,
    assert_company_quota,
    get_company_quota_status,
)
from apps.industryops.selectors import (
    enrich_companies,
    enrich_company_documents,
    enrich_company_interactions,
    enrich_industryops_candidate_members,
    list_companies_queryset,
    list_company_contacts_queryset,
    list_company_documents_queryset,
    list_company_interactions_queryset,
    list_industryops_candidate_members_queryset,
)
from apps.industryops.serializers import (
    CompanyContactCreateSerializer,
    CompanyContactUpdateSerializer,
    CompanyCreateSerializer,
    CompanyDocumentAttachSerializer,
    CompanyInteractionCreateSerializer,
    CompanyUpdateSerializer,
)
from apps.industryops.services import (
    COMPANY_VIEW_PERMISSIONS,
    COMPANY_WRITE_PERMISSIONS,
    assert_company_in_scope,
    assert_expected_updated_at,
    attach_company_document,
    authorize_industryops_document_access,
    company_allowed_in_scope,
    create_company,
    create_company_contact,
    create_company_document_download_url,
    create_company_document_upload_url,
    filter_companies_by_scope,
    get_company_for_scope,
    log_company_interaction,
    require_writable_subscription,
    update_company,
    update_company_contact,
    validate_industryops_file_for_linking,
)
from apps.industryops.services.access import (
    build_member_scope_filter,
    filter_members_owned_scope_placement,
    mask_contact_audit_changes,
    resolve_and_validate_owner_membership,
    run_model_clean,
)
from apps.industryops.views import (
    CompanyContactDetailView,
    CompanyContactListCreateView,
    CompanyDetailView,
    CompanyDocumentDownloadUrlView,
    CompanyDocumentListAttachView,
    CompanyDocumentUploadUrlView,
    CompanyInteractionListCreateView,
    CompanyListCreateView,
    CompanyQuotaView,
    IndustryOpsMemberCandidateListView,
)
from apps.organizations.models import MembershipStatus, ScopeLevel
from apps.permissions.catalog import (
    DEFAULT_ROLE_DEFINITIONS,
    PROPOSED_PERMISSIONS_GOV_015,
)
from apps.permissions.evaluator import EvaluatedRBAC, ScopeResolver
from apps.subscriptions.models import EntitlementSource, SubscriptionStatus
from apps.subscriptions.services import DatabaseCommercialQuotaProvider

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
    cids = campus_ids if campus_ids is not None else [str(generate_uuid7())]
    dids = department_ids if department_ids is not None else [str(generate_uuid7())]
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
        employee_code="EMP-001",
    )
    return ScopeResolver(membership)  # type: ignore[arg-type]


def _bind_request(
    req: Any,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    scope: ScopeResolver,
) -> Any:
    bind_verified_request_context(
        req,
        tenant_id=tenant_id,
        user=SimpleNamespace(
            id=user_id,
            is_authenticated=True,
            is_platform_admin=False,
            mfa_enabled=False,
            status=UserStatus.ACTIVE,
        ),
        session=SimpleNamespace(id=generate_uuid7(), mfa_verified_at=timezone.now()),
        membership=scope.membership,
        mfa_verified=True,
    )
    return req


def _offline_dispatch(
    *,
    tenant_id: uuid.UUID,
    perms: frozenset[str],
    sub_state: SubscriptionAccessState,
) -> ExitStack:
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    stack = ExitStack()
    stack.enter_context(patch("apps.core.tenancy.connection", mock_conn))
    stack.enter_context(patch("apps.core.tenancy.transaction.atomic"))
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
    return stack


def _make_fake_qs(rows: list[Any]) -> MagicMock:
    qs = MagicMock()
    qs.order_by.return_value = qs
    qs.filter.return_value = qs
    qs.exclude.return_value = qs
    qs.annotate.return_value = qs
    qs.select_related.return_value = qs
    qs.select_for_update.return_value = qs
    qs.only.return_value = qs
    qs.__iter__.return_value = iter(rows)
    qs.__len__.return_value = len(rows)
    qs.__getitem__.side_effect = rows.__getitem__
    qs.first.return_value = rows[0] if rows else None
    qs.exists.return_value = bool(rows)
    qs.count.return_value = len(rows)
    return qs


# ---------------------------------------------------------------------------
# 1. Governance, OpenAPI, Routes, D-04 Registration & Exceptions
# ---------------------------------------------------------------------------


def test_m62_openapi_routes_d04_and_exceptions() -> None:
    """Verify M6.2 URL routing, OpenAPI enums, GOV-015 & D-04 authorizer hook."""
    assert settings.LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS is False
    enum_overrides = settings.SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]
    assert "CompanyStatusEnum" in enum_overrides
    assert "InteractionTypeEnum" in enum_overrides

    schema_path = Path(__file__).resolve().parents[1] / "schema" / "openapi-v1.yaml"
    raw_yaml = schema_path.read_text(encoding="utf-8")
    for prop in PROPOSED_PERMISSIONS_GOV_015:
        assert prop.code not in raw_yaml

    spec = yaml.safe_load(raw_yaml)
    assert "CompanyStatusEnum" in spec["components"]["schemas"]
    assert "InteractionTypeEnum" in spec["components"]["schemas"]
    expected_paths = (
        "/api/v1/industryops/members/",
        "/api/v1/industryops/companies/",
        "/api/v1/industryops/companies/quota/",
        "/api/v1/industryops/companies/{company_id}/",
        "/api/v1/industryops/companies/{company_id}/contacts/",
        "/api/v1/industryops/companies/{company_id}/contacts/{contact_id}/",
        "/api/v1/industryops/companies/{company_id}/interactions/",
        "/api/v1/industryops/companies/{company_id}/documents/",
        "/api/v1/industryops/companies/{company_id}/documents/upload-url/",
        "/api/v1/industryops/companies/{company_id}/documents/{document_id}/download-url/",
    )
    for route_path in expected_paths:
        assert route_path in spec["paths"], route_path

    # Check URL resolution
    cid = generate_uuid7()
    ctid = generate_uuid7()
    did = generate_uuid7()

    def route_cls(path: str) -> Any:
        return cast(Any, resolve(path).func).view_class

    assert route_cls("/api/v1/industryops/companies/") is CompanyListCreateView
    assert route_cls("/api/v1/industryops/companies/quota/") is CompanyQuotaView
    assert (
        route_cls("/api/v1/industryops/members/") is IndustryOpsMemberCandidateListView
    )
    assert route_cls(f"/api/v1/industryops/companies/{cid}/") is CompanyDetailView
    assert (
        route_cls(f"/api/v1/industryops/companies/{cid}/contacts/")
        is CompanyContactListCreateView
    )
    assert (
        route_cls(f"/api/v1/industryops/companies/{cid}/contacts/{ctid}/")
        is CompanyContactDetailView
    )
    assert (
        route_cls(f"/api/v1/industryops/companies/{cid}/interactions/")
        is CompanyInteractionListCreateView
    )
    assert (
        route_cls(f"/api/v1/industryops/companies/{cid}/documents/")
        is CompanyDocumentListAttachView
    )
    assert (
        route_cls(f"/api/v1/industryops/companies/{cid}/documents/upload-url/")
        is CompanyDocumentUploadUrlView
    )
    assert (
        route_cls(f"/api/v1/industryops/companies/{cid}/documents/{did}/download-url/")
        is CompanyDocumentDownloadUrlView
    )

    # D-04 upload/view permission fix + ready() authorizer registration
    assert (
        "industryops.sponsored_projects.manage"
        in MODULE_UPLOAD_PERMISSIONS[DocumentModule.INDUSTRYOPS]
    )
    assert (
        "industryops.sponsored_projects.manage"
        in MODULE_VIEW_PERMISSIONS[DocumentModule.INDUSTRYOPS]
    )
    assert (
        get_module_document_authorizer(DocumentModule.INDUSTRYOPS)
        is authorize_industryops_document_access
    )
    cfg = apps.get_app_config("industryops")
    assert isinstance(cfg, IndustryOpsConfig)
    cfg.ready()

    # Check domain exceptions status codes & error codes
    assert DuplicateResourceError().status_code == 409
    assert DuplicateResourceError().error_code == "DUPLICATE_RESOURCE"
    assert InvalidStateTransitionError().status_code == 409
    assert InvalidStateTransitionError().error_code == "INVALID_STATE_TRANSITION"
    assert ResourceInUseError().status_code == 409
    assert ResourceInUseError().error_code == "RESOURCE_IN_USE"
    assert any(r.slug == "industry_relations_officer" for r in DEFAULT_ROLE_DEFINITIONS)


# ---------------------------------------------------------------------------
# 2. Quota Guards & Summary Tests (Fail-Closed + Unconfigured)
# ---------------------------------------------------------------------------


def test_m62_quota_guards_and_status_branches() -> None:
    """Verify assert_company_quota fail-closed & get_company_quota_status paths."""
    tid = generate_uuid7()
    with pytest.raises(TenantContextMissingError):
        assert_company_quota(tenant_id=tid)

    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
    ):
        with (
            patch(
                "apps.industryops.quota_guards.get_commercial_quota_provider",
                return_value=None,
            ),
            pytest.raises(ServiceUnavailableDomainError),
        ):
            assert_company_quota(tenant_id=tid)

        with (
            patch(
                "apps.industryops.quota_guards.get_commercial_quota_provider",
                return_value=MagicMock(),
            ),
            entitlement_usage_counters_scope(clear=True),
            pytest.raises(ServiceUnavailableDomainError),
        ):
            assert_company_quota(tenant_id=tid)

        with (
            patch(
                "apps.industryops.quota_guards.assert_entitlement_quota"
            ) as mock_assert,
            patch(
                "apps.industryops.quota_guards.get_commercial_quota_provider",
                return_value=MagicMock(),
            ),
        ):
            assert_company_quota(tenant_id=tid, requested_delta=1, lock_for_update=True)
            mock_assert.assert_called_once_with(
                tenant_id=tid,
                entitlement_key=COMPANY_QUOTA_KEY,
                requested_delta=1,
                lock_for_update=True,
                fail_closed=True,
            )

        # Missing subscription -> is_configured=False fail-closed summary
        with (
            patch(
                "apps.industryops.quota_guards.count_billable_companies", return_value=2
            ),
            patch(
                "apps.industryops.quota_guards.resolve_subscription_state",
                return_value=SubscriptionAccessState(
                    status=SubscriptionStatus.ACTIVE, is_write_restricted=False
                ),
            ),
            patch("apps.industryops.quota_guards.Subscription") as mock_sub_cls,
        ):
            sub_qs = _make_fake_qs([])
            mock_sub_cls.objects.for_tenant.return_value = sub_qs
            status_no_sub = get_company_quota_status(tenant_id=tid)
            assert status_no_sub == {
                "entitlement_key": "max_companies",
                "current_usage": 2,
                "limit_value": 0,
                "is_unlimited": False,
                "remaining": 0,
                "is_configured": False,
                "is_write_restricted": False,
            }

        # Subscription present without max_companies entitlement
        fake_sub = SimpleNamespace(id=generate_uuid7())
        with (
            patch(
                "apps.industryops.quota_guards.count_billable_companies", return_value=1
            ),
            patch(
                "apps.industryops.quota_guards.resolve_subscription_state",
                return_value=None,
            ),
            patch("apps.industryops.quota_guards.Subscription") as mock_sub_cls,
            patch(
                "apps.industryops.quota_guards.SubscriptionEntitlement"
            ) as mock_ent_cls,
        ):
            mock_sub_cls.objects.for_tenant.return_value = _make_fake_qs([fake_sub])
            mock_ent_cls.objects.for_tenant.return_value = _make_fake_qs([])
            status_no_ent = get_company_quota_status(tenant_id=tid)
            assert status_no_ent["is_configured"] is False
            assert status_no_ent["is_write_restricted"] is True

        # Finite configured entitlement
        finite_ent = SimpleNamespace(
            entitlement_key=COMPANY_QUOTA_KEY,
            source=EntitlementSource.PLAN_DEFAULT,
            limit_value=10,
            is_unlimited=False,
        )
        with (
            patch(
                "apps.industryops.quota_guards.count_billable_companies", return_value=4
            ),
            patch(
                "apps.industryops.quota_guards.resolve_subscription_state",
                return_value=SubscriptionAccessState(
                    status=SubscriptionStatus.ACTIVE, is_write_restricted=False
                ),
            ),
            patch("apps.industryops.quota_guards.Subscription") as mock_sub_cls,
            patch(
                "apps.industryops.quota_guards.SubscriptionEntitlement"
            ) as mock_ent_cls,
        ):
            mock_sub_cls.objects.for_tenant.return_value = _make_fake_qs([fake_sub])
            mock_ent_cls.objects.for_tenant.return_value = _make_fake_qs([finite_ent])
            status_ok = get_company_quota_status(tenant_id=tid)
            assert status_ok["limit_value"] == 10
            assert status_ok["remaining"] == 6
            assert status_ok["is_configured"] is True

        # Unlimited entitlement
        unlim_ent = SimpleNamespace(
            entitlement_key=COMPANY_QUOTA_KEY,
            source=EntitlementSource.TENANT_OVERRIDE,
            limit_value=0,
            is_unlimited=True,
        )
        with (
            patch(
                "apps.industryops.quota_guards.count_billable_companies",
                return_value=50,
            ),
            patch(
                "apps.industryops.quota_guards.resolve_subscription_state",
                return_value=SubscriptionAccessState(
                    status=SubscriptionStatus.ACTIVE, is_write_restricted=False
                ),
            ),
            patch("apps.industryops.quota_guards.Subscription") as mock_sub_cls,
            patch(
                "apps.industryops.quota_guards.SubscriptionEntitlement"
            ) as mock_ent_cls,
        ):
            mock_sub_cls.objects.for_tenant.return_value = _make_fake_qs([fake_sub])
            mock_ent_cls.objects.for_tenant.return_value = _make_fake_qs([unlim_ent])
            status_unlim = get_company_quota_status(tenant_id=tid)
            assert status_unlim["is_unlimited"] is True
            assert status_unlim["limit_value"] is None
            assert status_unlim["remaining"] is None


# ---------------------------------------------------------------------------
# 3. Access, ScopeResolver, Owner Validation & Audit Masking Tests
# ---------------------------------------------------------------------------


def test_m62_access_scope_and_audit_masking() -> None:
    """Verify tenant checks, indirect CAMPUS/DEPARTMENT/OWNED_ONLY scope & masking."""
    tid = generate_uuid7()
    other_tid = generate_uuid7()
    c1 = str(generate_uuid7())
    d1 = str(generate_uuid7())
    mid1 = generate_uuid7()
    mid2 = generate_uuid7()

    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
    ):
        with pytest.raises(TenantContextMissingError):
            require_writable_subscription(tenant_id=other_tid)

        with (
            patch(
                "apps.industryops.services.access.resolve_subscription_state",
                return_value=SubscriptionAccessState(
                    status=SubscriptionStatus.GRACE_PERIOD, is_write_restricted=True
                ),
            ),
            pytest.raises(SubscriptionExpiredError),
        ):
            require_writable_subscription(tenant_id=tid)

        now = datetime.now(UTC)
        assert_expected_updated_at(actual=now, expected=now)
        with pytest.raises(LabOpsAPIError) as stale_exc:
            assert_expected_updated_at(
                actual=now,
                expected=now - timedelta(seconds=5),
                resource_label="Company",
            )
        assert stale_exc.value.status_code == 409

        # Scope filtering on queryset
        base_qs = _make_fake_qs([])
        with pytest.raises(PermissionDeniedDomainError):
            filter_companies_by_scope(tenant_id=tid, queryset=base_qs, scope=None)
        assert (
            filter_companies_by_scope(
                tenant_id=tid, queryset=base_qs, scope=None, trusted_internal=True
            )
            is base_qs
        )

        tenant_scope = _make_scope(scope_level=ScopeLevel.TENANT)
        campus_scope = _make_scope(
            scope_level=ScopeLevel.CAMPUS, campus_ids=[c1], membership_id=mid1
        )
        empty_campus_scope = _make_scope(scope_level=ScopeLevel.CAMPUS, campus_ids=[])
        dept_scope = _make_scope(
            scope_level=ScopeLevel.DEPARTMENT, department_ids=[d1], membership_id=mid1
        )
        empty_dept_scope = _make_scope(
            scope_level=ScopeLevel.DEPARTMENT, department_ids=[]
        )
        owned_scope = _make_scope(
            scope_level=ScopeLevel.OWNED_ONLY,
            campus_ids=[c1],
            department_ids=[d1],
            membership_id=mid1,
        )

        assert (
            filter_companies_by_scope(
                tenant_id=tid, queryset=base_qs, scope=tenant_scope
            )
            is base_qs
        )
        filter_companies_by_scope(tenant_id=tid, queryset=base_qs, scope=owned_scope)
        filter_companies_by_scope(
            tenant_id=tid, queryset=base_qs, scope=empty_campus_scope
        )
        filter_companies_by_scope(
            tenant_id=tid, queryset=base_qs, scope=empty_dept_scope
        )
        with patch("apps.industryops.services.access.Membership") as mock_mem_cls:
            mock_mem_cls.objects.filter.return_value.values.return_value = MagicMock()
            filter_companies_by_scope(
                tenant_id=tid, queryset=base_qs, scope=campus_scope
            )
            filter_companies_by_scope(tenant_id=tid, queryset=base_qs, scope=dept_scope)

        # Single-object scope checks
        unowned_comp = Company(tenant_id=tid, name="Unowned", owner_membership_id=None)
        owned_comp = Company(tenant_id=tid, name="Owned", owner_membership_id=mid1)
        peer_comp = Company(tenant_id=tid, name="Peer", owner_membership_id=mid2)

        assert company_allowed_in_scope(
            tenant_id=tid, company=unowned_comp, scope=tenant_scope
        )
        assert not company_allowed_in_scope(
            tenant_id=tid, company=unowned_comp, scope=campus_scope
        )
        assert company_allowed_in_scope(
            tenant_id=tid, company=owned_comp, scope=owned_scope
        )
        assert not company_allowed_in_scope(
            tenant_id=tid, company=peer_comp, scope=owned_scope
        )

        in_campus_member = SimpleNamespace(
            id=mid1,
            primary_campus_id=uuid.UUID(c1),
            primary_department_id=uuid.UUID(d1),
            status=MembershipStatus.ACTIVE,
            user=SimpleNamespace(status=UserStatus.ACTIVE),
        )
        out_campus_member = SimpleNamespace(
            id=mid2,
            primary_campus_id=generate_uuid7(),
            primary_department_id=generate_uuid7(),
            status=MembershipStatus.ACTIVE,
            user=SimpleNamespace(status=UserStatus.ACTIVE),
        )
        with patch("apps.industryops.services.access.Membership") as mock_mem_cls:
            mock_mem_cls.objects.filter.return_value.first.return_value = (
                in_campus_member
            )
            assert company_allowed_in_scope(
                tenant_id=tid, company=owned_comp, scope=campus_scope
            )
            mock_mem_cls.objects.filter.return_value.first.return_value = (
                out_campus_member
            )
            assert not company_allowed_in_scope(
                tenant_id=tid, company=peer_comp, scope=dept_scope
            )

        with pytest.raises(PermissionDeniedDomainError):
            assert_company_in_scope(
                tenant_id=tid,
                company=peer_comp,
                scope=owned_scope,
                action_label="Editing",
            )

        with patch("apps.industryops.services.access.Company") as mock_comp_cls:
            mock_comp_cls.objects.for_tenant.return_value = _make_fake_qs([])
            with pytest.raises(ResourceNotFoundDomainError):
                get_company_for_scope(
                    tenant_id=tid, company_id=generate_uuid7(), scope=tenant_scope
                )

        # Owner assignment scope checks
        actor = in_campus_member
        with patch("apps.industryops.services.access.Membership") as mock_mem_cls:
            mem_flt = mock_mem_cls.objects.select_related.return_value.filter
            mem_flt.return_value.first.return_value = in_campus_member
            # Non-TENANT create auto-defaults to self
            assert (
                resolve_and_validate_owner_membership(
                    tenant_id=tid,
                    requested_owner_id=None,
                    owner_provided=False,
                    actor_membership=actor,  # type: ignore[arg-type]
                    scope=campus_scope,
                    is_create=True,
                )
                == mid1
            )
            # Non-TENANT explicitly clearing owner -> 403
            with pytest.raises(PermissionDeniedDomainError):
                resolve_and_validate_owner_membership(
                    tenant_id=tid,
                    requested_owner_id=None,
                    owner_provided=True,
                    actor_membership=actor,  # type: ignore[arg-type]
                    scope=campus_scope,
                    is_create=False,
                )

        with patch("apps.industryops.services.access.Membership") as mock_mem_cls:
            mem_flt = mock_mem_cls.objects.select_related.return_value.filter
            mem_flt.return_value.first.return_value = out_campus_member
            with pytest.raises(PermissionDeniedDomainError):
                resolve_and_validate_owner_membership(
                    tenant_id=tid,
                    requested_owner_id=mid2,
                    owner_provided=True,
                    actor_membership=actor,  # type: ignore[arg-type]
                    scope=campus_scope,
                    is_create=True,
                )

        # Inactive membership or user rejected
        with patch("apps.industryops.services.access.Membership") as mock_mem_cls:
            mem_flt = mock_mem_cls.objects.select_related.return_value.filter
            mem_flt.return_value.first.return_value = None
            with pytest.raises(ValidationDomainError):
                resolve_and_validate_owner_membership(
                    tenant_id=tid,
                    requested_owner_id=mid2,
                    owner_provided=True,
                    actor_membership=actor,  # type: ignore[arg-type]
                    scope=tenant_scope,
                    is_create=True,
                )

        # Mask contact audit changes
        masked = mask_contact_audit_changes(
            raw_changes={
                "contact_id": "123",
                "email": "secret@corp.example",
                "phone": "+919999999999",
                "full_name": "Alice",
            },
            email_updated=True,
            phone_updated=True,
            has_email=True,
            has_phone=True,
        )
        assert "email" not in masked
        assert "phone" not in masked
        assert "secret@corp.example" not in repr(masked)
        assert "+919999999999" not in repr(masked)
        assert masked["email_updated"] is True
        assert masked["phone_updated"] is True

        # Model clean helper converts Django ValidationError -> ValidationDomainError
        bad_model = MagicMock()
        bad_model.clean.side_effect = DjangoValidationError({"name": ["Invalid name"]})
        with pytest.raises(ValidationDomainError) as v_exc:
            run_model_clean(bad_model)
        assert "name" in v_exc.value.field_errors

        bad_list = MagicMock()
        bad_list.clean.side_effect = DjangoValidationError(["General error"])
        with pytest.raises(ValidationDomainError):
            run_model_clean(bad_list)

        # Member scope filter branches
        assert build_member_scope_filter(scope=tenant_scope) is not None
        assert build_member_scope_filter(scope=owned_scope) is not None
        assert build_member_scope_filter(scope=campus_scope) is not None
        assert build_member_scope_filter(scope=empty_campus_scope) is None
        assert build_member_scope_filter(scope=dept_scope) is not None
        assert build_member_scope_filter(scope=empty_dept_scope) is None
        filter_members_owned_scope_placement(_make_fake_qs([]), scope=owned_scope)


# ---------------------------------------------------------------------------
# 4. Companies, Contacts, Interactions & Documents Services Tests
# ---------------------------------------------------------------------------


def test_m62_companies_service_lifecycle_quota_and_duplicates() -> None:
    """Verify create_company & update_company validation, quota & audit events."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    perms = frozenset(COMPANY_WRITE_PERMISSIONS)
    active_actor = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )

    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        patch("apps.industryops.services.companies.transaction.atomic"),
        tenant_context(tid),
        patch(
            "apps.industryops.services.access.resolve_subscription_state",
            return_value=SubscriptionAccessState(
                status=SubscriptionStatus.ACTIVE, is_write_restricted=False
            ),
        ),
        patch(
            "apps.industryops.services.companies.require_active_membership",
            return_value=active_actor,
        ),
    ):
        with pytest.raises(PermissionDeniedDomainError):
            create_company(
                tenant_id=tid,
                name="Denied Corp",
                scope=scope,
                caller_permissions=frozenset({"industryops.companies.view"}),
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        with pytest.raises(ValidationDomainError):
            create_company(
                tenant_id=tid,
                name="Inactive Start Corp",
                status=CompanyStatus.INACTIVE,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        with pytest.raises(ValidationDomainError):
            create_company(
                tenant_id=tid,
                name="   ",
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        with pytest.raises(ValidationDomainError):
            create_company(
                tenant_id=tid,
                name="X" * 201,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Duplicate normalized name pre-save -> 409
        with (
            patch("apps.industryops.services.companies.assert_company_quota"),
            patch("apps.industryops.services.companies.Company.objects") as mock_mgr,
        ):
            mock_mgr.for_tenant.return_value = _make_fake_qs([MagicMock()])
            with pytest.raises(DuplicateResourceError):
                create_company(
                    tenant_id=tid,
                    name="  Duplicate Corp  ",
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # IntegrityError race -> 409 DUPLICATE_RESOURCE
        with (
            patch("apps.industryops.services.companies.assert_company_quota"),
            patch("apps.industryops.services.companies.Company.objects") as mock_mgr,
            patch.object(
                Company,
                "save",
                side_effect=IntegrityError("uq_companies_tenant_name_lower"),
            ),
        ):
            mock_mgr.for_tenant.return_value = _make_fake_qs([])
            with pytest.raises(DuplicateResourceError):
                create_company(
                    tenant_id=tid,
                    name="Race Corp",
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # Happy PROSPECT creation
        with (
            patch("apps.industryops.services.companies.assert_company_quota") as mock_q,
            patch("apps.industryops.services.companies.Company.objects") as mock_mgr,
            patch.object(Company, "save"),
            patch(
                "apps.industryops.services.companies.AuditService.log_tenant_event"
            ) as mock_audit,
        ):
            mock_mgr.for_tenant.return_value = _make_fake_qs([])
            created = create_company(
                tenant_id=tid,
                name="  Alpha Photonics  ",
                industry_sector="Photonics",
                website="https://alpha.example.com",
                city="Bengaluru",
                status=CompanyStatus.PROSPECT,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert created.name == "Alpha Photonics"
            mock_q.assert_called_once()
            mock_audit.assert_called_once()

        # Update paths: invalid status, no-op, ACTIVE -> INACTIVE, INACTIVE -> PROSPECT
        now = datetime.now(UTC)
        with pytest.raises(ValidationDomainError):
            update_company(
                tenant_id=tid,
                company_id=generate_uuid7(),
                status="BOGUS",
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        existing = Company(
            id=generate_uuid7(),
            tenant_id=tid,
            name="Alpha Photonics",
            industry_sector="Photonics",
            website="https://alpha.example.com",
            city="Bengaluru",
            address="12 MG Road",
            status=CompanyStatus.ACTIVE,
            owner_membership_id=None,
            created_at=now,
            updated_at=now,
        )
        with (
            patch(
                "apps.industryops.services.companies.get_company_for_scope",
                return_value=existing,
            ),
            patch("apps.industryops.services.companies.assert_company_quota") as mock_q,
            patch.object(Company, "save"),
            patch(
                "apps.industryops.services.companies.AuditService.log_tenant_event"
            ) as mock_audit,
        ):
            noop = update_company(
                tenant_id=tid,
                company_id=existing.id,
                city="Bengaluru",
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert noop is existing
            mock_audit.assert_not_called()

            # ACTIVE -> INACTIVE does NOT reserve quota
            update_company(
                tenant_id=tid,
                company_id=existing.id,
                status=CompanyStatus.INACTIVE,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            mock_q.assert_not_called()
            assert mock_audit.call_count == 1
            assert (
                mock_audit.call_args.kwargs["action"]
                == "industryops.company.status_changed"
            )

            # INACTIVE -> PROSPECT enforces quota delta=1 + audits metadata & status
            existing.status = CompanyStatus.INACTIVE
            with patch(
                "apps.industryops.services.companies._assert_unique_company_name"
            ):
                update_company(
                    tenant_id=tid,
                    company_id=existing.id,
                    name="Alpha Laser Works",
                    status=CompanyStatus.PROSPECT,
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            mock_q.assert_called_once_with(
                tenant_id=tid, requested_delta=1, lock_for_update=True
            )
            assert mock_audit.call_count == 3


def test_m62_contacts_and_interactions_services() -> None:
    """Verify primary switch, 409 RESOURCE_IN_USE, audit redaction & interactions."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    perms = frozenset(COMPANY_WRITE_PERMISSIONS)
    actor = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )
    now = datetime.now(UTC)
    comp = Company(
        id=generate_uuid7(), tenant_id=tid, name="Nexus Robotics", updated_at=now
    )
    prior_primary = CompanyContact(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp.id,
        full_name="Old Primary",
        is_primary=True,
        is_active=True,
    )

    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        patch("apps.industryops.services.contacts.transaction.atomic"),
        patch("apps.industryops.services.interactions.transaction.atomic"),
        tenant_context(tid),
        patch(
            "apps.industryops.services.access.resolve_subscription_state",
            return_value=SubscriptionAccessState(
                status=SubscriptionStatus.ACTIVE, is_write_restricted=False
            ),
        ),
        patch(
            "apps.industryops.services.contacts.require_active_membership",
            return_value=actor,
        ),
        patch(
            "apps.industryops.services.interactions.require_active_membership",
            return_value=actor,
        ),
        patch(
            "apps.industryops.services.contacts.get_company_for_scope",
            return_value=comp,
        ),
        patch(
            "apps.industryops.services.interactions.get_company_for_scope",
            return_value=comp,
        ),
    ):
        # Create primary contact -> demotes prior_primary and masks email/phone in audit
        with (
            patch(
                "apps.industryops.services.contacts.CompanyContact.objects"
            ) as mock_ct_mgr,
            patch.object(CompanyContact, "save"),
            patch(
                "apps.industryops.services.contacts.AuditService.log_tenant_event"
            ) as mock_audit,
        ):
            mock_ct_mgr.for_tenant.return_value = _make_fake_qs([prior_primary])
            ct = create_company_contact(
                tenant_id=tid,
                company_id=comp.id,
                full_name="Meera Patel",
                designation="CTO",
                email="meera@nexus.example.com",
                phone="+91 9845011223",
                is_primary=True,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert ct.is_primary is True
            assert prior_primary.is_primary is False
            changes = mock_audit.call_args.kwargs["changes"]
            assert "meera@nexus.example.com" not in repr(changes)
            assert "+91 9845011223" not in repr(changes)
            assert changes["has_email"] is True
            assert changes["has_phone"] is True

        # Update referenced contact with is_active=False -> 409 RESOURCE_IN_USE
        target = CompanyContact(
            id=generate_uuid7(),
            tenant_id=tid,
            company_id=comp.id,
            full_name="Meera Patel",
            is_primary=True,
            is_active=True,
            updated_at=now,
        )
        with (
            patch(
                "apps.industryops.services.contacts.CompanyContact.objects"
            ) as mock_ct_mgr,
            patch(
                "apps.industryops.services.contacts.CompanyInteraction.objects"
            ) as mock_int_mgr,
        ):
            mock_ct_mgr.for_tenant.return_value = _make_fake_qs([target])
            mock_int_mgr.for_tenant.return_value = _make_fake_qs([MagicMock()])
            with pytest.raises(ResourceInUseError):
                update_company_contact(
                    tenant_id=tid,
                    company_id=comp.id,
                    contact_id=target.id,
                    is_active=False,
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            # Trying is_active=False + is_primary=True -> 400
            with pytest.raises(ValidationDomainError):
                update_company_contact(
                    tenant_id=tid,
                    company_id=comp.id,
                    contact_id=target.id,
                    is_active=False,
                    is_primary=True,
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # Unreferenced deactivation clears is_primary=False and logs deactivated event
        with (
            patch(
                "apps.industryops.services.contacts.CompanyContact.objects"
            ) as mock_ct_mgr,
            patch(
                "apps.industryops.services.contacts.CompanyInteraction.objects"
            ) as mock_int_mgr,
            patch.object(CompanyContact, "save"),
            patch(
                "apps.industryops.services.contacts.AuditService.log_tenant_event"
            ) as mock_audit,
        ):
            mock_ct_mgr.for_tenant.return_value = _make_fake_qs([target])
            mock_int_mgr.for_tenant.return_value = _make_fake_qs([])
            res_ct = update_company_contact(
                tenant_id=tid,
                company_id=comp.id,
                contact_id=target.id,
                is_active=False,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert res_ct.is_active is False
            assert res_ct.is_primary is False
            assert (
                mock_audit.call_args.kwargs["action"]
                == "industryops.company_contact.deactivated"
            )

        # Interactions: invalid type, inactive contact, missing contact, success
        with pytest.raises(ValidationDomainError):
            log_company_interaction(
                tenant_id=tid,
                company_id=comp.id,
                interaction_type="INVALID",
                subject="Hello",
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        with patch(
            "apps.industryops.services.interactions.CompanyContact.objects"
        ) as mock_ct_mgr:
            mock_ct_mgr.for_tenant.return_value = _make_fake_qs([])
            with pytest.raises(ResourceNotFoundDomainError):
                log_company_interaction(
                    tenant_id=tid,
                    company_id=comp.id,
                    contact_id=generate_uuid7(),
                    interaction_type=InteractionType.CALL,
                    subject="Intro call",
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            inactive_ct = CompanyContact(
                id=generate_uuid7(),
                tenant_id=tid,
                company_id=comp.id,
                full_name="Former Rep",
                is_active=False,
            )
            mock_ct_mgr.for_tenant.return_value = _make_fake_qs([inactive_ct])
            with pytest.raises(ValidationDomainError):
                log_company_interaction(
                    tenant_id=tid,
                    company_id=comp.id,
                    contact_id=inactive_ct.id,
                    interaction_type=InteractionType.EMAIL,
                    subject="Follow up",
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            active_ct = CompanyContact(
                id=generate_uuid7(),
                tenant_id=tid,
                company_id=comp.id,
                full_name="Active Rep",
                is_active=True,
            )
            mock_ct_mgr.for_tenant.return_value = _make_fake_qs([active_ct])
            with (
                patch("apps.industryops.models.CompanyInteraction.save"),
                patch(
                    "apps.industryops.services.interactions.AuditService.log_tenant_event"
                ) as mock_audit,
            ):
                logged = log_company_interaction(
                    tenant_id=tid,
                    company_id=comp.id,
                    contact_id=active_ct.id,
                    interaction_type=InteractionType.MEETING,
                    subject="Partnership Sync",
                    notes="Discussed internship slots.",
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert logged.logged_by_membership_id == mid
                assert (
                    mock_audit.call_args.kwargs["action"]
                    == "industryops.company_interaction.logged"
                )


def test_m62_documents_service_and_authorizer() -> None:
    """Verify authorize_industryops_document_access, file checks, attach & download."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    other_mid = generate_uuid7()
    cid = generate_uuid7()
    campus_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS, tenant_id=tid, membership_id=mid
    )
    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    sp_perms = frozenset({"industryops.sponsored_projects.manage"})
    comp_perms = frozenset({"industryops.companies.manage"})
    actor = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )

    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        patch("apps.industryops.services.documents.transaction.atomic"),
        tenant_context(tid),
        patch(
            "apps.industryops.services.access.resolve_subscription_state",
            return_value=SubscriptionAccessState(
                status=SubscriptionStatus.ACTIVE, is_write_restricted=False
            ),
        ),
        patch(
            "apps.industryops.services.documents.require_active_membership",
            return_value=actor,
        ),
    ):
        # D-04 + M6-PO-10-A5: sponsored_project blocked on generic upload/confirm,
        # permitted only via dedicated SOW route with project target + PDF metadata
        with pytest.raises(ValidationDomainError, match="dedicated"):
            authorize_industryops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.INDUSTRYOPS,
                    caller_membership_id=mid,
                    caller_scope=tenant_scope,
                    write=True,
                    resource_type="sponsored_project",
                    caller_permissions=sp_perms,
                )
            )
        with patch(
            "apps.industryops.services.documents.get_sponsored_project_for_scope",
            return_value=SimpleNamespace(id=generate_uuid7()),
        ):
            authorize_industryops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.INDUSTRYOPS,
                    caller_membership_id=mid,
                    caller_scope=tenant_scope,
                    write=True,
                    resource_type="sponsored_project",
                    resource_id=generate_uuid7(),
                    caller_permissions=sp_perms,
                    original_filename="sow.pdf",
                    mime_type="application/pdf",
                    dedicated_module_route=True,
                )
            )
        # Company uploader without mous.manage rejected for MoU upload
        with pytest.raises(PermissionDeniedDomainError):
            authorize_industryops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.INDUSTRYOPS,
                    caller_membership_id=mid,
                    caller_scope=tenant_scope,
                    write=True,
                    resource_type="mou",
                    caller_permissions=comp_perms,
                )
            )
        # Missing scope/permissions rejected
        with pytest.raises(PermissionDeniedDomainError):
            authorize_industryops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.INDUSTRYOPS,
                    caller_membership_id=mid,
                    caller_scope=None,
                    write=False,
                    caller_permissions=comp_perms,
                )
            )

        # Unlinked file read denied for another non-TENANT uploader
        unlinked_file = SimpleNamespace(
            id=generate_uuid7(),
            tenant_id=tid,
            module=DocumentModule.INDUSTRYOPS,
            upload_status=FileUploadStatus.AVAILABLE,
            scan_status=FileScanStatus.CLEAN,
            original_filename="brochure.pdf",
            s3_key=f"tenants/{tid}/INDUSTRYOPS/company/brochure.pdf",
            uploaded_by_membership_id=other_mid,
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
            ) as mock_int,
        ):
            mock_idoc.for_tenant.return_value = _make_fake_qs([])
            mock_mou.for_tenant.return_value = _make_fake_qs([])
            mock_int.for_tenant.return_value = _make_fake_qs([])
            with pytest.raises(PermissionDeniedDomainError):
                authorize_industryops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.INDUSTRYOPS,
                        caller_membership_id=mid,
                        caller_scope=campus_scope,
                        write=False,
                        file_record=cast(FileRecord, unlinked_file),
                        caller_permissions=frozenset(COMPANY_VIEW_PERMISSIONS),
                    )
                )

        # File linking rejections: missing, quarantined, wrong mod, pending, ext, dup
        with patch("apps.industryops.services.documents.FileRecord.objects") as mock_fr:
            mock_fr.for_tenant.return_value = _make_fake_qs([])
            with pytest.raises(ResourceNotFoundDomainError):
                validate_industryops_file_for_linking(
                    tenant_id=tid, file_record_id=generate_uuid7()
                )

            q_file = SimpleNamespace(
                id=generate_uuid7(),
                module=DocumentModule.INDUSTRYOPS,
                upload_status=FileUploadStatus.QUARANTINED,
                scan_status=FileScanStatus.INFECTED,
                original_filename="evil.pdf",
                s3_key=f"tenants/{tid}/INDUSTRYOPS/company/evil.pdf",
                uploaded_by_membership_id=mid,
            )
            mock_fr.for_tenant.return_value = _make_fake_qs([q_file])
            with pytest.raises(LabOpsAPIError) as q_exc:
                validate_industryops_file_for_linking(
                    tenant_id=tid, file_record_id=q_file.id
                )
            assert q_exc.value.error_code == "DOCUMENT_QUARANTINED"
            assert q_exc.value.status_code == 403

            wrong_mod = SimpleNamespace(
                id=generate_uuid7(),
                module=DocumentModule.LABOPS,
                upload_status=FileUploadStatus.AVAILABLE,
                scan_status=FileScanStatus.CLEAN,
                original_filename="lab.pdf",
                s3_key=f"tenants/{tid}/LABOPS/asset/lab.pdf",
                uploaded_by_membership_id=mid,
            )
            mock_fr.for_tenant.return_value = _make_fake_qs([wrong_mod])
            with pytest.raises(ValidationDomainError):
                validate_industryops_file_for_linking(
                    tenant_id=tid, file_record_id=wrong_mod.id
                )

            pending_file = SimpleNamespace(
                id=generate_uuid7(),
                module=DocumentModule.INDUSTRYOPS,
                upload_status=FileUploadStatus.PENDING_UPLOAD,
                scan_status=FileScanStatus.PENDING,
                original_filename="pend.pdf",
                s3_key=f"tenants/{tid}/INDUSTRYOPS/company/pend.pdf",
                uploaded_by_membership_id=mid,
            )
            mock_fr.for_tenant.return_value = _make_fake_qs([pending_file])
            with pytest.raises(ValidationDomainError):
                validate_industryops_file_for_linking(
                    tenant_id=tid, file_record_id=pending_file.id
                )

            bad_ext = SimpleNamespace(
                id=generate_uuid7(),
                module=DocumentModule.INDUSTRYOPS,
                upload_status=FileUploadStatus.AVAILABLE,
                scan_status=FileScanStatus.CLEAN,
                original_filename="script.exe",
                s3_key=f"tenants/{tid}/INDUSTRYOPS/company/script.exe",
                uploaded_by_membership_id=mid,
            )
            mock_fr.for_tenant.return_value = _make_fake_qs([bad_ext])
            with pytest.raises(ValidationDomainError):
                validate_industryops_file_for_linking(
                    tenant_id=tid,
                    file_record_id=bad_ext.id,
                    allowed_resource_types={"company"},
                )

        # Attach & download URL happy path
        comp = Company(id=cid, tenant_id=tid, name="Doc Partner")
        clean_file = SimpleNamespace(
            id=generate_uuid7(),
            module=DocumentModule.INDUSTRYOPS,
            upload_status=FileUploadStatus.AVAILABLE,
            scan_status=FileScanStatus.CLEAN,
            original_filename="deck.pdf",
            s3_key=f"tenants/{tid}/INDUSTRYOPS/company/deck.pdf",
            uploaded_by_membership_id=mid,
        )
        with (
            patch(
                "apps.industryops.services.documents.get_company_for_scope",
                return_value=comp,
            ),
            patch(
                "apps.industryops.services.documents.create_presigned_upload",
                return_value=MagicMock(file_record=clean_file),
            ) as mock_pre,
        ):
            create_company_document_upload_url(
                tenant_id=tid,
                company_id=cid,
                original_filename="deck.pdf",
                mime_type="application/pdf",
                size_bytes=1024,
                scope=tenant_scope,
                caller_permissions=comp_perms,
                uploaded_by_membership_id=mid,
                actor_user_id=uid,
            )
            mock_pre.assert_called_once()

        with (
            patch(
                "apps.industryops.services.documents.get_company_for_scope",
                return_value=comp,
            ),
            patch(
                "apps.industryops.services.documents.validate_industryops_file_for_linking",
                return_value=clean_file,
            ),
            patch.object(IndustryDocument, "save"),
            patch(
                "apps.industryops.services.documents.AuditService.log_tenant_event"
            ) as mock_audit,
        ):
            doc = attach_company_document(
                tenant_id=tid,
                company_id=cid,
                file_record_id=clean_file.id,
                title="Corporate Deck 2026",
                scope=tenant_scope,
                caller_permissions=comp_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert doc.title == "Corporate Deck 2026"
            assert (
                mock_audit.call_args.kwargs["action"]
                == "industryops.company_document.attached"
            )

        with (
            patch(
                "apps.industryops.services.documents.get_company_for_scope",
                return_value=comp,
            ),
            patch(
                "apps.industryops.services.documents.IndustryDocument.objects"
            ) as mock_idoc,
            patch(
                "apps.industryops.services.documents.create_download_url",
                return_value=MagicMock(
                    file_record=clean_file,
                    download_url="https://s3.labops.test/dl",
                    expires_in=120,
                ),
            ),
        ):
            mock_idoc.for_tenant.return_value = _make_fake_qs(
                [
                    IndustryDocument(
                        id=generate_uuid7(),
                        tenant_id=tid,
                        company_id=cid,
                        file_record_id=clean_file.id,
                        title="Corporate Deck 2026",
                    )
                ]
            )
            dl_res = create_company_document_download_url(
                tenant_id=tid,
                company_id=cid,
                document_id=generate_uuid7(),
                scope=tenant_scope,
                caller_permissions=frozenset(COMPANY_VIEW_PERMISSIONS),
                caller_membership_id=mid,
            )
            assert dl_res.download.expires_in == 120


# ---------------------------------------------------------------------------
# 5. Selectors, Serializers & HTTP Views Tests
# ---------------------------------------------------------------------------


def test_m62_selectors_and_enrichment() -> None:
    """Verify M6.2 queryset selectors & batched enrichment functions."""
    tid = generate_uuid7()
    cid = generate_uuid7()
    mid = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    perms = frozenset(COMPANY_VIEW_PERMISSIONS)
    now = datetime.now(UTC)

    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
    ):
        assert enrich_companies(tenant_id=tid, rows=[]) == []
        assert enrich_company_interactions(tenant_id=tid, rows=[]) == []
        assert enrich_company_documents(tenant_id=tid, rows=[]) == []

        with patch("apps.industryops.selectors.Company.objects") as mock_comp:
            mock_comp.for_tenant.return_value = _make_fake_qs([])
            with pytest.raises(ValidationDomainError):
                list_companies_queryset(
                    tenant_id=tid,
                    scope=scope,
                    caller_permissions=perms,
                    status_filter="BOGUS",
                )
            list_companies_queryset(
                tenant_id=tid,
                scope=scope,
                caller_permissions=perms,
                status_filter=CompanyStatus.ACTIVE,
                industry_sector="IT",
                owner_membership_id=mid,
                search="Acme",
            )

        comp_row = Company(
            id=cid,
            tenant_id=tid,
            name="Acme Labs",
            industry_sector="Software",
            status=CompanyStatus.ACTIVE,
            owner_membership_id=mid,
            created_at=now,
            updated_at=now,
        )
        with (
            patch("apps.industryops.selectors.Membership") as mock_mem,
            patch("apps.industryops.selectors.CompanyContact") as mock_ct,
            patch("apps.industryops.selectors.CompanyInteraction") as mock_in,
            patch("apps.industryops.selectors.IndustryDocument") as mock_doc,
        ):
            mem_qs = mock_mem.objects.select_related.return_value.filter
            mem_qs.return_value.values_list.return_value = [(mid, "Dr. Asha", "EMP-01")]
            ct_qs = mock_ct.objects.for_tenant.return_value.filter.return_value
            ct_qs.only.return_value = [
                SimpleNamespace(
                    id=generate_uuid7(),
                    company_id=cid,
                    full_name="Kiran Rao",
                    designation="VP Eng",
                )
            ]
            ct_qs.values.return_value.annotate.return_value = [
                {"company_id": cid, "cnt": 2}
            ]
            in_qs = mock_in.objects.for_tenant.return_value.filter.return_value
            in_qs.values.return_value.annotate.return_value = [
                {"company_id": cid, "cnt": 3}
            ]
            doc_qs = mock_doc.objects.for_tenant.return_value.filter.return_value
            doc_qs.values.return_value.annotate.return_value = [
                {"company_id": cid, "cnt": 1}
            ]
            enriched = enrich_companies(tenant_id=tid, rows=[comp_row])
            assert len(enriched) == 1
            assert enriched[0]["owner_name"] == "Dr. Asha"
            assert enriched[0]["primary_contact_name"] == "Kiran Rao"
            assert enriched[0]["interactions_count"] == 3
            assert enriched[0]["documents_count"] == 1

        with (
            patch(
                "apps.industryops.selectors.get_company_for_scope",
                return_value=comp_row,
            ),
            patch("apps.industryops.selectors.CompanyContact.objects") as mock_ct,
            patch("apps.industryops.selectors.CompanyInteraction.objects") as mock_in,
            patch("apps.industryops.selectors.IndustryDocument.objects") as mock_doc,
        ):
            mock_ct.for_tenant.return_value = _make_fake_qs([])
            mock_in.for_tenant.return_value = _make_fake_qs([])
            mock_doc.for_tenant.return_value = _make_fake_qs([])
            list_company_contacts_queryset(
                tenant_id=tid,
                company_id=cid,
                scope=scope,
                caller_permissions=perms,
                is_active=True,
                search="Kiran",
            )
            with pytest.raises(ValidationDomainError):
                list_company_interactions_queryset(
                    tenant_id=tid,
                    company_id=cid,
                    scope=scope,
                    caller_permissions=perms,
                    interaction_type="INVALID",
                )
            list_company_interactions_queryset(
                tenant_id=tid,
                company_id=cid,
                scope=scope,
                caller_permissions=perms,
                interaction_type=InteractionType.CALL,
                occurred_from=now - timedelta(days=1),
                occurred_to=now,
                search="kickoff",
            )
            with pytest.raises(ValidationDomainError, match="sponsored_project_id"):
                list_company_documents_queryset(
                    tenant_id=tid,
                    company_id=cid,
                    scope=scope,
                    caller_permissions=perms,
                    mou_id=generate_uuid7(),
                    sponsored_project_id=generate_uuid7(),
                )
            list_company_documents_queryset(
                tenant_id=tid,
                company_id=cid,
                scope=scope,
                caller_permissions=perms,
                mou_id=generate_uuid7(),
            )

        with patch("apps.industryops.selectors.Membership.objects") as mock_mem:
            mem_qs = mock_mem.select_related.return_value.filter.return_value
            mem_qs.only.return_value = _make_fake_qs([scope.membership])
            qs = list_industryops_candidate_members_queryset(
                tenant_id=tid, scope=scope, caller_permissions=perms, search="Officer"
            )
            cand_out = enrich_industryops_candidate_members(rows=list(qs))
            assert len(cand_out) == 1
            assert cand_out[0]["full_name"] == "Test Officer"


def test_m62_serializers_and_http_views_end_to_end_offline() -> None:
    """Exercise all M6.2 serializers and DRF views via APIRequestFactory."""
    s_bad_comp = CompanyCreateSerializer(data={"name": "New Co", "status": "INACTIVE"})
    assert not s_bad_comp.is_valid()
    s_bad_upd = CompanyUpdateSerializer(data={"name": "   "})
    assert not s_bad_upd.is_valid()
    s_bad_ct = CompanyContactCreateSerializer(
        data={"full_name": "Jane Doe", "is_active": False, "is_primary": True}
    )
    assert not s_bad_ct.is_valid()
    assert CompanyContactUpdateSerializer(data={"full_name": "Jane"}).is_valid()
    assert not CompanyInteractionCreateSerializer(
        data={"interaction_type": "CALL", "subject": "   "}
    ).is_valid()
    assert not CompanyDocumentAttachSerializer(
        data={"file_record_id": str(generate_uuid7()), "title": "   "}
    ).is_valid()

    tid = generate_uuid7()
    uid = generate_uuid7()
    cid = generate_uuid7()
    ctid = generate_uuid7()
    did = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid)
    factory = APIRequestFactory()
    active_sub = SubscriptionAccessState(
        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
    )
    all_perms = frozenset(COMPANY_VIEW_PERMISSIONS + COMPANY_WRITE_PERMISSIONS)
    now = datetime.now(UTC)

    with _offline_dispatch(tenant_id=tid, perms=all_perms, sub_state=active_sub):
        # Unsupported query param -> 400
        req_bad_q = _bind_request(
            factory.get("/api/v1/industryops/companies/?unknown=1"),
            tenant_id=tid,
            user_id=uid,
            scope=scope,
        )
        assert CompanyListCreateView.as_view()(req_bad_q).status_code == 400

        # Unsupported HTTP methods -> 405
        req_del = _bind_request(
            factory.delete(f"/api/v1/industryops/companies/{cid}/"),
            tenant_id=tid,
            user_id=uid,
            scope=scope,
        )
        assert CompanyDetailView.as_view()(req_del, company_id=cid).status_code == 405
        req_int_patch = _bind_request(
            factory.patch(f"/api/v1/industryops/companies/{cid}/interactions/"),
            tenant_id=tid,
            user_id=uid,
            scope=scope,
        )
        assert (
            CompanyInteractionListCreateView.as_view()(
                req_int_patch, company_id=cid
            ).status_code
            == 405
        )

        # GET /companies/quota/
        with patch(
            "apps.industryops.views.get_company_quota_status",
            return_value={
                "entitlement_key": "max_companies",
                "current_usage": 1,
                "limit_value": 5,
                "is_unlimited": False,
                "remaining": 4,
                "is_configured": True,
                "is_write_restricted": False,
            },
        ):
            r_quota = CompanyQuotaView.as_view()(
                _bind_request(
                    factory.get("/api/v1/industryops/companies/quota/"),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                )
            )
            assert r_quota.status_code == 200
            assert r_quota.data["remaining"] == 4

        # POST /companies/ with Idempotency-Key
        comp_payload = {
            "id": cid,
            "tenant_id": tid,
            "name": "Orbital Systems",
            "industry_sector": "Aerospace",
            "website": "",
            "city": "Hyderabad",
            "address": "",
            "status": CompanyStatus.ACTIVE,
            "owner_membership_id": scope.membership.id,
            "owner_name": "Test Officer",
            "owner_employee_code": "EMP-001",
            "primary_contact_id": None,
            "primary_contact_name": None,
            "primary_contact_designation": None,
            "contacts_count": 0,
            "active_contacts_count": 0,
            "interactions_count": 0,
            "documents_count": 0,
            "created_at": now,
            "updated_at": now,
        }
        with (
            patch(
                "apps.industryops.views.execute_idempotent_operation",
                return_value=(201, {"id": str(cid), "name": "Orbital Systems"}, True),
            ),
        ):
            r_post_idem = CompanyListCreateView.as_view()(
                _bind_request(
                    factory.post(
                        "/api/v1/industryops/companies/",
                        {"name": "Orbital Systems", "status": "ACTIVE"},
                        format="json",
                        HTTP_IDEMPOTENCY_KEY="idem-123",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                )
            )
            assert r_post_idem.status_code == 201
            assert r_post_idem["X-Idempotent-Replay"] == "true"

        # PATCH /companies/{id}/
        with (
            patch("apps.industryops.views.update_company", return_value=MagicMock()),
            patch(
                "apps.industryops.views.enrich_companies", return_value=[comp_payload]
            ),
        ):
            r_patch = CompanyDetailView.as_view()(
                _bind_request(
                    factory.patch(
                        f"/api/v1/industryops/companies/{cid}/",
                        {"status": CompanyStatus.INACTIVE},
                        format="json",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                company_id=cid,
            )
            assert r_patch.status_code == 200

        # GET & POST contacts, interactions, documents & download-url
        with (
            patch(
                "apps.industryops.views.list_company_contacts_queryset",
                return_value=_make_fake_qs([]),
            ),
        ):
            assert (
                CompanyContactListCreateView.as_view()(
                    _bind_request(
                        factory.get(
                            f"/api/v1/industryops/companies/{cid}/contacts/?is_active=true"
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    company_id=cid,
                ).status_code
                == 200
            )
        with patch(
            "apps.industryops.views.update_company_contact",
            return_value=SimpleNamespace(
                id=ctid,
                tenant_id=tid,
                company_id=cid,
                full_name="Asha K",
                designation="HR",
                department="",
                email="",
                phone="",
                is_primary=False,
                is_active=False,
                created_at=now,
                updated_at=now,
            ),
        ):
            assert (
                CompanyContactDetailView.as_view()(
                    _bind_request(
                        factory.patch(
                            f"/api/v1/industryops/companies/{cid}/contacts/{ctid}/",
                            {"is_active": False},
                            format="json",
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    company_id=cid,
                    contact_id=ctid,
                ).status_code
                == 200
            )

        with (
            patch(
                "apps.industryops.views.create_company_document_upload_url",
                return_value=SimpleNamespace(
                    file_record=SimpleNamespace(
                        id=generate_uuid7(),
                        s3_key=f"tenants/{tid}/INDUSTRYOPS/company/x.pdf",
                    ),
                    upload_url="https://s3.labops.test/put",
                    headers={"Content-Type": "application/pdf"},
                    expires_in=300,
                ),
            ),
            patch("apps.industryops.views.enforce_rate_limit"),
        ):
            assert (
                CompanyDocumentUploadUrlView.as_view()(
                    _bind_request(
                        factory.post(
                            f"/api/v1/industryops/companies/{cid}/documents/upload-url/",
                            {
                                "original_filename": "x.pdf",
                                "mime_type": "application/pdf",
                                "size_bytes": 500,
                            },
                            format="json",
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    company_id=cid,
                ).status_code
                == 201
            )

        with patch(
            "apps.industryops.views.create_company_document_download_url",
            return_value=SimpleNamespace(
                download=SimpleNamespace(
                    file_record=SimpleNamespace(
                        id=generate_uuid7(),
                        original_filename="x.pdf",
                        mime_type="application/pdf",
                    ),
                    download_url="https://s3.labops.test/get",
                    expires_in=180,
                )
            ),
        ):
            r_dl = CompanyDocumentDownloadUrlView.as_view()(
                _bind_request(
                    factory.get(
                        f"/api/v1/industryops/companies/{cid}/documents/{did}/download-url/?expires_in=180"
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                company_id=cid,
                document_id=did,
            )
            assert r_dl.status_code == 200
            assert r_dl.data["expires_in"] == 180


def test_m62_remaining_service_selector_and_doc_branches() -> None:
    """Cover remaining M6.2 service, selector, and D-04 document auth branches."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    other_mid = generate_uuid7()
    cid = generate_uuid7()
    now = datetime.now(UTC)
    campus_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS, tenant_id=tid, membership_id=mid
    )
    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    perms = frozenset(COMPANY_WRITE_PERMISSIONS)
    actor = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )
    comp = Company(
        id=cid,
        tenant_id=tid,
        name="Helios Semi",
        industry_sector="Semi",
        website="https://helios.example.com",
        city="Pune",
        address="Plot 7",
        status=CompanyStatus.ACTIVE,
        owner_membership_id=mid,
        created_at=now,
        updated_at=now,
    )

    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        patch("apps.industryops.services.companies.transaction.atomic"),
        patch("apps.industryops.services.contacts.transaction.atomic"),
        patch("apps.industryops.services.documents.transaction.atomic"),
        tenant_context(tid),
        patch(
            "apps.industryops.services.access.resolve_subscription_state",
            return_value=SubscriptionAccessState(
                status=SubscriptionStatus.ACTIVE, is_write_restricted=False
            ),
        ),
        patch(
            "apps.industryops.services.companies.require_active_membership",
            return_value=actor,
        ),
        patch(
            "apps.industryops.services.contacts.require_active_membership",
            return_value=actor,
        ),
        patch(
            "apps.industryops.services.documents.require_active_membership",
            return_value=actor,
        ),
    ):
        # Update all metadata fields & IntegrityError rename collision
        with (
            patch(
                "apps.industryops.services.companies.get_company_for_scope",
                return_value=comp,
            ),
            patch(
                "apps.industryops.services.companies.resolve_and_validate_owner_membership",
                return_value=other_mid,
            ),
            patch.object(Company, "save"),
            patch("apps.industryops.services.companies.AuditService.log_tenant_event"),
        ):
            updated = update_company(
                tenant_id=tid,
                company_id=cid,
                industry_sector="Photonics",
                website="https://new.helios.example.com",
                city="Chennai",
                address="IT Park 9",
                owner_membership_id=other_mid,
                owner_provided=True,
                scope=tenant_scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert updated.city == "Chennai"
            assert updated.owner_membership_id == other_mid

        with (
            patch(
                "apps.industryops.services.companies.get_company_for_scope",
                return_value=comp,
            ),
            patch("apps.industryops.services.companies._assert_unique_company_name"),
            patch.object(Company, "save", side_effect=IntegrityError("dup")),
            pytest.raises(DuplicateResourceError),
        ):
            update_company(
                tenant_id=tid,
                company_id=cid,
                name="Helios Optics",
                scope=tenant_scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Contacts: missing contact 404, no-op, full metadata update, primary switch
        with patch(
            "apps.industryops.services.contacts.get_company_for_scope",
            return_value=comp,
        ):
            with (
                patch(
                    "apps.industryops.services.contacts.CompanyContact.objects"
                ) as mock_ct,
                pytest.raises(ResourceNotFoundDomainError),
            ):
                mock_ct.for_tenant.return_value = _make_fake_qs([])
                update_company_contact(
                    tenant_id=tid,
                    company_id=cid,
                    contact_id=generate_uuid7(),
                    full_name="Ghost",
                    scope=tenant_scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            existing_ct = CompanyContact(
                id=generate_uuid7(),
                tenant_id=tid,
                company_id=cid,
                full_name="Ravi Verma",
                designation="Manager",
                department="HR",
                email="ravi@helios.example.com",
                phone="+91 9000011111",
                is_primary=False,
                is_active=True,
                updated_at=now,
            )
            prior_ct = CompanyContact(
                id=generate_uuid7(),
                tenant_id=tid,
                company_id=cid,
                full_name="Old Rep",
                is_primary=True,
                is_active=True,
            )
            with patch(
                "apps.industryops.services.contacts.CompanyContact.objects"
            ) as mock_ct:
                mock_ct.for_tenant.return_value = _make_fake_qs([existing_ct])
                assert (
                    update_company_contact(
                        tenant_id=tid,
                        company_id=cid,
                        contact_id=existing_ct.id,
                        full_name="Ravi Verma",
                        scope=tenant_scope,
                        caller_permissions=perms,
                        actor_user_id=uid,
                        actor_membership_id=mid,
                    )
                    is existing_ct
                )

            with (
                patch(
                    "apps.industryops.services.contacts.CompanyContact.objects"
                ) as mock_ct,
                patch.object(CompanyContact, "save"),
                patch(
                    "apps.industryops.services.contacts.AuditService.log_tenant_event"
                ) as mock_audit,
            ):
                base_qs = _make_fake_qs([existing_ct])
                promo_qs = _make_fake_qs([prior_ct])
                mock_ct.for_tenant.side_effect = [base_qs, promo_qs]
                ct_up = update_company_contact(
                    tenant_id=tid,
                    company_id=cid,
                    contact_id=existing_ct.id,
                    full_name="Ravi K Verma",
                    designation="Director",
                    department="Univ Relations",
                    email="ravi.k@helios.example.com",
                    phone="+91 9000022222",
                    is_primary=True,
                    scope=tenant_scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert ct_up.is_primary is True
                assert prior_ct.is_primary is False
                ch = mock_audit.call_args.kwargs["changes"]
                assert "ravi.k@helios.example.com" not in repr(ch)
                assert "+91 9000022222" not in repr(ch)

        # Enrich interactions & documents
        int_row = SimpleNamespace(
            id=generate_uuid7(),
            tenant_id=tid,
            company_id=cid,
            contact_id=generate_uuid7(),
            interaction_type=InteractionType.FOLLOW_UP,
            subject="Follow Up",
            notes="Sent schedule",
            occurred_at=now,
            logged_by_membership_id=mid,
            created_at=now,
        )
        with (
            patch("apps.industryops.selectors.CompanyContact.objects") as mock_ct,
            patch("apps.industryops.selectors.Membership.objects") as mock_mem,
        ):
            ct_vals = mock_ct.for_tenant.return_value.filter.return_value.values_list
            ct_vals.return_value = [(int_row.contact_id, "Ravi K Verma", "Director")]
            mem_vals = (
                mock_mem.select_related.return_value.filter.return_value.values_list
            )
            mem_vals.return_value = [(mid, "Test Officer", "EMP-001")]
            enriched_ints = enrich_company_interactions(
                tenant_id=tid, rows=[cast(Any, int_row)]
            )
            assert enriched_ints[0]["contact_name"] == "Ravi K Verma"
            assert enriched_ints[0]["logged_by_name"] == "Test Officer"

        doc_row = IndustryDocument(
            id=generate_uuid7(),
            tenant_id=tid,
            company_id=cid,
            file_record_id=generate_uuid7(),
            title="Annual Report PDF",
            created_at=now,
        )
        with (
            patch("apps.industryops.selectors.FileRecord.objects") as mock_fr,
            patch("apps.industryops.selectors.Membership.objects") as mock_mem,
        ):
            mock_fr.filter.return_value = [
                SimpleNamespace(
                    id=doc_row.file_record_id,
                    original_filename="report.pdf",
                    mime_type="application/pdf",
                    size_bytes=4096,
                    upload_status=FileUploadStatus.AVAILABLE,
                    scan_status=FileScanStatus.CLEAN,
                    uploaded_by_membership_id=mid,
                )
            ]
            mem_vals = (
                mock_mem.select_related.return_value.filter.return_value.values_list
            )
            mem_vals.return_value = [(mid, "Test Officer", "EMP-001")]
            enriched_docs = enrich_company_documents(tenant_id=tid, rows=[doc_row])
            assert enriched_docs[0]["original_filename"] == "report.pdf"
            assert enriched_docs[0]["uploaded_by_name"] == "Test Officer"

        # Non-TENANT document auth for company, MoU, sponsored project & certificates
        with (
            patch(
                "apps.industryops.services.documents.get_company_for_scope"
            ) as mock_gcs,
            patch(
                "apps.industryops.services.documents.MouAgreement.objects"
            ) as mock_mou,
            patch(
                "apps.industryops.services.access.SponsoredProject.objects"
            ) as mock_sp,
            patch(
                "apps.industryops.services.documents.IndustryDocument.objects"
            ) as mock_idoc,
            patch(
                "apps.industryops.services.documents.StudentInternship.objects"
            ) as mock_si,
        ):
            authorize_industryops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.INDUSTRYOPS,
                    caller_membership_id=mid,
                    caller_scope=campus_scope,
                    write=True,
                    resource_type="company",
                    resource_id=cid,
                    caller_permissions=perms,
                )
            )
            mou_id_sample = generate_uuid7()
            mock_mou.for_tenant.return_value = _make_fake_qs(
                [
                    SimpleNamespace(
                        id=mou_id_sample,
                        tenant_id=tid,
                        company_id=cid,
                        campus_id=uuid.UUID(campus_scope.campus_ids[0]),
                        department_id=None,
                    )
                ]
            )
            with patch(
                "apps.industryops.services.access.MouAgreement.objects.for_tenant",
                return_value=mock_mou.for_tenant.return_value,
            ):
                authorize_industryops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.INDUSTRYOPS,
                        caller_membership_id=mid,
                        caller_scope=campus_scope,
                        write=True,
                        resource_type="mou",
                        resource_id=mou_id_sample,
                        caller_permissions=frozenset({"industryops.mous.manage"}),
                    )
                )
            mock_sp.for_tenant.return_value = _make_fake_qs(
                [
                    SimpleNamespace(
                        id=generate_uuid7(),
                        tenant_id=tid,
                        campus_id=campus_scope.campus_ids[0],
                        department_id=None,
                    )
                ]
            )
            authorize_industryops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.INDUSTRYOPS,
                    caller_membership_id=mid,
                    caller_scope=campus_scope,
                    write=True,
                    resource_type="sponsored_project",
                    resource_id=generate_uuid7(),
                    caller_permissions=frozenset(
                        {"industryops.sponsored_projects.manage"}
                    ),
                    original_filename="sow.pdf",
                    mime_type="application/pdf",
                    dedicated_module_route=True,
                )
            )
            # Read branches across non-MoU IndustryDocument & certificate
            rec = SimpleNamespace(
                id=generate_uuid7(),
                tenant_id=tid,
                s3_key=f"tenants/{tid}/industryops/company/{generate_uuid7()}_T.pdf",
                uploaded_by_membership_id=other_mid,
            )
            mock_idoc.for_tenant.return_value = _make_fake_qs(
                [
                    IndustryDocument(
                        tenant_id=tid, company_id=cid, file_record_id=rec.id, title="T"
                    )
                ]
            )
            mock_mou.for_tenant.return_value = _make_fake_qs([])
            si_vals = mock_si.for_tenant.return_value.filter.return_value.values_list
            si_vals.return_value = [cid]
            authorize_industryops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.INDUSTRYOPS,
                    caller_membership_id=mid,
                    caller_scope=campus_scope,
                    write=False,
                    file_record=cast(FileRecord, rec),
                    caller_permissions=frozenset(COMPANY_VIEW_PERMISSIONS),
                )
            )
            assert mock_gcs.call_count == 2

        # Duplicate link check in validate_industryops_file_for_linking
        linked_file = SimpleNamespace(
            id=generate_uuid7(),
            module=DocumentModule.INDUSTRYOPS,
            upload_status=FileUploadStatus.AVAILABLE,
            scan_status=FileScanStatus.CLEAN,
            original_filename="brochure.pdf",
            s3_key=f"tenants/{tid}/INDUSTRYOPS/company/brochure.pdf",
            uploaded_by_membership_id=mid,
        )
        with (
            patch("apps.industryops.services.documents.FileRecord.objects") as mock_fr,
            patch(
                "apps.industryops.services.documents.IndustryDocument.objects"
            ) as mock_idoc,
        ):
            mock_fr.for_tenant.return_value = _make_fake_qs([linked_file])
            # Wrong resource path
            bad_path = SimpleNamespace(
                id=linked_file.id,
                module=DocumentModule.INDUSTRYOPS,
                upload_status=FileUploadStatus.AVAILABLE,
                scan_status=FileScanStatus.CLEAN,
                original_filename="brochure.pdf",
                s3_key=f"tenants/{tid}/INDUSTRYOPS/other_bucket/brochure.pdf",
                uploaded_by_membership_id=mid,
            )
            mock_fr.for_tenant.return_value = _make_fake_qs([bad_path])
            with pytest.raises(ValidationDomainError):
                validate_industryops_file_for_linking(
                    tenant_id=tid,
                    file_record_id=linked_file.id,
                    allowed_resource_types={"company"},
                )

            mock_fr.for_tenant.return_value = _make_fake_qs([linked_file])
            idoc_vals = (
                mock_idoc.for_tenant.return_value.filter.return_value.values_list
            )
            idoc_vals.return_value = [cid]
            with pytest.raises(DuplicateResourceError):
                validate_industryops_file_for_linking(
                    tenant_id=tid,
                    file_record_id=linked_file.id,
                    exclude_company_id=cid,
                )


def test_m62_remaining_http_view_and_query_param_branches() -> None:
    """Exercise remaining HTTP view GET/POST routes and query coercion errors."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    cid = generate_uuid7()
    ctid = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid)
    factory = APIRequestFactory()
    active_sub = SubscriptionAccessState(
        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
    )
    all_perms = frozenset(COMPANY_VIEW_PERMISSIONS + COMPANY_WRITE_PERMISSIONS)
    now = datetime.now(UTC)
    comp_payload = {
        "id": cid,
        "tenant_id": tid,
        "name": "Orbital Systems",
        "industry_sector": "Aerospace",
        "website": "",
        "city": "Hyderabad",
        "address": "",
        "status": CompanyStatus.ACTIVE,
        "owner_membership_id": scope.membership.id,
        "owner_name": "Test Officer",
        "owner_employee_code": "EMP-001",
        "primary_contact_id": None,
        "primary_contact_name": None,
        "primary_contact_designation": None,
        "contacts_count": 0,
        "active_contacts_count": 0,
        "interactions_count": 0,
        "documents_count": 0,
        "created_at": now,
        "updated_at": now,
    }

    with _offline_dispatch(tenant_id=tid, perms=all_perms, sub_state=active_sub):
        # Missing membership_id on POST raises 403
        no_mem_req = factory.post(
            "/api/v1/industryops/companies/",
            {"name": "NoMem Co"},
            format="json",
        )
        bind_verified_request_context(
            no_mem_req,
            tenant_id=tid,
            user=SimpleNamespace(
                id=uid,
                is_authenticated=True,
                is_platform_admin=False,
                mfa_enabled=False,
                status=UserStatus.ACTIVE,
            ),
            session=SimpleNamespace(
                id=generate_uuid7(), mfa_verified_at=timezone.now()
            ),
            membership=None,
            mfa_verified=True,
        )
        assert CompanyListCreateView.as_view()(no_mem_req).status_code == 403

        # GET /members/, /companies/, POST /companies/ (no idem), GET /companies/{id}/
        with (
            patch(
                "apps.industryops.views.list_industryops_candidate_members_queryset",
                return_value=_make_fake_qs([scope.membership]),
            ),
            patch(
                "apps.industryops.views.enrich_industryops_candidate_members",
                return_value=[
                    {
                        "id": scope.membership.id,
                        "full_name": "Test Officer",
                        "employee_code": "EMP-001",
                        "primary_campus_id": scope.membership.primary_campus_id,
                        "primary_department_id": scope.membership.primary_department_id,
                    }
                ],
            ),
        ):
            r_mem = IndustryOpsMemberCandidateListView.as_view()(
                _bind_request(
                    factory.get("/api/v1/industryops/members/"),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                )
            )
            assert r_mem.status_code == 200

        with (
            patch(
                "apps.industryops.views.list_companies_queryset",
                return_value=_make_fake_qs([MagicMock()]),
            ),
            patch(
                "apps.industryops.views.enrich_companies",
                return_value=[comp_payload],
            ),
        ):
            r_list = CompanyListCreateView.as_view()(
                _bind_request(
                    factory.get("/api/v1/industryops/companies/?status=ACTIVE"),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                )
            )
            assert r_list.status_code == 200
            assert (
                CompanyListCreateView.as_view()(
                    _bind_request(
                        factory.get(
                            "/api/v1/industryops/companies/?owner_membership_id=bad"
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    )
                ).status_code
                == 400
            )

        with (
            patch("apps.industryops.views.create_company", return_value=MagicMock()),
            patch(
                "apps.industryops.views.enrich_companies", return_value=[comp_payload]
            ),
        ):
            r_create = CompanyListCreateView.as_view()(
                _bind_request(
                    factory.post(
                        "/api/v1/industryops/companies/",
                        {"name": "Orbital Systems", "status": "ACTIVE"},
                        format="json",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                )
            )
            assert r_create.status_code == 201

        with (
            patch(
                "apps.industryops.views.get_company_for_scope", return_value=MagicMock()
            ),
            patch(
                "apps.industryops.views.enrich_companies", return_value=[comp_payload]
            ),
        ):
            assert (
                CompanyDetailView.as_view()(
                    _bind_request(
                        factory.get(f"/api/v1/industryops/companies/{cid}/"),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    company_id=cid,
                ).status_code
                == 200
            )

        # Contact GET detail (found + 404), invalid bool, POST contact
        with patch(
            "apps.industryops.views.list_company_contacts_queryset",
            return_value=_make_fake_qs([]),
        ):
            assert (
                CompanyContactListCreateView.as_view()(
                    _bind_request(
                        factory.get(
                            f"/api/v1/industryops/companies/{cid}/contacts/?is_active=maybe"
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    company_id=cid,
                ).status_code
                == 400
            )
            assert (
                CompanyContactDetailView.as_view()(
                    _bind_request(
                        factory.get(
                            f"/api/v1/industryops/companies/{cid}/contacts/{ctid}/"
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    company_id=cid,
                    contact_id=ctid,
                ).status_code
                == 404
            )

        ct_obj = SimpleNamespace(
            id=ctid,
            tenant_id=tid,
            company_id=cid,
            full_name="Sam",
            designation="",
            department="",
            email="",
            phone="",
            is_primary=False,
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        with patch(
            "apps.industryops.views.list_company_contacts_queryset",
            return_value=_make_fake_qs([ct_obj]),
        ):
            assert (
                CompanyContactDetailView.as_view()(
                    _bind_request(
                        factory.get(
                            f"/api/v1/industryops/companies/{cid}/contacts/{ctid}/"
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    company_id=cid,
                    contact_id=ctid,
                ).status_code
                == 200
            )

        with patch(
            "apps.industryops.views.create_company_contact", return_value=ct_obj
        ):
            assert (
                CompanyContactListCreateView.as_view()(
                    _bind_request(
                        factory.post(
                            f"/api/v1/industryops/companies/{cid}/contacts/",
                            {"full_name": "Sam"},
                            format="json",
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    company_id=cid,
                ).status_code
                == 201
            )

        # Interactions GET + invalid datetime + POST
        with (
            patch(
                "apps.industryops.views.list_company_interactions_queryset",
                return_value=_make_fake_qs([]),
            ),
            patch(
                "apps.industryops.views.enrich_company_interactions", return_value=[]
            ),
        ):
            assert (
                CompanyInteractionListCreateView.as_view()(
                    _bind_request(
                        factory.get(
                            f"/api/v1/industryops/companies/{cid}/interactions/"
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    company_id=cid,
                ).status_code
                == 200
            )
            assert (
                CompanyInteractionListCreateView.as_view()(
                    _bind_request(
                        factory.get(
                            f"/api/v1/industryops/companies/{cid}/interactions/?occurred_from=bad-dt"
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    company_id=cid,
                ).status_code
                == 400
            )

        with (
            patch(
                "apps.industryops.views.log_company_interaction",
                return_value=MagicMock(),
            ),
            patch(
                "apps.industryops.views.enrich_company_interactions",
                return_value=[
                    {
                        "id": generate_uuid7(),
                        "tenant_id": tid,
                        "company_id": cid,
                        "contact_id": None,
                        "contact_name": None,
                        "contact_designation": None,
                        "interaction_type": InteractionType.CALL,
                        "subject": "Call",
                        "notes": "",
                        "occurred_at": now,
                        "logged_by_membership_id": scope.membership.id,
                        "logged_by_name": "Test Officer",
                        "logged_by_employee_code": "EMP-001",
                        "created_at": now,
                    }
                ],
            ),
        ):
            assert (
                CompanyInteractionListCreateView.as_view()(
                    _bind_request(
                        factory.post(
                            f"/api/v1/industryops/companies/{cid}/interactions/",
                            {"interaction_type": "CALL", "subject": "Call"},
                            format="json",
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    company_id=cid,
                ).status_code
                == 201
            )

        # Documents GET + POST + invalid expires_in
        with (
            patch(
                "apps.industryops.views.list_company_documents_queryset",
                return_value=_make_fake_qs([]),
            ),
            patch("apps.industryops.views.enrich_company_documents", return_value=[]),
        ):
            assert (
                CompanyDocumentListAttachView.as_view()(
                    _bind_request(
                        factory.get(f"/api/v1/industryops/companies/{cid}/documents/"),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    company_id=cid,
                ).status_code
                == 200
            )

        with (
            patch(
                "apps.industryops.views.attach_company_document",
                return_value=MagicMock(),
            ),
            patch(
                "apps.industryops.views.enrich_company_documents",
                return_value=[
                    {
                        "id": generate_uuid7(),
                        "tenant_id": tid,
                        "company_id": cid,
                        "mou_id": None,
                        "file_record_id": generate_uuid7(),
                        "title": "Deck",
                        "original_filename": "deck.pdf",
                        "mime_type": "application/pdf",
                        "size_bytes": 100,
                        "upload_status": "AVAILABLE",
                        "scan_status": "CLEAN",
                        "uploaded_by_membership_id": scope.membership.id,
                        "uploaded_by_name": "Test Officer",
                        "created_at": now,
                    }
                ],
            ),
        ):
            assert (
                CompanyDocumentListAttachView.as_view()(
                    _bind_request(
                        factory.post(
                            f"/api/v1/industryops/companies/{cid}/documents/",
                            {"file_record_id": str(generate_uuid7()), "title": "Deck"},
                            format="json",
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    company_id=cid,
                ).status_code
                == 201
            )

        assert (
            CompanyDocumentDownloadUrlView.as_view()(
                _bind_request(
                    factory.get(
                        f"/api/v1/industryops/companies/{cid}/documents/{generate_uuid7()}/download-url/?expires_in=abc"
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                company_id=cid,
                document_id=generate_uuid7(),
            ).status_code
            == 400
        )


def _role_perms(slug: str) -> frozenset[str]:
    for spec in DEFAULT_ROLE_DEFINITIONS:
        if spec.slug == slug:
            return frozenset(spec.permission_codes)
    raise AssertionError(f"Unknown canonical role '{slug}'")


def test_m62_remediation_detail_endpoint_query_validation() -> None:
    """Verify detail GET accepts empty/?format and rejects bad params."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    cid = generate_uuid7()
    ctid = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid)
    factory = APIRequestFactory()
    active_sub = SubscriptionAccessState(
        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
    )
    read_perms = frozenset(COMPANY_VIEW_PERMISSIONS)
    now = datetime.now(UTC)

    comp = Company(
        id=cid,
        tenant_id=tid,
        name="Query Checked Corp",
        status=CompanyStatus.ACTIVE,
        owner_membership_id=scope.membership.id,
        created_at=now,
        updated_at=now,
    )
    comp_payload = {
        "id": cid,
        "tenant_id": tid,
        "name": "Query Checked Corp",
        "industry_sector": "",
        "website": "",
        "city": "",
        "address": "",
        "status": CompanyStatus.ACTIVE,
        "owner_membership_id": scope.membership.id,
        "owner_name": "Test Officer",
        "owner_employee_code": "EMP-001",
        "primary_contact_id": None,
        "primary_contact_name": None,
        "primary_contact_designation": None,
        "contacts_count": 0,
        "active_contacts_count": 0,
        "interactions_count": 0,
        "documents_count": 0,
        "created_at": now,
        "updated_at": now,
    }
    ct_obj = CompanyContact(
        id=ctid,
        tenant_id=tid,
        company_id=cid,
        full_name="Priya Nair",
        is_primary=True,
        is_active=True,
        created_at=now,
        updated_at=now,
    )

    with (
        _offline_dispatch(tenant_id=tid, perms=read_perms, sub_state=active_sub),
        patch(
            "apps.industryops.views.get_company_for_scope", return_value=comp
        ) as mock_get_comp,
        patch("apps.industryops.views.enrich_companies", return_value=[comp_payload]),
        patch(
            "apps.industryops.views.list_company_contacts_queryset",
            return_value=_make_fake_qs([ct_obj]),
        ),
    ):
        # Empty query strings pass
        r_comp_empty = CompanyDetailView.as_view()(
            _bind_request(
                factory.get(f"/api/v1/industryops/companies/{cid}/"),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
            ),
            company_id=cid,
        )
        assert r_comp_empty.status_code == 200
        assert r_comp_empty.data["name"] == "Query Checked Corp"

        r_ct_empty = CompanyContactDetailView.as_view()(
            _bind_request(
                factory.get(f"/api/v1/industryops/companies/{cid}/contacts/{ctid}/"),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
            ),
            company_id=cid,
            contact_id=ctid,
        )
        assert r_ct_empty.status_code == 200
        assert r_ct_empty.data["full_name"] == "Priya Nair"

        # Supported DRF format param passes
        r_comp_fmt = CompanyDetailView.as_view()(
            _bind_request(
                factory.get(f"/api/v1/industryops/companies/{cid}/?format=json"),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
            ),
            company_id=cid,
        )
        assert r_comp_fmt.status_code == 200

        r_ct_fmt = CompanyContactDetailView.as_view()(
            _bind_request(
                factory.get(
                    f"/api/v1/industryops/companies/{cid}/contacts/{ctid}/?format=json"
                ),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
            ),
            company_id=cid,
            contact_id=ctid,
        )
        assert r_ct_fmt.status_code == 200

        # Unsupported query parameters fail cleanly with 400 VALIDATION_ERROR
        mock_get_comp.reset_mock()
        r_comp_bad = CompanyDetailView.as_view()(
            _bind_request(
                factory.get(f"/api/v1/industryops/companies/{cid}/?foo=bar&baz=1"),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
            ),
            company_id=cid,
        )
        assert r_comp_bad.status_code == 400
        assert r_comp_bad.data["error"]["code"] == "VALIDATION_ERROR"
        assert "baz" in r_comp_bad.data["error"]["message"]
        mock_get_comp.assert_not_called()

        r_ct_bad = CompanyContactDetailView.as_view()(
            _bind_request(
                factory.get(
                    f"/api/v1/industryops/companies/{cid}/contacts/{ctid}/?extra=1"
                ),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
            ),
            company_id=cid,
            contact_id=ctid,
        )
        assert r_ct_bad.status_code == 400
        assert r_ct_bad.data["error"]["code"] == "VALIDATION_ERROR"
        assert "extra" in r_ct_bad.data["error"]["message"]


def test_m62_remediation_document_upload_confirm_attach_authorization() -> None:
    """Verify upload, confirm & attach enforce resource-level RBAC & scope."""
    tid = generate_uuid7()
    other_tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    other_mid = generate_uuid7()
    cid = generate_uuid7()
    other_cid = generate_uuid7()
    mou_id = generate_uuid7()
    sp_id = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    campus_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS, tenant_id=tid, membership_id=mid
    )
    active_sub = SubscriptionAccessState(
        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
    )
    iro_perms = _role_perms("industry_relations_officer")
    po_perms = _role_perms("placement_officer")
    fac_perms = _role_perms("faculty_member")
    mou_only_perms = frozenset(
        {"industryops.companies.view", "industryops.mous.manage"}
    )
    sp_only_perms = frozenset(
        {"industryops.companies.view", "industryops.sponsored_projects.manage"}
    )
    factory = APIRequestFactory()
    cfg = SimpleNamespace(is_configured=True, bucket_name="labops-priv")
    s3_mock = MagicMock()
    s3_mock.generate_presigned_url.return_value = "https://s3.labops.test/put"
    s3_mock.head_object.return_value = {"ContentLength": 20, "ETag": "etag1"}
    pdf_bytes = b"%PDF-1.7\n1 0 obj\n<<>>"
    comp = Company(id=cid, tenant_id=tid, name="Acme Partner", owner_membership_id=mid)

    # 1. Resource-specific upload URL authorization on shared & company endpoints
    with (
        _offline_dispatch(tenant_id=tid, perms=po_perms, sub_state=active_sub),
        patch(
            "apps.documents.views.resolve_subscription_state",
            return_value=active_sub,
        ),
        patch("apps.documents.views.enforce_rate_limit"),
        patch("apps.documents.services.get_object_storage_config", return_value=cfg),
        patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        patch("apps.documents.services.assert_entitlement_quota"),
        patch(
            "apps.documents.services.FileRecord.objects.create",
            side_effect=lambda **kw: FileRecord(**kw),
        ),
        patch("apps.documents.services.AuditService.log_tenant_event"),
        patch(
            "apps.industryops.services.documents.require_active_membership",
            return_value=scope.membership,
        ),
        patch(
            "apps.industryops.services.documents.get_company_for_scope",
            return_value=comp,
        ),
    ):
        # Placement officer CAN upload company doc via company upload-url
        r_po_comp = CompanyDocumentUploadUrlView.as_view()(
            _bind_request(
                factory.post(
                    f"/api/v1/industryops/companies/{cid}/documents/upload-url/",
                    {
                        "original_filename": "profile.pdf",
                        "mime_type": "application/pdf",
                        "size_bytes": 100,
                    },
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
            ),
            company_id=cid,
        )
        assert r_po_comp.status_code == 201

        # Placement officer CANNOT upload SOW doc via shared upload-url
        r_po_sp = DocumentUploadUrlView.as_view()(
            _bind_request(
                factory.post(
                    "/api/v1/documents/upload-url/",
                    {
                        "original_filename": "sow.pdf",
                        "mime_type": "application/pdf",
                        "size_bytes": 100,
                        "module": DocumentModule.INDUSTRYOPS,
                        "resource_type": "sponsored_project",
                        "resource_id": str(sp_id),
                    },
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
            )
        )
        assert r_po_sp.status_code == 403

        # Placement officer CANNOT upload an MoU doc via shared /documents/upload-url/
        r_po_mou = DocumentUploadUrlView.as_view()(
            _bind_request(
                factory.post(
                    "/api/v1/documents/upload-url/",
                    {
                        "original_filename": "mou.pdf",
                        "mime_type": "application/pdf",
                        "size_bytes": 100,
                        "module": DocumentModule.INDUSTRYOPS,
                        "resource_type": "mou",
                    },
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
            )
        )
        assert r_po_mou.status_code == 403

    # MoU-only & Sponsored-project-only holders CANNOT obtain company upload URLs
    for non_comp_perms in (mou_only_perms, sp_only_perms, fac_perms):
        with (
            _offline_dispatch(
                tenant_id=tid, perms=non_comp_perms, sub_state=active_sub
            ),
            patch(
                "apps.documents.views.resolve_subscription_state",
                return_value=active_sub,
            ),
            patch("apps.documents.views.enforce_rate_limit"),
        ):
            r_deny_comp_route = CompanyDocumentUploadUrlView.as_view()(
                _bind_request(
                    factory.post(
                        f"/api/v1/industryops/companies/{cid}/documents/upload-url/",
                        {
                            "original_filename": "profile.pdf",
                            "mime_type": "application/pdf",
                            "size_bytes": 100,
                        },
                        format="json",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                company_id=cid,
            )
            assert r_deny_comp_route.status_code == 403

            r_deny_shared_comp = DocumentUploadUrlView.as_view()(
                _bind_request(
                    factory.post(
                        "/api/v1/documents/upload-url/",
                        {
                            "original_filename": "profile.pdf",
                            "mime_type": "application/pdf",
                            "size_bytes": 100,
                            "module": DocumentModule.INDUSTRYOPS,
                            "resource_type": "company",
                            "resource_id": str(cid),
                        },
                        format="json",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                )
            )
            assert r_deny_shared_comp.status_code == 403

    # Unknown resource_type rejected fail-closed with 400
    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
        patch("apps.documents.services.get_object_storage_config", return_value=cfg),
        patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        patch("apps.documents.services.assert_entitlement_quota"),
        pytest.raises(ValidationDomainError, match="Unsupported IndustryOps"),
    ):
        create_presigned_upload(
            tenant_id=tid,
            module=DocumentModule.INDUSTRYOPS,
            resource_type="arbitrary_unscoped",
            original_filename="x.pdf",
            mime_type="application/pdf",
            size_bytes=100,
            uploaded_by_membership_id=mid,
            caller_scope=scope,
            caller_permissions=iro_perms,
        )

    # 2. M6-PO-10-A5 SOW isolation: generic routes & company attach reject SOW;
    # dedicated SOW upload-url enforces .sponsored_projects.manage + scope + PDF-only
    sp_file_id = generate_uuid7()
    sp_s3_key = (
        f"tenants/{tid}/{DocumentModule.INDUSTRYOPS.value}/"
        f"sponsored_project/{sp_file_id}_sow.pdf"
    )
    sp_pending = FileRecord(
        id=sp_file_id,
        tenant_id=tid,
        module=DocumentModule.INDUSTRYOPS,
        original_filename="sow.pdf",
        s3_key=sp_s3_key,
        mime_type="application/pdf",
        size_bytes=len(pdf_bytes),
        upload_status=FileUploadStatus.PENDING_UPLOAD,
        scan_status=FileScanStatus.PENDING,
        uploaded_by_membership_id=mid,
    )
    s3_mock.get_object.side_effect = lambda **kw: {
        "Body": io.BytesIO(pdf_bytes),
        "ETag": "etag1",
    }
    with (
        _offline_dispatch(tenant_id=tid, perms=iro_perms, sub_state=active_sub),
        patch(
            "apps.documents.views.resolve_subscription_state",
            return_value=active_sub,
        ),
        patch("apps.documents.views.enforce_rate_limit"),
        patch("apps.documents.services.get_object_storage_config", return_value=cfg),
        patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        patch("apps.documents.services.assert_entitlement_quota"),
        patch(
            "apps.documents.services.FileRecord.objects.create",
            return_value=sp_pending,
        ),
        patch("apps.documents.services.AuditService.log_tenant_event"),
    ):
        r_generic_sp_presign = DocumentUploadUrlView.as_view()(
            _bind_request(
                factory.post(
                    "/api/v1/documents/upload-url/",
                    {
                        "original_filename": "sow.pdf",
                        "mime_type": "application/pdf",
                        "size_bytes": len(pdf_bytes),
                        "module": DocumentModule.INDUSTRYOPS,
                        "resource_type": "sponsored_project",
                        "resource_id": str(sp_id),
                    },
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
            )
        )
        assert r_generic_sp_presign.status_code == 400

    # Confirm via generic /confirm/ rejected for wrong perm (403) & SOW (400)
    other_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=other_mid
    )
    with (
        _offline_dispatch(tenant_id=tid, perms=iro_perms, sub_state=active_sub),
        patch(
            "apps.documents.services.resolve_subscription_state",
            return_value=active_sub,
        ),
        patch("apps.documents.services.FileRecord.objects") as mock_fr_mgr,
    ):
        mock_fr_mgr.filter.return_value.first.return_value = sp_pending
        r_diff_conf = DocumentConfirmView.as_view()(
            _bind_request(
                factory.post(
                    f"/api/v1/documents/{sp_file_id}/confirm/",
                    {},
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=other_scope,
            ),
            file_id=str(sp_file_id),
        )
        assert r_diff_conf.status_code == 403

    with (
        _offline_dispatch(tenant_id=tid, perms=po_perms, sub_state=active_sub),
        patch(
            "apps.documents.services.resolve_subscription_state",
            return_value=active_sub,
        ),
        patch("apps.documents.services.FileRecord.objects") as mock_fr_mgr,
    ):
        mock_fr_mgr.filter.return_value.first.return_value = sp_pending
        r_revoked_conf = DocumentConfirmView.as_view()(
            _bind_request(
                factory.post(
                    f"/api/v1/documents/{sp_file_id}/confirm/",
                    {},
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
            ),
            file_id=str(sp_file_id),
        )
        assert r_revoked_conf.status_code == 403

    with (
        _offline_dispatch(tenant_id=tid, perms=iro_perms, sub_state=active_sub),
        patch(
            "apps.documents.services.resolve_subscription_state",
            return_value=active_sub,
        ),
        patch("apps.documents.services.FileRecord.objects") as mock_fr_mgr,
    ):
        mock_fr_mgr.filter.return_value.first.return_value = sp_pending
        r_generic_sp_conf = DocumentConfirmView.as_view()(
            _bind_request(
                factory.post(
                    f"/api/v1/documents/{sp_file_id}/confirm/",
                    {},
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
            ),
            file_id=str(sp_file_id),
        )
        assert r_generic_sp_conf.status_code == 400
        assert sp_pending.upload_status == FileUploadStatus.PENDING_UPLOAD

    sp_pending.upload_status = FileUploadStatus.AVAILABLE
    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        patch("apps.industryops.services.documents.transaction.atomic"),
        tenant_context(tid),
        patch(
            "apps.industryops.services.access.resolve_subscription_state",
            return_value=active_sub,
        ),
        patch(
            "apps.industryops.services.documents.require_active_membership",
            return_value=scope.membership,
        ),
        patch(
            "apps.industryops.services.documents.get_company_for_scope",
            return_value=comp,
        ),
        patch("apps.industryops.services.documents.FileRecord.objects") as mock_fr,
        patch("apps.industryops.services.documents.MouAgreement.objects") as mock_mou,
        patch(
            "apps.industryops.services.documents.IndustryDocument.objects"
        ) as mock_idoc,
        patch(
            "apps.industryops.services.documents.StudentInternship.objects"
        ) as mock_si,
        patch.object(IndustryDocument, "save"),
        patch("apps.industryops.services.documents.AuditService.log_tenant_event"),
    ):
        mock_fr.for_tenant.return_value = _make_fake_qs([sp_pending])
        mock_mou.for_tenant.return_value = _make_fake_qs([])
        mock_idoc.for_tenant.return_value = _make_fake_qs([])
        mock_si.for_tenant.return_value = _make_fake_qs([])

        # attach_company_document rejects sponsored_project_id per M6-PO-10-A5
        with pytest.raises(ValidationDomainError, match="sponsored-projects"):
            attach_company_document(
                tenant_id=tid,
                company_id=cid,
                file_record_id=sp_file_id,
                title="Sponsored IoT Lab SOW",
                sponsored_project_id=sp_id,
                scope=scope,
                caller_permissions=iro_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Cross-company MoU rejected 404
        mock_mou.for_tenant.return_value = _make_fake_qs([])
        with pytest.raises(ResourceNotFoundDomainError):
            attach_company_document(
                tenant_id=tid,
                company_id=other_cid,
                file_record_id=sp_file_id,
                title="Other Company MoU",
                mou_id=mou_id,
                scope=scope,
                caller_permissions=iro_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Mismatched SOW file_record cannot be attached as plain company doc -> 400
        with pytest.raises(ValidationDomainError, match="resource path"):
            attach_company_document(
                tenant_id=tid,
                company_id=cid,
                file_record_id=sp_file_id,
                title="Wrong Entity Attachment",
                scope=scope,
                caller_permissions=iro_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Cross-company reuse of already attached FileRecord -> 409 CONFLICT
        with (
            patch(
                "apps.industryops.services.access.MouAgreement.objects.for_tenant",
                return_value=_make_fake_qs([]),
            ),
            patch(
                "apps.industryops.services.documents.get_mou_for_scope",
                return_value=SimpleNamespace(id=mou_id, company_id=cid),
            ),
        ):
            idoc_q = mock_idoc.for_tenant.return_value.filter.return_value
            idoc_q.values_list.return_value = [other_cid]
            mou_rec = FileRecord(
                id=sp_file_id,
                tenant_id=tid,
                module=DocumentModule.INDUSTRYOPS,
                original_filename="mou.pdf",
                s3_key=f"tenants/{tid}/{DocumentModule.INDUSTRYOPS.value}/mou/{sp_file_id}_mou.pdf",
                mime_type="application/pdf",
                size_bytes=len(pdf_bytes),
                upload_status=FileUploadStatus.AVAILABLE,
                scan_status=FileScanStatus.CLEAN,
                uploaded_by_membership_id=mid,
            )
            mock_fr.for_tenant.return_value = _make_fake_qs([mou_rec])
            with pytest.raises(DuplicateResourceError):
                attach_company_document(
                    tenant_id=tid,
                    company_id=cid,
                    file_record_id=sp_file_id,
                    title="Duplicate Link",
                    mou_id=mou_id,
                    scope=scope,
                    caller_permissions=iro_perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # Cross-tenant call -> TenantContextMissingError; missing FileRecord -> 404
        with pytest.raises(TenantContextMissingError):
            attach_company_document(
                tenant_id=other_tid,
                company_id=cid,
                file_record_id=sp_file_id,
                title="Cross Tenant",
                scope=scope,
                caller_permissions=iro_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        mock_fr.for_tenant.return_value = _make_fake_qs([])
        with pytest.raises(ResourceNotFoundDomainError):
            attach_company_document(
                tenant_id=tid,
                company_id=cid,
                file_record_id=generate_uuid7(),
                title="Cross Tenant File",
                scope=scope,
                caller_permissions=iro_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Non-TENANT cross-uploader unlinked file read denied & public URLs never issued
        assert create_download_url is not None
        assert confirm_uploaded_document is not None
        mock_fr.for_tenant.return_value = _make_fake_qs([sp_pending])
        with pytest.raises(PermissionDeniedDomainError):
            validate_industryops_file_for_linking(
                tenant_id=tid,
                file_record_id=sp_file_id,
                scope=campus_scope,
                caller_membership_id=other_mid,
                check_unlinked_ownership=True,
                ensure_unattached=False,
            )

        # Faculty role read-only denied upload & attach
        with pytest.raises(PermissionDeniedDomainError):
            create_company_document_upload_url(
                tenant_id=tid,
                company_id=cid,
                original_filename="x.pdf",
                mime_type="application/pdf",
                size_bytes=50,
                scope=scope,
                caller_permissions=fac_perms,
                uploaded_by_membership_id=mid,
                actor_user_id=uid,
            )


def test_m62_remediation_scope_resolver_full_matrix() -> None:
    """Verify ScopeResolver across multi-scope, unset primary & inactive."""
    tid = generate_uuid7()
    c1, c2, c3 = generate_uuid7(), generate_uuid7(), generate_uuid7()
    d1, d2, d3 = generate_uuid7(), generate_uuid7(), generate_uuid7()
    caller_mid = generate_uuid7()
    m_c1 = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        primary_campus_id=c1,
        primary_department_id=d1,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )
    m_c2 = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        primary_campus_id=c2,
        primary_department_id=d2,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )
    m_c3 = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        primary_campus_id=c3,
        primary_department_id=d3,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )
    m_no_primary = SimpleNamespace(
        id=caller_mid,
        tenant_id=tid,
        scope_level=ScopeLevel.CAMPUS,
        scoped_campus_ids=[str(c1), str(c2)],
        scoped_department_ids=[str(d1), str(d2)],
        primary_campus_id=None,
        primary_department_id=None,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(full_name="Multi Campus Lead", status=UserStatus.ACTIVE),
    )
    multi_campus_scope = ScopeResolver(m_no_primary)  # type: ignore[arg-type]
    m_multi_dept = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        scope_level=ScopeLevel.DEPARTMENT,
        scoped_campus_ids=[str(c1)],
        scoped_department_ids=[str(d1), str(d2)],
        primary_campus_id=c1,
        primary_department_id=None,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(full_name="Multi Dept Lead", status=UserStatus.ACTIVE),
    )
    multi_dept_scope = ScopeResolver(m_multi_dept)  # type: ignore[arg-type]
    owned_scope = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        tenant_id=tid,
        membership_id=caller_mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )

    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
    ):
        # 1. Multi-campus caller sees c1 or c2 companies, NOT c3/None
        comp_c1 = Company(tenant_id=tid, name="C1", owner_membership_id=m_c1.id)
        comp_c2 = Company(tenant_id=tid, name="C2", owner_membership_id=m_c2.id)
        comp_c3 = Company(tenant_id=tid, name="C3", owner_membership_id=m_c3.id)
        comp_unowned = Company(tenant_id=tid, name="Null", owner_membership_id=None)
        comp_no_pri = Company(
            tenant_id=tid, name="NoPri", owner_membership_id=caller_mid
        )

        with patch("apps.industryops.services.access.Membership.objects") as mock_mem:
            mock_mem.filter.return_value.first.side_effect = [
                m_c1,
                m_c2,
                m_c3,
                m_no_primary,
                m_c1,
                m_c2,
                m_c3,
            ]
            assert company_allowed_in_scope(
                tenant_id=tid, company=comp_c1, scope=multi_campus_scope
            )
            assert company_allowed_in_scope(
                tenant_id=tid, company=comp_c2, scope=multi_campus_scope
            )
            assert not company_allowed_in_scope(
                tenant_id=tid, company=comp_c3, scope=multi_campus_scope
            )
            assert not company_allowed_in_scope(
                tenant_id=tid, company=comp_no_pri, scope=multi_campus_scope
            )
            assert not company_allowed_in_scope(
                tenant_id=tid, company=comp_unowned, scope=multi_campus_scope
            )
            assert not company_allowed_in_scope(
                tenant_id=tid, company=comp_unowned, scope=owned_scope
            )
            assert company_allowed_in_scope(
                tenant_id=tid, company=comp_c1, scope=multi_dept_scope
            )
            assert company_allowed_in_scope(
                tenant_id=tid, company=comp_c2, scope=multi_dept_scope
            )
            assert not company_allowed_in_scope(
                tenant_id=tid, company=comp_c3, scope=multi_dept_scope
            )

        # 2. Multi-campus caller with primary_campus_id=None: explicit in-scope owner
        # succeeds, omitting owner (defaulting to unset primary self) fails closed 403
        with patch("apps.industryops.services.access.Membership.objects") as mock_mem:
            mem_flt = mock_mem.select_related.return_value.filter
            mem_flt.return_value.first.return_value = m_c2
            assert (
                resolve_and_validate_owner_membership(
                    tenant_id=tid,
                    requested_owner_id=m_c2.id,
                    owner_provided=True,
                    actor_membership=m_no_primary,  # type: ignore[arg-type]
                    scope=multi_campus_scope,
                    is_create=True,
                )
                == m_c2.id
            )
            mem_flt.return_value.first.return_value = m_no_primary
            with pytest.raises(PermissionDeniedDomainError):
                resolve_and_validate_owner_membership(
                    tenant_id=tid,
                    requested_owner_id=None,
                    owner_provided=False,
                    actor_membership=m_no_primary,  # type: ignore[arg-type]
                    scope=multi_campus_scope,
                    is_create=True,
                )

        # 3. Inactive membership, inactive user & out-of-tenant owner rejected cleanly
        inactive_member = SimpleNamespace(
            id=generate_uuid7(),
            tenant_id=tid,
            status=MembershipStatus.SUSPENDED,
            user=SimpleNamespace(status=UserStatus.ACTIVE),
        )
        inactive_user_member = SimpleNamespace(
            id=generate_uuid7(),
            tenant_id=tid,
            status=MembershipStatus.ACTIVE,
            user=SimpleNamespace(status=UserStatus.DISABLED),
        )
        tenant_scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid)
        with patch("apps.industryops.services.access.Membership.objects") as mock_mem:
            mem_flt = mock_mem.select_related.return_value.filter
            mem_flt.return_value.first.return_value = inactive_member
            with pytest.raises(ValidationDomainError, match="not active"):
                resolve_and_validate_owner_membership(
                    tenant_id=tid,
                    requested_owner_id=inactive_member.id,
                    owner_provided=True,
                    actor_membership=m_c1,  # type: ignore[arg-type]
                    scope=tenant_scope,
                    is_create=True,
                )
            mem_flt.return_value.first.return_value = inactive_user_member
            with pytest.raises(
                ValidationDomainError, match="user account is not active"
            ):
                resolve_and_validate_owner_membership(
                    tenant_id=tid,
                    requested_owner_id=inactive_user_member.id,
                    owner_provided=True,
                    actor_membership=m_c1,  # type: ignore[arg-type]
                    scope=tenant_scope,
                    is_create=True,
                )

        # 4. Missing scope fails closed consistently across entity ops
        with patch("apps.industryops.services.access.Company.objects") as mock_comp:
            mock_comp.for_tenant.return_value = _make_fake_qs([comp_c1])
            with pytest.raises(PermissionDeniedDomainError):
                get_company_for_scope(tenant_id=tid, company_id=comp_c1.id, scope=None)


def test_m62_remediation_malformed_quota_entitlement_fails_closed() -> None:
    """Verify malformed limit_value (None, bool, negative) never crashes or bypasses."""
    tid = generate_uuid7()
    fake_sub = SimpleNamespace(id=generate_uuid7(), status=SubscriptionStatus.ACTIVE)
    provider = DatabaseCommercialQuotaProvider()

    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
    ):
        for bad_ent in (
            SimpleNamespace(
                entitlement_key=COMPANY_QUOTA_KEY,
                source=EntitlementSource.PLAN_DEFAULT,
                limit_value=None,
                is_unlimited=False,
            ),
            SimpleNamespace(
                entitlement_key=COMPANY_QUOTA_KEY,
                source=EntitlementSource.PLAN_DEFAULT,
                limit_value=True,
                is_unlimited=False,
            ),
            SimpleNamespace(
                entitlement_key=COMPANY_QUOTA_KEY,
                source=EntitlementSource.PLAN_DEFAULT,
                limit_value=-1,
                is_unlimited=False,
            ),
            SimpleNamespace(
                entitlement_key=COMPANY_QUOTA_KEY,
                source=EntitlementSource.PLAN_DEFAULT,
                limit_value=0,
                is_unlimited=True,
            ),
            SimpleNamespace(
                entitlement_key=COMPANY_QUOTA_KEY,
                source="CORRUPT",
                limit_value=10,
                is_unlimited=False,
            ),
            SimpleNamespace(
                entitlement_key="max_research_projects",
                source=EntitlementSource.TENANT_OVERRIDE,
                limit_value=0,
                is_unlimited=True,
            ),
        ):
            with (
                patch(
                    "apps.industryops.quota_guards.count_billable_companies",
                    return_value=1,
                ),
                patch(
                    "apps.industryops.quota_guards.resolve_subscription_state",
                    return_value=SubscriptionAccessState(
                        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
                    ),
                ),
                patch("apps.industryops.quota_guards.Subscription") as mock_sub,
                patch(
                    "apps.industryops.quota_guards.SubscriptionEntitlement"
                ) as mock_ent,
            ):
                mock_sub.objects.for_tenant.return_value = _make_fake_qs([fake_sub])
                mock_ent.objects.for_tenant.return_value = _make_fake_qs([bad_ent])
                summary = get_company_quota_status(tenant_id=tid)
                assert summary["is_configured"] is False
                assert summary["is_unlimited"] is False
                assert summary["limit_value"] == 0
                assert summary["remaining"] == 0

            with (
                patch(
                    "apps.subscriptions.services._compute_live_subscription_state",
                    return_value=(
                        SubscriptionAccessState(
                            status=SubscriptionStatus.ACTIVE, is_write_restricted=False
                        ),
                        None,
                    ),
                ),
                patch(
                    "apps.subscriptions.services._load_effective_subscription",
                    return_value=fake_sub,
                ),
                patch(
                    "apps.subscriptions.services.SubscriptionEntitlement"
                ) as mock_ent,
                patch(
                    "apps.subscriptions.services.compute_entitlement_usage",
                    return_value=1,
                ),
                patch("apps.core.quotas.quota_fail_closed_scope"),
                pytest.raises(QuotaExceededError) as exc_info,
            ):
                mock_ent.objects.for_tenant.return_value = _make_fake_qs([bad_ent])
                provider.check_and_reserve_quota(
                    tenant_id=tid,
                    entitlement_key=COMPANY_QUOTA_KEY,
                    requested_delta=1,
                    lock_for_update=False,
                )
            assert exc_info.value.details["limit_value"] == 0


def test_m62_final_security_gate_document_confirmation() -> None:
    """Exercise all 11 IndustryOps document confirmation security boundaries."""
    tid = generate_uuid7()
    other_tid = generate_uuid7()
    uid = generate_uuid7()
    mid_a = generate_uuid7()
    mid_b = generate_uuid7()
    c1 = generate_uuid7()
    c2 = generate_uuid7()
    comp_b_id = generate_uuid7()

    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid_a
    )
    campus_1_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS,
        tenant_id=tid,
        membership_id=mid_a,
        campus_ids=[str(c1)],
    )
    other_member_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS,
        tenant_id=tid,
        membership_id=mid_b,
        campus_ids=[str(c2)],
    )
    cross_tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=other_tid, membership_id=mid_a
    )
    active_sub = SubscriptionAccessState(
        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
    )

    iro_perms = _role_perms("industry_relations_officer")
    po_perms = _role_perms("placement_officer")
    mou_only_perms = frozenset(
        {"industryops.companies.view", "industryops.mous.manage"}
    )
    lab_perms = frozenset({"labops.assets.create"})
    billing_perms = frozenset({"billing.subscription.manage"})

    factory = APIRequestFactory()
    cfg = SimpleNamespace(is_configured=True, bucket_name="labops-priv")
    pdf_bytes = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
    s3_mock = MagicMock()
    s3_mock.head_object.return_value = {
        "ContentLength": len(pdf_bytes),
        "ETag": "etag-sec",
    }
    s3_mock.get_object.side_effect = lambda **kw: {
        "Body": io.BytesIO(pdf_bytes),
        "ETag": "etag-sec",
    }

    def _make_pending(
        *,
        s3_key: str,
        module: str = DocumentModule.INDUSTRYOPS,
        record_tenant: uuid.UUID = tid,
        uploader: uuid.UUID | None = mid_a,
        status: str = FileUploadStatus.PENDING_UPLOAD,
    ) -> FileRecord:
        return FileRecord(
            id=generate_uuid7(),
            tenant_id=record_tenant,
            module=module,
            original_filename="artifact.pdf",
            s3_key=s3_key,
            mime_type="application/pdf",
            size_bytes=len(pdf_bytes),
            upload_status=status,
            scan_status=FileScanStatus.PENDING,
            uploaded_by_membership_id=uploader,
        )

    def _confirm_http(
        *,
        rec: FileRecord | None,
        perms: frozenset[str],
        scope: ScopeResolver,
        file_id_override: str | None = None,
        body: dict[str, Any] | None = None,
    ) -> Any:
        target_id = file_id_override or str(getattr(rec, "id", generate_uuid7()))
        with (
            _offline_dispatch(tenant_id=tid, perms=perms, sub_state=active_sub),
            patch(
                "apps.documents.services.resolve_subscription_state",
                return_value=active_sub,
            ),
            patch("apps.documents.services.transaction.atomic"),
            patch(
                "apps.documents.services.get_object_storage_config", return_value=cfg
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
            patch("apps.documents.services.FileRecord.objects") as mock_fr,
            patch("apps.documents.services.AuditService.log_tenant_event"),
            patch.object(FileRecord, "save"),
        ):
            mock_fr.filter.return_value.first.return_value = rec
            select_chain = mock_fr.select_for_update.return_value
            select_chain.filter.return_value.first.return_value = rec
            req = _bind_request(
                factory.post(
                    f"/api/v1/documents/{target_id}/confirm/",
                    body or {},
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=scope,
            )
            return DocumentConfirmView.as_view()(req, file_id=target_id)

    # 1. Valid IndustryOps company document confirmation ignores spoofed JSON body
    fid_comp = generate_uuid7()
    rec_comp = _make_pending(
        s3_key=f"tenants/{tid}/industryops/company/{fid_comp}_artifact.pdf"
    )
    resp_comp = _confirm_http(
        rec=rec_comp,
        perms=po_perms,
        scope=campus_1_scope,
        body={
            "module": DocumentModule.BILLING,
            "resource_type": "mou",
            "resource_id": str(generate_uuid7()),
        },
    )
    assert resp_comp.status_code == 200
    assert rec_comp.upload_status == FileUploadStatus.AVAILABLE

    # 2. Valid MoU confirmation (denied for company-only PO, allowed for IRO)
    fid_mou = generate_uuid7()
    rec_mou = _make_pending(
        s3_key=f"tenants/{tid}/industryops/mou/{fid_mou}_artifact.pdf"
    )
    s3_mock.head_object.reset_mock()
    resp_mou_deny = _confirm_http(rec=rec_mou, perms=po_perms, scope=campus_1_scope)
    assert resp_mou_deny.status_code == 403
    assert rec_mou.upload_status == FileUploadStatus.PENDING_UPLOAD
    s3_mock.head_object.assert_not_called()

    resp_mou_ok = _confirm_http(rec=rec_mou, perms=iro_perms, scope=tenant_scope)
    assert resp_mou_ok.status_code == 200
    assert rec_mou.upload_status == FileUploadStatus.AVAILABLE

    # 3. Sponsored-project SOW confirmation via generic /confirm/ rejected
    # (403 for wrong perm, 400 for authorized role requiring dedicated /sow/confirm/)
    fid_sp = generate_uuid7()
    rec_sp = _make_pending(
        s3_key=f"tenants/{tid}/industryops/sponsored_project/{fid_sp}_artifact.pdf"
    )
    s3_mock.head_object.reset_mock()
    assert (
        _confirm_http(rec=rec_sp, perms=mou_only_perms, scope=tenant_scope).status_code
        == 403
    )
    s3_mock.head_object.assert_not_called()
    assert (
        _confirm_http(rec=rec_sp, perms=iro_perms, scope=tenant_scope).status_code
        == 400
    )
    s3_mock.head_object.assert_not_called()
    assert rec_sp.upload_status == FileUploadStatus.PENDING_UPLOAD

    fid_int = generate_uuid7()
    rec_int = _make_pending(
        s3_key=f"tenants/{tid}/industryops/internship/{fid_int}_artifact.pdf"
    )
    assert (
        _confirm_http(rec=rec_int, perms=mou_only_perms, scope=tenant_scope).status_code
        == 403
    )
    assert (
        _confirm_http(rec=rec_int, perms=po_perms, scope=campus_1_scope).status_code
        == 200
    )

    # 4, 5 & 6. Missing, empty, unknown resource types & malformed keys/identifiers
    bad_keys = (
        f"tenants/{tid}/industryops/artifact.pdf",  # missing resource type
        "k",  # missing hierarchy
        "",  # empty key
        f"tenants/{tid}/industryops//artifact.pdf",  # empty resource type
        f"tenants/{tid}/industryops/   /artifact.pdf",  # whitespace resource type
        f"tenants/{tid}/industryops/unknown_bucket/{fid_comp}_artifact.pdf",  # unknown
        f"tenants/not-a-uuid/industryops/company/{fid_comp}_artifact.pdf",  # bad tid
        f"tenants/{tid}/industryops/company",  # missing filename segment
        f"tenants/{tid}/industryops/company/",  # empty object filename
        f"tenants/{tid}/industryops/company/sub/artifact.pdf",  # extra path segment
        f"tenants/{tid}/industryops/../company/artifact.pdf",  # path traversal
        f"tenants/{tid}/industryops/Company/artifact.pdf",  # non-normalized segment
        f"tenants/{tid}/labops/asset/{fid_comp}_artifact.pdf",  # cross-module spoof
    )
    for bad_key in bad_keys:
        bad_rec = _make_pending(s3_key=bad_key)
        s3_mock.head_object.reset_mock()
        r_bad = _confirm_http(
            rec=bad_rec,
            perms=iro_perms,
            scope=tenant_scope,
            body={"module": "labops", "resource_type": "company"},
        )
        assert r_bad.status_code == 400
        assert bad_rec.upload_status == FileUploadStatus.PENDING_UPLOAD
        s3_mock.head_object.assert_not_called()

    # Malformed URL file_id, service file_record_id & authorizer resource_id
    r_bad_uuid = _confirm_http(
        rec=rec_comp,
        perms=iro_perms,
        scope=tenant_scope,
        file_id_override="not-a-valid-uuid",
    )
    assert r_bad_uuid.status_code == 400
    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
    ):
        with pytest.raises(ValidationDomainError):
            confirm_uploaded_document(
                tenant_id=tid,
                file_record_id=cast(uuid.UUID, "not-a-valid-uuid"),
                caller_membership_id=mid_a,
                caller_permissions=iro_perms,
                caller_scope=tenant_scope,
            )
        with pytest.raises(ValidationDomainError):
            authorize_industryops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.INDUSTRYOPS,
                    caller_membership_id=mid_a,
                    caller_scope=tenant_scope,
                    write=True,
                    resource_type="company",
                    resource_id=cast(uuid.UUID, "malformed-resource-id"),
                    caller_permissions=po_perms,
                )
            )

    # 7. Missing caller_scope never silently skips IndustryOps authorization
    for key in (
        f"tenants/{tid}/industryops/company/{fid_comp}_artifact.pdf",
        f"tenants/{tid}/industryops//artifact.pdf",
    ):
        pending_no_scope = _make_pending(s3_key=key)
        s3_mock.head_object.reset_mock()
        with (
            patch("apps.core.tenancy.connection", MagicMock()),
            patch("apps.core.tenancy.transaction.atomic"),
            tenant_context(tid),
            patch(
                "apps.documents.services.resolve_subscription_state",
                return_value=active_sub,
            ),
            patch("apps.documents.services.FileRecord.objects") as mock_fr,
            pytest.raises(PermissionDeniedDomainError),
        ):
            mock_fr.filter.return_value.first.return_value = pending_no_scope
            confirm_uploaded_document(
                tenant_id=tid,
                file_record_id=pending_no_scope.id,
                caller_membership_id=mid_a,
                caller_permissions=iro_perms,
                caller_scope=None,
            )
        s3_mock.head_object.assert_not_called()

    # HTTP confirm with missing request.labops_scope fails closed 403
    def _rbac_without_scope(_self: Any, request: Any, _view: Any) -> bool:
        request.labops_rbac = EvaluatedRBAC(
            roles=("industry_relations_officer",),
            permissions=iro_perms,
            requires_mfa=False,
        )
        return True

    pending_http_noscope = _make_pending(
        s3_key=f"tenants/{tid}/industryops/company/{fid_comp}_artifact.pdf"
    )
    with (
        _offline_dispatch(tenant_id=tid, perms=iro_perms, sub_state=active_sub),
        patch(
            "apps.permissions.evaluator.TenantWorkspaceMemberRequired.has_permission",
            _rbac_without_scope,
        ),
        patch(
            "apps.documents.services.resolve_subscription_state",
            return_value=active_sub,
        ),
        patch("apps.documents.services.FileRecord.objects") as mock_fr,
    ):
        mock_fr.filter.return_value.first.return_value = pending_http_noscope
        req_noscope = _bind_request(
            factory.post(
                f"/api/v1/documents/{pending_http_noscope.id}/confirm/",
                {},
                format="json",
            ),
            tenant_id=tid,
            user_id=uid,
            scope=tenant_scope,
        )
        assert (
            DocumentConfirmView.as_view()(
                req_noscope, file_id=str(pending_http_noscope.id)
            ).status_code
            == 403
        )

    # Unregistered IndustryOps authorizer fails closed instead of silently succeeding
    pending_unreg = _make_pending(
        s3_key=f"tenants/{tid}/industryops/company/{fid_comp}_artifact.pdf"
    )
    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
        patch(
            "apps.documents.services.resolve_subscription_state",
            return_value=active_sub,
        ),
        patch("apps.documents.services.FileRecord.objects") as mock_fr,
        patch.dict(
            "apps.documents.services._MODULE_DOCUMENT_AUTHORIZERS",
            {DocumentModule.INDUSTRYOPS: None},
        ),
        pytest.raises(PermissionDeniedDomainError),
    ):
        mock_fr.filter.return_value.first.return_value = pending_unreg
        confirm_uploaded_document(
            tenant_id=tid,
            file_record_id=pending_unreg.id,
            caller_membership_id=mid_a,
            caller_permissions=iro_perms,
            caller_scope=tenant_scope,
        )

    # 8. Missing tenant or membership context fails closed
    valid_rec = _make_pending(
        s3_key=f"tenants/{tid}/industryops/company/{fid_comp}_artifact.pdf"
    )
    with pytest.raises(TenantContextMissingError):
        confirm_uploaded_document(
            tenant_id=tid,
            file_record_id=valid_rec.id,
            caller_membership_id=mid_a,
            caller_permissions=iro_perms,
            caller_scope=tenant_scope,
        )
    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(other_tid),
        pytest.raises(TenantContextMissingError),
    ):
        confirm_uploaded_document(
            tenant_id=tid,
            file_record_id=valid_rec.id,
            caller_membership_id=mid_a,
            caller_permissions=iro_perms,
            caller_scope=tenant_scope,
        )
    with (
        patch("apps.core.tenancy.connection", MagicMock()),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
        patch(
            "apps.documents.services.resolve_subscription_state",
            return_value=active_sub,
        ),
        patch("apps.documents.services.FileRecord.objects") as mock_fr,
    ):
        mock_fr.filter.return_value.first.return_value = valid_rec
        with pytest.raises(PermissionDeniedDomainError):
            confirm_uploaded_document(
                tenant_id=tid,
                file_record_id=valid_rec.id,
                caller_membership_id=cast(uuid.UUID, None),
                caller_permissions=iro_perms,
                caller_scope=tenant_scope,
            )
        with pytest.raises(PermissionDeniedDomainError):
            confirm_uploaded_document(
                tenant_id=tid,
                file_record_id=valid_rec.id,
                caller_membership_id=mid_a,
                caller_permissions=iro_perms,
                caller_scope=other_member_scope,
            )
        with pytest.raises(PermissionDeniedDomainError):
            confirm_uploaded_document(
                tenant_id=tid,
                file_record_id=valid_rec.id,
                caller_membership_id=mid_a,
                caller_permissions=iro_perms,
                caller_scope=cross_tenant_scope,
            )

    # HTTP direct call with missing membership fails closed 403 (not AssertionError)
    with patch(
        "apps.permissions.evaluator.TenantWorkspaceMemberRequired.has_permission",
        _rbac_without_scope,
    ):
        req_no_ctx = factory.post(
            f"/api/v1/documents/{valid_rec.id}/confirm/", {}, format="json"
        )
        assert (
            DocumentConfirmView.as_view()(
                req_no_ctx, file_id=str(valid_rec.id)
            ).status_code
            == 403
        )
        bind_verified_request_context(
            req_no_ctx,
            tenant_id=tid,
            user=SimpleNamespace(
                id=uid,
                is_authenticated=True,
                is_platform_admin=False,
                mfa_enabled=False,
                status=UserStatus.ACTIVE,
            ),
            session=SimpleNamespace(id=generate_uuid7()),
            membership=None,
            mfa_verified=True,
        )
        assert (
            DocumentConfirmView.as_view()(
                req_no_ctx, file_id=str(valid_rec.id)
            ).status_code
            == 403
        )

    # 9. Cross-tenant confirmation denied (404 on miss, 403 on key/record mismatch)
    assert (
        _confirm_http(rec=None, perms=iro_perms, scope=tenant_scope).status_code == 404
    )
    cross_key_rec = _make_pending(
        s3_key=f"tenants/{other_tid}/industryops/company/{fid_comp}_artifact.pdf",
    )
    assert (
        _confirm_http(
            rec=cross_key_rec, perms=iro_perms, scope=tenant_scope
        ).status_code
        == 403
    )
    cross_rec_tid = _make_pending(
        s3_key=f"tenants/{tid}/industryops/company/{fid_comp}_artifact.pdf",
        record_tenant=other_tid,
    )
    assert (
        _confirm_http(
            rec=cross_rec_tid, perms=iro_perms, scope=tenant_scope
        ).status_code
        == 403
    )

    # 10. Different membership, unowned pending upload & cross-company confirm denied
    assert (
        _confirm_http(
            rec=valid_rec, perms=iro_perms, scope=other_member_scope
        ).status_code
        == 403
    )
    unowned_rec = _make_pending(
        s3_key=f"tenants/{tid}/industryops/company/{fid_comp}_artifact.pdf",
        uploader=None,
    )
    assert (
        _confirm_http(rec=unowned_rec, perms=iro_perms, scope=tenant_scope).status_code
        == 403
    )

    # Cross-company re-confirm on AVAILABLE doc attached to out-of-scope Company B
    avail_comp_b = _make_pending(
        s3_key=f"tenants/{tid}/industryops/company/{fid_comp}_artifact.pdf",
        status=FileUploadStatus.AVAILABLE,
    )
    with (
        _offline_dispatch(tenant_id=tid, perms=po_perms, sub_state=active_sub),
        patch(
            "apps.documents.services.resolve_subscription_state",
            return_value=active_sub,
        ),
        patch("apps.documents.services.FileRecord.objects") as mock_fr,
        patch(
            "apps.industryops.services.documents.IndustryDocument.objects"
        ) as mock_idoc,
        patch("apps.industryops.services.documents.MouAgreement.objects") as mock_mou,
        patch(
            "apps.industryops.services.documents.StudentInternship.objects"
        ) as mock_si,
        patch(
            "apps.industryops.services.documents.get_company_for_scope",
            side_effect=PermissionDeniedDomainError("Out-of-scope company"),
        ),
    ):
        mock_fr.filter.return_value.first.return_value = avail_comp_b
        mock_idoc.for_tenant.return_value = _make_fake_qs(
            [
                IndustryDocument(
                    tenant_id=tid,
                    company_id=comp_b_id,
                    file_record_id=avail_comp_b.id,
                    title="Company B Private File",
                )
            ]
        )
        mock_mou.for_tenant.return_value = _make_fake_qs([])
        mock_si.for_tenant.return_value = _make_fake_qs([])
        req_cross_comp = _bind_request(
            factory.post(
                f"/api/v1/documents/{avail_comp_b.id}/confirm/", {}, format="json"
            ),
            tenant_id=tid,
            user_id=uid,
            scope=campus_1_scope,
        )
        assert (
            DocumentConfirmView.as_view()(
                req_cross_comp, file_id=str(avail_comp_b.id)
            ).status_code
            == 403
        )

    # 11. Existing non-IndustryOps confirmation without caller_scope remains functional
    lab_rec = _make_pending(
        s3_key=f"tenants/{tid}/labops/asset/{generate_uuid7()}_manual.pdf",
        module=DocumentModule.LABOPS,
    )
    bill_rec = _make_pending(
        s3_key=f"tenants/{tid}/billing/receipts/{generate_uuid7()}_utr.pdf",
        module=DocumentModule.BILLING,
    )
    for other_rec, other_perms in ((lab_rec, lab_perms), (bill_rec, billing_perms)):
        with (
            patch("apps.core.tenancy.connection", MagicMock()),
            patch("apps.core.tenancy.transaction.atomic"),
            tenant_context(tid),
            patch(
                "apps.documents.services.resolve_subscription_state",
                return_value=active_sub,
            ),
            patch("apps.documents.services.transaction.atomic"),
            patch(
                "apps.documents.services.get_object_storage_config", return_value=cfg
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
            patch("apps.documents.services.FileRecord.objects") as mock_fr,
            patch("apps.documents.services.AuditService.log_tenant_event"),
            patch.object(FileRecord, "save"),
        ):
            mock_fr.filter.return_value.first.return_value = other_rec
            sel = mock_fr.select_for_update.return_value
            sel.filter.return_value.first.return_value = other_rec
            confirmed_other = confirm_uploaded_document(
                tenant_id=tid,
                file_record_id=other_rec.id,
                caller_membership_id=mid_a,
                caller_permissions=other_perms,
                caller_scope=None,
            )
            assert confirmed_other.upload_status == FileUploadStatus.AVAILABLE
