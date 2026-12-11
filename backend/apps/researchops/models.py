"""Complete P0 ResearchOps domain models (DATA_DICTIONARY.md §5.1-§5.15).

Phase-4 `ResearchProject` (`GOV-036`) is preserved intact while M5.1 adds the
remaining 14 P0 entities (`faculty_profiles`, `student_profiles`,
`research_project_members`, `project_guides`, `research_milestones`,
`project_status_history`, `research_funding`, `funding_transactions`,
`publications`, `publication_authors`, `patents`, `innovation_projects`,
`prototype_records`, `project_documents`). Strict Tier-3 `FORCE RLS`,
composite FKs, and append-only DB triggers apply in migrations 0002 & 0004.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from datetime import date, datetime
from typing import Any, NoReturn

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator, validate_email
from django.db import models
from django.db.models import F, Q, Value
from django.db.models.functions import Lower, Trim, Upper
from django.db.models.lookups import Exact
from django.utils import timezone

from apps.audit.models import AppendOnlyTenantManager, AppendOnlyViolationError
from apps.core.models import (
    TenantBaseModel,
    TenantCreatedModel,
    TenantScopedModel,
    extract_save_flags,
)
from apps.researchops.enums import (
    ACTIVE_RESEARCH_PROJECT_STATUSES,
    FundingSourceType,
    FundingTransactionType,
    GuideRole,
    IncubationStage,
    PatentStatus,
    ProjectDocumentType,
    ProjectMemberRole,
    PrototypeStatus,
    PublicationType,
    ResearchFundingStatus,
    ResearchMilestoneStatus,
    ResearchProjectStatus,
    ResearchProjectType,
    StudentProfileStatus,
    VerificationStatus,
)

__all__ = [
    "ACTIVE_RESEARCH_PROJECT_STATUSES",
    "FacultyProfile",
    "FundingTransaction",
    "InnovationProject",
    "Patent",
    "ProjectDocument",
    "ProjectGuide",
    "ProjectStatusHistory",
    "PrototypeRecord",
    "Publication",
    "PublicationAuthor",
    "ResearchFunding",
    "ResearchMilestone",
    "ResearchProject",
    "ResearchProjectMember",
    "ResearchProjectStatus",
    "ResearchProjectType",
    "StudentProfile",
]


def _check_append_only_save(instance: models.Model, *args: Any, **kwargs: Any) -> None:
    force_update, _ = extract_save_flags(args, kwargs)
    if not instance._state.adding or force_update:
        raise AppendOnlyViolationError(
            f"{instance.__class__.__name__} is append-only; UPDATE is prohibited."
        )


def _raise_append_only_delete(model_cls: type[models.Model]) -> NoReturn:
    raise AppendOnlyViolationError(
        f"{model_cls.__name__} is append-only; DELETE is prohibited."
    )


_ORCID_PATTERN = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")
_SCOPUS_PATTERN = re.compile(r"^\d{1,32}$")
_PHONE_ALLOWED_PATTERN = re.compile(r"^[0-9+\-\s()]+$")
_URL_VALIDATOR = URLValidator(schemes=["http", "https"])


def normalize_text_field(
    value: object,
    *,
    field_name: str,
    max_length: int,
    required: bool = False,
) -> str:
    """Validate string type, strip whitespace, and enforce length bounds."""
    if value is None:
        if required:
            raise ValidationError({field_name: f"{field_name} cannot be blank."})
        return ""
    if not isinstance(value, str):
        raise ValidationError({field_name: f"{field_name} must be a text string."})
    cleaned = value.strip()
    if required and not cleaned:
        raise ValidationError({field_name: f"{field_name} cannot be blank."})
    if len(cleaned) > max_length:
        raise ValidationError(
            {field_name: f"{field_name} must not exceed {max_length} characters."}
        )
    return cleaned


def validate_research_areas(
    raw_areas: object,
    *,
    allow_sequence: bool = True,
) -> list[str]:
    """Validate and deduplicate faculty research keyword strings."""
    if raw_areas is None:
        return []
    is_valid_container = (
        isinstance(raw_areas, Sequence) and not isinstance(raw_areas, (str, bytes))
        if allow_sequence
        else isinstance(raw_areas, list)
    )
    if not is_valid_container:
        raise ValidationError(
            {"research_areas": "research_areas must be a list of keyword strings."}
        )
    cleaned: list[str] = []
    seen_lower: set[str] = set()
    for item in raw_areas:  # type: ignore[attr-defined]
        if not isinstance(item, str):
            raise ValidationError(
                {"research_areas": "research_areas must be a list of keyword strings."}
            )
        trimmed = item.strip()
        if not trimmed:
            raise ValidationError(
                {"research_areas": "research_areas items cannot be blank."}
            )
        if len(trimmed) > 80:
            raise ValidationError(
                {
                    "research_areas": (
                        "Each research_areas keyword must be at most 80 characters."
                    )
                }
            )
        lowered = trimmed.casefold()
        if lowered not in seen_lower:
            seen_lower.add(lowered)
            cleaned.append(trimmed)
    if len(cleaned) > 30:
        raise ValidationError(
            {"research_areas": "A maximum of 30 research_areas keywords is allowed."}
        )
    return cleaned


def validate_orcid_id(value: object) -> str:
    """Validate optional ORCID identifier (`XXXX-XXXX-XXXX-XXX[0-9X]`)."""
    cleaned = normalize_text_field(
        value, field_name="orcid_id", max_length=64, required=False
    )
    if not cleaned:
        return ""
    for prefix in ("https://orcid.org/", "http://orcid.org/"):
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix) :].strip()
            break
    cleaned = cleaned[:-1] + cleaned[-1].upper() if cleaned else ""
    if len(cleaned) > 32 or not _ORCID_PATTERN.fullmatch(cleaned):
        raise ValidationError(
            {"orcid_id": "orcid_id must match XXXX-XXXX-XXXX-XXXX format."}
        )
    return cleaned


def validate_scopus_id(value: object) -> str:
    """Validate optional numeric Scopus Author ID (max 32 digits)."""
    cleaned = normalize_text_field(
        value, field_name="scopus_id", max_length=32, required=False
    )
    if not cleaned:
        return ""
    if not _SCOPUS_PATTERN.fullmatch(cleaned):
        raise ValidationError(
            {"scopus_id": "scopus_id must contain digits only (1-32 characters)."}
        )
    return cleaned


def validate_scholar_url(value: object) -> str:
    """Validate optional Google Scholar http/https URL (max 255 characters)."""
    cleaned = normalize_text_field(
        value, field_name="google_scholar_url", max_length=255, required=False
    )
    if not cleaned:
        return ""
    try:
        _URL_VALIDATOR(cleaned)
    except ValidationError as exc:
        raise ValidationError(
            {
                "google_scholar_url": (
                    "google_scholar_url must be a valid http or https URL."
                )
            }
        ) from exc
    return cleaned


def validate_student_email(value: object) -> str:
    """Validate optional student email address (max 254 characters)."""
    cleaned = normalize_text_field(
        value, field_name="email", max_length=254, required=False
    ).lower()
    if not cleaned:
        return ""
    try:
        validate_email(cleaned)
    except ValidationError as exc:
        raise ValidationError(
            {"email": "Enter a valid student email address."}
        ) from exc
    return cleaned


def validate_student_phone(value: object) -> str:
    """Validate optional student contact phone (max 24 characters)."""
    cleaned = normalize_text_field(
        value, field_name="phone", max_length=24, required=False
    )
    if not cleaned:
        return ""
    if not _PHONE_ALLOWED_PATTERN.fullmatch(cleaned):
        raise ValidationError(
            {
                "phone": (
                    "phone may only include digits, spaces, '+', '-', '(', and ')'."
                )
            }
        )
    digit_count = sum(1 for ch in cleaned if ch.isdigit())
    if digit_count < 6:
        raise ValidationError({"phone": "phone must contain at least 6 digits."})
    return cleaned


def validate_optional_int_bound(
    value: object,
    *,
    field_name: str,
    min_value: int,
    max_value: int | None = None,
) -> int | None:
    """Validate optional non-boolean integer field within inclusive bounds."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError({field_name: f"{field_name} must be an integer."})
    if value < min_value:
        raise ValidationError(
            {field_name: f"{field_name} must be at least {min_value}."}
        )
    if max_value is not None and value > max_value:
        raise ValidationError(
            {field_name: f"{field_name} must be at most {max_value}."}
        )
    return value


