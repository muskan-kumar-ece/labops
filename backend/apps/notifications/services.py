"""In-app inbox, non-mutable preference engine & outbox dispatch service."""

from __future__ import annotations

import hashlib
import logging
import uuid
from typing import Any, cast

from django.db import IntegrityError, connections, transaction
from django.utils import timezone

from apps.accounts.models import UserStatus
from apps.core.exceptions import ResourceNotFoundDomainError, ValidationDomainError
from apps.core.tenancy import TenantContextMissingError, active_tenant_id
from apps.notifications.models import (
    MANDATORY_NON_MUTABLE_CATEGORIES,
    Notification,
    NotificationCategory,
    NotificationChannel,
    NotificationDeliveryStatus,
    NotificationPreference,
)
from apps.organizations.models import Membership, MembershipStatus, Tenant
from apps.outbox.models import OutboxEvent
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    PermissionOverrideEffect,
    Role,
    RolePermission,
)
from celery import current_app as celery_app

logger = logging.getLogger("labops.notifications")

_EVENT_CATEGORY_MAP: tuple[tuple[str, str], ...] = (
    ("billing.", NotificationCategory.SYSTEM_BILLING),
    ("auth.", NotificationCategory.SECURITY),
    ("security.", NotificationCategory.SECURITY),
    ("organization.membership.role_", NotificationCategory.SECURITY),
    ("organization.role_", NotificationCategory.SECURITY),
    ("organization.permission", NotificationCategory.SECURITY),
    ("organization.", NotificationCategory.ORGANIZATION),
    ("platform.", NotificationCategory.SYSTEM_BILLING),
    ("labops.maintenance.", NotificationCategory.MAINTENANCE),
    ("labops.calibration.", NotificationCategory.CALIBRATION),
    ("labops.inventory.", NotificationCategory.INVENTORY),
    ("labops.booking.", NotificationCategory.BOOKINGS),
    ("labops.import.", NotificationCategory.ORGANIZATION),
    ("labops.asset.", NotificationCategory.ORGANIZATION),
    ("labops.laboratory.", NotificationCategory.ORGANIZATION),
    ("researchops.milestone.", NotificationCategory.RESEARCH_MILESTONES),
    ("researchops.", NotificationCategory.RESEARCH_PROJECTS),
    ("industryops.", NotificationCategory.INDUSTRY_MOUS),
)


def _normalize_dedup_key(raw: str) -> str:
    """Keep distinct deterministic dedup keys <=160 chars without suffix truncation."""
    clean = (raw or "").strip()
    if not clean:
        return ""
    if len(clean) <= 160:
        return clean
    digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:32]
    return f"{clean[:127]}:{digest}"


def categorize_event_type(event_type: str) -> str:
    """Resolve NotificationCategory from event_type prefix safely."""
    clean = (event_type or "").strip().lower()
    for prefix, category in _EVENT_CATEGORY_MAP:
        if clean.startswith(prefix):
            return category
    return NotificationCategory.ORGANIZATION


def _enqueue_email_task(tenant_id: uuid.UUID, notification_id: uuid.UUID) -> None:
    try:
        celery_app.send_task(
            "notifications.send_notification_email",
            args=[str(tenant_id), str(notification_id)],
            queue="notifications",
        )
    except Exception:
        logger.warning(
            "Unable to queue notification email id=%s; alert stored in-app.",
            notification_id,
        )


def list_member_notifications(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    is_read: bool | None = None,
) -> tuple[Any, int]:
    """Return `(queryset, unread_count)` strictly filtered to caller's membership."""
    if active_tenant_id() != tenant_id:
        raise TenantContextMissingError("Notification list requires tenant_context().")
    base_qs = Notification.objects.filter(
        tenant_id=tenant_id,
        recipient_membership_id=membership_id,
        channel__in=[NotificationChannel.IN_APP, NotificationChannel.BOTH],
    )
    unread_count = int(base_qs.filter(is_read=False).count())
    qs = base_qs.order_by("-created_at")
    if is_read is not None:
        qs = qs.filter(is_read=is_read)
    return qs, unread_count


def mark_notification_read(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    notification_id: uuid.UUID,
) -> Notification:
    """Mark single notification read; returns 404 on cross-member or cross-tenant."""
    if active_tenant_id() != tenant_id:
        raise TenantContextMissingError(
            "Notification update requires tenant_context()."
        )
    notif = Notification.objects.filter(
        tenant_id=tenant_id,
        recipient_membership_id=membership_id,
        channel__in=[NotificationChannel.IN_APP, NotificationChannel.BOTH],
        id=notification_id,
    ).first()
    if notif is None:
        raise ResourceNotFoundDomainError("Notification was not found.")
    if not notif.is_read:
        notif.is_read = True
        notif.read_at = timezone.now()
        notif.save(update_fields=["is_read", "read_at"])
    return cast(Notification, notif)


