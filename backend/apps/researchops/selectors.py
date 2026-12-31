"""Read-only ResearchProject selectors for LabOps integration (`GOV-036`).

Per `MODULE_DEPENDENCIES.md` and `GOV-036`, Layer-2 callers such as `apps.labops`
use this read-only selector interface to validate optional `research_project_id`
references without mutating `ResearchProject` or introducing Phase-5 workflows.
All selectors fail closed when `active_tenant_id()` does not match `tenant_id`.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, cast

from django.db import connections
from django.db.models import Q, QuerySet, Subquery

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.organizations.models import Membership, MembershipStatus, ScopeLevel
from apps.permissions.models import MembershipRole, Role
from apps.researchops.enums import (
    ResearchProjectStatus,
    StudentProfileStatus,
    VerificationStatus,
)
from apps.researchops.exceptions import InvalidStateTransitionError
from apps.researchops.models import (
    ACTIVE_RESEARCH_PROJECT_STATUSES,
    FacultyProfile,
    Patent,
    ProjectGuide,
    Publication,
    ResearchProject,
    ResearchProjectMember,
    StudentProfile,
)

SPONSORABLE_ACTIVE_RESEARCH_PROJECT_STATUSES: Final[tuple[str, ...]] = (
    ResearchProjectStatus.DRAFT,
    ResearchProjectStatus.PROPOSED,
    ResearchProjectStatus.UNDER_REVIEW,
    ResearchProjectStatus.APPROVED,
    ResearchProjectStatus.IN_PROGRESS,
    ResearchProjectStatus.ON_HOLD,
)
SPONSORABLE_BACKFILL_RESEARCH_PROJECT_STATUSES: Final[tuple[str, ...]] = (
    *SPONSORABLE_ACTIVE_RESEARCH_PROJECT_STATUSES,
    ResearchProjectStatus.COMPLETED,
)
OUTCOME_EXCLUDED_RESEARCH_PROJECT_STATUSES: Final[frozenset[str]] = frozenset(
    {
        ResearchProjectStatus.CANCELLED,
        ResearchProjectStatus.REJECTED,
    }
)

if TYPE_CHECKING:
    from apps.permissions.evaluator import ScopeResolver


@dataclass(frozen=True, slots=True)
class ResearchProjectSummary:
    """Immutable read-only projection of a foundational ResearchProject row."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    campus_id: uuid.UUID
    department_id: uuid.UUID
    project_code: str
    title: str
    project_type: str
    status: str

    @property
    def is_active_linkable(self) -> bool:
        """Return whether the project is in an active linkable lifecycle state."""
        return self.status in ACTIVE_RESEARCH_PROJECT_STATUSES


def _require_matching_tenant(tenant_id: uuid.UUID | str) -> uuid.UUID:
    validated = coerce_uuid(tenant_id)
    bound = active_tenant_id()
    if bound is None or bound != validated:
        raise TenantContextMissingError(
            "ResearchProject selectors require a matching active tenant_context()."
        )
    return validated


def _to_summary(project: ResearchProject) -> ResearchProjectSummary:
    return ResearchProjectSummary(
        id=project.id,
        tenant_id=project.tenant_id,
        campus_id=project.campus_id,
        department_id=project.department_id,
        project_code=project.project_code,
        title=project.title,
        project_type=project.project_type,
        status=project.status,
    )


_CANONICAL_FACULTY_ROLE_SLUG: Final[str] = "faculty_member"


def _in_active_default_transaction() -> bool:
    try:
        return bool(getattr(connections["default"], "in_atomic_block", False))
    except Exception:
        return False


def _scope_member_passes_attr_checks(scope: ScopeResolver) -> bool:
    member = scope.membership
    status = getattr(member, "status", None)
    if status is not None and status != MembershipStatus.ACTIVE:
        return False
    user = getattr(member, "user", None)
    if user is not None:
        user_status = getattr(user, "status", None)
        if user_status is not None and user_status != UserStatus.ACTIVE:
            return False
    return True


def _is_active_membership_in_db(
    *, tenant_id: uuid.UUID, membership_id: uuid.UUID
) -> bool:
    return bool(
        Membership.objects.filter(
            tenant_id=tenant_id,
            id=membership_id,
            status=MembershipStatus.ACTIVE,
            user__status=UserStatus.ACTIVE,
        ).exists()
    )


def _membership_has_faculty_guide_credentials(
    *, tenant_id: uuid.UUID, membership_id: uuid.UUID
) -> bool:
    if not (
        FacultyProfile.objects.for_tenant(tenant_id)
        .filter(membership_id=membership_id)
        .exists()
    ):
        return False
    faculty_role_ids = list(
        Role.objects.filter(
            tenant_id=tenant_id,
            slug=_CANONICAL_FACULTY_ROLE_SLUG,
            is_active=True,
            is_portal_role=False,
        ).values_list("id", flat=True)
    )
    if not faculty_role_ids:
        return False
    return bool(
        MembershipRole.objects.filter(
            tenant_id=tenant_id,
            membership_id=membership_id,
            role_id__in=faculty_role_ids,
        ).exists()
    )