# ---------------------------------------------------------------------------
# §5.1 - §5.2: Faculty & Student Profiles (ADR-003, ADR-008, GOV-024)
# ---------------------------------------------------------------------------


class FacultyProfile(TenantScopedModel):
    """Academic & research biography linked 1:1 to a faculty membership (DD §5.1)."""

    membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    campus_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    department_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    designation: models.CharField[str, str] = models.CharField(
        max_length=100, default="", blank=True
    )
    highest_qualification: models.CharField[str, str] = models.CharField(
        max_length=120, default="", blank=True
    )
    research_areas: models.JSONField[list[str], list[str]] = models.JSONField(
        default=list, blank=True
    )
    orcid_id: models.CharField[str, str] = models.CharField(
        max_length=32, default="", blank=True
    )
    scopus_id: models.CharField[str, str] = models.CharField(
        max_length=32, default="", blank=True
    )
    google_scholar_url: models.CharField[str, str] = models.CharField(
        max_length=255, default="", blank=True
    )
    bio: models.TextField[str, str] = models.TextField(default="", blank=True)

    class Meta:
        base_manager_name = "objects"
        db_table = "faculty_profiles"
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_faculty_profiles_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "membership_id"],
                name="uq_faculty_profiles_tenant_member",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "department_id"],
                name="idx_faculty_profiles_dept",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        normalize_text_field(self.designation, field_name="designation", max_length=100)
        normalize_text_field(
            self.highest_qualification,
            field_name="highest_qualification",
            max_length=120,
        )
        validate_research_areas(self.research_areas, allow_sequence=False)
        validate_orcid_id(self.orcid_id)
        validate_scopus_id(self.scopus_id)
        validate_scholar_url(self.google_scholar_url)

    def __str__(self) -> str:
        return f"FacultyProfile {self.membership_id}"


