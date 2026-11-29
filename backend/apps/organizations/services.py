"""Tenant switching & verified membership workspace selection helpers."""

from __future__ import annotations

import uuid

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User, UserSession, UserStatus
from apps.audit.services import AuditService
from apps.core.exceptions import AuthenticationRequiredError, TenantAccessDeniedError
from apps.core.tenancy import coerce_uuid, tenant_context
from apps.organizations.models import (
    Membership,
    MembershipStatus,
    Tenant,
    TenantStatus,
)


def switch_session_tenant(
    *,
    session: UserSession,
    user: User,
    target_tenant_id: uuid.UUID | str,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Membership:
    """Validate active membership & switch active_tenant_id fail-closed."""
    if not getattr(user, "is_authenticated", False) or user.status != UserStatus.ACTIVE:
        raise AuthenticationRequiredError("Authenticated active user is required.")

    if (
        session.user_id != user.id
        or session.revoked_at is not None
        or session.expires_at <= timezone.now()
    ):
        raise AuthenticationRequiredError("Session is invalid, expired, or revoked.")

    target_tid = coerce_uuid(target_tenant_id)
    with tenant_context(target_tid), transaction.atomic():
        tenant = (
            Tenant.objects.filter(id=target_tid)
            .exclude(status__in=[TenantStatus.SUSPENDED, TenantStatus.TERMINATED])
            .first()
        )
        if tenant is None:
            raise TenantAccessDeniedError(
                "Target workspace does not exist or is suspended/terminated."
            )

        membership: Membership | None = Membership.objects.filter(
            tenant_id=target_tid,
            user_id=user.id,
            status=MembershipStatus.ACTIVE,
        ).first()
        if membership is None:
            raise TenantAccessDeniedError(
                "No active membership exists for this institution."
            )

        session.active_tenant_id = target_tid
        session.last_used_at = timezone.now()
        session.save(update_fields=["active_tenant_id", "last_used_at"])

        AuditService.log_tenant_event(
            tenant_id=target_tid,
            action="auth.tenant_switched",
            resource_type="user_session",
            resource_id=session.id,
            actor_user_id=user.id,
            actor_membership_id=membership.id,
            changes={"active_tenant_id": str(target_tid)},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return membership
