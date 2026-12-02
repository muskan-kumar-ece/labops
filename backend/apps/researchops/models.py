"""Minimal foundational ResearchProject model per GOV-036 (DATA_DICTIONARY §5.3).

IMPORTANT BOUNDARY (`GOV-036` `APPROVED` `2026-12-01`):
Only this minimal foundational model lands in Phase 4 so `apps.labops`
(`bookings`, `stock_transactions`) can enforce PostgreSQL composite foreign
keys `(tenant_id, research_project_id) -> research_projects(tenant_id, id)`.
Full ResearchOps workflows, UI routes, guides, profiles, milestones, funding,
publications, patents, and dashboards remain strictly deferred to Phase 5.
"""

from __future__ import annotations

import uuid
from datetime import date

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q

from apps.core.models import TenantScopedModel


class ResearchProjectType(models.TextChoices):
    """Unified ResearchOps project categories (ADR-008 / DATA_DICTIONARY §5.3)."""

    FACULTY_RESEARCH = "FACULTY_RESEARCH", "Faculty Research"
    STUDENT_PROJECT = "STUDENT_PROJECT", "Student Project"
    INNOVATION = "INNOVATION", "Innovation"


class ResearchProjectStatus(models.TextChoices):
    """Canonical lifecycle states for research_projects (DATA_DICTIONARY §5.3)."""

    DRAFT = "DRAFT", "Draft"
    PROPOSED = "PROPOSED", "Proposed"
    UNDER_REVIEW = "UNDER_REVIEW", "Under Review"
    APPROVED = "APPROVED", "Approved"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    ON_HOLD = "ON_HOLD", "On Hold"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"
    REJECTED = "REJECTED", "Rejected"


ACTIVE_RESEARCH_PROJECT_STATUSES: frozenset[str] = frozenset(
    {
        ResearchProjectStatus.APPROVED,
        ResearchProjectStatus.IN_PROGRESS,
        ResearchProjectStatus.ON_HOLD,
    }
)


class ResearchProject(TenantScopedModel):
    """Minimal foundational Tier-3 entity anchoring cross-module composite FKs."""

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
        if not (self.project_code or "").strip():
            raise ValidationError({"project_code": "Project code cannot be blank."})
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