class StudentProfile(TenantScopedModel):
    """Minimized non-login student participant record (DD §5.2, ADR-003, GOV-024)."""

    campus_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    department_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    roll_number: models.CharField[str, str] = models.CharField(max_length=64)
    full_name: models.CharField[str, str] = models.CharField(max_length=150)
    email: models.CharField[str, str] = models.CharField(
        max_length=254, default="", blank=True
    )
    phone: models.CharField[str, str] = models.CharField(
        max_length=24, default="", blank=True
    )
    program: models.CharField[str, str] = models.CharField(
        max_length=100, default="", blank=True
    )
    current_semester: models.IntegerField[int | None, int | None] = models.IntegerField(
        null=True, blank=True
    )
    graduation_year: models.IntegerField[int | None, int | None] = models.IntegerField(
        null=True, blank=True
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=StudentProfileStatus.choices,
        default=StudentProfileStatus.ACTIVE,
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "student_profiles"
        ordering = ("roll_number", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_student_profiles_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "roll_number"],
                name="uq_students_tenant_roll",
            ),
            models.UniqueConstraint(
                F("tenant_id"),
                Lower(Trim("roll_number")),
                name="uq_students_tenant_roll_lower",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "membership_id"],
                condition=Q(membership_id__isnull=False),
                name="uq_student_portal_member",
            ),
            models.CheckConstraint(
                condition=Q(status__in=StudentProfileStatus.values),
                name="chk_student_profiles_status",
            ),
            models.CheckConstraint(
                condition=Q(current_semester__isnull=True) | Q(current_semester__gte=1),
                name="chk_student_profiles_semester",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "campus_id", "department_id", "status"],
                name="idx_student_profiles_scope",
            ),
            models.Index(
                fields=["tenant_id", "graduation_year"],
                name="idx_student_profiles_grad_year",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        clean_roll = (self.roll_number or "").strip()
        if not clean_roll:
            raise ValidationError({"roll_number": "Roll number cannot be blank."})
        self.roll_number = clean_roll
        if not (self.full_name or "").strip():
            raise ValidationError({"full_name": "Student full name cannot be blank."})
        if self.status not in StudentProfileStatus.values:
            raise ValidationError({"status": f"Invalid status '{self.status}'."})
        validate_student_email(self.email)
        validate_student_phone(self.phone)
        normalize_text_field(self.program, field_name="program", max_length=100)
        validate_optional_int_bound(
            self.current_semester, field_name="current_semester", min_value=1
        )
        validate_optional_int_bound(
            self.graduation_year,
            field_name="graduation_year",
            min_value=1950,
            max_value=2100,
        )

    def __str__(self) -> str:
        return f"{self.roll_number} - {self.full_name}"


# ---------------------------------------------------------------------------
# §5.3: Unified ResearchProject Foundation (Preserved from Phase-4 M4.1)
# ---------------------------------------------------------------------------


class ResearchProject(TenantScopedModel):
    """Unified Tier-3 research, student & innovation project entity (DD §5.3)."""

    requires_platform_admin_db = False
    allow_platform_admin_read = False

    campus_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    department_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    project_code: models.CharField[str, str] = models.CharField(max_length=48)
    title: models.CharField[str, str] = models.CharField(max_length=255)
    description: models.TextField[str, str] = models.TextField(default="", blank=True)
    project_type: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=ResearchProjectType.choices,
    )
    principal_investigator_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    created_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    start_date: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    expected_end_date: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    actual_end_date: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=ResearchProjectStatus.choices,
        default=ResearchProjectStatus.DRAFT,
    )
    outcome_summary: models.TextField[str, str] = models.TextField(
        default="", blank=True
    )

    class Meta:
        db_table = "research_projects"
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_research_projects_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "project_code"],
                name="uq_projects_tenant_code",
            ),
            models.UniqueConstraint(
                F("tenant_id"),
                Lower(Trim("project_code")),
                name="uq_projects_tenant_code_lower",
            ),
            models.CheckConstraint(
                condition=Q(project_type__in=ResearchProjectType.values),
                name="chk_research_projects_type",
            ),
            models.CheckConstraint(
                condition=Q(status__in=ResearchProjectStatus.values),
                name="chk_research_projects_status",
            ),
            models.CheckConstraint(
                condition=(
                    Q(expected_end_date__isnull=True)
                    | Q(start_date__isnull=True)
                    | Q(expected_end_date__gte=F("start_date"))
                ),
                name="chk_research_projects_dates",
            ),
        ]
        indexes = [
            models.Index(
                fields=[
                    "tenant_id",
                    "campus_id",
                    "department_id",
                    "project_type",
                    "status",
                ],
                name="idx_projects_scope",
            ),
            models.Index(
                fields=["tenant_id", "principal_investigator_id"],
                name="idx_projects_pi",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        clean_code = (self.project_code or "").strip()
        if not clean_code:
            raise ValidationError({"project_code": "Project code cannot be blank."})
        self.project_code = clean_code
        if not (self.title or "").strip():
            raise ValidationError({"title": "Project title cannot be blank."})
        if self.project_type not in ResearchProjectType.values:
            raise ValidationError(
                {"project_type": f"Invalid project_type '{self.project_type}'."}
            )
        if self.status not in ResearchProjectStatus.values:
            raise ValidationError({"status": f"Invalid status '{self.status}'."})
        if (
            self.start_date is not None
            and self.expected_end_date is not None
            and self.expected_end_date < self.start_date
        ):
            raise ValidationError(
                {
                    "expected_end_date": (
                        "Expected end date cannot be earlier than start date."
                    )
                }
            )

    def __str__(self) -> str:
        return f"{self.project_code} - {self.title}"


# ---------------------------------------------------------------------------
# §5.4 - §5.7: Project Teams, Guides, Milestones & Immutable Status History
# ---------------------------------------------------------------------------


class ResearchProjectMember(TenantBaseModel):
    """Associates staff (membership_id) OR student (student_profile_id) w/ project."""

    research_project_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    student_profile_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    member_role: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=ProjectMemberRole.choices,
        default=ProjectMemberRole.TEAM_MEMBER,
    )
    joined_at: models.DateField[date, date] = models.DateField(
        default=timezone.localdate
    )
    is_active: models.BooleanField[bool, bool] = models.BooleanField(default=True)

    class Meta:
        base_manager_name = "objects"
        db_table = "research_project_members"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "research_project_id", "membership_id"],
                condition=Q(membership_id__isnull=False),
                name="uq_proj_members_staff",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "research_project_id", "student_profile_id"],
                condition=Q(student_profile_id__isnull=False),
                name="uq_proj_members_student",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        Q(membership_id__isnull=False)
                        & Q(student_profile_id__isnull=True)
                    )
                    | (
                        Q(membership_id__isnull=True)
                        & Q(student_profile_id__isnull=False)
                    )
                ),
                name="chk_project_member_participant",
            ),
            models.CheckConstraint(
                condition=Q(member_role__in=ProjectMemberRole.values),
                name="chk_proj_members_role",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "research_project_id"],
                name="idx_proj_members_proj",
            ),
            models.Index(
                fields=["tenant_id", "student_profile_id"],
                name="idx_proj_members_student",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        has_staff = self.membership_id is not None
        has_student = self.student_profile_id is not None
        if has_staff == has_student:
            raise ValidationError(
                "Provide exactly one of membership_id or student_profile_id."
            )
        if self.member_role not in ProjectMemberRole.values:
            raise ValidationError(
                {"member_role": f"Invalid member_role '{self.member_role}'."}
            )

    def __str__(self) -> str:
        participant = self.membership_id or self.student_profile_id
        return f"ProjectMember {self.research_project_id} -> {participant}"


class ProjectGuide(TenantBaseModel):
    """Faculty guide / co-guide allocation with approval provenance (DD §5.5)."""

    research_project_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    guide_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    guide_role: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=GuideRole.choices,
        default=GuideRole.PRIMARY_GUIDE,
    )
    assigned_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    assigned_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now
    )
    is_active: models.BooleanField[bool, bool] = models.BooleanField(default=True)

    class Meta:
        base_manager_name = "objects"
        db_table = "project_guides"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "research_project_id", "guide_membership_id"],
                name="uq_project_guides_proj_member",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "research_project_id"],
                condition=Q(guide_role=GuideRole.PRIMARY_GUIDE, is_active=True),
                name="uq_project_guides_active_primary",
            ),
            models.CheckConstraint(
                condition=Q(guide_role__in=GuideRole.values),
                name="chk_project_guides_role",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "guide_membership_id"],
                name="idx_project_guides_member",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.guide_role not in GuideRole.values:
            raise ValidationError(
                {"guide_role": f"Invalid guide_role '{self.guide_role}'."}
            )

    def __str__(self) -> str:
        return (
            f"Guide {self.guide_membership_id} ({self.guide_role}) "
            f"on {self.research_project_id}"
        )


