"""Faculty profile and institution-managed student profile contracts (M5.2)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, cast

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, QuerySet, Subquery

from apps.audit.services import AuditService
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import coerce_uuid
from apps.organizations.models import Membership, ScopeLevel
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import (
    ACTIVE_RESEARCH_PROJECT_STATUSES,
    PatentStatus,
    ResearchProjectStatus,
    StudentProfileStatus,
    VerificationStatus,
)
from apps.researchops.exceptions import DuplicateResourceError
from apps.researchops.models import (
    FacultyProfile,
    Patent,
    ProjectGuide,
    Publication,
    PublicationAuthor,
    ResearchProject,
    ResearchProjectMember,
    StudentProfile,
    normalize_text_field,
    validate_optional_int_bound,
    validate_orcid_id,
    validate_research_areas,
    validate_scholar_url,
    validate_scopus_id,
    validate_student_email,
    validate_student_phone,
)
from apps.researchops.services.access import (
    assert_campus_department_scope,
    assert_expected_updated_at,
    assert_has_any_permission,
    filter_patents_by_scope,
    filter_projects_by_scope,
    filter_publications_by_scope,
    normalize_pagination_window,
    require_active_department,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
)

FACULTY_PROFILE_MANAGE_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.profiles.manage",
)
FACULTY_PROFILE_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.projects.view",
    "researchops.profiles.manage",
)
STUDENT_PROFILE_MANAGE_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.students.manage",
)
STUDENT_PROFILE_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.students.manage",
)

_UNSET: Final[Any] = object()

__all__ = [
    "FACULTY_PROFILE_MANAGE_PERMISSIONS",
    "FACULTY_PROFILE_VIEW_PERMISSIONS",
    "STUDENT_PROFILE_MANAGE_PERMISSIONS",
    "STUDENT_PROFILE_VIEW_PERMISSIONS",
    "FacultyProfileAggregatedSummary",
    "FacultyProjectBrief",
    "create_faculty_profile",
    "create_student_profile",
    "get_faculty_profile",
    "get_student_profile",
    "list_faculty_profiles",
    "list_student_profiles",
    "update_faculty_profile",
    "update_student_profile",
]


@dataclass(frozen=True, slots=True)
class FacultyProjectBrief:
    """Compact summary of a research project linked to a faculty profile."""

    id: uuid.UUID
    project_code: str
    title: str
    project_type: str
    status: str
    roles: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FacultyProfileAggregatedSummary:
    """Faculty profile enriched with linked project, publication & patent metrics."""

    profile: FacultyProfile
    full_name: str
    employee_code: str
    projects: tuple[FacultyProjectBrief, ...]
    active_projects_count: int
    completed_projects_count: int
    verified_publications_count: int
    submitted_publications_count: int
    verified_patents_count: int
    granted_patents_count: int


def _run_validator(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Adapt Django ValidationError from pure validators into ValidationDomainError."""
    try:
        return fn(*args, **kwargs)
    except DjangoValidationError as exc:
        if hasattr(exc, "error_dict") and exc.message_dict:
            first_errors = next(iter(exc.message_dict.values()))
            msg = str(first_errors[0]) if first_errors else "Invalid field value."
        elif getattr(exc, "messages", None):
            msg = str(exc.messages[0])
        else:
            msg = "Invalid field value."
        raise ValidationDomainError(msg) from exc


def _serialize_audit_value(val: Any) -> Any:
    if isinstance(val, uuid.UUID):
        return str(val)
    if isinstance(val, list):
        return list(val)
    return val


def _record_diff(
    changes: dict[str, Any],
    field_name: str,
    old_val: Any,
    new_val: Any,
) -> None:
    if old_val != new_val:
        changes[field_name] = {
            "from": _serialize_audit_value(old_val),
            "to": _serialize_audit_value(new_val),
        }


