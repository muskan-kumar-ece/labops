"""Research project creation, metadata updates, lifecycle & history contracts."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final, cast

from django.db import IntegrityError, transaction
from django.db.models import Count, Q, QuerySet, Subquery
from django.utils import timezone

from apps.audit.services import AuditService
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import coerce_uuid
from apps.organizations.models import Department, Membership, ScopeLevel
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import (
    ALLOWED_PROJECT_STATUS_TRANSITIONS,
    REVIEW_REQUIRED_PROJECT_TARGET_STATUSES,
    GuideRole,
    IncubationStage,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.researchops.models import (
    InnovationProject,
    ProjectDocument,
    ProjectGuide,
    ProjectStatusHistory,
    ResearchFunding,
    ResearchMilestone,
    ResearchProject,
    ResearchProjectMember,
)
from apps.researchops.quota_guards import (
    assert_research_project_quota,
    consumes_project_quota,
    resolve_project_entitlement_key,
)
from apps.researchops.selectors import ResearchProjectSummary
from apps.researchops.services.access import (
    assert_campus_department_scope,
    assert_expected_updated_at,
    assert_has_any_permission,
    filter_projects_by_scope,
    get_project_for_scope,
    normalize_pagination_window,
    require_active_department,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
    resolve_project_notification_recipients,
)

PROJECT_VIEW_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.projects.view",)
PROJECT_CREATE_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.projects.create",)
SPONSORSHIP_INLINE_PROJECT_PERMISSIONS: Final[tuple[str, ...]] = (
    "industryops.sponsored_projects.manage",
)
SPONSORSHIP_INLINE_PROJECT_ALLOWED_STATUSES: Final[frozenset[str]] = frozenset(
    {
        ResearchProjectStatus.DRAFT,
        ResearchProjectStatus.PROPOSED,
    }
)
PROJECT_WRITE_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.projects.update",
    "researchops.projects.approve",
)
PROJECT_APPROVE_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.projects.approve",)
PROJECT_INITIAL_ALLOWED_STATUSES: Final[frozenset[str]] = frozenset(
    {
        ResearchProjectStatus.DRAFT,
        ResearchProjectStatus.PROPOSED,
        ResearchProjectStatus.IN_PROGRESS,
    }
)
_PROJECT_READONLY_TERMINAL_STATUSES: Final[frozenset[str]] = frozenset(
    {
        ResearchProjectStatus.CANCELLED,
        ResearchProjectStatus.REJECTED,
    }
)
_UNSET: Final[Any] = object()
PROJECT_UNSET: Final[Any] = _UNSET

__all__ = [
    "PROJECT_APPROVE_PERMISSIONS",
    "PROJECT_CREATE_PERMISSIONS",
    "PROJECT_INITIAL_ALLOWED_STATUSES",
    "PROJECT_UNSET",
    "PROJECT_VIEW_PERMISSIONS",
    "PROJECT_WRITE_PERMISSIONS",
    "SPONSORSHIP_INLINE_PROJECT_ALLOWED_STATUSES",
    "SPONSORSHIP_INLINE_PROJECT_PERMISSIONS",
    "InnovationProjectInput",
    "ProjectStatusHistoryEntry",
    "ProjectStatusTransitionResult",
    "ResearchProjectCreationResult",
    "ResearchProjectDetail",
    "ResearchProjectEnriched",
    "append_initial_project_history",
    "create_project_for_sponsorship",
    "create_research_project",
    "enrich_research_projects",
    "get_research_project",
    "get_research_project_detail",
    "list_project_status_history",
    "list_research_projects",
    "list_research_projects_queryset",
    "patch_research_project_with_transition",
    "preflight_research_project_create",
    "transition_research_project_status",
    "update_research_project",
]


@dataclass(frozen=True, slots=True)
class ProjectStatusHistoryEntry:
    """Status history entry paired with actor display name."""

    id: uuid.UUID
    from_status: str | None
    to_status: str
    changed_by_membership_id: uuid.UUID
    changed_by_name: str
    remarks: str
    changed_at: datetime


@dataclass(frozen=True, slots=True)
class ResearchProjectEnriched:
    """ResearchProject paired with owner/guide names and summary counts."""

    project: ResearchProject
    principal_investigator_name: str | None
    created_by_name: str
    primary_guide_name: str | None
    active_members_count: int
    active_guides_count: int
    milestones_count: int
    funding_grants_count: int
    documents_count: int


@dataclass(frozen=True, slots=True)
class ResearchProjectDetail:
    """Unified ResearchProject detail combining enriched data, ext & history."""

    summary: ResearchProjectEnriched
    innovation_profile: InnovationProject | None
    status_history: tuple[ProjectStatusHistoryEntry, ...]


@dataclass(frozen=True, slots=True)
class InnovationProjectInput:
    """Validated 1:1 extension fields for INNOVATION projects (DD §5.13)."""

    problem_statement: str = ""
    trl_level: int = 1
    incubation_stage: str = IncubationStage.IDEATION
    target_sector: str = ""


@dataclass(frozen=True, slots=True)
class ResearchProjectCreationResult:
    """Atomic output pairing new ResearchProject, optional Innovation ext & history."""

    project: ResearchProject
    innovation_profile: InnovationProject | None
    history_entry: ProjectStatusHistory


@dataclass(frozen=True, slots=True)
class ProjectStatusTransitionResult:
    """Atomic output pairing the updated project with its immutable history entry."""

    project: ResearchProject
    history_entry: ProjectStatusHistory


def _validate_innovation_input(
    innovation: InnovationProjectInput | None,
) -> InnovationProjectInput:
    payload = innovation if innovation is not None else InnovationProjectInput()
    if (
        isinstance(payload.trl_level, bool)
        or not isinstance(payload.trl_level, int)
        or not 1 <= payload.trl_level <= 9
    ):
        raise ValidationDomainError(
            "Innovation trl_level must be an integer between 1 and 9."
        )
    if payload.incubation_stage not in IncubationStage.values:
        raise ValidationDomainError(
            f"Unsupported innovation incubation_stage '{payload.incubation_stage}'."
        )
    if not isinstance(payload.problem_statement, str):
        raise ValidationDomainError("Innovation problem_statement must be a string.")
    if not isinstance(payload.target_sector, str):
        raise ValidationDomainError("Innovation target_sector must be a string.")
    clean_sector = payload.target_sector.strip()
    if len(clean_sector) > 100:
        raise ValidationDomainError(
            "Innovation target_sector must not exceed 100 characters."
        )
    return InnovationProjectInput(
        problem_statement=payload.problem_statement.strip(),
        trl_level=payload.trl_level,
        incubation_stage=payload.incubation_stage,
        target_sector=clean_sector,
    )


def _validate_project_dates(
    *,
    start_date: date | None,
    expected_end_date: date | None,
) -> None:
    if (
        start_date is not None
        and expected_end_date is not None
        and expected_end_date < start_date
    ):
        raise ValidationDomainError(
            "expected_end_date cannot be earlier than start_date."
        )


def _validate_project_code(raw_code: object) -> str:
    if not isinstance(raw_code, str):
        raise ValidationDomainError("project_code must be a string.")
    cleaned = raw_code.strip()
    if not cleaned or len(cleaned) > 48:
        raise ValidationDomainError("project_code must be 1-48 characters.")
    return cleaned


def _validate_project_title(raw_title: object) -> str:
    if not isinstance(raw_title, str):
        raise ValidationDomainError("title must be a string.")
    cleaned = raw_title.strip()
    if not cleaned or len(cleaned) > 255:
        raise ValidationDomainError("title must be 1-255 characters.")
    return cleaned


def _has_project_approve_permission(
    caller_permissions: AbstractSet[str] | None,
    *,
    trusted_internal: bool = False,
) -> bool:
    if trusted_internal:
        return True
    return caller_permissions is not None and any(
        perm in caller_permissions for perm in PROJECT_APPROVE_PERMISSIONS
    )


def _assert_project_metadata_edit_authorized(
    *,
    caller_permissions: AbstractSet[str] | None,
    scope: ScopeResolver | None,
    actor_membership_id: uuid.UUID,
    created_by_membership_id: uuid.UUID,
    pre_patch_principal_investigator_id: uuid.UUID | None,
    trusted_internal: bool,
    action_label: str = "Modifying research project metadata",
) -> None:
    """Block unauthorized peer edits and single-PATCH PI reassignment."""
    if _has_project_approve_permission(
        caller_permissions, trusted_internal=trusted_internal
    ):
        return
    caller_matches_actor = scope is None or scope.membership.id == actor_membership_id
    is_owner = actor_membership_id == created_by_membership_id or (
        pre_patch_principal_investigator_id is not None
        and actor_membership_id == pre_patch_principal_investigator_id
    )
    if caller_matches_actor and is_owner:
        return
    raise PermissionDeniedDomainError(
        f"{action_label} on a peer-owned research project requires project "
        "ownership or researchops.projects.approve permission."
    )


def _assert_direct_start_authorized(
    *,
    caller_permissions: AbstractSet[str] | None,
    scope: ScopeResolver | None,
    actor_membership_id: uuid.UUID,
    principal_investigator_id: uuid.UUID | None,
    trusted_internal: bool,
    detail: str,
) -> None:
    """Enforce PI/Admin restriction for initial IN_PROGRESS and DRAFT -> IN_PROGRESS."""
    if trusted_internal:
        return
    if caller_permissions and any(
        perm in caller_permissions for perm in PROJECT_APPROVE_PERMISSIONS
    ):
        return
    caller_matches_actor = scope is None or scope.membership.id == actor_membership_id
    if (
        caller_matches_actor
        and principal_investigator_id is not None
        and actor_membership_id == principal_investigator_id
    ):
        return
    raise PermissionDeniedDomainError(detail)


def append_initial_project_history(
    *,
    tenant_id: uuid.UUID,
    project: ResearchProject,
    actor_membership_id: uuid.UUID,
    remarks: str = "Initial project record",
) -> ProjectStatusHistory:
    """Record the initial append-only ProjectStatusHistory entry (from_status=None)."""
    validated_tenant = require_matching_tenant(tenant_id)
    return cast(
        ProjectStatusHistory,
        ProjectStatusHistory.objects.create(
            tenant_id=validated_tenant,
            research_project_id=project.id,
            from_status=None,
            to_status=project.status,
            changed_by_membership_id=actor_membership_id,
            remarks=(remarks or "").strip(),
        ),
    )


def _normalize_location_identifier(raw_id: Any) -> str | None:
    """Normalize UUID or string location ID without assuming UUID-only unit mocks."""
    if raw_id is None:
        return None
    try:
        return str(coerce_uuid(raw_id))
    except (ValidationDomainError, TypeError, ValueError):
        text = str(raw_id).strip()
        return text or None


def _extract_authorized_scope_ids(scope: Any, attr_name: str) -> frozenset[str] | None:
    """Extract non-empty normalized scope IDs fail-closed from a ScopeResolver."""
    raw_ids = getattr(scope, attr_name, None)
    if raw_ids is None or isinstance(raw_ids, (str, bytes)):
        return None
    try:
        items = list(raw_ids)
    except TypeError:
        return None
    normalized: set[str] = set()
    for item in items:
        if item is None:
            return None
        norm = _normalize_location_identifier(item)
        if norm is None:
            return None
        normalized.add(norm)
    return frozenset(normalized) if normalized else None


def _assert_owned_project_create_scope_precheck(
    *,
    scope: ScopeResolver,
    actor_membership_id: uuid.UUID,
    principal_investigator_id: uuid.UUID | None,
    department_id: Any,
    campus_id: Any,
) -> tuple[frozenset[str], frozenset[str], str, str | None]:
    """Fail closed on OWNED_ONLY ownership & placement before foreign DB probes."""
    scope_member_id = getattr(getattr(scope, "membership", None), "id", None)
    if (
        scope_member_id is None
        or actor_membership_id != scope_member_id
        or (
            principal_investigator_id is not None
            and principal_investigator_id != scope_member_id
        )
    ):
        raise PermissionDeniedDomainError(
            "OWNED_ONLY scope cannot create projects owned by another member."
        )
    authorized_campuses = _extract_authorized_scope_ids(scope, "campus_ids")
    authorized_depts = _extract_authorized_scope_ids(scope, "department_ids")
    if not authorized_campuses or not authorized_depts:
        raise PermissionDeniedDomainError(
            "Creating a research project requires an assigned campus and "
            "department scope."
        )
    req_dept_id = _normalize_location_identifier(department_id)
    if req_dept_id is None or req_dept_id not in authorized_depts:
        raise PermissionDeniedDomainError(
            "Creating a research project lies outside your assigned campus or "
            "department scope."
        )
    req_campus_id: str | None = None
    if campus_id is not None:
        req_campus_id = _normalize_location_identifier(campus_id)
        if req_campus_id is None or req_campus_id not in authorized_campuses:
            raise PermissionDeniedDomainError(
                "Creating a research project lies outside your assigned campus or "
                "department scope."
            )
    return authorized_campuses, authorized_depts, req_dept_id, req_campus_id


def _validate_research_project_create_access(
    *,
    validated_tenant: uuid.UUID,
    department_id: uuid.UUID,
    campus_id: uuid.UUID | None,
    project_type: str | None,
    principal_investigator_id: uuid.UUID | None,
    status: str,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_membership_id: uuid.UUID,
    trusted_internal: bool,
) -> tuple[Membership, uuid.UUID | None, Department]:
    """Enforce actor, PI, location, OWNED_ONLY placement, direct-start & GOV-004."""
    if scope is None and not trusted_internal:
        raise PermissionDeniedDomainError(
            "Institutional workspace scope is required for Creating a research project."
        )
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )
    pi_uuid = (
        coerce_uuid(principal_investigator_id)
        if principal_investigator_id is not None
        else None
    )
    is_owned_only = (
        not trusted_internal
        and scope is not None
        and getattr(scope, "scope_level", None) == ScopeLevel.OWNED_ONLY
    )
    owned_bounds: tuple[frozenset[str], frozenset[str], str, str | None] | None = None
    if is_owned_only and scope is not None:
        owned_bounds = _assert_owned_project_create_scope_precheck(
            scope=scope,
            actor_membership_id=actor.id,
            principal_investigator_id=pi_uuid,
            department_id=department_id,
            campus_id=campus_id,
        )

    if pi_uuid is not None:
        require_active_membership(
            tenant_id=validated_tenant,
            membership_id=pi_uuid,
            field_label="Principal investigator",
        )

    if is_owned_only and owned_bounds is not None:
        authorized_campuses, authorized_depts, req_dept_id, req_campus_id = owned_bounds
        try:
            dept = require_active_department(
                tenant_id=validated_tenant,
                department_id=department_id,
                campus_id=None,
            )
        except ResourceNotFoundDomainError as exc:
            raise PermissionDeniedDomainError(
                "Creating a research project lies outside your assigned campus or "
                "department scope."
            ) from exc
        resolved_dept_id = _normalize_location_identifier(getattr(dept, "id", None))
        resolved_campus_id = _normalize_location_identifier(
            getattr(dept, "campus_id", None)
        )
        if (
            resolved_dept_id is None
            or resolved_campus_id is None
            or resolved_dept_id != req_dept_id
            or resolved_dept_id not in authorized_depts
            or resolved_campus_id not in authorized_campuses
            or (req_campus_id is not None and resolved_campus_id != req_campus_id)
        ):
            raise PermissionDeniedDomainError(
                "Creating a research project lies outside your assigned campus or "
                "department scope."
            )
    else:
        dept = require_active_department(
            tenant_id=validated_tenant,
            department_id=department_id,
            campus_id=campus_id,
        )

    assert_campus_department_scope(
        scope=scope,
        campus_id=dept.campus_id,
        department_id=dept.id,
        owner_membership_id=actor.id,
        action_label="Creating a research project",
        trusted_internal=trusted_internal,
    )
    if status == ResearchProjectStatus.IN_PROGRESS:
        _assert_direct_start_authorized(
            caller_permissions=caller_permissions,
            scope=scope,
            actor_membership_id=actor.id,
            principal_investigator_id=pi_uuid,
            trusted_internal=trusted_internal,
            detail=(
                "Direct project start (IN_PROGRESS) requires "
                "researchops.projects.approve permission or active PI ownership."
            ),
        )
    if project_type == ResearchProjectType.INNOVATION and consumes_project_quota(
        status
    ):
        resolve_project_entitlement_key(ResearchProjectType.INNOVATION)
    return actor, pi_uuid, dept


def preflight_research_project_create(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID,
    campus_id: uuid.UUID | None = None,
    project_type: str | None = None,
    principal_investigator_id: uuid.UUID | None = None,
    status: str = ResearchProjectStatus.DRAFT,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_membership_id: uuid.UUID,
    trusted_internal: bool = False,
) -> None:
    """Run pre-idempotency auth, dept, scope, OWNED_ONLY & direct-start checks."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_CREATE_PERMISSIONS,
        detail=(
            "Creating research projects requires "
            "researchops.projects.create permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    _validate_research_project_create_access(
        validated_tenant=validated_tenant,
        department_id=department_id,
        campus_id=campus_id,
        project_type=project_type,
        principal_investigator_id=principal_investigator_id,
        status=status,
        scope=scope,
        caller_permissions=caller_permissions,
        actor_membership_id=actor_membership_id,
        trusted_internal=trusted_internal,
    )