class ResearchMilestone(TenantScopedModel):
    """Project deliverable milestone and deadline tracker (DD §5.6)."""

    research_project_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    title: models.CharField[str, str] = models.CharField(max_length=180)
    description: models.TextField[str, str] = models.TextField(default="", blank=True)
    due_date: models.DateField[date, date] = models.DateField()
    completed_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=ResearchMilestoneStatus.choices,
        default=ResearchMilestoneStatus.PENDING,
    )
    sort_order: models.IntegerField[int, int] = models.IntegerField(default=0)

    class Meta:
        base_manager_name = "objects"
        db_table = "research_milestones"
        ordering = ("sort_order", "due_date", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_research_milestones_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "research_project_id", "id"],
                name="uq_research_milestones_tenant_proj_id",
            ),
            models.CheckConstraint(
                condition=Q(status__in=ResearchMilestoneStatus.values),
                name="chk_research_milestones_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "status", "due_date"],
                name="idx_research_milestones_due",
            ),
            models.Index(
                fields=["tenant_id", "research_project_id"],
                name="idx_research_milestones_proj",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if not (self.title or "").strip():
            raise ValidationError({"title": "Milestone title cannot be blank."})
        if self.status not in ResearchMilestoneStatus.values:
            raise ValidationError({"status": f"Invalid status '{self.status}'."})

    def __str__(self) -> str:
        return f"{self.title} ({self.status})"


class ProjectStatusHistory(TenantBaseModel):
    """Strictly immutable, append-only project status transition log (DD §5.7)."""

    research_project_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    from_status: models.CharField[str | None, str | None] = models.CharField(  # noqa: DJ001
        max_length=24,
        choices=ResearchProjectStatus.choices,
        null=True,
        blank=True,
    )
    to_status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=ResearchProjectStatus.choices,
    )
    changed_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    remarks: models.TextField[str, str] = models.TextField(default="", blank=True)
    changed_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now
    )

    objects = AppendOnlyTenantManager()

    class Meta:
        base_manager_name = "objects"
        db_table = "project_status_history"
        ordering = ("-changed_at", "id")
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(from_status__isnull=True)
                    | Q(from_status__in=ResearchProjectStatus.values)
                ),
                name="chk_proj_status_hist_from",
            ),
            models.CheckConstraint(
                condition=Q(to_status__in=ResearchProjectStatus.values),
                name="chk_proj_status_hist_to",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "research_project_id", "-changed_at"],
                name="idx_proj_status_hist_proj",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if (
            self.from_status is not None
            and self.from_status not in ResearchProjectStatus.values
        ):
            raise ValidationError(
                {"from_status": f"Invalid from_status '{self.from_status}'."}
            )
        if self.to_status not in ResearchProjectStatus.values:
            raise ValidationError(
                {"to_status": f"Invalid to_status '{self.to_status}'."}
            )

    def save(self, *args: Any, **kwargs: Any) -> None:
        _check_append_only_save(self, *args, **kwargs)
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        return _raise_append_only_delete(self.__class__)

    def __str__(self) -> str:
        prev = self.from_status or "NONE"
        return f"Project {self.research_project_id}: {prev} -> {self.to_status}"