def _has_required_project_campus_scope(
    *,
    scope: ScopeResolver | None,
    project_campus_id: uuid.UUID,
    project_department_id: uuid.UUID | None = None,
) -> bool:
    if scope is None or scope.scope_level == ScopeLevel.TENANT:
        return True
    if scope.scope_level not in ScopeLevel.values:
        return False
    if not scope.campus_ids or str(project_campus_id) not in scope.campus_ids:
        return False
    if scope.scope_level != ScopeLevel.DEPARTMENT:
        return True
    return (
        project_department_id is not None
        and bool(scope.department_ids)
        and str(project_department_id) in scope.department_ids
    )


def _has_active_guide_or_member_role(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    membership_id: uuid.UUID,
) -> bool:
    if (
        ResearchProjectMember.objects.for_tenant(tenant_id)
        .filter(
            research_project_id=project_id,
            membership_id=membership_id,
            is_active=True,
        )
        .exists()
    ):
        return True
    if (
        ProjectGuide.objects.for_tenant(tenant_id)
        .filter(
            research_project_id=project_id,
            guide_membership_id=membership_id,
            is_active=True,
        )
        .exists()
    ):
        return _membership_has_faculty_guide_credentials(
            tenant_id=tenant_id,
            membership_id=membership_id,
        )
    return False


def _project_authorized_for_member(
    *,
    tenant_id: uuid.UUID | str,
    project_id: uuid.UUID | str,
    membership_id: uuid.UUID | str,
    scope: ScopeResolver | None = None,
    allow_owner_or_pi: bool = False,
) -> bool:
    validated_tenant = _require_matching_tenant(tenant_id)
    validated_project = coerce_uuid(project_id)
    validated_member = coerce_uuid(membership_id)
    if scope is not None and not _scope_member_passes_attr_checks(scope):
        return False

    query_fields = ["id", "campus_id", "department_id"]
    if allow_owner_or_pi:
        query_fields.extend(["principal_investigator_id", "created_by_membership_id"])
    project = (
        ResearchProject.objects.for_tenant(validated_tenant)
        .filter(id=validated_project)
        .only(*query_fields)
        .first()
    )
    if project is None:
        return False
    if not _has_required_project_campus_scope(
        scope=scope,
        project_campus_id=project.campus_id,
        project_department_id=getattr(project, "department_id", None),
    ):
        return False
    if not _is_active_membership_in_db(
        tenant_id=validated_tenant, membership_id=validated_member
    ):
        return False
    if allow_owner_or_pi and (
        project.principal_investigator_id == validated_member
        or project.created_by_membership_id == validated_member
    ):
        return True
    return _has_active_guide_or_member_role(
        tenant_id=validated_tenant,
        project_id=validated_project,
        membership_id=validated_member,
    )


def is_authorized_project_guide_or_member(
    *,
    tenant_id: uuid.UUID | str,
    project_id: uuid.UUID | str,
    membership_id: uuid.UUID | str,
    scope: ScopeResolver | None = None,
) -> bool:
    """Return True if an active member holds an active guide or team role on project."""
    return _project_authorized_for_member(
        tenant_id=tenant_id,
        project_id=project_id,
        membership_id=membership_id,
        scope=scope,
        allow_owner_or_pi=False,
    )


def is_authorized_project_accessor(
    *,
    tenant_id: uuid.UUID | str,
    project_id: uuid.UUID | str,
    membership_id: uuid.UUID | str,
    scope: ScopeResolver | None = None,
) -> bool:
    """Return True for active project creator, PI, credentialed guide, or member."""
    return _project_authorized_for_member(
        tenant_id=tenant_id,
        project_id=project_id,
        membership_id=membership_id,
        scope=scope,
        allow_owner_or_pi=True,
    )


def _owned_only_allows_project_link(
    *,
    tenant_id: uuid.UUID,
    project: ResearchProject,
    scope: ScopeResolver,
) -> bool:
    if not _scope_member_passes_attr_checks(scope):
        return False
    if not _has_required_project_campus_scope(
        scope=scope,
        project_campus_id=project.campus_id,
        project_department_id=getattr(project, "department_id", None),
    ):
        return False
    if scope.allows_object(
        project,
        campus_attr="campus_id",
        department_attr="department_id",
        owner_attrs=("principal_investigator_id", "created_by_membership_id"),
    ):
        if isinstance(scope.membership, Membership):
            return _is_active_membership_in_db(
                tenant_id=tenant_id, membership_id=scope.membership.id
            )
        return True
    return is_authorized_project_guide_or_member(
        tenant_id=tenant_id,
        project_id=project.id,
        membership_id=scope.membership.id,
        scope=scope,
    )


def get_research_project_summary(
    *,
    tenant_id: uuid.UUID | str,
    project_id: uuid.UUID | str,
) -> ResearchProjectSummary | None:
    """Return read-only project summary in active tenant, or None if not found."""
    validated_tenant = _require_matching_tenant(tenant_id)
    validated_project = coerce_uuid(project_id)
    project = (
        ResearchProject.objects.for_tenant(validated_tenant)
        .filter(id=validated_project)
        .only(
            "id",
            "tenant_id",
            "campus_id",
            "department_id",
            "project_code",
            "title",
            "project_type",
            "status",
        )
        .first()
    )
    if project is None:
        return None
    return _to_summary(project)


