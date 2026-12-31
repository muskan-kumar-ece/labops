"""Comprehensive M5.2 unit tests for Faculty Profiles, Student Profiles & Lifecycle."""

from __future__ import annotations

import importlib
import inspect
import uuid
from contextlib import nullcontext
from datetime import date, timedelta
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.db.models import F, UniqueConstraint
from django.db.models.functions import Lower, Trim
from django.utils import timezone

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    QuotaExceededError,
    ResourceNotFoundDomainError,
    SubscriptionExpiredError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.core.quotas import (
    CommercialQuotaProvider,
    SubscriptionAccessState,
    register_commercial_quota_provider,
)
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.organizations.models import (
    Campus,
    Department,
    Membership,
    MembershipStatus,
    OrgUnitStatus,
    ScopeLevel,
)
from apps.permissions.evaluator import ScopeResolver
from apps.researchops import models as researchops_models
from apps.researchops.enums import (
    ALLOWED_PROJECT_STATUS_TRANSITIONS,
    IncubationStage,
    ResearchProjectStatus,
    ResearchProjectType,
    StudentProfileStatus,
)
from apps.researchops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.researchops.models import (
    FacultyProfile,
    InnovationProject,
    ProjectStatusHistory,
    ResearchProject,
    StudentProfile,
)
from apps.researchops.quota_guards import (
    FACULTY_RESEARCH_QUOTA_KEY,
    STUDENT_PROJECT_QUOTA_KEY,
)
from apps.researchops.services import (
    InnovationProjectInput,
    assert_campus_department_scope,
    create_faculty_profile,
    create_research_project,
    create_student_profile,
    filter_projects_by_scope,
    get_faculty_profile,
    get_research_project,
    get_student_profile,
    list_faculty_profiles,
    list_project_status_history,
    list_research_projects,
    list_student_profiles,
    normalize_pagination_window,
    require_active_department,
    require_writable_subscription,
    transition_research_project_status,
    update_faculty_profile,
    update_research_project,
    update_student_profile,
)
from apps.researchops.services.profiles import (
    _assert_student_in_scope,
    _filter_students_by_scope,
    _run_validator,
)
from apps.subscriptions.models import SubscriptionStatus


def _offline_tenant(tid: uuid.UUID) -> tuple[Any, Any, Any]:
    """Bind tenant_context offline without touching live PostgreSQL."""
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
    return (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
    )


def _fake_scope(
    *,
    membership_id: uuid.UUID,
    scope_level: str = ScopeLevel.TENANT,
    campus_ids: tuple[uuid.UUID, ...] = (),
    department_ids: tuple[uuid.UUID, ...] = (),
) -> ScopeResolver:
    scope = MagicMock(spec=ScopeResolver)
    scope.scope_level = scope_level
    scope.campus_ids = tuple(str(c) for c in campus_ids)
    scope.department_ids = tuple(str(d) for d in department_ids)
    scope.membership = MagicMock(id=membership_id)

    def _allows_location(
        *,
        campus_id: uuid.UUID | str | None = None,
        department_id: uuid.UUID | str | None = None,
        owner_membership_id: uuid.UUID | str | None = None,
    ) -> bool:
        if scope_level == ScopeLevel.TENANT:
            return True
        if scope_level == ScopeLevel.CAMPUS:
            return campus_id is not None and str(campus_id) in scope.campus_ids
        if scope_level == ScopeLevel.DEPARTMENT:
            return (
                department_id is not None and str(department_id) in scope.department_ids
            )
        return owner_membership_id is not None and str(owner_membership_id) == str(
            membership_id
        )

    def _allows_object(
        obj: Any,
        *,
        campus_attr: str | None = "campus_id",
        department_attr: str | None = "department_id",
        owner_attrs: tuple[str, ...] = ("created_by_membership_id",),
    ) -> bool:
        matched_owner: Any = None
        for attr in owner_attrs:
            val = getattr(obj, attr, None)
            if val is not None and str(val) == str(membership_id):
                matched_owner = val
                break
        if matched_owner is None and owner_attrs:
            for attr in owner_attrs:
                val = getattr(obj, attr, None)
                if val is not None:
                    matched_owner = val
                    break
        return _allows_location(
            campus_id=getattr(obj, campus_attr, None) if campus_attr else None,
            department_id=(
                getattr(obj, department_attr, None) if department_attr else None
            ),
            owner_membership_id=matched_owner,
        )

    scope.allows_location.side_effect = _allows_location
    scope.allows_object.side_effect = _allows_object
    scope.filter_queryset.side_effect = lambda qs, **_: qs
    return cast(ScopeResolver, scope)


def _fake_membership(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID | None = None,
    status_val: str = MembershipStatus.ACTIVE,
    user_status: str = UserStatus.ACTIVE,
    full_name: str = "Dr. Ananya Rao",
    employee_code: str = "FAC-101",
) -> Membership:
    user = MagicMock()
    user.id = generate_uuid7()
    user.status = user_status
    user.full_name = full_name
    member = MagicMock(spec=Membership)
    member.id = membership_id or generate_uuid7()
    member.tenant_id = tenant_id
    member.status = status_val
    member.user = user
    member.employee_code = employee_code
    return cast(Membership, member)


def _fake_dept(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    status_val: str = OrgUnitStatus.ACTIVE,
) -> Department:
    dept = MagicMock(spec=Department)
    dept.id = department_id or generate_uuid7()
    dept.tenant_id = tenant_id
    dept.campus_id = campus_id or generate_uuid7()
    dept.status = status_val
    dept.code = "CSE"
    dept.name = "Computer Science"
    return cast(Department, dept)


class _FakeQuotaProvider(CommercialQuotaProvider):
    def __init__(
        self,
        *,
        limit: int | None = 5,
        write_restricted: bool = False,
        sub_status: str = SubscriptionStatus.ACTIVE,
    ) -> None:
        self.limit = limit
        self.write_restricted = write_restricted
        self.sub_status = sub_status
        self.calls: list[tuple[uuid.UUID, str, int]] = []

    def check_and_reserve_quota(
        self,
        *,
        tenant_id: uuid.UUID,
        entitlement_key: str,
        requested_delta: int = 1,
        lock_for_update: bool = True,
        verify_within_limit: bool = False,
        allow_write_restricted: bool = False,
    ) -> None:
        if self.write_restricted and not allow_write_restricted:
            raise SubscriptionExpiredError()
        self.calls.append((tenant_id, entitlement_key, requested_delta))
        from apps.core.quotas import resolve_entitlement_usage

        usage = resolve_entitlement_usage(
            tenant_id=tenant_id, entitlement_key=entitlement_key
        )
        if self.limit is not None and usage is not None:
            from apps.core.exceptions import QuotaExceededError

            if usage + requested_delta > self.limit:
                raise QuotaExceededError(
                    f"Capacity limit reached for '{entitlement_key}'."
                )

    def get_subscription_state(
        self, *, tenant_id: uuid.UUID
    ) -> SubscriptionAccessState | None:
        return SubscriptionAccessState(
            status=self.sub_status,
            is_write_restricted=self.write_restricted,
        )


def test_access_helpers_and_pagination_unit() -> None:
    """Verify M5.2 access helpers: pagination bounds, department hierarchy & sub."""
    assert normalize_pagination_window(limit=10, offset=5) == (10, 5)
    for bad_lim, bad_off in (
        (0, 0),
        (101, 0),
        (True, 0),
        (10, -1),
        (10, False),
    ):
        with pytest.raises(ValidationDomainError):
            normalize_pagination_window(
                limit=cast(Any, bad_lim), offset=cast(Any, bad_off)
            )

    tid = uuid.uuid4()
    cid = uuid.uuid4()
    other_cid = uuid.uuid4()
    did = uuid.uuid4()
    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        dept = _fake_dept(tenant_id=tid, campus_id=cid, department_id=did)
        campus = MagicMock(spec=Campus, id=cid, status=OrgUnitStatus.ACTIVE)
        with (
            patch("apps.researchops.services.access.Department") as mock_dept,
            patch("apps.researchops.services.access.Campus") as mock_campus,
        ):
            dept_only = mock_dept.objects.for_tenant.return_value.filter.return_value
            dept_only.only.return_value.first.return_value = dept
            camp_only = mock_campus.objects.for_tenant.return_value.filter.return_value
            camp_only.only.return_value.first.return_value = campus

            assert (
                require_active_department(
                    tenant_id=tid, department_id=did, campus_id=cid
                )
                == dept
            )

            with pytest.raises(ValidationDomainError, match="campus"):
                require_active_department(
                    tenant_id=tid, department_id=did, campus_id=other_cid
                )

            dept.status = OrgUnitStatus.INACTIVE
            with pytest.raises(ValidationDomainError, match="not active"):
                require_active_department(tenant_id=tid, department_id=did)

            dept.status = OrgUnitStatus.ACTIVE
            campus.status = OrgUnitStatus.INACTIVE
            with pytest.raises(ValidationDomainError, match="campus is not active"):
                require_active_department(tenant_id=tid, department_id=did)

            camp_only.only.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                require_active_department(tenant_id=tid, department_id=did)

            dept_only.only.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                require_active_department(tenant_id=tid, department_id=did)

        with pytest.raises(PermissionDeniedDomainError):
            assert_campus_department_scope(
                scope=None,
                campus_id=cid,
                department_id=did,
                action_label="Testing",
            )
        assert_campus_department_scope(
            scope=None,
            campus_id=cid,
            department_id=did,
            action_label="Internal",
            trusted_internal=True,
        )

        provider = _FakeQuotaProvider(
            write_restricted=True, sub_status=SubscriptionStatus.GRACE_PERIOD
        )
        register_commercial_quota_provider(provider)
        with pytest.raises(SubscriptionExpiredError):
            require_writable_subscription(tenant_id=tid)