# ---------------------------------------------------------------------------
# §5.8 - §5.9: Research Funding & Immutable Financial Ledger
# ---------------------------------------------------------------------------


class ResearchFunding(TenantCreatedModel):
    """Grant/budget allocation records for research projects in paise (DD §5.8)."""

    research_project_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    funding_agency: models.CharField[str, str] = models.CharField(max_length=180)
    source_type: models.CharField[str, str] = models.CharField(
        max_length=32, choices=FundingSourceType.choices
    )
    sanction_reference: models.CharField[str, str] = models.CharField(
        max_length=100, default="", blank=True
    )
    sanctioned_date: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    allocated_amount_paise: models.BigIntegerField[int, int] = models.BigIntegerField()
    currency: models.CharField[str, str] = models.CharField(max_length=3, default="INR")
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=ResearchFundingStatus.choices,
        default=ResearchFundingStatus.SANCTIONED,
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "research_funding"
        ordering = ("-created_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_research_funding_tenant_id_id",
            ),
            models.CheckConstraint(
                condition=Q(allocated_amount_paise__gte=0),
                name="chk_research_funding_alloc_nonneg",
            ),
            models.CheckConstraint(
                condition=Q(source_type__in=FundingSourceType.values),
                name="chk_research_funding_source",
            ),
            models.CheckConstraint(
                condition=Q(status__in=ResearchFundingStatus.values),
                name="chk_research_funding_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "research_project_id", "status"],
                name="idx_research_funding_proj_status",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if not (self.funding_agency or "").strip():
            raise ValidationError(
                {"funding_agency": "Funding agency name cannot be blank."}
            )
        if self.source_type not in FundingSourceType.values:
            raise ValidationError(
                {"source_type": f"Invalid source_type '{self.source_type}'."}
            )
        if self.status not in ResearchFundingStatus.values:
            raise ValidationError({"status": f"Invalid status '{self.status}'."})
        if (
            self.allocated_amount_paise is None
            or isinstance(self.allocated_amount_paise, bool)
            or not isinstance(self.allocated_amount_paise, int)
        ):
            raise ValidationError(
                {
                    "allocated_amount_paise": (
                        "allocated_amount_paise must be an integer in paise."
                    )
                }
            )
        if self.allocated_amount_paise < 0:
            raise ValidationError(
                {
                    "allocated_amount_paise": (
                        "Allocated amount in paise cannot be negative."
                    )
                }
            )
        clean_currency = (self.currency or "").strip().upper()
        if len(clean_currency) != 3 or not clean_currency.isalpha():
            raise ValidationError(
                {"currency": "Currency must be a 3-letter ISO-4217 code."}
            )

    def __str__(self) -> str:
        return f"{self.funding_agency} ({self.allocated_amount_paise} paise)"


class FundingTransaction(TenantCreatedModel):
    """Strictly immutable grant disbursement/expenditure/refund ledger (DD §5.9)."""

    research_funding_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    transaction_type: models.CharField[str, str] = models.CharField(
        max_length=20, choices=FundingTransactionType.choices
    )
    budget_head: models.CharField[str, str] = models.CharField(
        max_length=64, default="GENERAL"
    )
    amount_paise: models.BigIntegerField[int, int] = models.BigIntegerField()
    transaction_date: models.DateField[date, date] = models.DateField()
    voucher_reference: models.CharField[str, str] = models.CharField(
        max_length=100, default="", blank=True
    )
    description: models.TextField[str, str] = models.TextField(default="", blank=True)
    recorded_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )

    objects = AppendOnlyTenantManager()

    class Meta:
        base_manager_name = "objects"
        db_table = "funding_transactions"
        ordering = ("-transaction_date", "-created_at", "id")
        constraints = [
            models.CheckConstraint(
                condition=Q(amount_paise__gt=0),
                name="chk_funding_tx_amount_pos",
            ),
            models.CheckConstraint(
                condition=Q(transaction_type__in=FundingTransactionType.values),
                name="chk_funding_tx_type",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "research_funding_id", "-transaction_date"],
                name="idx_funding_tx_grant_date",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.transaction_type not in FundingTransactionType.values:
            raise ValidationError(
                {
                    "transaction_type": (
                        f"Invalid transaction_type '{self.transaction_type}'."
                    )
                }
            )
        if not (self.budget_head or "").strip():
            raise ValidationError({"budget_head": "Budget head cannot be blank."})
        if (
            self.amount_paise is None
            or isinstance(self.amount_paise, bool)
            or not isinstance(self.amount_paise, int)
        ):
            raise ValidationError(
                {"amount_paise": "amount_paise must be an integer in paise."}
            )
        if self.amount_paise <= 0:
            raise ValidationError(
                {"amount_paise": "Transaction amount must exceed zero paise."}
            )

    def save(self, *args: Any, **kwargs: Any) -> None:
        _check_append_only_save(self, *args, **kwargs)
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        return _raise_append_only_delete(self.__class__)

    def __str__(self) -> str:
        return (
            f"{self.transaction_type} {self.amount_paise} paise "
            f"on {self.research_funding_id}"
        )


# ---------------------------------------------------------------------------
# §5.10 - §5.12: Publications, Ordered Authors & Patents
# ---------------------------------------------------------------------------


class Publication(TenantScopedModel):
    """Academic publication metadata with institutional verification (DD §5.10)."""

    campus_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    department_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    research_project_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    title: models.CharField[str, str] = models.CharField(max_length=300)
    publication_type: models.CharField[str, str] = models.CharField(
        max_length=24, choices=PublicationType.choices
    )
    venue_name: models.CharField[str, str] = models.CharField(max_length=220)
    indexing: models.CharField[str, str] = models.CharField(
        max_length=80, default="", blank=True
    )
    doi: models.CharField[str, str] = models.CharField(
        max_length=120, default="", blank=True
    )
    publication_year: models.IntegerField[int, int] = models.IntegerField()
    published_date: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    verification_status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=VerificationStatus.choices,
        default=VerificationStatus.SUBMITTED,
    )
    verified_by_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    verified_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )
    created_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "publications"
        ordering = ("-publication_year", "-created_at")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_publications_tenant_id_id",
            ),
            models.UniqueConstraint(
                F("tenant_id"),
                Lower(Trim("doi")),
                condition=~Q(Exact(Trim("doi"), Value(""))),
                name="uq_publications_tenant_doi_lower",
            ),
            models.CheckConstraint(
                condition=Q(publication_type__in=PublicationType.values),
                name="chk_publications_type",
            ),
            models.CheckConstraint(
                condition=Q(verification_status__in=VerificationStatus.values),
                name="chk_publications_ver_status",
            ),
            models.CheckConstraint(
                condition=Q(publication_year__gte=1900, publication_year__lte=2100),
                name="chk_publications_year_bounds",
            ),
        ]
        indexes = [
            models.Index(
                fields=[
                    "tenant_id",
                    "department_id",
                    "publication_year",
                    "verification_status",
                ],
                name="idx_publications_dept_year",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        self.title = normalize_text_field(
            self.title, field_name="title", max_length=300, required=True
        )
        self.venue_name = normalize_text_field(
            self.venue_name, field_name="venue_name", max_length=220, required=True
        )
        self.indexing = normalize_text_field(
            self.indexing, field_name="indexing", max_length=80, required=False
        )
        self.doi = normalize_text_field(
            self.doi, field_name="doi", max_length=120, required=False
        )
        if self.publication_type not in PublicationType.values:
            raise ValidationError(
                {
                    "publication_type": (
                        f"Invalid publication_type '{self.publication_type}'."
                    )
                }
            )
        if self.verification_status not in VerificationStatus.values:
            raise ValidationError(
                {
                    "verification_status": (
                        f"Invalid verification_status '{self.verification_status}'."
                    )
                }
            )
        if (
            self.publication_year is None
            or isinstance(self.publication_year, bool)
            or not 1900 <= self.publication_year <= 2100
        ):
            raise ValidationError(
                {
                    "publication_year": (
                        "publication_year must be an integer between 1900 and 2100."
                    )
                }
            )

    def __str__(self) -> str:
        return f"{self.title} ({self.publication_year})"


class PublicationAuthor(TenantBaseModel):
    """Ordered relational authorship entry per publication (DD §5.11)."""

    publication_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    student_profile_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    external_author_name: models.CharField[str, str] = models.CharField(
        max_length=150, default="", blank=True
    )
    author_order: models.IntegerField[int, int] = models.IntegerField()
    is_corresponding: models.BooleanField[bool, bool] = models.BooleanField(
        default=False
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "publication_authors"
        ordering = ("author_order", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "publication_id", "author_order"],
                name="uq_pub_authors_order",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "publication_id", "membership_id"],
                condition=Q(membership_id__isnull=False),
                name="uq_pub_authors_member",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "publication_id", "student_profile_id"],
                condition=Q(student_profile_id__isnull=False),
                name="uq_pub_authors_student",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "publication_id"],
                condition=Q(is_corresponding=True),
                name="uq_pub_authors_corresponding",
            ),
            models.CheckConstraint(
                condition=~(
                    Q(membership_id__isnull=False) & Q(student_profile_id__isnull=False)
                ),
                name="chk_pub_authors_single_internal",
            ),
            models.CheckConstraint(
                condition=Q(author_order__gte=1),
                name="chk_pub_authors_order_pos",
            ),
            models.CheckConstraint(
                condition=(
                    Q(membership_id__isnull=False)
                    | Q(student_profile_id__isnull=False)
                    | ~Q(external_author_name="")
                ),
                name="chk_pub_authors_identity_present",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        membership_id__isnull=False,
                        student_profile_id__isnull=True,
                        external_author_name="",
                    )
                    | Q(
                        membership_id__isnull=True,
                        student_profile_id__isnull=False,
                        external_author_name="",
                    )
                    | (
                        Q(membership_id__isnull=True, student_profile_id__isnull=True)
                        & ~Q(Exact(Trim("external_author_name"), Value("")))
                    )
                ),
                name="chk_pub_authors_exact_one_identity",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "publication_id"],
                name="idx_pub_authors_pub",
            ),
            models.Index(
                fields=["tenant_id", "membership_id"],
                name="idx_pub_authors_member",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        self.external_author_name = normalize_text_field(
            self.external_author_name,
            field_name="external_author_name",
            max_length=150,
            required=False,
        )
        identity_count = (
            int(self.membership_id is not None)
            + int(self.student_profile_id is not None)
            + int(bool(self.external_author_name))
        )
        if identity_count != 1:
            raise ValidationError(
                "Author row must specify exactly one of membership_id, "
                "student_profile_id, or external_author_name."
            )
        if self.author_order is None or self.author_order < 1:
            raise ValidationError({"author_order": "author_order must be at least 1."})

    def __str__(self) -> str:
        return f"Pub {self.publication_id} author #{self.author_order}"


class Patent(TenantScopedModel):
    """Institutional IP / patent filing and grant record (DD §5.12)."""

    campus_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    department_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    research_project_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    title: models.CharField[str, str] = models.CharField(max_length=255)
    application_number: models.CharField[str, str] = models.CharField(max_length=80)
    patent_number: models.CharField[str, str] = models.CharField(
        max_length=80, default="", blank=True
    )
    jurisdiction: models.CharField[str, str] = models.CharField(
        max_length=40, default="IN"
    )
    filing_date: models.DateField[date, date] = models.DateField()
    grant_date: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=PatentStatus.choices,
        default=PatentStatus.FILED,
    )
    verification_status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=VerificationStatus.choices,
        default=VerificationStatus.SUBMITTED,
    )
    lead_inventor_membership_id: models.UUIDField[
        uuid.UUID | None, uuid.UUID | None
    ] = models.UUIDField(null=True, blank=True)
    verified_by_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    verified_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )
    created_by_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    document_file_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "patents"
        ordering = ("-filing_date", "-created_at")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_patents_tenant_id_id",
            ),
            models.UniqueConstraint(
                F("tenant_id"),
                Upper(Trim("jurisdiction")),
                Upper(Trim("application_number")),
                name="uq_patents_tenant_jur_app_num",
            ),
            models.CheckConstraint(
                condition=Q(status__in=PatentStatus.values),
                name="chk_patents_status",
            ),
            models.CheckConstraint(
                condition=Q(verification_status__in=VerificationStatus.values),
                name="chk_patents_ver_status",
            ),
            models.CheckConstraint(
                condition=(
                    Q(grant_date__isnull=True) | Q(grant_date__gte=F("filing_date"))
                ),
                name="chk_patents_grant_after_filing",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "department_id", "status"],
                name="idx_patents_dept_status",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        self.title = normalize_text_field(
            self.title, field_name="title", max_length=255, required=True
        )
        self.application_number = normalize_text_field(
            self.application_number,
            field_name="application_number",
            max_length=80,
            required=True,
        )
        self.patent_number = normalize_text_field(
            self.patent_number,
            field_name="patent_number",
            max_length=80,
            required=False,
        )
        self.jurisdiction = normalize_text_field(
            self.jurisdiction, field_name="jurisdiction", max_length=40, required=True
        )
        if self.status not in PatentStatus.values:
            raise ValidationError({"status": f"Invalid status '{self.status}'."})
        if self.verification_status not in VerificationStatus.values:
            raise ValidationError(
                {
                    "verification_status": (
                        f"Invalid verification_status '{self.verification_status}'."
                    )
                }
            )
        if (
            self.filing_date is not None
            and self.grant_date is not None
            and self.grant_date < self.filing_date
        ):
            raise ValidationError(
                {"grant_date": "Grant date cannot precede filing date."}
            )

    def __str__(self) -> str:
        return f"{self.application_number} - {self.title}"


