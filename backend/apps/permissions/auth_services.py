"""Authentication, session rotation, MFA, switch-tenant & invitation acceptance."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, connection, transaction
from django.http import HttpRequest
from django.utils import timezone

from apps.accounts.auth_crypto import (
    consume_backup_code,
    decode_mfa_challenge_token,
    decrypt_totp_secret,
    encrypt_totp_secret,
    generate_backup_codes,
    generate_opaque_token,
    generate_totp_secret,
    hash_token,
    issue_access_jwt,
    issue_mfa_challenge_token,
    refresh_token_ttl,
    verify_and_consume_totp_code,
)
from apps.accounts.models import User, UserSession, UserStatus
from apps.accounts.rate_limit import check_login_rate_limit
from apps.audit.services import AuditService
from apps.core.exceptions import (
    AuthenticationRequiredError,
    LabOpsAPIError,
    ResourceNotFoundDomainError,
    TenantAccessDeniedError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.core.quotas import assert_entitlement_quota, resolve_subscription_state
from apps.core.tenancy import coerce_uuid, tenant_context
from apps.organizations.models import (
    Invitation,
    InvitationStatus,
    Membership,
    MembershipStatus,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.permissions.evaluator import (
    evaluate_membership_rbac,
    evaluate_platform_rbac,
)
from apps.permissions.models import MembershipPermission, MembershipRole, Role

logger = logging.getLogger("labops.auth")

_DUMMY_PASSWORD_HASH = make_password("LabOpsDummyTimingMitigation!2026")
_MFA_PENDING_TTL_SECONDS = 600
_SCOPE_RANK = {
    ScopeLevel.TENANT: 4,
    ScopeLevel.CAMPUS: 3,
    ScopeLevel.DEPARTMENT: 2,
    ScopeLevel.OWNED_ONLY: 1,
}


@dataclass(frozen=True, slots=True)
class AuthSessionTokens:
    """Issued session metadata and plaintext cookies to attach on HTTP response."""

    user: User
    session: UserSession
    membership: Membership | None
    tenant_id: uuid.UUID | None
    access_jwt: str
    refresh_token: str
    mfa_required: bool
    mfa_enrollment_required: bool
    challenge_token: str | None


def _mfa_pending_key(user_id: uuid.UUID, session_id: uuid.UUID) -> str:
    return f"auth:mfa_pending:{user_id}:{session_id}"


def lookup_user_memberships(user_id: uuid.UUID) -> list[dict[str, Any]]:
    """Call SECURITY DEFINER helper returning cross-tenant membership summaries."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT membership_id, tenant_id, tenant_name, tenant_slug,
                   tenant_status, membership_status
            FROM auth_get_user_memberships(%s);
            """,
            [str(user_id)],
        )
        rows = cursor.fetchall()
    results: list[dict[str, Any]] = []
    for row in rows:
        if row[5] != MembershipStatus.ACTIVE:
            continue
        if row[4] == TenantStatus.TERMINATED:
            continue
        results.append(
            {
                "membership_id": uuid.UUID(str(row[0])),
                "tenant_id": uuid.UUID(str(row[1])),
                "tenant_name": str(row[2]),
                "tenant_slug": str(row[3]),
                "tenant_status": str(row[4]),
                "membership_status": str(row[5]),
            }
        )
    return results


def lookup_invitation_by_raw_token(raw_token: str) -> dict[str, Any] | None:
    """Call SECURITY DEFINER helper for invitation lookup without opening RLS."""
    cleaned = (raw_token or "").strip()
    if len(cleaned) < 20:
        return None
    token_hash = hash_token(cleaned)
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT invitation_id, tenant_id, tenant_name, tenant_slug,
                   email, full_name, intended_role_ids, primary_campus_id,
                   primary_department_id, status, expires_at
            FROM auth_lookup_invitation(%s);
            """,
            [token_hash],
        )
        row = cursor.fetchone()
    if row is None:
        return None
    return {
        "invitation_id": uuid.UUID(str(row[0])),
        "tenant_id": uuid.UUID(str(row[1])),
        "tenant_name": str(row[2]),
        "tenant_slug": str(row[3]),
        "email": str(row[4]),
        "full_name": str(row[5] or ""),
        "intended_role_ids": list(row[6] or []),
        "primary_campus_id": uuid.UUID(str(row[7])) if row[7] else None,
        "primary_department_id": uuid.UUID(str(row[8])) if row[8] else None,
        "status": str(row[9]),
        "expires_at": row[10],
    }