def _owned_project_student_ids_subquery(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
) -> Subquery:
    """Return student_profile_ids participating on projects visible to membership."""
    member_proj_ids = (
        ResearchProjectMember.objects.for_tenant(tenant_id)
        .filter(membership_id=membership_id, is_active=True)
        .values("research_project_id")
    )
    guide_proj_ids = (
        ProjectGuide.objects.for_tenant(tenant_id)
        .filter(guide_membership_id=membership_id, is_active=True)
        .values("research_project_id")
    )
    owned_proj_ids = (
        ResearchProject.objects.for_tenant(tenant_id)
        .filter(
            Q(principal_investigator_id=membership_id)
            | Q(created_by_membership_id=membership_id)
            | Q(id__in=Subquery(member_proj_ids))
            | Q(id__in=Subquery(guide_proj_ids))
        )
        .values("id")
    )
    return Subquery(
        ResearchProjectMember.objects.for_tenant(tenant_id)
        .filter(
            research_project_id__in=Subquery(owned_proj_ids),
            student_profile_id__isnull=False,
            is_active=True,
        )
        .values("student_profile_id")
    )


def _assert_student_in_scope(
    *,
    tenant_id: uuid.UUID,
    student: StudentProfile,
    scope: ScopeResolver | None,
    action_label: str,
    trusted_internal: bool = False,
) -> None:
    if scope is None:
        if trusted_internal:
            return
        raise PermissionDeniedDomainError(
            f"Institutional workspace scope is required for {action_label}."
        )
    if scope.scope_level != ScopeLevel.OWNED_ONLY:
        if not scope.allows_object(student, owner_attrs=()):
            raise PermissionDeniedDomainError(
                f"{action_label} lies outside your institutional scope."
            )
        return
    in_owned_project = (
        StudentProfile.objects.for_tenant(tenant_id)
        .filter(
            id=student.id,
            id__in=_owned_project_student_ids_subquery(
                tenant_id=tenant_id,
                membership_id=scope.membership.id,
            ),
        )
        .exists()
    )
    if not in_owned_project:
        raise PermissionDeniedDomainError(
            f"{action_label} lies outside your institutional scope."
        )


def _filter_students_by_scope(
    *,
    tenant_id: uuid.UUID,
    queryset: QuerySet[StudentProfile],
    scope: ScopeResolver | None,
    trusted_internal: bool = False,
) -> QuerySet[StudentProfile]:
    if scope is None:
        if trusted_internal:
            return queryset
        raise PermissionDeniedDomainError(
            "Institutional workspace scope is required for listing student profiles."
        )
    if scope.scope_level != ScopeLevel.OWNED_ONLY:
        return cast(
            QuerySet[StudentProfile],
            scope.filter_queryset(
                queryset,
                campus_field="campus_id",
                department_field="department_id",
                owner_fields=(),
            ),
        )
    return queryset.filter(
        id__in=_owned_project_student_ids_subquery(
            tenant_id=tenant_id,
            membership_id=scope.membership.id,
        )
    )


# ---------------------------------------------------------------------------
# Work Package A: Faculty Profiles
# ---------------------------------------------------------------------------