def mark_all_notifications_read(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
) -> int:
    """Bulk mark caller's unread notifications as read."""
    if active_tenant_id() != tenant_id:
        raise TenantContextMissingError("mark_all requires active tenant_context().")
    updated = Notification.objects.filter(
        tenant_id=tenant_id,
        recipient_membership_id=membership_id,
        channel__in=[NotificationChannel.IN_APP, NotificationChannel.BOTH],
        is_read=False,
    ).update(is_read=True, read_at=timezone.now())
    return int(updated)


def get_effective_preferences(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
) -> list[dict[str, Any]]:
    """Return all 10 notification preference categories with defaults."""
    if active_tenant_id() != tenant_id:
        raise TenantContextMissingError("Preferences read requires tenant_context().")
    existing = {
        pref.event_category: pref
        for pref in NotificationPreference.objects.filter(
            tenant_id=tenant_id, membership_id=membership_id
        )
    }
    rows: list[dict[str, Any]] = []
    for cat_code, cat_label in NotificationCategory.choices:
        pref = existing.get(cat_code)
        is_mutable = cat_code not in MANDATORY_NON_MUTABLE_CATEGORIES
        rows.append(
            {
                "event_category": cat_code,
                "label": str(cat_label),
                "in_app_enabled": True
                if not is_mutable or pref is None
                else bool(pref.in_app_enabled),
                "email_enabled": True
                if not is_mutable or pref is None
                else bool(pref.email_enabled),
                "is_mutable": is_mutable,
            }
        )
    return rows


