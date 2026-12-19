"""Canonical 13 P0 IndustryOps domain models (DATA_DICTIONARY.md §6.1-§6.13).

Stage C implements Django-native models, constraints, indexes, and append-only
ORM guards for `MouStatusHistory` without cross-module ORM imports. Database
composite FKs, PostgreSQL `FORCE RLS`, role privileges, and immutable SQL
triggers are applied separately in Stage D (`0002`).
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Any, NoReturn

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator, validate_email
from django.db import models
from django.db.models import F, Q, Value
from django.db.models.functions import Lower, Trim
from django.db.models.lookups import Exact
from django.utils import timezone

from apps.audit.models import AppendOnlyTenantManager, AppendOnlyViolationError
from apps.core.models import (
    TenantBaseModel,
    TenantCreatedModel,
    TenantScopedModel,
    extract_save_flags,
)
from apps.industryops.enums import (
    CollaborationOutcomeType,
    CompanyStatus,
    ExpertSessionStatus,
    IndustryVisitStatus,
    InteractionType,
    InternshipApplicationStatus,
    InternshipOpportunityStatus,
    InternshipSourceChannel,
    MouRenewalStatus,
    MouStatus,
    SponsoredProjectStatus,
    StudentInternshipStatus,
)

__all__ = [
    "CollaborationOutcome",
    "Company",
    "CompanyContact",
    "CompanyInteraction",
    "ExpertSession",
    "FacultyIndustryVisit",
    "IndustryDocument",
    "InternshipApplication",
    "InternshipOpportunity",
    "MouAgreement",
    "MouStatusHistory",
    "SponsoredProject",
    "StudentInternship",
]

_PHONE_ALLOWED_PATTERN = re.compile(r"^[0-9+\-\s()]+$")
_URL_VALIDATOR = URLValidator(schemes=["http", "https"])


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


def _normalize_text(
    value: object,
    *,
    field_name: str,
    max_length: int | None = None,
    required: bool = False,
) -> str:
    """Validate text string, strip whitespace, and enforce optional max length."""
    if value is None:
        if required:
            raise ValidationError({field_name: f"{field_name} cannot be blank."})
        return ""
    if not isinstance(value, str):
        raise ValidationError({field_name: f"{field_name} must be a text string."})
    cleaned = value.strip()
    if required and not cleaned:
        raise ValidationError({field_name: f"{field_name} cannot be blank."})
    if max_length is not None and len(cleaned) > max_length:
        raise ValidationError(
            {field_name: f"{field_name} must not exceed {max_length} characters."}
        )
    return cleaned


def _validate_optional_http_url(value: object, *, field_name: str) -> str:
    cleaned = _normalize_text(
        value, field_name=field_name, max_length=255, required=False
    )
    if not cleaned:
        return ""
    try:
        _URL_VALIDATOR(cleaned)
    except ValidationError as exc:
        raise ValidationError(
            {field_name: f"{field_name} must be a valid http or https URL."}
        ) from exc
    return cleaned


def _validate_optional_email(value: object) -> str:
    cleaned = _normalize_text(
        value, field_name="email", max_length=254, required=False
    ).lower()
    if not cleaned:
        return ""
    try:
        validate_email(cleaned)
    except ValidationError as exc:
        raise ValidationError(
            {"email": "Enter a valid corporate email address."}
        ) from exc
    return cleaned


def _validate_optional_phone(value: object) -> str:
    cleaned = _normalize_text(value, field_name="phone", max_length=24, required=False)
    if not cleaned:
        return ""
    if not _PHONE_ALLOWED_PATTERN.fullmatch(cleaned):
        raise ValidationError({"phone": "Enter a valid corporate phone number."})
    digits = sum(ch.isdigit() for ch in cleaned)
    if digits < 6:
        raise ValidationError({"phone": "Phone number must contain at least 6 digits."})
    return cleaned


def _validate_int_bound(
    value: object,
    *,
    field_name: str,
    min_value: int,
    nullable: bool = False,
) -> int | None:
    if value is None:
        if nullable:
            return None
        raise ValidationError({field_name: f"{field_name} is required."})
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError({field_name: f"{field_name} must be an integer."})
    if value < min_value:
        raise ValidationError(
            {field_name: f"{field_name} must be at least {min_value}."}
        )
    return value


def _validate_choice(
    value: str, *, field_name: str, choices_cls: type[models.TextChoices]
) -> None:
    if value not in choices_cls.values:
        raise ValidationError({field_name: f"Invalid {field_name} '{value}'."})


def _validate_date_range(
    *,
    start_date: date | None,
    end_date: date | None,
    field_name: str = "end_date",
) -> None:
    if start_date is not None and end_date is not None and end_date < start_date:
        raise ValidationError(
            {field_name: f"{field_name} cannot be earlier than start_date."}
        )


# ---------------------------------------------------------------------------
# §6.1 - §6.3: Companies, Contacts & Interactions
# ---------------------------------------------------------------------------


class Company(TenantScopedModel):
    """Master registry of corporate & industry partners (DD §6.1, M6-PO-04)."""

    name: models.CharField[str, str] = models.CharField(max_length=200)
    industry_sector: models.CharField[str, str] = models.CharField(
        max_length=100, default="", blank=True
    )
    website: models.CharField[str, str] = models.CharField(
        max_length=255, default="", blank=True
    )
    city: models.CharField[str, str] = models.CharField(
        max_length=100, default="", blank=True
    )
    address: models.TextField[str, str] = models.TextField(default="", blank=True)
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=CompanyStatus.choices,
        default=CompanyStatus.ACTIVE,
    )
    owner_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "companies"
        ordering = ("name", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_companies_tenant_id_id",
            ),
            models.UniqueConstraint(
                F("tenant_id"),
                Lower(Trim("name")),
                name="uq_companies_tenant_name_lower",
            ),
            models.CheckConstraint(
                condition=Q(status__in=CompanyStatus.values),
                name="chk_companies_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "status", "name"],
                name="idx_companies_tenant_status",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        self.name = _normalize_text(
            self.name, field_name="name", max_length=200, required=True
        )
        self.industry_sector = _normalize_text(
            self.industry_sector, field_name="industry_sector", max_length=100
        )
        self.website = _validate_optional_http_url(self.website, field_name="website")
        self.city = _normalize_text(self.city, field_name="city", max_length=100)
        self.address = _normalize_text(self.address, field_name="address")
        _validate_choice(self.status, field_name="status", choices_cls=CompanyStatus)

    def __str__(self) -> str:
        return self.name


class CompanyContact(TenantScopedModel):
    """Non-login B2B contact record for an industry partner (DD §6.2, ADR-009)."""

    company_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    full_name: models.CharField[str, str] = models.CharField(max_length=150)
    designation: models.CharField[str, str] = models.CharField(
        max_length=100, default="", blank=True
    )
    department: models.CharField[str, str] = models.CharField(
        max_length=100, default="", blank=True
    )
    email: models.CharField[str, str] = models.CharField(
        max_length=254, default="", blank=True
    )
    phone: models.CharField[str, str] = models.CharField(
        max_length=24, default="", blank=True
    )
    is_primary: models.BooleanField[bool, bool] = models.BooleanField(default=False)
    is_active: models.BooleanField[bool, bool] = models.BooleanField(default=True)

    class Meta:
        base_manager_name = "objects"
        db_table = "company_contacts"
        ordering = ("-is_primary", "full_name", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_company_contacts_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "company_id"],
                condition=Q(is_primary=True, is_active=True),
                name="uq_company_contacts_primary",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "company_id", "is_primary"],
                name="idx_comp_contacts_primary",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        self.full_name = _normalize_text(
            self.full_name, field_name="full_name", max_length=150, required=True
        )
        self.designation = _normalize_text(
            self.designation, field_name="designation", max_length=100
        )
        self.department = _normalize_text(
            self.department, field_name="department", max_length=100
        )
        self.email = _validate_optional_email(self.email)
        self.phone = _validate_optional_phone(self.phone)
        if not self.is_active and self.is_primary:
            raise ValidationError(
                {"is_primary": "Inactive company contacts cannot be marked primary."}
            )

    def __str__(self) -> str:
        return self.full_name


class CompanyInteraction(TenantCreatedModel):
    """Create-only chronological interaction log with partner companies (DD §6.3)."""

    company_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    contact_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True
    )
    interaction_type: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=InteractionType.choices,
    )
    subject: models.CharField[str, str] = models.CharField(max_length=200)
    notes: models.TextField[str, str] = models.TextField(default="", blank=True)
    occurred_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now
    )
    logged_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()

    class Meta:
        base_manager_name = "objects"
        db_table = "company_interactions"
        ordering = ("-occurred_at", "-created_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_company_interactions_tenant_id_id",
            ),
            models.CheckConstraint(
                condition=Q(interaction_type__in=InteractionType.values),
                name="chk_company_interactions_type",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "company_id", "-occurred_at"],
                name="idx_comp_inter_company_occ",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        _validate_choice(
            self.interaction_type,
            field_name="interaction_type",
            choices_cls=InteractionType,
        )
        self.subject = _normalize_text(
            self.subject, field_name="subject", max_length=200, required=True
        )
        self.notes = _normalize_text(self.notes, field_name="notes")

    def __str__(self) -> str:
        return f"{self.interaction_type}: {self.subject}"


# ---------------------------------------------------------------------------
# §6.4 - §6.5: MoU Agreements & Immutable Status History
# ---------------------------------------------------------------------------


class MouAgreement(TenantScopedModel):
    """Memorandum of Understanding registry and validity tracking (DD §6.4)."""

    company_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    campus_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True
    )
    department_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    reference_number: models.CharField[str, str] = models.CharField(max_length=80)
    title: models.CharField[str, str] = models.CharField(max_length=220)
    scope_summary: models.TextField[str, str] = models.TextField(default="", blank=True)
    start_date: models.DateField[date, date] = models.DateField()
    end_date: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    renewal_status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=MouRenewalStatus.choices,
        default=MouRenewalStatus.NOT_STARTED,
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=MouStatus.choices,
        default=MouStatus.DRAFT,
    )
    signed_document_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    predecessor_mou_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    created_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "mou_agreements"
        ordering = ("-created_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_mou_agreements_tenant_id_id",
            ),
            models.UniqueConstraint(
                F("tenant_id"),
                Lower(Trim("reference_number")),
                name="uq_mou_tenant_ref_lower",
            ),
            models.CheckConstraint(
                condition=~Q(Exact(Trim("reference_number"), Value(""))),
                name="chk_mou_ref_nonblank",
            ),
            models.CheckConstraint(
                condition=Q(end_date__isnull=True) | Q(end_date__gte=F("start_date")),
                name="chk_mou_dates",
            ),
            models.CheckConstraint(
                condition=Q(renewal_status__in=MouRenewalStatus.values),
                name="chk_mou_renewal_status",
            ),
            models.CheckConstraint(
                condition=Q(status__in=MouStatus.values),
                name="chk_mou_status",
            ),
            models.CheckConstraint(
                condition=Q(department_id__isnull=True) | Q(campus_id__isnull=False),
                name="chk_mou_dept_requires_campus",
            ),
            models.CheckConstraint(
                condition=(
                    Q(predecessor_mou_id__isnull=True) | ~Q(predecessor_mou_id=F("id"))
                ),
                name="chk_mou_no_self_predecessor",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "predecessor_mou_id"],
                condition=Q(predecessor_mou_id__isnull=False),
                name="uq_mou_predecessor",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "end_date"],
                condition=Q(status__in=[MouStatus.ACTIVE, MouStatus.EXPIRING_SOON]),
                name="idx_mous_active_end_date",
            ),
            models.Index(
                fields=["tenant_id", "status", "end_date"],
                name="idx_mous_expiry",
            ),
            models.Index(
                fields=["tenant_id", "company_id"],
                name="idx_mous_company",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        self.reference_number = _normalize_text(
            self.reference_number,
            field_name="reference_number",
            max_length=80,
            required=True,
        )
        self.title = _normalize_text(
            self.title, field_name="title", max_length=220, required=True
        )
        self.scope_summary = _normalize_text(
            self.scope_summary, field_name="scope_summary"
        )
        _validate_choice(
            self.renewal_status,
            field_name="renewal_status",
            choices_cls=MouRenewalStatus,
        )
        _validate_choice(self.status, field_name="status", choices_cls=MouStatus)
        _validate_date_range(start_date=self.start_date, end_date=self.end_date)
        if self.department_id is not None and self.campus_id is None:
            raise ValidationError(
                {"campus_id": "Campus is required when department is specified."}
            )
        if self.predecessor_mou_id is not None and self.predecessor_mou_id == self.id:
            raise ValidationError(
                {
                    "predecessor_mou_id": (
                        "An MoU agreement cannot reference itself as its predecessor."
                    )
                }
            )

    def __str__(self) -> str:
        return f"{self.reference_number} - {self.title}"


class MouStatusHistory(TenantBaseModel):
    """Append-only MoU status transition trail (changed_at-only, DD §6.5)."""

    mou_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    from_status: models.CharField[str | None, str | None] = models.CharField(  # noqa: DJ001
        max_length=24,
        choices=MouStatus.choices,
        null=True,
        blank=True,
    )
    to_status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=MouStatus.choices,
    )
    changed_by_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    remarks: models.TextField[str, str] = models.TextField(default="", blank=True)
    changed_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now
    )

    objects = AppendOnlyTenantManager()

    class Meta:
        base_manager_name = "objects"
        db_table = "mou_status_history"
        ordering = ("-changed_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_mou_status_history_tenant_id_id",
            ),
            models.CheckConstraint(
                condition=Q(from_status__isnull=True)
                | Q(from_status__in=MouStatus.values),
                name="chk_mou_status_hist_from",
            ),
            models.CheckConstraint(
                condition=Q(to_status__in=MouStatus.values),
                name="chk_mou_status_hist_to",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "mou_id", "-changed_at"],
                name="idx_mou_status_hist_mou",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.from_status is not None and self.from_status not in MouStatus.values:
            raise ValidationError(
                {"from_status": f"Invalid from_status '{self.from_status}'."}
            )
        _validate_choice(self.to_status, field_name="to_status", choices_cls=MouStatus)
        self.remarks = _normalize_text(self.remarks, field_name="remarks")

    def save(self, *args: Any, **kwargs: Any) -> None:
        _check_append_only_save(self, *args, **kwargs)
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        return _raise_append_only_delete(self.__class__)

    def __str__(self) -> str:
        prev = self.from_status or "NONE"
        return f"MoU {self.mou_id}: {prev} -> {self.to_status}"


# ---------------------------------------------------------------------------
# §6.6 - §6.8: Officer-Managed Internships
# ---------------------------------------------------------------------------


class InternshipOpportunity(TenantScopedModel):
    """Officer-logged internship opening from a partner company (DD §6.6)."""

    company_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    mou_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True
    )
    department_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    title: models.CharField[str, str] = models.CharField(max_length=200)
    description: models.TextField[str, str] = models.TextField(default="", blank=True)
    openings_count: models.IntegerField[int, int] = models.IntegerField(default=1)
    stipend_paise: models.BigIntegerField[int | None, int | None] = (
        models.BigIntegerField(null=True, blank=True)
    )
    application_deadline: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    source_channel: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=InternshipSourceChannel.choices,
        default=InternshipSourceChannel.INTERNAL_OFFICER,
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=InternshipOpportunityStatus.choices,
        default=InternshipOpportunityStatus.OPEN,
    )
    created_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "internship_opportunities"
        ordering = ("-created_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_intern_opp_tenant_id_id",
            ),
            models.CheckConstraint(
                condition=Q(openings_count__gte=1),
                name="chk_intern_opp_openings_pos",
            ),
            models.CheckConstraint(
                condition=Q(stipend_paise__isnull=True) | Q(stipend_paise__gte=0),
                name="chk_intern_opp_stipend_nonneg",
            ),
            models.CheckConstraint(
                condition=Q(source_channel__in=InternshipSourceChannel.values),
                name="chk_intern_opp_channel",
            ),
            models.CheckConstraint(
                condition=Q(status__in=InternshipOpportunityStatus.values),
                name="chk_intern_opp_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "status", "application_deadline"],
                name="idx_intern_opp_status_dl",
            ),
            models.Index(
                fields=["tenant_id", "company_id"],
                name="idx_intern_opp_company",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        self.title = _normalize_text(
            self.title, field_name="title", max_length=200, required=True
        )
        self.description = _normalize_text(self.description, field_name="description")
        _validate_int_bound(
            self.openings_count, field_name="openings_count", min_value=1
        )
        _validate_int_bound(
            self.stipend_paise,
            field_name="stipend_paise",
            min_value=0,
            nullable=True,
        )
        _validate_choice(
            self.source_channel,
            field_name="source_channel",
            choices_cls=InternshipSourceChannel,
        )
        _validate_choice(
            self.status,
            field_name="status",
            choices_cls=InternshipOpportunityStatus,
        )

    def __str__(self) -> str:
        return self.title


class InternshipApplication(TenantScopedModel):
    """Officer-tracked student nomination against an internship opening (DD §6.7)."""

    opportunity_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    student_profile_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=InternshipApplicationStatus.choices,
        default=InternshipApplicationStatus.APPLIED,
    )
    applied_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now
    )
    recorded_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    # Free-text operational notes; M6.4 API, audit & notifications block student PII.
    notes: models.TextField[str, str] = models.TextField(default="", blank=True)

    class Meta:
        base_manager_name = "objects"
        db_table = "internship_applications"
        ordering = ("-applied_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_intern_app_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "opportunity_id", "student_profile_id"],
                name="uq_intern_app_opp_student",
            ),
            models.CheckConstraint(
                condition=Q(status__in=InternshipApplicationStatus.values),
                name="chk_intern_app_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "opportunity_id", "status"],
                name="idx_intern_app_opp_status",
            ),
            models.Index(
                fields=["tenant_id", "student_profile_id"],
                name="idx_intern_app_student",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        _validate_choice(
            self.status,
            field_name="status",
            choices_cls=InternshipApplicationStatus,
        )
        self.notes = _normalize_text(self.notes, field_name="notes")

    def __str__(self) -> str:
        return f"Application {self.student_profile_id} -> {self.opportunity_id}"


class StudentInternship(TenantScopedModel):
    """Active & completed student internship placement tracking (DD §6.8)."""

    student_profile_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    company_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    opportunity_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    application_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    faculty_mentor_membership_id: models.UUIDField[
        uuid.UUID | None, uuid.UUID | None
    ] = models.UUIDField(null=True, blank=True)
    role_title: models.CharField[str, str] = models.CharField(max_length=160)
    start_date: models.DateField[date, date] = models.DateField()
    end_date: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=StudentInternshipStatus.choices,
        default=StudentInternshipStatus.OFFERED,
    )
    converted_to_full_time: models.BooleanField[bool, bool] = models.BooleanField(
        default=False
    )
    certificate_file_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "student_internships"
        ordering = ("-start_date", "-created_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_student_internships_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "application_id"],
                condition=Q(application_id__isnull=False),
                name="uq_student_internships_application",
            ),
            models.CheckConstraint(
                condition=Q(end_date__isnull=True) | Q(end_date__gte=F("start_date")),
                name="chk_student_internships_dates",
            ),
            models.CheckConstraint(
                condition=Q(status__in=StudentInternshipStatus.values),
                name="chk_student_internships_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "company_id", "status"],
                name="idx_std_intern_comp_status",
            ),
            models.Index(
                fields=["tenant_id", "student_profile_id"],
                name="idx_std_intern_student",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        self.role_title = _normalize_text(
            self.role_title, field_name="role_title", max_length=160, required=True
        )
        _validate_choice(
            self.status,
            field_name="status",
            choices_cls=StudentInternshipStatus,
        )
        _validate_date_range(start_date=self.start_date, end_date=self.end_date)

    def __str__(self) -> str:
        return f"{self.role_title} ({self.student_profile_id})"


# ---------------------------------------------------------------------------
# §6.9 - §6.13: Visits, Sponsored Projects, Sessions, Outcomes & Documents
# ---------------------------------------------------------------------------


class FacultyIndustryVisit(TenantScopedModel):
    """Institutional industrial visit engagement record (DD §6.9)."""

    company_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    department_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    lead_faculty_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    visit_date: models.DateField[date, date] = models.DateField()
    purpose: models.CharField[str, str] = models.CharField(max_length=220)
    participant_count: models.IntegerField[int, int] = models.IntegerField(default=1)
    summary: models.TextField[str, str] = models.TextField(default="", blank=True)
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=IndustryVisitStatus.choices,
        default=IndustryVisitStatus.PLANNED,
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "faculty_industry_visits"
        ordering = ("-visit_date", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_faculty_visits_tenant_id_id",
            ),
            models.CheckConstraint(
                condition=Q(participant_count__gte=0),
                name="chk_visits_participants_nonneg",
            ),
            models.CheckConstraint(
                condition=Q(status__in=IndustryVisitStatus.values),
                name="chk_visits_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "company_id", "-visit_date"],
                name="idx_fac_visits_comp_date",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        self.purpose = _normalize_text(
            self.purpose, field_name="purpose", max_length=220, required=True
        )
        _validate_int_bound(
            self.participant_count, field_name="participant_count", min_value=0
        )
        self.summary = _normalize_text(self.summary, field_name="summary")
        _validate_choice(
            self.status, field_name="status", choices_cls=IndustryVisitStatus
        )

    def __str__(self) -> str:
        return f"Visit ({self.visit_date}): {self.purpose}"


class SponsoredProject(TenantScopedModel):
    """Corporate monetary sponsorship linked to ResearchOps (DD §6.10, M6-PO-05)."""

    company_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    mou_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True
    )
    research_project_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    campus_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True
    )
    department_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    title: models.CharField[str, str] = models.CharField(max_length=220)
    # Strictly positive tax-exclusive integer paise (no zero default; GOV-006).
    sponsorship_amount_paise: models.BigIntegerField[int, int] = (
        models.BigIntegerField()
    )
    start_date: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    end_date: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=SponsoredProjectStatus.choices,
        default=SponsoredProjectStatus.PROPOSED,
    )
    managed_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "sponsored_projects"
        ordering = ("-created_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_sponsored_projects_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "research_project_id"],
                condition=Q(research_project_id__isnull=False),
                name="uq_sponsored_research_project",
            ),
            models.CheckConstraint(
                condition=Q(sponsorship_amount_paise__gt=0),
                name="chk_sponsored_projects_amount_pos",
            ),
            models.CheckConstraint(
                condition=(
                    Q(end_date__isnull=True)
                    | Q(start_date__isnull=True)
                    | Q(end_date__gte=F("start_date"))
                ),
                name="chk_sponsored_projects_dates",
            ),
            models.CheckConstraint(
                condition=Q(status__in=SponsoredProjectStatus.values),
                name="chk_sponsored_projects_status",
            ),
            models.CheckConstraint(
                condition=Q(department_id__isnull=True) | Q(campus_id__isnull=False),
                name="chk_spon_proj_dept_requires_campus",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "company_id", "status"],
                name="idx_spon_proj_comp_status",
            ),
            models.Index(
                fields=["tenant_id", "research_project_id"],
                name="idx_spon_proj_res_proj",
            ),
            models.Index(
                fields=["tenant_id", "campus_id", "department_id", "status"],
                name="idx_spon_proj_org_scope",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        self.title = _normalize_text(
            self.title, field_name="title", max_length=220, required=True
        )
        _validate_int_bound(
            self.sponsorship_amount_paise,
            field_name="sponsorship_amount_paise",
            min_value=1,
        )
        _validate_choice(
            self.status,
            field_name="status",
            choices_cls=SponsoredProjectStatus,
        )
        _validate_date_range(start_date=self.start_date, end_date=self.end_date)
        if self.department_id is not None and self.campus_id is None:
            raise ValidationError(
                {"campus_id": "Campus is required when department is specified."}
            )

    def __str__(self) -> str:
        return self.title


class ExpertSession(TenantScopedModel):
    """Practitioner guest lecture or technical workshop record (DD §6.11)."""

    company_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    department_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    speaker_name: models.CharField[str, str] = models.CharField(max_length=150)
    speaker_designation: models.CharField[str, str] = models.CharField(
        max_length=120, default="", blank=True
    )
    topic: models.CharField[str, str] = models.CharField(max_length=220)
    session_date: models.DateTimeField[datetime, datetime] = models.DateTimeField()
    attendee_count: models.IntegerField[int, int] = models.IntegerField(default=0)
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=ExpertSessionStatus.choices,
        default=ExpertSessionStatus.SCHEDULED,
    )
    coordinator_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "expert_sessions"
        ordering = ("-session_date", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_expert_sessions_tenant_id_id",
            ),
            models.CheckConstraint(
                condition=Q(attendee_count__gte=0),
                name="chk_sessions_attendees_nonneg",
            ),
            models.CheckConstraint(
                condition=Q(status__in=ExpertSessionStatus.values),
                name="chk_expert_sessions_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "company_id", "-session_date"],
                name="idx_exp_sess_comp_date",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        self.speaker_name = _normalize_text(
            self.speaker_name, field_name="speaker_name", max_length=150, required=True
        )
        self.speaker_designation = _normalize_text(
            self.speaker_designation,
            field_name="speaker_designation",
            max_length=120,
        )
        self.topic = _normalize_text(
            self.topic, field_name="topic", max_length=220, required=True
        )
        _validate_int_bound(
            self.attendee_count, field_name="attendee_count", min_value=0
        )
        _validate_choice(
            self.status, field_name="status", choices_cls=ExpertSessionStatus
        )

    def __str__(self) -> str:
        return f"{self.topic} ({self.speaker_name})"


class CollaborationOutcome(TenantScopedModel):
    """Institutional outcomes linking partners to ResearchOps outputs (DD §6.12)."""

    company_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    sponsored_project_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    mou_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True
    )
    research_project_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    publication_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    patent_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True
    )
    campus_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True
    )
    department_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    outcome_type: models.CharField[str, str] = models.CharField(
        max_length=32,
        choices=CollaborationOutcomeType.choices,
    )
    title: models.CharField[str, str] = models.CharField(max_length=220)
    description: models.TextField[str, str] = models.TextField(default="", blank=True)
    achieved_date: models.DateField[date, date] = models.DateField()
    recorded_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "collaboration_outcomes"
        ordering = ("-achieved_date", "-created_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_collaboration_outcomes_tenant_id_id",
            ),
            models.CheckConstraint(
                condition=Q(outcome_type__in=CollaborationOutcomeType.values),
                name="chk_outcomes_type",
            ),
            models.CheckConstraint(
                condition=Q(department_id__isnull=True) | Q(campus_id__isnull=False),
                name="chk_outcomes_dept_requires_campus",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "company_id", "-achieved_date"],
                name="idx_outcomes_comp_achieved",
            ),
            models.Index(
                fields=["tenant_id", "research_project_id"],
                name="idx_outcomes_res_proj",
            ),
            models.Index(
                fields=["tenant_id", "campus_id", "department_id", "-achieved_date"],
                name="idx_outcomes_org_scope",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        _validate_choice(
            self.outcome_type,
            field_name="outcome_type",
            choices_cls=CollaborationOutcomeType,
        )
        self.title = _normalize_text(
            self.title, field_name="title", max_length=220, required=True
        )
        self.description = _normalize_text(self.description, field_name="description")
        if self.department_id is not None and self.campus_id is None:
            raise ValidationError(
                {"campus_id": "Campus is required when department is specified."}
            )

    def __str__(self) -> str:
        return f"{self.outcome_type}: {self.title}"


class IndustryDocument(TenantCreatedModel):
    """Create-only FileRecord link for companies, MoUs, or sponsorships (DD §6.13)."""

    company_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True
    )
    mou_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True
    )
    sponsored_project_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    file_record_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    title: models.CharField[str, str] = models.CharField(max_length=160)

    class Meta:
        base_manager_name = "objects"
        db_table = "industry_documents"
        ordering = ("-created_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_industry_documents_tenant_id_id",
            ),
            models.CheckConstraint(
                condition=(
                    Q(company_id__isnull=False)
                    | Q(mou_id__isnull=False)
                    | Q(sponsored_project_id__isnull=False)
                ),
                name="chk_industry_documents_target",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "company_id"],
                name="idx_industry_docs_company",
            ),
            models.Index(
                fields=["tenant_id", "mou_id"],
                name="idx_industry_docs_mou",
            ),
            models.Index(
                fields=["tenant_id", "sponsored_project_id"],
                name="idx_ind_docs_sponsored_proj",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if (
            self.company_id is None
            and self.mou_id is None
            and self.sponsored_project_id is None
        ):
            raise ValidationError(
                "At least one of company_id, mou_id, or "
                "sponsored_project_id is required."
            )
        self.title = _normalize_text(
            self.title, field_name="title", max_length=160, required=True
        )

    def __str__(self) -> str:
        return self.title