def _load_membership_if_active(
    *,
    user_id: uuid.UUID,
    tenant_id: uuid.UUID,
) -> tuple[Tenant | None, Membership | None]:
    with tenant_context(tenant_id):
        tenant = (
            Tenant.objects.filter(id=tenant_id)
            .exclude(status__in=[TenantStatus.SUSPENDED, TenantStatus.TERMINATED])
            .first()
        )
        membership = Membership.objects.filter(
            tenant_id=tenant_id,
            user_id=user_id,
            status=MembershipStatus.ACTIVE,
        ).first()
    return tenant, membership


def build_auth_context_payload(
    *,
    user: User,
    session: UserSession | None,
    membership: Membership | None,
    tenant_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Assemble frontend-ready auth context (`user`, `active_tenant`, RBAC)."""
    workspaces = lookup_user_memberships(user.id)
    active_tenant_payload: dict[str, Any] | None = None
    membership_payload: dict[str, Any] | None = None
    roles: list[str] = []
    permissions: list[str] = []
    requires_mfa = bool(user.is_platform_admin)

    if tenant_id is not None and membership is not None:
        with tenant_context(tenant_id):
            tenant = Tenant.objects.filter(id=tenant_id).first()
            rbac = evaluate_membership_rbac(membership)
        if tenant is not None:
            active_tenant_payload = {
                "id": str(tenant.id),
                "name": tenant.name,
                "slug": tenant.slug,
                "institution_type": tenant.institution_type,
                "status": tenant.status,
                "timezone": tenant.timezone,
            }
        membership_payload = {
            "id": str(membership.id),
            "scope_level": membership.scope_level,
            "primary_campus_id": (
                str(membership.primary_campus_id)
                if membership.primary_campus_id
                else None
            ),
            "primary_department_id": (
                str(membership.primary_department_id)
                if membership.primary_department_id
                else None
            ),
            "scoped_campus_ids": list(membership.scoped_campus_ids or []),
            "scoped_department_ids": list(membership.scoped_department_ids or []),
            "permission_version": membership.permission_version,
        }
        roles = list(rbac.roles)
        permissions = sorted(rbac.permissions)
        requires_mfa = requires_mfa or rbac.requires_mfa
    platform_permissions = (
        sorted(evaluate_platform_rbac(user))
        if bool(getattr(user, "is_platform_admin", False))
        else []
    )
    subscription_payload: dict[str, Any] | None = None
    if tenant_id is not None and membership is not None:
        sub_state = resolve_subscription_state(tenant_id=tenant_id)
        if sub_state is not None:
            subscription_payload = {
                "status": sub_state.status,
                "is_write_restricted": sub_state.is_write_restricted,
                "grace_period_days": sub_state.grace_period_days,
                "expires_at": sub_state.expires_at,
                "grace_ends_at": sub_state.grace_ends_at,
            }

    return {
        "user": {
            "id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "phone": user.phone or "",
            "is_platform_admin": bool(user.is_platform_admin),
            "mfa_enabled": bool(user.mfa_enabled),
            "status": user.status,
        },
        "active_tenant": active_tenant_payload,
        "membership": membership_payload,
        "subscription": subscription_payload,
        "roles": roles,
        "permissions": permissions,
        "platform_permissions": platform_permissions,
        "requires_mfa": requires_mfa,
        "mfa_verified": bool(session and session.mfa_verified_at is not None),
        "session_id": str(session.id) if session else None,
        "workspaces": [
            {
                "membership_id": str(w["membership_id"]),
                "tenant_id": str(w["tenant_id"]),
                "tenant_name": w["tenant_name"],
                "tenant_slug": w["tenant_slug"],
                "tenant_status": w["tenant_status"],
                "membership_status": w["membership_status"],
            }
            for w in workspaces
        ],
    }


def _create_session_for_user(
    *,
    user: User,
    tenant_id: uuid.UUID | None,
    membership: Membership | None,
    mfa_verified_at: Any | None,
    token_family_id: uuid.UUID | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> AuthSessionTokens:
    now = timezone.now()
    raw_refresh = generate_opaque_token(48)
    session = UserSession.objects.create(
        user=user,
        active_tenant_id=tenant_id,
        token_family_id=token_family_id or generate_uuid7(),
        refresh_token_hash=hash_token(raw_refresh),
        mfa_verified_at=mfa_verified_at,
        ip_address=ip_address,
        user_agent=(user_agent or "")[:512],
        last_used_at=now,
        expires_at=now + refresh_token_ttl(),
    )

    requires_mfa = bool(user.is_platform_admin)
    if tenant_id is not None and membership is not None:
        with tenant_context(tenant_id):
            requires_mfa = (
                requires_mfa or evaluate_membership_rbac(membership).requires_mfa
            )

    mfa_satisfied = mfa_verified_at is not None
    mfa_required = bool(user.mfa_enabled and not mfa_satisfied) or bool(
        requires_mfa and not user.mfa_enabled
    )
    challenge_token: str | None = None
    if mfa_required:
        challenge_token = issue_mfa_challenge_token(
            user_id=user.id, session_id=session.id
        )

    access_jwt = issue_access_jwt(
        user_id=user.id,
        session_id=session.id,
        tenant_id=tenant_id,
        membership_id=membership.id if membership else None,
        mfa=mfa_satisfied,
    )
    return AuthSessionTokens(
        user=user,
        session=session,
        membership=membership,
        tenant_id=tenant_id,
        access_jwt=access_jwt,
        refresh_token=raw_refresh,
        mfa_required=mfa_required,
        mfa_enrollment_required=bool(requires_mfa and not user.mfa_enabled),
        challenge_token=challenge_token,
    )


def authenticate_with_password(
    *,
    email: str,
    password: str,
    requested_tenant_id: uuid.UUID | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> AuthSessionTokens:
    """Validate credentials cleanly and construct session/MFA challenge."""
    clean_email = User.objects.normalize_email(email)
    user = User.objects.filter(email__iexact=clean_email).first()
    if user is None:
        check_password(password or "", _DUMMY_PASSWORD_HASH)
        raise LabOpsAPIError(
            "Invalid email or password.",
            code="AUTHENTICATION_FAILED",
            status_code=401,
        )
    if not user.check_password(password or "") or user.status != UserStatus.ACTIVE:
        raise LabOpsAPIError(
            "Invalid email or password.",
            code="AUTHENTICATION_FAILED",
            status_code=401,
        )

    all_memberships = lookup_user_memberships(user.id)
    eligible = [
        w for w in all_memberships if w["tenant_status"] != TenantStatus.SUSPENDED
    ]

    selected_tid: uuid.UUID | None = None
    selected_membership: Membership | None = None
    if requested_tenant_id is not None:
        matched = next(
            (w for w in eligible if w["tenant_id"] == requested_tenant_id),
            None,
        )
        if matched is None:
            raise TenantAccessDeniedError(
                "Requested institutional workspace is unavailable for this account."
            )
        selected_tid = requested_tenant_id
        _, selected_membership = _load_membership_if_active(
            user_id=user.id, tenant_id=selected_tid
        )
    elif eligible:
        selected_tid = eligible[0]["tenant_id"]
        _, selected_membership = _load_membership_if_active(
            user_id=user.id, tenant_id=selected_tid
        )
    elif not user.is_platform_admin:
        raise TenantAccessDeniedError(
            "No active institutional workspace membership found for this account."
        )

    User.objects.filter(id=user.id).update(last_login=timezone.now())
    tokens = _create_session_for_user(
        user=user,
        tenant_id=selected_tid,
        membership=selected_membership,
        mfa_verified_at=None,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    if selected_tid is not None and not tokens.mfa_required:
        with tenant_context(selected_tid):
            AuditService.log_tenant_event(
                tenant_id=selected_tid,
                action="auth.login_succeeded",
                resource_type="user_session",
                resource_id=tokens.session.id,
                actor_user_id=user.id,
                actor_membership_id=selected_membership.id
                if selected_membership
                else None,
                changes={"mfa_used": False},
                ip_address=ip_address,
                user_agent=user_agent,
            )
    return tokens


def resolve_challenge_or_session(
    *,
    session_from_auth: UserSession | None,
    challenge_token: str | None = None,
) -> tuple[User, UserSession]:
    """Resolve active UserSession from verified session or 5-min MFA challenge JWT."""
    if challenge_token:
        try:
            claims = decode_mfa_challenge_token(challenge_token.strip())
            uid = coerce_uuid(claims["sub"])
            sid = coerce_uuid(claims["sid"])
        except Exception as exc:
            raise AuthenticationRequiredError(
                "MFA challenge token is invalid or expired."
            ) from exc
        session = (
            UserSession.objects.select_related("user")
            .filter(
                id=sid,
                user_id=uid,
                revoked_at__isnull=True,
                expires_at__gt=timezone.now(),
            )
            .first()
        )
        if session is None or session.user.status != UserStatus.ACTIVE:
            raise AuthenticationRequiredError("Session is invalid or expired.")
        return session.user, session

    if session_from_auth is None:
        raise AuthenticationRequiredError(
            "Authentication or challenge token is required."
        )
    return session_from_auth.user, session_from_auth


def start_totp_enrollment(
    *,
    user: User,
    session: UserSession,
) -> tuple[str, str]:
    """Generate encrypted-pending TOTP secret without overwriting active setup."""
    if user.mfa_enabled:
        raise LabOpsAPIError(
            "MFA is already active. Request an administrator reset first.",
            code="CONFLICT",
            status_code=409,
        )
    secret_b32 = generate_totp_secret()
    cache.set(
        _mfa_pending_key(user.id, session.id),
        encrypt_totp_secret(secret_b32),
        timeout=_MFA_PENDING_TTL_SECONDS,
    )
    from apps.accounts.auth_crypto import build_otpauth_uri

    return secret_b32, build_otpauth_uri(secret_b32=secret_b32, email=user.email)


def verify_totp_enrollment_or_challenge(
    *,
    user: User,
    session: UserSession,
    code: str = "",
    recovery_code: str = "",
    ip_address: str | None = None,
    user_agent: str = "",
) -> tuple[AuthSessionTokens, list[str] | None]:
    """Verify pending TOTP or active MFA/backup code atomically with locks."""
    now = timezone.now()
    recovery_codes_out: list[str] | None = None
    pending_key = _mfa_pending_key(user.id, session.id)
    pending_ciphertext = cache.get(pending_key)

    with transaction.atomic():
        locked_user = (
            User.objects.select_for_update()
            .filter(id=user.id, status=UserStatus.ACTIVE)
            .first()
        )
        if locked_user is None:
            raise AuthenticationRequiredError("Account is inactive or not found.")
        locked_session = (
            UserSession.objects.select_for_update()
            .filter(id=session.id, user_id=locked_user.id)
            .first()
        )
        if (
            locked_session is None
            or locked_session.revoked_at is not None
            or locked_session.expires_at <= now
        ):
            raise AuthenticationRequiredError(
                "MFA session is invalid, expired, or has been revoked."
            )

        initial_enrollment = not bool(locked_user.mfa_enabled)
        user_update_fields: list[str] = []
        if initial_enrollment:
            if not isinstance(pending_ciphertext, str) or not pending_ciphertext:
                raise ValidationDomainError(
                    "MFA enrollment not started or expired. Call mfa/enroll first."
                )
            secret_b32 = decrypt_totp_secret(pending_ciphertext)
            if not verify_and_consume_totp_code(
                user_id=locked_user.id, secret_b32=secret_b32, code=code
            ):
                raise LabOpsAPIError(
                    "Invalid 6-digit authenticator verification code.",
                    code="MFA_CODE_INVALID",
                    status_code=401,
                )
            plain_codes, hashed_codes = generate_backup_codes()
            locked_user.mfa_enabled = True
            locked_user.mfa_secret_encrypted = pending_ciphertext
            locked_user.mfa_recovery_hashes = hashed_codes
            user_update_fields = [
                "mfa_enabled",
                "mfa_secret_encrypted",
                "mfa_recovery_hashes",
                "updated_at",
            ]
            recovery_codes_out = plain_codes
        else:
            if recovery_code.strip():
                matched, remaining = consume_backup_code(
                    list(locked_user.mfa_recovery_hashes or []),
                    recovery_code,
                )
                if not matched:
                    raise LabOpsAPIError(
                        "Invalid or already consumed MFA recovery code.",
                        code="MFA_CODE_INVALID",
                        status_code=401,
                    )
                locked_user.mfa_recovery_hashes = remaining
                user_update_fields = ["mfa_recovery_hashes", "updated_at"]
            else:
                if not locked_user.mfa_secret_encrypted:
                    raise LabOpsAPIError(
                        "MFA configuration is incomplete; contact your administrator.",
                        code="MFA_ENROLLMENT_REQUIRED",
                        status_code=403,
                    )
                secret_b32 = decrypt_totp_secret(locked_user.mfa_secret_encrypted)
                if not verify_and_consume_totp_code(
                    user_id=locked_user.id, secret_b32=secret_b32, code=code
                ):
                    raise LabOpsAPIError(
                        "Invalid 6-digit authenticator verification code.",
                        code="MFA_CODE_INVALID",
                        status_code=401,
                    )

        membership: Membership | None = None
        tenant_id = locked_session.active_tenant_id
        if tenant_id is not None:
            tenant, membership = _load_membership_if_active(
                user_id=locked_user.id, tenant_id=tenant_id
            )
            if tenant is None or membership is None:
                if not locked_user.is_platform_admin:
                    raise TenantAccessDeniedError(
                        "Workspace membership or tenant status is inactive."
                    )
                tenant_id = None
                membership = None

        if user_update_fields:
            locked_user.save(update_fields=user_update_fields)

        raw_refresh = generate_opaque_token(48)
        new_session = UserSession.objects.create(
            user=locked_user,
            active_tenant_id=tenant_id,
            token_family_id=locked_session.token_family_id,
            refresh_token_hash=hash_token(raw_refresh),
            mfa_verified_at=now,
            ip_address=ip_address,
            user_agent=(user_agent or "")[:512],
            last_used_at=now,
            expires_at=locked_session.expires_at,
        )
        locked_session.revoked_at = now
        locked_session.revoked_reason = "MFA_UPGRADED"
        locked_session.save(update_fields=["revoked_at", "revoked_reason"])

        if initial_enrollment:
            # Invalidate all prior pre-MFA sessions on other devices upon enrollment.
            UserSession.objects.filter(
                user_id=locked_user.id,
                revoked_at__isnull=True,
            ).exclude(id=new_session.id).update(
                revoked_at=now,
                revoked_reason="MFA_ENROLLED",
            )
            transaction.on_commit(lambda: cache.delete(pending_key))

        if tenant_id is not None:
            with tenant_context(tenant_id):
                AuditService.log_tenant_event(
                    tenant_id=tenant_id,
                    action=(
                        "auth.mfa_enrolled"
                        if recovery_codes_out is not None
                        else "auth.mfa_verified"
                    ),
                    resource_type="user_session",
                    resource_id=new_session.id,
                    actor_user_id=locked_user.id,
                    actor_membership_id=membership.id if membership else None,
                    changes={"used_recovery_code": bool(recovery_code.strip())},
                    ip_address=ip_address,
                    user_agent=user_agent,
                )

    access_jwt = issue_access_jwt(
        user_id=locked_user.id,
        session_id=new_session.id,
        tenant_id=tenant_id,
        membership_id=membership.id if membership else None,
        mfa=True,
    )
    return (
        AuthSessionTokens(
            user=locked_user,
            session=new_session,
            membership=membership,
            tenant_id=tenant_id,
            access_jwt=access_jwt,
            refresh_token=raw_refresh,
            mfa_required=False,
            mfa_enrollment_required=False,
            challenge_token=None,
        ),
        recovery_codes_out,
    )


def rotate_refresh_session(
    *,
    raw_refresh_token: str,
    ip_address: str | None = None,
    user_agent: str = "",
) -> AuthSessionTokens:
    """Rotate refresh token atomically; revoke token family on reuse."""
    cleaned = (raw_refresh_token or "").strip()
    if len(cleaned) < 20:
        raise AuthenticationRequiredError("Refresh token missing or invalid.")

    token_hash = hash_token(cleaned)
    now = timezone.now()
    deferred_error: Exception | None = None
    new_session: UserSession | None = None
    new_raw_refresh = ""
    membership: Membership | None = None
    tenant_id: uuid.UUID | None = None

    with transaction.atomic():
        session = (
            UserSession.objects.select_for_update()
            .select_related("user")
            .filter(refresh_token_hash=token_hash)
            .first()
        )
        if session is None:
            deferred_error = AuthenticationRequiredError(
                "Refresh token is invalid or expired."
            )
        elif session.revoked_at is not None:
            if session.revoked_reason in {"ROTATED", "MFA_UPGRADED"}:
                UserSession.objects.filter(
                    token_family_id=session.token_family_id,
                    revoked_at__isnull=True,
                ).update(
                    revoked_at=now,
                    revoked_reason="REFRESH_TOKEN_REUSE_DETECTED",
                )
                logger.warning(
                    "Refresh token reuse detected for user=%s family=%s",
                    session.user_id,
                    session.token_family_id,
                )
                # Exit transaction cleanly so family revocation commits before raising.
                deferred_error = LabOpsAPIError(
                    "Refresh token reuse detected; session family has been revoked.",
                    code="REFRESH_TOKEN_REUSE_DETECTED",
                    status_code=401,
                )
            else:
                deferred_error = AuthenticationRequiredError(
                    "Session has already been revoked."
                )
        elif session.expires_at <= now or session.user.status != UserStatus.ACTIVE:
            session.revoked_at = now
            session.revoked_reason = "EXPIRED_OR_INACTIVE_USER"
            session.save(update_fields=["revoked_at", "revoked_reason"])
            # Exit transaction cleanly so expired-session revocation commits.
            deferred_error = AuthenticationRequiredError("Session has expired.")
        else:
            tenant_id = session.active_tenant_id
            if tenant_id is not None:
                tenant, membership = _load_membership_if_active(
                    user_id=session.user_id, tenant_id=tenant_id
                )
                if tenant is None or membership is None:
                    deferred_error = TenantAccessDeniedError(
                        "Workspace membership or tenant status is inactive."
                    )

            if deferred_error is None:
                new_raw_refresh = generate_opaque_token(48)
                new_session = UserSession.objects.create(
                    user=session.user,
                    active_tenant_id=tenant_id,
                    token_family_id=session.token_family_id,
                    refresh_token_hash=hash_token(new_raw_refresh),
                    mfa_verified_at=session.mfa_verified_at,
                    ip_address=ip_address,
                    user_agent=(user_agent or "")[:512],
                    last_used_at=now,
                    expires_at=now + refresh_token_ttl(),
                )
                session.revoked_at = now
                session.revoked_reason = "ROTATED"
                session.save(update_fields=["revoked_at", "revoked_reason"])

    if deferred_error is not None:
        raise deferred_error
    assert new_session is not None and session is not None

    mfa_ok = new_session.mfa_verified_at is not None
    access_jwt = issue_access_jwt(
        user_id=session.user_id,
        session_id=new_session.id,
        tenant_id=tenant_id,
        membership_id=membership.id if membership else None,
        mfa=mfa_ok,
    )
    return AuthSessionTokens(
        user=session.user,
        session=new_session,
        membership=membership,
        tenant_id=tenant_id,
        access_jwt=access_jwt,
        refresh_token=new_raw_refresh,
        mfa_required=False,
        mfa_enrollment_required=False,
        challenge_token=None,
    )


def accept_invitation_and_login(
    *,
    raw_token: str,
    full_name: str = "",
    password: str = "",
    phone: str = "",
    authenticated_user: User | None = None,
    http_request: HttpRequest | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> AuthSessionTokens:
    """Validate 72h invitation, create/link user & membership, issue session."""
    invite_info = lookup_invitation_by_raw_token(raw_token)
    if invite_info is None:
        raise ResourceNotFoundDomainError("Invitation link is invalid.")

    now = timezone.now()
    if invite_info["status"] == InvitationStatus.ACCEPTED:
        raise LabOpsAPIError(
            "This invitation has already been accepted.",
            code="INVITATION_ALREADY_USED",
            status_code=409,
        )
    if invite_info["status"] == InvitationStatus.REVOKED:
        raise LabOpsAPIError(
            "This invitation has been revoked by your institution administrator.",
            code="INVITATION_REVOKED",
            status_code=409,
        )
    if (
        invite_info["status"] == InvitationStatus.EXPIRED
        or invite_info["expires_at"] <= now
    ):
        raise LabOpsAPIError(
            "This invitation link has expired.",
            code="INVITATION_EXPIRED",
            status_code=400,
        )

    tenant_id = invite_info["tenant_id"]
    invite_email = User.objects.normalize_email(invite_info["email"])

    existing_user = User.objects.filter(email__iexact=invite_email).first()
    user: User | None = None
    new_user_candidate_name: str | None = None
    if existing_user is not None:
        if existing_user.status != UserStatus.ACTIVE:
            raise LabOpsAPIError(
                "Account associated with this email is disabled or locked.",
                code="ACCOUNT_INACTIVE",
                status_code=403,
            )
        same_logged_in = (
            authenticated_user is not None and authenticated_user.id == existing_user.id
        )
        if not same_logged_in:
            if http_request is not None:
                check_login_rate_limit(http_request, invite_email)
            if not password:
                raise ValidationDomainError(
                    "Enter your existing password to accept this invitation.",
                    field_errors={
                        "password": [
                            {
                                "code": "PASSWORD_REQUIRED",
                                "message": "Enter current password to confirm.",
                            }
                        ]
                    },
                )
            if not existing_user.check_password(password):
                raise LabOpsAPIError(
                    "Invalid password for existing account.",
                    code="AUTHENTICATION_FAILED",
                    status_code=401,
                )
        user = existing_user
    else:
        if not password:
            raise ValidationDomainError(
                "Password is required to create your account.",
                field_errors={
                    "password": [
                        {
                            "code": "PASSWORD_REQUIRED",
                            "message": "Choose a strong password (min 10 chars).",
                        }
                    ]
                },
            )
        new_user_candidate_name = (
            full_name or invite_info["full_name"] or invite_email.split("@")[0]
        ).strip()
        candidate = User(
            email=invite_email,
            full_name=new_user_candidate_name,
        )
        try:
            validate_password(password, user=candidate)
        except DjangoValidationError as exc:
            raise ValidationDomainError(
                "Password does not meet security policy requirements.",
                field_errors={
                    "password": [
                        {"code": "WEAK_PASSWORD", "message": msg}
                        for msg in exc.messages
                    ]
                },
            ) from exc

    with tenant_context(tenant_id), transaction.atomic():
        tenant = (
            Tenant.objects.filter(id=tenant_id)
            .exclude(status__in=[TenantStatus.SUSPENDED, TenantStatus.TERMINATED])
            .first()
        )
        if tenant is None:
            raise TenantAccessDeniedError(
                "Institutional workspace is currently suspended or unavailable."
            )
        inv = (
            Invitation.objects.select_for_update()
            .filter(id=invite_info["invitation_id"], tenant_id=tenant_id)
            .first()
        )
        if inv is None:
            raise ResourceNotFoundDomainError("Invitation record could not be loaded.")
        if inv.status != InvitationStatus.PENDING or inv.expires_at <= now:
            raise LabOpsAPIError(
                "Invitation is no longer valid for acceptance.",
                code="INVITATION_ALREADY_USED",
                status_code=409,
            )

        role_uuids = [coerce_uuid(rid) for rid in (inv.intended_role_ids or [])]
        roles = list(
            Role.objects.filter(
                tenant_id=tenant_id,
                id__in=role_uuids,
                is_active=True,
                is_portal_role=False,
            )
        )
        if not roles:
            raise LabOpsAPIError(
                "Invitation contains no active staff roles.",
                code="INVALID_INVITATION_ROLES",
                status_code=400,
            )

        if user is None:
            assert new_user_candidate_name is not None
            try:
                user = User.objects.create_user(
                    email=invite_email,
                    password=password,
                    full_name=new_user_candidate_name,
                    phone=(phone or "").strip() or None,
                )
            except IntegrityError as exc:
                raise LabOpsAPIError(
                    "Invitation acceptance conflicted with a concurrent "
                    "account creation.",
                    code="INVITATION_ALREADY_USED",
                    status_code=409,
                ) from exc

        resolved_scope = max(
            roles,
            key=lambda r: _SCOPE_RANK.get(r.default_scope, 0),
        ).default_scope

        is_bootstrap_owner_invite = inv.invited_by_membership_id is None
        assert_entitlement_quota(
            tenant_id=tenant_id,
            entitlement_key="max_staff_users",
            requested_delta=0,
            lock_for_update=True,
            allow_write_restricted=is_bootstrap_owner_invite,
        )
        membership = Membership.objects.filter(
            tenant_id=tenant_id, user_id=user.id
        ).first()
        next_campus_ids = [str(inv.primary_campus_id)] if inv.primary_campus_id else []
        next_dept_ids = (
            [str(inv.primary_department_id)] if inv.primary_department_id else []
        )
        if membership is None:
            membership = Membership.objects.create(
                tenant_id=tenant_id,
                user=user,
                primary_campus_id=inv.primary_campus_id,
                primary_department_id=inv.primary_department_id,
                scoped_campus_ids=next_campus_ids,
                scoped_department_ids=next_dept_ids,
                scope_level=resolved_scope,
                status=MembershipStatus.ACTIVE,
                joined_at=now,
            )
        else:
            if membership.status == MembershipStatus.SUSPENDED:
                raise TenantAccessDeniedError(
                    "Suspended membership cannot be reactivated via invitation."
                )
            membership.primary_campus_id = inv.primary_campus_id
            membership.primary_department_id = inv.primary_department_id
            membership.scoped_campus_ids = next_campus_ids
            membership.scoped_department_ids = next_dept_ids
            membership.scope_level = resolved_scope
            membership.status = MembershipStatus.ACTIVE
            membership.joined_at = membership.joined_at or now
            membership.permission_version = int(membership.permission_version) + 1
            membership.save()
            MembershipPermission.objects.filter(
                tenant_id=tenant_id, membership_id=membership.id
            ).delete()

        MembershipRole.objects.filter(
            tenant_id=tenant_id, membership_id=membership.id
        ).delete()
        MembershipRole.objects.bulk_create(
            [
                MembershipRole(
                    tenant_id=tenant_id,
                    membership_id=membership.id,
                    role_id=role.id,
                    assigned_by_membership_id=inv.invited_by_membership_id,
                )
                for role in roles
            ]
        )

        inv.status = InvitationStatus.ACCEPTED
        inv.accepted_at = now
        inv.save(update_fields=["status", "accepted_at"])

        assert_entitlement_quota(
            tenant_id=tenant_id,
            entitlement_key="max_staff_users",
            requested_delta=0,
            lock_for_update=True,
            verify_within_limit=True,
            allow_write_restricted=is_bootstrap_owner_invite,
        )

        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="organization.invitation_accepted",
            resource_type="membership",
            resource_id=membership.id,
            actor_user_id=user.id,
            actor_membership_id=membership.id,
            changes={"email": invite_email, "roles": [r.slug for r in roles]},
            ip_address=ip_address,
            user_agent=user_agent,
        )

    return _create_session_for_user(
        user=user,
        tenant_id=tenant_id,
        membership=membership,
        mfa_verified_at=None,
        ip_address=ip_address,
        user_agent=user_agent,
    )
