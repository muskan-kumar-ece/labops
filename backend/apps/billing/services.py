"""Manual invoicing, payment verification, Idempotency-Key & support services."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, cast

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import IntegrityError, connections, transaction
from django.utils import timezone

from apps.accounts.models import User, UserStatus
from apps.audit.services import AuditService
from apps.billing.models import (
    BillingInvoice,
    IdempotencyRecord,
    InvoiceStatus,
    PaymentMethod,
    PaymentTransaction,
    PaymentVerificationStatus,
    SupportTicket,
    SupportTicketPriority,
    SupportTicketStatus,
)
from apps.billing.pdf import build_invoice_pdf_bytes
from apps.core.exceptions import (
    IdempotencyKeyMismatchError,
    LabOpsAPIError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.core.storage import get_object_storage_config
from apps.core.tenancy import active_tenant_id, tenant_context
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.documents.services import _delete_s3_object_safely, store_generated_file
from apps.organizations.models import Tenant, TenantStatus
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import assert_platform_permission
from apps.subscriptions.models import RenewalStatus, Subscription, SubscriptionStatus
from apps.subscriptions.services import (
    assert_subscription_has_valid_innovation_entitlement,
    invalidate_subscription_cache,
)
from config.db_routers import platform_admin_db_context

logger = logging.getLogger("labops.billing")

IDEMPOTENCY_TTL_HOURS = 24


def _resolve_support_permission_code() -> str:
    if bool(getattr(settings, "LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS", False)):
        return "platform.support.manage"
    return "platform.subscriptions.manage"


def compute_request_hash(payload: Any) -> str:
    """Compute canonical SHA-256 hash over normalized JSON request payload."""
    normalized = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _prepare_idempotency_execution(
    *,
    tenant_id: uuid.UUID | None,
    idempotency_key: str,
    request_payload: Any,
) -> tuple[str, str, Any, str]:
    clean_key = (idempotency_key or "").strip()
    if (
        not clean_key
        or len(clean_key) > 160
        or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in clean_key)
    ):
        raise ValidationDomainError(
            "A valid Idempotency-Key header (1-160 non-whitespace characters) "
            "is required."
        )

    req_hash = compute_request_hash(request_payload)
    db_alias = "platform_admin" if tenant_id is None else "default"
    if tenant_id is None:
        outer_ctx: Any = platform_admin_db_context()
    elif active_tenant_id() == tenant_id:
        outer_ctx = nullcontext()
    else:
        outer_ctx = tenant_context(tenant_id)
    return clean_key, req_hash, outer_ctx, db_alias


def _lookup_idempotency_record(
    *,
    tenant_id: uuid.UUID | None,
    endpoint: str,
    clean_key: str,
    now: Any,
) -> IdempotencyRecord | None:
    qs = IdempotencyRecord.objects.filter(endpoint=endpoint, idempotency_key=clean_key)
    if tenant_id is not None:
        qs = qs.filter(tenant_id=tenant_id)
    else:
        qs = qs.filter(tenant_id__isnull=True)
    existing = qs.first()
    if existing is None:
        return None
    if existing.expires_at <= now:
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            IdempotencyRecord.objects.filter(id=existing.id).using(
                "platform_admin"
            ).delete()
        return None
    return cast(IdempotencyRecord, existing)


def _acquire_idempotency_advisory_lock(
    *,
    db_alias: str,
    tenant_id: uuid.UUID | None,
    endpoint: str,
    clean_key: str,
) -> None:
    conn = connections[db_alias]
    if conn.vendor == "postgresql":
        lock_scope = str(tenant_id) if tenant_id is not None else "platform"
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                [f"idem:{lock_scope}:{endpoint}:{clean_key}"],
            )


def _persist_idempotent_response(
    *,
    tenant_id: uuid.UUID | None,
    endpoint: str,
    clean_key: str,
    req_hash: str,
    status_code: int,
    response_data: dict[str, Any],
    now: Any,
    db_alias: str,
) -> tuple[int, dict[str, Any], bool]:
    try:
        with transaction.atomic(using=db_alias):
            IdempotencyRecord.objects.create(
                tenant_id=tenant_id,
                endpoint=endpoint,
                idempotency_key=clean_key,
                request_hash=req_hash,
                response_status=status_code,
                response_body=response_data,
                expires_at=now + timedelta(hours=IDEMPOTENCY_TTL_HOURS),
            )
    except IntegrityError:
        replay = _lookup_idempotency_record(
            tenant_id=tenant_id,
            endpoint=endpoint,
            clean_key=clean_key,
            now=now,
        )
        if replay is not None:
            if replay.request_hash != req_hash:
                raise IdempotencyKeyMismatchError(
                    "Idempotency-Key reused with mismatched payload."
                ) from None
            return int(replay.response_status), dict(replay.response_body), True
        raise
    return status_code, response_data, False


def execute_idempotent_operation(
    *,
    tenant_id: uuid.UUID | None,
    endpoint: str,
    idempotency_key: str,
    request_payload: Any,
    handler: Callable[[], tuple[int, dict[str, Any]]],
) -> tuple[int, dict[str, Any], bool]:
    """Run operation with 24h DB idempotency replay, savepoints & PG advisory locks."""
    clean_key, req_hash, outer_ctx, db_alias = _prepare_idempotency_execution(
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        request_payload=request_payload,
    )
    now = timezone.now()

    with outer_ctx, transaction.atomic(using=db_alias):
        _acquire_idempotency_advisory_lock(
            db_alias=db_alias,
            tenant_id=tenant_id,
            endpoint=endpoint,
            clean_key=clean_key,
        )
        found = _lookup_idempotency_record(
            tenant_id=tenant_id,
            endpoint=endpoint,
            clean_key=clean_key,
            now=now,
        )
        if found is not None:
            if found.request_hash != req_hash:
                raise IdempotencyKeyMismatchError(
                    "Idempotency-Key cannot be reused with a different request payload."
                )
            return int(found.response_status), dict(found.response_body), True

        status_code, raw_response_data = handler()
        # Normalize UUID/date/DRF types into JSON primitives for PG Jsonb (C02/C07)
        response_data = cast(
            dict[str, Any],
            json.loads(json.dumps(raw_response_data, cls=DjangoJSONEncoder)),
        )
        return _persist_idempotent_response(
            tenant_id=tenant_id,
            endpoint=endpoint,
            clean_key=clean_key,
            req_hash=req_hash,
            status_code=status_code,
            response_data=response_data,
            now=now,
            db_alias=db_alias,
        )


def execute_non_transactional_idempotent_operation(
    *,
    tenant_id: uuid.UUID | None,
    endpoint: str,
    idempotency_key: str,
    request_payload: Any,
    handler: Callable[[], tuple[int, dict[str, Any], bool]],
) -> tuple[int, dict[str, Any], bool]:
    """Run external S3/quarantine work outside DB tx and cache finalized results only.

    Prevents outer transaction rollback of persisted QUARANTINED state and audit logs
    on S3 validation failures, avoids holding DB locks across S3 streaming, and skips
    storing IdempotencyRecord entries while malware scanning remains pending.
    """
    clean_key, req_hash, outer_ctx, db_alias = _prepare_idempotency_execution(
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        request_payload=request_payload,
    )
    now = timezone.now()

    with outer_ctx, transaction.atomic(using=db_alias):
        found = _lookup_idempotency_record(
            tenant_id=tenant_id,
            endpoint=endpoint,
            clean_key=clean_key,
            now=now,
        )
        if found is not None:
            if found.request_hash != req_hash:
                raise IdempotencyKeyMismatchError(
                    "Idempotency-Key cannot be reused with a different request payload."
                )
            return int(found.response_status), dict(found.response_body), True

    status_code, raw_response_data, should_cache = handler()
    response_data = cast(
        dict[str, Any],
        json.loads(json.dumps(raw_response_data, cls=DjangoJSONEncoder)),
    )
    if not should_cache:
        return status_code, response_data, False

    store_now = timezone.now()
    with outer_ctx, transaction.atomic(using=db_alias):
        _acquire_idempotency_advisory_lock(
            db_alias=db_alias,
            tenant_id=tenant_id,
            endpoint=endpoint,
            clean_key=clean_key,
        )
        found = _lookup_idempotency_record(
            tenant_id=tenant_id,
            endpoint=endpoint,
            clean_key=clean_key,
            now=store_now,
        )
        if found is not None:
            if found.request_hash != req_hash:
                raise IdempotencyKeyMismatchError(
                    "Idempotency-Key cannot be reused with a different request payload."
                )
            return int(found.response_status), dict(found.response_body), True
        return _persist_idempotent_response(
            tenant_id=tenant_id,
            endpoint=endpoint,
            clean_key=clean_key,
            req_hash=req_hash,
            status_code=status_code,
            response_data=response_data,
            now=store_now,
            db_alias=db_alias,
        )


def _next_invoice_number() -> str:
    year = timezone.now().year
    prefix = f"INV-{year}-"
    conn = connections["platform_admin"]
    if conn.vendor == "postgresql":
        with conn.cursor() as cursor:
            cursor.execute("SELECT nextval('seq_billing_invoice_number')")
            row = cursor.fetchone()
        seq = int(row[0]) if row else 1
        return f"{prefix}{seq:06d}"
    latest = (
        BillingInvoice.objects.filter(invoice_number__startswith=prefix)
        .order_by("-invoice_number")
        .values_list("invoice_number", flat=True)
        .first()
    )
    seq = 1
    if latest:
        tail = str(latest).rsplit("-", 1)[-1]
        if tail.isdigit():
            seq = int(tail) + 1
    return f"{prefix}{seq:06d}"


def _calculate_gst_components(
    *,
    subtotal_paise: int,
    tax_inclusive: bool,
    gst_rate_bps: int,
    is_interstate: bool,
) -> tuple[int, int, int, int, int]:
    """Compute exact integer-paise `(subtotal, cgst, sgst, igst, total)`."""
    if subtotal_paise < 0:
        raise ValidationDomainError("subtotal_paise cannot be negative.")
    if gst_rate_bps < 0:
        raise ValidationDomainError("gst_rate_bps cannot be negative.")
    if tax_inclusive:
        raise ValidationDomainError(
            "tax_inclusive must be false per approved GOV-006 tax-exclusive policy."
        )

    total_tax = (subtotal_paise * gst_rate_bps + 5000) // 10000
    if is_interstate:
        cgst = 0
        sgst = 0
        igst = total_tax
    else:
        cgst = total_tax // 2
        sgst = total_tax - cgst
        igst = 0
    total = subtotal_paise + cgst + sgst + igst
    return subtotal_paise, cgst, sgst, igst, total


@dataclass(frozen=True, slots=True)
class IssueInvoiceResult:
    """Persisted invoice + optional PDF record identifier."""

    invoice: BillingInvoice
    pdf_file_id: uuid.UUID | None


def issue_tenant_invoice(
    *,
    actor_user_id: uuid.UUID,
    tenant_id: uuid.UUID,
    subscription_id: uuid.UUID,
    subtotal_paise: int,
    due_date: date,
    reason: str,
    tax_inclusive: bool = False,
    gst_rate_bps: int = 0,
    sac_code: str = "",
    is_interstate: bool = False,
    ip_address: str | None = None,
    request_id: str = "",
    uploaded_s3_keys: list[str] | None = None,
) -> IssueInvoiceResult:
    """Issue immutable annual BillingInvoice + outbox event + PDF attachment."""
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 3:
        raise ValidationDomainError(
            "An audit reason of at least 3 characters is required."
        )
    sub_val, cgst, sgst, igst, total = _calculate_gst_components(
        subtotal_paise=subtotal_paise,
        tax_inclusive=tax_inclusive,
        gst_rate_bps=gst_rate_bps,
        is_interstate=is_interstate,
    )
    now = timezone.now()

    with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
        assert_platform_permission(
            actor_user_id=actor_user_id, permission_code="platform.billing.verify"
        )
        tenant = Tenant.objects.filter(id=tenant_id).first()
        if tenant is None:
            raise ResourceNotFoundDomainError("Tenant was not found.")
        sub = (
            Subscription.objects.for_tenant(tenant_id)
            .select_for_update()
            .select_related("plan")
            .filter(id=subscription_id)
            .first()
        )
        if sub is None:
            raise ResourceNotFoundDomainError("Subscription was not found for tenant.")

        inv_number = _next_invoice_number()
        clean_sac = (sac_code or "").strip()[:16]
        inst_gstin = (tenant.gstin or "")[:15]
        pdf_file_id: uuid.UUID | None = None
        uploaded_s3_key: str | None = None

        if get_object_storage_config().is_configured:
            pdf_bytes = build_invoice_pdf_bytes(
                invoice_number=inv_number,
                institution_name=tenant.name,
                institution_legal_name=tenant.legal_name,
                institution_gstin=inst_gstin,
                plan_name=sub.plan.name,
                sac_code=clean_sac,
                tax_inclusive=tax_inclusive,
                gst_rate_bps=gst_rate_bps,
                subtotal_paise=sub_val,
                cgst_paise=cgst,
                sgst_paise=sgst,
                igst_paise=igst,
                total_paise=total,
                due_date=due_date,
                status=InvoiceStatus.ISSUED,
            )
            rec = store_generated_file(
                tenant_id=tenant_id,
                module=DocumentModule.BILLING,
                resource_type="invoices",
                original_filename=f"{inv_number}.pdf",
                mime_type="application/pdf",
                content=pdf_bytes,
            )
            pdf_file_id = rec.id
            uploaded_s3_key = rec.s3_key

        try:
            invoice = BillingInvoice.objects.create(
                tenant_id=tenant_id,
                subscription=sub,
                invoice_number=inv_number,
                sac_code=clean_sac,
                institution_gstin=inst_gstin,
                tax_inclusive=tax_inclusive,
                gst_rate_bps=gst_rate_bps,
                subtotal_paise=sub_val,
                cgst_paise=cgst,
                sgst_paise=sgst,
                igst_paise=igst,
                total_paise=total,
                issued_at=now,
                due_date=due_date,
                status=InvoiceStatus.ISSUED,
                pdf_file_id=pdf_file_id,
            )
            if sub.renewal_status == RenewalStatus.UPCOMING:
                sub.renewal_status = RenewalStatus.INVOICE_ISSUED
                sub.save(update_fields=["renewal_status", "updated_at"])

            AuditService.log_platform_event(
                actor_user_id=actor_user_id,
                target_tenant_id=tenant_id,
                action="invoice.issued",
                reason=clean_reason,
                metadata={
                    "invoice_id": str(invoice.id),
                    "invoice_number": invoice.invoice_number,
                    "total_paise": total,
                    "pdf_file_id": str(pdf_file_id) if pdf_file_id else None,
                },
                ip_address=ip_address,
                request_id=request_id or None,
            )
            OutboxService.publish(
                event_type="billing.invoice.issued",
                aggregate_type="billing_invoice",
                aggregate_id=invoice.id,
                tenant_id=tenant_id,
                actor_user_id=actor_user_id,
                data={
                    "invoice_id": str(invoice.id),
                    "invoice_number": invoice.invoice_number,
                    "total_paise": total,
                    "due_date": due_date.isoformat(),
                    "pdf_file_id": str(pdf_file_id) if pdf_file_id else None,
                },
                idempotency_key=f"inv-issued:{invoice.id}",
            )
        except Exception:
            if uploaded_s3_key:
                _delete_s3_object_safely(uploaded_s3_key)
            raise

    if uploaded_s3_keys is not None and uploaded_s3_key:
        uploaded_s3_keys.append(uploaded_s3_key)
    return IssueInvoiceResult(invoice=invoice, pdf_file_id=pdf_file_id)


def submit_payment_proof(
    *,
    tenant_id: uuid.UUID,
    invoice_id: uuid.UUID,
    payment_method: str,
    amount_paise: int,
    reference_number: str,
    paid_on: date,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    proof_file_id: uuid.UUID | None = None,
    notes: str = "",
    ip_address: str | None = None,
    user_agent: str = "",
) -> PaymentTransaction:
    """Record tenant NEFT/RTGS/IMPS/Cheque proof as PENDING_VERIFICATION."""
    if payment_method not in PaymentMethod.values or payment_method in {
        PaymentMethod.RAZORPAY,
        PaymentMethod.MANUAL_ADJUSTMENT,
    }:
        raise ValidationDomainError(
            f"Payment method '{payment_method}' is not enabled for tenant submission."
        )
    if amount_paise <= 0:
        raise ValidationDomainError("Payment amount_paise must be positive.")
    clean_ref = (reference_number or "").strip()
    if not clean_ref:
        raise ValidationDomainError("Bank reference / UTR number is required.")
    if paid_on > (timezone.now().date() + timedelta(days=1)):
        raise ValidationDomainError("paid_on date cannot be in the future.")

    with transaction.atomic():
        # labops_app is SELECT-only on billing_invoices (C08); use PG advisory lock
        conn = connections["default"]
        if conn.vendor == "postgresql":
            with conn.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    [f"pay_proof:{tenant_id}:{invoice_id}"],
                )
        invoice = (
            BillingInvoice.objects.for_tenant(tenant_id).filter(id=invoice_id).first()
        )
        if invoice is None:
            raise ResourceNotFoundDomainError("Billing invoice was not found.")
        if invoice.status != InvoiceStatus.ISSUED:
            raise LabOpsAPIError(
                f"Payments require ISSUED invoices (got {invoice.status}).",
                code="INVALID_STATE_TRANSITION",
                status_code=409,
            )
        if int(amount_paise) != int(invoice.total_paise):
            raise ValidationDomainError(
                "Payment amount_paise must match the invoice total_paise."
            )
        if (
            PaymentTransaction.objects.for_tenant(tenant_id)
            .filter(
                invoice_id=invoice.id,
                verification_status=PaymentVerificationStatus.PENDING_VERIFICATION,
            )
            .exists()
        ):
            raise LabOpsAPIError(
                "A pending payment proof is already awaiting verification "
                "for this invoice.",
                code="PENDING_PAYMENT_EXISTS",
                status_code=409,
            )
        if proof_file_id is not None:
            proof_rec = (
                FileRecord.objects.for_tenant(tenant_id)
                .filter(id=proof_file_id)
                .first()
            )
            if proof_rec is None:
                raise ResourceNotFoundDomainError("Payment proof file was not found.")
            if proof_rec.module != DocumentModule.BILLING:
                raise ValidationDomainError(
                    "Payment proof attachments must belong to the 'billing' module."
                )
            if proof_rec.upload_status != FileUploadStatus.AVAILABLE or (
                proof_rec.scan_status
                not in {FileScanStatus.CLEAN, FileScanStatus.SKIPPED}
            ):
                raise LabOpsAPIError(
                    "Payment proof file must be uploaded and available "
                    "before attaching.",
                    code="FILE_NOT_AVAILABLE",
                    status_code=409,
                )

        payment = PaymentTransaction.objects.create(
            tenant_id=tenant_id,
            invoice=invoice,
            payment_method=payment_method,
            amount_paise=amount_paise,
            reference_number=clean_ref[:120],
            paid_on=paid_on,
            verification_status=PaymentVerificationStatus.PENDING_VERIFICATION,
            proof_file_id=proof_file_id,
            notes=(notes or "").strip(),
        )
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="billing.payment.submitted",
            resource_type="payment_transaction",
            resource_id=payment.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "invoice_id": str(invoice.id),
                "amount_paise": amount_paise,
                "payment_method": payment_method,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return cast(PaymentTransaction, payment)


def verify_payment_transaction(
    *,
    actor_user_id: uuid.UUID,
    payment_id: uuid.UUID,
    decision: str,
    reason: str,
    notes: str = "",
    ip_address: str | None = None,
    request_id: str = "",
) -> PaymentTransaction:
    """Platform Admin verifies or rejects manual settlement proof atomically."""
    clean_decision = (decision or "").strip().upper()
    if clean_decision not in {
        PaymentVerificationStatus.VERIFIED,
        PaymentVerificationStatus.REJECTED,
    }:
        raise ValidationDomainError("decision must be 'VERIFIED' or 'REJECTED'.")
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 3:
        raise ValidationDomainError(
            "An audit reason of at least 3 characters is required."
        )
    now = timezone.now()

    with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
        assert_platform_permission(
            actor_user_id=actor_user_id, permission_code="platform.billing.verify"
        )
        payment = (
            PaymentTransaction.objects.select_for_update()
            .select_related("invoice", "invoice__subscription")
            .filter(id=payment_id)
            .first()
        )
        if payment is None:
            raise ResourceNotFoundDomainError("Payment transaction was not found.")
        if (
            payment.verification_status
            != PaymentVerificationStatus.PENDING_VERIFICATION
        ):
            raise LabOpsAPIError(
                f"Payment already processed ({payment.verification_status}).",
                code="INVALID_STATE_TRANSITION",
                status_code=409,
            )

        if clean_decision == PaymentVerificationStatus.REJECTED:
            payment.verification_status = clean_decision
            payment.verified_by_user_id = actor_user_id
            payment.verified_at = now
            if notes.strip():
                payment.notes = notes.strip()
            payment.save(
                update_fields=[
                    "verification_status",
                    "verified_by_user_id",
                    "verified_at",
                    "notes",
                ]
            )
            AuditService.log_platform_event(
                actor_user_id=actor_user_id,
                target_tenant_id=payment.tenant_id,
                action="payment.rejected",
                reason=clean_reason,
                metadata={
                    "payment_id": str(payment.id),
                    "invoice_id": str(payment.invoice_id),
                },
                ip_address=ip_address,
                request_id=request_id or None,
            )
            OutboxService.publish(
                event_type="billing.payment.rejected",
                aggregate_type="payment_transaction",
                aggregate_id=payment.id,
                tenant_id=payment.tenant_id,
                actor_user_id=actor_user_id,
                data={"payment_id": str(payment.id), "reason": clean_reason},
                idempotency_key=f"pay-rej:{payment.id}",
            )
            return cast(PaymentTransaction, payment)

        # VERIFIED -> Validate invoice, amount, tenant & subscription under locks first
        invoice = BillingInvoice.objects.select_for_update().get(id=payment.invoice_id)
        if invoice.status != InvoiceStatus.ISSUED:
            raise LabOpsAPIError(
                f"Payments can only verify ISSUED invoices (got {invoice.status}).",
                code="INVALID_STATE_TRANSITION",
                status_code=409,
            )
        if int(payment.amount_paise) != int(invoice.total_paise):
            raise LabOpsAPIError(
                "Payment amount does not match invoice total amount.",
                code="INVALID_PAYMENT_AMOUNT",
                status_code=409,
            )

        tenant = Tenant.objects.select_for_update().filter(id=payment.tenant_id).first()
        if tenant is None:
            raise ResourceNotFoundDomainError("Tenant was not found.")
        if tenant.status in {TenantStatus.SUSPENDED, TenantStatus.TERMINATED}:
            raise LabOpsAPIError(
                f"Cannot reactivate tenant in '{tenant.status}' state via payment.",
                code="TENANT_SUSPENDED"
                if tenant.status == TenantStatus.SUSPENDED
                else "INVALID_STATE_TRANSITION",
                status_code=409,
            )

        sub = Subscription.objects.select_for_update().get(id=invoice.subscription_id)
        if sub.status == SubscriptionStatus.CANCELLED:
            raise LabOpsAPIError(
                "Cannot reactivate a CANCELLED subscription via invoice settlement.",
                code="INVALID_STATE_TRANSITION",
                status_code=409,
            )

        assert_subscription_has_valid_innovation_entitlement(
            subscription_id=sub.id,
            tenant_id=payment.tenant_id,
        )

        payment.verification_status = clean_decision
        payment.verified_by_user_id = actor_user_id
        payment.verified_at = now
        if notes.strip():
            payment.notes = notes.strip()
        payment.save(
            update_fields=[
                "verification_status",
                "verified_by_user_id",
                "verified_at",
                "notes",
            ]
        )
        PaymentTransaction.objects.filter(
            invoice_id=invoice.id,
            verification_status=PaymentVerificationStatus.PENDING_VERIFICATION,
        ).exclude(id=payment.id).update(
            verification_status=PaymentVerificationStatus.REJECTED,
            verified_by_user_id=actor_user_id,
            verified_at=now,
            notes="Automatically rejected upon settlement of another payment proof.",
        )

        invoice.status = InvoiceStatus.PAID
        invoice.save(update_fields=["status"])

        anchor = now if sub.expires_at <= now else sub.expires_at
        if sub.status == SubscriptionStatus.PENDING_ACTIVATION:
            sub.starts_at = now
            anchor = now
        sub.expires_at = anchor + timedelta(days=365)
        sub.status = SubscriptionStatus.ACTIVE
        sub.renewal_status = RenewalStatus.RENEWED
        sub.activated_by_user_id = actor_user_id
        sub.save(
            update_fields=[
                "starts_at",
                "expires_at",
                "status",
                "renewal_status",
                "activated_by_user_id",
                "updated_at",
            ]
        )

        Tenant.objects.filter(id=payment.tenant_id).update(
            status=TenantStatus.ACTIVE,
            updated_at=now,
        )

        AuditService.log_platform_event(
            actor_user_id=actor_user_id,
            target_tenant_id=payment.tenant_id,
            action="payment.verified",
            reason=clean_reason,
            metadata={
                "payment_id": str(payment.id),
                "invoice_id": str(invoice.id),
                "subscription_id": str(sub.id),
                "expires_at": sub.expires_at.isoformat(),
            },
            ip_address=ip_address,
            request_id=request_id or None,
        )
        OutboxService.publish(
            event_type="billing.payment.verified",
            aggregate_type="payment_transaction",
            aggregate_id=payment.id,
            tenant_id=payment.tenant_id,
            actor_user_id=actor_user_id,
            data={
                "payment_id": str(payment.id),
                "invoice_id": str(invoice.id),
                "invoice_number": invoice.invoice_number,
                "amount_paise": int(payment.amount_paise),
            },
            idempotency_key=f"pay-ver:{payment.id}",
        )
        OutboxService.publish(
            event_type="billing.subscription.activated",
            aggregate_type="subscription",
            aggregate_id=sub.id,
            tenant_id=payment.tenant_id,
            actor_user_id=actor_user_id,
            data={
                "subscription_id": str(sub.id),
                "expires_at": sub.expires_at.isoformat(),
                "status": sub.status,
            },
            idempotency_key=f"sub-act:{payment.id}",
        )
        tid = payment.tenant_id
        transaction.on_commit(
            lambda: invalidate_subscription_cache(tid),
            using="platform_admin",
        )
        return cast(PaymentTransaction, payment)


class SupportTicketService:
    """Isolated support ticket domain service (DD §8.7 + API_SPEC §3.1)."""

    @staticmethod
    def create_ticket(
        *,
        tenant_id: uuid.UUID,
        submitted_by_membership_id: uuid.UUID,
        subject: str,
        description: str,
        priority: str = SupportTicketPriority.NORMAL,
        actor_user_id: uuid.UUID | None = None,
    ) -> SupportTicket:
        """Create a tenant-scoped support ticket cleanly under active tenant_context."""
        clean_subject = (subject or "").strip()
        clean_desc = (description or "").strip()
        if not clean_subject or not clean_desc:
            raise ValidationDomainError("Subject and description are required.")
        if priority not in SupportTicketPriority.values:
            raise ValidationDomainError(f"Invalid ticket priority '{priority}'.")
        with tenant_context(tenant_id), transaction.atomic():
            ticket = SupportTicket.objects.create(
                tenant_id=tenant_id,
                submitted_by_membership_id=submitted_by_membership_id,
                subject=clean_subject[:200],
                description=clean_desc,
                priority=priority,
                status=SupportTicketStatus.OPEN,
            )
            AuditService.log_tenant_event(
                tenant_id=tenant_id,
                action="support_ticket.created",
                resource_type="support_ticket",
                resource_id=ticket.id,
                actor_user_id=actor_user_id,
                actor_membership_id=submitted_by_membership_id,
                changes={"priority": priority, "subject": clean_subject[:200]},
            )
            return cast(SupportTicket, ticket)

    @staticmethod
    def update_ticket(
        *,
        actor_user_id: uuid.UUID,
        ticket_id: uuid.UUID,
        status: str | None = None,
        priority: str | None = None,
        assigned_platform_user_id: uuid.UUID | None = None,
        clear_assignee: bool = False,
        reason: str,
        ip_address: str | None = None,
        request_id: str = "",
    ) -> SupportTicket:
        """Triage or update support ticket status from Platform Control Plane."""
        clean_reason = (reason or "").strip()
        if len(clean_reason) < 3:
            raise ValidationDomainError(
                "An audit reason of at least 3 characters is required."
            )
        if status is not None and status not in SupportTicketStatus.values:
            raise ValidationDomainError(f"Invalid ticket status '{status}'.")
        if priority is not None and priority not in SupportTicketPriority.values:
            raise ValidationDomainError(f"Invalid ticket priority '{priority}'.")

        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            assert_platform_permission(
                actor_user_id=actor_user_id,
                permission_code=_resolve_support_permission_code(),
            )
            ticket = (
                SupportTicket.objects.select_for_update().filter(id=ticket_id).first()
            )
            if ticket is None:
                raise ResourceNotFoundDomainError("Support ticket was not found.")
            changes: dict[str, Any] = {}
            if status is not None and status != ticket.status:
                changes["status"] = {"from": ticket.status, "to": status}
                ticket.status = status
            if priority is not None and priority != ticket.priority:
                changes["priority"] = {"from": ticket.priority, "to": priority}
                ticket.priority = priority
            if clear_assignee:
                ticket.assigned_platform_user_id = None
                changes["assigned_platform_user_id"] = None
            elif assigned_platform_user_id is not None:
                assignee = (
                    User.objects.using("platform_admin")
                    .filter(
                        id=assigned_platform_user_id,
                        is_platform_admin=True,
                        status=UserStatus.ACTIVE,
                    )
                    .first()
                )
                if assignee is None:
                    raise ValidationDomainError(
                        "assigned_platform_user_id must belong to an active "
                        "platform administrator."
                    )
                ticket.assigned_platform_user_id = assigned_platform_user_id
                changes["assigned_platform_user_id"] = str(assigned_platform_user_id)
            ticket.save()
            AuditService.log_platform_event(
                actor_user_id=actor_user_id,
                target_tenant_id=ticket.tenant_id,
                action="support_ticket.updated",
                reason=clean_reason,
                metadata={"ticket_id": str(ticket.id), "changes": changes},
                ip_address=ip_address,
                request_id=request_id or None,
            )
            return cast(SupportTicket, ticket)


def cleanup_expired_idempotency_records(*, batch_limit: int = 1000) -> int:
    """Delete expired 24-hour IdempotencyRecord rows cleanly (L03)."""
    now = timezone.now()
    bounded = max(1, min(batch_limit, 5000))
    with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
        stale_ids = list(
            IdempotencyRecord.objects.filter(expires_at__lte=now)
            .order_by("expires_at")
            .values_list("id", flat=True)[:bounded]
        )
        if not stale_ids:
            return 0
        deleted, _ = IdempotencyRecord.objects.filter(id__in=stale_ids).delete()
        return int(deleted)


_ = generate_uuid7