def update_member_preferences(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    preferences_patch: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Update notification preferences while forbidding mute of critical categories."""
    if active_tenant_id() != tenant_id:
        raise TenantContextMissingError("Preferences update requires tenant_context().")
    valid_cats = frozenset(NotificationCategory.values)
    for item in preferences_patch:
        cat = str(item.get("event_category") or "").strip()
        if cat not in valid_cats:
            raise ValidationDomainError(f"Unsupported event_category '{cat}'.")
        in_app = bool(item.get("in_app_enabled", True))
        email = bool(item.get("email_enabled", True))
        if cat in MANDATORY_NON_MUTABLE_CATEGORIES and (not in_app or not email):
            raise ValidationDomainError(
                f"Notification category '{cat}' is mandatory and cannot be disabled."
            )

    with transaction.atomic():
        for item in preferences_patch:
            cat = str(item["event_category"]).strip()
            in_app = bool(item.get("in_app_enabled", True))
            email = bool(item.get("email_enabled", True))
            NotificationPreference.objects.update_or_create(
                tenant_id=tenant_id,
                membership_id=membership_id,
                event_category=cat,
                defaults={"in_app_enabled": in_app, "email_enabled": email},
            )
    return get_effective_preferences(tenant_id=tenant_id, membership_id=membership_id)


def dispatch_notification_to_member(
    *,
    tenant_id: uuid.UUID,
    recipient_membership_id: uuid.UUID,
    event_type: str,
    title: str,
    body: str,
    action_url: str = "",
    dedup_key: str = "",
    send_email: bool = True,
) -> Notification | None:
    """Create dedup-safe Notification respecting preferences (unless mandatory)."""
    category = categorize_event_type(event_type)
    is_mandatory = category in MANDATORY_NON_MUTABLE_CATEGORIES

    in_app_ok = True
    email_ok = send_email
    if not is_mandatory:
        pref = NotificationPreference.objects.filter(
            tenant_id=tenant_id,
            membership_id=recipient_membership_id,
            event_category=category,
        ).first()
        if pref is not None:
            in_app_ok = bool(pref.in_app_enabled)
            email_ok = send_email and bool(pref.email_enabled)
    else:
        in_app_ok = True
        email_ok = send_email

    if not in_app_ok and not email_ok:
        return None

    channel = (
        NotificationChannel.BOTH
        if (in_app_ok and email_ok)
        else (NotificationChannel.IN_APP if in_app_ok else NotificationChannel.EMAIL)
    )
    delivery = (
        NotificationDeliveryStatus.PENDING
        if email_ok
        else NotificationDeliveryStatus.SENT
    )

    clean_dedup = _normalize_dedup_key(dedup_key)
    try:
        with transaction.atomic():
            notif = cast(
                Notification,
                Notification.objects.create(
                    tenant_id=tenant_id,
                    recipient_membership_id=recipient_membership_id,
                    event_type=event_type[:120],
                    channel=channel,
                    title=title[:200],
                    body=body,
                    action_url=action_url[:255],
                    delivery_status=delivery,
                    dedup_key=clean_dedup,
                ),
            )
            if email_ok:
                nid = notif.id
                transaction.on_commit(lambda: _enqueue_email_task(tenant_id, nid))
            return notif
    except IntegrityError:
        if clean_dedup:
            existing = Notification.objects.filter(
                tenant_id=tenant_id,
                recipient_membership_id=recipient_membership_id,
                dedup_key=clean_dedup,
            ).first()
            if existing is not None:
                return cast(Notification, existing)
        raise


def _resolve_billing_recipient_memberships(tenant_id: uuid.UUID) -> list[uuid.UUID]:
    """Resolve active members with effective `billing.subscription.manage` RBAC."""
    active_ids = set(
        Membership.objects.filter(
            tenant_id=tenant_id,
            status=MembershipStatus.ACTIVE,
            user__status=UserStatus.ACTIVE,
        ).values_list("id", flat=True)
    )
    if not active_ids:
        return []

    active_role_ids = list(
        Role.objects.filter(tenant_id=tenant_id, is_active=True).values_list(
            "id", flat=True
        )
    )
    billing_role_ids = (
        list(
            RolePermission.objects.filter(
                tenant_id=tenant_id,
                role_id__in=active_role_ids,
                permission__code="billing.subscription.manage",
            ).values_list("role_id", flat=True)
        )
        if active_role_ids
        else []
    )
    role_members = (
        set(
            MembershipRole.objects.filter(
                tenant_id=tenant_id,
                membership_id__in=active_ids,
                role_id__in=billing_role_ids,
            ).values_list("membership_id", flat=True)
        )
        if billing_role_ids
        else set()
    )
    grants = set(
        MembershipPermission.objects.filter(
            tenant_id=tenant_id,
            membership_id__in=active_ids,
            permission__code="billing.subscription.manage",
            effect=PermissionOverrideEffect.GRANT,
        ).values_list("membership_id", flat=True)
    )
    denies = set(
        MembershipPermission.objects.filter(
            tenant_id=tenant_id,
            membership_id__in=active_ids,
            permission__code="billing.subscription.manage",
            effect=PermissionOverrideEffect.DENY,
        ).values_list("membership_id", flat=True)
    )
    return sorted(((role_members | grants) - denies) & active_ids, key=str)


def _enqueue_contact_email(
    recipient_email: str, subject: str, body: str, action_url: str
) -> None:
    def _dispatch() -> None:
        try:
            celery_app.send_task(
                "notifications.send_contact_email",
                args=[recipient_email, subject, body, action_url],
                queue="notifications",
            )
        except Exception:
            logger.warning("Unable to queue contact email task.")

    aliases = (
        ("default", "platform_admin")
        if active_tenant_id() is not None
        else ("platform_admin", "default")
    )
    for db_alias in aliases:
        if db_alias in connections and connections[db_alias].in_atomic_block:
            transaction.on_commit(_dispatch, using=db_alias)
            return
    _dispatch()


def _format_event_copy(event: OutboxEvent) -> tuple[str, str, str, str]:
    data = event.payload.get("data", {}) if isinstance(event.payload, dict) else {}
    ev = event.event_type
    if ev == "billing.invoice.issued":
        inv_num = str(data.get("invoice_number", ""))
        inv_id = str(data.get("invoice_id") or inv_num)
        return (
            f"New Invoice Issued ({inv_num})".strip(),
            f"Invoice {inv_num} is ready for payment and UTR confirmation.",
            "/billing",
            f"inv_issued:{inv_id}",
        )
    if ev == "billing.subscription.renewal_due":
        days = data.get("milestone_days", data.get("days_remaining", ""))
        return (
            f"Subscription Renewal Due ({days}d notice)",
            f"Your institutional subscription expires soon ({days}-day window).",
            "/billing",
            str(event.idempotency_key),
        )
    if ev == "billing.subscription.grace_entered":
        return (
            "Subscription Entered Grace Period",
            "Operational writes are paused during your renewal grace window. "
            "Billing and exports remain available.",
            "/billing",
            str(event.idempotency_key),
        )
    if ev == "billing.subscription.expired":
        return (
            "Subscription Expired — Restricted Mode",
            "Subscription grace period has ended. Historical reads, billing "
            "settlement, and full data exports remain accessible.",
            "/billing",
            str(event.idempotency_key),
        )
    if ev == "billing.subscription.activated":
        return (
            "Subscription Activated",
            "Your institutional LabOps subscription is now active.",
            "/billing",
            str(event.idempotency_key),
        )
    if ev == "billing.payment.verified":
        inv_num = str(data.get("invoice_number", ""))
        return (
            f"Payment Verified ({inv_num})".strip(),
            "Manual transfer proof was verified and your subscription is active.",
            "/billing",
            str(event.idempotency_key),
        )
    if ev == "billing.payment.rejected":
        return (
            "Payment Proof Requires Attention",
            "Submitted payment proof could not be verified. Check billing details.",
            "/billing",
            str(event.idempotency_key),
        )
    if ev == "platform.tenant.onboarded":
        slug = str(data.get("slug", ""))
        return (
            f"Welcome to LabOps ({slug})".strip(),
            "Your institutional workspace has been provisioned. Sign in or accept "
            "your administrator invitation to configure campuses and staff.",
            "/accept-invite",
            str(event.idempotency_key),
        )
    if ev == "organization.invitation.sent":
        return (
            "LabOps Workspace Invitation Issued",
            "You have been invited to join your institution on LabOps.",
            "/accept-invite",
            str(event.idempotency_key),
        )
    if ev == "organization.invitation.accepted":
        member_name = str(data.get("full_name", "")).strip() or "A team member"
        return (
            "Staff Invitation Accepted",
            f"{member_name} has accepted the invitation and joined your workspace.",
            "/organization/members",
            str(event.idempotency_key),
        )
    if ev.startswith(("organization.role_", "organization.membership.role_")):
        return (
            "Workspace Role or Permissions Updated",
            "Your workspace role assignments or permissions were updated by an "
            "administrator.",
            "/notifications",
            str(event.idempotency_key),
        )
    if ev == "labops.booking.impact_flagged":
        impact_reason = str(data.get("impact_reason", "")).strip()
        if impact_reason == "RESEARCH_PROJECT_CANCELLED":
            project_code = str(
                data.get("project_code", "") or data.get("resource_code", "")
            ).strip()
            project_title = str(
                data.get("project_title", "") or data.get("resource_name", "")
            ).strip()
            affected_count = int(data.get("affected_count") or 1)
            action_url = str(data.get("action_url", "") or "/labops/bookings").strip()
            code_label = f" ({project_code})" if project_code else ""
            proj_label = project_title or project_code or "Research Project"
            return (
                f"Booking Review Required{code_label}",
                (
                    f"{affected_count} upcoming approved booking(s) linked to "
                    f"cancelled research project '{proj_label}'{code_label} require "
                    "approver review. Original bookings remain APPROVED until reviewed."
                ),
                action_url,
                str(event.idempotency_key),
            )
        code = str(data.get("resource_code", "")).strip()
        name = str(data.get("resource_name", "")).strip()
        label = f"{name} ({code})" if name and code else (name or code or "resource")
        reason = str(
            data.get("detail_reason", "") or data.get("impact_reason", "")
        ).strip()
        action_url = str(data.get("action_url", "") or "/notifications").strip()
        return (
            f"Upcoming Booking Impacted: {label}",
            (
                f"An upcoming reservation on {label} was flagged due to a resource "
                f"update ({reason}). Your booking remains active pending review."
                if reason
                else f"An upcoming reservation on {label} was flagged for review."
            ),
            action_url,
            str(event.idempotency_key),
        )
    if ev == "labops.booking.impact_cleared":
        code = str(data.get("resource_code", "")).strip()
        name = str(data.get("resource_name", "")).strip()
        label = f"{name} ({code})" if name and code else (name or code or "resource")
        reason = str(data.get("clearance_reason", "")).strip()
        action_url = str(data.get("action_url", "") or "/notifications").strip()
        return (
            f"Upcoming Booking Restored: {label}",
            (
                f"{label} is available again ({reason}). The outage warning on "
                "your active reservation has been cleared."
                if reason
                else (
                    f"{label} is available again. The outage warning on your active "
                    "reservation has been cleared."
                )
            ),
            action_url,
            str(event.idempotency_key),
        )
    if ev == "labops.booking.requested":
        code = str(data.get("resource_code", "")).strip()
        name = str(data.get("resource_name", "")).strip()
        label = name or code or "resource"
        starts_at = str(data.get("starts_at", "")).strip()
        ends_at = str(data.get("ends_at", "")).strip()
        window_text = f" ({starts_at} to {ends_at})" if starts_at and ends_at else ""
        action_url = str(data.get("action_url", "") or "/labops/bookings").strip()
        return (
            f"Booking Approval Requested: {label}",
            f"A reservation request for {label}{window_text} is awaiting approval.",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "labops.booking.approved":
        label = str(
            data.get("resource_name", "") or data.get("resource_code", "") or "resource"
        ).strip()
        starts_at = str(data.get("starts_at", "")).strip()
        ends_at = str(data.get("ends_at", "")).strip()
        window_text = f" ({starts_at} to {ends_at})" if starts_at and ends_at else ""
        action_url = str(data.get("action_url", "") or "/labops/bookings").strip()
        return (
            f"Booking Approved: {label}",
            f"Your reservation request for {label}{window_text} has been approved.",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "labops.booking.rejected":
        label = str(
            data.get("resource_name", "") or data.get("resource_code", "") or "resource"
        ).strip()
        remarks = str(data.get("remarks", "")).strip()
        action_url = str(data.get("action_url", "") or "/labops/bookings").strip()
        return (
            f"Booking Rejected: {label}",
            (
                f"Your reservation request for {label} was rejected ({remarks})."
                if remarks
                else f"Your reservation request for {label} was rejected."
            ),
            action_url,
            str(event.idempotency_key),
        )
    if ev == "labops.booking.cancelled":
        label = str(
            data.get("resource_name", "") or data.get("resource_code", "") or "resource"
        ).strip()
        remarks = str(data.get("remarks", "")).strip()
        action_url = str(data.get("action_url", "") or "/labops/bookings").strip()
        return (
            f"Booking Cancelled: {label}",
            (
                f"A reservation for {label} was cancelled ({remarks})."
                if remarks
                else f"A reservation for {label} was cancelled."
            ),
            action_url,
            str(event.idempotency_key),
        )
    if ev == "labops.import.completed":
        imp_type = str(data.get("import_type", "") or "ASSETS").strip().upper()
        imported = int(data.get("imported_rows", 0) or 0)
        failed = int(data.get("failed_rows", 0) or 0)
        action_url = str(data.get("action_url", "") or "/labops/assets/import").strip()
        suffix = f" ({failed} row(s) skipped)" if failed else ""
        return (
            f"Bulk {imp_type.title()} Import Completed",
            f"Successfully imported {imported} {imp_type.lower()} record(s){suffix}.",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "labops.asset.transferred":
        code = str(data.get("asset_code", "")).strip()
        dest = str(data.get("to_laboratory_code", "")).strip()
        aid = str(data.get("asset_id", "")).strip()
        action_url = f"/labops/assets/{aid}" if aid else "/labops/assets"
        return (
            f"Asset Transferred ({code})".strip(),
            (
                f"Equipment {code} was transferred to laboratory {dest}."
                if dest
                else f"Equipment {code} was transferred to another laboratory."
            ),
            action_url,
            str(event.idempotency_key),
        )
    if ev in {"labops.asset.assigned", "labops.asset.unassigned"}:
        code = str(data.get("asset_code", "")).strip()
        name = str(data.get("name", "")).strip()
        label = f"{name} ({code})" if name and code else (code or name or "equipment")
        aid = str(data.get("asset_id", "")).strip()
        action_url = f"/labops/assets/{aid}" if aid else "/labops/assets"
        assigned = ev == "labops.asset.assigned"
        prefix = "Custodian Assigned" if assigned else "Custodian Unassigned"
        return (
            f"{prefix} ({code})" if code else prefix,
            (
                f"You have been assigned as custodian for {label}."
                if assigned
                else f"Your custodian assignment for {label} has been closed."
            ),
            action_url,
            str(event.idempotency_key),
        )
    if ev in {"labops.asset.decommissioned", "labops.asset.disposed"}:
        code = str(data.get("asset_code", "")).strip()
        to_st = str(data.get("to_status", "")).strip()
        aid = str(data.get("asset_id", "")).strip()
        action_url = f"/labops/assets/{aid}" if aid else "/labops/assets"
        return (
            f"Asset {to_st.title() or 'Retired'} ({code})".strip(),
            f"Equipment {code} transitioned to {to_st}.",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "labops.maintenance.reported":
        tnum = str(data.get("ticket_number", "")).strip()
        code = str(data.get("asset_code", "")).strip()
        tid = str(data.get("ticket_id", "")).strip()
        action_url = f"/labops/maintenance/{tid}" if tid else "/labops/maintenance"
        return (
            f"Maintenance Reported: {tnum}" if tnum else "Maintenance Fault Reported",
            f"Fault reported on {code or 'laboratory equipment'}: "
            f"{str(data.get('title', '')).strip() or 'Review required'}.",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "labops.maintenance.assigned":
        tnum = str(data.get("ticket_number", "")).strip()
        tid = str(data.get("ticket_id", "")).strip()
        action_url = f"/labops/maintenance/{tid}" if tid else "/labops/maintenance"
        return (
            f"Maintenance Ticket Assigned: {tnum}"
            if tnum
            else "Maintenance Ticket Assigned",
            f"You have been assigned maintenance ticket {tnum} for "
            f"{str(data.get('asset_code', '')).strip() or 'equipment'}.",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "labops.maintenance.status_changed":
        tnum = str(data.get("ticket_number", "")).strip()
        to_st = str(data.get("to_status", "")).strip()
        tid = str(data.get("ticket_id", "")).strip()
        action_url = f"/labops/maintenance/{tid}" if tid else "/labops/maintenance"
        return (
            f"Maintenance {to_st.replace('_', ' ').title()}: {tnum}"
            if tnum
            else "Maintenance Ticket Updated",
            f"Maintenance ticket {tnum} transitioned to {to_st}.",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "labops.maintenance.closed":
        tnum = str(data.get("ticket_number", "")).strip()
        code = str(data.get("asset_code", "")).strip()
        tid = str(data.get("ticket_id", "")).strip()
        action_url = f"/labops/maintenance/{tid}" if tid else "/labops/maintenance"
        return (
            f"Maintenance Closed: {tnum}" if tnum else "Maintenance Ticket Closed",
            f"Ticket {tnum} on {code or 'equipment'} has been verified and closed.",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "labops.calibration.due_soon":
        code = str(data.get("asset_code", "")).strip()
        name = str(data.get("asset_name", "")).strip()
        due = str(data.get("next_due_date", "")).strip()
        aid = str(data.get("asset_id", "")).strip()
        days_left = data.get("days_left", "")
        label = f"{name} ({code})" if name and code else (code or name or "equipment")
        action_url = (
            f"/labops/calibration?asset_id={aid}" if aid else "/labops/calibration"
        )
        return (
            f"Calibration Due Soon: {code or label}",
            f"{label} calibration is due on {due} ({days_left} day(s) remaining).",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "labops.calibration.overdue":
        code = str(data.get("asset_code", "")).strip()
        name = str(data.get("asset_name", "")).strip()
        due = str(data.get("next_due_date", "")).strip()
        aid = str(data.get("asset_id", "")).strip()
        label = f"{name} ({code})" if name and code else (code or name or "equipment")
        action_url = (
            f"/labops/calibration?asset_id={aid}" if aid else "/labops/calibration"
        )
        return (
            f"Calibration Overdue: {code or label}",
            f"{label} calibration expired on {due}. Schedule recalibration promptly.",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "labops.calibration.failed":
        code = str(data.get("asset_code", "")).strip()
        name = str(data.get("asset_name", "")).strip()
        aid = str(data.get("asset_id", "")).strip()
        label = f"{name} ({code})" if name and code else (code or name or "equipment")
        action_url = (
            f"/labops/calibration?asset_id={aid}" if aid else "/labops/calibration"
        )
        return (
            f"Calibration Failed: {code or label}",
            f"{label} recorded a FAIL calibration outcome. Review equipment status.",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "labops.inventory.low_stock":
        sku = str(data.get("sku", "")).strip()
        name = str(data.get("consumable_name", "")).strip()
        qty = str(data.get("current_qty", "")).strip()
        threshold = str(data.get("min_threshold", "")).strip()
        uom = str(data.get("unit_of_measure", "UNITS")).strip() or "UNITS"
        cid = str(data.get("consumable_id", "")).strip()
        label = f"{name} ({sku})" if name and sku else (name or sku or "Consumable")
        action_url = str(
            data.get("action_url", "")
            or (
                f"/labops/inventory?consumable_id={cid}" if cid else "/labops/inventory"
            )
        ).strip()
        return (
            f"Low Stock Alert: {sku or label}",
            (
                f"{label} stock is {qty} {uom} (minimum threshold: {threshold} {uom})."
                if qty and threshold
                else f"{label} reached its minimum stock threshold."
            ),
            action_url,
            str(event.idempotency_key),
        )
    if ev == "researchops.project.created":
        proj_id = str(data.get("project_id", "")).strip()
        proj_code = str(data.get("project_code", "")).strip()
        proj_title = str(data.get("title", "")).strip() or "Research Project"
        status_val = str(data.get("status", "")).strip()
        action_url = (
            f"/researchops/projects/{proj_id}" if proj_id else "/researchops/projects"
        )
        code_prefix = f" ({proj_code})" if proj_code else ""
        status_note = f" in status {status_val}" if status_val else ""
        return (
            f"Research Project Created{code_prefix}",
            f"Project '{proj_title}'{code_prefix} was created{status_note}.",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "researchops.project.status_changed":
        proj_id = str(data.get("project_id", "")).strip()
        proj_code = str(data.get("project_code", "")).strip()
        proj_title = str(data.get("title", "")).strip() or "Research Project"
        from_status = str(data.get("from_status", "")).strip()
        to_status = str(data.get("to_status", "")).strip()
        action_url = (
            f"/researchops/projects/{proj_id}" if proj_id else "/researchops/projects"
        )
        code_prefix = f" ({proj_code})" if proj_code else ""
        transition_note = (
            f"transitioned from {from_status} to {to_status}"
            if from_status and to_status
            else f"moved to {to_status}"
            if to_status
            else "updated its status"
        )
        return (
            f"Project Status Updated{code_prefix}: {to_status or 'Updated'}",
            f"Project '{proj_title}'{code_prefix} {transition_note}.",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "researchops.project.assigned":
        proj_id = str(data.get("project_id", "")).strip()
        proj_code = str(data.get("project_code", "")).strip()
        proj_title = str(data.get("title", "")).strip() or "Research Project"
        member_role = str(data.get("member_role", "")).strip() or "TEAM_MEMBER"
        action_url = (
            f"/researchops/projects/{proj_id}" if proj_id else "/researchops/projects"
        )
        code_prefix = f" ({proj_code})" if proj_code else ""
        return (
            f"Assigned to Research Project{code_prefix}",
            f"You were assigned to project '{proj_title}'{code_prefix} "
            f"as {member_role}.",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "researchops.project.guide_assigned":
        proj_id = str(data.get("project_id", "")).strip()
        proj_code = str(data.get("project_code", "")).strip()
        proj_title = str(data.get("title", "")).strip() or "Research Project"
        guide_role = str(data.get("guide_role", "")).strip() or "GUIDE"
        action_url = (
            f"/researchops/projects/{proj_id}" if proj_id else "/researchops/projects"
        )
        code_prefix = f" ({proj_code})" if proj_code else ""
        return (
            f"Faculty Guide Assigned{code_prefix}",
            f"A {guide_role} was assigned to project '{proj_title}'{code_prefix}.",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "researchops.milestone.approaching":
        proj_code = str(data.get("project_code", "")).strip()
        ms_title = str(data.get("milestone_title", "")).strip() or "Milestone"
        due = str(data.get("due_date", "")).strip()
        proj_id = str(data.get("project_id", "")).strip()
        days_left = data.get("days_remaining")
        fallback_url = (
            f"/researchops/projects/{proj_id}?tab=milestones"
            if proj_id
            else "/researchops/projects"
        )
        raw_url = str(data.get("action_url", "") or "").strip()
        action_url = (
            raw_url
            if raw_url.startswith("/") and not raw_url.startswith("//")
            else fallback_url
        )
        title_prefix = (
            f"Milestone Due Soon ({proj_code})" if proj_code else "Milestone Due Soon"
        )
        proj_label = f" for project {proj_code}" if proj_code else ""
        if days_left == 0 and due:
            due_phrase = f"is due today ({due})."
        elif days_left is not None and due:
            due_phrase = f"is due on {due} ({days_left} day(s) remaining)."
        elif due:
            due_phrase = f"is due on {due}."
        else:
            due_phrase = "is approaching its deadline."
        return (
            f"{title_prefix}: {ms_title}",
            f"Milestone '{ms_title}'{proj_label} {due_phrase}",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "researchops.milestone.overdue":
        proj_code = str(data.get("project_code", "")).strip()
        ms_title = str(data.get("milestone_title", "")).strip() or "Milestone"
        due = str(data.get("due_date", "")).strip()
        proj_id = str(data.get("project_id", "")).strip()
        fallback_url = (
            f"/researchops/projects/{proj_id}?tab=milestones"
            if proj_id
            else "/researchops/projects"
        )
        raw_url = str(data.get("action_url", "") or "").strip()
        action_url = (
            raw_url
            if raw_url.startswith("/") and not raw_url.startswith("//")
            else fallback_url
        )
        title_prefix = (
            f"Milestone Overdue ({proj_code})" if proj_code else "Milestone Overdue"
        )
        proj_label = f" for project {proj_code}" if proj_code else ""
        due_phrase = f" ({due})" if due else ""
        return (
            f"{title_prefix}: {ms_title}",
            f"Milestone '{ms_title}'{proj_label} passed its due date{due_phrase} "
            "and is now OVERDUE.",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "industryops.mou.expiring":
        mou_id = str(data.get("mou_id", "")).strip()
        ref_num = str(data.get("reference_number", "")).strip()
        mou_title = str(data.get("title", "")).strip() or "MoU Agreement"
        company_name = str(data.get("company_name", "")).strip()
        end_date = str(data.get("end_date", "")).strip()
        days_left = data.get("days_left")
        threshold = str(data.get("threshold", "")).strip().lower()
        fallback_url = f"/industryops/mous/{mou_id}" if mou_id else "/industryops/mous"
        raw_url = str(data.get("action_url", "") or "").strip()
        action_url = (
            raw_url
            if raw_url.startswith("/") and not raw_url.startswith("//")
            else fallback_url
        )
        label = ref_num or mou_title
        ref_note = f" ({ref_num})" if ref_num else ""
        comp_note = f" with {company_name}" if company_name else ""
        if threshold == "expired" or (isinstance(days_left, int) and days_left < 0):
            return (
                f"MoU Expired: {label}",
                (
                    f"MoU '{mou_title}'{ref_note}{comp_note} expired on {end_date}."
                    if end_date
                    else f"MoU '{mou_title}'{ref_note}{comp_note} has expired."
                ),
                action_url,
                str(event.idempotency_key),
            )
        if days_left == 0:
            return (
                f"MoU Expires Today: {label}",
                (
                    f"MoU '{mou_title}'{ref_note}{comp_note} expires today "
                    f"({end_date})."
                    if end_date
                    else f"MoU '{mou_title}'{ref_note}{comp_note} expires today."
                ),
                action_url,
                str(event.idempotency_key),
            )
        days_suffix = (
            f" ({days_left} day(s) remaining)." if isinstance(days_left, int) else "."
        )
        end_phrase = f"on {end_date}" if end_date else "soon"
        window_note = (
            f" ({days_left}d)"
            if isinstance(days_left, int)
            else f" ({threshold})"
            if threshold
            else ""
        )
        return (
            f"MoU Expiring Soon{window_note}: {label}",
            f"MoU '{mou_title}'{ref_note}{comp_note} expires {end_phrase}{days_suffix}",
            action_url,
            str(event.idempotency_key),
        )
    if ev == "industryops.internship.deadline_approaching":
        opp_title = str(data.get("title", "")).strip() or "Internship Opportunity"
        company_name = str(data.get("company_name", "")).strip()
        deadline_str = str(data.get("application_deadline", "")).strip()
        days_left = data.get("days_left")
        raw_url = str(data.get("action_url", "") or "").strip()
        action_url = (
            raw_url
            if raw_url.startswith("/") and not raw_url.startswith("//")
            else "/industryops/internships"
        )
        comp_note = f" with {company_name}" if company_name else ""
        if days_left == 0:
            body_text = (
                f"Internship '{opp_title}'{comp_note} closes for applications today "
                f"({deadline_str})."
                if deadline_str
                else (
                    f"Internship '{opp_title}'{comp_note} closes for "
                    "applications today."
                )
            )
            return (
                f"Internship Deadline Today: {opp_title}",
                body_text,
                action_url,
                str(event.idempotency_key),
            )
        days_suffix = (
            f" ({days_left} day(s) remaining)." if isinstance(days_left, int) else "."
        )
        end_phrase = f"on {deadline_str}" if deadline_str else "soon"
        return (
            f"Internship Deadline Approaching: {opp_title}",
            f"Internship '{opp_title}'{comp_note} closes {end_phrase}{days_suffix}",
            action_url,
            str(event.idempotency_key),
        )
    if ev.startswith(("auth.", "security.")):
        return (
            "Security Alert",
            "A security-sensitive account event occurred on your LabOps workspace.",
            "/notifications",
            str(event.idempotency_key),
        )
    return (
        f"LabOps Alert: {ev}",
        "An institutional workflow event occurred.",
        "/notifications",
        str(event.idempotency_key),
    )


def handle_outbox_event_for_notifications(event: OutboxEvent) -> None:
    """Layer-3 outbox consumer (`notifications_v1`) creating member & contact alerts."""
    if event.tenant_id is None:
        return
    data = event.payload.get("data", {}) if isinstance(event.payload, dict) else {}
    title, body, action_url, base_dedup = _format_event_copy(event)

    if event.event_type == "platform.tenant.onboarded" and isinstance(data, dict):
        owner_email = str(data.get("owner_email") or "").strip()
        if owner_email:
            _enqueue_contact_email(owner_email, title, body, action_url)

    if event.event_type == "organization.invitation.sent" and isinstance(data, dict):
        invitee_email = str(data.get("recipient_email") or "").strip()
        if invitee_email:
            _enqueue_contact_email(invitee_email, title, body, action_url)

    raw_recipients = (
        data.get("recipient_membership_ids") if isinstance(data, dict) else None
    )
    recipient_ids: list[uuid.UUID] = []
    if isinstance(raw_recipients, list):
        parsed_ids: list[uuid.UUID] = []
        for rid in raw_recipients:
            try:
                parsed_ids.append(uuid.UUID(str(rid)))
            except ValueError:
                continue
        if parsed_ids:
            recipient_ids = list(
                Membership.objects.filter(
                    tenant_id=event.tenant_id,
                    id__in=parsed_ids,
                    status=MembershipStatus.ACTIVE,
                    user__status=UserStatus.ACTIVE,
                ).values_list("id", flat=True)
            )
    elif event.event_type.startswith("billing."):
        recipient_ids = _resolve_billing_recipient_memberships(event.tenant_id)
        tenant_row = (
            Tenant.objects.filter(id=event.tenant_id)
            .values_list("billing_email", flat=True)
            .first()
        )
        billing_email = str(tenant_row or "").strip()
        if billing_email:
            member_emails = {
                str(e).strip().lower()
                for e in Membership.objects.filter(
                    tenant_id=event.tenant_id, id__in=recipient_ids
                ).values_list("user__email", flat=True)
                if e
            }
            if billing_email.lower() not in member_emails:
                _enqueue_contact_email(billing_email, title, body, action_url)
    elif isinstance(data, dict) and data.get("target_membership_id"):
        try:
            target_mid = uuid.UUID(str(data["target_membership_id"]))
            recipient_ids = list(
                Membership.objects.filter(
                    tenant_id=event.tenant_id,
                    id=target_mid,
                    status=MembershipStatus.ACTIVE,
                    user__status=UserStatus.ACTIVE,
                ).values_list("id", flat=True)
            )
        except ValueError:
            recipient_ids = []

    if not recipient_ids:
        return

    for mid in set(recipient_ids):
        dedup = _normalize_dedup_key(f"{base_dedup}:{mid}") if base_dedup else ""
        dispatch_notification_to_member(
            tenant_id=event.tenant_id,
            recipient_membership_id=mid,
            event_type=event.event_type,
            title=title,
            body=body,
            action_url=action_url,
            dedup_key=dedup,
            send_email=True,
        )