def require_linkable_research_project(
    *,
    tenant_id: uuid.UUID | str,
    project_id: uuid.UUID | str,
    allowed_statuses: Collection[str] = ACTIVE_RESEARCH_PROJECT_STATUSES,
    scope: ScopeResolver | None = None,
    lock_for_update: bool | None = None,
) -> ResearchProjectSummary:
    """Resolve an active tenant project for FK linking or raise 404/403/400."""
    use_lock = (
        lock_for_update
        if lock_for_update is not None
        else _in_active_default_transaction()
    )
    if scope is None:
        if not use_lock:
            summary = get_research_project_summary(
                tenant_id=tenant_id, project_id=project_id
            )
            if summary is None:
                raise ResourceNotFoundDomainError(
                    "Referenced research project was not found."
                )
        else:
            validated_tenant = _require_matching_tenant(tenant_id)
            validated_project = coerce_uuid(project_id)
            locked_project = (
                ResearchProject.objects.for_tenant(validated_tenant)
                .select_for_update()
                .filter(id=validated_project)
                .only(
                    "id",
                    "tenant_id",
                    "campus_id",
                    "department_id",
                    "project_code",
                    "title",
                    "project_type",
                    "status",
                )
                .first()
            )
            if locked_project is None:
                raise ResourceNotFoundDomainError(
                    "Referenced research project was not found."
                )
            summary = _to_summary(locked_project)
        if summary.status not in allowed_statuses:
            raise ValidationDomainError(
                f"Research project '{summary.project_code}' is in status "
                f"'{summary.status}' and cannot be linked to active resource requests."
            )
        return summary

    validated_tenant = _require_matching_tenant(tenant_id)
    validated_project = coerce_uuid(project_id)
    project_qs = ResearchProject.objects.for_tenant(validated_tenant)
    if use_lock:
        project_qs = project_qs.select_for_update()
    project = (
        project_qs.filter(id=validated_project)
        .only(
            "id",
            "tenant_id",
            "campus_id",
            "department_id",
            "principal_investigator_id",
            "created_by_membership_id",
            "project_code",
            "title",
            "project_type",
            "status",
        )
        .first()
    )
    if project is None:
        raise ResourceNotFoundDomainError("Referenced research project was not found.")
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        allowed = _owned_only_allows_project_link(
            tenant_id=validated_tenant, project=project, scope=scope
        )
    else:
        allowed = _has_required_project_campus_scope(
            scope=scope,
            project_campus_id=project.campus_id,
            project_department_id=getattr(project, "department_id", None),
        ) and scope.allows_object(
            project,
            campus_attr="campus_id",
            department_attr="department_id",
            owner_attrs=("principal_investigator_id", "created_by_membership_id"),
        )
    if not allowed:
        raise PermissionDeniedDomainError(
            "Referenced research project lies outside your institutional scope."
        )
    summary = _to_summary(project)
    if summary.status not in allowed_statuses:
        raise ValidationDomainError(
            f"Research project '{summary.project_code}' is in status "
            f"'{summary.status}' and cannot be linked to active resource requests."
        )
    return summary


def list_linkable_research_projects(
    *,
    tenant_id: uuid.UUID | str,
    scope: ScopeResolver | None = None,
    campus_id: uuid.UUID | str | None = None,
    department_id: uuid.UUID | str | None = None,
    allowed_statuses: Collection[str] = ACTIVE_RESEARCH_PROJECT_STATUSES,
) -> tuple[ResearchProjectSummary, ...]:
    """Return read-only linkable project summaries scoped cleanly inside tenant."""
    validated_tenant = _require_matching_tenant(tenant_id)
    qs: QuerySet[ResearchProject] = ResearchProject.objects.for_tenant(
        validated_tenant
    ).filter(status__in=list(allowed_statuses))
    if scope is not None:
        if scope.scope_level == ScopeLevel.OWNED_ONLY:
            if (
                not scope.campus_ids
                or not _scope_member_passes_attr_checks(scope)
                or not _is_active_membership_in_db(
                    tenant_id=validated_tenant, membership_id=scope.membership.id
                )
            ):
                return ()
            qs = qs.filter(campus_id__in=scope.campus_ids)
            member_ids = (
                ResearchProjectMember.objects.for_tenant(validated_tenant)
                .filter(membership_id=scope.membership.id, is_active=True)
                .values("research_project_id")
            )
            owned_filter = (
                Q(principal_investigator_id=scope.membership.id)
                | Q(created_by_membership_id=scope.membership.id)
                | Q(id__in=Subquery(member_ids))
            )
            if _membership_has_faculty_guide_credentials(
                tenant_id=validated_tenant, membership_id=scope.membership.id
            ):
                guide_ids = (
                    ProjectGuide.objects.for_tenant(validated_tenant)
                    .filter(guide_membership_id=scope.membership.id, is_active=True)
                    .values("research_project_id")
                )
                owned_filter |= Q(id__in=Subquery(guide_ids))
            qs = qs.filter(owned_filter)
        else:
            if scope.scope_level != ScopeLevel.TENANT and (
                not scope.campus_ids
                or (
                    scope.scope_level == ScopeLevel.DEPARTMENT
                    and not scope.department_ids
                )
            ):
                return ()
            qs = cast(
                QuerySet[ResearchProject],
                scope.filter_queryset(
                    qs,
                    campus_field="campus_id",
                    department_field="department_id",
                    owner_fields=(
                        "principal_investigator_id",
                        "created_by_membership_id",
                    ),
                ),
            )
    if campus_id is not None:
        qs = qs.filter(campus_id=coerce_uuid(campus_id))
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    rows = qs.only(
        "id",
        "tenant_id",
        "campus_id",
        "department_id",
        "project_code",
        "title",
        "project_type",
        "status",
    ).order_by("project_code", "id")
    return tuple(_to_summary(row) for row in rows)


