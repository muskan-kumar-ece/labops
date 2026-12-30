"""SubscriptionPlan, Subscription & SubscriptionEntitlement models (DD §7.1-7.3)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from apps.core.exceptions import ValidationDomainError
from apps.core.models import UUID7Field
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from config.db_routers import is_platform_admin_db_context


class BillingInterval(models.TextChoices):
    """Contract billing cycle (annual institutionalized agreements in MVP)."""

    ANNUAL = "ANNUAL", "Annual"


class SubscriptionStatus(models.TextChoices):
    """Canonical non-destructive subscription lifecycle states (ADR-012 / GOV-005)."""

    PENDING_ACTIVATION = "PENDING_ACTIVATION", "Pending Activation"
    PILOT = "PILOT", "Pilot"
    ACTIVE = "ACTIVE", "Active"
    GRACE_PERIOD = "GRACE_PERIOD", "Grace Period (Restricted)"
    EXPIRED_RESTRICTED = "EXPIRED_RESTRICTED", "Expired (Read-Only + Exports)"
    CANCELLED = "CANCELLED", "Cancelled"


ACTIVE_LIKE_SUBSCRIPTION_STATUSES: tuple[str, ...] = (
    SubscriptionStatus.PENDING_ACTIVATION,
    SubscriptionStatus.PILOT,
    SubscriptionStatus.ACTIVE,
    SubscriptionStatus.GRACE_PERIOD,
)

WRITE_RESTRICTED_SUBSCRIPTION_STATUSES: frozenset[str] = frozenset(
    {
        SubscriptionStatus.PENDING_ACTIVATION,
        SubscriptionStatus.GRACE_PERIOD,
        SubscriptionStatus.EXPIRED_RESTRICTED,
        SubscriptionStatus.CANCELLED,
    }
)


class RenewalStatus(models.TextChoices):
    """Annual renewal workflow tracking marker."""

    UPCOMING = "UPCOMING", "Upcoming"
    INVOICE_ISSUED = "INVOICE_ISSUED", "Invoice Issued"
    RENEWED = "RENEWED", "Renewed"
    NOT_RENEWING = "NOT_RENEWING", "Not Renewing"


class EntitlementKey(models.TextChoices):
    """Canonical resource capacity keys including GOV-004 split project caps."""

    MAX_CAMPUSES = "max_campuses", "Max Campuses"
    MAX_LABORATORIES = "max_laboratories", "Max Laboratories"
    MAX_ASSETS = "max_assets", "Max Assets"
    MAX_STAFF_USERS = "max_staff_users", "Max Staff Users"
    MAX_STUDENT_PROFILES = "max_student_profiles", "Max Student Profiles"
    MAX_RESEARCH_PROJECTS = "max_research_projects", "Max Faculty Research Projects"
    MAX_STUDENT_PROJECTS = "max_student_projects", "Max Student Projects"
    MAX_INNOVATION_PROJECTS = "max_innovation_projects", "Max Innovation Projects"
    MAX_COMPANIES = "max_companies", "Max Industry Companies"
    MAX_STORAGE_BYTES = "max_storage_bytes", "Max Storage Bytes"


class EntitlementSource(models.TextChoices):
    """Provenance classification for SubscriptionEntitlement records (G4-Q7)."""

    PLAN_DEFAULT = "PLAN_DEFAULT", "Plan Default"
    TENANT_OVERRIDE = "TENANT_OVERRIDE", "Tenant Override"
    LEGACY_UNKNOWN = "LEGACY_UNKNOWN", "Legacy Unknown"


class SubscriptionPlanManager(models.Manager["SubscriptionPlan"]):
    """Route plan reads to platform_admin inside platform_admin_db_context()."""

    def get_queryset(self) -> models.QuerySet[SubscriptionPlan]:
        if is_platform_admin_db_context():
            return models.QuerySet(self.model, using="platform_admin")
        return super().get_queryset()


class SubscriptionPlan(models.Model):
    """Global commercial plan catalog enforcing all-in-one 3-module bundling."""

    requires_platform_admin_db = False

    objects = SubscriptionPlanManager()

    id = UUID7Field(primary_key=True)
    code: models.CharField[str, str] = models.CharField(max_length=32)
    name: models.CharField[str, str] = models.CharField(max_length=100)
    billing_interval: models.CharField[str, str] = models.CharField(
        max_length=16,
        choices=BillingInterval.choices,
        default=BillingInterval.ANNUAL,
    )
    base_price_paise: models.BigIntegerField[int, int] = models.BigIntegerField(
        default=0
    )
    is_custom_pricing: models.BooleanField[bool, bool] = models.BooleanField(
        default=False
    )
    default_grace_period_days: models.IntegerField[int, int] = models.IntegerField(
        default=15
    )
    default_limits: models.JSONField[dict[str, int], dict[str, int]] = models.JSONField(
        default=dict
    )
    includes_all_modules: models.BooleanField[bool, bool] = models.BooleanField(
        default=True
    )
    is_active: models.BooleanField[bool, bool] = models.BooleanField(default=True)
    sort_order: models.IntegerField[int, int] = models.IntegerField(default=0)
    created_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now, editable=False
    )
    updated_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        db_table = "subscription_plans"
        ordering = ("sort_order", "code")
        constraints = [
            models.UniqueConstraint(fields=["code"], name="uq_subscription_plans_code"),
            models.CheckConstraint(
                condition=Q(includes_all_modules=True),
                name="chk_subscription_plans_all_modules",
            ),
            models.CheckConstraint(
                condition=Q(base_price_paise__gte=0),
                name="chk_subscription_plans_price_nonneg",
            ),
            models.CheckConstraint(
                condition=Q(default_grace_period_days__gte=0),
                name="chk_subscription_plans_grace_nonneg",
            ),
            models.CheckConstraint(
                condition=Q(billing_interval__in=BillingInterval.values),
                name="chk_subscription_plans_interval",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.code} ({self.name})"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not is_platform_admin_db_context():
            raise PermissionError(
                "SubscriptionPlan writes require platform_admin_db_context()."
            )
        self.clean()
        kwargs.setdefault("using", "platform_admin")
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if not self.includes_all_modules:
            raise ValidationDomainError(
                "All LabOps subscription plans must bundle all 3 core modules "
                "(LabOps, ResearchOps, IndustryOps)."
            )


class Tier2SubscriptionManager(models.Manager[Any]):
    """Fail-closed manager permitting tenant SELECT or platform control-plane."""

    def get_queryset(self) -> models.QuerySet[Any]:
        bound = active_tenant_id()
        if bound is not None:
            return super().get_queryset().filter(tenant_id=bound)
        if is_platform_admin_db_context():
            return models.QuerySet(self.model, using="platform_admin")
        raise TenantContextMissingError(
            f"{self.model.__name__} queried outside tenant_context() or "
            "platform_admin_db_context()."
        )

    def for_tenant(self, tenant_id: uuid.UUID | str) -> models.QuerySet[Any]:
        validated = coerce_uuid(tenant_id)
        bound = active_tenant_id()
        if bound is not None:
            if bound != validated:
                raise TenantContextMissingError(
                    "Requested tenant_id conflicts with active tenant_context()."
                )
            return super().get_queryset().filter(tenant_id=validated)
        if is_platform_admin_db_context():
            return models.QuerySet(self.model, using="platform_admin").filter(
                tenant_id=validated
            )
        raise TenantContextMissingError(
            f"{self.model.__name__}.for_tenant() requires tenant_context() or "
            "platform_admin_db_context()."
        )


class Subscription(models.Model):
    """Tenant annual commercial subscription lifecycle & grace tracker (Tier 2)."""

    requires_platform_admin_db = False

    id = UUID7Field(primary_key=True)
    tenant_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField(
        db_index=True, editable=False
    )
    plan: models.ForeignKey[SubscriptionPlan, SubscriptionPlan] = models.ForeignKey(
        SubscriptionPlan,
        on_delete=models.PROTECT,
        related_name="subscriptions",
        db_column="plan_id",
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=SubscriptionStatus.choices,
        default=SubscriptionStatus.PENDING_ACTIVATION,
    )
    starts_at: models.DateTimeField[datetime, datetime] = models.DateTimeField()
    expires_at: models.DateTimeField[datetime, datetime] = models.DateTimeField()
    grace_period_days: models.IntegerField[int, int] = models.IntegerField(default=15)
    renewal_status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=RenewalStatus.choices,
        default=RenewalStatus.UPCOMING,
    )
    custom_annual_price_paise: models.BigIntegerField[int | None, int | None] = (
        models.BigIntegerField(null=True, blank=True)
    )
    activated_by_user_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    created_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now, editable=False
    )
    updated_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        auto_now=True
    )

    objects = Tier2SubscriptionManager()

    class Meta:
        db_table = "subscriptions"
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_subscriptions_tenant_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id"],
                condition=Q(status__in=ACTIVE_LIKE_SUBSCRIPTION_STATUSES),
                name="uq_sub_active_per_tenant",
            ),
            models.CheckConstraint(
                condition=Q(status__in=SubscriptionStatus.values),
                name="chk_subscriptions_status",
            ),
            models.CheckConstraint(
                condition=Q(renewal_status__in=RenewalStatus.values),
                name="chk_subscriptions_renewal_status",
            ),
            models.CheckConstraint(
                condition=Q(expires_at__gt=F("starts_at")),
                name="chk_subscriptions_expires_gt_starts",
            ),
            models.CheckConstraint(
                condition=Q(grace_period_days__gte=0),
                name="chk_subscriptions_grace_nonneg",
            ),
            models.CheckConstraint(
                condition=Q(custom_annual_price_paise__isnull=True)
                | Q(custom_annual_price_paise__gte=0),
                name="chk_subscriptions_custom_price_nonneg",
            ),
        ]
        indexes = [
            models.Index(
                fields=["status", "expires_at"],
                name="idx_subscriptions_status_exp",
            ),
        ]

    def __str__(self) -> str:
        return f"Subscription {self.id} tenant={self.tenant_id} ({self.status})"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not is_platform_admin_db_context():
            raise PermissionError(
                "Subscription writes require platform_admin_db_context()."
            )
        kwargs.setdefault("using", "platform_admin")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise PermissionError(
            "Subscriptions cannot be deleted; transition status safely instead."
        )


class SubscriptionEntitlement(models.Model):
    """Per-subscription numeric quota cap incl. add-on adjustments (Tier 2)."""

    requires_platform_admin_db = False

    id = UUID7Field(primary_key=True)
    tenant_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField(
        db_index=True, editable=False
    )
    subscription: models.ForeignKey[Subscription, Subscription] = models.ForeignKey(
        Subscription,
        on_delete=models.CASCADE,
        related_name="entitlements",
        db_column="subscription_id",
    )
    entitlement_key: models.CharField[str, str] = models.CharField(
        max_length=40, choices=EntitlementKey.choices
    )
    limit_value: models.BigIntegerField[int, int] = models.BigIntegerField(default=0)
    is_unlimited: models.BooleanField[bool, bool] = models.BooleanField(default=False)
    source: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=EntitlementSource.choices,
        default=EntitlementSource.TENANT_OVERRIDE,
    )
    updated_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        auto_now=True
    )

    objects = Tier2SubscriptionManager()

    class Meta:
        db_table = "subscription_entitlements"
        ordering = ("entitlement_key",)
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "subscription", "entitlement_key"],
                name="uq_sub_entitlement_key",
            ),
            models.CheckConstraint(
                condition=Q(entitlement_key__in=EntitlementKey.values),
                name="chk_entitlement_key",
            ),
            models.CheckConstraint(
                condition=Q(limit_value__gte=0),
                name="chk_entitlement_limit_nonneg",
            ),
            models.CheckConstraint(
                condition=Q(source__in=EntitlementSource.values),
                name="chk_entitlement_source",
            ),
        ]

    def __str__(self) -> str:
        cap = "UNLIMITED" if self.is_unlimited else str(self.limit_value)
        return f"{self.entitlement_key}={cap}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not is_platform_admin_db_context():
            raise PermissionError(
                "SubscriptionEntitlement writes require platform_admin_db_context()."
            )
        kwargs.setdefault("using", "platform_admin")
        super().save(*args, **kwargs)