# ---------------------------------------------------------------------------
# §5.13 - §5.15: Innovation, Prototypes & Project Documents
# ---------------------------------------------------------------------------


class InnovationProject(TenantScopedModel):
    """1:1 TRL & incubation extension for INNOVATION research_projects (DD §5.13)."""

    research_project_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    problem_statement: models.TextField[str, str] = models.TextField(
        default="", blank=True
    )
    trl_level: models.IntegerField[int, int] = models.IntegerField(default=1)
    incubation_stage: models.CharField[str, str] = models.CharField(
        max_length=32,
        choices=IncubationStage.choices,
        default=IncubationStage.IDEATION,
    )
    target_sector: models.CharField[str, str] = models.CharField(
        max_length=100, default="", blank=True
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "innovation_projects"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "research_project_id"],
                name="uq_innovation_projects_tenant_proj",
            ),
            models.CheckConstraint(
                condition=Q(trl_level__gte=1, trl_level__lte=9),
                name="chk_innovation_projects_trl",
            ),
            models.CheckConstraint(
                condition=Q(incubation_stage__in=IncubationStage.values),
                name="chk_innovation_projects_stage",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "trl_level"],
                name="idx_innovation_projects_trl",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if (
            self.trl_level is None
            or isinstance(self.trl_level, bool)
            or not 1 <= self.trl_level <= 9
        ):
            raise ValidationError(
                {"trl_level": "TRL level must be an integer between 1 and 9."}
            )
        if self.incubation_stage not in IncubationStage.values:
            raise ValidationError(
                {
                    "incubation_stage": (
                        f"Invalid incubation_stage '{self.incubation_stage}'."
                    )
                }
            )

    def __str__(self) -> str:
        return (
            f"Innovation({self.research_project_id}) "
            f"TRL-{self.trl_level} [{self.incubation_stage}]"
        )


