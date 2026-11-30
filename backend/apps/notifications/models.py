"""Notification & NotificationPreference models (DATA_DICTIONARY.md §8.1-8.2)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.exceptions import ValidationDomainError
from apps.core.models import TenantCreatedModel, TenantScopedModel


class NotificationChannel(models.TextChoices):
    """Supported notification delivery channels."""

    IN_APP = "IN_APP", "In-App"
    EMAIL = "EMAIL", "Email"
    BOTH = "BOTH", "In-App & Email"


class NotificationDeliveryStatus(models.TextChoices):
    """Asynchronous email dispatch status tracking."""

    PENDING = "PENDING", "Pending"
    SENT = "SENT", "Sent"
    FAILED = "FAILED", "Failed"
    SKIPPED = "SKIPPED", "Skipped"


class NotificationCategory(models.TextChoices):
    """10 canonical notification preference categories (NOTIFICATION_SPEC §3.2)."""

    SYSTEM_BILLING = "SYSTEM_BILLING", "System & Billing Alerts"
    SECURITY = "SECURITY", "Security & Account Alerts"
    ORGANIZATION = "ORGANIZATION", "Organization & Staff"
    MAINTENANCE = "MAINTENANCE", "Equipment Maintenance"
    CALIBRATION = "CALIBRATION", "Calibration Alerts"
    INVENTORY = "INVENTORY", "Inventory & Low Stock"
    BOOKINGS = "BOOKINGS", "Bookings & Approvals"
    RESEARCH_PROJECTS = "RESEARCH_PROJECTS", "Research Projects"
    RESEARCH_MILESTONES = "RESEARCH_MILESTONES", "Research Milestones"
    INDUSTRY_MOUS = "INDUSTRY_MOUS", "Industry & MoU Expiries"


MANDATORY_NON_MUTABLE_CATEGORIES: frozenset[str] = frozenset(
    {
        NotificationCategory.SYSTEM_BILLING,
        NotificationCategory.SECURITY,
    }
)


class Notification(TenantCreatedModel):
    """Tenant-scoped recipient notification alert (Tier 3 FORCE RLS)."""

    recipient_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    event_type: models.CharField[str, str] = models.CharField(max_length=120)
    channel: models.CharField[str, str] = models.CharField(
        max_length=16,
        choices=NotificationChannel.choices,
        default=NotificationChannel.IN_APP,
    )
    title: models.CharField[str, str] = models.CharField(max_length=200)
    body: models.TextField[str, str] = models.TextField()
    action_url: models.CharField[str, str] = models.CharField(
        max_length=255, default="", blank=True
    )
    is_read: models.BooleanField[bool, bool] = models.BooleanField(default=False)
    read_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )
    delivery_status: models.CharField[str, str] = models.CharField(
        max_length=16,
        choices=NotificationDeliveryStatus.choices,
        default=NotificationDeliveryStatus.SENT,
    )
    dedup_key: models.CharField[str, str] = models.CharField(
        max_length=160, default="", blank=True
    )

    class Meta:
        db_table = "notifications"
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "recipient_membership_id", "dedup_key"],
                condition=~Q(dedup_key=""),
                name="uq_notifications_dedup_key",
            ),
            models.CheckConstraint(
                condition=Q(channel__in=NotificationChannel.values),
                name="chk_notifications_channel",
            ),
            models.CheckConstraint(
                condition=Q(delivery_status__in=NotificationDeliveryStatus.values),
                name="chk_notifications_delivery_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "recipient_membership_id", "-created_at"],
                condition=Q(is_read=False),
                name="idx_notifications_unread",
            ),
        ]

    def __str__(self) -> str:
        return f"[{self.channel}] {self.title}"


class NotificationPreference(TenantScopedModel):
    """Per-member category toggles (SYSTEM_BILLING & SECURITY non-mutable)."""

    membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    event_category: models.CharField[str, str] = models.CharField(
        max_length=48, choices=NotificationCategory.choices
    )
    in_app_enabled: models.BooleanField[bool, bool] = models.BooleanField(default=True)
    email_enabled: models.BooleanField[bool, bool] = models.BooleanField(default=True)

    class Meta:
        db_table = "notification_preferences"
        ordering = ("event_category",)
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "membership_id", "event_category"],
                name="uq_notif_pref_member_cat",
            ),
            models.CheckConstraint(
                condition=Q(event_category__in=NotificationCategory.values),
                name="chk_notif_pref_category",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.membership_id}:{self.event_category}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.event_category in MANDATORY_NON_MUTABLE_CATEGORIES and (
            not self.in_app_enabled or not self.email_enabled
        ):
            raise ValidationDomainError(
                f"Category '{self.event_category}' is mandatory and cannot be muted."
            )
        super().save(*args, **kwargs)


_ = timezone
