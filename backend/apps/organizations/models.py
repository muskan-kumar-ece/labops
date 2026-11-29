"""Tenant governance and institutional hierarchy models (DATA_DICTIONARY §3.1-3.6)."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower

from apps.core.models import TenantCreatedModel, TenantScopedModel, UUID7Field
from apps.core.tenancy import active_tenant_id


class InstitutionType(models.TextChoices):
    """Canonical higher-education / research institution classifications."""

    ENGINEERING_COLLEGE = "ENGINEERING_COLLEGE", "Engineering College"
    POLYTECHNIC = "POLYTECHNIC", "Polytechnic"
    SCIENCE_COLLEGE = "SCIENCE_COLLEGE", "Science College"
    PRIVATE_UNIVERSITY = "PRIVATE_UNIVERSITY", "Private University"
    DEEMED_UNIVERSITY = "DEEMED_UNIVERSITY", "Deemed University"
    MULTI_CAMPUS_UNIVERSITY = "MULTI_CAMPUS_UNIVERSITY", "Multi-Campus University"
    RESEARCH_INSTITUTE = "RESEARCH_INSTITUTE", "Research Institute"
    OTHER = "OTHER", "Other"


class TenantStatus(models.TextChoices):
    """Tenant operational & subscription lifecycle states (GOV-005 aligned)."""

    PENDING_ACTIVATION = "PENDING_ACTIVATION", "Pending Activation"
    PILOT = "PILOT", "Pilot"
    ACTIVE = "ACTIVE", "Active"
    GRACE_PERIOD = "GRACE_PERIOD", "Grace Period (Read-Only)"
    EXPIRED_RESTRICTED = "EXPIRED_RESTRICTED", "Expired (Restricted)"
    SUSPENDED = "SUSPENDED", "Suspended"
    TERMINATED = "TERMINATED", "Terminated"


class OrgUnitStatus(models.TextChoices):
    """Activation state for campuses and departments."""

    ACTIVE = "ACTIVE", "Active"
    INACTIVE = "INACTIVE", "Inactive"


class ScopeLevel(models.TextChoices):
    """Institutional RBAC organizational visibility ceiling."""

    TENANT = "TENANT", "Institution-Wide"
    CAMPUS = "CAMPUS", "Campus-Scoped"
    DEPARTMENT = "DEPARTMENT", "Department-Scoped"
    OWNED_ONLY = "OWNED_ONLY", "Owned Records Only"


class MembershipStatus(models.TextChoices):
    """Lifecycle status for a user's institutional membership."""

    INVITED = "INVITED", "Invited"
    ACTIVE = "ACTIVE", "Active"
    SUSPENDED = "SUSPENDED", "Suspended"
    REVOKED = "REVOKED", "Revoked"


class InvitationStatus(models.TextChoices):
    """Invite-only onboarding token status."""

    PENDING = "PENDING", "Pending"
    ACCEPTED = "ACCEPTED", "Accepted"
    EXPIRED = "EXPIRED", "Expired"
    REVOKED = "REVOKED", "Revoked"


class InstitutionRelationshipType(models.TextChoices):
    """University/college affiliation metadata classifications (ADR-007)."""

    AFFILIATING_UNIVERSITY = "AFFILIATING_UNIVERSITY", "Affiliating University"
    AFFILIATED_COLLEGE = "AFFILIATED_COLLEGE", "Affiliated College"
    CONSTITUENT_INSTITUTE = "CONSTITUENT_INSTITUTE", "Constituent Institute"
    RESEARCH_CONSORTIUM = "RESEARCH_CONSORTIUM", "Research Consortium"


class InstitutionRelationshipStatus(models.TextChoices):
    """Lifecycle status of an institutional relationship record."""

    ACTIVE = "ACTIVE", "Active"
    INACTIVE = "INACTIVE", "Inactive"
    ENDED = "ENDED", "Ended"