class PrototypeRecord(TenantScopedModel):
    """Iterative hardware/software prototype builds under INNOVATION projects."""

    research_project_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    name: models.CharField[str, str] = models.CharField(max_length=160)
    version_label: models.CharField[str, str] = models.CharField(
        max_length=32, default="v1.0"
    )
    description: models.TextField[str, str] = models.TextField(default="", blank=True)
    demonstration_date: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=PrototypeStatus.choices,
        default=PrototypeStatus.IN_BUILD,
    )
    photo_file_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "prototype_records"
        ordering = ("-created_at", "id")
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=PrototypeStatus.values),
                name="chk_prototype_records_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "research_project_id"],
                name="idx_prototype_records_proj",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        self.name = normalize_text_field(
            self.name, field_name="name", max_length=160, required=True
        )
        self.version_label = normalize_text_field(
            self.version_label, field_name="version_label", max_length=32, required=True
        )
        if self.status not in PrototypeStatus.values:
            raise ValidationError({"status": f"Invalid status '{self.status}'."})

    def __str__(self) -> str:
        return f"{self.name} ({self.version_label})"


class ProjectDocument(TenantCreatedModel):
    """Relational attachment links onto FileRecord S3 objects (DD §5.15)."""

    research_project_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    milestone_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    file_record_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    document_type: models.CharField[str, str] = models.CharField(
        max_length=32,
        choices=ProjectDocumentType.choices,
        default=ProjectDocumentType.REPORT,
    )
    title: models.CharField[str, str] = models.CharField(max_length=160)

    class Meta:
        base_manager_name = "objects"
        db_table = "project_documents"
        ordering = ("-created_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "research_project_id", "file_record_id"],
                name="uq_project_documents_proj_file",
            ),
            models.CheckConstraint(
                condition=Q(document_type__in=ProjectDocumentType.values),
                name="chk_project_documents_type",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "research_project_id"],
                name="idx_project_documents_proj",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if not (self.title or "").strip():
            raise ValidationError({"title": "Document title cannot be blank."})
        if self.document_type not in ProjectDocumentType.values:
            raise ValidationError(
                {"document_type": (f"Invalid document_type '{self.document_type}'.")}
            )

    def __str__(self) -> str:
        return f"{self.document_type}: {self.title}"