def get_research_project_summaries_by_ids(
    *,
    tenant_id: uuid.UUID | str,
    project_ids: Collection[uuid.UUID],
) -> dict[uuid.UUID, ResearchProjectSummary]:
    """Return read-only summaries indexed by ID scoped strictly inside tenant."""
    ids = list({pid for pid in project_ids if pid is not None})
    if not ids:
        return {}
    validated_tenant = _require_matching_tenant(tenant_id)
    rows = (
        ResearchProject.objects.for_tenant(validated_tenant)
        .filter(id__in=ids)
        .only(
            "id",
            "tenant_id",
            "campus_id",
            "department_id",
            "project_code",
            "title",
            "project_type",
            "status",
        )
    )
    return {row.id: _to_summary(row) for row in rows}


_INDUSTRYOPS_STUDENT_FIELDS: tuple[str, ...] = (
    "id",
    "roll_number",
    "full_name",
    "campus_id",
    "department_id",
    "program",
    "current_semester",
    "graduation_year",
    "status",
)


@dataclass(frozen=True, slots=True)
class IndustryOpsStudentSummary:
    """Strictly 9-field non-login academic selector payload (M6-PO-06, D-03)."""

    id: uuid.UUID
    roll_number: str
    full_name: str
    campus_id: uuid.UUID
    department_id: uuid.UUID
    program: str
    current_semester: int | None
    graduation_year: int | None
    status: str


def _to_industryops_student_summary(
    student: StudentProfile,
) -> IndustryOpsStudentSummary:
    return IndustryOpsStudentSummary(
        id=student.id,
        roll_number=student.roll_number,
        full_name=student.full_name,
        campus_id=student.campus_id,
        department_id=student.department_id,
        program=student.program,
        current_semester=student.current_semester,
        graduation_year=student.graduation_year,
        status=student.status,
    )


def _assert_non_owned_industryops_scope(
    *,
    scope: ScopeResolver | None,
    action_label: str,
    trusted_internal: bool,
) -> None:
    if trusted_internal:
        return
    if scope is None:
        raise PermissionDeniedDomainError(
            f"Institutional workspace scope is required for {action_label}."
        )
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        raise PermissionDeniedDomainError(
            f"OWNED_ONLY callers are denied for {action_label}."
        )


def _assert_industryops_student_scope(
    *,
    scope: ScopeResolver | None,
    trusted_internal: bool,
) -> None:
    _assert_non_owned_industryops_scope(
        scope=scope,
        action_label="IndustryOps student access",
        trusted_internal=trusted_internal,
    )


