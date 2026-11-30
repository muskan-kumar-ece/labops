"""Celery transactional email dispatcher task for apps.notifications."""

from __future__ import annotations

import logging
import uuid

from django.conf import settings
from django.core.mail import send_mail

from apps.accounts.models import UserStatus
from apps.core.logging import redact_text
from apps.core.tenancy import tenant_context
from apps.notifications.models import Notification, NotificationDeliveryStatus
from apps.organizations.models import Membership, MembershipStatus
from celery import Task, shared_task

logger = logging.getLogger("labops.notifications")


@shared_task(
    bind=True,
    name="notifications.send_notification_email",
    queue="notifications",
    max_retries=3,
    ignore_result=True,
)  # type: ignore[untyped-decorator]
def send_notification_email(self: Task, tenant_id: str, notification_id: str) -> str:
    """Dispatch single notification email via configured EMAIL_BACKEND safely."""
    tid = uuid.UUID(tenant_id)
    nid = uuid.UUID(notification_id)
    backend_path = str(getattr(settings, "EMAIL_BACKEND", "") or "").lower()
    email_host = str(getattr(settings, "EMAIL_HOST", "") or "").strip()

    with tenant_context(tid):
        notif = Notification.objects.filter(tenant_id=tid, id=nid).first()
        if notif is None:
            return "MISSING"
        if "smtp" in backend_path and not email_host:
            notif.delivery_status = NotificationDeliveryStatus.SKIPPED
            notif.save(update_fields=["delivery_status"])
            return "SKIPPED"

        member = (
            Membership.objects.filter(tenant_id=tid, id=notif.recipient_membership_id)
            .select_related("user")
            .first()
        )
        if (
            member is None
            or member.status != MembershipStatus.ACTIVE
            or member.user.status != UserStatus.ACTIVE
            or not member.user.email
        ):
            notif.delivery_status = NotificationDeliveryStatus.SKIPPED
            notif.save(update_fields=["delivery_status"])
            return "SKIPPED"

        frontend_origin = str(
            getattr(settings, "FRONTEND_ORIGIN", "http://localhost:3000")
        ).rstrip("/")
        link_line = (
            f"\nOpen in LabOps: {frontend_origin}{notif.action_url}"
            if notif.action_url
            else ""
        )
        try:
            send_mail(
                subject=notif.title,
                message=f"{notif.body}{link_line}",
                from_email=str(
                    getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@labops.internal")
                ),
                recipient_list=[member.user.email],
                fail_silently=False,
            )
            notif.delivery_status = NotificationDeliveryStatus.SENT
            notif.save(update_fields=["delivery_status"])
            return "SENT"
        except Exception as exc:
            logger.warning(
                "Email delivery failed notification=%s tenant=%s err=%s detail=%s",
                nid,
                tid,
                type(exc).__name__,
                redact_text(str(exc), mask_emails=True)[:160],
            )
            if int(getattr(self.request, "retries", 0)) < int(
                getattr(self, "max_retries", 3)
            ):
                raise self.retry(
                    exc=exc,
                    countdown=30 * (2 ** int(getattr(self.request, "retries", 0))),
                ) from exc
            notif.delivery_status = NotificationDeliveryStatus.FAILED
            notif.save(update_fields=["delivery_status"])
            return "FAILED"


@shared_task(
    bind=True,
    name="notifications.send_contact_email",
    queue="notifications",
    max_retries=3,
    ignore_result=True,
)  # type: ignore[untyped-decorator]
def send_contact_email(
    self: Task,
    recipient_email: str,
    subject: str,
    body: str,
    action_url: str = "",
) -> str:
    """Dispatch transactional email to billing/invite contact without PII logs."""
    clean_email = (recipient_email or "").strip()
    if not clean_email or "@" not in clean_email:
        return "SKIPPED"
    backend_path = str(getattr(settings, "EMAIL_BACKEND", "") or "").lower()
    email_host = str(getattr(settings, "EMAIL_HOST", "") or "").strip()
    if "smtp" in backend_path and not email_host:
        return "SKIPPED"
    frontend_origin = str(
        getattr(settings, "FRONTEND_ORIGIN", "http://localhost:3000")
    ).rstrip("/")
    link_line = f"\nOpen in LabOps: {frontend_origin}{action_url}" if action_url else ""
    try:
        send_mail(
            subject=subject[:200],
            message=f"{body}{link_line}",
            from_email=str(
                getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@labops.internal")
            ),
            recipient_list=[clean_email],
            fail_silently=False,
        )
        return "SENT"
    except Exception as exc:
        logger.warning(
            "Contact email delivery failed err=%s detail=%s",
            type(exc).__name__,
            redact_text(str(exc), mask_emails=True)[:160],
        )
        if int(getattr(self.request, "retries", 0)) < int(
            getattr(self, "max_retries", 3)
        ):
            raise self.retry(
                exc=exc,
                countdown=30 * (2 ** int(getattr(self.request, "retries", 0))),
            ) from exc
        return "FAILED"
