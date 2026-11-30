"""DRF serializers for tenant & platform billing, payments & support tickets."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.billing.models import (
    BillingInvoice,
    PaymentMethod,
    PaymentTransaction,
    SupportTicket,
    SupportTicketPriority,
    SupportTicketStatus,
)


class PaymentTransactionSerializer(serializers.ModelSerializer[PaymentTransaction]):
    """Read-only payment settlement proof representation."""

    invoice_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = PaymentTransaction
        fields = [
            "id",
            "tenant_id",
            "invoice_id",
            "payment_method",
            "amount_paise",
            "reference_number",
            "paid_on",
            "verification_status",
            "verified_by_user_id",
            "verified_at",
            "proof_file_id",
            "notes",
            "created_at",
        ]
        read_only_fields = fields


class BillingInvoiceSerializer(serializers.ModelSerializer[BillingInvoice]):
    """GST-itemized institutional invoice serializer including payment proofs."""

    subscription_id = serializers.UUIDField(read_only=True)
    payments = PaymentTransactionSerializer(many=True, read_only=True)

    class Meta:
        model = BillingInvoice
        fields = [
            "id",
            "tenant_id",
            "subscription_id",
            "invoice_number",
            "sac_code",
            "institution_gstin",
            "tax_inclusive",
            "gst_rate_bps",
            "subtotal_paise",
            "cgst_paise",
            "sgst_paise",
            "igst_paise",
            "total_paise",
            "issued_at",
            "due_date",
            "status",
            "pdf_file_id",
            "created_at",
            "payments",
        ]
        read_only_fields = fields


class PaymentProofSubmitSerializer(serializers.Serializer[dict[str, Any]]):
    """Tenant manual bank transfer / cheque submission payload (AC-SUB-02)."""

    payment_method = serializers.ChoiceField(
        choices=[
            (PaymentMethod.BANK_TRANSFER_NEFT, "Bank Transfer (NEFT)"),
            (PaymentMethod.BANK_TRANSFER_RTGS, "Bank Transfer (RTGS)"),
            (PaymentMethod.BANK_TRANSFER_IMPS, "Bank Transfer (IMPS)"),
            (PaymentMethod.CHEQUE, "Cheque"),
            (PaymentMethod.DD, "Demand Draft"),
        ]
    )
    amount_paise = serializers.IntegerField(min_value=1)
    reference_number = serializers.CharField(max_length=120)
    paid_on = serializers.DateField()
    proof_file_id = serializers.UUIDField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class PlatformInvoiceCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Platform Admin annual GST-configurable invoice generation payload."""

    subscription_id = serializers.UUIDField()
    subtotal_paise = serializers.IntegerField(min_value=0)
    tax_inclusive = serializers.BooleanField(default=False)
    gst_rate_bps = serializers.IntegerField(min_value=0, default=0)
    sac_code = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=16
    )
    is_interstate = serializers.BooleanField(default=False)
    due_date = serializers.DateField()
    reason = serializers.CharField(min_length=3, max_length=500)


class PlatformPaymentVerifySerializer(serializers.Serializer[dict[str, Any]]):
    """Platform Admin payment verification/rejection payload."""

    decision = serializers.ChoiceField(
        choices=[("VERIFIED", "Verified"), ("REJECTED", "Rejected")]
    )
    reason = serializers.CharField(min_length=3, max_length=500)
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class SupportTicketSerializer(serializers.ModelSerializer[SupportTicket]):
    """Institutional support ticket representation."""

    class Meta:
        model = SupportTicket
        fields = [
            "id",
            "tenant_id",
            "submitted_by_membership_id",
            "subject",
            "description",
            "priority",
            "status",
            "assigned_platform_user_id",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class PlatformSupportTicketUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Control-plane support ticket triage payload."""

    ticket_id = serializers.UUIDField(required=False)
    status = serializers.ChoiceField(
        choices=SupportTicketStatus.choices, required=False
    )
    priority = serializers.ChoiceField(
        choices=SupportTicketPriority.choices, required=False
    )
    assigned_platform_user_id = serializers.UUIDField(required=False, allow_null=True)
    reason = serializers.CharField(min_length=3, max_length=500)


class TenantSupportTicketCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Tenant support ticket submission payload (open under EXPIRED_RESTRICTED)."""

    subject = serializers.CharField(min_length=1, max_length=200)
    description = serializers.CharField(min_length=1, max_length=4000)
    priority = serializers.ChoiceField(
        choices=SupportTicketPriority.choices,
        default=SupportTicketPriority.NORMAL,
        required=False,
    )
