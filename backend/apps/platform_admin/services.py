"""Isolated Platform Control Plane services (super-admin tenant & MFA governance)."""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.auth_crypto import generate_opaque_token, hash_token
from apps.accounts.models import User, UserSession
from apps.audit.services import AuditService
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import tenant_context
from apps.organizations.models import (
    Campus,
    InstitutionType,
    Invitation,
    InvitationStatus,
    OrgUnitStatus,
    Tenant,
    TenantStatus,
)
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import assert_platform_permission
from apps.permissions.role_services import seed_tenant_default_roles
from apps.subscriptions.models import (
    Subscription,
    SubscriptionPlan,
    SubscriptionStatus,
)
from apps.subscriptions.services import (
    invalidate_subscription_cache,
    provision_subscription_for_tenant,
)
from config.db_routers import platform_admin_db_context

logger = logging.getLogger("labops.platform_admin")

_TENANT_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,98}[a-z0-9]$")


@dataclass(frozen=True, slots=True)
class OnboardTenantResult:
    """Provisioned institution artifacts returned by platform onboarding."""

    tenant: Tenant
    default_campus: Campus
    owner_invitation: Invitation
    raw_invite_token: str
    seeded_roles_count: int


def _normalize_slug(slug: str) -> str:
    clean = (slug or "").strip().lower()
    if not _TENANT_SLUG_RE.match(clean):
        raise ValidationDomainError(
            "Tenant slug must be 3-100 lowercase alphanumeric characters or hyphens.",
            field_errors={
                "slug": [
                    {
                        "code": "INVALID_SLUG",
                        "message": "Use 3-100 lowercase letters, numbers, or hyphens.",
                    }
                ]
            },
        )
    return clean


def _require_audit_reason(reason: str) -> str:
    clean = (reason or "").strip()
    if len(clean) < 3:
        raise ValidationDomainError(
            "A descriptive audit reason (at least 3 characters) is required.",
            field_errors={
                "reason": [
                    {
                        "code": "REASON_REQUIRED",
                        "message": "Provide a clear reason for this platform action.",
                    }
                ]
            },
        )
    return clean