def create_faculty_profile(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    department_id: uuid.UUID,
    campus_id: uuid.UUID | None = None,
    designation: str = "",
    highest_qualification: str = "",
    research_areas: Sequence[str] | None = None,
    orcid_id: str = "",
    scopus_id: str = "",
    google_scholar_url: str = "",
    bio: str = "",
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> FacultyProfile:
    """Create a 1:1 FacultyProfile for an active tenant membership."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        FACULTY_PROFILE_MANAGE_PERMISSIONS,
        detail=(
            "Managing faculty research profiles requires "
            "researchops.profiles.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)

    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )
    target_member = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=membership_id,
        field_label="Faculty membership",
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
        owner_membership_id=target_member.id,
        action_label="Creating faculty profile",
        trusted_internal=trusted_internal,
    )

    clean_designation = _run_validator(
        normalize_text_field, designation, field_name="designation", max_length=100
    )
    clean_qual = _run_validator(
        normalize_text_field,
        highest_qualification,
        field_name="highest_qualification",
        max_length=120,
    )
    clean_areas = _run_validator(validate_research_areas, research_areas)
    clean_orcid = _run_validator(validate_orcid_id, orcid_id)
    clean_scopus = _run_validator(validate_scopus_id, scopus_id)
    clean_scholar = _run_validator(validate_scholar_url, google_scholar_url)
    clean_bio = _run_validator(
        normalize_text_field, bio, field_name="bio", max_length=4000
    )

    with transaction.atomic():
        # Lock target membership row to serialize concurrent 1:1 profile creation.
        Membership.objects.filter(
            tenant_id=validated_tenant, id=target_member.id
        ).select_for_update().only("id").first()
        if (
            FacultyProfile.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(membership_id=target_member.id)
            .exists()
        ):
            raise DuplicateResourceError(
                "A faculty profile already exists for this institutional membership."
            )

        profile = FacultyProfile(
            tenant_id=validated_tenant,
            membership_id=target_member.id,
            campus_id=dept.campus_id,
            department_id=dept.id,
            designation=clean_designation,
            highest_qualification=clean_qual,
            research_areas=clean_areas,
            orcid_id=clean_orcid,
            scopus_id=clean_scopus,
            google_scholar_url=clean_scholar,
            bio=clean_bio,
        )
        profile.clean_fields()
        profile.clean()
        try:
            profile.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "A faculty profile already exists for this institutional membership."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.faculty_profile_created",
            resource_type="faculty_profile",
            resource_id=profile.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "membership_id": str(profile.membership_id),
                "campus_id": str(profile.campus_id),
                "department_id": str(profile.department_id),
                "designation": profile.designation,
                "highest_qualification": profile.highest_qualification,
                "research_areas": list(profile.research_areas),
                "orcid_id": profile.orcid_id,
                "scopus_id": profile.scopus_id,
                "google_scholar_url": profile.google_scholar_url,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return profile


def update_faculty_profile(
    *,
    tenant_id: uuid.UUID,
    profile_id: uuid.UUID,
    department_id: uuid.UUID | Any = _UNSET,
    campus_id: uuid.UUID | Any = _UNSET,
    designation: str | Any = _UNSET,
    highest_qualification: str | Any = _UNSET,
    research_areas: Sequence[str] | Any = _UNSET,
    orcid_id: str | Any = _UNSET,
    scopus_id: str | Any = _UNSET,
    google_scholar_url: str | Any = _UNSET,
    bio: str | Any = _UNSET,
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> FacultyProfile:
    """Update an existing FacultyProfile atomically with structured audit diffs."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        FACULTY_PROFILE_MANAGE_PERMISSIONS,
        detail=(
            "Updating faculty research profiles requires "
            "researchops.profiles.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    if scope is None and not trusted_internal:
        raise PermissionDeniedDomainError(
            "Institutional workspace scope is required for updating faculty profiles."
        )

    validated_updates: dict[str, Any] = {}
    if designation is not _UNSET:
        validated_updates["designation"] = _run_validator(
            normalize_text_field, designation, field_name="designation", max_length=100
        )
    if highest_qualification is not _UNSET:
        validated_updates["highest_qualification"] = _run_validator(
            normalize_text_field,
            highest_qualification,
            field_name="highest_qualification",
            max_length=120,
        )
    if research_areas is not _UNSET:
        validated_updates["research_areas"] = _run_validator(
            validate_research_areas, research_areas
        )
    if orcid_id is not _UNSET:
        validated_updates["orcid_id"] = _run_validator(validate_orcid_id, orcid_id)
    if scopus_id is not _UNSET:
        validated_updates["scopus_id"] = _run_validator(validate_scopus_id, scopus_id)
    if google_scholar_url is not _UNSET:
        validated_updates["google_scholar_url"] = _run_validator(
            validate_scholar_url, google_scholar_url
        )
    if bio is not _UNSET:
        validated_updates["bio"] = _run_validator(
            normalize_text_field, bio, field_name="bio", max_length=4000
        )

    with transaction.atomic():
        profile = (
            FacultyProfile.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=coerce_uuid(profile_id))
            .first()
        )
        if profile is None:
            raise ResourceNotFoundDomainError("Faculty profile was not found.")
        if scope is not None and not scope.allows_object(
            profile, owner_attrs=("membership_id",)
        ):
            raise PermissionDeniedDomainError(
                "Updating this faculty profile lies outside your institutional scope."
            )
        assert_expected_updated_at(
            actual=profile.updated_at,
            expected=expected_updated_at,
            resource_label="Faculty profile",
        )

        changes: dict[str, Any] = {}
        update_fields: list[str] = []

        if department_id is not _UNSET or campus_id is not _UNSET:
            target_dept_id = (
                profile.department_id if department_id is _UNSET else department_id
            )
            target_campus_id: uuid.UUID | None
            if campus_id is not _UNSET:
                target_campus_id = campus_id
            elif department_id is not _UNSET:
                target_campus_id = None
            else:
                target_campus_id = profile.campus_id
            dept = require_active_department(
                tenant_id=validated_tenant,
                department_id=target_dept_id,
                campus_id=target_campus_id,
            )
            assert_campus_department_scope(
                scope=scope,
                campus_id=dept.campus_id,
                department_id=dept.id,
                owner_membership_id=profile.membership_id,
                action_label="Moving faculty profile to target department",
                trusted_internal=trusted_internal,
            )
            if dept.campus_id != profile.campus_id:
                _record_diff(changes, "campus_id", profile.campus_id, dept.campus_id)
                profile.campus_id = dept.campus_id
                update_fields.append("campus_id")
            if dept.id != profile.department_id:
                _record_diff(changes, "department_id", profile.department_id, dept.id)
                profile.department_id = dept.id
                update_fields.append("department_id")

        for field_name, new_val in validated_updates.items():
            old_val = getattr(profile, field_name)
            if old_val != new_val:
                _record_diff(changes, field_name, old_val, new_val)
                setattr(profile, field_name, new_val)
                update_fields.append(field_name)

        if not update_fields:
            return cast(FacultyProfile, profile)

        profile.clean_fields()
        profile.clean()
        profile.save(update_fields=[*update_fields, "updated_at"])

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.faculty_profile_updated",
            resource_type="faculty_profile",
            resource_id=profile.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return cast(FacultyProfile, profile)


def get_faculty_profile(
    *,
    tenant_id: uuid.UUID,
    profile_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    trusted_internal: bool = False,
) -> FacultyProfileAggregatedSummary:
    """Retrieve a FacultyProfile with aggregated project, publication & patent data."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        FACULTY_PROFILE_VIEW_PERMISSIONS,
        detail=(
            "Viewing faculty profiles requires researchops.projects.view or "
            "researchops.profiles.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    if scope is None and not trusted_internal:
        raise PermissionDeniedDomainError(
            "Institutional workspace scope is required for viewing faculty profiles."
        )

    profile = (
        FacultyProfile.objects.for_tenant(validated_tenant)
        .filter(id=coerce_uuid(profile_id))
        .first()
    )
    if profile is None:
        raise ResourceNotFoundDomainError("Faculty profile was not found.")
    if scope is not None and not scope.allows_object(
        profile, owner_attrs=("membership_id",)
    ):
        raise PermissionDeniedDomainError(
            "Viewing this faculty profile lies outside your institutional scope."
        )

    member = (
        Membership.objects.select_related("user")
        .filter(tenant_id=validated_tenant, id=profile.membership_id)
        .only("id", "employee_code", "user__full_name")
        .first()
    )
    full_name = str(getattr(getattr(member, "user", None), "full_name", "") or "")
    employee_code = str(getattr(member, "employee_code", "") or "")

    roles_by_project: dict[uuid.UUID, list[str]] = {}
    for proj_id, role_code in (
        ResearchProjectMember.objects.for_tenant(validated_tenant)
        .filter(membership_id=profile.membership_id, is_active=True)
        .values_list("research_project_id", "member_role")
    ):
        roles_by_project.setdefault(proj_id, []).append(str(role_code))

    for proj_id, guide_role in (
        ProjectGuide.objects.for_tenant(validated_tenant)
        .filter(guide_membership_id=profile.membership_id, is_active=True)
        .values_list("research_project_id", "guide_role")
    ):
        roles_by_project.setdefault(proj_id, []).append(str(guide_role))

    associated_projects_qs = (
        ResearchProject.objects.for_tenant(validated_tenant)
        .filter(
            Q(principal_investigator_id=profile.membership_id)
            | Q(id__in=list(roles_by_project.keys()))
        )
        .exclude(
            status__in=(
                ResearchProjectStatus.DRAFT,
                ResearchProjectStatus.CANCELLED,
                ResearchProjectStatus.REJECTED,
            )
        )
    )
    scoped_projects_qs = filter_projects_by_scope(
        tenant_id=validated_tenant,
        queryset=associated_projects_qs,
        scope=scope,
        trusted_internal=trusted_internal,
    )
    associated_projects = list(
        scoped_projects_qs.only(
            "id",
            "project_code",
            "title",
            "project_type",
            "status",
            "principal_investigator_id",
        ).order_by("project_code", "id")
    )

    project_briefs: list[FacultyProjectBrief] = []
    active_count = 0
    completed_count = 0
    for proj in associated_projects:
        roles: list[str] = []
        if proj.principal_investigator_id == profile.membership_id:
            roles.append("PI")
        for extra_role in roles_by_project.get(proj.id, ()):
            if extra_role not in roles:
                roles.append(extra_role)
        project_briefs.append(
            FacultyProjectBrief(
                id=proj.id,
                project_code=proj.project_code,
                title=proj.title,
                project_type=proj.project_type,
                status=proj.status,
                roles=tuple(roles),
            )
        )
        if proj.status in ACTIVE_RESEARCH_PROJECT_STATUSES:
            active_count += 1
        elif proj.status == ResearchProjectStatus.COMPLETED:
            completed_count += 1

    author_pub_ids = (
        PublicationAuthor.objects.for_tenant(validated_tenant)
        .filter(membership_id=profile.membership_id)
        .values("publication_id")
    )
    scoped_publications_qs = filter_publications_by_scope(
        tenant_id=validated_tenant,
        queryset=Publication.objects.for_tenant(validated_tenant),
        scope=scope,
        trusted_internal=trusted_internal,
    )
    pub_agg = scoped_publications_qs.filter(id__in=Subquery(author_pub_ids)).aggregate(
        verified=Count(
            "id",
            filter=Q(verification_status=VerificationStatus.VERIFIED),
        ),
        submitted=Count(
            "id",
            filter=Q(verification_status=VerificationStatus.SUBMITTED),
        ),
    )
    scoped_patents_qs = filter_patents_by_scope(
        tenant_id=validated_tenant,
        queryset=Patent.objects.for_tenant(validated_tenant),
        scope=scope,
        trusted_internal=trusted_internal,
    )
    patent_agg = scoped_patents_qs.filter(
        lead_inventor_membership_id=profile.membership_id
    ).aggregate(
        verified=Count(
            "id",
            filter=Q(verification_status=VerificationStatus.VERIFIED),
        ),
        granted=Count(
            "id",
            filter=Q(
                verification_status=VerificationStatus.VERIFIED,
                status=PatentStatus.GRANTED,
            ),
        ),
    )

    return FacultyProfileAggregatedSummary(
        profile=cast(FacultyProfile, profile),
        full_name=full_name,
        employee_code=employee_code,
        projects=tuple(project_briefs),
        active_projects_count=active_count,
        completed_projects_count=completed_count,
        verified_publications_count=int(pub_agg.get("verified") or 0),
        submitted_publications_count=int(pub_agg.get("submitted") or 0),
        verified_patents_count=int(patent_agg.get("verified") or 0),
        granted_patents_count=int(patent_agg.get("granted") or 0),
    )


def list_faculty_profiles(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    search: str | None = None,
    limit: int = 25,
    offset: int = 0,
    trusted_internal: bool = False,
) -> list[FacultyProfile]:
    """List scoped FacultyProfile rows filtered by department/campus/search."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        FACULTY_PROFILE_VIEW_PERMISSIONS,
        detail=(
            "Listing faculty profiles requires researchops.projects.view or "
            "researchops.profiles.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    if scope is None and not trusted_internal:
        raise PermissionDeniedDomainError(
            "Institutional workspace scope is required for listing faculty profiles."
        )
    safe_limit, safe_offset = normalize_pagination_window(limit=limit, offset=offset)

    qs: QuerySet[FacultyProfile] = FacultyProfile.objects.for_tenant(validated_tenant)
    if scope is not None:
        qs = cast(
            QuerySet[FacultyProfile],
            scope.filter_queryset(
                qs,
                campus_field="campus_id",
                department_field="department_id",
                owner_fields=("membership_id",),
            ),
        )
    if campus_id is not None:
        qs = qs.filter(campus_id=coerce_uuid(campus_id))
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    clean_search = (search or "").strip()
    if clean_search:
        matching_mids = (
            Membership.objects.filter(tenant_id=validated_tenant)
            .filter(
                Q(user__full_name__icontains=clean_search)
                | Q(employee_code__icontains=clean_search)
            )
            .values("id")
        )
        qs = qs.filter(
            Q(membership_id__in=Subquery(matching_mids))
            | Q(designation__icontains=clean_search)
            | Q(highest_qualification__icontains=clean_search)
            | Q(orcid_id__icontains=clean_search)
            | Q(scopus_id__icontains=clean_search)
        )
    return list(
        qs.order_by("-created_at", "id")[safe_offset : safe_offset + safe_limit]
    )


# ---------------------------------------------------------------------------
# Work Package B: Institution-Managed Student Profiles (ADR-003, GOV-024)
# ---------------------------------------------------------------------------


def create_student_profile(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID,
    roll_number: str,
    full_name: str,
    campus_id: uuid.UUID | None = None,
    email: str = "",
    phone: str = "",
    program: str = "",
    current_semester: int | None = None,
    graduation_year: int | None = None,
    status: str = StudentProfileStatus.ACTIVE,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> StudentProfile:
    """Create a minimized non-login StudentProfile (zero User/Membership created)."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        STUDENT_PROFILE_MANAGE_PERMISSIONS,
        detail=(
            "Creating student participant profiles requires "
            "researchops.students.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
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
        action_label="Creating student profile",
        trusted_internal=trusted_internal,
    )

    clean_roll = _run_validator(
        normalize_text_field,
        roll_number,
        field_name="roll_number",
        max_length=64,
        required=True,
    )
    clean_name = _run_validator(
        normalize_text_field,
        full_name,
        field_name="full_name",
        max_length=150,
        required=True,
    )
    clean_email = _run_validator(validate_student_email, email)
    clean_phone = _run_validator(validate_student_phone, phone)
    clean_program = _run_validator(
        normalize_text_field, program, field_name="program", max_length=100
    )
    validated_sem = _run_validator(
        validate_optional_int_bound,
        current_semester,
        field_name="current_semester",
        min_value=1,
    )
    validated_grad_year = _run_validator(
        validate_optional_int_bound,
        graduation_year,
        field_name="graduation_year",
        min_value=1950,
        max_value=2100,
    )
    if status not in StudentProfileStatus.values:
        raise ValidationDomainError(f"Unsupported student status '{status}'.")

    with transaction.atomic():
        if (
            StudentProfile.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(roll_number__iexact=clean_roll)
            .exists()
        ):
            raise DuplicateResourceError(
                f"A student profile with roll number '{clean_roll}' already exists "
                "in this institution."
            )

        # ADR-003: membership_id remains NULL in MVP (zero User or staff seat created).
        student = StudentProfile(
            tenant_id=validated_tenant,
            campus_id=dept.campus_id,
            department_id=dept.id,
            membership_id=None,
            roll_number=clean_roll,
            full_name=clean_name,
            email=clean_email,
            phone=clean_phone,
            program=clean_program,
            current_semester=validated_sem,
            graduation_year=validated_grad_year,
            status=status,
        )
        student.clean_fields()
        student.clean()
        try:
            with transaction.atomic():
                student.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                f"A student profile with roll number '{clean_roll}' already exists "
                "in this institution."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.student_profile_created",
            resource_type="student_profile",
            resource_id=student.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "roll_number": student.roll_number,
                "campus_id": str(student.campus_id),
                "department_id": str(student.department_id),
                "program": student.program,
                "current_semester": student.current_semester,
                "graduation_year": student.graduation_year,
                "status": student.status,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return student


def update_student_profile(
    *,
    tenant_id: uuid.UUID,
    student_profile_id: uuid.UUID,
    department_id: uuid.UUID | Any = _UNSET,
    campus_id: uuid.UUID | Any = _UNSET,
    roll_number: str | Any = _UNSET,
    full_name: str | Any = _UNSET,
    email: str | Any = _UNSET,
    phone: str | Any = _UNSET,
    program: str | Any = _UNSET,
    current_semester: int | None | Any = _UNSET,
    graduation_year: int | None | Any = _UNSET,
    status: str | Any = _UNSET,
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> StudentProfile:
    """Update minimized student profile fields atomically with structured audit diff."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        STUDENT_PROFILE_MANAGE_PERMISSIONS,
        detail=(
            "Updating student participant profiles requires "
            "researchops.students.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    if scope is None and not trusted_internal:
        raise PermissionDeniedDomainError(
            "Institutional workspace scope is required for updating student profiles."
        )

    validated_updates: dict[str, Any] = {}
    if roll_number is not _UNSET:
        validated_updates["roll_number"] = _run_validator(
            normalize_text_field,
            roll_number,
            field_name="roll_number",
            max_length=64,
            required=True,
        )
    if full_name is not _UNSET:
        validated_updates["full_name"] = _run_validator(
            normalize_text_field,
            full_name,
            field_name="full_name",
            max_length=150,
            required=True,
        )
    if email is not _UNSET:
        validated_updates["email"] = _run_validator(validate_student_email, email)
    if phone is not _UNSET:
        validated_updates["phone"] = _run_validator(validate_student_phone, phone)
    if program is not _UNSET:
        validated_updates["program"] = _run_validator(
            normalize_text_field, program, field_name="program", max_length=100
        )
    if current_semester is not _UNSET:
        validated_updates["current_semester"] = _run_validator(
            validate_optional_int_bound,
            current_semester,
            field_name="current_semester",
            min_value=1,
        )
    if graduation_year is not _UNSET:
        validated_updates["graduation_year"] = _run_validator(
            validate_optional_int_bound,
            graduation_year,
            field_name="graduation_year",
            min_value=1950,
            max_value=2100,
        )
    if status is not _UNSET:
        if status not in StudentProfileStatus.values:
            raise ValidationDomainError(f"Unsupported student status '{status}'.")
        validated_updates["status"] = status

    with transaction.atomic():
        student = (
            StudentProfile.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=coerce_uuid(student_profile_id))
            .first()
        )
        if student is None:
            raise ResourceNotFoundDomainError("Student profile was not found.")
        _assert_student_in_scope(
            tenant_id=validated_tenant,
            student=student,
            scope=scope,
            action_label="Updating this student profile",
            trusted_internal=trusted_internal,
        )
        assert_expected_updated_at(
            actual=student.updated_at,
            expected=expected_updated_at,
            resource_label="Student profile",
        )

        changes: dict[str, Any] = {}
        update_fields: list[str] = []

        if "roll_number" in validated_updates:
            new_roll = validated_updates["roll_number"]
            if (
                new_roll.casefold() != student.roll_number.casefold()
                and StudentProfile.objects.for_tenant(validated_tenant)
                .select_for_update()
                .filter(roll_number__iexact=new_roll)
                .exclude(id=student.id)
                .exists()
            ):
                raise DuplicateResourceError(
                    f"A student profile with roll number '{new_roll}' already exists "
                    "in this institution."
                )

        if department_id is not _UNSET or campus_id is not _UNSET:
            target_dept_id = (
                student.department_id if department_id is _UNSET else department_id
            )
            target_campus_id: uuid.UUID | None
            if campus_id is not _UNSET:
                target_campus_id = campus_id
            elif department_id is not _UNSET:
                target_campus_id = None
            else:
                target_campus_id = student.campus_id
            dept = require_active_department(
                tenant_id=validated_tenant,
                department_id=target_dept_id,
                campus_id=target_campus_id,
            )
            assert_campus_department_scope(
                scope=scope,
                campus_id=dept.campus_id,
                department_id=dept.id,
                owner_membership_id=actor.id,
                action_label="Moving student profile to target department",
                trusted_internal=trusted_internal,
            )
            if dept.campus_id != student.campus_id:
                _record_diff(changes, "campus_id", student.campus_id, dept.campus_id)
                student.campus_id = dept.campus_id
                update_fields.append("campus_id")
            if dept.id != student.department_id:
                _record_diff(changes, "department_id", student.department_id, dept.id)
                student.department_id = dept.id
                update_fields.append("department_id")

        for field_name, new_val in validated_updates.items():
            old_val = getattr(student, field_name)
            if old_val != new_val:
                _record_diff(changes, field_name, old_val, new_val)
                setattr(student, field_name, new_val)
                update_fields.append(field_name)

        if not update_fields:
            return cast(StudentProfile, student)

        student.clean_fields()
        student.clean()
        try:
            with transaction.atomic():
                student.save(update_fields=[*update_fields, "updated_at"])
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "A student profile with that roll number already exists "
                "in this institution."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.student_profile_updated",
            resource_type="student_profile",
            resource_id=student.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return cast(StudentProfile, student)


def get_student_profile(
    *,
    tenant_id: uuid.UUID,
    student_profile_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    trusted_internal: bool = False,
) -> StudentProfile:
    """Retrieve a scoped StudentProfile record inside the active tenant."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        STUDENT_PROFILE_VIEW_PERMISSIONS,
        detail=(
            "Viewing student participant profiles requires "
            "researchops.students.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    student = (
        StudentProfile.objects.for_tenant(validated_tenant)
        .filter(id=coerce_uuid(student_profile_id))
        .first()
    )
    if student is None:
        raise ResourceNotFoundDomainError("Student profile was not found.")
    _assert_student_in_scope(
        tenant_id=validated_tenant,
        student=student,
        scope=scope,
        action_label="Viewing this student profile",
        trusted_internal=trusted_internal,
    )
    return cast(StudentProfile, student)


def list_student_profiles(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    graduation_year: int | None = None,
    status: str | None = None,
    search: str | None = None,
    limit: int = 25,
    offset: int = 0,
    trusted_internal: bool = False,
) -> list[StudentProfile]:
    """List scoped StudentProfile rows matching institutional filters."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        STUDENT_PROFILE_VIEW_PERMISSIONS,
        detail=(
            "Listing student participant profiles requires "
            "researchops.students.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    safe_limit, safe_offset = normalize_pagination_window(limit=limit, offset=offset)

    qs = _filter_students_by_scope(
        tenant_id=validated_tenant,
        queryset=StudentProfile.objects.for_tenant(validated_tenant),
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if campus_id is not None:
        qs = qs.filter(campus_id=coerce_uuid(campus_id))
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    if graduation_year is not None:
        qs = qs.filter(graduation_year=graduation_year)
    if status is not None:
        if status not in StudentProfileStatus.values:
            raise ValidationDomainError(f"Unsupported student status '{status}'.")
        qs = qs.filter(status=status)
    clean_search = (search or "").strip()
    if clean_search:
        qs = qs.filter(
            Q(roll_number__icontains=clean_search)
            | Q(full_name__icontains=clean_search)
            | Q(program__icontains=clean_search)
        )
    return list(
        qs.order_by("roll_number", "id")[safe_offset : safe_offset + safe_limit]
    )
