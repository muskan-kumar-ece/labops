"""BillingInvoice, PaymentTransaction, WebhookEvent, SupportTicket & Idempotency."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from apps.core.exceptions import LabOpsAPIError
from apps.core.models import UUID7Field
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.subscriptions.models import Subscription, Tier2SubscriptionManager
from config.db_routers import is_platform_admin_db_context


class InvoiceStatus(models.TextChoices):
    """Lifecycle states for GST-configurable annual invoices."""

    DRAFT = "DRAFT", "Draft"
    ISSUED = "ISSUED", "Issued"
    PAID = "PAID", "Paid"
    VOID = "VOID", "Void"


class PaymentMethod(models.TextChoices):
    """Supported institutional settlement methods (manual in MVP; Razorpay P2)."""

    BANK_TRANSFER_NEFT = "BANK_TRANSFER_NEFT", "Bank Transfer (NEFT)"
    BANK_TRANSFER_RTGS = "BANK_TRANSFER_RTGS", "Bank Transfer (RTGS)"
    BANK_TRANSFER_IMPS = "BANK_TRANSFER_IMPS", "Bank Transfer (IMPS)"
    CHEQUE = "CHEQUE", "Cheque"
    DD = "DD", "Demand Draft"
    MANUAL_ADJUSTMENT = "MANUAL_ADJUSTMENT", "Manual Adjustment"
    RAZORPAY = "RAZORPAY", "Razorpay Gateway (Deferred P2)"


class PaymentVerificationStatus(models.TextChoices):
    """Control-plane bank UTR verification workflow states."""

    PENDING_VERIFICATION = "PENDING_VERIFICATION", "Pending Verification"
    VERIFIED = "VERIFIED", "Verified"
    REJECTED = "REJECTED", "Rejected"


class WebhookProcessingStatus(models.TextChoices):
    """Deferred payment-gateway webhook ingestion states (DD §7.6)."""

    RECEIVED = "RECEIVED", "Received"
    PROCESSED = "PROCESSED", "Processed"
    FAILED = "FAILED", "Failed"
    IGNORED = "IGNORED", "Ignored"


class SupportTicketPriority(models.TextChoices):
    """Institutional support ticket priority levels."""

    LOW = "LOW", "Low"
    NORMAL = "NORMAL", "Normal"
    HIGH = "HIGH", "High"
    URGENT = "URGENT", "Urgent"


class SupportTicketStatus(models.TextChoices):
    """Support triage workflow states (DD §8.7)."""

    OPEN = "OPEN", "Open"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    WAITING_TENANT = "WAITING_TENANT", "Waiting on Tenant"
    RESOLVED = "RESOLVED", "Resolved"
    CLOSED = "CLOSED", "Closed"


class BillingInvoice(models.Model):
    """GST-configurable annual subscription invoice (immutable once ISSUED/PAID)."""

    requires_platform_admin_db = False

    id = UUID7Field(primary_key=True)
    tenant_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField(
        db_index=True, editable=False
    )
    subscription: models.ForeignKey[Subscription, Subscription] = models.ForeignKey(
        Subscription,
        on_delete=models.PROTECT,
        related_name="invoices",
        db_column="subscription_id",
    )
    invoice_number: models.CharField[str, str] = models.CharField(max_length=64)
    sac_code: models.CharField[str, str] = models.CharField(
        max_length=16, default="", blank=True
    )
    institution_gstin: models.CharField[str, str] = models.CharField(
        max_length=15, default="", blank=True
    )
    tax_inclusive: models.BooleanField[bool, bool] = models.BooleanField(default=False)
    gst_rate_bps: models.IntegerField[int, int] = models.IntegerField(default=0)
    subtotal_paise: models.BigIntegerField[int, int] = models.BigIntegerField()
    cgst_paise: models.BigIntegerField[int, int] = models.BigIntegerField(default=0)
    sgst_paise: models.BigIntegerField[int, int] = models.BigIntegerField(default=0)
    igst_paise: models.BigIntegerField[int, int] = models.BigIntegerField(default=0)
    total_paise: models.BigIntegerField[int, int] = models.BigIntegerField()
    issued_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )
    due_date: models.DateField[date, date] = models.DateField()
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=InvoiceStatus.choices,
        default=InvoiceStatus.DRAFT,
    )
    pdf_file_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    created_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now, editable=False
    )

    objects = Tier2SubscriptionManager()

    class Meta:
        db_table = "billing_invoices"
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"], name="uq_billing_invoices_tenant_id"
            ),
            models.UniqueConstraint(
                fields=["invoice_number"], name="uq_billing_invoices_number"
            ),
            models.CheckConstraint(
                condition=Q(status__in=InvoiceStatus.values),
                name="chk_billing_invoices_status",
            ),
            models.CheckConstraint(
                condition=Q(gst_rate_bps__gte=0)
                & Q(subtotal_paise__gte=0)
                & Q(cgst_paise__gte=0)
                & Q(sgst_paise__gte=0)
                & Q(igst_paise__gte=0)
                & Q(total_paise__gte=0),
                name="chk_billing_invoices_amounts_nonneg",
            ),
            models.CheckConstraint(
                condition=Q(
                    total_paise=F("subtotal_paise")
                    + F("cgst_paise")
                    + F("sgst_paise")
                    + F("igst_paise")
                ),
                name="chk_invoice_total_sum",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "status", "-created_at"],
                name="idx_billing_inv_tenant_status",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.invoice_number} ({self.status})"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not is_platform_admin_db_context():
            raise PermissionError(
                "BillingInvoice writes require platform_admin_db_context()."
            )
        kwargs.setdefault("using", "platform_admin")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise LabOpsAPIError(
            "Billing invoices are immutable financial records and cannot be deleted.",
            code="IMMUTABLE_RECORD",
            status_code=409,
        )


class PaymentTransaction(models.Model):
    """Manual UTR / bank settlement record awaiting control-plane verification."""

    requires_platform_admin_db = False

    id = UUID7Field(primary_key=True)
    tenant_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField(
        db_index=True, editable=False
    )
    invoice: models.ForeignKey[BillingInvoice, BillingInvoice] = models.ForeignKey(
        BillingInvoice,
        on_delete=models.PROTECT,
        related_name="payments",
        db_column="invoice_id",
    )
    payment_method: models.CharField[str, str] = models.CharField(
        max_length=32,
        choices=PaymentMethod.choices,
        default=PaymentMethod.BANK_TRANSFER_NEFT,
    )
    amount_paise: models.BigIntegerField[int, int] = models.BigIntegerField()
    reference_number: models.CharField[str, str] = models.CharField(max_length=120)
    paid_on: models.DateField[date, date] = models.DateField()
    verification_status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=PaymentVerificationStatus.choices,
        default=PaymentVerificationStatus.PENDING_VERIFICATION,
    )
    verified_by_user_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    verified_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )
    proof_file_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    notes: models.TextField[str, str] = models.TextField(default="", blank=True)
    created_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now, editable=False
    )

    objects = Tier2SubscriptionManager()

    class Meta:
        db_table = "payment_transactions"
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(
                condition=Q(amount_paise__gt=0),
                name="chk_payment_amount_positive",
            ),
            models.CheckConstraint(
                condition=Q(payment_method__in=PaymentMethod.values),
                name="chk_payment_method",
            ),
            models.CheckConstraint(
                condition=Q(verification_status__in=PaymentVerificationStatus.values),
                name="chk_payment_verification_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "verification_status"],
                name="idx_payment_tenant_status",
            ),
        ]

    def __str__(self) -> str:
        return f"Payment {self.reference_number} ({self.verification_status})"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if is_platform_admin_db_context():
            kwargs.setdefault("using", "platform_admin")
            super().save(*args, **kwargs)
            return
        bound = active_tenant_id()
        if bound is None or coerce_uuid(self.tenant_id) != bound:
            raise TenantContextMissingError(
                "PaymentTransaction submission requires matching tenant_context()."
            )
        if not self._state.adding:
            raise PermissionError(
                "Tenants cannot modify payment transactions after submission."
            )
        if (
            self.verification_status != PaymentVerificationStatus.PENDING_VERIFICATION
            or self.verified_by_user_id is not None
        ):
            raise PermissionError(
                "Tenants can only submit PENDING_VERIFICATION payment proofs."
            )
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise LabOpsAPIError(
            "Payment transactions are immutable audit records.",
            code="IMMUTABLE_RECORD",
            status_code=409,
        )


class WebhookEvent(models.Model):
    """Global payment gateway webhook schema readiness (Razorpay P2)."""

    requires_platform_admin_db = False

    id = UUID7Field(primary_key=True)
    provider: models.CharField[str, str] = models.CharField(max_length=32)
    external_event_id: models.CharField[str, str] = models.CharField(max_length=128)
    event_type: models.CharField[str, str] = models.CharField(max_length=100)
    tenant_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True, db_index=True
    )
    payload: models.JSONField[dict[str, Any], dict[str, Any]] = models.JSONField(
        default=dict
    )
    processing_status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=WebhookProcessingStatus.choices,
        default=WebhookProcessingStatus.RECEIVED,
    )
    error_message: models.TextField[str, str] = models.TextField(default="", blank=True)
    received_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now, editable=False
    )
    processed_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )

    class Meta:
        db_table = "webhook_events"
        ordering = ("-received_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "external_event_id"],
                name="uq_webhook_provider_event",
            ),
            models.CheckConstraint(
                condition=Q(processing_status__in=WebhookProcessingStatus.values),
                name="chk_webhook_processing_status",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.provider}:{self.external_event_id} ({self.processing_status})"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not is_platform_admin_db_context():
            raise PermissionError(
                "WebhookEvent writes require platform_admin_db_context()."
            )
        kwargs.setdefault("using", "platform_admin")
        super().save(*args, **kwargs)


class SupportTicket(models.Model):
    """Institutional support ticket model with cross-tenant triage (DD §8.7)."""

    requires_platform_admin_db = False

    id = UUID7Field(primary_key=True)
    tenant_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField(
        db_index=True, editable=False
    )
    submitted_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    subject: models.CharField[str, str] = models.CharField(max_length=200)
    description: models.TextField[str, str] = models.TextField()
    priority: models.CharField[str, str] = models.CharField(
        max_length=16,
        choices=SupportTicketPriority.choices,
        default=SupportTicketPriority.NORMAL,
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=SupportTicketStatus.choices,
        default=SupportTicketStatus.OPEN,
    )
    assigned_platform_user_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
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
        db_table = "support_tickets"
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(
                condition=Q(priority__in=SupportTicketPriority.values),
                name="chk_support_ticket_priority",
            ),
            models.CheckConstraint(
                condition=Q(status__in=SupportTicketStatus.values),
                name="chk_support_ticket_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "status", "-created_at"],
                name="idx_support_ticket_tenant_stat",
            ),
        ]

    def __str__(self) -> str:
        return f"[{self.priority}] {self.subject} ({self.status})"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if is_platform_admin_db_context():
            kwargs.setdefault("using", "platform_admin")
            super().save(*args, **kwargs)
            return
        bound = active_tenant_id()
        if bound is None or coerce_uuid(self.tenant_id) != bound:
            raise TenantContextMissingError(
                "SupportTicket tenant write requires matching tenant_context()."
            )
        super().save(*args, **kwargs)


class IdempotencyRecord(models.Model):
    """24-hour Idempotency-Key persistence preventing duplicate financial writes."""

    requires_platform_admin_db = False

    id = UUID7Field(primary_key=True)
    tenant_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True, db_index=True
    )
    endpoint: models.CharField[str, str] = models.CharField(max_length=160)
    idempotency_key: models.CharField[str, str] = models.CharField(max_length=160)
    request_hash: models.CharField[str, str] = models.CharField(max_length=64)
    response_status: models.IntegerField[int, int] = models.IntegerField()
    response_body: models.JSONField[Any, Any] = models.JSONField(default=dict)
    created_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now, editable=False
    )
    expires_at: models.DateTimeField[datetime, datetime] = models.DateTimeField()

    objects = Tier2SubscriptionManager()

    class Meta:
        db_table = "api_idempotency_records"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "endpoint", "idempotency_key"],
                condition=Q(tenant_id__isnull=False),
                name="uq_idempotency_tenant_key",
            ),
            models.UniqueConstraint(
                fields=["endpoint", "idempotency_key"],
                condition=Q(tenant_id__isnull=True),
                name="uq_idempotency_platform_key",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.endpoint}:{self.idempotency_key}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if is_platform_admin_db_context():
            kwargs.setdefault("using", "platform_admin")
            super().save(*args, **kwargs)
            return
        bound = active_tenant_id()
        if self.tenant_id is None or bound != coerce_uuid(self.tenant_id):
            raise TenantContextMissingError(
                "Tenant IdempotencyRecord writes require matching tenant_context()."
            )
        super().save(*args, **kwargs)