def onboard_tenant(
    *,
    actor_user_id: uuid.UUID,
    name: str,
    slug: str,
    institution_type: str,
    legal_name: str,
    billing_email: str,
    owner_email: str,
    owner_full_name: str,
    reason: str,
    registration_identifier: str = "",
    gstin: str | None = None,
    address: str = "",
    state_code: str = "",
    timezone_name: str = "Asia/Kolkata",
    initial_status: str = TenantStatus.PILOT,
    plan_id: uuid.UUID | None = None,
    plan_code: str | None = None,
    default_campus_name: str = "Main Campus",
    default_campus_code: str = "MAIN",
    ip_address: str | None = None,
    request_id: str = "",
) -> OnboardTenantResult:
    """Provision new tenant, Main Campus, 15+1 roles, and owner invite."""
    clean_slug = _normalize_slug(slug)
    clean_reason = _require_audit_reason(reason)
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValidationDomainError("Institution name cannot be blank.")
    clean_legal_name = (legal_name or "").strip()
    if not clean_legal_name:
        raise ValidationDomainError("Legal name cannot be blank.")
    if institution_type not in InstitutionType.values:
        raise ValidationDomainError(
            f"Unsupported institution_type '{institution_type}'."
        )
    allowed_initial = {
        TenantStatus.PENDING_ACTIVATION,
        TenantStatus.PILOT,
        TenantStatus.ACTIVE,
    }
    if initial_status not in allowed_initial:
        raise ValidationDomainError(
            f"Initial status must be one of {sorted(allowed_initial)}."
        )

    clean_owner_email = User.objects.normalize_email(owner_email)
    if not clean_owner_email or "@" not in clean_owner_email:
        raise ValidationDomainError("A valid institution owner email is required.")
    clean_owner_name = (owner_full_name or "").strip()
    if not clean_owner_name:
        raise ValidationDomainError("Institution owner full name is required.")

    clean_billing_email = User.objects.normalize_email(billing_email)
    if not clean_billing_email or "@" not in clean_billing_email:
        raise ValidationDomainError("A valid billing email is required.")
    clean_tz = (timezone_name or "").strip() or "Asia/Kolkata"
    try:
        ZoneInfo(clean_tz)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise ValidationDomainError(
            f"Unsupported IANA timezone identifier '{clean_tz}'."
        ) from exc

    resolved_plan_id = plan_id
    clean_plan_code = (plan_code or "").strip().upper() or None

    with platform_admin_db_context():
        assert_platform_permission(
            actor_user_id=actor_user_id,
            permission_code="platform.tenants.manage",
        )
        if resolved_plan_id is not None:
            plan_obj = SubscriptionPlan.objects.filter(id=resolved_plan_id).first()
            if plan_obj is None:
                raise ResourceNotFoundDomainError(
                    "Requested subscription plan was not found."
                )
        elif clean_plan_code is not None:
            plan_obj = SubscriptionPlan.objects.filter(code=clean_plan_code).first()
            if plan_obj is None:
                raise ResourceNotFoundDomainError(
                    f"Requested subscription plan '{clean_plan_code}' was not found."
                )
            resolved_plan_id = plan_obj.id

        if Tenant.objects.filter(slug=clean_slug).exists():
            raise LabOpsAPIError(
                f"A tenant with slug '{clean_slug}' already exists.",
                code="DUPLICATE_RESOURCE",
                status_code=409,
            )

        with transaction.atomic(using="platform_admin"):
            tenant = Tenant.objects.create(
                name=clean_name,
                slug=clean_slug,
                institution_type=institution_type,
                legal_name=clean_legal_name,
                registration_identifier=registration_identifier.strip(),
                gstin=gstin.strip().upper() if gstin else None,
                billing_email=clean_billing_email,
                address=address.strip(),
                state_code=state_code.strip().upper(),
                timezone=clean_tz,
                status=initial_status,
            )
            AuditService.log_platform_event(
                actor_user_id=actor_user_id,
                target_tenant_id=tenant.id,
                action="platform.tenant.onboarded",
                reason=clean_reason,
                metadata={
                    "slug": tenant.slug,
                    "institution_type": tenant.institution_type,
                    "initial_status": tenant.status,
                    "owner_email": clean_owner_email,
                },
                ip_address=ip_address,
                request_id=request_id or None,
            )

    try:
        expiry_hours = int(getattr(settings, "AUTH_INVITATION_EXPIRY_HOURS", 72))
        raw_token = generate_opaque_token(32)
        token_hash = hash_token(raw_token)
        expires_at = timezone.now() + timedelta(hours=max(1, expiry_hours))

        with tenant_context(tenant.id), transaction.atomic():
            campus = Campus.objects.create(
                tenant_id=tenant.id,
                name=default_campus_name.strip() or "Main Campus",
                code=(default_campus_code.strip() or "MAIN").upper()[:32],
                address=address.strip(),
                is_default=True,
                status=OrgUnitStatus.ACTIVE,
            )
            seeded = seed_tenant_default_roles(tenant.id)
            invitation = Invitation.objects.create(
                tenant_id=tenant.id,
                email=clean_owner_email,
                full_name=clean_owner_name,
                token_hash=token_hash,
                intended_role_ids=[str(seeded.owner_role.id)],
                primary_campus_id=campus.id,
                primary_department_id=None,
                invited_by_membership_id=None,
                status=InvitationStatus.PENDING,
                expires_at=expires_at,
            )
            AuditService.log_tenant_event(
                tenant_id=tenant.id,
                action="organization.tenant_provisioned",
                resource_type="tenant",
                resource_id=tenant.id,
                actor_user_id=actor_user_id,
                actor_membership_id=None,
                changes={
                    "default_campus_id": str(campus.id),
                    "seeded_roles": len(seeded.roles_by_slug),
                    "owner_invitation_id": str(invitation.id),
                },
                ip_address=ip_address,
                request_id=request_id or None,
            )
            OutboxService.publish(
                event_type="platform.tenant.onboarded",
                aggregate_type="tenant",
                aggregate_id=tenant.id,
                tenant_id=tenant.id,
                actor_user_id=actor_user_id,
                data={
                    "tenant_id": str(tenant.id),
                    "slug": tenant.slug,
                    "owner_email": clean_owner_email,
                    "owner_invitation_id": str(invitation.id),
                },
                idempotency_key=f"onboard:{tenant.id}",
            )
        sub_initial_status = (
            tenant.status
            if tenant.status in SubscriptionStatus.values
            else SubscriptionStatus.PENDING_ACTIVATION
        )
        provision_subscription_for_tenant(
            tenant_id=tenant.id,
            initial_status=sub_initial_status,
            plan_id=resolved_plan_id,
            plan_code=clean_plan_code,
            allow_plan_bootstrap=(resolved_plan_id is None and clean_plan_code is None),
            activated_by_user_id=actor_user_id,
        )
    except Exception:
        logger.exception(
            "Tenant post-provision bootstrap failed; compensating tenant=%s", tenant.id
        )
        try:
            with platform_admin_db_context():
                Tenant.objects.filter(id=tenant.id).update(
                    status=TenantStatus.TERMINATED
                )
                Subscription.objects.filter(tenant_id=tenant.id).update(
                    status=SubscriptionStatus.CANCELLED
                )
                AuditService.log_platform_event(
                    actor_user_id=actor_user_id,
                    target_tenant_id=tenant.id,
                    action="platform.tenant.provision_failed",
                    reason=f"Compensation after bootstrap failure ({clean_reason})",
                    metadata={"slug": clean_slug},
                    ip_address=ip_address,
                    request_id=request_id or None,
                )
        except Exception:
            logger.exception("Failed compensating partial tenant=%s", tenant.id)
        raise

    return OnboardTenantResult(
        tenant=tenant,
        default_campus=campus,
        owner_invitation=invitation,
        raw_invite_token=raw_token,
        seeded_roles_count=len(seeded.roles_by_slug),
    )