class Tenant(models.Model):
    """Root institutional workspace entity (Tier 2 governance, ADR-005)."""

    requires_platform_admin_db = True

    id = UUID7Field(primary_key=True)
    name: models.CharField[str, str] = models.CharField(max_length=200)
    slug: models.CharField[str, str] = models.CharField(max_length=100)
    institution_type: models.CharField[str, str] = models.CharField(
        max_length=40,
        choices=InstitutionType.choices,
    )
    legal_name: models.CharField[str, str] = models.CharField(max_length=255)
    registration_identifier: models.CharField[str, str] = models.CharField(
        max_length=100, default="", blank=True
    )
    gstin: models.CharField[str | None, str | None] = models.CharField(  # noqa: DJ001
        max_length=15, null=True, blank=True
    )
    billing_email: models.EmailField[str, str] = models.EmailField(max_length=254)
    address: models.TextField[str, str] = models.TextField(default="", blank=True)
    state_code: models.CharField[str, str] = models.CharField(
        max_length=10, default="", blank=True
    )
    timezone: models.CharField[str, str] = models.CharField(
        max_length=64, default="Asia/Kolkata"
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=TenantStatus.choices,
        default=TenantStatus.PENDING_ACTIVATION,
    )
    created_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        auto_now_add=True
    )
    updated_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        db_table = "tenants"
        constraints = [
            models.UniqueConstraint(
                fields=["slug"],
                name="uq_tenants_slug",
            ),
            models.CheckConstraint(
                condition=Q(status__in=TenantStatus.values),
                name="chk_tenants_status",
            ),
            models.CheckConstraint(
                condition=Q(institution_type__in=InstitutionType.values),
                name="chk_tenants_type",
            ),
        ]
        indexes = [
            models.Index(fields=["status"], name="idx_tenants_status"),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.slug})"


class Campus(TenantScopedModel):
    """Institutional campus unit (Tier 3 tenant-scoped)."""

    name: models.CharField[str, str] = models.CharField(max_length=160)
    code: models.CharField[str, str] = models.CharField(max_length=32)
    address: models.TextField[str, str] = models.TextField(default="", blank=True)
    is_default: models.BooleanField[bool, bool] = models.BooleanField(default=False)
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=OrgUnitStatus.choices,
        default=OrgUnitStatus.ACTIVE,
    )

    class Meta:
        db_table = "campuses"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_campuses_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "code"],
                name="uq_campuses_tenant_code",
            ),
            models.CheckConstraint(
                condition=Q(status__in=OrgUnitStatus.values),
                name="chk_campuses_status",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant_id", "status"], name="idx_campuses_tenant"),
        ]

    def __str__(self) -> str:
        return f"{self.code} - {self.name}"


class Department(TenantScopedModel):
    """Academic/operational department strictly bound to a campus (ADR-006)."""

    campus_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    name: models.CharField[str, str] = models.CharField(max_length=160)
    code: models.CharField[str, str] = models.CharField(max_length=32)
    head_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=OrgUnitStatus.choices,
        default=OrgUnitStatus.ACTIVE,
    )

    class Meta:
        db_table = "departments"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "campus_id", "id"],
                name="uq_departments_tenant_campus_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_departments_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "campus_id", "code"],
                name="uq_departments_code",
            ),
            models.CheckConstraint(
                condition=Q(status__in=OrgUnitStatus.values),
                name="chk_departments_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "campus_id", "status"],
                name="idx_departments_tenant_campus",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.code} - {self.name}"


class Membership(TenantScopedModel):
    """Links global identity to tenant workspace with seat/scope tracking."""

    user: models.ForeignKey[object, object] = models.ForeignKey(
        "accounts.User",
        on_delete=models.RESTRICT,
        related_name="memberships",
        db_column="user_id",
    )
    employee_code: models.CharField[str | None, str | None] = models.CharField(  # noqa: DJ001
        max_length=64, null=True, blank=True
    )
    designation: models.CharField[str, str] = models.CharField(
        max_length=100, default="", blank=True
    )
    primary_campus_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    primary_department_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    scoped_campus_ids: models.JSONField[list[str], list[str]] = models.JSONField(
        default=list
    )
    scoped_department_ids: models.JSONField[list[str], list[str]] = models.JSONField(
        default=list
    )
    scope_level: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=ScopeLevel.choices,
        default=ScopeLevel.DEPARTMENT,
    )
    counts_toward_seat_limit: models.BooleanField[bool, bool] = models.BooleanField(
        default=True
    )
    permission_version: models.IntegerField[int, int] = models.IntegerField(default=1)
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=MembershipStatus.choices,
        default=MembershipStatus.ACTIVE,
    )
    joined_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )

    class Meta:
        db_table = "memberships"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_memberships_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "user"],
                name="uq_memberships_tenant_user",
            ),
            models.CheckConstraint(
                condition=Q(status__in=MembershipStatus.values),
                name="chk_memberships_status",
            ),
            models.CheckConstraint(
                condition=Q(scope_level__in=ScopeLevel.values),
                name="chk_memberships_scope",
            ),
            models.CheckConstraint(
                condition=(
                    Q(primary_department_id__isnull=True)
                    | Q(primary_campus_id__isnull=False)
                ),
                name="chk_memberships_dept_requires_campus",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "status"],
                name="idx_memberships_tenant_status",
            ),
            models.Index(
                fields=["user", "status"],
                name="idx_memberships_user",
            ),
        ]

    def __str__(self) -> str:
        return f"Membership {self.id} ({self.tenant_id})"

    def clean(self) -> None:
        super().clean()
        if self.primary_department_id is not None:
            if self.primary_campus_id is None:
                raise ValidationError(
                    "primary_campus_id is required when primary_department_id is set."
                )
            if (
                active_tenant_id() is not None
                and not Department.objects.filter(
                    id=self.primary_department_id,
                    campus_id=self.primary_campus_id,
                ).exists()
            ):
                raise ValidationError(
                    "primary_department_id must belong to primary_campus_id."
                )