def _create_research_project_core(
    *,
    validated_tenant: uuid.UUID,
    actor: Membership,
    pi_uuid: uuid.UUID | None,
    dept: Department,
    clean_code: str,
    clean_title: str,
    clean_description: str,
    project_type: str,
    status: str,
    start_date: date | None,
    expected_end_date: date | None,
    validated_innovation: InnovationProjectInput | None,
    clean_remarks: str,
    actor_user_id: uuid.UUID,
    ip_address: str | None,
    user_agent: str,
    request_id: str | None,
    emit_notification_recipients: bool,
) -> ResearchProjectCreationResult:
    """Persist ResearchProject + optional Innovation + history/audit/outbox."""
    with transaction.atomic():
        # Check/lock any existing row with the same code BEFORE acquiring the
        # quota advisory lock to match ResearchProject -> Quota lock order.
        if (
            ResearchProject.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(project_code__iexact=clean_code)
            .exists()
        ):
            raise DuplicateResourceError(
                f"Research project code '{clean_code}' already exists in this "
                "institution."
            )

        if consumes_project_quota(status):
            assert_research_project_quota(
                tenant_id=validated_tenant,
                project_type=project_type,
                target_status=status,
                requested_delta=1,
                lock_for_update=True,
            )

        project = ResearchProject(
            tenant_id=validated_tenant,
            campus_id=dept.campus_id,
            department_id=dept.id,
            project_code=clean_code,
            title=clean_title,
            description=clean_description,
            project_type=project_type,
            principal_investigator_id=pi_uuid,
            created_by_membership_id=actor.id,
            start_date=start_date,
            expected_end_date=expected_end_date,
            status=status,
        )
        project.clean_fields()
        project.clean()
        try:
            with transaction.atomic():
                project.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                f"Research project code '{clean_code}' already exists in this "
                "institution."
            ) from exc

        innovation_profile: InnovationProject | None = None
        if validated_innovation is not None:
            innovation_profile = InnovationProject(
                tenant_id=validated_tenant,
                research_project_id=project.id,
                problem_statement=validated_innovation.problem_statement,
                trl_level=validated_innovation.trl_level,
                incubation_stage=validated_innovation.incubation_stage,
                target_sector=validated_innovation.target_sector,
            )
            innovation_profile.clean_fields()
            innovation_profile.clean()
            innovation_profile.save()

        history_entry = append_initial_project_history(
            tenant_id=validated_tenant,
            project=project,
            actor_membership_id=actor.id,
            remarks=clean_remarks,
        )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.project_created",
            resource_type="research_project",
            resource_id=project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "project_code": project.project_code,
                "project_type": project.project_type,
                "status": project.status,
                "campus_id": str(project.campus_id),
                "department_id": str(project.department_id),
                "principal_investigator_id": (
                    str(project.principal_investigator_id)
                    if project.principal_investigator_id
                    else None
                ),
                "history_id": str(history_entry.id),
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

        recipients = (
            resolve_project_notification_recipients(
                tenant_id=validated_tenant,
                project=project,
                include_active_team=False,
                include_active_guides=False,
                extra_membership_ids=(actor.id,),
            )
            if (
                emit_notification_recipients
                and project.status != ResearchProjectStatus.DRAFT
            )
            else []
        )
        OutboxService.publish(
            event_type="researchops.project.created",
            aggregate_type="research_project",
            aggregate_id=project.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            data={
                "project_id": str(project.id),
                "project_code": project.project_code,
                "title": project.title,
                "project_type": project.project_type,
                "status": project.status,
                "history_id": str(history_entry.id),
                "recipient_membership_ids": [str(mid) for mid in recipients],
            },
            idempotency_key=f"prj_cr:{project.id}",
        )

        return ResearchProjectCreationResult(
            project=project,
            innovation_profile=innovation_profile,
            history_entry=history_entry,
        )


