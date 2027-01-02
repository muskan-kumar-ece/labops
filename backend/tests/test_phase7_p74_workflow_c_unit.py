"""Offline unit tests for P7.4 Stage A (Workflow C contracts, RBAC & concurrency)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from django.db.models import Q
from django.test import override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.tenancy import _CURRENT_TENANT_ID
from apps.integrations.consumers import (
    CANCELLED_PROJECT_BOOKING_REVIEW_CONSUMER_NAME,
    INTEGRATION_DISPATCH_CONSUMER_NAME,
    RESEARCH_PROJECT_STATUS_CHANGED_EVENT,
    get_registered_integration_consumers,
    handle_cancelled_project_booking_review_event,
    register_default_consumers,
    register_workflow_consumers,
)
from apps.labops.enums import (
    AssetBookingMode,
    AssetOperationalStatus,
    BookingResourceType,
    BookingStatus,
    LaboratoryStatus,
    StockTransactionType,
)
from apps.labops.events import (
    flag_approved_bookings_for_cancelled_project,
    reconcile_restored_bookings_for_resource,
    resolve_effective_booking_impact_reason,
)
from apps.labops.models import Asset, Booking, Laboratory
from apps.labops.selectors import (
    build_bookable_asset_context,
    list_bookable_assets_for_booking_selector,
)
from apps.labops.serializers import BookingSerializer
from apps.labops.services.bookings import (
    _assert_request_scope,
    check_booking_availability,
    request_booking,
)
from apps.labops.services.inventory import record_stock_movement
from apps.labops.views import (
    BookableAssetListView,
    BookingAvailabilityView,
    LinkableResearchProjectListView,
)
from apps.notifications.services import _format_event_copy
from apps.organizations.models import MembershipStatus, ScopeLevel
from apps.outbox.models import OutboxEvent
from apps.outbox.registry import OutboxConsumerRegistry
from apps.permissions.evaluator import (
    EvaluatedRBAC,
    ScopeResolver,
    evaluate_membership_rbac,
)
from apps.permissions.models import PermissionOverrideEffect
from apps.researchops.enums import ResearchProjectStatus, ResearchProjectType
from apps.researchops.selectors import (
    ResearchProjectSummary,
    _membership_has_faculty_guide_credentials,
    is_authorized_project_accessor,
    is_authorized_project_guide_or_member,
    list_linkable_research_projects,
    require_linkable_research_project,
)

pytestmark = pytest.mark.unit


@contextmanager
def _fake_tenant_ctx(tenant_id: uuid.UUID) -> Iterator[uuid.UUID]:
    token = _CURRENT_TENANT_ID.set(tenant_id)
    try:
        yield tenant_id
    finally:
        _CURRENT_TENANT_ID.reset(token)


@contextmanager
def _noop_tx(*_args: object, **_kwargs: object) -> Iterator[None]:
    yield


class _ChainQS:
    """Flexible offline chainable queryset stub."""

    def __init__(
        self,
        *,
        items: list[Any] | None = None,
        first_item: Any = None,
        exists_val: bool = False,
        values_list_items: list[Any] | None = None,
    ) -> None:
        self._items = list(items) if items is not None else []
        self._first = (
            first_item
            if first_item is not None
            else (self._items[0] if self._items else None)
        )
        self._exists = exists_val
        self._values_list = (
            list(values_list_items) if values_list_items is not None else []
        )
        self.select_for_update_called = False
        self.filter_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.update_calls: list[dict[str, Any]] = []

    def for_tenant(self, *_args: object, **_kwargs: object) -> _ChainQS:
        return self

    def filter(self, *args: Any, **kwargs: Any) -> _ChainQS:
        self.filter_calls.append((args, kwargs))
        return self

    def exclude(self, *_args: object, **_kwargs: object) -> _ChainQS:
        return self

    def select_related(self, *_args: object, **_kwargs: object) -> _ChainQS:
        return self

    def only(self, *_args: object, **_kwargs: object) -> _ChainQS:
        return self

    def order_by(self, *_args: object, **_kwargs: object) -> _ChainQS:
        return self

    def select_for_update(self, *_args: object, **_kwargs: object) -> _ChainQS:
        self.select_for_update_called = True
        return self

    def values(self, *_args: object, **_kwargs: object) -> _ChainQS:
        return self

    def values_list(self, *_args: object, **_kwargs: object) -> _ChainQS:
        return self

    def first(self) -> Any:
        return self._first

    def exists(self) -> bool:
        return self._exists

    def update(self, **kwargs: Any) -> int:
        self.update_calls.append(kwargs)
        return len(self._items)

    @property
    def query(self) -> _ChainQS:
        return self

    def clone(self) -> _ChainQS:
        return self

    def __iter__(self) -> Iterator[Any]:
        if self._values_list:
            return iter(self._values_list)
        return iter(self._items)

    def __len__(self) -> int:
        if self._values_list:
            return len(self._values_list)
        return len(self._items)


def _scope(
    level: str = ScopeLevel.TENANT,
    *,
    campus_ids: list[str] | None = None,
    dept_ids: list[str] | None = None,
    member_id: uuid.UUID | None = None,
    member_status: str = MembershipStatus.ACTIVE,
    user_status: str = UserStatus.ACTIVE,
) -> ScopeResolver:
    user = SimpleNamespace(id=generate_uuid7(), status=user_status)
    member = SimpleNamespace(
        id=member_id or generate_uuid7(),
        scope_level=level,
        status=member_status,
        user=user,
        primary_campus_id=uuid.UUID(campus_ids[0]) if campus_ids else None,
        primary_department_id=uuid.UUID(dept_ids[0]) if dept_ids else None,
        scoped_campus_ids=list(campus_ids or []),
        scoped_department_ids=list(dept_ids or []),
    )
    return ScopeResolver(cast(Any, member))


def _project_summary(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    status: str = ResearchProjectStatus.IN_PROGRESS,
    project_type: str = ResearchProjectType.INNOVATION,
) -> ResearchProjectSummary:
    return ResearchProjectSummary(
        id=project_id or generate_uuid7(),
        tenant_id=tenant_id,
        campus_id=campus_id or generate_uuid7(),
        department_id=department_id or generate_uuid7(),
        project_code="INNO-P74-01",
        title="Autonomous Drone Edge Lab",
        project_type=project_type,
        status=status,
    )


def _bind_request(
    request: Any,
    *,
    tenant_id: uuid.UUID,
    member_id: uuid.UUID,
    permissions: frozenset[str],
    scope_level: str = ScopeLevel.OWNED_ONLY,
    campus_ids: list[str] | None = None,
    dept_ids: list[str] | None = None,
) -> tuple[Any, EvaluatedRBAC]:
    user = SimpleNamespace(
        id=generate_uuid7(),
        is_authenticated=True,
        status=UserStatus.ACTIVE,
        mfa_enabled=True,
    )
    member = SimpleNamespace(
        id=member_id,
        tenant_id=tenant_id,
        scope_level=scope_level,
        status=MembershipStatus.ACTIVE,
        user=user,
        scoped_campus_ids=list(campus_ids or []),
        scoped_department_ids=list(dept_ids or []),
        primary_campus_id=uuid.UUID(campus_ids[0]) if campus_ids else None,
        primary_department_id=uuid.UUID(dept_ids[0]) if dept_ids else None,
        permission_version=1,
    )
    rbac = EvaluatedRBAC(
        roles=("faculty_member",),
        permissions=permissions,
        requires_mfa=False,
    )
    force_authenticate(request, user=user)
    bind_verified_request_context(
        request,
        tenant_id=tenant_id,
        user=user,
        membership=member,
        mfa_verified=True,
    )
    return request, rbac


# ---------------------------------------------------------------------------
# A. LinkableResearchProjectListView RBAC & explicit DENY parity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("perm_code", "expected_status"),
    [
        ("labops.bookings.request", 200),
        ("labops.bookings.approve", 200),
        ("labops.inventory.view", 200),
        ("labops.inventory.transact", 200),
        ("researchops.projects.view", 403),
    ],
)
def test_linkable_projects_view_accepts_booking_and_inventory_roles_only(
    perm_code: str,
    expected_status: int,
) -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    mid = generate_uuid7()
    factory = APIRequestFactory()
    req, rbac = _bind_request(
        factory.get("/api/v1/labops/inventory/linkable-projects/"),
        tenant_id=tid,
        member_id=mid,
        permissions=frozenset({perm_code}),
        scope_level=ScopeLevel.DEPARTMENT,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
    )
    sample = _project_summary(tenant_id=tid, campus_id=cid, department_id=did)

    with (
        override_settings(LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False),
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch("apps.permissions.evaluator.evaluate_membership_rbac", return_value=rbac),
        patch(
            "apps.labops.views.list_linkable_research_projects",
            return_value=(sample,),
        ) as m_list,
    ):
        resp = LinkableResearchProjectListView.as_view()(req)

    assert LinkableResearchProjectListView.pagination_class is None
    assert resp.status_code == expected_status
    if expected_status == 200:
        assert "count" not in resp.data
        assert resp.data["results"][0]["id"] == str(sample.id)
        assert resp.data["results"][0]["project_type"] == ResearchProjectType.INNOVATION
        m_list.assert_called_once()
        assert isinstance(m_list.call_args.kwargs["scope"], ScopeResolver)
    else:
        m_list.assert_not_called()


def test_linkable_projects_view_denies_explicit_deny_override() -> None:
    tid = generate_uuid7()
    mid = generate_uuid7()
    role_id = generate_uuid7()
    perm_req = SimpleNamespace(code="labops.bookings.request")
    membership = SimpleNamespace(
        id=mid, tenant_id=tid, permission_version=1, status=MembershipStatus.ACTIVE
    )
    deny_ov = SimpleNamespace(permission=perm_req, effect=PermissionOverrideEffect.DENY)

    with (
        patch("apps.permissions.evaluator.cache.get", return_value=None),
        patch("apps.permissions.evaluator.cache.set"),
        patch(
            "apps.permissions.evaluator.MembershipRole.objects.filter",
            return_value=_ChainQS(values_list_items=[role_id]),
        ),
        patch(
            "apps.permissions.evaluator.Role.objects.filter",
            return_value=_ChainQS(
                items=[SimpleNamespace(id=role_id, slug="faculty_member")]
            ),
        ),
        patch(
            "apps.permissions.models.RolePermission.objects.filter",
            return_value=_ChainQS(values_list_items=["labops.bookings.request"]),
        ),
        patch(
            "apps.permissions.evaluator.MembershipPermission.objects.filter",
            return_value=_ChainQS(items=[deny_ov]),
        ),
    ):
        evaluated = evaluate_membership_rbac(cast(Any, membership))

    assert "labops.bookings.request" not in evaluated.permissions

    factory = APIRequestFactory()
    req, rbac = _bind_request(
        factory.get("/api/v1/labops/inventory/linkable-projects/"),
        tenant_id=tid,
        member_id=mid,
        permissions=evaluated.permissions,
    )
    with (
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch("apps.permissions.evaluator.evaluate_membership_rbac", return_value=rbac),
    ):
        resp = LinkableResearchProjectListView.as_view()(req)
    assert resp.status_code == 403


def test_linkable_projects_view_forwards_org_filters_and_rejects_bad_params() -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    mid = generate_uuid7()
    factory = APIRequestFactory()

    req_ok, rbac = _bind_request(
        factory.get(
            f"/api/v1/labops/inventory/linkable-projects/?campus_id={cid}&department_id={did}"
        ),
        tenant_id=tid,
        member_id=mid,
        permissions=frozenset({"labops.bookings.request"}),
        scope_level=ScopeLevel.TENANT,
    )
    sample = _project_summary(tenant_id=tid, campus_id=cid, department_id=did)
    with (
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch("apps.permissions.evaluator.evaluate_membership_rbac", return_value=rbac),
        patch(
            "apps.labops.views.list_linkable_research_projects",
            return_value=(sample,),
        ) as m_list,
    ):
        resp = LinkableResearchProjectListView.as_view()(req_ok)
    assert resp.status_code == 200
    assert m_list.call_args.kwargs["campus_id"] == cid
    assert m_list.call_args.kwargs["department_id"] == did

    req_bad, rbac_bad = _bind_request(
        factory.get("/api/v1/labops/inventory/linkable-projects/?bogus=1"),
        tenant_id=tid,
        member_id=mid,
        permissions=frozenset({"labops.bookings.request"}),
        scope_level=ScopeLevel.TENANT,
    )
    with (
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=rbac_bad,
        ),
    ):
        resp_bad = LinkableResearchProjectListView.as_view()(req_bad)
    assert resp_bad.status_code == 400


def test_membership_has_faculty_guide_credentials_checks_profile_and_role() -> None:
    tid = generate_uuid7()
    mid = generate_uuid7()
    role_id = generate_uuid7()

    with _fake_tenant_ctx(tid):
        # Missing FacultyProfile -> False
        with patch(
            "apps.researchops.selectors.FacultyProfile.objects.for_tenant",
            return_value=_ChainQS(exists_val=False),
        ):
            assert (
                _membership_has_faculty_guide_credentials(
                    tenant_id=tid, membership_id=mid
                )
                is False
            )

        # FacultyProfile exists, active faculty_member role missing -> False
        with (
            patch(
                "apps.researchops.selectors.FacultyProfile.objects.for_tenant",
                return_value=_ChainQS(exists_val=True),
            ),
            patch(
                "apps.researchops.selectors.Role.objects.filter",
                return_value=_ChainQS(values_list_items=[]),
            ),
        ):
            assert (
                _membership_has_faculty_guide_credentials(
                    tenant_id=tid, membership_id=mid
                )
                is False
            )

        # FacultyProfile + active faculty_member role + MembershipRole -> True
        with (
            patch(
                "apps.researchops.selectors.FacultyProfile.objects.for_tenant",
                return_value=_ChainQS(exists_val=True),
            ),
            patch(
                "apps.researchops.selectors.Role.objects.filter",
                return_value=_ChainQS(values_list_items=[role_id]),
            ),
            patch(
                "apps.researchops.selectors.MembershipRole.objects.filter",
                return_value=_ChainQS(exists_val=True),
            ),
        ):
            assert (
                _membership_has_faculty_guide_credentials(
                    tenant_id=tid, membership_id=mid
                )
                is True
            )


# ---------------------------------------------------------------------------
# B. ResearchOps selectors: OWNED_ONLY guide/member parity & lock support
# ---------------------------------------------------------------------------


def test_is_authorized_project_guide_or_member_respects_active_credentials() -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    other_cid = generate_uuid7()
    did = generate_uuid7()
    mid = generate_uuid7()
    proj = _project_summary(tenant_id=tid, campus_id=cid, department_id=did)
    proj_row = SimpleNamespace(id=proj.id, campus_id=cid, department_id=did)
    member_scope = _scope(
        ScopeLevel.OWNED_ONLY,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
        member_id=mid,
    )
    wrong_dept_scope = _scope(
        ScopeLevel.DEPARTMENT,
        campus_ids=[str(cid)],
        dept_ids=[str(generate_uuid7())],
        member_id=mid,
    )
    empty_dept_scope = _scope(
        ScopeLevel.DEPARTMENT,
        campus_ids=[str(cid)],
        dept_ids=[],
        member_id=mid,
    )
    valid_dept_scope = _scope(
        ScopeLevel.DEPARTMENT,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
        member_id=mid,
    )
    cross_campus_scope = _scope(
        ScopeLevel.OWNED_ONLY,
        campus_ids=[str(other_cid)],
        dept_ids=[str(did)],
        member_id=mid,
    )
    no_campus_owned_scope = _scope(
        ScopeLevel.OWNED_ONLY,
        campus_ids=[],
        dept_ids=[],
        member_id=mid,
    )
    no_campus_scope = _scope(
        ScopeLevel.CAMPUS,
        campus_ids=[],
        dept_ids=[],
        member_id=mid,
    )
    tenant_scope = _scope(ScopeLevel.TENANT, member_id=mid)
    inactive_attr_scope = _scope(
        ScopeLevel.OWNED_ONLY,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
        member_id=mid,
        member_status=MembershipStatus.SUSPENDED,
    )

    with _fake_tenant_ctx(tid):
        # 1. Suspended membership attr in ScopeResolver fails closed before DB
        assert (
            is_authorized_project_guide_or_member(
                tenant_id=tid,
                project_id=proj.id,
                membership_id=mid,
                scope=inactive_attr_scope,
            )
            is False
        )

        # 2. Missing ResearchProject in tenant -> False
        with patch(
            "apps.researchops.selectors.ResearchProject.objects.for_tenant",
            return_value=_ChainQS(first_item=None),
        ):
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    membership_id=mid,
                    scope=member_scope,
                )
                is False
            )

        # 3. Direct campus boundary enforcement inside selector (negative checks)
        with (
            patch(
                "apps.researchops.selectors.ResearchProject.objects.for_tenant",
                return_value=_ChainQS(first_item=proj_row),
            ),
            patch(
                "apps.researchops.selectors._is_active_membership_in_db",
                return_value=True,
            ),
            patch(
                "apps.researchops.selectors.ResearchProjectMember.objects.for_tenant",
                return_value=_ChainQS(exists_val=True),
            ),
        ):
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    membership_id=mid,
                    scope=cross_campus_scope,
                )
                is False
            )
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    membership_id=mid,
                    scope=no_campus_owned_scope,
                )
                is False
            )
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    membership_id=mid,
                    scope=no_campus_scope,
                )
                is False
            )
            # TENANT scope passes campus check without explicit campus_ids
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    membership_id=mid,
                    scope=tenant_scope,
                )
                is True
            )

        # 4. Active ProjectGuide WITH valid faculty credentials & matching campus -> OK
        with (
            patch(
                "apps.researchops.selectors.ResearchProject.objects.for_tenant",
                return_value=_ChainQS(first_item=proj_row),
            ),
            patch(
                "apps.researchops.selectors._is_active_membership_in_db",
                return_value=True,
            ),
            patch(
                "apps.researchops.selectors.ResearchProjectMember.objects.for_tenant",
                return_value=_ChainQS(exists_val=False),
            ),
            patch(
                "apps.researchops.selectors.ProjectGuide.objects.for_tenant",
                return_value=_ChainQS(exists_val=True),
            ),
            patch(
                "apps.researchops.selectors._membership_has_faculty_guide_credentials",
                return_value=True,
            ),
        ):
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    membership_id=mid,
                    scope=member_scope,
                )
                is True
            )

        # 5. ProjectGuide WITHOUT active faculty role / FacultyProfile -> False
        with (
            patch(
                "apps.researchops.selectors.ResearchProject.objects.for_tenant",
                return_value=_ChainQS(first_item=proj_row),
            ),
            patch(
                "apps.researchops.selectors._is_active_membership_in_db",
                return_value=True,
            ),
            patch(
                "apps.researchops.selectors.ResearchProjectMember.objects.for_tenant",
                return_value=_ChainQS(exists_val=False),
            ),
            patch(
                "apps.researchops.selectors.ProjectGuide.objects.for_tenant",
                return_value=_ChainQS(exists_val=True),
            ),
            patch(
                "apps.researchops.selectors._membership_has_faculty_guide_credentials",
                return_value=False,
            ),
        ):
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    membership_id=mid,
                    scope=member_scope,
                )
                is False
            )

        # 6. Active ResearchProjectMember with matching campus -> True
        with (
            patch(
                "apps.researchops.selectors.ResearchProject.objects.for_tenant",
                return_value=_ChainQS(first_item=proj_row),
            ),
            patch(
                "apps.researchops.selectors._is_active_membership_in_db",
                return_value=True,
            ),
            patch(
                "apps.researchops.selectors.ResearchProjectMember.objects.for_tenant",
                return_value=_ChainQS(exists_val=True),
            ),
        ):
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    membership_id=mid,
                    scope=member_scope,
                )
                is True
            )

        # 7. Suspended/inactive DB membership -> False fail-closed
        with (
            patch(
                "apps.researchops.selectors.ResearchProject.objects.for_tenant",
                return_value=_ChainQS(first_item=proj_row),
            ),
            patch(
                "apps.researchops.selectors._is_active_membership_in_db",
                return_value=False,
            ),
        ):
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    membership_id=mid,
                    scope=member_scope,
                )
                is False
            )

        # 8. DEPARTMENT scope enforces matching non-empty department_ids
        with (
            patch(
                "apps.researchops.selectors.ResearchProject.objects.for_tenant",
                return_value=_ChainQS(first_item=proj_row),
            ),
            patch(
                "apps.researchops.selectors._is_active_membership_in_db",
                return_value=True,
            ),
            patch(
                "apps.researchops.selectors.ResearchProjectMember.objects.for_tenant",
                return_value=_ChainQS(exists_val=True),
            ),
        ):
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    membership_id=mid,
                    scope=wrong_dept_scope,
                )
                is False
            )
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    membership_id=mid,
                    scope=empty_dept_scope,
                )
                is False
            )
            assert (
                is_authorized_project_guide_or_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    membership_id=mid,
                    scope=valid_dept_scope,
                )
                is True
            )


def test_is_authorized_project_accessor_supports_creator_pi_and_enforces_campus() -> (
    None
):
    tid = generate_uuid7()
    cid = generate_uuid7()
    other_cid = generate_uuid7()
    did = generate_uuid7()
    creator_mid = generate_uuid7()
    pi_mid = generate_uuid7()
    stranger_mid = generate_uuid7()
    proj_id = generate_uuid7()
    proj_row = SimpleNamespace(
        id=proj_id,
        campus_id=cid,
        department_id=did,
        principal_investigator_id=pi_mid,
        created_by_membership_id=creator_mid,
    )
    creator_scope = _scope(
        ScopeLevel.OWNED_ONLY,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
        member_id=creator_mid,
    )
    pi_scope = _scope(
        ScopeLevel.OWNED_ONLY,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
        member_id=pi_mid,
    )
    cross_scope = _scope(
        ScopeLevel.OWNED_ONLY, campus_ids=[str(other_cid)], member_id=pi_mid
    )
    empty_campus_pi_scope = _scope(
        ScopeLevel.OWNED_ONLY, campus_ids=[], member_id=pi_mid
    )
    empty_campus_creator_scope = _scope(
        ScopeLevel.OWNED_ONLY, campus_ids=[], member_id=creator_mid
    )
    tenant_empty_campus_scope = _scope(
        ScopeLevel.TENANT, campus_ids=[], member_id=stranger_mid
    )
    wrong_dept_scope = _scope(
        ScopeLevel.DEPARTMENT,
        campus_ids=[str(cid)],
        dept_ids=[str(generate_uuid7())],
        member_id=pi_mid,
    )

    with (
        _fake_tenant_ctx(tid),
        patch(
            "apps.researchops.selectors.ResearchProject.objects.for_tenant",
            return_value=_ChainQS(first_item=proj_row),
        ),
        patch(
            "apps.researchops.selectors._is_active_membership_in_db",
            return_value=True,
        ),
        patch(
            "apps.researchops.selectors.ResearchProjectMember.objects.for_tenant",
            return_value=_ChainQS(exists_val=False),
        ),
        patch(
            "apps.researchops.selectors.ProjectGuide.objects.for_tenant",
            return_value=_ChainQS(exists_val=False),
        ),
    ):
        assert (
            is_authorized_project_accessor(
                tenant_id=tid,
                project_id=proj_id,
                membership_id=creator_mid,
                scope=creator_scope,
            )
            is True
        )
        assert (
            is_authorized_project_accessor(
                tenant_id=tid,
                project_id=proj_id,
                membership_id=pi_mid,
                scope=pi_scope,
            )
            is True
        )
        # Creator / PI must NOT bypass campus boundary or missing campus scope
        assert (
            is_authorized_project_accessor(
                tenant_id=tid,
                project_id=proj_id,
                membership_id=pi_mid,
                scope=cross_scope,
            )
            is False
        )
        assert (
            is_authorized_project_accessor(
                tenant_id=tid,
                project_id=proj_id,
                membership_id=pi_mid,
                scope=empty_campus_pi_scope,
            )
            is False
        )
        assert (
            is_authorized_project_accessor(
                tenant_id=tid,
                project_id=proj_id,
                membership_id=creator_mid,
                scope=empty_campus_creator_scope,
            )
            is False
        )
        # TENANT scope stays valid without explicit campus_ids; DEPARTMENT checks depts
        assert (
            is_authorized_project_accessor(
                tenant_id=tid,
                project_id=proj_id,
                membership_id=pi_mid,
                scope=tenant_empty_campus_scope,
            )
            is True
        )
        assert (
            is_authorized_project_accessor(
                tenant_id=tid,
                project_id=proj_id,
                membership_id=pi_mid,
                scope=wrong_dept_scope,
            )
            is False
        )
        assert (
            is_authorized_project_accessor(
                tenant_id=tid,
                project_id=proj_id,
                membership_id=stranger_mid,
            )
            is False
        )


def test_require_linkable_project_locks_in_tx_and_rejects_unassigned_owned_only() -> (
    None
):
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    mid = generate_uuid7()
    proj_row = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        project_code="INNO-P74-01",
        title="Autonomous Drone Edge Lab",
        project_type=ResearchProjectType.INNOVATION,
        status=ResearchProjectStatus.APPROVED,
        principal_investigator_id=None,
        created_by_membership_id=generate_uuid7(),
    )
    qs = _ChainQS(first_item=proj_row)
    owned_scope = _scope(
        ScopeLevel.OWNED_ONLY,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
        member_id=mid,
    )

    with _fake_tenant_ctx(tid):
        # Auto-selects FOR UPDATE inside active transaction
        with (
            patch(
                "apps.researchops.selectors._in_active_default_transaction",
                return_value=True,
            ),
            patch(
                "apps.researchops.selectors.ResearchProject.objects.for_tenant",
                return_value=qs,
            ),
            patch(
                "apps.researchops.selectors._owned_only_allows_project_link",
                return_value=True,
            ),
        ):
            got = require_linkable_research_project(
                tenant_id=tid,
                project_id=proj_row.id,
                scope=owned_scope,
            )
            assert got.id == proj_row.id
            assert qs.select_for_update_called is True

        # Rejects unassigned OWNED_ONLY user fail-closed
        with (
            patch(
                "apps.researchops.selectors._in_active_default_transaction",
                return_value=False,
            ),
            patch(
                "apps.researchops.selectors.ResearchProject.objects.for_tenant",
                return_value=_ChainQS(first_item=proj_row),
            ),
            patch(
                "apps.researchops.selectors._owned_only_allows_project_link",
                return_value=False,
            ),
            pytest.raises(PermissionDeniedDomainError),
        ):
            require_linkable_research_project(
                tenant_id=tid,
                project_id=proj_row.id,
                scope=owned_scope,
            )

        # Rejects CANCELLED / REJECTED / COMPLETED with ValidationDomainError
        for bad_status in (
            ResearchProjectStatus.CANCELLED,
            ResearchProjectStatus.REJECTED,
            ResearchProjectStatus.COMPLETED,
        ):
            bad_proj = SimpleNamespace(**{**proj_row.__dict__, "status": bad_status})
            with (
                patch(
                    "apps.researchops.selectors._in_active_default_transaction",
                    return_value=False,
                ),
                patch(
                    "apps.researchops.selectors.ResearchProject.objects.for_tenant",
                    return_value=_ChainQS(first_item=bad_proj),
                ),
                pytest.raises(ValidationDomainError),
            ):
                require_linkable_research_project(
                    tenant_id=tid,
                    project_id=bad_proj.id,
                    scope=None,
                )


def test_list_linkable_research_projects_fails_closed_for_inactive_owned_only() -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    inactive_scope = _scope(
        ScopeLevel.OWNED_ONLY,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
        member_status=MembershipStatus.SUSPENDED,
    )
    active_scope = _scope(
        ScopeLevel.OWNED_ONLY,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
    )
    sample_row = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        project_code="INNO-P74-01",
        title="Autonomous Drone Edge Lab",
        project_type=ResearchProjectType.INNOVATION,
        status=ResearchProjectStatus.IN_PROGRESS,
    )
    proj_qs = _ChainQS(items=[sample_row])

    with _fake_tenant_ctx(tid):
        # Suspended membership -> fail-closed empty tuple without listing projects
        assert (
            list_linkable_research_projects(tenant_id=tid, scope=inactive_scope) == ()
        )

        # Active OWNED_ONLY queries ResearchProjectMember + credentialed ProjectGuide
        with (
            patch(
                "apps.researchops.selectors._is_active_membership_in_db",
                return_value=True,
            ),
            patch(
                "apps.researchops.selectors._membership_has_faculty_guide_credentials",
                return_value=True,
            ),
            patch(
                "apps.researchops.selectors.ResearchProjectMember.objects.for_tenant",
                return_value=_ChainQS(),
            ) as m_mem,
            patch(
                "apps.researchops.selectors.ProjectGuide.objects.for_tenant",
                return_value=_ChainQS(),
            ) as m_gd,
            patch(
                "apps.researchops.selectors.ResearchProject.objects.for_tenant",
                return_value=proj_qs,
            ),
        ):
            res = list_linkable_research_projects(tenant_id=tid, scope=active_scope)
            assert len(res) == 1
            assert res[0].id == sample_row.id
            m_mem.assert_called_once()
            m_gd.assert_called_once()


def test_empty_and_cross_campus_fail_closed_preserving_tenant_scope() -> None:
    class _CampusChainQS(_ChainQS):
        def filter(self, *args: Any, **kwargs: Any) -> _ChainQS:
            super().filter(*args, **kwargs)
            if "campus_id__in" in kwargs:
                allowed = {str(cid_val) for cid_val in kwargs["campus_id__in"]}
                self._items = [it for it in self._items if str(it.campus_id) in allowed]
            return self

    tid = generate_uuid7()
    cid = generate_uuid7()
    other_cid = generate_uuid7()
    did = generate_uuid7()
    creator_mid = generate_uuid7()
    pi_mid = generate_uuid7()
    member_mid = generate_uuid7()
    proj_row = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        project_code="INNO-P74-NC",
        title="No Campus Fail Closed Edge",
        project_type=ResearchProjectType.INNOVATION,
        status=ResearchProjectStatus.APPROVED,
        principal_investigator_id=pi_mid,
        created_by_membership_id=creator_mid,
    )
    lab = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        code="LAB-NC",
        status=LaboratoryStatus.ACTIVE,
        is_bookable=True,
        lock_contained_assets=True,
        created_by_membership_id=generate_uuid7(),
        incharge_membership_id=generate_uuid7(),
    )
    asset = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab.id,
        asset_code="AST-NC",
        operational_status=AssetOperationalStatus.ACTIVE,
        is_bookable=True,
        booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
        created_by_membership_id=generate_uuid7(),
    )
    starts = datetime.now(UTC) + timedelta(days=2)
    ends = starts + timedelta(hours=2)

    empty_creator_scope = _scope(
        ScopeLevel.OWNED_ONLY, campus_ids=[], member_id=creator_mid
    )
    empty_pi_scope = _scope(ScopeLevel.OWNED_ONLY, campus_ids=[], member_id=pi_mid)
    empty_member_scope = _scope(
        ScopeLevel.OWNED_ONLY, campus_ids=[], member_id=member_mid
    )
    cross_pi_scope = _scope(
        ScopeLevel.OWNED_ONLY, campus_ids=[str(other_cid)], member_id=pi_mid
    )
    cross_member_scope = _scope(
        ScopeLevel.OWNED_ONLY, campus_ids=[str(other_cid)], member_id=member_mid
    )
    valid_creator_scope = _scope(
        ScopeLevel.OWNED_ONLY,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
        member_id=creator_mid,
    )
    valid_member_scope = _scope(
        ScopeLevel.OWNED_ONLY,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
        member_id=member_mid,
    )
    empty_campus_lvl_scope = _scope(ScopeLevel.CAMPUS, campus_ids=[], member_id=pi_mid)
    empty_dept_lvl_scope = _scope(
        ScopeLevel.DEPARTMENT, campus_ids=[str(cid)], dept_ids=[], member_id=pi_mid
    )
    tenant_scope = _scope(ScopeLevel.TENANT, campus_ids=[], member_id=pi_mid)

    with (
        _fake_tenant_ctx(tid),
        patch(
            "apps.researchops.selectors._is_active_membership_in_db",
            return_value=True,
        ),
        patch(
            "apps.researchops.selectors._membership_has_faculty_guide_credentials",
            return_value=False,
        ),
        patch(
            "apps.researchops.selectors._in_active_default_transaction",
            return_value=False,
        ),
        patch(
            "apps.researchops.selectors.ResearchProjectMember.objects.for_tenant",
            return_value=_ChainQS(exists_val=True),
        ),
        patch(
            "apps.researchops.selectors.ProjectGuide.objects.for_tenant",
            return_value=_ChainQS(exists_val=False),
        ),
        patch(
            "apps.researchops.selectors.ResearchProject.objects.for_tenant",
            side_effect=lambda *_a, **_kw: _CampusChainQS(
                items=[proj_row], first_item=proj_row
            ),
        ),
    ):
        # Empty campus fails closed on selector & require for OWNED_ONLY
        # creator/PI/member plus CAMPUS / empty-dept DEPARTMENT scopes
        for denied_scope in (
            empty_creator_scope,
            empty_pi_scope,
            empty_member_scope,
            cross_pi_scope,
            cross_member_scope,
            empty_campus_lvl_scope,
            empty_dept_lvl_scope,
        ):
            assert (
                list_linkable_research_projects(tenant_id=tid, scope=denied_scope) == ()
            )
            with pytest.raises(PermissionDeniedDomainError):
                require_linkable_research_project(
                    tenant_id=tid,
                    project_id=proj_row.id,
                    scope=denied_scope,
                )

        # Booking & stock ISSUE fail closed for empty-campus / cross-campus OWNED_ONLY
        for bad_scope in (
            empty_creator_scope,
            empty_pi_scope,
            empty_member_scope,
            cross_pi_scope,
            cross_member_scope,
        ):
            with (
                patch(
                    "apps.labops.services.bookings.transaction.atomic",
                    _noop_tx,
                ),
                patch(
                    "apps.labops.services.bookings._lock_booking_hierarchy_for_target",
                    return_value=(lab, asset, ()),
                ),
                pytest.raises(PermissionDeniedDomainError),
            ):
                request_booking(
                    tenant_id=tid,
                    resource_type=BookingResourceType.ASSET,
                    laboratory_id=None,
                    asset_id=asset.id,
                    research_project_id=proj_row.id,
                    starts_at=starts,
                    ends_at=ends,
                    purpose="Empty/cross campus should fail closed",
                    scope=bad_scope,
                    actor_user_id=generate_uuid7(),
                    actor_membership_id=bad_scope.membership.id,
                )
            with (
                patch(
                    "apps.labops.services.inventory.transaction.atomic",
                    _noop_tx,
                ),
                pytest.raises(PermissionDeniedDomainError),
            ):
                record_stock_movement(
                    tenant_id=tid,
                    consumable_id=generate_uuid7(),
                    location_id=generate_uuid7(),
                    transaction_type=StockTransactionType.ISSUE,
                    delta_quantity=Decimal("-1.000"),
                    research_project_id=proj_row.id,
                    scope=bad_scope,
                    actor_user_id=generate_uuid7(),
                    actor_membership_id=bad_scope.membership.id,
                )

        # Valid same-campus OWNED_ONLY (creator & member) and TENANT pass
        for ok_scope in (valid_creator_scope, valid_member_scope, tenant_scope):
            listed = list_linkable_research_projects(tenant_id=tid, scope=ok_scope)
            assert len(listed) == 1
            assert listed[0].id == proj_row.id
            got = require_linkable_research_project(
                tenant_id=tid,
                project_id=proj_row.id,
                scope=ok_scope,
            )
            assert got.id == proj_row.id


# ---------------------------------------------------------------------------
# C. Project-associated asset booking authorization (OWNED_ONLY parity)
# ---------------------------------------------------------------------------


def test_owned_only_asset_booking_requires_valid_project_or_asset_creator() -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    other_cid = generate_uuid7()
    did = generate_uuid7()
    mid = generate_uuid7()
    other_creator = generate_uuid7()
    scope = _scope(
        ScopeLevel.OWNED_ONLY,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
        member_id=mid,
    )
    lab = SimpleNamespace(
        id=generate_uuid7(),
        campus_id=cid,
        department_id=did,
        created_by_membership_id=other_creator,
        incharge_membership_id=other_creator,
    )
    asset = SimpleNamespace(
        id=generate_uuid7(),
        campus_id=cid,
        department_id=did,
        laboratory_id=lab.id,
        created_by_membership_id=other_creator,
    )
    proj_same = _project_summary(tenant_id=tid, campus_id=cid, department_id=did)
    proj_other_campus = _project_summary(
        tenant_id=tid, campus_id=other_cid, department_id=did
    )

    with _fake_tenant_ctx(tid):
        # 1. Valid creator/PI/guide/member on same-campus active project -> allowed
        with patch(
            "apps.labops.services.bookings.is_authorized_project_accessor",
            return_value=True,
        ) as m_auth:
            _assert_request_scope(
                tenant_id=tid,
                scope=scope,
                resource_type=BookingResourceType.ASSET,
                lab=cast(Any, lab),
                asset=cast(Any, asset),
                project_summary=proj_same,
            )
            m_auth.assert_called_once_with(
                tenant_id=tid,
                project_id=proj_same.id,
                membership_id=mid,
                scope=scope,
            )

        # 2. No project & non-creator -> PermissionDeniedDomainError
        with pytest.raises(PermissionDeniedDomainError):
            _assert_request_scope(
                tenant_id=tid,
                scope=scope,
                resource_type=BookingResourceType.ASSET,
                lab=cast(Any, lab),
                asset=cast(Any, asset),
                project_summary=None,
            )

        # 2b. OWNED_ONLY without campus scope fails closed even with same project campus
        no_campus_scope = _scope(ScopeLevel.OWNED_ONLY, campus_ids=[], member_id=mid)
        with (
            patch(
                "apps.labops.services.bookings.is_authorized_project_accessor",
                return_value=True,
            ),
            pytest.raises(PermissionDeniedDomainError),
        ):
            _assert_request_scope(
                tenant_id=tid,
                scope=no_campus_scope,
                resource_type=BookingResourceType.ASSET,
                lab=cast(Any, lab),
                asset=cast(Any, asset),
                project_summary=proj_same,
            )

        # 3. Project present, unauthorized user -> PermissionDeniedDomainError
        with (
            patch(
                "apps.labops.services.bookings.is_authorized_project_accessor",
                return_value=False,
            ),
            pytest.raises(PermissionDeniedDomainError),
        ):
            _assert_request_scope(
                tenant_id=tid,
                scope=scope,
                resource_type=BookingResourceType.ASSET,
                lab=cast(Any, lab),
                asset=cast(Any, asset),
                project_summary=proj_same,
            )

        # 4. Cross-campus project vs lab -> PermissionDeniedDomainError
        with (
            patch(
                "apps.labops.services.bookings.is_authorized_project_accessor",
                return_value=True,
            ),
            pytest.raises(PermissionDeniedDomainError),
        ):
            _assert_request_scope(
                tenant_id=tid,
                scope=scope,
                resource_type=BookingResourceType.ASSET,
                lab=cast(Any, lab),
                asset=cast(Any, asset),
                project_summary=proj_other_campus,
            )

        # 5. LABORATORY resource still denied even with valid project membership
        with (
            patch(
                "apps.labops.services.bookings.is_authorized_project_accessor",
                return_value=True,
            ),
            pytest.raises(PermissionDeniedDomainError),
        ):
            _assert_request_scope(
                tenant_id=tid,
                scope=scope,
                resource_type=BookingResourceType.LABORATORY,
                lab=cast(Any, lab),
                asset=None,
                project_summary=proj_same,
            )


def test_asset_booking_still_enforces_maintenance_and_follow_lab_lock() -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    mid = generate_uuid7()
    scope = _scope(
        ScopeLevel.OWNED_ONLY,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
        member_id=mid,
    )
    lab = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        code="LAB-P74",
        status=LaboratoryStatus.ACTIVE,
        is_bookable=True,
        lock_contained_assets=True,
        created_by_membership_id=generate_uuid7(),
        incharge_membership_id=generate_uuid7(),
    )
    maint_asset = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab.id,
        asset_code="AST-P74",
        operational_status=AssetOperationalStatus.UNDER_MAINTENANCE,
        is_bookable=True,
        booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
        created_by_membership_id=mid,
    )
    proj = _project_summary(tenant_id=tid, campus_id=cid, department_id=did)
    starts = datetime.now(UTC) + timedelta(days=1)
    ends = starts + timedelta(hours=2)

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.bookings.transaction.atomic", _noop_tx),
        patch(
            "apps.labops.services.bookings._lock_booking_hierarchy_for_target",
            return_value=(lab, maint_asset, ()),
        ),
        patch(
            "apps.labops.services.bookings.require_linkable_research_project",
            return_value=proj,
        ),
        patch(
            "apps.labops.services.bookings.is_authorized_project_accessor",
            return_value=True,
        ),
        pytest.raises(ValidationDomainError, match="UNDER_MAINTENANCE"),
    ):
        request_booking(
            tenant_id=tid,
            resource_type=BookingResourceType.ASSET,
            laboratory_id=None,
            asset_id=maint_asset.id,
            research_project_id=proj.id,
            starts_at=starts,
            ends_at=ends,
            purpose="Run sensor array",
            scope=scope,
            actor_user_id=generate_uuid7(),
            actor_membership_id=mid,
        )

    # check_booking_availability reports FOLLOW_LAB_LOCK & allows OWNED_ONLY preview
    active_asset = SimpleNamespace(
        **{
            **maint_asset.__dict__,
            "created_by_membership_id": generate_uuid7(),
            "operational_status": AssetOperationalStatus.ACTIVE,
        }
    )
    with (
        _fake_tenant_ctx(tid),
        patch(
            "apps.labops.services.bookings.Asset.objects.for_tenant",
            return_value=_ChainQS(first_item=active_asset),
        ),
        patch(
            "apps.labops.services.bookings.Laboratory.objects.for_tenant",
            return_value=_ChainQS(first_item=lab),
        ),
        patch(
            "apps.labops.services.bookings.require_linkable_research_project",
            return_value=proj,
        ) as m_req_proj,
        patch(
            "apps.labops.services.bookings.is_authorized_project_accessor",
            return_value=True,
        ),
        patch(
            "apps.labops.services.bookings._find_overlapping_blocking_bookings",
            return_value=[SimpleNamespace(id=generate_uuid7())],
        ),
    ):
        avail = check_booking_availability(
            tenant_id=tid,
            resource_type=BookingResourceType.ASSET,
            laboratory_id=None,
            asset_id=active_asset.id,
            starts_at=starts,
            ends_at=ends,
            scope=scope,
            research_project_id=proj.id,
        )
        assert avail.available is False
        assert avail.follow_lab_lock_active is True
        assert len(avail.conflicts) == 1
        m_req_proj.assert_called_once_with(
            tenant_id=tid,
            project_id=proj.id,
            scope=scope,
            lock_for_update=False,
        )

    # BookingAvailabilityView POST & GET forward research_project_id cleanly
    factory = APIRequestFactory()
    post_req, post_rbac = _bind_request(
        factory.post(
            "/api/v1/labops/bookings/availability/",
            {
                "resource_type": BookingResourceType.ASSET,
                "asset_id": str(active_asset.id),
                "research_project_id": str(proj.id),
                "starts_at": starts.isoformat(),
                "ends_at": ends.isoformat(),
            },
            format="json",
        ),
        tenant_id=tid,
        member_id=mid,
        permissions=frozenset({"labops.bookings.request"}),
        scope_level=ScopeLevel.OWNED_ONLY,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
    )
    fake_avail = SimpleNamespace(
        available=True,
        resource_bookable=True,
        follow_lab_lock_active=False,
        resource_type=BookingResourceType.ASSET,
        laboratory_id=None,
        asset_id=active_asset.id,
        reason="",
        conflicts=(),
    )
    with (
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=post_rbac,
        ),
        patch(
            "apps.permissions.org_views.resolve_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=False),
        ),
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=False),
        ),
        patch(
            "apps.labops.views.check_booking_availability",
            return_value=fake_avail,
        ) as m_avail_view,
    ):
        resp_post = BookingAvailabilityView.as_view()(post_req)
    assert resp_post.status_code == 200
    assert m_avail_view.call_args.kwargs["research_project_id"] == proj.id

    get_req, get_rbac = _bind_request(
        factory.get(
            "/api/v1/labops/bookings/availability/",
            {
                "resource_type": BookingResourceType.ASSET,
                "asset_id": str(active_asset.id),
                "research_project_id": str(proj.id),
                "starts_at": starts.isoformat(),
                "ends_at": ends.isoformat(),
            },
        ),
        tenant_id=tid,
        member_id=mid,
        permissions=frozenset({"labops.bookings.request"}),
        scope_level=ScopeLevel.OWNED_ONLY,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
    )
    with (
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=get_rbac,
        ),
        patch(
            "apps.labops.views.check_booking_availability",
            return_value=fake_avail,
        ) as m_avail_get,
    ):
        resp_get = BookingAvailabilityView.as_view()(get_req)
    assert resp_get.status_code == 200
    assert m_avail_get.call_args.kwargs["research_project_id"] == proj.id

    bad_get_req, bad_get_rbac = _bind_request(
        factory.get(
            "/api/v1/labops/bookings/availability/",
            {
                "resource_type": BookingResourceType.ASSET,
                "asset_id": str(active_asset.id),
                "research_project_id": str(proj.id),
                "starts_at": starts.isoformat(),
                "ends_at": ends.isoformat(),
                "bogus": "1",
            },
        ),
        tenant_id=tid,
        member_id=mid,
        permissions=frozenset({"labops.bookings.request"}),
        scope_level=ScopeLevel.OWNED_ONLY,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
    )
    with (
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=bad_get_rbac,
        ),
    ):
        resp_bad_get = BookingAvailabilityView.as_view()(bad_get_req)
    assert resp_bad_get.status_code == 400


# ---------------------------------------------------------------------------
# D. Atomic ResearchProject status lock & rollback in bookings & stock issue
# ---------------------------------------------------------------------------


def test_request_booking_validates_project_after_lock_and_rolls_back() -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    mid = generate_uuid7()
    scope = _scope(
        ScopeLevel.DEPARTMENT,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
        member_id=mid,
    )
    lab = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        status=LaboratoryStatus.ACTIVE,
        is_bookable=True,
        lock_contained_assets=True,
    )
    asset = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab.id,
        operational_status=AssetOperationalStatus.ACTIVE,
        is_bookable=True,
        booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
    )
    starts = datetime.now(UTC) + timedelta(days=2)
    ends = starts + timedelta(hours=3)
    call_order: list[str] = []

    @contextmanager
    def _tracking_tx(*_args: object, **_kwargs: object) -> Iterator[None]:
        call_order.append("tx_enter")
        yield
        call_order.append("tx_exit")

    def _lock_target(**_kwargs: object) -> tuple[Any, Any, tuple[Any, ...]]:
        call_order.append("lock_target")
        return lab, asset, ()

    def _reject_cancelled(**_kwargs: object) -> ResearchProjectSummary:
        call_order.append("require_project")
        raise ValidationDomainError("Project is CANCELLED.")

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.bookings.transaction.atomic", _tracking_tx),
        patch(
            "apps.labops.services.bookings._lock_booking_hierarchy_for_target",
            side_effect=_lock_target,
        ),
        patch(
            "apps.labops.services.bookings.require_linkable_research_project",
            side_effect=_reject_cancelled,
        ),
        patch("apps.labops.services.bookings.Booking.objects.create") as m_create,
        patch("apps.labops.services.bookings.AuditService.log_tenant_event") as m_audit,
        patch("apps.labops.services.bookings.OutboxService.publish") as m_outbox,
        pytest.raises(ValidationDomainError, match="CANCELLED"),
    ):
        request_booking(
            tenant_id=tid,
            resource_type=BookingResourceType.ASSET,
            laboratory_id=None,
            asset_id=asset.id,
            research_project_id=generate_uuid7(),
            starts_at=starts,
            ends_at=ends,
            purpose="Atomic race verification",
            scope=scope,
            actor_user_id=generate_uuid7(),
            actor_membership_id=mid,
        )

    assert call_order == ["tx_enter", "lock_target", "require_project"]
    m_create.assert_not_called()
    m_audit.assert_not_called()
    m_outbox.assert_not_called()


def test_record_stock_movement_locks_project_in_tx_and_blocks_return_outside_tx() -> (
    None
):
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    mid = generate_uuid7()
    proj_id = generate_uuid7()
    scope = _scope(
        ScopeLevel.DEPARTMENT,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
        member_id=mid,
    )
    call_order: list[str] = []

    @contextmanager
    def _tracking_tx(*_args: object, **_kwargs: object) -> Iterator[None]:
        call_order.append("tx_enter")
        yield
        call_order.append("tx_exit")

    def _reject_completed(**_kwargs: object) -> ResearchProjectSummary:
        call_order.append("require_project")
        raise ValidationDomainError("Project is COMPLETED.")

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.transaction.atomic", _tracking_tx),
        patch(
            "apps.labops.services.inventory.require_linkable_research_project",
            side_effect=_reject_completed,
        ),
        patch("apps.labops.services.inventory.InventoryBalance.objects") as m_bal,
        patch("apps.labops.services.inventory.StockTransaction.objects.create") as m_tx,
        pytest.raises(ValidationDomainError, match="COMPLETED"),
    ):
        record_stock_movement(
            tenant_id=tid,
            consumable_id=generate_uuid7(),
            location_id=generate_uuid7(),
            transaction_type=StockTransactionType.ISSUE,
            delta_quantity=Decimal("-2.000"),
            research_project_id=proj_id,
            scope=scope,
            actor_user_id=generate_uuid7(),
            actor_membership_id=mid,
        )

    assert call_order == ["tx_enter", "require_project"]
    m_bal.assert_not_called()
    m_tx.assert_not_called()

    # RETURN rejects project link BEFORE opening transaction.atomic()
    call_order.clear()
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.transaction.atomic", _tracking_tx),
        pytest.raises(ValidationDomainError),
    ):
        record_stock_movement(
            tenant_id=tid,
            consumable_id=generate_uuid7(),
            location_id=generate_uuid7(),
            transaction_type=StockTransactionType.RETURN,
            delta_quantity=Decimal("1.000"),
            research_project_id=proj_id,
            scope=scope,
            actor_user_id=generate_uuid7(),
            actor_membership_id=mid,
        )
    assert call_order == []


# ---------------------------------------------------------------------------
# E. Cancelled-project booking review flagging & notification pipeline
# ---------------------------------------------------------------------------


def test_workflow_consumer_registration_and_cancellation_routing() -> None:
    reg_default = OutboxConsumerRegistry()
    default_specs = register_default_consumers(reg_default)
    assert [spec.consumer_name for spec in default_specs] == [
        INTEGRATION_DISPATCH_CONSUMER_NAME
    ]
    assert [
        spec["consumer_name"] for spec in get_registered_integration_consumers()
    ] == [INTEGRATION_DISPATCH_CONSUMER_NAME]

    reg_workflow = OutboxConsumerRegistry()
    specs = register_workflow_consumers(reg_workflow)
    assert len(specs) == 1
    assert specs[0].consumer_name == CANCELLED_PROJECT_BOOKING_REVIEW_CONSUMER_NAME
    assert [
        reg.consumer_name
        for reg in reg_workflow.get_handlers(RESEARCH_PROJECT_STATUS_CHANGED_EVENT)
    ] == [CANCELLED_PROJECT_BOOKING_REVIEW_CONSUMER_NAME]

    tid = generate_uuid7()
    proj_id = generate_uuid7()
    hist_id = generate_uuid7()
    ev_in_prog = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type=RESEARCH_PROJECT_STATUS_CHANGED_EVENT,
        aggregate_type="research_project",
        aggregate_id=proj_id,
        payload={
            "data": {
                "project_id": str(proj_id),
                "to_status": ResearchProjectStatus.IN_PROGRESS,
                "history_id": str(hist_id),
            },
            "actor": {},
        },
        idempotency_key=f"prj_st:{hist_id}",
    )
    with (
        _fake_tenant_ctx(tid),
        patch(
            "apps.integrations.consumers.flag_approved_bookings_for_cancelled_project"
        ) as m_flag,
    ):
        handle_cancelled_project_booking_review_event(ev_in_prog)
        m_flag.assert_not_called()

    ev_cancel = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type=RESEARCH_PROJECT_STATUS_CHANGED_EVENT,
        aggregate_type="research_project",
        aggregate_id=proj_id,
        payload={
            "data": {
                "project_id": str(proj_id),
                "project_code": "INNO-99",
                "title": "Cancelled Edge Kit",
                "to_status": ResearchProjectStatus.CANCELLED,
                "history_id": str(hist_id),
            },
            "actor": {
                "user_id": str(generate_uuid7()),
                "membership_id": str(generate_uuid7()),
            },
        },
        idempotency_key=f"prj_st:{hist_id}",
    )
    with (
        _fake_tenant_ctx(tid),
        patch(
            "apps.integrations.consumers.flag_approved_bookings_for_cancelled_project"
        ) as m_flag,
    ):
        handle_cancelled_project_booking_review_event(ev_cancel)
        m_flag.assert_called_once()
        assert m_flag.call_args.kwargs["cancellation_ref"] == str(hist_id)
        assert m_flag.call_args.kwargs["project_id"] == proj_id


def test_flag_approved_bookings_keeps_approved_status_and_maintenance_isolated() -> (
    None
):
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    proj_id = generate_uuid7()
    active_proj_id = generate_uuid7()
    hist_id = generate_uuid7()
    lab_id = generate_uuid7()
    asset_id = generate_uuid7()
    req_mid = generate_uuid7()
    approver_mid = generate_uuid7()
    now = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)

    def _booking(
        *,
        status: str,
        ends_at: datetime,
        flagged: bool = False,
        research_project_id: uuid.UUID | None = proj_id,
    ) -> Any:
        return SimpleNamespace(
            id=generate_uuid7(),
            tenant_id=tid,
            resource_type=BookingResourceType.ASSET,
            laboratory_id=lab_id,
            asset_id=asset_id,
            research_project_id=research_project_id,
            requested_by_membership_id=req_mid,
            starts_at=ends_at - timedelta(hours=2),
            ends_at=ends_at,
            status=status,
            impact_flagged=flagged,
            updated_at=now,
            save=MagicMock(),
        )

    bk_upcoming_approved = _booking(
        status=BookingStatus.APPROVED,
        ends_at=now + timedelta(days=2),
        flagged=False,
    )
    asset_obj = SimpleNamespace(
        id=asset_id,
        laboratory_id=lab_id,
        campus_id=cid,
        department_id=did,
        operational_status=AssetOperationalStatus.ACTIVE,
        is_bookable=True,
        booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
    )
    lab_obj = SimpleNamespace(
        id=lab_id,
        campus_id=cid,
        department_id=did,
        status=LaboratoryStatus.ACTIVE,
        is_bookable=True,
        lock_contained_assets=True,
    )

    booking_qs = _ChainQS(items=[bk_upcoming_approved])

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.events.transaction.atomic", _noop_tx),
        patch("apps.labops.events.timezone.now", return_value=now),
        patch(
            "apps.labops.events.Booking.objects.for_tenant",
            return_value=booking_qs,
        ),
        patch(
            "apps.labops.events.AuditLog.objects.for_tenant",
            return_value=_ChainQS(items=[]),
        ),
        patch(
            "apps.labops.events.Asset.objects.for_tenant",
            return_value=_ChainQS(items=[asset_obj]),
        ),
        patch(
            "apps.labops.events.Laboratory.objects.for_tenant",
            return_value=_ChainQS(items=[lab_obj]),
        ),
        patch(
            "apps.labops.events.resolve_scoped_lab_recipients",
            return_value=[approver_mid],
        ) as m_recips,
        patch("apps.labops.events.AuditService.log_tenant_event") as m_audit,
        patch("apps.labops.events.OutboxService.publish") as m_outbox,
    ):
        summary = flag_approved_bookings_for_cancelled_project(
            tenant_id=tid,
            project_id=proj_id,
            project_code="INNO-P74",
            project_title="Sensor Rig",
            cancellation_ref=str(hist_id),
            actor_user_id=generate_uuid7(),
            actor_membership_id=generate_uuid7(),
        )

    assert booking_qs.select_for_update_called is True
    assert any(
        kwargs.get("research_project_id") == proj_id
        and kwargs.get("status") == BookingStatus.APPROVED
        and kwargs.get("ends_at__gt") == now
        for _args, kwargs in booking_qs.filter_calls
    )

    # Preserves APPROVED status (zero auto-cancellation), sets impact_flagged=True
    assert bk_upcoming_approved.status == BookingStatus.APPROVED
    assert bk_upcoming_approved.impact_flagged is True
    bk_upcoming_approved.save.assert_called_once_with(
        update_fields=["impact_flagged", "updated_at"]
    )
    assert summary.impacted_count == 1
    assert summary.booking_ids == (bk_upcoming_approved.id,)
    assert summary.recipient_membership_ids == (approver_mid,)
    assert m_recips.call_args.kwargs["permission_codes"] == ("labops.bookings.approve",)
    m_audit.assert_called_once()
    assert m_audit.call_args.kwargs["action"] == "labops.booking.impact_flagged"
    assert (
        m_audit.call_args.kwargs["changes"]["impact_reason"]
        == "RESEARCH_PROJECT_CANCELLED"
    )
    assert (
        m_audit.call_args.kwargs["changes"]["booking_status_preserved"]
        == BookingStatus.APPROVED
    )
    m_outbox.assert_called_once()
    assert m_outbox.call_args.kwargs["idempotency_key"] == (
        f"prj-cancel-bk-review:{proj_id}:{hist_id}"
    )
    assert (
        m_outbox.call_args.kwargs["data"]["impact_reason"]
        == "RESEARCH_PROJECT_CANCELLED"
    )

    # Re-running same cancellation history reference when audit exists -> no-op
    existing_audit = SimpleNamespace(
        resource_id=bk_upcoming_approved.id,
        changes={"project_cancel_history_id": str(hist_id)},
    )
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.events.transaction.atomic", _noop_tx),
        patch("apps.labops.events.timezone.now", return_value=now),
        patch(
            "apps.labops.events.Booking.objects.for_tenant",
            return_value=_ChainQS(items=[bk_upcoming_approved]),
        ),
        patch(
            "apps.labops.events.AuditLog.objects.for_tenant",
            return_value=_ChainQS(items=[existing_audit]),
        ),
        patch("apps.labops.events.AuditService.log_tenant_event") as m_audit2,
        patch("apps.labops.events.OutboxService.publish") as m_outbox2,
    ):
        dup_summary = flag_approved_bookings_for_cancelled_project(
            tenant_id=tid,
            project_id=proj_id,
            cancellation_ref=str(hist_id),
        )
    assert dup_summary.impacted_count == 0
    m_audit2.assert_not_called()
    m_outbox2.assert_not_called()

    # Maintenance restoration must NEVER clear CANCELLED-project booking review flags
    bk_cancelled_proj = _booking(
        status=BookingStatus.APPROVED,
        ends_at=now + timedelta(days=3),
        flagged=True,
        research_project_id=proj_id,
    )
    bk_active_proj = _booking(
        status=BookingStatus.APPROVED,
        ends_at=now + timedelta(days=3),
        flagged=True,
        research_project_id=active_proj_id,
    )
    cancelled_summary = _project_summary(
        tenant_id=tid,
        project_id=proj_id,
        campus_id=cid,
        department_id=did,
        status=ResearchProjectStatus.CANCELLED,
    )
    active_summary = _project_summary(
        tenant_id=tid,
        project_id=active_proj_id,
        campus_id=cid,
        department_id=did,
        status=ResearchProjectStatus.IN_PROGRESS,
    )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.events.timezone.now", return_value=now),
        patch(
            "apps.labops.events.Booking.objects.for_tenant",
            return_value=_ChainQS(items=[bk_cancelled_proj, bk_active_proj]),
        ),
        patch(
            "apps.labops.events.get_research_project_summaries_by_ids",
            return_value={proj_id: cancelled_summary, active_proj_id: active_summary},
        ),
        patch(
            "apps.labops.events._asset_is_unobstructed_for_restoration",
            return_value=True,
        ),
        patch("apps.labops.events._collect_impact_recipients", return_value=()),
        patch("apps.labops.events.AuditService.log_tenant_event"),
        patch("apps.labops.events.OutboxService.publish"),
    ):
        restored = reconcile_restored_bookings_for_resource(
            tenant_id=tid,
            resource_type=BookingResourceType.ASSET,
            resource_id=asset_id,
            resource_code="AST-P74",
            resource_name="Oscilloscope",
            actor_user_id=None,
            actor_membership_id=None,
            laboratory=cast(Any, lab_obj),
            asset=cast(Any, asset_obj),
        )

    assert restored.cleared_count == 1
    assert restored.booking_ids == (bk_active_proj.id,)
    assert bk_cancelled_proj.impact_flagged is True
    assert bk_active_proj.impact_flagged is False

    # Notification copy formatting differentiates project cancellation vs maintenance
    cancel_ev = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type="labops.booking.impact_flagged",
        payload={
            "data": {
                "impact_reason": "RESEARCH_PROJECT_CANCELLED",
                "project_code": "INNO-P74",
                "project_title": "Sensor Rig",
                "affected_count": 2,
                "action_url": "/labops/bookings",
            }
        },
        idempotency_key=f"prj-cancel-bk-review:{proj_id}:{hist_id}",
    )
    title_cancel, body_cancel, url_cancel, _ = _format_event_copy(cancel_ev)
    assert "INNO-P74" in title_cancel
    assert "remain APPROVED" in body_cancel
    assert url_cancel == "/labops/bookings"

    maint_ev = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type="labops.booking.impact_flagged",
        payload={
            "data": {
                "impact_reason": "UNDER_MAINTENANCE",
                "resource_name": "Oscilloscope",
                "affected_count": 1,
                "action_url": "/labops/bookings",
            }
        },
        idempotency_key=f"maint:{generate_uuid7()}",
    )
    title_maint, body_maint, _, _ = _format_event_copy(maint_ev)
    assert "Oscilloscope" in title_maint
    assert "flagged" in body_maint.lower()


# ---------------------------------------------------------------------------
# G. Stage B — BookableAssetListView 11-row RBAC/DENY matrix & selector
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("permissions", "flag_enabled", "expected_status"),
    [
        (frozenset({"labops.bookings.request"}), False, 200),
        (frozenset({"labops.bookings.approve"}), False, 200),
        (frozenset({"labops.assets.view"}), False, 200),
        (frozenset({"labops.bookings.view"}), False, 403),
        (frozenset({"labops.bookings.view"}), True, 200),
        (frozenset({"labops.laboratories.view"}), False, 403),
        (frozenset({"labops.inventory.view"}), False, 403),
        (frozenset(), False, 403),
    ],
)
def test_bookable_assets_view_permission_matrix(
    permissions: frozenset[str],
    flag_enabled: bool,
    expected_status: int,
) -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    mid = generate_uuid7()
    lab = Laboratory(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_type_id=generate_uuid7(),
        code="LAB-B01",
        name="Robotics Arena",
        status=LaboratoryStatus.ACTIVE,
        is_bookable=True,
        lock_contained_assets=True,
    )
    asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab.id,
        category_id=generate_uuid7(),
        asset_code="AST-B01",
        name="Lidar Rig",
        operational_status=AssetOperationalStatus.ACTIVE,
        is_bookable=True,
        booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
    )

    factory = APIRequestFactory()
    req, rbac = _bind_request(
        factory.get("/api/v1/labops/bookings/bookable-assets/"),
        tenant_id=tid,
        member_id=mid,
        permissions=permissions,
        scope_level=ScopeLevel.TENANT,
    )

    with (
        override_settings(LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=flag_enabled),
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch("apps.permissions.evaluator.evaluate_membership_rbac", return_value=rbac),
        patch(
            "apps.labops.views.list_bookable_assets_for_booking_selector",
            return_value=[asset],
        ) as m_list,
        patch(
            "apps.labops.views.build_bookable_asset_context",
            return_value={"labs_by_id": {lab.id: lab}},
        ),
    ):
        resp = BookableAssetListView.as_view()(req)

    assert resp.status_code == expected_status
    if expected_status == 200:
        assert resp.data["count"] == 1
        row = resp.data["results"][0]
        assert row["id"] == str(asset.id)
        assert row["asset_code"] == "AST-B01"
        assert row["laboratory_code"] == "LAB-B01"
        assert row["laboratory_name"] == "Robotics Arena"
        assert row["effective_is_bookable"] is True
        assert "purchase_cost_paise" not in row
        assert "qr_svg" not in row
        assert "created_by_membership_id" not in row
        m_list.assert_called_once()
    else:
        m_list.assert_not_called()


def test_bookable_assets_view_deny_and_grant_override_scenarios() -> None:
    """C-01 OR+DENY matrix: partial DENY, sole DENY, full DENY, and GRANT."""
    tid = generate_uuid7()
    mid = generate_uuid7()
    role_id = generate_uuid7()
    factory = APIRequestFactory()

    def _eval_with_overrides(
        *,
        role_perms: list[str],
        deny_codes: tuple[str, ...] = (),
        grant_codes: tuple[str, ...] = (),
    ) -> Any:
        membership = SimpleNamespace(
            id=mid,
            tenant_id=tid,
            permission_version=1,
            status=MembershipStatus.ACTIVE,
        )
        overrides = [
            SimpleNamespace(
                permission=SimpleNamespace(code=code),
                effect=PermissionOverrideEffect.DENY,
            )
            for code in deny_codes
        ] + [
            SimpleNamespace(
                permission=SimpleNamespace(code=code),
                effect=PermissionOverrideEffect.GRANT,
            )
            for code in grant_codes
        ]
        with (
            patch("apps.permissions.evaluator.cache.get", return_value=None),
            patch("apps.permissions.evaluator.cache.set"),
            patch(
                "apps.permissions.evaluator.MembershipRole.objects.filter",
                return_value=_ChainQS(values_list_items=[role_id]),
            ),
            patch(
                "apps.permissions.evaluator.Role.objects.filter",
                return_value=_ChainQS(
                    items=[SimpleNamespace(id=role_id, slug="faculty_member")]
                ),
            ),
            patch(
                "apps.permissions.models.RolePermission.objects.filter",
                return_value=_ChainQS(values_list_items=role_perms),
            ),
            patch(
                "apps.permissions.evaluator.MembershipPermission.objects.filter",
                return_value=_ChainQS(items=overrides),
            ),
        ):
            return evaluate_membership_rbac(cast(Any, membership))

    # Row 9 (C-01 #1): request + assets.view, DENY assets.view -> 200 via request
    eval_partial_deny = _eval_with_overrides(
        role_perms=["labops.bookings.request", "labops.assets.view"],
        deny_codes=("labops.assets.view",),
    )
    assert "labops.assets.view" not in eval_partial_deny.permissions
    assert "labops.bookings.request" in eval_partial_deny.permissions
    req_ok, rbac_partial = _bind_request(
        factory.get("/api/v1/labops/bookings/bookable-assets/"),
        tenant_id=tid,
        member_id=mid,
        permissions=eval_partial_deny.permissions,
    )
    with (
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=rbac_partial,
        ),
        patch(
            "apps.labops.views.list_bookable_assets_for_booking_selector",
            return_value=[],
        ),
        patch(
            "apps.labops.views.build_bookable_asset_context",
            return_value={"labs_by_id": {}},
        ),
    ):
        assert BookableAssetListView.as_view()(req_ok).status_code == 200

    # Row 10 (C-01 #2): request only, DENY request -> 403
    eval_sole_deny = _eval_with_overrides(
        role_perms=["labops.bookings.request"],
        deny_codes=("labops.bookings.request",),
    )
    req_deny1, rbac_deny1 = _bind_request(
        factory.get("/api/v1/labops/bookings/bookable-assets/"),
        tenant_id=tid,
        member_id=mid,
        permissions=eval_sole_deny.permissions,
    )
    with (
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=rbac_deny1,
        ),
    ):
        assert BookableAssetListView.as_view()(req_deny1).status_code == 403

    # Row 11 (C-01 #3 + GRANT): DENY both -> 403; GRANT request -> 200
    eval_all_deny = _eval_with_overrides(
        role_perms=["labops.bookings.request", "labops.assets.view"],
        deny_codes=("labops.bookings.request", "labops.assets.view"),
    )
    req_deny2, rbac_deny2 = _bind_request(
        factory.get("/api/v1/labops/bookings/bookable-assets/"),
        tenant_id=tid,
        member_id=mid,
        permissions=eval_all_deny.permissions,
    )
    with (
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=rbac_deny2,
        ),
    ):
        assert BookableAssetListView.as_view()(req_deny2).status_code == 403

    eval_grant = _eval_with_overrides(
        role_perms=["labops.laboratories.view"],
        grant_codes=("labops.bookings.request",),
    )
    req_grant, rbac_grant = _bind_request(
        factory.get("/api/v1/labops/bookings/bookable-assets/"),
        tenant_id=tid,
        member_id=mid,
        permissions=eval_grant.permissions,
    )
    with (
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=rbac_grant,
        ),
        patch(
            "apps.labops.views.list_bookable_assets_for_booking_selector",
            return_value=[],
        ),
        patch(
            "apps.labops.views.build_bookable_asset_context",
            return_value={"labs_by_id": {}},
        ),
    ):
        assert BookableAssetListView.as_view()(req_grant).status_code == 200


def test_bookable_assets_view_query_params_and_selector_scope_filters() -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    lid = generate_uuid7()
    pid = generate_uuid7()
    mid = generate_uuid7()
    factory = APIRequestFactory()

    req_ok, rbac = _bind_request(
        factory.get(
            "/api/v1/labops/bookings/bookable-assets/",
            {
                "search": "Spectro",
                "campus_id": str(cid),
                "laboratory_id": str(lid),
                "research_project_id": str(pid),
                "page": "1",
                "page_size": "10",
            },
        ),
        tenant_id=tid,
        member_id=mid,
        permissions=frozenset({"labops.bookings.request"}),
    )
    with (
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch("apps.permissions.evaluator.evaluate_membership_rbac", return_value=rbac),
        patch(
            "apps.labops.views.list_bookable_assets_for_booking_selector",
            return_value=[],
        ) as m_sel,
        patch(
            "apps.labops.views.build_bookable_asset_context",
            return_value={"labs_by_id": {}},
        ),
    ):
        resp_ok = BookableAssetListView.as_view()(req_ok)
    assert resp_ok.status_code == 200
    assert m_sel.call_args.kwargs == {
        "tenant_id": tid,
        "scope": m_sel.call_args.kwargs["scope"],
        "campus_id": cid,
        "laboratory_id": lid,
        "research_project_id": pid,
        "search": "Spectro",
    }

    req_bad, rbac_bad = _bind_request(
        factory.get("/api/v1/labops/bookings/bookable-assets/?unknown=1"),
        tenant_id=tid,
        member_id=mid,
        permissions=frozenset({"labops.bookings.request"}),
    )
    with (
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=rbac_bad,
        ),
    ):
        assert BookableAssetListView.as_view()(req_bad).status_code == 400

    # Direct selector OWNED_ONLY logic (w/ & w/o project + empty campus)
    class _SelectorQS(_ChainQS):
        def __init__(self) -> None:
            super().__init__()
            self.none_called = False

        def none(self) -> _SelectorQS:
            self.none_called = True
            return self

    asset_qs_empty = _SelectorQS()
    lab_qs = _SelectorQS()
    scope_empty_campus = _scope(ScopeLevel.OWNED_ONLY, campus_ids=[], member_id=mid)
    with (
        patch(
            "apps.labops.selectors.require_matching_tenant", return_value=tid
        ),
        patch(
            "apps.labops.selectors.Asset.objects.for_tenant",
            return_value=asset_qs_empty,
        ),
        patch(
            "apps.labops.selectors.Laboratory.objects.for_tenant",
            return_value=lab_qs,
        ),
        patch("apps.labops.selectors.Exists", side_effect=lambda _q: Q()),
    ):
        list_bookable_assets_for_booking_selector(
            tenant_id=tid,
            scope=scope_empty_campus,
        )
    assert asset_qs_empty.none_called is True

    # OWNED_ONLY without project filters created_by_membership_id + campus_ids
    asset_qs_own = _SelectorQS()
    scope_own = _scope(ScopeLevel.OWNED_ONLY, campus_ids=[str(cid)], member_id=mid)
    with (
        patch("apps.labops.selectors.require_matching_tenant", return_value=tid),
        patch(
            "apps.labops.selectors.Asset.objects.for_tenant",
            return_value=asset_qs_own,
        ),
        patch(
            "apps.labops.selectors.Laboratory.objects.for_tenant",
            return_value=lab_qs,
        ),
        patch("apps.labops.selectors.Exists", side_effect=lambda _q: Q()),
    ):
        list_bookable_assets_for_booking_selector(tenant_id=tid, scope=scope_own)
    assert any(
        kw.get("created_by_membership_id") == mid
        and kw.get("campus_id__in") == (str(cid),)
        for _, kw in asset_qs_own.filter_calls
    )

    # OWNED_ONLY with project on same campus filters campus_id=project.campus_id
    proj = _project_summary(tenant_id=tid, project_id=pid, campus_id=cid)
    asset_qs_proj = _SelectorQS()
    with (
        patch("apps.labops.selectors.require_matching_tenant", return_value=tid),
        patch(
            "apps.labops.selectors.Asset.objects.for_tenant",
            return_value=asset_qs_proj,
        ),
        patch(
            "apps.labops.selectors.Laboratory.objects.for_tenant",
            return_value=lab_qs,
        ),
        patch("apps.labops.selectors.Exists", side_effect=lambda _q: Q()),
        patch(
            "apps.labops.selectors.require_linkable_research_project",
            return_value=proj,
        ) as m_req_proj,
    ):
        list_bookable_assets_for_booking_selector(
            tenant_id=tid,
            scope=scope_own,
            research_project_id=pid,
            campus_id=cid,
            laboratory_id=lid,
            search="Lidar",
        )
    m_req_proj.assert_called_once_with(
        tenant_id=tid, project_id=pid, scope=scope_own, lock_for_update=False
    )
    assert any(
        kw.get("campus_id") == cid for _, kw in asset_qs_proj.filter_calls
    )
    assert not any(
        "created_by_membership_id" in kw for _, kw in asset_qs_proj.filter_calls
    )

    # Empty context helper avoids DB calls; non-empty hydrates labs_by_id
    sample_lab = _b_lab(tid, cid, generate_uuid7())
    sample_asset = _b_asset(tid, sample_lab)
    with patch("apps.labops.selectors.require_matching_tenant", return_value=tid):
        assert build_bookable_asset_context(tenant_id=tid, assets=[]) == {
            "labs_by_id": {}
        }

    class _LabContextQS:
        def filter(self, *_a: Any, **_k: Any) -> _LabContextQS:
            return self

        def only(self, *_a: Any) -> list[Laboratory]:
            return [sample_lab]

    with (
        patch("apps.labops.selectors.require_matching_tenant", return_value=tid),
        patch(
            "apps.labops.selectors.Laboratory.objects.for_tenant",
            return_value=_LabContextQS(),
        ),
    ):
        assert build_bookable_asset_context(
            tenant_id=tid, assets=[sample_asset]
        ) == {"labs_by_id": {sample_lab.id: sample_lab}}

    # OWNED_ONLY fails closed if project campus_id is outside membership campus_ids
    other_cid = generate_uuid7()
    asset_qs_out_campus = _SelectorQS()
    with (
        patch("apps.labops.selectors.require_matching_tenant", return_value=tid),
        patch(
            "apps.labops.selectors.require_linkable_research_project",
            return_value=SimpleNamespace(id=pid, campus_id=other_cid),
        ),
        patch(
            "apps.labops.selectors.Asset.objects.for_tenant",
            return_value=asset_qs_out_campus,
        ),
        patch("apps.labops.selectors.Exists", side_effect=lambda _q: Q()),
        patch(
            "apps.labops.selectors.Laboratory.objects.for_tenant",
            return_value=_SelectorQS(),
        ),
    ):
        list_bookable_assets_for_booking_selector(
            tenant_id=tid, scope=scope_own, research_project_id=pid
        )
    assert asset_qs_out_campus.none_called is True

    # AUD-M74SB-04: non-OWNED_ONLY narrow to project campus & reject mismatch
    did = sample_lab.department_id
    for lvl, c_ids, d_ids in [
        (ScopeLevel.TENANT, [str(cid), str(other_cid)], [str(did)]),
        (ScopeLevel.CAMPUS, [str(cid), str(other_cid)], [str(did)]),
        (ScopeLevel.DEPARTMENT, [str(cid)], [str(did)]),
    ]:
        scope_non_own = _scope(lvl, campus_ids=c_ids, dept_ids=d_ids, member_id=mid)
        scoped_qs = _SelectorQS()
        with (
            patch("apps.labops.selectors.require_matching_tenant", return_value=tid),
            patch(
                "apps.labops.selectors.require_linkable_research_project",
                return_value=proj,
            ),
            patch(
                "apps.labops.selectors.Asset.objects.for_tenant",
                return_value=scoped_qs,
            ),
            patch(
                "apps.labops.selectors.Laboratory.objects.for_tenant",
                return_value=lab_qs,
            ),
            patch("apps.labops.selectors.Exists", side_effect=lambda _q: Q()),
            patch.object(
                scope_non_own, "filter_queryset", return_value=scoped_qs
            ) as m_fq,
        ):
            list_bookable_assets_for_booking_selector(
                tenant_id=tid, scope=scope_non_own, research_project_id=pid
            )
        m_fq.assert_called_once()
        assert any(
            kw.get("campus_id") == proj.campus_id for _, kw in scoped_qs.filter_calls
        )

    # Conflicting client-supplied campus_id cannot override project campus
    for conflict_scope in (_scope(ScopeLevel.TENANT, member_id=mid), scope_own):
        conflict_qs = _SelectorQS()
        with (
            patch("apps.labops.selectors.require_matching_tenant", return_value=tid),
            patch(
                "apps.labops.selectors.require_linkable_research_project",
                return_value=proj,
            ),
            patch(
                "apps.labops.selectors.Asset.objects.for_tenant",
                return_value=conflict_qs,
            ),
            patch(
                "apps.labops.selectors.Laboratory.objects.for_tenant",
                return_value=lab_qs,
            ),
            patch("apps.labops.selectors.Exists", side_effect=lambda _q: Q()),
        ):
            list_bookable_assets_for_booking_selector(
                tenant_id=tid,
                scope=conflict_scope,
                campus_id=other_cid,
                research_project_id=pid,
            )
        assert conflict_qs.none_called is True


# ---------------------------------------------------------------------------
# H. Stage B — 12-scenario effective BookingSerializer.impact_reason matrix
# ---------------------------------------------------------------------------


def _b_lab(
    tid: uuid.UUID,
    cid: uuid.UUID,
    did: uuid.UUID,
    *,
    status: str = LaboratoryStatus.ACTIVE,
    is_bookable: bool = True,
    lock_contained_assets: bool = True,
) -> Laboratory:
    return Laboratory(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_type_id=generate_uuid7(),
        code="LAB-EFF",
        name="Effective Lab",
        status=status,
        is_bookable=is_bookable,
        lock_contained_assets=lock_contained_assets,
    )


def _b_asset(
    tid: uuid.UUID,
    lab: Laboratory,
    *,
    operational_status: str = AssetOperationalStatus.ACTIVE,
    is_bookable: bool = True,
    booking_mode: str = AssetBookingMode.FOLLOW_LAB_LOCK,
) -> Asset:
    return Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=lab.campus_id,
        department_id=lab.department_id,
        laboratory_id=lab.id,
        category_id=generate_uuid7(),
        asset_code="AST-EFF",
        name="Effective Rig",
        operational_status=operational_status,
        is_bookable=is_bookable,
        booking_mode=booking_mode,
    )


def _b_booking(
    tid: uuid.UUID,
    *,
    resource_type: str = BookingResourceType.ASSET,
    lab: Laboratory | None = None,
    asset: Asset | None = None,
    project_id: uuid.UUID | None = None,
    impact_flagged: bool = True,
) -> Booking:
    now = datetime(2027, 2, 1, 10, 0, tzinfo=UTC)
    is_lab = resource_type == BookingResourceType.LABORATORY
    is_asset = resource_type == BookingResourceType.ASSET
    return Booking(
        id=generate_uuid7(),
        tenant_id=tid,
        resource_type=resource_type,
        laboratory_id=lab.id if is_lab and lab else None,
        asset_id=asset.id if is_asset and asset else None,
        research_project_id=project_id,
        requested_by_membership_id=generate_uuid7(),
        starts_at=now + timedelta(days=1),
        ends_at=now + timedelta(days=1, hours=2),
        purpose="Stage B impact serialization verification",
        status=BookingStatus.APPROVED,
        impact_flagged=impact_flagged,
        created_at=now,
        updated_at=now,
    )


def _audit_evt(action: str, impact_reason: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        action=action,
        created_at=datetime(2027, 2, 1, 12, 0, tzinfo=UTC),
        actor_membership_id=None,
        changes={"impact_reason": impact_reason} if impact_reason else {},
    )


def test_booking_serializer_effective_impact_reason_all_12_scenarios() -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    active_lab = _b_lab(tid, cid, did)
    active_asset = _b_asset(tid, active_lab)
    active_proj = _project_summary(
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        status=ResearchProjectStatus.IN_PROGRESS,
    )
    cancelled_proj = _project_summary(
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        status=ResearchProjectStatus.CANCELLED,
    )
    rejected_proj = _project_summary(
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        status=ResearchProjectStatus.REJECTED,
    )

    def _serialize(
        bk: Booking,
        *,
        lab: Laboratory | None,
        asset: Asset | None = None,
        proj: ResearchProjectSummary | None = None,
        events: list[Any] | None = None,
    ) -> Any:
        ctx = {
            "laboratories": {lab.id: lab} if lab else {},
            "assets": {asset.id: asset} if asset else {},
            "memberships": {},
            "approvals": {bk.id: []},
            "audit_events": {bk.id: events or []},
            "research_projects": {proj.id: proj} if proj else {},
        }
        return BookingSerializer(bk, context=ctx).data["impact_reason"]

    # 1. impact_flagged=False always returns None (even w/ stale events)
    b1 = _b_booking(
        tid, asset=active_asset, project_id=cancelled_proj.id, impact_flagged=False
    )
    assert (
        _serialize(
            b1,
            lab=active_lab,
            asset=active_asset,
            proj=cancelled_proj,
            events=[
                _audit_evt(
                    "labops.booking.impact_flagged", "RESEARCH_PROJECT_CANCELLED"
                )
            ],
        )
        is None
    )

    # 2. CANCELLED / REJECTED project keeps RESEARCH_PROJECT_CANCELLED on active asset
    b2_cancel = _b_booking(tid, asset=active_asset, project_id=cancelled_proj.id)
    b2_reject = _b_booking(tid, asset=active_asset, project_id=rejected_proj.id)
    assert (
        _serialize(b2_cancel, lab=active_lab, asset=active_asset, proj=cancelled_proj)
        == "RESEARCH_PROJECT_CANCELLED"
    )
    assert (
        _serialize(b2_reject, lab=active_lab, asset=active_asset, proj=rejected_proj)
        == "RESEARCH_PROJECT_CANCELLED"
    )

    # 3. Cancelled project takes priority even when asset is also under maintenance
    maint_asset = _b_asset(
        tid, active_lab, operational_status=AssetOperationalStatus.UNDER_MAINTENANCE
    )
    b3 = _b_booking(tid, asset=maint_asset, project_id=cancelled_proj.id)
    assert (
        _serialize(
            b3,
            lab=active_lab,
            asset=maint_asset,
            proj=cancelled_proj,
            events=[
                _audit_evt(
                    "labops.booking.impact_flagged", "ASSET_UNDER_MAINTENANCE"
                )
            ],
        )
        == "RESEARCH_PROJECT_CANCELLED"
    )

    # 4. Active asset outage UNDER_MAINTENANCE
    b4 = _b_booking(tid, asset=maint_asset, project_id=active_proj.id)
    assert (
        _serialize(
            b4,
            lab=active_lab,
            asset=maint_asset,
            proj=active_proj,
            events=[
                _audit_evt(
                    "labops.booking.impact_flagged", "ASSET_UNDER_MAINTENANCE"
                )
            ],
        )
        == "ASSET_UNDER_MAINTENANCE"
    )

    # 5. Active CALIBRATION_FAILED outage (sets asset UNDER_MAINTENANCE)
    b5 = _b_booking(tid, asset=maint_asset)
    assert (
        _serialize(
            b5,
            lab=active_lab,
            asset=maint_asset,
            events=[_audit_evt("labops.booking.impact_flagged", "CALIBRATION_FAILED")],
        )
        == "CALIBRATION_FAILED"
    )

    # 6. Asset BOOKABILITY_DISABLED (is_bookable=False while ACTIVE)
    unbookable_asset = _b_asset(tid, active_lab, is_bookable=False)
    b6 = _b_booking(tid, asset=unbookable_asset)
    assert (
        _serialize(
            b6,
            lab=active_lab,
            asset=unbookable_asset,
            events=[
                _audit_evt("labops.booking.impact_flagged", "BOOKABILITY_DISABLED")
            ],
        )
        == "BOOKABILITY_DISABLED"
    )

    # 7. Decommissioned asset overrides older maintenance/calibration reasons
    decomm_asset = _b_asset(
        tid, active_lab, operational_status=AssetOperationalStatus.DECOMMISSIONED
    )
    b7 = _b_booking(tid, asset=decomm_asset)
    assert (
        _serialize(
            b7,
            lab=active_lab,
            asset=decomm_asset,
            events=[
                _audit_evt("labops.booking.impact_flagged", "CALIBRATION_FAILED"),
                _audit_evt("labops.booking.impact_flagged", "ASSET_DECOMMISSIONED"),
            ],
        )
        == "ASSET_DECOMMISSIONED"
    )

    # 8. Parent LABORATORY_LOCKED (asset FOLLOW_LAB_LOCK) & lab status changed
    locked_lab = _b_lab(
        tid, cid, did, status=LaboratoryStatus.ACTIVE, is_bookable=False
    )
    follow_asset = _b_asset(
        tid, locked_lab, booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK
    )
    b8_asset = _b_booking(tid, asset=follow_asset)
    assert (
        _serialize(
            b8_asset,
            lab=locked_lab,
            asset=follow_asset,
            events=[_audit_evt("labops.booking.impact_flagged", "LABORATORY_LOCKED")],
        )
        == "LABORATORY_LOCKED"
    )
    maint_lab = _b_lab(tid, cid, did, status=LaboratoryStatus.UNDER_MAINTENANCE)
    b8_lab = _b_booking(
        tid, resource_type=BookingResourceType.LABORATORY, lab=maint_lab
    )
    assert (
        _serialize(
            b8_lab,
            lab=maint_lab,
            events=[
                _audit_evt(
                    "labops.booking.impact_flagged", "LABORATORY_STATUS_CHANGED"
                )
            ],
        )
        == "LABORATORY_STATUS_CHANGED"
    )

    # 9. Pure TRANSFERRED event onto active unlocked lab returns None
    b9 = _b_booking(tid, asset=active_asset)
    assert (
        _serialize(
            b9,
            lab=active_lab,
            asset=active_asset,
            events=[_audit_evt("labops.booking.impact_flagged", "TRANSFERRED")],
        )
        is None
    )

    # 10. Obstructed asset with subsequent TRANSFERRED surfaces active outage reason
    b10 = _b_booking(tid, asset=maint_asset)
    assert (
        _serialize(
            b10,
            lab=active_lab,
            asset=maint_asset,
            events=[
                _audit_evt("labops.booking.impact_flagged", "ASSET_UNDER_MAINTENANCE"),
                _audit_evt("labops.booking.impact_flagged", "TRANSFERRED"),
            ],
        )
        == "ASSET_UNDER_MAINTENANCE"
    )

    # 11. Restored unobstructed resource without impact_cleared returns None
    b11 = _b_booking(tid, asset=active_asset, project_id=active_proj.id)
    assert (
        _serialize(
            b11,
            lab=active_lab,
            asset=active_asset,
            proj=active_proj,
            events=[
                _audit_evt(
                    "labops.booking.impact_flagged", "RESEARCH_PROJECT_CANCELLED"
                ),
                _audit_evt("labops.booking.impact_flagged", "CALIBRATION_FAILED"),
            ],
        )
        is None
    )

    # 12. Post-impact_cleared new obstruction falls back cleanly, ignoring stale history
    b12 = _b_booking(tid, asset=unbookable_asset, project_id=active_proj.id)
    assert (
        _serialize(
            b12,
            lab=active_lab,
            asset=unbookable_asset,
            proj=active_proj,
            events=[
                _audit_evt("labops.booking.impact_flagged", "ASSET_UNDER_MAINTENANCE"),
                _audit_evt("labops.booking.impact_cleared"),
            ],
        )
        == "BOOKABILITY_DISABLED"
    )

    # Extra unit coverage on missing lab fallback and remaining live-match branches
    assert (
        resolve_effective_booking_impact_reason(
            booking=b8_lab,
            laboratory=None,
            asset=None,
            project_summary=None,
            audit_events=[],
        )
        == "LABORATORY_STATUS_CHANGED"
    )
    assert (
        resolve_effective_booking_impact_reason(
            booking=b8_lab,
            laboratory=_b_lab(tid, cid, did, is_bookable=False),
            asset=None,
            project_summary=None,
            audit_events=[
                _audit_evt("labops.booking.impact_flagged", "UNKNOWN_REASON"),
                _audit_evt("labops.booking.impact_flagged", "LABORATORY_LOCKED"),
            ],
        )
        == "LABORATORY_LOCKED"
    )
    assert (
        resolve_effective_booking_impact_reason(
            booking=b8_lab,
            laboratory=maint_lab,
            asset=None,
            project_summary=None,
            audit_events=[
                _audit_evt("labops.booking.impact_flagged", "UNKNOWN_REASON"),
            ],
        )
        == "LABORATORY_STATUS_CHANGED"
    )
    inact_lab = _b_lab(tid, cid, did, status=LaboratoryStatus.INACTIVE)
    inact_lab_asset = _b_asset(tid, inact_lab)
    b_inact_lab_asset = _b_booking(tid, asset=inact_lab_asset)
    assert (
        resolve_effective_booking_impact_reason(
            booking=b_inact_lab_asset,
            laboratory=inact_lab,
            asset=inact_lab_asset,
            project_summary=None,
            audit_events=[
                _audit_evt("labops.booking.impact_flagged", "LABORATORY_STATUS_CHANGED")
            ],
        )
        == "LABORATORY_STATUS_CHANGED"
    )
    assert (
        resolve_effective_booking_impact_reason(
            booking=b_inact_lab_asset,
            laboratory=None,
            asset=inact_lab_asset,
            project_summary=None,
            audit_events=[
                _audit_evt("labops.booking.impact_flagged", "LABORATORY_STATUS_CHANGED")
            ],
        )
        == "LABORATORY_STATUS_CHANGED"
    )
    assert (
        resolve_effective_booking_impact_reason(
            booking=b_inact_lab_asset,
            laboratory=_b_lab(
                tid,
                cid,
                did,
                status=LaboratoryStatus.UNDER_MAINTENANCE,
                lock_contained_assets=True,
            ),
            asset=inact_lab_asset,
            project_summary=None,
            audit_events=[
                _audit_evt("labops.booking.impact_flagged", "LABORATORY_STATUS_CHANGED")
            ],
        )
        == "LABORATORY_STATUS_CHANGED"
    )
    assert (
        resolve_effective_booking_impact_reason(
            booking=_b_booking(tid, asset=maint_asset),
            laboratory=active_lab,
            asset=None,
            project_summary=None,
            audit_events=[],
        )
        == "ASSET_INACTIVE"
    )
    assert (
        resolve_effective_booking_impact_reason(
            booking=_b_booking(tid, asset=maint_asset),
            laboratory=active_lab,
            asset=maint_asset,
            project_summary=None,
            audit_events=[
                _audit_evt("labops.booking.approved"),
                SimpleNamespace(
                    action="labops.booking.impact_flagged",
                    changes="not-a-dict",
                    created_at=datetime(2027, 2, 1, 12, 0, tzinfo=UTC),
                ),
                _audit_evt("labops.booking.impact_flagged", "UNKNOWN_ASSET_REASON"),
            ],
        )
        == "ASSET_UNDER_MAINTENANCE"
    )
    assert (
        resolve_effective_booking_impact_reason(
            booking=_b_booking(tid, asset=inact_lab_asset),
            laboratory=inact_lab,
            asset=inact_lab_asset,
            project_summary=None,
            audit_events=[],
        )
        == "LABORATORY_STATUS_CHANGED"
    )
    locked_lab = _b_lab(tid, cid, did, is_bookable=False, lock_contained_assets=True)
    locked_lab_asset = _b_asset(tid, locked_lab)
    assert (
        resolve_effective_booking_impact_reason(
            booking=_b_booking(tid, asset=locked_lab_asset),
            laboratory=locked_lab,
            asset=locked_lab_asset,
            project_summary=None,
            audit_events=[],
        )
        == "LABORATORY_LOCKED"
    )