def list_student_profiles_for_industryops_queryset(
    *,
    tenant_id: uuid.UUID | str,
    scope: ScopeResolver | None,
    campus_id: uuid.UUID | str | None = None,
    department_id: uuid.UUID | str | None = None,
    graduation_year: int | None = None,
    status: str | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[StudentProfile]:
    """Read-only scoped academic selector for IndustryOps (M6-PO-06, D-03).

    Excludes WITHDRAWN rows and never reads or searches email/phone.
    """
    validated_tenant = _require_matching_tenant(tenant_id)
    _assert_industryops_student_scope(scope=scope, trusted_internal=trusted_internal)

    qs: QuerySet[StudentProfile] = (
        StudentProfile.objects.for_tenant(validated_tenant)
        .exclude(status=StudentProfileStatus.WITHDRAWN)
        .only(*_INDUSTRYOPS_STUDENT_FIELDS)
    )
    if not trusted_internal and scope is not None:
        qs = cast(
            QuerySet[StudentProfile],
            scope.filter_queryset(
                qs,
                campus_field="campus_id",
                department_field="department_id",
                owner_fields=(),
            ),
        )
    if campus_id is not None:
        qs = qs.filter(campus_id=coerce_uuid(campus_id))
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    if graduation_year is not None:
        if (
            isinstance(graduation_year, bool)
            or not isinstance(graduation_year, int)
            or graduation_year < 1950
            or graduation_year > 2100
        ):
            raise ValidationDomainError(
                "graduation_year must be an integer between 1950 and 2100."
            )
        qs = qs.filter(graduation_year=graduation_year)
    if status is not None:
        clean_status = status.strip().upper()
        if clean_status not in StudentProfileStatus.values:
            raise ValidationDomainError(f"Unsupported student status '{status}'.")
        if clean_status == StudentProfileStatus.WITHDRAWN:
            raise ValidationDomainError(
                "WITHDRAWN student profiles are excluded from IndustryOps selection."
            )
        qs = qs.filter(status=clean_status)
    clean_search = (search or "").strip()
    if clean_search:
        qs = qs.filter(
            Q(roll_number__icontains=clean_search)
            | Q(full_name__icontains=clean_search)
            | Q(program__icontains=clean_search)
        )
    return qs.order_by("roll_number", "id")


def get_student_profile_for_industryops(
    *,
    tenant_id: uuid.UUID | str,
    student_profile_id: uuid.UUID | str,
    scope: ScopeResolver | None,
    allow_withdrawn: bool = False,
    trusted_internal: bool = False,
) -> IndustryOpsStudentSummary:
    """Resolve one non-withdrawn in-scope StudentProfile using strictly 9 fields."""
    validated_tenant = _require_matching_tenant(tenant_id)
    _assert_industryops_student_scope(scope=scope, trusted_internal=trusted_internal)
    validated_student = coerce_uuid(student_profile_id)
    student = (
        StudentProfile.objects.for_tenant(validated_tenant)
        .filter(id=validated_student)
        .only(*_INDUSTRYOPS_STUDENT_FIELDS)
        .first()
    )
    if student is None:
        raise ResourceNotFoundDomainError("Referenced student profile was not found.")
    if (
        not trusted_internal
        and scope is not None
        and not scope.allows_location(
            campus_id=student.campus_id,
            department_id=student.department_id,
        )
    ):
        raise PermissionDeniedDomainError(
            "Referenced student profile lies outside your institutional scope."
        )
    if not allow_withdrawn and student.status == StudentProfileStatus.WITHDRAWN:
        raise ValidationDomainError(
            "WITHDRAWN student profiles cannot be nominated or onboarded."
        )
    return _to_industryops_student_summary(student)


def map_student_profiles_scope_info_for_industryops(
    *,
    tenant_id: uuid.UUID | str,
    student_profile_ids: Collection[uuid.UUID],
) -> dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID]]:
    """Return non-PII `(campus_id, department_id)` map for IndustryOps scope checks."""
    ids = list({sid for sid in student_profile_ids if sid is not None})
    if not ids:
        return {}
    validated_tenant = _require_matching_tenant(tenant_id)
    return {
        sid: (cid, did)
        for sid, cid, did in StudentProfile.objects.for_tenant(validated_tenant)
        .filter(id__in=ids)
        .values_list("id", "campus_id", "department_id")
    }


def list_sponsorable_research_projects_queryset(
    *,
    tenant_id: uuid.UUID | str,
    scope: ScopeResolver | None,
    campus_id: uuid.UUID | str | None = None,
    department_id: uuid.UUID | str | None = None,
    allow_completed: bool = False,
    search: str | None = None,
    excluded_project_ids: Collection[uuid.UUID] | QuerySet[Any] | None = None,
    trusted_internal: bool = False,
) -> QuerySet[ResearchProject]:
    """Return M6-PO-10-C2-B sponsorable ResearchProject queryset inside org scope."""
    validated_tenant = _require_matching_tenant(tenant_id)
    _assert_non_owned_industryops_scope(
        scope=scope,
        action_label="listing sponsorable research projects",
        trusted_internal=trusted_internal,
    )
    allowed_statuses = (
        SPONSORABLE_BACKFILL_RESEARCH_PROJECT_STATUSES
        if allow_completed
        else SPONSORABLE_ACTIVE_RESEARCH_PROJECT_STATUSES
    )
    qs: QuerySet[ResearchProject] = (
        ResearchProject.objects.for_tenant(validated_tenant)
        .filter(status__in=allowed_statuses)
        .only(
            "id",
            "tenant_id",
            "campus_id",
            "department_id",
            "project_code",
            "title",
            "project_type",
            "status",
            "start_date",
            "expected_end_date",
        )
    )
    if not trusted_internal and scope is not None:
        if scope.scope_level == ScopeLevel.CAMPUS:
            if not scope.campus_ids:
                return qs.none()
            qs = qs.filter(campus_id__in=scope.campus_ids)
        elif scope.scope_level == ScopeLevel.DEPARTMENT:
            if not scope.department_ids:
                return qs.none()
            qs = qs.filter(department_id__in=scope.department_ids)
            if scope.campus_ids:
                qs = qs.filter(campus_id__in=scope.campus_ids)

    if campus_id is not None:
        qs = qs.filter(campus_id=coerce_uuid(campus_id))
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    if excluded_project_ids is not None:
        if isinstance(excluded_project_ids, QuerySet):
            qs = qs.exclude(id__in=Subquery(excluded_project_ids))
        else:
            ids = [coerce_uuid(pid) for pid in excluded_project_ids if pid is not None]
            if ids:
                qs = qs.exclude(id__in=ids)

    clean_search = (search or "").strip()
    if clean_search:
        qs = qs.filter(
            Q(project_code__icontains=clean_search) | Q(title__icontains=clean_search)
        )
    return qs.order_by("project_code", "id")


