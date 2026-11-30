"""Initial billing_invoices, payment_transactions, webhook_events & support."""

from __future__ import annotations

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models

import apps.core.models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("subscriptions", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="BillingInvoice",
            fields=[
                (
                    "id",
                    apps.core.models.UUID7Field(
                        default=apps.core.models.generate_uuid7,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("tenant_id", models.UUIDField(db_index=True, editable=False)),
                ("invoice_number", models.CharField(max_length=64)),
                ("sac_code", models.CharField(blank=True, default="", max_length=16)),
                (
                    "institution_gstin",
                    models.CharField(blank=True, default="", max_length=15),
                ),
                ("tax_inclusive", models.BooleanField(default=False)),
                ("gst_rate_bps", models.IntegerField(default=0)),
                ("subtotal_paise", models.BigIntegerField()),
                ("cgst_paise", models.BigIntegerField(default=0)),
                ("sgst_paise", models.BigIntegerField(default=0)),
                ("igst_paise", models.BigIntegerField(default=0)),
                ("total_paise", models.BigIntegerField()),
                ("issued_at", models.DateTimeField(blank=True, null=True)),
                ("due_date", models.DateField()),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("DRAFT", "Draft"),
                            ("ISSUED", "Issued"),
                            ("PAID", "Paid"),
                            ("VOID", "Void"),
                        ],
                        default="DRAFT",
                        max_length=20,
                    ),
                ),
                ("pdf_file_id", models.UUIDField(blank=True, null=True)),
                (
                    "created_at",
                    models.DateTimeField(
                        default=django.utils.timezone.now, editable=False
                    ),
                ),
                (
                    "subscription",
                    models.ForeignKey(
                        db_column="subscription_id",
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="invoices",
                        to="subscriptions.subscription",
                    ),
                ),
            ],
            options={
                "db_table": "billing_invoices",
                "ordering": ("-created_at",),
            },
        ),
        migrations.CreateModel(
            name="PaymentTransaction",
            fields=[
                (
                    "id",
                    apps.core.models.UUID7Field(
                        default=apps.core.models.generate_uuid7,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("tenant_id", models.UUIDField(db_index=True, editable=False)),
                (
                    "payment_method",
                    models.CharField(
                        choices=[
                            ("BANK_TRANSFER_NEFT", "Bank Transfer (NEFT)"),
                            ("BANK_TRANSFER_RTGS", "Bank Transfer (RTGS)"),
                            ("BANK_TRANSFER_IMPS", "Bank Transfer (IMPS)"),
                            ("CHEQUE", "Cheque"),
                            ("DD", "Demand Draft"),
                            ("MANUAL_ADJUSTMENT", "Manual Adjustment"),
                            ("RAZORPAY", "Razorpay Gateway (Deferred P2)"),
                        ],
                        default="BANK_TRANSFER_NEFT",
                        max_length=32,
                    ),
                ),
                ("amount_paise", models.BigIntegerField()),
                ("reference_number", models.CharField(max_length=120)),
                ("paid_on", models.DateField()),
                (
                    "verification_status",
                    models.CharField(
                        choices=[
                            ("PENDING_VERIFICATION", "Pending Verification"),
                            ("VERIFIED", "Verified"),
                            ("REJECTED", "Rejected"),
                        ],
                        default="PENDING_VERIFICATION",
                        max_length=24,
                    ),
                ),
                ("verified_by_user_id", models.UUIDField(blank=True, null=True)),
                ("verified_at", models.DateTimeField(blank=True, null=True)),
                ("proof_file_id", models.UUIDField(blank=True, null=True)),
                ("notes", models.TextField(blank=True, default="")),
                (
                    "created_at",
                    models.DateTimeField(
                        default=django.utils.timezone.now, editable=False
                    ),
                ),
                (
                    "invoice",
                    models.ForeignKey(
                        db_column="invoice_id",
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="payments",
                        to="billing.billinginvoice",
                    ),
                ),
            ],
            options={
                "db_table": "payment_transactions",
                "ordering": ("-created_at",),
            },
        ),
        migrations.CreateModel(
            name="WebhookEvent",
            fields=[
                (
                    "id",
                    apps.core.models.UUID7Field(
                        default=apps.core.models.generate_uuid7,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("provider", models.CharField(max_length=32)),
                ("external_event_id", models.CharField(max_length=128)),
                ("event_type", models.CharField(max_length=100)),
                ("tenant_id", models.UUIDField(blank=True, db_index=True, null=True)),
                ("payload", models.JSONField(default=dict)),
                (
                    "processing_status",
                    models.CharField(
                        choices=[
                            ("RECEIVED", "Received"),
                            ("PROCESSED", "Processed"),
                            ("FAILED", "Failed"),
                            ("IGNORED", "Ignored"),
                        ],
                        default="RECEIVED",
                        max_length=20,
                    ),
                ),
                ("error_message", models.TextField(blank=True, default="")),
                (
                    "received_at",
                    models.DateTimeField(
                        default=django.utils.timezone.now, editable=False
                    ),
                ),
                ("processed_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "db_table": "webhook_events",
                "ordering": ("-received_at",),
            },
        ),
        migrations.CreateModel(
            name="SupportTicket",
            fields=[
                (
                    "id",
                    apps.core.models.UUID7Field(
                        default=apps.core.models.generate_uuid7,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("tenant_id", models.UUIDField(db_index=True, editable=False)),
                ("submitted_by_membership_id", models.UUIDField()),
                ("subject", models.CharField(max_length=200)),
                ("description", models.TextField()),
                (
                    "priority",
                    models.CharField(
                        choices=[
                            ("LOW", "Low"),
                            ("NORMAL", "Normal"),
                            ("HIGH", "High"),
                            ("URGENT", "Urgent"),
                        ],
                        default="NORMAL",
                        max_length=16,
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("OPEN", "Open"),
                            ("IN_PROGRESS", "In Progress"),
                            ("WAITING_TENANT", "Waiting on Tenant"),
                            ("RESOLVED", "Resolved"),
                            ("CLOSED", "Closed"),
                        ],
                        default="OPEN",
                        max_length=24,
                    ),
                ),
                ("assigned_platform_user_id", models.UUIDField(blank=True, null=True)),
                (
                    "created_at",
                    models.DateTimeField(
                        default=django.utils.timezone.now, editable=False
                    ),
                ),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "db_table": "support_tickets",
                "ordering": ("-created_at",),
            },
        ),
        migrations.CreateModel(
            name="IdempotencyRecord",
            fields=[
                (
                    "id",
                    apps.core.models.UUID7Field(
                        default=apps.core.models.generate_uuid7,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("tenant_id", models.UUIDField(blank=True, db_index=True, null=True)),
                ("endpoint", models.CharField(max_length=160)),
                ("idempotency_key", models.CharField(max_length=160)),
                ("request_hash", models.CharField(max_length=64)),
                ("response_status", models.IntegerField()),
                ("response_body", models.JSONField(default=dict)),
                (
                    "created_at",
                    models.DateTimeField(
                        default=django.utils.timezone.now, editable=False
                    ),
                ),
                ("expires_at", models.DateTimeField()),
            ],
            options={
                "db_table": "api_idempotency_records",
            },
        ),
        migrations.AddConstraint(
            model_name="billinginvoice",
            constraint=models.UniqueConstraint(
                fields=("tenant_id", "id"), name="uq_billing_invoices_tenant_id"
            ),
        ),
        migrations.AddConstraint(
            model_name="billinginvoice",
            constraint=models.UniqueConstraint(
                fields=("invoice_number",), name="uq_billing_invoices_number"
            ),
        ),
        migrations.AddConstraint(
            model_name="billinginvoice",
            constraint=models.CheckConstraint(
                condition=models.Q(status__in=["DRAFT", "ISSUED", "PAID", "VOID"]),
                name="chk_billing_invoices_status",
            ),
        ),
        migrations.AddConstraint(
            model_name="billinginvoice",
            constraint=models.CheckConstraint(
                condition=models.Q(gst_rate_bps__gte=0)
                & models.Q(subtotal_paise__gte=0)
                & models.Q(cgst_paise__gte=0)
                & models.Q(sgst_paise__gte=0)
                & models.Q(igst_paise__gte=0)
                & models.Q(total_paise__gte=0),
                name="chk_billing_invoices_amounts_nonneg",
            ),
        ),
        migrations.AddConstraint(
            model_name="billinginvoice",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    total_paise=models.F("subtotal_paise")
                    + models.F("cgst_paise")
                    + models.F("sgst_paise")
                    + models.F("igst_paise")
                ),
                name="chk_invoice_total_sum",
            ),
        ),
        migrations.AddIndex(
            model_name="billinginvoice",
            index=models.Index(
                fields=["tenant_id", "status", "-created_at"],
                name="idx_billing_inv_tenant_status",
            ),
        ),
        migrations.AddConstraint(
            model_name="paymenttransaction",
            constraint=models.CheckConstraint(
                condition=models.Q(amount_paise__gt=0),
                name="chk_payment_amount_positive",
            ),
        ),
        migrations.AddConstraint(
            model_name="paymenttransaction",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    payment_method__in=[
                        "BANK_TRANSFER_NEFT",
                        "BANK_TRANSFER_RTGS",
                        "BANK_TRANSFER_IMPS",
                        "CHEQUE",
                        "DD",
                        "MANUAL_ADJUSTMENT",
                        "RAZORPAY",
                    ]
                ),
                name="chk_payment_method",
            ),
        ),
        migrations.AddConstraint(
            model_name="paymenttransaction",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    verification_status__in=[
                        "PENDING_VERIFICATION",
                        "VERIFIED",
                        "REJECTED",
                    ]
                ),
                name="chk_payment_verification_status",
            ),
        ),
        migrations.AddIndex(
            model_name="paymenttransaction",
            index=models.Index(
                fields=["tenant_id", "verification_status"],
                name="idx_payment_tenant_status",
            ),
        ),
        migrations.AddConstraint(
            model_name="webhookevent",
            constraint=models.UniqueConstraint(
                fields=("provider", "external_event_id"),
                name="uq_webhook_provider_event",
            ),
        ),
        migrations.AddConstraint(
            model_name="webhookevent",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    processing_status__in=[
                        "RECEIVED",
                        "PROCESSED",
                        "FAILED",
                        "IGNORED",
                    ]
                ),
                name="chk_webhook_processing_status",
            ),
        ),
        migrations.AddConstraint(
            model_name="supportticket",
            constraint=models.CheckConstraint(
                condition=models.Q(priority__in=["LOW", "NORMAL", "HIGH", "URGENT"]),
                name="chk_support_ticket_priority",
            ),
        ),
        migrations.AddConstraint(
            model_name="supportticket",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    status__in=[
                        "OPEN",
                        "IN_PROGRESS",
                        "WAITING_TENANT",
                        "RESOLVED",
                        "CLOSED",
                    ]
                ),
                name="chk_support_ticket_status",
            ),
        ),
        migrations.AddIndex(
            model_name="supportticket",
            index=models.Index(
                fields=["tenant_id", "status", "-created_at"],
                name="idx_support_ticket_tenant_stat",
            ),
        ),
        migrations.AddConstraint(
            model_name="idempotencyrecord",
            constraint=models.UniqueConstraint(
                condition=models.Q(tenant_id__isnull=False),
                fields=("tenant_id", "endpoint", "idempotency_key"),
                name="uq_idempotency_tenant_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="idempotencyrecord",
            constraint=models.UniqueConstraint(
                condition=models.Q(tenant_id__isnull=True),
                fields=("endpoint", "idempotency_key"),
                name="uq_idempotency_platform_key",
            ),
        ),
    ]