def create_research_project(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID,
    project_code: str,
    title: str,
    project_type: str,
    campus_id: uuid.UUID | None = None,
    description: str = "",
    principal_investigator_id: uuid.UUID | None = None,
    start_date: date | None = None,
    expected_end_date: date | None = None,
    status: str = ResearchProjectStatus.DRAFT,
    innovation: InnovationProjectInput | None = None,
    remarks: str = "",
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> ResearchProjectCreationResult:
    """Create a unified ResearchProject with GOV-004 quotas, history, audit & outbox."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_CREATE_PERMISSIONS,
        detail=(
            "Creating research projects requires "
            "researchops.projects.create permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)

    if project_type not in ResearchProjectType.values:
        raise ValidationDomainError(
            f"Unsupported research project_type '{project_type}'."
        )
    if status not in PROJECT_INITIAL_ALLOWED_STATUSES:
        raise ValidationDomainError(
            "Initial project status on creation must be "
            "DRAFT, PROPOSED, or IN_PROGRESS."
        )

    clean_code = _validate_project_code(project_code)
    clean_title = _validate_project_title(title)
    if not isinstance(description, str):
        raise ValidationDomainError("description must be a string.")
    clean_description = description.strip()
    _validate_project_dates(start_date=start_date, expected_end_date=expected_end_date)

    if (
        project_type == ResearchProjectType.FACULTY_RESEARCH
        and principal_investigator_id is None
    ):
        raise ValidationDomainError(
            "principal_investigator_id is required for FACULTY_RESEARCH projects."
        )

    validated_innovation: InnovationProjectInput | None = None
    if innovation is not None and project_type != ResearchProjectType.INNOVATION:
        raise ValidationDomainError(
            "Innovation details are permitted only for INNOVATION projects."
        )
    if project_type == ResearchProjectType.INNOVATION:
        validated_innovation = _validate_innovation_input(innovation)

    actor, pi_uuid, dept = _validate_research_project_create_access(
        validated_tenant=validated_tenant,
        department_id=department_id,
        campus_id=campus_id,
        project_type=project_type,
        principal_investigator_id=principal_investigator_id,
        status=status,
        scope=scope,
        caller_permissions=caller_permissions,
        actor_membership_id=actor_membership_id,
        trusted_internal=trusted_internal,
    )
    clean_remarks = (remarks or "").strip() or "Initial project record"

    return _create_research_project_core(
        validated_tenant=validated_tenant,
        actor=actor,
        pi_uuid=pi_uuid,
        dept=dept,
        clean_code=clean_code,
        clean_title=clean_title,
        clean_description=clean_description,
        project_type=project_type,
        status=status,
        start_date=start_date,
        expected_end_date=expected_end_date,
        validated_innovation=validated_innovation,
        clean_remarks=clean_remarks,
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        user_agent=user_agent,
        request_id=request_id,
        emit_notification_recipients=True,
    )


def create_project_for_sponsorship(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID,
    project_code: str,
    title: str,
    project_type: str,
    campus_id: uuid.UUID | None = None,
    description: str = "",
    principal_investigator_id: uuid.UUID | None = None,
    start_date: date | None = None,
    expected_end_date: date | None = None,
    initial_status: str = ResearchProjectStatus.DRAFT,
    innovation: InnovationProjectInput | None = None,
    remarks: str = "",
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
) -> ResearchProjectSummary:
    """Bounded ResearchOps creation adapter for M6-PO-10-A1 sponsorship workflows.

    Enforces `industryops.sponsored_projects.manage` (without granting general
    `researchops.projects.create`), denies `OWNED_ONLY`, restricts initial status to
    `DRAFT` or `PROPOSED`, enforces `(campus_id, department_id)` scope and `GOV-004`
    quotas (blocking non-DRAFT `INNOVATION`), with zero `trusted_internal` bypasses.
    """
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        SPONSORSHIP_INLINE_PROJECT_PERMISSIONS,
        detail=(
            "Creating a linked research project for sponsorship requires "
            "industryops.sponsored_projects.manage permission."
        ),
        trusted_internal=False,
    )
    if scope is None:
        raise PermissionDeniedDomainError(
            "Institutional workspace scope is required for creating a sponsored "
            "research project."
        )
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        raise PermissionDeniedDomainError(
            "OWNED_ONLY callers cannot create linked research projects via sponsorship."
        )
    require_writable_subscription(tenant_id=validated_tenant)

    if project_type not in ResearchProjectType.values:
        raise ValidationDomainError(
            f"Unsupported research project_type '{project_type}'."
        )
    if initial_status not in SPONSORSHIP_INLINE_PROJECT_ALLOWED_STATUSES:
        raise ValidationDomainError(
            "Linked research projects created via sponsorship must start in "
            "DRAFT or PROPOSED status."
        )
    if project_type == ResearchProjectType.INNOVATION and consumes_project_quota(
        initial_status
    ):
        # Enforce GOV-004 fail-closed before mutating anything (INNOVATION DRAFT only).
        resolve_project_entitlement_key(ResearchProjectType.INNOVATION)

    clean_code = _validate_project_code(project_code)
    clean_title = _validate_project_title(title)
    if not isinstance(description, str):
        raise ValidationDomainError("description must be a string.")
    clean_description = description.strip()
    _validate_project_dates(start_date=start_date, expected_end_date=expected_end_date)

    if (
        project_type == ResearchProjectType.FACULTY_RESEARCH
        and principal_investigator_id is None
    ):
        raise ValidationDomainError(
            "principal_investigator_id is required for FACULTY_RESEARCH projects."
        )

    validated_innovation: InnovationProjectInput | None = None
    if innovation is not None and project_type != ResearchProjectType.INNOVATION:
        raise ValidationDomainError(
            "Innovation details are permitted only for INNOVATION projects."
        )
    if project_type == ResearchProjectType.INNOVATION:
        validated_innovation = _validate_innovation_input(innovation)

    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )
    pi_uuid = (
        coerce_uuid(principal_investigator_id)
        if principal_investigator_id is not None
        else None
    )
    if pi_uuid is not None:
        require_active_membership(
            tenant_id=validated_tenant,
            membership_id=pi_uuid,
            field_label="Principal investigator",
        )

    dept = require_active_department(
        tenant_id=validated_tenant,
        department_id=department_id,
        campus_id=campus_id,
    )
    assert_campus_department_scope(
        scope=scope,
        campus_id=dept.campus_id,
        department_id=dept.id,
        owner_membership_id=actor.id,
        action_label="Creating a research project for sponsorship",
        trusted_internal=False,
    )
    if (
        scope.scope_level == ScopeLevel.DEPARTMENT
        and scope.campus_ids
        and str(dept.campus_id) not in scope.campus_ids
    ):
        raise PermissionDeniedDomainError(
            "Creating a research project for sponsorship lies outside your "
            "assigned campus scope."
        )

    clean_remarks = (remarks or "").strip() or (
        "Initial project record created via IndustryOps sponsorship"
    )
    creation = _create_research_project_core(
        validated_tenant=validated_tenant,
        actor=actor,
        pi_uuid=pi_uuid,
        dept=dept,
        clean_code=clean_code,
        clean_title=clean_title,
        clean_description=clean_description,
        project_type=project_type,
        status=initial_status,
        start_date=start_date,
        expected_end_date=expected_end_date,
        validated_innovation=validated_innovation,
        clean_remarks=clean_remarks,
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        user_agent=user_agent,
        request_id=request_id,
        emit_notification_recipients=False,
    )
    created_project = creation.project
    return ResearchProjectSummary(
        id=created_project.id,
        tenant_id=created_project.tenant_id,
        campus_id=created_project.campus_id,
        department_id=created_project.department_id,
        project_code=created_project.project_code,
        title=created_project.title,
        project_type=created_project.project_type,
        status=created_project.status,
    )


def _apply_project_metadata_changes(
    *,
    validated_tenant: uuid.UUID,
    project: ResearchProject,
    actor_membership_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    trusted_internal: bool,
    title: str | Any = _UNSET,
    description: str | Any = _UNSET,
    principal_investigator_id: uuid.UUID | None | Any = _UNSET,
    start_date: date | None | Any = _UNSET,
    expected_end_date: date | None | Any = _UNSET,
    outcome_summary: str | Any = _UNSET,
    allow_outcome_summary_update: bool = True,
) -> tuple[list[str], dict[str, Any]]:
    """Validate and apply metadata mutations respecting Gate #4 ownership/locks."""
    structural_supplied = any(
        val is not _UNSET
        for val in (
            title,
            description,
            principal_investigator_id,
            start_date,
            expected_end_date,
        )
    )
    has_any_metadata = structural_supplied or (
        allow_outcome_summary_update and outcome_summary is not _UNSET
    )
    if not has_any_metadata:
        return [], {}

    _assert_project_metadata_edit_authorized(
        caller_permissions=caller_permissions,
        scope=scope,
        actor_membership_id=actor_membership_id,
        created_by_membership_id=project.created_by_membership_id,
        pre_patch_principal_investigator_id=project.principal_investigator_id,
        trusted_internal=trusted_internal,
    )

    if project.status in _PROJECT_READONLY_TERMINAL_STATUSES:
        raise InvalidStateTransitionError(
            f"Cannot modify project metadata when status is '{project.status}'."
        )
    if project.status == ResearchProjectStatus.COMPLETED and structural_supplied:
        raise InvalidStateTransitionError(
            "Structural fields cannot be modified on a COMPLETED research project; "
            "only outcome_summary updates are permitted."
        )

    changes: dict[str, Any] = {}
    update_fields: list[str] = []

    if title is not _UNSET:
        clean_title = _validate_project_title(title)
        if clean_title != project.title:
            changes["title"] = {"from": project.title, "to": clean_title}
            project.title = clean_title
            update_fields.append("title")

    if description is not _UNSET:
        if not isinstance(description, str):
            raise ValidationDomainError("description must be a string.")
        clean_desc = description.strip()
        if clean_desc != project.description:
            changes["description"] = {
                "from": project.description,
                "to": clean_desc,
            }
            project.description = clean_desc
            update_fields.append("description")

    if allow_outcome_summary_update and outcome_summary is not _UNSET:
        if not isinstance(outcome_summary, str):
            raise ValidationDomainError("outcome_summary must be a string.")
        clean_outcome = outcome_summary.strip()
        if clean_outcome != project.outcome_summary:
            changes["outcome_summary"] = {
                "from": project.outcome_summary,
                "to": clean_outcome,
            }
            project.outcome_summary = clean_outcome
            update_fields.append("outcome_summary")

    if principal_investigator_id is not _UNSET:
        new_pi = (
            coerce_uuid(principal_investigator_id)
            if principal_investigator_id is not None
            else None
        )
        if (
            project.project_type == ResearchProjectType.FACULTY_RESEARCH
            and new_pi is None
        ):
            raise ValidationDomainError(
                "principal_investigator_id is required for FACULTY_RESEARCH projects."
            )
        if new_pi is not None and new_pi != project.principal_investigator_id:
            require_active_membership(
                tenant_id=validated_tenant,
                membership_id=new_pi,
                field_label="Principal investigator",
            )
        if new_pi != project.principal_investigator_id:
            changes["principal_investigator_id"] = {
                "from": (
                    str(project.principal_investigator_id)
                    if project.principal_investigator_id
                    else None
                ),
                "to": str(new_pi) if new_pi else None,
            }
            project.principal_investigator_id = new_pi
            update_fields.append("principal_investigator_id")

    next_start = project.start_date if start_date is _UNSET else start_date
    next_expected_end = (
        project.expected_end_date if expected_end_date is _UNSET else expected_end_date
    )
    _validate_project_dates(
        start_date=next_start,
        expected_end_date=next_expected_end,
    )
    if next_start != project.start_date:
        changes["start_date"] = {
            "from": project.start_date.isoformat() if project.start_date else None,
            "to": next_start.isoformat() if next_start else None,
        }
        project.start_date = next_start
        update_fields.append("start_date")
    if next_expected_end != project.expected_end_date:
        changes["expected_end_date"] = {
            "from": (
                project.expected_end_date.isoformat()
                if project.expected_end_date
                else None
            ),
            "to": next_expected_end.isoformat() if next_expected_end else None,
        }
        project.expected_end_date = next_expected_end
        update_fields.append("expected_end_date")

    return update_fields, changes


def update_research_project(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    title: str | Any = _UNSET,
    description: str | Any = _UNSET,
    principal_investigator_id: uuid.UUID | None | Any = _UNSET,
    start_date: date | None | Any = _UNSET,
    expected_end_date: date | None | Any = _UNSET,
    outcome_summary: str | Any = _UNSET,
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> ResearchProject:
    """Update editable project metadata cleanly without bypassing status lifecycle."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_WRITE_PERMISSIONS,
        detail=(
            "Updating research project details requires "
            "researchops.projects.update or researchops.projects.approve permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    with transaction.atomic():
        project = get_project_for_scope(
            tenant_id=validated_tenant,
            project_id=project_id,
            scope=scope,
            action_label="Updating this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        assert_expected_updated_at(
            actual=project.updated_at,
            expected=expected_updated_at,
            resource_label="Research project",
        )
        update_fields, changes = _apply_project_metadata_changes(
            validated_tenant=validated_tenant,
            project=project,
            actor_membership_id=actor.id,
            scope=scope,
            caller_permissions=caller_permissions,
            trusted_internal=trusted_internal,
            title=title,
            description=description,
            principal_investigator_id=principal_investigator_id,
            start_date=start_date,
            expected_end_date=expected_end_date,
            outcome_summary=outcome_summary,
            allow_outcome_summary_update=True,
        )

        if not update_fields:
            return project

        project.clean_fields()
        project.clean()
        project.save(update_fields=[*update_fields, "updated_at"])

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.project_updated",
            resource_type="research_project",
            resource_id=project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return project


def get_research_project(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    trusted_internal: bool = False,
) -> ResearchProject:
    """Retrieve a single scoped ResearchProject within active tenant context."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_VIEW_PERMISSIONS,
        detail=(
            "Viewing research projects requires researchops.projects.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    return get_project_for_scope(
        tenant_id=validated_tenant,
        project_id=coerce_uuid(project_id),
        scope=scope,
        action_label="Viewing this research project",
        trusted_internal=trusted_internal,
    )


def list_research_projects_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    project_type: str | None = None,
    status: str | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    guide_id: uuid.UUID | None = None,
    principal_investigator_id: uuid.UUID | None = None,
    search: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[ResearchProject]:
    """Return ordered scoped ResearchProject queryset for DRF pagination."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_VIEW_PERMISSIONS,
        detail=(
            "Listing research projects requires researchops.projects.view permission."
        ),
        trusted_internal=trusted_internal,
    )

    qs: QuerySet[ResearchProject] = filter_projects_by_scope(
        tenant_id=validated_tenant,
        queryset=ResearchProject.objects.for_tenant(validated_tenant),
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if project_type is not None:
        if project_type not in ResearchProjectType.values:
            raise ValidationDomainError(
                f"Unsupported research project_type '{project_type}'."
            )
        qs = qs.filter(project_type=project_type)
    if status is not None:
        if status not in ResearchProjectStatus.values:
            raise ValidationDomainError(f"Unsupported project status '{status}'.")
        qs = qs.filter(status=status)
    if campus_id is not None:
        qs = qs.filter(campus_id=coerce_uuid(campus_id))
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    if principal_investigator_id is not None:
        qs = qs.filter(principal_investigator_id=coerce_uuid(principal_investigator_id))
    if guide_id is not None:
        guided_project_ids = (
            ProjectGuide.objects.for_tenant(validated_tenant)
            .filter(guide_membership_id=coerce_uuid(guide_id), is_active=True)
            .values("research_project_id")
        )
        qs = qs.filter(id__in=Subquery(guided_project_ids))
    clean_search = (search or "").strip()
    if clean_search:
        qs = qs.filter(
            Q(project_code__icontains=clean_search) | Q(title__icontains=clean_search)
        )
    return qs.order_by("-created_at", "id")


def enrich_research_projects(
    *,
    tenant_id: uuid.UUID,
    rows: Sequence[ResearchProject],
) -> list[ResearchProjectEnriched]:
    """Batch-enrich ResearchProject rows with member names & counts in O(1) SQL."""
    validated_tenant = require_matching_tenant(tenant_id)
    if not rows:
        return []
    project_ids = [row.id for row in rows]

    guide_rows = list(
        ProjectGuide.objects.for_tenant(validated_tenant)
        .filter(research_project_id__in=project_ids, is_active=True)
        .only("research_project_id", "guide_membership_id", "guide_role")
    )
    primary_guide_mid_by_proj: dict[uuid.UUID, uuid.UUID] = {}
    active_guides_counts: dict[uuid.UUID, int] = {}
    for g in guide_rows:
        active_guides_counts[g.research_project_id] = (
            active_guides_counts.get(g.research_project_id, 0) + 1
        )
        if g.guide_role == GuideRole.PRIMARY_GUIDE:
            primary_guide_mid_by_proj[g.research_project_id] = g.guide_membership_id

    member_ids: set[uuid.UUID] = set()
    for row in rows:
        member_ids.add(row.created_by_membership_id)
        if row.principal_investigator_id is not None:
            member_ids.add(row.principal_investigator_id)
    member_ids.update(primary_guide_mid_by_proj.values())

    member_names: dict[uuid.UUID, str] = {}
    if member_ids:
        for member in (
            Membership.objects.select_related("user")
            .filter(tenant_id=validated_tenant, id__in=member_ids)
            .only("id", "user__full_name")
        ):
            member_names[member.id] = str(
                getattr(getattr(member, "user", None), "full_name", "") or ""
            )

    active_members_counts = {
        item["research_project_id"]: int(item["total"])
        for item in ResearchProjectMember.objects.for_tenant(validated_tenant)
        .filter(research_project_id__in=project_ids, is_active=True)
        .values("research_project_id")
        .annotate(total=Count("id"))
    }
    milestones_counts = {
        item["research_project_id"]: int(item["total"])
        for item in ResearchMilestone.objects.for_tenant(validated_tenant)
        .filter(research_project_id__in=project_ids)
        .values("research_project_id")
        .annotate(total=Count("id"))
    }
    funding_counts = {
        item["research_project_id"]: int(item["total"])
        for item in ResearchFunding.objects.for_tenant(validated_tenant)
        .filter(research_project_id__in=project_ids)
        .values("research_project_id")
        .annotate(total=Count("id"))
    }
    document_counts = {
        item["research_project_id"]: int(item["total"])
        for item in ProjectDocument.objects.for_tenant(validated_tenant)
        .filter(research_project_id__in=project_ids)
        .values("research_project_id")
        .annotate(total=Count("id"))
    }

    enriched: list[ResearchProjectEnriched] = []
    for row in rows:
        guide_mid = primary_guide_mid_by_proj.get(row.id)
        enriched.append(
            ResearchProjectEnriched(
                project=row,
                principal_investigator_name=(
                    member_names.get(row.principal_investigator_id)
                    if row.principal_investigator_id is not None
                    else None
                ),
                created_by_name=member_names.get(row.created_by_membership_id, ""),
                primary_guide_name=(
                    member_names.get(guide_mid) if guide_mid is not None else None
                ),
                active_members_count=active_members_counts.get(row.id, 0),
                active_guides_count=active_guides_counts.get(row.id, 0),
                milestones_count=milestones_counts.get(row.id, 0),
                funding_grants_count=funding_counts.get(row.id, 0),
                documents_count=document_counts.get(row.id, 0),
            )
        )
    return enriched


def get_research_project_detail(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    trusted_internal: bool = False,
) -> ResearchProjectDetail:
    """Retrieve a unified ResearchProject detail payload including ext & history."""
    validated_tenant = require_matching_tenant(tenant_id)
    project = get_research_project(
        tenant_id=validated_tenant,
        project_id=project_id,
        scope=scope,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
    )
    summary = enrich_research_projects(tenant_id=validated_tenant, rows=[project])[0]
    innovation_profile: InnovationProject | None = None
    if project.project_type == ResearchProjectType.INNOVATION:
        innovation_profile = (
            InnovationProject.objects.for_tenant(validated_tenant)
            .filter(research_project_id=project.id)
            .first()
        )
    history_rows = list(
        ProjectStatusHistory.objects.for_tenant(validated_tenant)
        .filter(research_project_id=project.id)
        .order_by("changed_at", "id")
    )
    history_mids = {entry.changed_by_membership_id for entry in history_rows}
    actor_names: dict[uuid.UUID, str] = {}
    if history_mids:
        for member in (
            Membership.objects.select_related("user")
            .filter(tenant_id=validated_tenant, id__in=history_mids)
            .only("id", "user__full_name")
        ):
            actor_names[member.id] = str(
                getattr(getattr(member, "user", None), "full_name", "") or ""
            )
    history_entries = tuple(
        ProjectStatusHistoryEntry(
            id=entry.id,
            from_status=entry.from_status,
            to_status=entry.to_status,
            changed_by_membership_id=entry.changed_by_membership_id,
            changed_by_name=actor_names.get(entry.changed_by_membership_id, ""),
            remarks=entry.remarks,
            changed_at=entry.changed_at,
        )
        for entry in history_rows
    )
    return ResearchProjectDetail(
        summary=summary,
        innovation_profile=innovation_profile,
        status_history=history_entries,
    )


def list_research_projects(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    project_type: str | None = None,
    status: str | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    guide_id: uuid.UUID | None = None,
    principal_investigator_id: uuid.UUID | None = None,
    search: str | None = None,
    limit: int = 25,
    offset: int = 0,
    trusted_internal: bool = False,
) -> list[ResearchProject]:
    """List scoped ResearchProject rows matching type/status/org/search filters."""
    safe_limit, safe_offset = normalize_pagination_window(limit=limit, offset=offset)
    qs = list_research_projects_queryset(
        tenant_id=tenant_id,
        scope=scope,
        caller_permissions=caller_permissions,
        project_type=project_type,
        status=status,
        campus_id=campus_id,
        department_id=department_id,
        guide_id=guide_id,
        principal_investigator_id=principal_investigator_id,
        search=search,
        trusted_internal=trusted_internal,
    )
    return list(qs[safe_offset : safe_offset + safe_limit])


def list_project_status_history(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    trusted_internal: bool = False,
) -> list[ProjectStatusHistory]:
    """Return ordered immutable status history for a scoped ResearchProject."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_VIEW_PERMISSIONS,
        detail=(
            "Viewing project status history requires "
            "researchops.projects.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    project = get_project_for_scope(
        tenant_id=validated_tenant,
        project_id=coerce_uuid(project_id),
        scope=scope,
        action_label="Viewing status history for this research project",
        trusted_internal=trusted_internal,
    )
    return list(
        ProjectStatusHistory.objects.for_tenant(validated_tenant)
        .filter(research_project_id=project.id)
        .order_by("changed_at", "id")
    )


def transition_research_project_status(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    to_status: str,
    remarks: str = "",
    outcome_summary: str | None = None,
    actual_end_date: date | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    expected_updated_at: datetime | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> ProjectStatusTransitionResult:
    """Validate and apply an institutional ResearchProject status transition."""
    validated_tenant = require_matching_tenant(tenant_id)
    if to_status not in ResearchProjectStatus.values:
        raise ValidationDomainError(f"Unsupported project status '{to_status}'.")

    if to_status in REVIEW_REQUIRED_PROJECT_TARGET_STATUSES:
        assert_has_any_permission(
            caller_permissions,
            PROJECT_APPROVE_PERMISSIONS,
            detail=(
                f"Transitioning a project to '{to_status}' requires "
                "researchops.projects.approve permission."
            ),
            trusted_internal=trusted_internal,
        )
    else:
        assert_has_any_permission(
            caller_permissions,
            PROJECT_WRITE_PERMISSIONS,
            detail=(
                "Updating project lifecycle status requires "
                "researchops.projects.update or researchops.projects.approve."
            ),
            trusted_internal=trusted_internal,
        )

    if actual_end_date is not None and to_status not in {
        ResearchProjectStatus.COMPLETED,
        ResearchProjectStatus.CANCELLED,
    }:
        raise ValidationDomainError(
            "actual_end_date may only be supplied on "
            "COMPLETED or CANCELLED transitions."
        )
    if outcome_summary is not None and not isinstance(outcome_summary, str):
        raise ValidationDomainError("outcome_summary must be a string.")

    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )
    clean_remarks = (remarks or "").strip()

    with transaction.atomic():
        project = get_project_for_scope(
            tenant_id=validated_tenant,
            project_id=project_id,
            scope=scope,
            action_label="Transitioning this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        from_status = project.status
        if (
            from_status == ResearchProjectStatus.DRAFT
            and to_status == ResearchProjectStatus.IN_PROGRESS
        ):
            _assert_direct_start_authorized(
                caller_permissions=caller_permissions,
                scope=scope,
                actor_membership_id=actor.id,
                principal_investigator_id=project.principal_investigator_id,
                trusted_internal=trusted_internal,
                detail=(
                    "Direct transition from DRAFT to IN_PROGRESS requires "
                    "researchops.projects.approve permission or active PI ownership."
                ),
            )
        elif to_status not in REVIEW_REQUIRED_PROJECT_TARGET_STATUSES and not (
            from_status == ResearchProjectStatus.APPROVED
            and to_status == ResearchProjectStatus.IN_PROGRESS
        ):
            _assert_project_metadata_edit_authorized(
                caller_permissions=caller_permissions,
                scope=scope,
                actor_membership_id=actor.id,
                created_by_membership_id=project.created_by_membership_id,
                pre_patch_principal_investigator_id=project.principal_investigator_id,
                trusted_internal=trusted_internal,
                action_label="Transitioning this research project",
            )
        assert_expected_updated_at(
            actual=project.updated_at,
            expected=expected_updated_at,
            resource_label="Research project",
        )

        allowed_targets = ALLOWED_PROJECT_STATUS_TRANSITIONS.get(
            from_status, frozenset()
        )
        if to_status not in allowed_targets:
            raise InvalidStateTransitionError(
                f"Cannot transition research project from '{from_status}' "
                f"to '{to_status}'."
            )

        if not consumes_project_quota(from_status) and consumes_project_quota(
            to_status
        ):
            assert_research_project_quota(
                tenant_id=validated_tenant,
                project_type=project.project_type,
                target_status=to_status,
                requested_delta=1,
                lock_for_update=True,
            )

        update_fields = ["status", "updated_at"]
        if actual_end_date is not None:
            if (
                to_status == ResearchProjectStatus.COMPLETED
                and project.start_date is not None
                and actual_end_date < project.start_date
            ):
                raise ValidationDomainError(
                    "actual_end_date cannot be earlier than start_date."
                )
            project.actual_end_date = actual_end_date
            update_fields.append("actual_end_date")
        elif (
            to_status
            in {ResearchProjectStatus.COMPLETED, ResearchProjectStatus.CANCELLED}
            and project.actual_end_date is None
        ):
            project.actual_end_date = timezone.localdate()
            update_fields.append("actual_end_date")

        if outcome_summary is not None:
            clean_outcome = outcome_summary.strip()
            if clean_outcome != project.outcome_summary:
                project.outcome_summary = clean_outcome
                update_fields.append("outcome_summary")

        project.status = to_status
        project.clean_fields()
        project.clean()
        project.save(update_fields=update_fields)

        history_entry = cast(
            ProjectStatusHistory,
            ProjectStatusHistory.objects.create(
                tenant_id=validated_tenant,
                research_project_id=project.id,
                from_status=from_status,
                to_status=to_status,
                changed_by_membership_id=actor.id,
                remarks=clean_remarks,
            ),
        )

        transition_changes: dict[str, Any] = {
            "history_id": str(history_entry.id),
            "project_code": project.project_code,
            "from_status": from_status,
            "to_status": to_status,
            "remarks": clean_remarks,
        }
        if "actual_end_date" in update_fields and project.actual_end_date is not None:
            transition_changes["actual_end_date"] = project.actual_end_date.isoformat()
        if "outcome_summary" in update_fields:
            transition_changes["outcome_summary"] = project.outcome_summary

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.project_status_changed",
            resource_type="research_project",
            resource_id=project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=transition_changes,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

        recipients = resolve_project_notification_recipients(
            tenant_id=validated_tenant,
            project=project,
        )
        OutboxService.publish(
            event_type="researchops.project.status_changed",
            aggregate_type="research_project",
            aggregate_id=project.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            data={
                "project_id": str(project.id),
                "project_code": project.project_code,
                "title": project.title,
                "from_status": from_status,
                "to_status": to_status,
                "history_id": str(history_entry.id),
                "recipient_membership_ids": [str(mid) for mid in recipients],
            },
            idempotency_key=f"prj_st:{history_entry.id}",
        )

        return ProjectStatusTransitionResult(
            project=project,
            history_entry=history_entry,
        )


def patch_research_project_with_transition(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    title: str | Any = _UNSET,
    description: str | Any = _UNSET,
    principal_investigator_id: uuid.UUID | None | Any = _UNSET,
    start_date: date | None | Any = _UNSET,
    expected_end_date: date | None | Any = _UNSET,
    outcome_summary: str | Any = _UNSET,
    to_status: str | Any = _UNSET,
    remarks: str = "",
    actual_end_date: date | None = None,
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> ResearchProject:
    """Atomically apply metadata updates and/or a status transition under one lock."""
    validated_tenant = require_matching_tenant(tenant_id)
    has_status_change = to_status is not _UNSET
    clean_remarks = (remarks or "").strip() if isinstance(remarks, str) else ""
    if not isinstance(remarks, str):
        raise ValidationDomainError("remarks must be a string.")

    if has_status_change:
        if to_status not in ResearchProjectStatus.values:
            raise ValidationDomainError(f"Unsupported project status '{to_status}'.")
        if to_status in REVIEW_REQUIRED_PROJECT_TARGET_STATUSES:
            assert_has_any_permission(
                caller_permissions,
                PROJECT_APPROVE_PERMISSIONS,
                detail=(
                    f"Transitioning a project to '{to_status}' requires "
                    "researchops.projects.approve permission."
                ),
                trusted_internal=trusted_internal,
            )
        else:
            assert_has_any_permission(
                caller_permissions,
                PROJECT_WRITE_PERMISSIONS,
                detail=(
                    "Updating project lifecycle status requires "
                    "researchops.projects.update or researchops.projects.approve."
                ),
                trusted_internal=trusted_internal,
            )
        if actual_end_date is not None and to_status not in {
            ResearchProjectStatus.COMPLETED,
            ResearchProjectStatus.CANCELLED,
        }:
            raise ValidationDomainError(
                "actual_end_date may only be supplied on "
                "COMPLETED or CANCELLED transitions."
            )
    else:
        assert_has_any_permission(
            caller_permissions,
            PROJECT_WRITE_PERMISSIONS,
            detail=(
                "Updating research project details requires "
                "researchops.projects.update or researchops.projects.approve "
                "permission."
            ),
            trusted_internal=trusted_internal,
        )
        if actual_end_date is not None or clean_remarks:
            raise ValidationDomainError(
                "actual_end_date and remarks may only be supplied when "
                "transitioning status."
            )

    if outcome_summary is not _UNSET and not isinstance(outcome_summary, str):
        raise ValidationDomainError("outcome_summary must be a string.")

    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    with transaction.atomic():
        project = get_project_for_scope(
            tenant_id=validated_tenant,
            project_id=project_id,
            scope=scope,
            action_label="Updating this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        assert_expected_updated_at(
            actual=project.updated_at,
            expected=expected_updated_at,
            resource_label="Research project",
        )
        from_status = project.status
        pre_patch_pi = project.principal_investigator_id
        pre_patch_creator = project.created_by_membership_id

        # Validate lifecycle auth & transition legality before mutating project.
        if has_status_change:
            assert to_status is not None
            if to_status == from_status:
                raise InvalidStateTransitionError(
                    f"Research project is already in '{from_status}' status."
                )
            if (
                from_status == ResearchProjectStatus.DRAFT
                and to_status == ResearchProjectStatus.IN_PROGRESS
            ):
                _assert_direct_start_authorized(
                    caller_permissions=caller_permissions,
                    scope=scope,
                    actor_membership_id=actor.id,
                    principal_investigator_id=pre_patch_pi,
                    trusted_internal=trusted_internal,
                    detail=(
                        "Direct transition from DRAFT to IN_PROGRESS requires "
                        "researchops.projects.approve or active PI ownership."
                    ),
                )
            elif to_status not in REVIEW_REQUIRED_PROJECT_TARGET_STATUSES and not (
                from_status == ResearchProjectStatus.APPROVED
                and to_status == ResearchProjectStatus.IN_PROGRESS
            ):
                _assert_project_metadata_edit_authorized(
                    caller_permissions=caller_permissions,
                    scope=scope,
                    actor_membership_id=actor.id,
                    created_by_membership_id=pre_patch_creator,
                    pre_patch_principal_investigator_id=pre_patch_pi,
                    trusted_internal=trusted_internal,
                    action_label="Transitioning this research project",
                )
            allowed_targets = ALLOWED_PROJECT_STATUS_TRANSITIONS.get(
                from_status, frozenset()
            )
            if to_status not in allowed_targets:
                raise InvalidStateTransitionError(
                    f"Cannot transition research project from '{from_status}' "
                    f"to '{to_status}'."
                )

        # Evaluate metadata edits vs pre-patch ownership & lock COMPLETED struct fields
        meta_update_fields, meta_changes = _apply_project_metadata_changes(
            validated_tenant=validated_tenant,
            project=project,
            actor_membership_id=actor.id,
            scope=scope,
            caller_permissions=caller_permissions,
            trusted_internal=trusted_internal,
            title=title,
            description=description,
            principal_investigator_id=principal_investigator_id,
            start_date=start_date,
            expected_end_date=expected_end_date,
            outcome_summary=outcome_summary,
            allow_outcome_summary_update=not has_status_change,
        )

        if not has_status_change:
            if not meta_update_fields:
                return project
            project.clean_fields()
            project.clean()
            project.save(update_fields=[*meta_update_fields, "updated_at"])
            AuditService.log_tenant_event(
                tenant_id=validated_tenant,
                action="researchops.project_updated",
                resource_type="research_project",
                resource_id=project.id,
                actor_user_id=actor_user_id,
                actor_membership_id=actor.id,
                changes=meta_changes,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )
            return project

        assert to_status is not None
        if not consumes_project_quota(from_status) and consumes_project_quota(
            to_status
        ):
            assert_research_project_quota(
                tenant_id=validated_tenant,
                project_type=project.project_type,
                target_status=to_status,
                requested_delta=1,
                lock_for_update=True,
            )

        update_fields = list(
            dict.fromkeys([*meta_update_fields, "status", "updated_at"])
        )
        if actual_end_date is not None:
            if (
                to_status == ResearchProjectStatus.COMPLETED
                and project.start_date is not None
                and actual_end_date < project.start_date
            ):
                raise ValidationDomainError(
                    "actual_end_date cannot be earlier than start_date."
                )
            project.actual_end_date = actual_end_date
            if "actual_end_date" not in update_fields:
                update_fields.append("actual_end_date")
        elif (
            to_status
            in {ResearchProjectStatus.COMPLETED, ResearchProjectStatus.CANCELLED}
            and project.actual_end_date is None
        ):
            project.actual_end_date = timezone.localdate()
            if "actual_end_date" not in update_fields:
                update_fields.append("actual_end_date")

        outcome_changed_in_transition = False
        if outcome_summary is not _UNSET:
            clean_outcome = outcome_summary.strip()
            if clean_outcome != project.outcome_summary:
                project.outcome_summary = clean_outcome
                outcome_changed_in_transition = True
                if "outcome_summary" not in update_fields:
                    update_fields.append("outcome_summary")

        project.status = to_status
        project.clean_fields()
        project.clean()
        project.save(update_fields=update_fields)

        history_entry = cast(
            ProjectStatusHistory,
            ProjectStatusHistory.objects.create(
                tenant_id=validated_tenant,
                research_project_id=project.id,
                from_status=from_status,
                to_status=to_status,
                changed_by_membership_id=actor.id,
                remarks=clean_remarks,
            ),
        )

        if meta_changes:
            AuditService.log_tenant_event(
                tenant_id=validated_tenant,
                action="researchops.project_updated",
                resource_type="research_project",
                resource_id=project.id,
                actor_user_id=actor_user_id,
                actor_membership_id=actor.id,
                changes=meta_changes,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )

        transition_changes: dict[str, Any] = {
            "history_id": str(history_entry.id),
            "project_code": project.project_code,
            "from_status": from_status,
            "to_status": to_status,
            "remarks": clean_remarks,
        }
        if "actual_end_date" in update_fields and project.actual_end_date is not None:
            transition_changes["actual_end_date"] = project.actual_end_date.isoformat()
        if outcome_changed_in_transition:
            transition_changes["outcome_summary"] = project.outcome_summary

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.project_status_changed",
            resource_type="research_project",
            resource_id=project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=transition_changes,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

        recipients = resolve_project_notification_recipients(
            tenant_id=validated_tenant,
            project=project,
        )
        OutboxService.publish(
            event_type="researchops.project.status_changed",
            aggregate_type="research_project",
            aggregate_id=project.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            data={
                "project_id": str(project.id),
                "project_code": project.project_code,
                "title": project.title,
                "from_status": from_status,
                "to_status": to_status,
                "history_id": str(history_entry.id),
                "recipient_membership_ids": [str(mid) for mid in recipients],
            },
            idempotency_key=f"prj_st:{history_entry.id}",
        )

        return project