def require_sponsorable_research_project(
    *,
    tenant_id: uuid.UUID | str,
    project_id: uuid.UUID | str,
    scope: ScopeResolver | None,
    allow_completed: bool = False,
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> ResearchProjectSummary:
    """Resolve/lock one existing ResearchProject for M6.6 sponsorship linking."""
    validated_tenant = _require_matching_tenant(tenant_id)
    _assert_non_owned_industryops_scope(
        scope=scope,
        action_label="linking a sponsored project to a research project",
        trusted_internal=trusted_internal,
    )
    validated_project = coerce_uuid(project_id)
    qs = ResearchProject.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    project = (
        qs.filter(id=validated_project)
        .only(
            "id",
            "tenant_id",
            "campus_id",
            "department_id",
            "project_code",
            "title",
            "project_type",
            "status",
        )
        .first()
    )
    if project is None:
        raise ResourceNotFoundDomainError("Referenced research project was not found.")

    if not trusted_internal:
        assert scope is not None
        if not scope.allows_location(
            campus_id=project.campus_id,
            department_id=project.department_id,
        ):
            raise PermissionDeniedDomainError(
                "Referenced research project lies outside your institutional scope."
            )

    allowed_statuses = (
        SPONSORABLE_BACKFILL_RESEARCH_PROJECT_STATUSES
        if allow_completed
        else SPONSORABLE_ACTIVE_RESEARCH_PROJECT_STATUSES
    )
    if project.status not in allowed_statuses:
        raise InvalidStateTransitionError(
            f"Research project '{project.project_code}' is in status "
            f"'{project.status}' and cannot be linked to this sponsored project."
        )
    return _to_summary(project)


def find_research_project_ids_matching_search(
    *,
    tenant_id: uuid.UUID | str,
    search: str,
) -> tuple[uuid.UUID, ...]:
    """Return tenant ResearchProject IDs whose code or title matches search text."""
    validated_tenant = _require_matching_tenant(tenant_id)
    clean_search = (search or "").strip()
    if not clean_search:
        return ()
    return tuple(
        ResearchProject.objects.for_tenant(validated_tenant)
        .filter(
            Q(project_code__icontains=clean_search) | Q(title__icontains=clean_search)
        )
        .values_list("id", flat=True)
    )


@dataclass(frozen=True, slots=True)
class PublicationSummary:
    """Immutable read-only non-PII Publication projection for Stage 2B outcomes."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    campus_id: uuid.UUID
    department_id: uuid.UUID
    research_project_id: uuid.UUID | None
    title: str
    publication_type: str
    venue_name: str
    doi: str
    publication_year: int
    verification_status: str


@dataclass(frozen=True, slots=True)
class PatentSummary:
    """Immutable read-only non-PII Patent projection for Stage 2B outcomes."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    campus_id: uuid.UUID
    department_id: uuid.UUID
    research_project_id: uuid.UUID | None
    title: str
    application_number: str
    patent_number: str
    jurisdiction: str
    status: str
    verification_status: str


def _to_publication_summary(pub: Publication) -> PublicationSummary:
    return PublicationSummary(
        id=pub.id,
        tenant_id=pub.tenant_id,
        campus_id=pub.campus_id,
        department_id=pub.department_id,
        research_project_id=pub.research_project_id,
        title=pub.title,
        publication_type=pub.publication_type,
        venue_name=pub.venue_name,
        doi=pub.doi,
        publication_year=pub.publication_year,
        verification_status=pub.verification_status,
    )


def _to_patent_summary(pat: Patent) -> PatentSummary:
    return PatentSummary(
        id=pat.id,
        tenant_id=pat.tenant_id,
        campus_id=pat.campus_id,
        department_id=pat.department_id,
        research_project_id=pat.research_project_id,
        title=pat.title,
        application_number=pat.application_number,
        patent_number=pat.patent_number,
        jurisdiction=pat.jurisdiction,
        status=pat.status,
        verification_status=pat.verification_status,
    )


def get_publication_summaries_by_ids(
    *,
    tenant_id: uuid.UUID | str,
    publication_ids: Collection[uuid.UUID],
) -> dict[uuid.UUID, PublicationSummary]:
    """Return read-only Publication summaries indexed by ID inside active tenant."""
    ids = list({pid for pid in publication_ids if pid is not None})
    if not ids:
        return {}
    validated_tenant = _require_matching_tenant(tenant_id)
    rows = (
        Publication.objects.for_tenant(validated_tenant)
        .filter(id__in=ids)
        .only(
            "id",
            "tenant_id",
            "campus_id",
            "department_id",
            "research_project_id",
            "title",
            "publication_type",
            "venue_name",
            "doi",
            "publication_year",
            "verification_status",
        )
    )
    return {row.id: _to_publication_summary(row) for row in rows}


def get_patent_summaries_by_ids(
    *,
    tenant_id: uuid.UUID | str,
    patent_ids: Collection[uuid.UUID],
) -> dict[uuid.UUID, PatentSummary]:
    """Return read-only Patent summaries indexed by ID inside active tenant."""
    ids = list({pid for pid in patent_ids if pid is not None})
    if not ids:
        return {}
    validated_tenant = _require_matching_tenant(tenant_id)
    rows = (
        Patent.objects.for_tenant(validated_tenant)
        .filter(id__in=ids)
        .only(
            "id",
            "tenant_id",
            "campus_id",
            "department_id",
            "research_project_id",
            "title",
            "application_number",
            "patent_number",
            "jurisdiction",
            "status",
            "verification_status",
        )
    )
    return {row.id: _to_patent_summary(row) for row in rows}


def find_publication_ids_matching_search(
    *,
    tenant_id: uuid.UUID | str,
    search: str,
) -> tuple[uuid.UUID, ...]:
    """Return tenant Publication IDs matching title, venue, or DOI search text."""
    validated_tenant = _require_matching_tenant(tenant_id)
    clean_search = (search or "").strip()
    if not clean_search:
        return ()
    return tuple(
        Publication.objects.for_tenant(validated_tenant)
        .filter(
            Q(title__icontains=clean_search)
            | Q(venue_name__icontains=clean_search)
            | Q(doi__icontains=clean_search)
        )
        .values_list("id", flat=True)
    )


def find_patent_ids_matching_search(
    *,
    tenant_id: uuid.UUID | str,
    search: str,
) -> tuple[uuid.UUID, ...]:
    """Return tenant Patent IDs matching title, application/patent no, or country."""
    validated_tenant = _require_matching_tenant(tenant_id)
    clean_search = (search or "").strip()
    if not clean_search:
        return ()
    return tuple(
        Patent.objects.for_tenant(validated_tenant)
        .filter(
            Q(title__icontains=clean_search)
            | Q(application_number__icontains=clean_search)
            | Q(patent_number__icontains=clean_search)
            | Q(jurisdiction__icontains=clean_search)
        )
        .values_list("id", flat=True)
    )


def require_linkable_research_project_for_outcome(
    *,
    tenant_id: uuid.UUID | str,
    project_id: uuid.UUID | str,
    scope: ScopeResolver | None,
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> ResearchProjectSummary:
    """Resolve non-CANCELLED/non-REJECTED ResearchProject for CollaborationOutcome."""
    validated_tenant = _require_matching_tenant(tenant_id)
    _assert_non_owned_industryops_scope(
        scope=scope,
        action_label="linking a collaboration outcome to a research project",
        trusted_internal=trusted_internal,
    )
    validated_project = coerce_uuid(project_id)
    qs = ResearchProject.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    project = (
        qs.filter(id=validated_project)
        .only(
            "id",
            "tenant_id",
            "campus_id",
            "department_id",
            "project_code",
            "title",
            "project_type",
            "status",
        )
        .first()
    )
    if project is None:
        raise ResourceNotFoundDomainError("Referenced research project was not found.")
    if not trusted_internal:
        assert scope is not None
        if not scope.allows_location(
            campus_id=project.campus_id,
            department_id=project.department_id,
        ):
            raise PermissionDeniedDomainError(
                "Referenced research project lies outside your institutional scope."
            )
    if project.status in OUTCOME_EXCLUDED_RESEARCH_PROJECT_STATUSES:
        raise ValidationDomainError(
            f"Research project '{project.project_code}' is '{project.status}' and "
            "cannot be linked to a collaboration outcome.",
            field_errors={
                "research_project_id": [
                    {
                        "code": "INVALID_PROJECT_STATUS",
                        "message": (
                            "CANCELLED and REJECTED research projects cannot be linked "
                            "to collaboration outcomes."
                        ),
                    }
                ]
            },
        )
    return _to_summary(project)


def require_verified_publication_for_outcome(
    *,
    tenant_id: uuid.UUID | str,
    publication_id: uuid.UUID | str,
    scope: ScopeResolver | None,
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> PublicationSummary:
    """Resolve a VERIFIED Publication in tenant & caller scope (M6-PO-10-E2-A)."""
    validated_tenant = _require_matching_tenant(tenant_id)
    _assert_non_owned_industryops_scope(
        scope=scope,
        action_label="linking a collaboration outcome to a publication",
        trusted_internal=trusted_internal,
    )
    validated_pub = coerce_uuid(publication_id)
    qs = Publication.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    pub = (
        qs.filter(id=validated_pub)
        .only(
            "id",
            "tenant_id",
            "campus_id",
            "department_id",
            "research_project_id",
            "title",
            "publication_type",
            "venue_name",
            "doi",
            "publication_year",
            "verification_status",
        )
        .first()
    )
    if pub is None:
        raise ResourceNotFoundDomainError("Referenced publication was not found.")
    if not trusted_internal:
        assert scope is not None
        if not scope.allows_location(
            campus_id=pub.campus_id,
            department_id=pub.department_id,
        ):
            raise PermissionDeniedDomainError(
                "Referenced publication lies outside your institutional scope."
            )
    if pub.verification_status != VerificationStatus.VERIFIED:
        raise ValidationDomainError(
            "Only VERIFIED publications can be linked to collaboration outcomes "
            "(M6-PO-10-E2-A).",
            field_errors={
                "publication_id": [
                    {
                        "code": "UNVERIFIED_PUBLICATION",
                        "message": (
                            f"Publication must be VERIFIED (current status: "
                            f"{pub.verification_status})."
                        ),
                    }
                ]
            },
        )
    return _to_publication_summary(pub)


def require_verified_patent_for_outcome(
    *,
    tenant_id: uuid.UUID | str,
    patent_id: uuid.UUID | str,
    scope: ScopeResolver | None,
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> PatentSummary:
    """Resolve a VERIFIED Patent in tenant & caller scope (M6-PO-10-E2-A)."""
    validated_tenant = _require_matching_tenant(tenant_id)
    _assert_non_owned_industryops_scope(
        scope=scope,
        action_label="linking a collaboration outcome to a patent",
        trusted_internal=trusted_internal,
    )
    validated_pat = coerce_uuid(patent_id)
    qs = Patent.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    pat = (
        qs.filter(id=validated_pat)
        .only(
            "id",
            "tenant_id",
            "campus_id",
            "department_id",
            "research_project_id",
            "title",
            "application_number",
            "patent_number",
            "jurisdiction",
            "status",
            "verification_status",
        )
        .first()
    )
    if pat is None:
        raise ResourceNotFoundDomainError("Referenced patent was not found.")
    if not trusted_internal:
        assert scope is not None
        if not scope.allows_location(
            campus_id=pat.campus_id,
            department_id=pat.department_id,
        ):
            raise PermissionDeniedDomainError(
                "Referenced patent lies outside your institutional scope."
            )
    if pat.verification_status != VerificationStatus.VERIFIED:
        raise ValidationDomainError(
            "Only VERIFIED patents can be linked to collaboration outcomes "
            "(M6-PO-10-E2-A).",
            field_errors={
                "patent_id": [
                    {
                        "code": "UNVERIFIED_PATENT",
                        "message": (
                            f"Patent must be VERIFIED (current status: "
                            f"{pat.verification_status})."
                        ),
                    }
                ]
            },
        )
    return _to_patent_summary(pat)


@dataclass(frozen=True, slots=True)
class ResearchProjectStakeholderIds:
    """Verified active tenant PI & guide membership IDs for one ResearchProject."""

    research_project_id: uuid.UUID
    principal_investigator_id: uuid.UUID | None
    guide_membership_ids: tuple[uuid.UUID, ...]


def get_research_project_stakeholder_membership_ids(
    *,
    tenant_id: uuid.UUID | str,
    project_ids: Iterable[uuid.UUID | str],
) -> dict[uuid.UUID, ResearchProjectStakeholderIds]:
    """Return active tenant PI & guide membership IDs per ResearchProject.

    Fails closed per project and stakeholder: missing projects, inactive/suspended
    memberships, inactive users, and cross-tenant rows are excluded without raising.
    """
    validated_tenant = _require_matching_tenant(tenant_id)
    unique_project_ids: list[uuid.UUID] = []
    seen_proj: set[uuid.UUID] = set()
    for raw_id in project_ids:
        if not raw_id:
            continue
        try:
            pid = coerce_uuid(raw_id)
        except (ValidationDomainError, ValueError, TypeError):
            # Fail closed per project ID when caller passes a malformed UUID.
            continue
        if pid not in seen_proj:
            seen_proj.add(pid)
            unique_project_ids.append(pid)

    if not unique_project_ids:
        return {}

    projects = list(
        ResearchProject.objects.for_tenant(validated_tenant)
        .filter(id__in=unique_project_ids)
        .only("id", "principal_investigator_id")
    )
    if not projects:
        return {}

    found_project_ids = [p.id for p in projects]
    guides = list(
        ProjectGuide.objects.for_tenant(validated_tenant)
        .filter(research_project_id__in=found_project_ids, is_active=True)
        .order_by("guide_role", "assigned_at", "id")
        .only("research_project_id", "guide_membership_id")
    )

    candidate_membership_ids: set[uuid.UUID] = set()
    guides_by_project: dict[uuid.UUID, list[uuid.UUID]] = {}
    for proj in projects:
        if proj.principal_investigator_id is not None:
            candidate_membership_ids.add(proj.principal_investigator_id)
    for guide in guides:
        candidate_membership_ids.add(guide.guide_membership_id)
        guides_by_project.setdefault(guide.research_project_id, []).append(
            guide.guide_membership_id
        )

    active_membership_ids: set[uuid.UUID] = set()
    if candidate_membership_ids:
        active_membership_ids = set(
            Membership.objects.filter(
                tenant_id=validated_tenant,
                id__in=candidate_membership_ids,
                status=MembershipStatus.ACTIVE,
                user__status=UserStatus.ACTIVE,
            ).values_list("id", flat=True)
        )

    result: dict[uuid.UUID, ResearchProjectStakeholderIds] = {}
    for proj in projects:
        pi_id = (
            proj.principal_investigator_id
            if proj.principal_investigator_id in active_membership_ids
            else None
        )
        dedup_guides: list[uuid.UUID] = []
        seen_guides: set[uuid.UUID] = set()
        for gid in guides_by_project.get(proj.id, []):
            if gid in active_membership_ids and gid not in seen_guides:
                seen_guides.add(gid)
                dedup_guides.append(gid)
        result[proj.id] = ResearchProjectStakeholderIds(
            research_project_id=proj.id,
            principal_investigator_id=pi_id,
            guide_membership_ids=tuple(dedup_guides),
        )
    return result