def update_tenant_status(
    *,
    actor_user_id: uuid.UUID,
    tenant_id: uuid.UUID,
    new_status: str | None = None,
    name: str | None = None,
    billing_email: str | None = None,
    timezone_name: str | None = None,
    reason: str,
    ip_address: str | None = None,
    request_id: str = "",
) -> Tenant:
    """Transition tenant status and revoke sessions on suspend/terminate."""
    clean_reason = _require_audit_reason(reason)
    if new_status is not None and new_status not in TenantStatus.values:
        raise ValidationDomainError(f"Unsupported tenant status '{new_status}'.")

    revoked_sessions = 0
    with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
        assert_platform_permission(
            actor_user_id=actor_user_id,
            permission_code="platform.tenants.manage",
        )
        tenant = Tenant.objects.select_for_update().filter(id=tenant_id).first()
        if tenant is None:
            raise ResourceNotFoundDomainError("Tenant was not found.")
        changes: dict[str, Any] = {}
        if new_status is not None and new_status != tenant.status:
            if (
                tenant.status == TenantStatus.TERMINATED
                and new_status != TenantStatus.TERMINATED
            ):
                raise LabOpsAPIError(
                    "Terminated institutional tenants cannot be reactivated.",
                    code="CONFLICT",
                    status_code=409,
                )
            changes["status"] = {"from": tenant.status, "to": new_status}
            tenant.status = new_status
        if name is not None and name.strip() and name.strip() != tenant.name:
            changes["name"] = {"from": tenant.name, "to": name.strip()}
            tenant.name = name.strip()
        if billing_email is not None:
            clean_bill = User.objects.normalize_email(billing_email)
            if clean_bill != tenant.billing_email:
                changes["billing_email"] = {
                    "from": tenant.billing_email,
                    "to": clean_bill,
                }
                tenant.billing_email = clean_bill
        if timezone_name is not None:
            clean_tz = timezone_name.strip()
            if not clean_tz:
                raise ValidationDomainError("Timezone cannot be blank.")
            try:
                ZoneInfo(clean_tz)
            except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
                raise ValidationDomainError(
                    f"Unsupported IANA timezone identifier '{clean_tz}'."
                ) from exc
            if clean_tz != tenant.timezone:
                tenant.timezone = clean_tz
                changes["timezone"] = tenant.timezone
        tenant.save()

        AuditService.log_platform_event(
            actor_user_id=actor_user_id,
            target_tenant_id=tenant.id,
            action="platform.tenant.updated",
            reason=clean_reason,
            metadata=changes,
            ip_address=ip_address,
            request_id=request_id or None,
        )
        if "status" in changes:
            tid = tenant.id
            transaction.on_commit(
                lambda: invalidate_subscription_cache(tid),
                using="platform_admin",
            )

    if new_status in {TenantStatus.SUSPENDED, TenantStatus.TERMINATED}:
        revoked_sessions = UserSession.objects.filter(
            active_tenant_id=tenant_id,
            revoked_at__isnull=True,
        ).update(
            revoked_at=timezone.now(),
            revoked_reason=f"TENANT_{new_status}",
        )
        logger.info(
            "Revoked %s active sessions for tenant=%s status=%s",
            revoked_sessions,
            tenant_id,
            new_status,
        )

    return tenant