class Invitation(TenantCreatedModel):
    """Invite-only onboarding token record (ADR-004, Tier 3)."""

    email: models.EmailField[str, str] = models.EmailField(max_length=254)
    full_name: models.CharField[str, str] = models.CharField(
        max_length=150, default="", blank=True
    )
    token_hash: models.CharField[str, str] = models.CharField(max_length=128)
    intended_role_ids: models.JSONField[list[str], list[str]] = models.JSONField(
        default=list
    )
    primary_campus_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    primary_department_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    invited_by_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=InvitationStatus.choices,
        default=InvitationStatus.PENDING,
    )
    expires_at: models.DateTimeField[datetime, datetime] = models.DateTimeField()
    accepted_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )

    class Meta:
        db_table = "invitations"
        constraints = [
            models.UniqueConstraint(
                fields=["token_hash"],
                name="uq_invitations_token_hash",
            ),
            models.CheckConstraint(
                condition=Q(status__in=InvitationStatus.values),
                name="chk_invitations_status",
            ),
            models.CheckConstraint(
                condition=Q(expires_at__gt=F("created_at")),
                name="chk_invitations_expiry",
            ),
        ]
        indexes = [
            models.Index(
                F("tenant_id"),
                Lower("email"),
                F("status"),
                name="idx_invitations_tenant_email",
            ),
        ]

    def __str__(self) -> str:
        return f"Invite {self.email} ({self.status})"


class InstitutionRelationship(TenantCreatedModel):
    """Metadata-only affiliation/consortium record without shared tenant data."""

    related_tenant: models.ForeignKey[Tenant | None, Tenant | None] = models.ForeignKey(
        Tenant,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="incoming_relationships",
        db_column="related_tenant_id",
    )
    related_institution_name: models.CharField[str, str] = models.CharField(
        max_length=255
    )
    relationship_type: models.CharField[str, str] = models.CharField(
        max_length=36,
        choices=InstitutionRelationshipType.choices,
    )
    effective_from: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    effective_to: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=InstitutionRelationshipStatus.choices,
        default=InstitutionRelationshipStatus.ACTIVE,
    )
    notes: models.TextField[str, str] = models.TextField(default="", blank=True)

    class Meta:
        db_table = "institution_relationships"
        constraints = [
            models.CheckConstraint(
                condition=Q(relationship_type__in=InstitutionRelationshipType.values),
                name="chk_inst_rel_type",
            ),
            models.CheckConstraint(
                condition=Q(status__in=InstitutionRelationshipStatus.values),
                name="chk_inst_rel_status",
            ),
            models.CheckConstraint(
                condition=(
                    Q(related_tenant__isnull=True) | ~Q(related_tenant=F("tenant_id"))
                ),
                name="chk_inst_rel_not_self",
            ),
            models.CheckConstraint(
                condition=(
                    Q(effective_to__isnull=True)
                    | Q(effective_from__isnull=True)
                    | Q(effective_to__gte=F("effective_from"))
                ),
                name="chk_inst_rel_dates",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant_id", "status"], name="idx_inst_rel_tenant"),
        ]

    def __str__(self) -> str:
        return f"{self.relationship_type}: {self.related_institution_name}"