def test_faculty_profile_create_update_aggregate_and_list_unit() -> None:
    """Verify Work Package A: 1:1 membership, validation, scope, audit & aggregates."""
    tid = uuid.uuid4()
    other_tid = uuid.uuid4()
    cid = uuid.uuid4()
    other_cid = uuid.uuid4()
    did = uuid.uuid4()
    other_did = uuid.uuid4()
    uid = uuid.uuid4()
    actor_mid = uuid.uuid4()
    target_mid = uuid.uuid4()
    scope_tenant = _fake_scope(membership_id=actor_mid)
    scope_own = _fake_scope(membership_id=actor_mid, scope_level=ScopeLevel.OWNED_ONLY)
    scope_dept = _fake_scope(
        membership_id=actor_mid,
        scope_level=ScopeLevel.DEPARTMENT,
        department_ids=(did,),
    )
    perms = frozenset({"researchops.profiles.manage", "researchops.projects.view"})
    oversight_perms = perms | {"researchops.projects.approve"}
    register_commercial_quota_provider(_FakeQuotaProvider(limit=5))

    with pytest.raises(TenantContextMissingError):
        create_faculty_profile(
            tenant_id=tid,
            membership_id=target_mid,
            department_id=did,
            scope=scope_tenant,
            caller_permissions=perms,
            actor_user_id=uid,
            actor_membership_id=actor_mid,
        )

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        with pytest.raises(TenantContextMissingError):
            create_faculty_profile(
                tenant_id=other_tid,
                membership_id=target_mid,
                department_id=did,
                scope=scope_tenant,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )

        with pytest.raises(PermissionDeniedDomainError):
            create_faculty_profile(
                tenant_id=tid,
                membership_id=target_mid,
                department_id=did,
                scope=scope_tenant,
                caller_permissions={"researchops.projects.view"},
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )

        actor_m = _fake_membership(tenant_id=tid, membership_id=actor_mid)
        target_m = _fake_membership(tenant_id=tid, membership_id=target_mid)
        dept = _fake_dept(tenant_id=tid, campus_id=cid, department_id=did)
        other_dept = _fake_dept(
            tenant_id=tid, campus_id=other_cid, department_id=other_did
        )

        # Inactive target membership and cross-tenant membership failures
        inactive_m = _fake_membership(
            tenant_id=tid,
            membership_id=target_mid,
            status_val=MembershipStatus.SUSPENDED,
        )
        with (
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                side_effect=[actor_m, ResourceNotFoundDomainError("missing")],
            ),
            pytest.raises(ResourceNotFoundDomainError),
        ):
            create_faculty_profile(
                tenant_id=tid,
                membership_id=target_mid,
                department_id=did,
                scope=scope_tenant,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
        with (
            patch("apps.researchops.services.access.Membership") as mock_access_mem,
            pytest.raises(ValidationDomainError),
        ):
            mock_access_mem.objects.select_related.return_value.filter.return_value.first.side_effect = [  # noqa: E501
                actor_m,
                inactive_m,
            ]
            create_faculty_profile(
                tenant_id=tid,
                membership_id=target_mid,
                department_id=did,
                scope=scope_tenant,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )

        # OWNED_ONLY blocked creating colleague profile
        with (
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                side_effect=[actor_m, target_m],
            ),
            patch(
                "apps.researchops.services.profiles.require_active_department",
                return_value=dept,
            ),
            pytest.raises(PermissionDeniedDomainError),
        ):
            create_faculty_profile(
                tenant_id=tid,
                membership_id=target_mid,
                department_id=did,
                scope=scope_own,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )

        # Colleague without .approve blocked creating target_mid's profile (Gate #4)
        with (
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                side_effect=[actor_m, target_m],
            ),
            pytest.raises(PermissionDeniedDomainError),
        ):
            create_faculty_profile(
                tenant_id=tid,
                membership_id=target_mid,
                department_id=did,
                scope=scope_dept,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )

        # Field validation failures (ORCID, Scopus, Scholar URL, research_areas)
        bad_kwargs_list: list[dict[str, Any]] = [
            {"orcid_id": "not-an-orcid"},
            {"scopus_id": "SCOPUS-123"},
            {"google_scholar_url": "javascript:alert(1)"},
            {"research_areas": ["AI", "  "]},
            {"research_areas": "AI"},
            {"designation": "X" * 101},
        ]
        for bad_kw in bad_kwargs_list:
            with (
                patch(
                    "apps.researchops.services.profiles.require_active_membership",
                    side_effect=[actor_m, target_m],
                ),
                patch(
                    "apps.researchops.services.profiles.require_active_department",
                    return_value=dept,
                ),
                pytest.raises(ValidationDomainError),
            ):
                create_faculty_profile(
                    tenant_id=tid,
                    membership_id=target_mid,
                    department_id=did,
                    scope=scope_tenant,
                    caller_permissions=oversight_perms,
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                    **bad_kw,
                )

        # Duplicate 1:1 profile prevented with DuplicateResourceError (409)
        with (
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                side_effect=[actor_m, target_m],
            ),
            patch(
                "apps.researchops.services.profiles.require_active_department",
                return_value=dept,
            ),
            patch("apps.researchops.services.profiles.transaction.atomic"),
            patch("apps.researchops.services.profiles.Membership"),
            patch("apps.researchops.services.profiles.FacultyProfile") as mock_fp,
        ):
            mock_fp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = True  # noqa: E501
            with pytest.raises(DuplicateResourceError):
                create_faculty_profile(
                    tenant_id=tid,
                    membership_id=target_mid,
                    department_id=did,
                    scope=scope_tenant,
                    caller_permissions=oversight_perms,
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )

        # Happy path creation with normalized ORCID & deduplicated areas
        created_fp = FacultyProfile(
            id=uuid.uuid4(),
            tenant_id=tid,
            membership_id=target_mid,
            campus_id=cid,
            department_id=did,
            designation="Professor",
            highest_qualification="Ph.D.",
            research_areas=["AI", "Robotics"],
            orcid_id="0000-0001-2345-678X",
            scopus_id="57201234567",
            google_scholar_url="https://scholar.google.com/citations?user=abc",
            bio="Distributed robotics research.",
        )
        created_fp.updated_at = timezone.now()
        with (
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                side_effect=[actor_m, target_m],
            ),
            patch(
                "apps.researchops.services.profiles.require_active_department",
                return_value=dept,
            ),
            patch("apps.researchops.services.profiles.transaction.atomic"),
            patch("apps.researchops.services.profiles.Membership"),
            patch("apps.researchops.services.profiles.FacultyProfile") as mock_fp,
            patch("apps.researchops.services.profiles.AuditService") as mock_audit,
        ):
            mock_fp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = False  # noqa: E501
            fp_inst = created_fp
            fp_inst.clean_fields = MagicMock()  # type: ignore[method-assign]
            fp_inst.clean = MagicMock()  # type: ignore[method-assign]
            fp_inst.save = MagicMock()  # type: ignore[method-assign]
            mock_fp.return_value = fp_inst

            res = create_faculty_profile(
                tenant_id=tid,
                membership_id=target_mid,
                department_id=did,
                designation="  Professor ",
                highest_qualification="Ph.D.",
                research_areas=["AI", "ai", "Robotics"],
                orcid_id="https://orcid.org/0000-0001-2345-678x",
                scopus_id="57201234567",
                google_scholar_url="https://scholar.google.com/citations?user=abc",
                bio="Distributed robotics research.",
                scope=scope_dept,
                caller_permissions=oversight_perms,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
            assert res is fp_inst
            assert mock_fp.call_args.kwargs["orcid_id"] == "0000-0001-2345-678X"
            assert mock_fp.call_args.kwargs["research_areas"] == ["AI", "Robotics"]
            fp_inst.save.assert_called_once()
            mock_audit.log_tenant_event.assert_called_once()
            assert (
                mock_audit.log_tenant_event.call_args.kwargs["action"]
                == "researchops.faculty_profile_created"
            )

        # Update: structured diff, peer without .approve blocked, out-of-scope move, 409
        created_fp.save = MagicMock()  # type: ignore[method-assign]
        created_fp.clean_fields = MagicMock()  # type: ignore[method-assign]
        created_fp.clean = MagicMock()  # type: ignore[method-assign]
        with (
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                return_value=actor_m,
            ),
            patch(
                "apps.researchops.services.profiles.require_active_department",
                return_value=other_dept,
            ),
            patch("apps.researchops.services.profiles.transaction.atomic"),
            patch("apps.researchops.services.profiles.FacultyProfile") as mock_fp,
            patch("apps.researchops.services.profiles.AuditService") as mock_audit,
        ):
            mock_fp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = created_fp  # noqa: E501
            # Colleague without .approve blocked updating target_mid's profile (Gate #4)
            with pytest.raises(PermissionDeniedDomainError):
                update_faculty_profile(
                    tenant_id=tid,
                    profile_id=created_fp.id,
                    designation="Hijacked",
                    scope=scope_dept,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )
            # Moving outside dept scope fails
            with pytest.raises(PermissionDeniedDomainError):
                update_faculty_profile(
                    tenant_id=tid,
                    profile_id=created_fp.id,
                    department_id=other_did,
                    scope=scope_dept,
                    caller_permissions=oversight_perms,
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )
            # Stale expected_updated_at fails 409 CONFLICT
            with pytest.raises(LabOpsAPIError) as stale:
                update_faculty_profile(
                    tenant_id=tid,
                    profile_id=created_fp.id,
                    designation="Senior Professor",
                    expected_updated_at=created_fp.updated_at - timedelta(minutes=1),
                    scope=scope_tenant,
                    caller_permissions=oversight_perms,
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )
            assert stale.value.status_code == 409
            # No-op skips save/audit
            noop_res = update_faculty_profile(
                tenant_id=tid,
                profile_id=created_fp.id,
                designation="Professor",
                scope=scope_tenant,
                caller_permissions=oversight_perms,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
            assert noop_res is created_fp
            created_fp.save.assert_not_called()
            mock_audit.log_tenant_event.assert_not_called()
            # Valid field update records structured diff
            upd_res = update_faculty_profile(
                tenant_id=tid,
                profile_id=created_fp.id,
                designation="Dean of Research",
                orcid_id="",
                expected_updated_at=created_fp.updated_at,
                scope=scope_tenant,
                caller_permissions=oversight_perms,
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
            assert upd_res.designation == "Dean of Research"
            assert upd_res.orcid_id == ""
            created_fp.save.assert_called_once()
            changes = mock_audit.log_tenant_event.call_args.kwargs["changes"]
            assert changes["designation"] == {
                "from": "Professor",
                "to": "Dean of Research",
            }
            assert changes["orcid_id"] == {
                "from": "0000-0001-2345-678X",
                "to": "",
            }

        # Aggregated profile retrieval + scoped listing
        p_active = ResearchProject(
            id=uuid.uuid4(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            project_code="FAC-10",
            title="AI Hardware",
            project_type=ResearchProjectType.FACULTY_RESEARCH,
            principal_investigator_id=target_mid,
            created_by_membership_id=target_mid,
            status=ResearchProjectStatus.IN_PROGRESS,
        )
        p_done = ResearchProject(
            id=uuid.uuid4(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            project_code="STU-20",
            title="Guided Capstone",
            project_type=ResearchProjectType.STUDENT_PROJECT,
            principal_investigator_id=None,
            created_by_membership_id=actor_mid,
            status=ResearchProjectStatus.COMPLETED,
        )
        with (
            patch("apps.researchops.services.profiles.FacultyProfile") as mock_fp,
            patch("apps.researchops.services.profiles.Membership") as mock_mem,
            patch(
                "apps.researchops.services.profiles.ResearchProjectMember"
            ) as mock_rpm,
            patch("apps.researchops.services.profiles.ProjectGuide") as mock_pg,
            patch("apps.researchops.services.profiles.ResearchProject") as mock_rp,
            patch("apps.researchops.services.profiles.PublicationAuthor"),
            patch("apps.researchops.services.profiles.Publication") as mock_pub,
            patch("apps.researchops.services.profiles.Patent") as mock_pat,
        ):
            mock_fp.objects.for_tenant.return_value.filter.return_value.first.return_value = created_fp  # noqa: E501
            mock_mem.objects.select_related.return_value.filter.return_value.only.return_value.first.return_value = target_m  # noqa: E501
            mock_rpm.objects.for_tenant.return_value.filter.return_value.values_list.return_value = [  # noqa: E501
                (p_active.id, "PI")
            ]
            mock_pg.objects.for_tenant.return_value.filter.return_value.values_list.return_value = [  # noqa: E501
                (p_done.id, "PRIMARY_GUIDE")
            ]
            rp_ex = mock_rp.objects.for_tenant.return_value.filter.return_value.exclude
            rp_ex.return_value.only.return_value.order_by.return_value = [
                p_active,
                p_done,
            ]
            mock_pub.objects.for_tenant.return_value.filter.return_value.aggregate.return_value = {  # noqa: E501
                "verified": 3,
                "submitted": 1,
            }
            mock_pat.objects.for_tenant.return_value.filter.return_value.aggregate.return_value = {  # noqa: E501
                "verified": 2,
                "granted": 1,
            }
            summary = get_faculty_profile(
                tenant_id=tid,
                profile_id=created_fp.id,
                scope=scope_tenant,
                caller_permissions={"researchops.projects.view"},
            )
            assert summary.full_name == "Dr. Ananya Rao"
            assert summary.employee_code == "FAC-101"
            assert summary.active_projects_count == 1
            assert summary.completed_projects_count == 1
            assert summary.verified_publications_count == 3
            assert summary.submitted_publications_count == 1
            assert summary.verified_patents_count == 2
            assert summary.granted_patents_count == 1
            assert summary.projects[0].roles == ("PI",)
            assert summary.projects[1].roles == ("PRIMARY_GUIDE",)

            # Search & filter on list_faculty_profiles
            qs_base = mock_fp.objects.for_tenant.return_value
            qs_base.filter.return_value = qs_base
            qs_base.order_by.return_value = [created_fp]
            listed = list_faculty_profiles(
                tenant_id=tid,
                scope=scope_tenant,
                caller_permissions={"researchops.projects.view"},
                campus_id=cid,
                department_id=did,
                search="Ananya",
                limit=10,
                offset=0,
            )
            assert listed == [created_fp]


def test_student_profile_contracts_minimization_and_zero_seat_consumption_unit() -> (
    None
):
    """Verify Work Package B: student CRUD, PII minimization, RBAC & zero User rows."""
    # Verify GOV-024 / ADR-003 data minimization across model fields & service params
    student_fields = {f.name for f in StudentProfile._meta.fields}
    for forbidden in (
        "aadhaar",
        "national_id",
        "pan",
        "passport",
        "date_of_birth",
        "dob",
        "age",
        "home_address",
        "address",
        "health_info",
        "medical_history",
        "bank_account",
        "password",
    ):
        assert forbidden not in student_fields
    for svc_fn in (create_student_profile, update_student_profile):
        param_names = set(inspect.signature(svc_fn).parameters.keys())
        assert "membership_id" not in param_names
        assert "password" not in param_names
        assert "aadhaar" not in param_names
        assert "date_of_birth" not in param_names

    tid = uuid.uuid4()
    cid = uuid.uuid4()
    did = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    scope = _fake_scope(membership_id=mid)
    scope_own = _fake_scope(membership_id=mid, scope_level=ScopeLevel.OWNED_ONLY)
    scope_own_dept = _fake_scope(
        membership_id=mid,
        scope_level=ScopeLevel.OWNED_ONLY,
        campus_ids=(cid,),
        department_ids=(did,),
    )
    perms = frozenset({"researchops.students.manage"})
    actor = _fake_membership(tenant_id=tid, membership_id=mid)
    dept = _fake_dept(tenant_id=tid, campus_id=cid, department_id=did)
    register_commercial_quota_provider(_FakeQuotaProvider(limit=5))

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        # Unauthorized roles (only projects.view without students.manage) rejected
        with pytest.raises(PermissionDeniedDomainError):
            create_student_profile(
                tenant_id=tid,
                department_id=did,
                roll_number="24CS001",
                full_name="Asha",
                scope=scope,
                caller_permissions={"researchops.projects.view"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(PermissionDeniedDomainError):
            list_student_profiles(
                tenant_id=tid,
                scope=scope,
                caller_permissions={"researchops.projects.view"},
            )

        # Invalid field validation & GOV-024 service-level PII rejection matrix
        for bad_kw in (
            {"roll_number": "   "},
            {"full_name": "  "},
            {"email": "not-an-email"},
            {"email": "valid@univ.edu"},
            {"email": ""},
            {"email": None},
            {"phone": "abc"},
            {"phone": "123"},
            {"phone": "+91-9876543210"},
            {"phone": ""},
            {"phone": None},
            {"current_semester": 0},
            {"current_semester": True},
            {"graduation_year": False},
            {"graduation_year": 1899},
            {"status": "SUSPENDED"},
        ):
            payload: dict[str, Any] = {
                "roll_number": "24CS001",
                "full_name": "Asha Rao",
                **bad_kw,
            }
            with (
                patch(
                    "apps.researchops.services.profiles.require_active_membership",
                    return_value=actor,
                ),
                patch(
                    "apps.researchops.services.profiles.require_active_department",
                    return_value=dept,
                ),
                pytest.raises(ValidationDomainError),
            ):
                create_student_profile(
                    tenant_id=tid,
                    department_id=did,
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    **payload,
                )

        # Duplicate roll number (case-insensitive) raises DuplicateResourceError
        with (
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                return_value=actor,
            ),
            patch(
                "apps.researchops.services.profiles.require_active_department",
                return_value=dept,
            ),
            patch("apps.researchops.services.profiles.transaction.atomic"),
            patch("apps.researchops.services.profiles.StudentProfile") as mock_sp,
        ):
            mock_sp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = True  # noqa: E501
            with pytest.raises(DuplicateResourceError):
                create_student_profile(
                    tenant_id=tid,
                    department_id=did,
                    roll_number="24cs001",
                    full_name="Duplicate Roll",
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # Valid student creation: membership_id=None, zero User/Membership creation
        stu = StudentProfile(
            id=uuid.uuid4(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            membership_id=None,
            roll_number="24CS001",
            full_name="Asha Rao",
            email="asha@univ.edu",
            phone="+91-9876543210",
            program="B.Tech CSE",
            current_semester=5,
            graduation_year=2027,
            status=StudentProfileStatus.ACTIVE,
        )
        stu.updated_at = timezone.now()
        stu.clean_fields = MagicMock()  # type: ignore[method-assign]
        stu.clean = MagicMock()  # type: ignore[method-assign]
        stu.save = MagicMock()  # type: ignore[method-assign]
        with (
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                return_value=actor,
            ),
            patch(
                "apps.researchops.services.profiles.require_active_department",
                return_value=dept,
            ),
            patch("apps.researchops.services.profiles.transaction.atomic"),
            patch("apps.researchops.services.profiles.StudentProfile") as mock_sp,
            patch("apps.researchops.services.profiles.AuditService") as mock_audit,
            patch("apps.accounts.models.User.objects.create_user") as mock_u_create,
            patch("apps.organizations.models.Membership.objects.create") as mock_m_crt,
        ):
            # OWNED_ONLY with empty/out-of-scope campus/dept blocked on create (Gate #4)
            with (
                patch(
                    "apps.researchops.services.profiles.require_active_membership",
                    return_value=actor,
                ),
                patch(
                    "apps.researchops.services.profiles.require_active_department",
                    return_value=dept,
                ),
                pytest.raises(PermissionDeniedDomainError),
            ):
                create_student_profile(
                    tenant_id=tid,
                    department_id=did,
                    roll_number="24CS001",
                    full_name="Out Of Scope Student",
                    scope=scope_own,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            mock_sp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = False  # noqa: E501
            mock_sp.return_value = stu
            res = create_student_profile(
                tenant_id=tid,
                department_id=did,
                roll_number=" 24CS001 ",
                full_name=" Asha Rao ",
                program="B.Tech CSE",
                current_semester=5,
                graduation_year=2027,
                scope=scope_own_dept,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert res is stu
            assert mock_sp.call_args.kwargs["membership_id"] is None
            assert mock_sp.call_args.kwargs["email"] == ""
            assert mock_sp.call_args.kwargs["phone"] == ""
            mock_u_create.assert_not_called()
            mock_m_crt.assert_not_called()
            stu.save.assert_called_once()
            mock_audit.log_tenant_event.assert_called_once()

        # Update + get + OWNED_ONLY isolation
        stu.save = MagicMock()  # type: ignore[method-assign]
        with (
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                return_value=actor,
            ),
            patch("apps.researchops.services.profiles.transaction.atomic"),
            patch("apps.researchops.services.profiles.StudentProfile") as mock_sp,
            patch("apps.researchops.services.profiles.AuditService") as mock_audit,
        ):
            mock_sp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = stu  # noqa: E501
            upd = update_student_profile(
                tenant_id=tid,
                student_profile_id=stu.id,
                current_semester=6,
                status=StudentProfileStatus.GRADUATED,
                expected_updated_at=stu.updated_at,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert upd.current_semester == 6
            assert upd.status == StudentProfileStatus.GRADUATED
            assert upd.membership_id is None
            changes = mock_audit.log_tenant_event.call_args.kwargs["changes"]
            assert changes["current_semester"] == {"from": 5, "to": 6}
            assert changes["status"] == {
                "from": StudentProfileStatus.ACTIVE,
                "to": StudentProfileStatus.GRADUATED,
            }

            # OWNED_ONLY denied when student not linked to owned project
            with (
                patch(
                    "apps.researchops.services.profiles._owned_project_student_ids_subquery",  # noqa: E501
                    return_value=MagicMock(),
                ),
                pytest.raises(PermissionDeniedDomainError),
            ):
                mock_sp.objects.for_tenant.return_value.filter.return_value.first.return_value = stu  # noqa: E501
                mock_sp.objects.for_tenant.return_value.filter.return_value.exists.return_value = False  # noqa: E501
                get_student_profile(
                    tenant_id=tid,
                    student_profile_id=stu.id,
                    scope=scope_own,
                    caller_permissions=perms,
                )


def test_unified_project_creation_innovation_and_quota_unit() -> None:
    """Verify Work Package C: all 3 project types, PI check, Innovation & quotas."""
    tid = uuid.uuid4()
    cid = uuid.uuid4()
    did = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    other_mid = uuid.uuid4()
    scope = _fake_scope(membership_id=mid)
    scope_own = _fake_scope(membership_id=mid, scope_level=ScopeLevel.OWNED_ONLY)
    perms = frozenset({"researchops.projects.create", "researchops.projects.view"})
    actor = _fake_membership(tenant_id=tid, membership_id=mid)
    dept = _fake_dept(tenant_id=tid, campus_id=cid, department_id=did)

    provider = _FakeQuotaProvider(limit=2)
    register_commercial_quota_provider(provider)

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        # Permission failure & bad project_type / initial_status / dates / PI rules
        with pytest.raises(PermissionDeniedDomainError):
            create_research_project(
                tenant_id=tid,
                department_id=did,
                project_code="RP-1",
                title="Robotics",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                scope=scope,
                caller_permissions={"researchops.projects.view"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        for bad_kw in (
            {"project_type": "UNKNOWN"},
            {"status": ResearchProjectStatus.APPROVED},
            {"project_code": " "},
            {"title": " "},
            {
                "start_date": date(2026, 6, 10),
                "expected_end_date": date(2026, 6, 1),
            },
            {
                "project_type": ResearchProjectType.FACULTY_RESEARCH,
                "principal_investigator_id": None,
            },
            {
                "project_type": ResearchProjectType.FACULTY_RESEARCH,
                "principal_investigator_id": mid,
                "innovation": InnovationProjectInput(),
            },
            {
                "project_type": ResearchProjectType.INNOVATION,
                "innovation": InnovationProjectInput(trl_level=10),
            },
            {
                "project_type": ResearchProjectType.INNOVATION,
                "innovation": InnovationProjectInput(trl_level=cast(Any, True)),
            },
            {
                "project_type": ResearchProjectType.INNOVATION,
                "innovation": InnovationProjectInput(incubation_stage="EXIT"),
            },
        ):
            args: dict[str, Any] = {
                "project_code": "RP-VALID",
                "title": "Valid Title",
                "project_type": ResearchProjectType.STUDENT_PROJECT,
                **bad_kw,
            }
            with pytest.raises(ValidationDomainError):
                create_research_project(
                    tenant_id=tid,
                    department_id=did,
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    **args,
                )

        # OWNED_ONLY cannot assign another member as PI on creation
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                side_effect=[actor, actor],
            ),
            patch(
                "apps.researchops.services.projects.require_active_department",
                return_value=dept,
            ),
            pytest.raises(PermissionDeniedDomainError),
        ):
            create_research_project(
                tenant_id=tid,
                department_id=did,
                project_code="RP-OWN",
                title="Spoof PI",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=other_mid,
                scope=scope_own,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Duplicate project_code -> DuplicateResourceError (409)
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=actor,
            ),
            patch(
                "apps.researchops.services.projects.require_active_department",
                return_value=dept,
            ),
            patch("apps.researchops.services.projects.transaction.atomic"),
            patch("apps.researchops.services.projects.ResearchProject") as mock_rp,
        ):
            mock_rp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = True  # noqa: E501
            with pytest.raises(DuplicateResourceError):
                create_research_project(
                    tenant_id=tid,
                    department_id=did,
                    project_code="RP-DUP",
                    title="Duplicate",
                    project_type=ResearchProjectType.STUDENT_PROJECT,
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # Non-approver/non-PI attempting INNOVATION IN_PROGRESS hits 403 before quota
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=actor,
            ),
            patch(
                "apps.researchops.services.projects.require_active_department",
                return_value=dept,
            ),
            patch("apps.researchops.services.projects.transaction.atomic") as mock_tx,
            pytest.raises(PermissionDeniedDomainError),
        ):
            create_research_project(
                tenant_id=tid,
                department_id=did,
                project_code="IN-UNAUTH",
                title="Unauthorized Direct Start",
                project_type=ResearchProjectType.INNOVATION,
                status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            mock_tx.assert_not_called()

        # Non-DRAFT INNOVATION enforces max_innovation_projects & rolls back cleanly
        # when QuotaExceededError is raised BEFORE any DB/history/audit/outbox writes
        for non_draft, call_perms in (
            (ResearchProjectStatus.PROPOSED, perms),
            (
                ResearchProjectStatus.IN_PROGRESS,
                perms | {"researchops.projects.approve"},
            ),
        ):
            with (
                patch(
                    "apps.researchops.services.projects.require_active_membership",
                    return_value=actor,
                ),
                patch(
                    "apps.researchops.services.projects.require_active_department",
                    return_value=dept,
                ),
                patch("apps.researchops.services.projects.transaction.atomic"),
                patch(
                    "apps.researchops.services.projects.assert_research_project_quota",
                    side_effect=QuotaExceededError("Innovation quota exhausted."),
                ) as mock_inn_quota,
                patch("apps.researchops.services.projects.ResearchProject") as mock_rp,
                patch(
                    "apps.researchops.services.projects.InnovationProject"
                ) as mock_inn,
                patch(
                    "apps.researchops.services.projects.append_initial_project_history"
                ) as mock_hist,
                patch("apps.researchops.services.projects.AuditService") as mock_aud,
                patch("apps.researchops.services.projects.OutboxService") as mock_obx,
            ):
                mock_rp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = False  # noqa: E501
                with pytest.raises(QuotaExceededError):
                    create_research_project(
                        tenant_id=tid,
                        department_id=did,
                        project_code="IN-BLOCK",
                        title="Quota Blocked Innovation",
                        project_type=ResearchProjectType.INNOVATION,
                        status=non_draft,
                        scope=scope,
                        caller_permissions=call_perms,
                        actor_user_id=uid,
                        actor_membership_id=mid,
                    )
                mock_inn_quota.assert_called_once_with(
                    tenant_id=tid,
                    project_type=ResearchProjectType.INNOVATION,
                    target_status=non_draft,
                    requested_delta=1,
                    lock_for_update=True,
                )
                mock_rp.return_value.save.assert_not_called()
                mock_inn.assert_not_called()
                mock_hist.assert_not_called()
                mock_aud.log_tenant_event.assert_not_called()
                mock_obx.publish.assert_not_called()

        # Unlocked non-DRAFT INNOVATION succeeds when max_innovation_projects allows
        prop_inn_proj = ResearchProject(
            id=uuid.uuid4(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            project_code="IN-PROP-01",
            title="Autonomous Grid Sensor",
            project_type=ResearchProjectType.INNOVATION,
            created_by_membership_id=mid,
            status=ResearchProjectStatus.PROPOSED,
        )
        prop_inn_ext = InnovationProject(
            id=uuid.uuid4(),
            tenant_id=tid,
            research_project_id=prop_inn_proj.id,
            problem_statement="Grid latency",
            trl_level=5,
            incubation_stage=IncubationStage.PROTOTYPING,
            target_sector="Energy",
        )
        prop_hist_entry = ProjectStatusHistory(
            id=uuid.uuid4(),
            tenant_id=tid,
            research_project_id=prop_inn_proj.id,
            from_status=None,
            to_status=ResearchProjectStatus.PROPOSED,
            changed_by_membership_id=mid,
        )
        prop_inn_proj.clean_fields = MagicMock()  # type: ignore[method-assign]
        prop_inn_proj.clean = MagicMock()  # type: ignore[method-assign]
        prop_inn_proj.save = MagicMock()  # type: ignore[method-assign]
        prop_inn_ext.clean_fields = MagicMock()  # type: ignore[method-assign]
        prop_inn_ext.clean = MagicMock()  # type: ignore[method-assign]
        prop_inn_ext.save = MagicMock()  # type: ignore[method-assign]
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=actor,
            ),
            patch(
                "apps.researchops.services.projects.require_active_department",
                return_value=dept,
            ),
            patch("apps.researchops.services.projects.transaction.atomic"),
            patch(
                "apps.researchops.services.projects.assert_research_project_quota",
            ) as mock_inn_quota_ok,
            patch("apps.researchops.services.projects.ResearchProject") as mock_rp,
            patch("apps.researchops.services.projects.InnovationProject") as mock_inn,
            patch(
                "apps.researchops.services.projects.append_initial_project_history",
                return_value=prop_hist_entry,
            ),
            patch("apps.researchops.services.projects.AuditService") as mock_aud,
            patch("apps.researchops.services.projects.OutboxService") as mock_obx,
            patch(
                "apps.researchops.services.projects.resolve_project_notification_recipients",
                return_value=[mid],
            ),
        ):
            mock_rp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = False  # noqa: E501
            mock_rp.return_value = prop_inn_proj
            mock_inn.return_value = prop_inn_ext
            res_prop = create_research_project(
                tenant_id=tid,
                department_id=did,
                project_code="IN-PROP-01",
                title="Autonomous Grid Sensor",
                project_type=ResearchProjectType.INNOVATION,
                status=ResearchProjectStatus.PROPOSED,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert res_prop.project is prop_inn_proj
            mock_inn_quota_ok.assert_called_once_with(
                tenant_id=tid,
                project_type=ResearchProjectType.INNOVATION,
                target_status=ResearchProjectStatus.PROPOSED,
                requested_delta=1,
                lock_for_update=True,
            )
            mock_aud.log_tenant_event.assert_called_once()
            mock_obx.publish.assert_called_once()

        # Valid INNOVATION DRAFT writes 1:1 InnovationProject + history + audit + outbox
        draft_inn_proj = ResearchProject(
            id=uuid.uuid4(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            project_code="IN-DRAFT-01",
            title="Smart Lab Sensor",
            project_type=ResearchProjectType.INNOVATION,
            created_by_membership_id=mid,
            status=ResearchProjectStatus.DRAFT,
        )
        draft_inn_ext = InnovationProject(
            id=uuid.uuid4(),
            tenant_id=tid,
            research_project_id=draft_inn_proj.id,
            problem_statement="Reduce energy waste",
            trl_level=4,
            incubation_stage=IncubationStage.PROTOTYPING,
            target_sector="CleanTech",
        )
        hist_entry = ProjectStatusHistory(
            id=uuid.uuid4(),
            tenant_id=tid,
            research_project_id=draft_inn_proj.id,
            from_status=None,
            to_status=ResearchProjectStatus.DRAFT,
            changed_by_membership_id=mid,
        )
        draft_inn_proj.clean_fields = MagicMock()  # type: ignore[method-assign]
        draft_inn_proj.clean = MagicMock()  # type: ignore[method-assign]
        draft_inn_proj.save = MagicMock()  # type: ignore[method-assign]
        draft_inn_ext.clean_fields = MagicMock()  # type: ignore[method-assign]
        draft_inn_ext.clean = MagicMock()  # type: ignore[method-assign]
        draft_inn_ext.save = MagicMock()  # type: ignore[method-assign]
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=actor,
            ),
            patch(
                "apps.researchops.services.projects.require_active_department",
                return_value=dept,
            ),
            patch("apps.researchops.services.projects.transaction.atomic"),
            patch("apps.researchops.services.projects.ResearchProject") as mock_rp,
            patch("apps.researchops.services.projects.InnovationProject") as mock_inn,
            patch(
                "apps.researchops.services.projects.append_initial_project_history",
                return_value=hist_entry,
            ) as mock_hist,
            patch("apps.researchops.services.projects.AuditService") as mock_aud,
            patch("apps.researchops.services.projects.OutboxService") as mock_obx,
            patch(
                "apps.researchops.services.projects.resolve_project_notification_recipients",
                return_value=[mid],
            ),
        ):
            mock_rp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = False  # noqa: E501
            mock_rp.return_value = draft_inn_proj
            mock_inn.return_value = draft_inn_ext
            res_inn = create_research_project(
                tenant_id=tid,
                department_id=did,
                project_code="IN-DRAFT-01",
                title="Smart Lab Sensor",
                project_type=ResearchProjectType.INNOVATION,
                status=ResearchProjectStatus.DRAFT,
                innovation=InnovationProjectInput(
                    problem_statement="Reduce energy waste",
                    trl_level=4,
                    incubation_stage=IncubationStage.PROTOTYPING,
                    target_sector="CleanTech",
                ),
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert res_inn.project is draft_inn_proj
            assert res_inn.innovation_profile is draft_inn_ext
            assert res_inn.history_entry is hist_entry
            draft_inn_ext.save.assert_called_once()
            mock_hist.assert_called_once()
            assert (
                mock_aud.log_tenant_event.call_args.kwargs["action"]
                == "researchops.project_created"
            )
            assert (
                mock_obx.publish.call_args.kwargs["event_type"]
                == "researchops.project.created"
            )
            assert (
                mock_obx.publish.call_args.kwargs["data"]["recipient_membership_ids"]
                == []
            )

        # Valid FACULTY_RESEARCH & STUDENT_PROJECT non-DRAFT creation check split keys
        for ptype, expected_key, pi_id in (
            (ResearchProjectType.FACULTY_RESEARCH, FACULTY_RESEARCH_QUOTA_KEY, mid),
            (ResearchProjectType.STUDENT_PROJECT, STUDENT_PROJECT_QUOTA_KEY, None),
        ):
            created_p = ResearchProject(
                id=uuid.uuid4(),
                tenant_id=tid,
                campus_id=cid,
                department_id=did,
                project_code=f"{ptype[:3]}-1",
                title="Funded Study",
                project_type=ptype,
                principal_investigator_id=pi_id,
                created_by_membership_id=mid,
                status=ResearchProjectStatus.PROPOSED,
            )
            created_p.clean_fields = MagicMock()  # type: ignore[method-assign]
            created_p.clean = MagicMock()  # type: ignore[method-assign]
            created_p.save = MagicMock()  # type: ignore[method-assign]
            with (
                patch(
                    "apps.researchops.services.projects.require_active_membership",
                    return_value=actor,
                ),
                patch(
                    "apps.researchops.services.projects.require_active_department",
                    return_value=dept,
                ),
                patch("apps.researchops.services.projects.transaction.atomic"),
                patch("apps.researchops.services.projects.ResearchProject") as mock_rp,
                patch(
                    "apps.researchops.services.projects.assert_research_project_quota",
                    return_value=expected_key,
                ) as mock_q,
                patch(
                    "apps.researchops.services.projects.append_initial_project_history",
                    return_value=hist_entry,
                ),
                patch("apps.researchops.services.projects.AuditService"),
                patch("apps.researchops.services.projects.OutboxService"),
                patch(
                    "apps.researchops.services.projects.resolve_project_notification_recipients",  # noqa: E501
                    return_value=[mid],
                ),
            ):
                mock_rp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = False  # noqa: E501
                mock_rp.return_value = created_p
                create_research_project(
                    tenant_id=tid,
                    department_id=did,
                    project_code=f"{ptype[:3]}-1",
                    title="Funded Study",
                    project_type=ptype,
                    principal_investigator_id=pi_id,
                    status=ResearchProjectStatus.PROPOSED,
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                mock_q.assert_called_once()
                assert mock_q.call_args.kwargs["project_type"] == ptype


def test_project_lifecycle_exhaustive_dag_update_and_queries_unit() -> None:
    """Verify Work Package D: all 81 (from, to) pairs, update, read, history."""
    tid = uuid.uuid4()
    cid = uuid.uuid4()
    did = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    scope = _fake_scope(membership_id=mid)
    perms = frozenset(
        {
            "researchops.projects.view",
            "researchops.projects.update",
            "researchops.projects.approve",
        }
    )
    actor = _fake_membership(tenant_id=tid, membership_id=mid)
    register_commercial_quota_provider(_FakeQuotaProvider(limit=5))

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        all_statuses = tuple(ResearchProjectStatus.values)
        assert len(all_statuses) == 9
        allowed_count = 0
        forbidden_count = 0

        for from_st in all_statuses:
            allowed_targets = ALLOWED_PROJECT_STATUS_TRANSITIONS[from_st]
            for to_st in all_statuses:
                proj = ResearchProject(
                    id=uuid.uuid4(),
                    tenant_id=tid,
                    campus_id=cid,
                    department_id=did,
                    project_code="DAG-01",
                    title="DAG Validation",
                    project_type=ResearchProjectType.FACULTY_RESEARCH,
                    principal_investigator_id=mid,
                    created_by_membership_id=mid,
                    start_date=date(2026, 1, 1),
                    status=from_st,
                )
                proj.updated_at = timezone.now()
                proj.clean_fields = MagicMock()  # type: ignore[method-assign]
                proj.clean = MagicMock()  # type: ignore[method-assign]
                proj.save = MagicMock()  # type: ignore[method-assign]
                hist_obj = ProjectStatusHistory(
                    id=uuid.uuid4(),
                    tenant_id=tid,
                    research_project_id=proj.id,
                    from_status=from_st,
                    to_status=to_st,
                    changed_by_membership_id=mid,
                )
                with (
                    patch(
                        "apps.researchops.services.projects.require_active_membership",
                        return_value=actor,
                    ),
                    patch("apps.researchops.services.projects.transaction.atomic"),
                    patch(
                        "apps.researchops.services.projects.get_project_for_scope",
                        return_value=proj,
                    ),
                    patch(
                        "apps.researchops.services.projects.assert_research_project_quota",  # noqa: E501
                        return_value=FACULTY_RESEARCH_QUOTA_KEY,
                    ),
                    patch(
                        "apps.researchops.services.projects.ProjectStatusHistory"
                    ) as mock_psh,
                    patch(
                        "apps.researchops.services.projects.AuditService"
                    ) as mock_audit,
                    patch(
                        "apps.researchops.services.projects.OutboxService"
                    ) as mock_outbox,
                    patch(
                        "apps.researchops.services.projects.resolve_project_notification_recipients",  # noqa: E501
                        return_value=[mid],
                    ),
                ):
                    mock_psh.objects.create.return_value = hist_obj
                    if to_st in allowed_targets:
                        allowed_count += 1
                        res = transition_research_project_status(
                            tenant_id=tid,
                            project_id=proj.id,
                            to_status=to_st,
                            outcome_summary=(
                                "Published report"
                                if to_st == ResearchProjectStatus.COMPLETED
                                else None
                            ),
                            actual_end_date=(
                                date(2026, 6, 1)
                                if to_st == ResearchProjectStatus.COMPLETED
                                else None
                            ),
                            scope=scope,
                            caller_permissions=perms,
                            actor_user_id=uid,
                            actor_membership_id=mid,
                        )
                        assert res.project.status == to_st
                        proj.save.assert_called_once()
                        mock_psh.objects.create.assert_called_once()
                        mock_audit.log_tenant_event.assert_called_once()
                        mock_outbox.publish.assert_called_once()
                    else:
                        forbidden_count += 1
                        with pytest.raises(InvalidStateTransitionError) as conflict:
                            transition_research_project_status(
                                tenant_id=tid,
                                project_id=proj.id,
                                to_status=to_st,
                                scope=scope,
                                caller_permissions=perms,
                                actor_user_id=uid,
                                actor_membership_id=mid,
                            )
                        assert conflict.value.status_code == 409
                        assert proj.status == from_st
                        proj.save.assert_not_called()
                        mock_psh.objects.create.assert_not_called()
                        mock_audit.log_tenant_event.assert_not_called()
                        mock_outbox.publish.assert_not_called()

        assert allowed_count == 15
        assert forbidden_count == 66

        # Outcome/date validation guards on transition
        proj_run = ResearchProject(
            id=uuid.uuid4(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            project_code="RUN-01",
            title="Active Project",
            project_type=ResearchProjectType.FACULTY_RESEARCH,
            principal_investigator_id=mid,
            created_by_membership_id=mid,
            start_date=date(2026, 5, 1),
            status=ResearchProjectStatus.IN_PROGRESS,
        )
        proj_run.updated_at = timezone.now()
        with pytest.raises(ValidationDomainError, match="COMPLETED or CANCELLED"):
            transition_research_project_status(
                tenant_id=tid,
                project_id=proj_run.id,
                to_status=ResearchProjectStatus.ON_HOLD,
                actual_end_date=date(2026, 5, 10),
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=actor,
            ),
            patch("apps.researchops.services.projects.transaction.atomic"),
            patch(
                "apps.researchops.services.projects.get_project_for_scope",
                return_value=proj_run,
            ),
            pytest.raises(ValidationDomainError, match="start_date"),
        ):
            transition_research_project_status(
                tenant_id=tid,
                project_id=proj_run.id,
                to_status=ResearchProjectStatus.COMPLETED,
                actual_end_date=date(2026, 4, 1),
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # update_research_project, get_research_project, list & history
        proj_run.save = MagicMock()  # type: ignore[method-assign]
        proj_run.clean_fields = MagicMock()  # type: ignore[method-assign]
        proj_run.clean = MagicMock()  # type: ignore[method-assign]
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=actor,
            ),
            patch("apps.researchops.services.projects.transaction.atomic"),
            patch(
                "apps.researchops.services.projects.get_project_for_scope",
                return_value=proj_run,
            ),
            patch("apps.researchops.services.projects.AuditService") as mock_aud,
        ):
            # Cannot clear PI on FACULTY_RESEARCH
            with pytest.raises(ValidationDomainError):
                update_research_project(
                    tenant_id=tid,
                    project_id=proj_run.id,
                    principal_investigator_id=None,
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            updated = update_research_project(
                tenant_id=tid,
                project_id=proj_run.id,
                title="Updated Title",
                expected_end_date=date(2026, 12, 1),
                expected_updated_at=proj_run.updated_at,
                scope=scope,
                caller_permissions=perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert updated.title == "Updated Title"
            assert mock_aud.log_tenant_event.call_args.kwargs["changes"]["title"] == {
                "from": "Active Project",
                "to": "Updated Title",
            }
            # Terminal CANCELLED cannot be updated
            proj_run.status = ResearchProjectStatus.CANCELLED
            with pytest.raises(InvalidStateTransitionError):
                update_research_project(
                    tenant_id=tid,
                    project_id=proj_run.id,
                    title="Rejected Edit",
                    scope=scope,
                    caller_permissions=perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # Read, list, and status history queries
        with (
            patch(
                "apps.researchops.services.projects.get_project_for_scope",
                return_value=proj_run,
            ),
            patch(
                "apps.researchops.services.projects.filter_projects_by_scope"
            ) as mock_flt,
            patch(
                "apps.researchops.services.projects.ProjectStatusHistory"
            ) as mock_psh,
        ):
            assert (
                get_research_project(
                    tenant_id=tid,
                    project_id=proj_run.id,
                    scope=scope,
                    caller_permissions=perms,
                )
                is proj_run
            )
            qs = mock_flt.return_value
            qs.filter.return_value = qs
            qs.order_by.return_value = [proj_run]
            assert list_research_projects(
                tenant_id=tid,
                scope=scope,
                caller_permissions=perms,
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                status=ResearchProjectStatus.CANCELLED,
                campus_id=cid,
                department_id=did,
                search="RUN",
            ) == [proj_run]
            with pytest.raises(ValidationDomainError):
                list_research_projects(
                    tenant_id=tid,
                    scope=scope,
                    caller_permissions=perms,
                    project_type="BAD",
                )
            with pytest.raises(ValidationDomainError):
                list_research_projects(
                    tenant_id=tid,
                    scope=scope,
                    caller_permissions=perms,
                    status="BAD",
                )
            mock_psh.objects.for_tenant.return_value.filter.return_value.order_by.return_value = []  # noqa: E501
            assert (
                list_project_status_history(
                    tenant_id=tid,
                    project_id=proj_run.id,
                    scope=scope,
                    caller_permissions=perms,
                )
                == []
            )
        assert nullcontext() is not None


def test_m52_update_filter_scope_and_validation_edge_cases_unit() -> None:
    """Cover remaining M5.2 validator, scope, update diff & IntegrityError paths."""
    # Validator edge cases
    assert (
        researchops_models.normalize_text_field(None, field_name="x", max_length=10)
        == ""
    )
    with pytest.raises(DjangoValidationError):
        researchops_models.normalize_text_field(
            None, field_name="x", max_length=10, required=True
        )
    with pytest.raises(DjangoValidationError):
        researchops_models.normalize_text_field(123, field_name="x", max_length=10)
    with pytest.raises(DjangoValidationError):
        researchops_models.validate_research_areas([123])
    with pytest.raises(DjangoValidationError):
        researchops_models.validate_research_areas(["A" * 81])
    with pytest.raises(DjangoValidationError):
        researchops_models.validate_research_areas([f"Area {i}" for i in range(31)])
    with pytest.raises(DjangoValidationError):
        researchops_models.validate_optional_int_bound(
            2101, field_name="y", min_value=1950, max_value=2100
        )  # noqa: E501

    with pytest.raises(ValidationDomainError, match="Plain"):
        _run_validator(lambda: (_ for _ in ()).throw(DjangoValidationError("Plain")))
    with pytest.raises(ValidationDomainError, match="Invalid"):
        empty_exc = DjangoValidationError([])
        _run_validator(lambda: (_ for _ in ()).throw(empty_exc))

    tid = uuid.uuid4()
    cid = uuid.uuid4()
    cid2 = uuid.uuid4()
    did = uuid.uuid4()
    did2 = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    other_mid = uuid.uuid4()
    scope = _fake_scope(membership_id=mid)
    scope_dept = _fake_scope(
        membership_id=mid, scope_level=ScopeLevel.DEPARTMENT, department_ids=(did,)
    )
    scope_own = _fake_scope(membership_id=mid, scope_level=ScopeLevel.OWNED_ONLY)
    actor = _fake_membership(tenant_id=tid, membership_id=mid)
    dept1 = _fake_dept(tenant_id=tid, campus_id=cid, department_id=did)
    dept2 = _fake_dept(tenant_id=tid, campus_id=cid2, department_id=did2)
    register_commercial_quota_provider(_FakeQuotaProvider(limit=5))

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        # filter_projects_by_scope for None, DEPARTMENT, and OWNED_ONLY
        mock_qs = MagicMock()
        mock_qs.filter.return_value = mock_qs
        with pytest.raises(PermissionDeniedDomainError):
            filter_projects_by_scope(tenant_id=tid, queryset=mock_qs, scope=None)
        assert (
            filter_projects_by_scope(
                tenant_id=tid, queryset=mock_qs, scope=None, trusted_internal=True
            )
            is mock_qs
        )
        assert (
            filter_projects_by_scope(tenant_id=tid, queryset=mock_qs, scope=scope_dept)
            is mock_qs
        )
        with (
            patch("apps.researchops.services.access.ResearchProjectMember"),
            patch("apps.researchops.services.access.ProjectGuide"),
        ):
            assert (
                filter_projects_by_scope(
                    tenant_id=tid, queryset=mock_qs, scope=scope_own
                )
                is mock_qs
            )

        # Student scope helpers (None, trusted_internal, DEPARTMENT, OWNED_ONLY)
        stu = StudentProfile(
            id=uuid.uuid4(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            roll_number="24EC099",
            full_name="Student Edge",
            status=StudentProfileStatus.ACTIVE,
        )
        stu.updated_at = timezone.now()
        with pytest.raises(PermissionDeniedDomainError):
            _assert_student_in_scope(
                tenant_id=tid, student=stu, scope=None, action_label="Test"
            )
        _assert_student_in_scope(
            tenant_id=tid,
            student=stu,
            scope=None,
            action_label="Internal",
            trusted_internal=True,
        )
        with (
            patch("apps.researchops.services.profiles.ResearchProjectMember"),
            patch("apps.researchops.services.profiles.ProjectGuide"),
            patch("apps.researchops.services.profiles.ResearchProject"),
        ):
            assert (
                _filter_students_by_scope(
                    tenant_id=tid, queryset=mock_qs, scope=None, trusted_internal=True
                )
                is mock_qs
            )
            assert (
                _filter_students_by_scope(
                    tenant_id=tid, queryset=mock_qs, scope=scope_own
                )
                is mock_qs.none.return_value
            )
            scope_own_placed = _fake_scope(
                membership_id=mid,
                scope_level=ScopeLevel.OWNED_ONLY,
                campus_ids=(cid,),
                department_ids=(did,),
            )
            assert (
                _filter_students_by_scope(
                    tenant_id=tid, queryset=mock_qs, scope=scope_own_placed
                )
                is mock_qs
            )
            with pytest.raises(PermissionDeniedDomainError):
                _filter_students_by_scope(tenant_id=tid, queryset=mock_qs, scope=None)

        # Faculty update all fields + IntegrityError race + missing/out-of-scope errors
        fp = FacultyProfile(
            id=uuid.uuid4(),
            tenant_id=tid,
            membership_id=mid,
            campus_id=cid,
            department_id=did,
            designation="Lecturer",
            highest_qualification="M.Tech",
            research_areas=["DSP"],
            orcid_id="0000-0001-2345-6789",
            scopus_id="123456",
            google_scholar_url="https://scholar.google.com/a",
            bio="Initial bio",
        )
        fp.updated_at = timezone.now()
        fp.clean_fields = MagicMock()  # type: ignore[method-assign]
        fp.clean = MagicMock()  # type: ignore[method-assign]
        fp.save = MagicMock()  # type: ignore[method-assign]
        with (
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                side_effect=[actor, actor, actor, actor],
            ),
            patch(
                "apps.researchops.services.profiles.require_active_department",
                return_value=dept2,
            ),
            patch("apps.researchops.services.profiles.transaction.atomic"),
            patch("apps.researchops.services.profiles.Membership"),
            patch("apps.researchops.services.profiles.FacultyProfile") as mock_fp,
            patch("apps.researchops.services.profiles.AuditService") as mock_aud,
        ):
            # IntegrityError race on create -> DuplicateResourceError
            mock_fp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = False  # noqa: E501
            mock_fp.return_value.save.side_effect = IntegrityError("dup")
            with (
                patch(
                    "apps.researchops.services.profiles.require_active_department",
                    return_value=dept1,
                ),
                pytest.raises(DuplicateResourceError),
            ):
                create_faculty_profile(
                    tenant_id=tid,
                    membership_id=mid,
                    department_id=did,
                    scope=scope,
                    caller_permissions={"researchops.profiles.manage"},
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            # Update all faculty fields + campus/department move under TENANT scope
            mock_fp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = fp  # noqa: E501
            update_faculty_profile(
                tenant_id=tid,
                profile_id=fp.id,
                campus_id=cid2,
                department_id=did2,
                designation="Professor",
                highest_qualification="Ph.D.",
                research_areas=["VLSI", "AI"],
                orcid_id="0000-0002-1825-0097",
                scopus_id="654321",
                google_scholar_url="https://scholar.google.com/b",
                bio="Updated bio",
                scope=scope,
                caller_permissions={"researchops.profiles.manage"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert fp.campus_id == cid2
            assert fp.department_id == did2
            assert fp.bio == "Updated bio"
            assert "campus_id" in mock_aud.log_tenant_event.call_args.kwargs["changes"]

            # Missing profile on update -> 404; out-of-scope get -> 403
            mock_fp.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = None  # noqa: E501
            with pytest.raises(ResourceNotFoundDomainError):
                update_faculty_profile(
                    tenant_id=tid,
                    profile_id=fp.id,
                    bio="Missing",
                    scope=scope,
                    caller_permissions={"researchops.profiles.manage"},
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # list_faculty_profiles scope=None / missing perm & get_faculty_profile 404/403
        with pytest.raises(PermissionDeniedDomainError):
            list_faculty_profiles(
                tenant_id=tid,
                scope=None,
                caller_permissions={"researchops.profiles.manage"},
            )
        with patch("apps.researchops.services.profiles.FacultyProfile") as mock_fp:
            mock_fp.objects.for_tenant.return_value.filter.return_value.first.return_value = None  # noqa: E501
            with pytest.raises(ResourceNotFoundDomainError):
                get_faculty_profile(
                    tenant_id=tid,
                    profile_id=fp.id,
                    scope=scope,
                    caller_permissions={"researchops.projects.view"},
                )
            mock_fp.objects.for_tenant.return_value.filter.return_value.first.return_value = fp  # noqa: E501
            with pytest.raises(PermissionDeniedDomainError):
                get_faculty_profile(
                    tenant_id=tid,
                    profile_id=fp.id,
                    scope=scope_dept,
                    caller_permissions={"researchops.projects.view"},
                )

        # Student updates, roll collision & list filters
        stu.clean_fields = MagicMock()  # type: ignore[method-assign]
        stu.clean = MagicMock()  # type: ignore[method-assign]
        stu.save = MagicMock()  # type: ignore[method-assign]
        with (
            patch(
                "apps.researchops.services.profiles.require_active_membership",
                return_value=actor,
            ),
            patch(
                "apps.researchops.services.profiles.require_active_department",
                return_value=dept2,
            ),
            patch("apps.researchops.services.profiles.transaction.atomic"),
            patch("apps.researchops.services.profiles.StudentProfile") as mock_sp,
            patch("apps.researchops.services.profiles.AuditService") as mock_aud,
        ):
            sp_lock = (
                mock_sp.objects.for_tenant.return_value.select_for_update.return_value
            )  # noqa: E501
            sp_lock.filter.return_value.first.return_value = stu
            sp_lock.filter.return_value.exclude.return_value.exists.return_value = True
            with pytest.raises(DuplicateResourceError):
                update_student_profile(
                    tenant_id=tid,
                    student_profile_id=stu.id,
                    roll_number="24EC100",
                    scope=scope,
                    caller_permissions={"researchops.students.manage"},
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            sp_lock.filter.return_value.exclude.return_value.exists.return_value = False
            update_student_profile(
                tenant_id=tid,
                student_profile_id=stu.id,
                campus_id=cid2,
                department_id=did2,
                roll_number="24EC100",
                full_name="Updated Name",
                program="M.Tech VLSI",
                graduation_year=2029,
                scope=scope,
                caller_permissions={"researchops.students.manage"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert stu.campus_id == cid2
            assert stu.program == "M.Tech VLSI"
            assert stu.graduation_year == 2029

            # Service-level GOV-024 rejection on email/phone update
            stu.save.reset_mock()
            mock_aud.log_tenant_event.reset_mock()
            for blocked_kw in (
                {"email": "NEW@UNIV.EDU"},
                {"email": ""},
                {"email": None},
                {"phone": "+91-9999999999"},
                {"phone": ""},
                {"phone": None},
            ):
                with pytest.raises(ValidationDomainError, match="GOV-024"):
                    update_student_profile(
                        tenant_id=tid,
                        student_profile_id=stu.id,
                        scope=scope,
                        caller_permissions={"researchops.students.manage"},
                        actor_user_id=uid,
                        actor_membership_id=mid,
                        **blocked_kw,
                    )
            stu.save.assert_not_called()
            mock_aud.log_tenant_event.assert_not_called()

            # No-op skips save
            stu.save.reset_mock()
            mock_aud.log_tenant_event.reset_mock()
            update_student_profile(
                tenant_id=tid,
                student_profile_id=stu.id,
                full_name="Updated Name",
                scope=scope,
                caller_permissions={"researchops.students.manage"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            stu.save.assert_not_called()

            # List filters + invalid status
            qs_sp = mock_sp.objects.for_tenant.return_value
            qs_sp.filter.return_value = qs_sp
            qs_sp.order_by.return_value = [stu]
            assert list_student_profiles(
                tenant_id=tid,
                scope=scope,
                caller_permissions={"researchops.students.manage"},
                campus_id=cid2,
                department_id=did2,
                graduation_year=2029,
                status=StudentProfileStatus.ACTIVE,
                search="VLSI",
            ) == [stu]
            with pytest.raises(ValidationDomainError):
                list_student_profiles(
                    tenant_id=tid,
                    scope=scope,
                    caller_permissions={"researchops.students.manage"},
                    status="BAD",
                )

        # Projects remaining validation & update branches
        for bad_kwargs in (
            {"project_code": 123},
            {"title": 123},
            {"description": 123},
            {
                "project_type": ResearchProjectType.INNOVATION,
                "innovation": InnovationProjectInput(problem_statement=cast(Any, 1)),
            },
            {
                "project_type": ResearchProjectType.INNOVATION,
                "innovation": InnovationProjectInput(target_sector=cast(Any, 1)),
            },
            {
                "project_type": ResearchProjectType.INNOVATION,
                "innovation": InnovationProjectInput(target_sector="X" * 101),
            },
        ):
            payload: dict[str, Any] = {
                "project_code": "PRJ-X",
                "title": "Title",
                "project_type": ResearchProjectType.STUDENT_PROJECT,
                **bad_kwargs,
            }
            with pytest.raises(ValidationDomainError):
                create_research_project(
                    tenant_id=tid,
                    department_id=did,
                    scope=scope,
                    caller_permissions={"researchops.projects.create"},
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    **payload,
                )

        proj = ResearchProject(
            id=uuid.uuid4(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            project_code="UPD-1",
            title="Start",
            description="Old desc",
            outcome_summary="",
            project_type=ResearchProjectType.FACULTY_RESEARCH,
            principal_investigator_id=mid,
            created_by_membership_id=mid,
            start_date=date(2026, 2, 1),
            expected_end_date=date(2026, 10, 1),
            status=ResearchProjectStatus.DRAFT,
        )
        proj.updated_at = timezone.now()
        proj.clean_fields = MagicMock()  # type: ignore[method-assign]
        proj.clean = MagicMock()  # type: ignore[method-assign]
        proj.save = MagicMock()  # type: ignore[method-assign]
        other_m = _fake_membership(tenant_id=tid, membership_id=other_mid)
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                side_effect=[actor, other_m, actor, actor],
            ),
            patch("apps.researchops.services.projects.transaction.atomic"),
            patch(
                "apps.researchops.services.projects.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.projects.AuditService") as mock_aud,
        ):
            update_research_project(
                tenant_id=tid,
                project_id=proj.id,
                description="New desc",
                outcome_summary="Preliminary bench data",
                principal_investigator_id=other_mid,
                start_date=date(2026, 3, 1),
                expected_end_date=date(2026, 11, 1),
                scope=scope,
                caller_permissions={"researchops.projects.update"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            chg = mock_aud.log_tenant_event.call_args.kwargs["changes"]
            assert chg["description"] == {"from": "Old desc", "to": "New desc"}
            assert chg["principal_investigator_id"] == {
                "from": str(mid),
                "to": str(other_mid),
            }
            assert "start_date" in chg
            assert "expected_end_date" in chg

            # No-op skips save
            proj.save.reset_mock()
            update_research_project(
                tenant_id=tid,
                project_id=proj.id,
                description="New desc",
                scope=scope,
                caller_permissions={"researchops.projects.update"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            proj.save.assert_not_called()

            # Invalid field type on update
            with pytest.raises(ValidationDomainError):
                update_research_project(
                    tenant_id=tid,
                    project_id=proj.id,
                    description=cast(Any, 123),
                    scope=scope,
                    caller_permissions={"researchops.projects.update"},
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )


def test_m52_direct_start_authorization_unit() -> None:
    """Verify PI/Admin direct start restriction on IN_PROGRESS create & DRAFT start."""
    tid = uuid.uuid4()
    cid = uuid.uuid4()
    did = uuid.uuid4()
    uid = uuid.uuid4()
    pi_mid = uuid.uuid4()
    col_mid = uuid.uuid4()
    admin_mid = uuid.uuid4()

    scope_col = _fake_scope(
        membership_id=col_mid,
        scope_level=ScopeLevel.DEPARTMENT,
        department_ids=(did,),
    )
    scope_pi = _fake_scope(
        membership_id=pi_mid,
        scope_level=ScopeLevel.DEPARTMENT,
        department_ids=(did,),
    )
    scope_admin = _fake_scope(membership_id=admin_mid, scope_level=ScopeLevel.TENANT)
    col_actor = _fake_membership(tenant_id=tid, membership_id=col_mid)
    pi_actor = _fake_membership(tenant_id=tid, membership_id=pi_mid)
    admin_actor = _fake_membership(tenant_id=tid, membership_id=admin_mid)
    dept = _fake_dept(tenant_id=tid, campus_id=cid, department_id=did)

    register_commercial_quota_provider(_FakeQuotaProvider(limit=5))
    create_only = frozenset({"researchops.projects.create"})
    update_only = frozenset({"researchops.projects.update"})
    approve_perms = frozenset(
        {
            "researchops.projects.create",
            "researchops.projects.update",
            "researchops.projects.approve",
        }
    )

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        # 1) Negative: non-PI colleague cannot create STUDENT (pi=None) as IN_PROGRESS
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=col_actor,
            ),
            patch(
                "apps.researchops.services.projects.require_active_department",
                return_value=dept,
            ),
            patch("apps.researchops.services.projects.transaction.atomic") as m_tx,
            pytest.raises(PermissionDeniedDomainError, match="PI ownership"),
        ):
            create_research_project(
                tenant_id=tid,
                department_id=did,
                project_code="DS-NEG-1",
                title="Direct Student",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope_col,
                caller_permissions=create_only,
                actor_user_id=uid,
                actor_membership_id=col_mid,
            )
            m_tx.assert_not_called()

        # 2) Negative: non-PI colleague cannot create FACULTY_RESEARCH (pi=pi_mid)
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                side_effect=[col_actor, pi_actor],
            ),
            patch(
                "apps.researchops.services.projects.require_active_department",
                return_value=dept,
            ),
            patch("apps.researchops.services.projects.transaction.atomic") as m_tx,
            pytest.raises(PermissionDeniedDomainError, match="PI ownership"),
        ):
            create_research_project(
                tenant_id=tid,
                department_id=did,
                project_code="DS-NEG-2",
                title="Direct Other PI",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=pi_mid,
                status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope_col,
                caller_permissions=create_only,
                actor_user_id=uid,
                actor_membership_id=col_mid,
            )
            m_tx.assert_not_called()

        # 3) Negative: spoofing actor_membership_id=pi_mid from scope_col rejected
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                side_effect=[pi_actor, pi_actor],
            ),
            patch(
                "apps.researchops.services.projects.require_active_department",
                return_value=dept,
            ),
            pytest.raises(PermissionDeniedDomainError),
        ):
            create_research_project(
                tenant_id=tid,
                department_id=did,
                project_code="DS-SPOOF",
                title="Spoof PI Direct Start",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=pi_mid,
                status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope_col,
                caller_permissions=create_only,
                actor_user_id=uid,
                actor_membership_id=pi_mid,
            )

        # 4) Positive: PI without .approve CAN create own project as IN_PROGRESS
        pi_proj = ResearchProject(
            id=uuid.uuid4(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            project_code="DS-PI-OK",
            title="PI Direct Start",
            project_type=ResearchProjectType.FACULTY_RESEARCH,
            principal_investigator_id=pi_mid,
            created_by_membership_id=pi_mid,
            status=ResearchProjectStatus.IN_PROGRESS,
        )
        pi_proj.save = MagicMock()  # type: ignore[method-assign]
        pi_hist = ProjectStatusHistory(
            id=uuid.uuid4(),
            tenant_id=tid,
            research_project_id=pi_proj.id,
            to_status=ResearchProjectStatus.IN_PROGRESS,
            changed_by_membership_id=pi_mid,
        )
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                side_effect=[pi_actor, pi_actor],
            ),
            patch(
                "apps.researchops.services.projects.require_active_department",
                return_value=dept,
            ),
            patch("apps.researchops.services.projects.transaction.atomic"),
            patch(
                "apps.researchops.services.projects.assert_research_project_quota",
                return_value=FACULTY_RESEARCH_QUOTA_KEY,
            ),
            patch(
                "apps.researchops.services.projects.ResearchProject",
                return_value=pi_proj,
            ) as mock_rp_cls,
            patch(
                "apps.researchops.services.projects.append_initial_project_history",
                return_value=pi_hist,
            ),
            patch("apps.researchops.services.projects.AuditService"),
            patch("apps.researchops.services.projects.OutboxService"),
            patch(
                "apps.researchops.services.projects.resolve_project_notification_recipients",
                return_value=[pi_mid],
            ),
        ):
            mock_rp_cls.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = False  # noqa: E501
            created_pi = create_research_project(
                tenant_id=tid,
                department_id=did,
                project_code="DS-PI-OK",
                title="PI Direct Start",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=pi_mid,
                status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope_pi,
                caller_permissions=create_only,
                actor_user_id=uid,
                actor_membership_id=pi_mid,
            )
            assert created_pi.project.status == ResearchProjectStatus.IN_PROGRESS

        # 5) Positive: Admin/Approver CAN create STUDENT (pi=None) as IN_PROGRESS
        adm_proj = ResearchProject(
            id=uuid.uuid4(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            project_code="DS-ADM-OK",
            title="Admin Direct Start",
            project_type=ResearchProjectType.STUDENT_PROJECT,
            principal_investigator_id=None,
            created_by_membership_id=admin_mid,
            status=ResearchProjectStatus.IN_PROGRESS,
        )
        adm_proj.save = MagicMock()  # type: ignore[method-assign]
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=admin_actor,
            ),
            patch(
                "apps.researchops.services.projects.require_active_department",
                return_value=dept,
            ),
            patch("apps.researchops.services.projects.transaction.atomic"),
            patch(
                "apps.researchops.services.projects.assert_research_project_quota",
                return_value=STUDENT_PROJECT_QUOTA_KEY,
            ),
            patch(
                "apps.researchops.services.projects.ResearchProject",
                return_value=adm_proj,
            ) as mock_rp_cls,
            patch(
                "apps.researchops.services.projects.append_initial_project_history",
                return_value=pi_hist,
            ),
            patch("apps.researchops.services.projects.AuditService"),
            patch("apps.researchops.services.projects.OutboxService"),
            patch(
                "apps.researchops.services.projects.resolve_project_notification_recipients",
                return_value=[admin_mid],
            ),
        ):
            mock_rp_cls.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = False  # noqa: E501
            created_adm = create_research_project(
                tenant_id=tid,
                department_id=did,
                project_code="DS-ADM-OK",
                title="Admin Direct Start",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope_admin,
                caller_permissions=approve_perms,
                actor_user_id=uid,
                actor_membership_id=admin_mid,
            )
            assert created_adm.project.status == ResearchProjectStatus.IN_PROGRESS

        # 6) Transitions: DRAFT -> IN_PROGRESS checks PI/Admin; APPROVED -> IN_PROGRESS
        draft_other = ResearchProject(
            id=uuid.uuid4(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            project_code="TR-DS-1",
            title="Draft Other PI",
            project_type=ResearchProjectType.FACULTY_RESEARCH,
            principal_investigator_id=pi_mid,
            created_by_membership_id=col_mid,
            status=ResearchProjectStatus.DRAFT,
        )
        draft_other.updated_at = timezone.now()
        draft_other.save = MagicMock()  # type: ignore[method-assign]
        draft_other.clean_fields = MagicMock()  # type: ignore[method-assign]
        draft_other.clean = MagicMock()  # type: ignore[method-assign]
        tr_hist = ProjectStatusHistory(
            id=uuid.uuid4(),
            tenant_id=tid,
            research_project_id=draft_other.id,
            from_status=ResearchProjectStatus.DRAFT,
            to_status=ResearchProjectStatus.IN_PROGRESS,
            changed_by_membership_id=pi_mid,
        )

        # Negative: colleague without .approve cannot transition DRAFT -> IN_PROGRESS
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=col_actor,
            ),
            patch("apps.researchops.services.projects.transaction.atomic"),
            patch(
                "apps.researchops.services.projects.get_project_for_scope",
                return_value=draft_other,
            ),
            patch(
                "apps.researchops.services.projects.ProjectStatusHistory"
            ) as mock_psh,
            patch("apps.researchops.services.projects.AuditService") as mock_aud,
            patch("apps.researchops.services.projects.OutboxService") as mock_obx,
        ):
            with pytest.raises(PermissionDeniedDomainError, match="PI ownership"):
                transition_research_project_status(
                    tenant_id=tid,
                    project_id=draft_other.id,
                    to_status=ResearchProjectStatus.IN_PROGRESS,
                    scope=scope_col,
                    caller_permissions=update_only,
                    actor_user_id=uid,
                    actor_membership_id=col_mid,
                )
            draft_other.save.assert_not_called()
            mock_psh.objects.create.assert_not_called()
            mock_aud.log_tenant_event.assert_not_called()
            mock_obx.publish.assert_not_called()

        # Negative: spoofing actor_membership_id=pi_mid rejected on DRAFT -> IN_PROGRESS
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=pi_actor,
            ),
            patch("apps.researchops.services.projects.transaction.atomic"),
            patch(
                "apps.researchops.services.projects.get_project_for_scope",
                return_value=draft_other,
            ),
            pytest.raises(PermissionDeniedDomainError),
        ):
            transition_research_project_status(
                tenant_id=tid,
                project_id=draft_other.id,
                to_status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope_col,
                caller_permissions=update_only,
                actor_user_id=uid,
                actor_membership_id=pi_mid,
            )

        # Positive: PI (without .approve) transitions own DRAFT -> IN_PROGRESS
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=pi_actor,
            ),
            patch("apps.researchops.services.projects.transaction.atomic"),
            patch(
                "apps.researchops.services.projects.get_project_for_scope",
                return_value=draft_other,
            ),
            patch(
                "apps.researchops.services.projects.assert_research_project_quota",
                return_value=FACULTY_RESEARCH_QUOTA_KEY,
            ),
            patch(
                "apps.researchops.services.projects.ProjectStatusHistory"
            ) as mock_psh,
            patch("apps.researchops.services.projects.AuditService"),
            patch("apps.researchops.services.projects.OutboxService"),
            patch(
                "apps.researchops.services.projects.resolve_project_notification_recipients",
                return_value=[pi_mid],
            ),
        ):
            mock_psh.objects.create.return_value = tr_hist
            pi_started = transition_research_project_status(
                tenant_id=tid,
                project_id=draft_other.id,
                to_status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope_pi,
                caller_permissions=update_only,
                actor_user_id=uid,
                actor_membership_id=pi_mid,
            )
            assert pi_started.project.status == ResearchProjectStatus.IN_PROGRESS

        # Positive control: non-PI colleague CAN transition APPROVED -> IN_PROGRESS
        draft_other.status = ResearchProjectStatus.APPROVED
        with (
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=col_actor,
            ),
            patch("apps.researchops.services.projects.transaction.atomic"),
            patch(
                "apps.researchops.services.projects.get_project_for_scope",
                return_value=draft_other,
            ),
            patch(
                "apps.researchops.services.projects.ProjectStatusHistory"
            ) as mock_psh,
            patch("apps.researchops.services.projects.AuditService"),
            patch("apps.researchops.services.projects.OutboxService"),
            patch(
                "apps.researchops.services.projects.resolve_project_notification_recipients",
                return_value=[pi_mid],
            ),
        ):
            mock_psh.objects.create.return_value = tr_hist
            started_after_approval = transition_research_project_status(
                tenant_id=tid,
                project_id=draft_other.id,
                to_status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope_col,
                caller_permissions=update_only,
                actor_user_id=uid,
                actor_membership_id=col_mid,
            )
            assert (
                started_after_approval.project.status
                == ResearchProjectStatus.IN_PROGRESS
            )


def test_faculty_profile_aggregation_scope_unit() -> None:
    """Verify get_faculty_profile applies ScopeResolver to associated projects."""
    tid = uuid.uuid4()
    c1_id = uuid.uuid4()
    c2_id = uuid.uuid4()
    d1_id = uuid.uuid4()
    d2_id = uuid.uuid4()
    d3_id = uuid.uuid4()
    fac_mid = uuid.uuid4()
    hod_mid = uuid.uuid4()
    ca_mid = uuid.uuid4()
    other_own_mid = uuid.uuid4()

    fp = FacultyProfile(
        id=uuid.uuid4(),
        tenant_id=tid,
        membership_id=fac_mid,
        campus_id=c1_id,
        department_id=d1_id,
        designation="Professor",
    )
    member = MagicMock(id=fac_mid, employee_code="F-100")
    member.user.full_name = "Dr. Meera Nair"

    p_d1 = ResearchProject(
        id=uuid.uuid4(),
        tenant_id=tid,
        campus_id=c1_id,
        department_id=d1_id,
        project_code="P-D1",
        title="D1 Project",
        project_type=ResearchProjectType.FACULTY_RESEARCH,
        principal_investigator_id=fac_mid,
        created_by_membership_id=fac_mid,
        status=ResearchProjectStatus.IN_PROGRESS,
    )
    p_d2 = ResearchProject(
        id=uuid.uuid4(),
        tenant_id=tid,
        campus_id=c1_id,
        department_id=d2_id,
        project_code="P-D2",
        title="D2 Guided Project",
        project_type=ResearchProjectType.STUDENT_PROJECT,
        principal_investigator_id=None,
        created_by_membership_id=hod_mid,
        status=ResearchProjectStatus.COMPLETED,
    )
    p_c2 = ResearchProject(
        id=uuid.uuid4(),
        tenant_id=tid,
        campus_id=c2_id,
        department_id=d3_id,
        project_code="P-C2",
        title="C2 Cross-Campus Project",
        project_type=ResearchProjectType.FACULTY_RESEARCH,
        principal_investigator_id=None,
        created_by_membership_id=hod_mid,
        status=ResearchProjectStatus.IN_PROGRESS,
    )

    scope_dept = _fake_scope(
        membership_id=hod_mid,
        scope_level=ScopeLevel.DEPARTMENT,
        department_ids=(d1_id,),
    )
    scope_campus = _fake_scope(
        membership_id=ca_mid,
        scope_level=ScopeLevel.CAMPUS,
        campus_ids=(c1_id,),
    )
    scope_own_self = _fake_scope(
        membership_id=fac_mid,
        scope_level=ScopeLevel.OWNED_ONLY,
        campus_ids=(c1_id,),
        department_ids=(d1_id,),
    )
    scope_own_wrong_dept = _fake_scope(
        membership_id=fac_mid,
        scope_level=ScopeLevel.OWNED_ONLY,
        campus_ids=(c1_id,),
        department_ids=(d2_id,),
    )
    scope_own_other = _fake_scope(
        membership_id=other_own_mid,
        scope_level=ScopeLevel.OWNED_ONLY,
        campus_ids=(c1_id,),
        department_ids=(d1_id,),
    )

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        # OWNED_ONLY caller viewing peer or out-of-placement own profile denied
        for denied_scope in (scope_own_other, scope_own_wrong_dept):
            with (
                patch("apps.researchops.services.profiles.FacultyProfile") as mock_fp,
                pytest.raises(PermissionDeniedDomainError),
            ):
                mock_fp.objects.for_tenant.return_value.filter.return_value.first.return_value = fp  # noqa: E501
                get_faculty_profile(
                    tenant_id=tid,
                    profile_id=fp.id,
                    scope=denied_scope,
                    caller_permissions={"researchops.projects.view"},
                )

        # Verify filter_projects_by_scope stops DEPARTMENT / CAMPUS / OWNED_ONLY leaks
        for target_scope, expected_projects, exp_active, exp_done in (
            (scope_dept, [p_d1], 1, 0),
            (scope_campus, [p_d1, p_d2], 1, 1),
            (scope_own_self, [p_d1, p_d2, p_c2], 2, 1),
        ):
            with (
                patch("apps.researchops.services.profiles.FacultyProfile") as mock_fp,
                patch("apps.researchops.services.profiles.Membership") as mock_mem,
                patch(
                    "apps.researchops.services.profiles.ResearchProjectMember"
                ) as mock_rpm,
                patch("apps.researchops.services.profiles.ProjectGuide") as mock_pg,
                patch("apps.researchops.services.profiles.ResearchProject"),
                patch(
                    "apps.researchops.services.profiles.filter_projects_by_scope"
                ) as mock_filter_scope,
                patch("apps.researchops.services.profiles.PublicationAuthor"),
                patch("apps.researchops.services.profiles.Publication") as mock_pub,
                patch("apps.researchops.services.profiles.Patent") as mock_pat,
            ):
                mock_fp.objects.for_tenant.return_value.filter.return_value.first.return_value = fp  # noqa: E501
                mock_mem.objects.select_related.return_value.filter.return_value.only.return_value.first.return_value = member  # noqa: E501
                mock_rpm.objects.for_tenant.return_value.filter.return_value.values_list.return_value = [  # noqa: E501
                    (p_c2.id, "CO_PI")
                ]
                mock_pg.objects.for_tenant.return_value.filter.return_value.values_list.return_value = [  # noqa: E501
                    (p_d2.id, "PRIMARY_GUIDE")
                ]
                scoped_qs = MagicMock()
                scoped_qs.only.return_value.order_by.return_value = expected_projects
                mock_filter_scope.return_value = scoped_qs
                mock_pub.objects.for_tenant.return_value.filter.return_value.aggregate.return_value = {  # noqa: E501
                    "verified": 1,
                    "submitted": 0,
                }
                mock_pat.objects.for_tenant.return_value.filter.return_value.aggregate.return_value = {  # noqa: E501
                    "verified": 0,
                    "granted": 0,
                }

                summary = get_faculty_profile(
                    tenant_id=tid,
                    profile_id=fp.id,
                    scope=target_scope,
                    caller_permissions={"researchops.projects.view"},
                )
                assert mock_filter_scope.call_args.kwargs["scope"] is target_scope
                assert [b.id for b in summary.projects] == [
                    p.id for p in expected_projects
                ]
                assert summary.active_projects_count == exp_active
                assert summary.completed_projects_count == exp_done


def test_case_insensitive_migration_0005_and_savepoint_unit() -> None:
    """Verify M5.2 migration 0005 constraints, RLS preflight & savepoint errors."""
    stu_constraints = {
        c.name: c
        for c in StudentProfile._meta.constraints
        if isinstance(c, UniqueConstraint)
    }
    prj_constraints = {
        c.name: c
        for c in ResearchProject._meta.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert "uq_students_tenant_roll_lower" in stu_constraints
    assert "uq_projects_tenant_code_lower" in prj_constraints
    assert stu_constraints["uq_students_tenant_roll_lower"].expressions == (
        F("tenant_id"),
        Lower(Trim("roll_number")),
    )
    assert prj_constraints["uq_projects_tenant_code_lower"].expressions == (
        F("tenant_id"),
        Lower(Trim("project_code")),
    )

    m5_mod = importlib.import_module(
        "apps.researchops.migrations.0005_researchops_m52_case_insensitive_uniqueness"
    )
    tid = uuid.uuid4()
    fake_cursor = MagicMock()
    fake_conn = MagicMock(vendor="postgresql")
    fake_conn.cursor.return_value.__enter__.return_value = fake_cursor
    fake_editor = MagicMock(connection=fake_conn)

    fake_tenant_qs = MagicMock()
    fake_tenant_qs.order_by.return_value.values_list.return_value = [tid]

    # Case-variant conflict in student_profiles aborts migration & resets RLS context
    stu_a = MagicMock(id=uuid.uuid4(), roll_number="23ECE01")
    stu_b = MagicMock(id=uuid.uuid4(), roll_number="23ece01")
    fake_apps = MagicMock()
    fake_tenant_model = MagicMock(objects=fake_tenant_qs)
    fake_stu_model = MagicMock()
    fake_stu_model.objects.filter.return_value.order_by.return_value = [stu_a, stu_b]
    fake_prj_model = MagicMock()
    fake_prj_model.objects.filter.return_value.order_by.return_value = []

    def _get_model(app: str, name: str) -> Any:
        if (app, name) == ("organizations", "Tenant"):
            return fake_tenant_model
        if (app, name) == ("researchops", "StudentProfile"):
            return fake_stu_model
        return fake_prj_model

    fake_apps.get_model.side_effect = _get_model
    with pytest.raises(RuntimeError, match="uq_students_tenant_roll_lower"):
        m5_mod._validate_case_insensitive_natural_keys(fake_apps, fake_editor)
    executed_sql = [c.args[0] for c in fake_cursor.execute.call_args_list]
    assert executed_sql[0] == "SELECT set_config('app.current_tenant_id', %s, true)"
    assert executed_sql[-1] == "SELECT set_config('app.current_tenant_id', '', true)"

    # Clean whitespace rows get trimmed without error
    fake_cursor.execute.reset_mock()
    stu_ws = MagicMock(id=uuid.uuid4(), roll_number=" 23ECE01 ")
    prj_ws = MagicMock(id=uuid.uuid4(), project_code=" FAC-01 ")
    fake_stu_model.objects.filter.return_value.order_by.return_value = [stu_ws]
    fake_prj_model.objects.filter.return_value.order_by.return_value = [prj_ws]
    m5_mod._validate_case_insensitive_natural_keys(fake_apps, fake_editor)
    fake_stu_model.objects.filter.return_value.update.assert_called_once_with(
        roll_number="23ECE01"
    )
    fake_prj_model.objects.filter.return_value.update.assert_called_once_with(
        project_code="FAC-01"
    )

    # Savepoint IntegrityError fallback on update_student_profile
    register_commercial_quota_provider(_FakeQuotaProvider(limit=5))
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    did = uuid.uuid4()
    cid = uuid.uuid4()
    scope = _fake_scope(membership_id=mid, scope_level=ScopeLevel.TENANT)
    actor = _fake_membership(tenant_id=tid, membership_id=mid)
    stu_row = StudentProfile(
        id=uuid.uuid4(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        membership_id=None,
        roll_number="OLD-01",
        full_name="Test Student",
        status=StudentProfileStatus.ACTIVE,
    )
    stu_row.updated_at = timezone.now()
    stu_row.clean_fields = MagicMock()  # type: ignore[method-assign]
    stu_row.clean = MagicMock()  # type: ignore[method-assign]
    save_err = IntegrityError("uq_students_tenant_roll_lower")
    stu_row.save = MagicMock(side_effect=save_err)  # type: ignore[method-assign]

    c1, c2, ctx = _offline_tenant(tid)
    with (
        c1,
        c2,
        ctx,
        patch(
            "apps.researchops.services.profiles.require_active_membership",
            return_value=actor,
        ),
        patch("apps.researchops.services.profiles.transaction.atomic"),
        patch("apps.researchops.services.profiles.StudentProfile") as mock_sp_cls,
        pytest.raises(DuplicateResourceError),
    ):
        mock_sp_cls.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = stu_row  # noqa: E501
        mock_sp_cls.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.exclude.return_value.exists.return_value = False  # noqa: E501
        update_student_profile(
            tenant_id=tid,
            student_profile_id=stu_row.id,
            roll_number="new-01",
            scope=scope,
            caller_permissions={"researchops.students.manage"},
            actor_user_id=uid,
            actor_membership_id=mid,
        )