def admin_reset_user_mfa(
    *,
    actor_user_id: uuid.UUID,
    target_user_id: uuid.UUID,
    reason: str,
    target_tenant_id: uuid.UUID | None = None,
    ip_address: str | None = None,
    request_id: str = "",
) -> int:
    """Audited emergency MFA reset clearing secrets and revoking sessions."""
    clean_reason = _require_audit_reason(reason)
    if actor_user_id == target_user_id:
        raise PermissionDeniedDomainError(
            "Platform Super Administrators cannot reset their own MFA "
            "via support control plane."
        )

    with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
        assert_platform_permission(
            actor_user_id=actor_user_id,
            permission_code="platform.tenants.manage",
        )
        if (
            target_tenant_id is not None
            and not Tenant.objects.filter(id=target_tenant_id).exists()
        ):
            raise ValidationDomainError("Referenced target_tenant_id was not found.")
        user = (
            User.objects.using("platform_admin")
            .select_for_update()
            .filter(id=target_user_id)
            .first()
        )
        if user is None:
            raise ResourceNotFoundDomainError("User was not found.")
        if user.is_platform_admin:
            raise PermissionDeniedDomainError(
                "Resetting MFA for another Platform Super Administrator is restricted."
            )
        user.mfa_enabled = False
        user.mfa_secret_encrypted = None
        user.mfa_recovery_hashes = []
        user.save(
            using="platform_admin",
            update_fields=[
                "mfa_enabled",
                "mfa_secret_encrypted",
                "mfa_recovery_hashes",
                "updated_at",
            ],
        )
        AuditService.log_platform_event(
            actor_user_id=actor_user_id,
            target_tenant_id=target_tenant_id,
            action="platform.user.mfa_reset",
            reason=clean_reason,
            metadata={
                "target_user_id": str(user.id),
                "target_email": user.email,
            },
            ip_address=ip_address,
            request_id=request_id or None,
        )

    revoked_count = UserSession.objects.filter(
        user_id=target_user_id,
        revoked_at__isnull=True,
    ).update(
        revoked_at=timezone.now(),
        revoked_reason="PLATFORM_MFA_RESET",
    )
    return int(revoked_count)
