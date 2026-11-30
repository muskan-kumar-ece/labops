"""Tenant-scoped Organization domain services (campuses, depts, invites)."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.auth_crypto import generate_opaque_token, hash_token
from apps.accounts.models import User
from apps.audit.services import AuditService
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.quotas import assert_entitlement_quota
from apps.core.tenancy import TenantContextMissingError, active_tenant_id
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionRelationship,
    InstitutionRelationshipStatus,
    InstitutionRelationshipType,
    Invitation,
    InvitationStatus,
    Membership,
    OrgUnitStatus,
    ScopeLevel,
    Tenant,
)
from apps.outbox.services import OutboxService
from config.db_routers import platform_admin_db_context


def _require_non_blank(raw: str, field_label: str) -> str:
    cleaned = (raw or "").strip()
    if not cleaned:
        raise ValidationDomainError(f"{field_label} cannot be blank.")
    return cleaned


def _require_matching_tenant(tenant_id: uuid.UUID) -> None:
    if active_tenant_id() != tenant_id:
        raise TenantContextMissingError(
            "Organization service operation requires matching active tenant_context()."
        )


def _validate_iana_timezone(raw_tz: str) -> str:
    cleaned = raw_tz.strip()
    if not cleaned:
        raise ValidationDomainError("Timezone cannot be blank.")
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise ValidationDomainError(
            f"Unsupported IANA timezone identifier '{cleaned}'."
        ) from exc
    return cleaned


def update_tenant_profile(
    *,
    tenant_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    name: str | None = None,
    legal_name: str | None = None,
    registration_identifier: str | None = None,
    gstin: str | None = None,
    billing_email: str | None = None,
    address: str | None = None,
    state_code: str | None = None,
    timezone_name: str | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Tenant:
    """Update safe institutional metadata (never slug/status/institution_type)."""
    _require_matching_tenant(tenant_id)
    changes: dict[str, Any] = {}
    with platform_admin_db_context():
        tenant = Tenant.objects.filter(id=tenant_id).first()
        if tenant is None:
            raise ResourceNotFoundDomainError("Tenant was not found.")
        update_fields: list[str] = ["updated_at"]
        if name is not None:
            clean = name.strip()
            if not clean:
                raise ValidationDomainError("Institution name cannot be blank.")
            if clean != tenant.name:
                changes["name"] = {"from": tenant.name, "to": clean}
                tenant.name = clean
                update_fields.append("name")
        if legal_name is not None:
            clean_legal = legal_name.strip()
            if not clean_legal:
                raise ValidationDomainError("Legal name cannot be blank.")
            if clean_legal != tenant.legal_name:
                changes["legal_name"] = {"from": tenant.legal_name, "to": clean_legal}
                tenant.legal_name = clean_legal
                update_fields.append("legal_name")
        if registration_identifier is not None:
            clean_reg = registration_identifier.strip()
            if clean_reg != tenant.registration_identifier:
                changes["registration_identifier"] = clean_reg
                tenant.registration_identifier = clean_reg
                update_fields.append("registration_identifier")
        if gstin is not None:
            clean_gstin = gstin.strip().upper() or None
            if clean_gstin and len(clean_gstin) > 15:
                raise ValidationDomainError("GSTIN must not exceed 15 characters.")
            if clean_gstin != tenant.gstin:
                changes["gstin"] = clean_gstin
                tenant.gstin = clean_gstin
                update_fields.append("gstin")
        if billing_email is not None:
            clean_bill = User.objects.normalize_email(billing_email)
            if not clean_bill or "@" not in clean_bill:
                raise ValidationDomainError("Valid billing email is required.")
            if clean_bill != tenant.billing_email:
                changes["billing_email"] = clean_bill
                tenant.billing_email = clean_bill
                update_fields.append("billing_email")
        if address is not None and address.strip() != tenant.address:
            tenant.address = address.strip()
            changes["address"] = tenant.address
            update_fields.append("address")
        if state_code is not None and state_code.strip().upper() != tenant.state_code:
            tenant.state_code = state_code.strip().upper()
            changes["state_code"] = tenant.state_code
            update_fields.append("state_code")
        if timezone_name is not None:
            valid_tz = _validate_iana_timezone(timezone_name)
            if valid_tz != tenant.timezone:
                tenant.timezone = valid_tz
                changes["timezone"] = tenant.timezone
                update_fields.append("timezone")
        if len(update_fields) > 1:
            tenant.save(update_fields=update_fields)

    if changes:
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="organization.profile_updated",
            resource_type="tenant",
            resource_id=tenant_id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
        )
    return tenant


def create_campus(
    *,
    tenant_id: uuid.UUID,
    name: str,
    code: str,
    address: str = "",
    is_default: bool = False,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Campus:
    """Create a campus inside the tenant while maintaining sole-default integrity."""
    _require_matching_tenant(tenant_id)
    clean_name = _require_non_blank(name, "Campus name")
    clean_code = code.strip().upper()
    if not clean_code or len(clean_code) > 32:
        raise ValidationDomainError("Campus code must be 1-32 characters.")

    with transaction.atomic():
        assert_entitlement_quota(
            tenant_id=tenant_id,
            entitlement_key="max_campuses",
            requested_delta=1,
            lock_for_update=True,
        )
        if (
            Campus.objects.filter(tenant_id=tenant_id, code=clean_code)
            .select_for_update()
            .exists()
        ):
            raise LabOpsAPIError(
                f"Campus code '{clean_code}' already exists in this institution.",
                code="DUPLICATE_RESOURCE",
                status_code=409,
            )
        if is_default:
            Campus.objects.filter(
                tenant_id=tenant_id, is_default=True
            ).select_for_update().update(is_default=False)
        try:
            campus = cast(
                Campus,
                Campus.objects.create(
                    tenant_id=tenant_id,
                    name=clean_name,
                    code=clean_code,
                    address=address.strip(),
                    is_default=bool(is_default),
                    status=OrgUnitStatus.ACTIVE,
                ),
            )
        except IntegrityError as exc:
            raise LabOpsAPIError(
                f"Campus code '{clean_code}' already exists in this institution.",
                code="DUPLICATE_RESOURCE",
                status_code=409,
            ) from exc
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="organization.campus_created",
            resource_type="campus",
            resource_id=campus.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "name": campus.name,
                "code": campus.code,
                "is_default": campus.is_default,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return campus


def update_campus(
    *,
    tenant_id: uuid.UUID,
    campus: Campus,
    name: str | None = None,
    code: str | None = None,
    address: str | None = None,
    is_default: bool | None = None,
    status_value: str | None = None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    caller_scope: Any | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Campus:
    """Update campus details safely while protecting the sole active default campus."""
    _require_matching_tenant(tenant_id)
    if (
        is_default is not None
        and caller_scope is not None
        and getattr(caller_scope, "scope_level", None) != ScopeLevel.TENANT
    ):
        raise PermissionDeniedDomainError(
            "Changing the default institutional campus requires "
            "institution-wide (TENANT) scope."
        )
    if status_value is not None and status_value not in OrgUnitStatus.values:
        raise ValidationDomainError(f"Unsupported campus status '{status_value}'.")

    with transaction.atomic():
        if campus.is_default and (
            is_default is False or status_value == OrgUnitStatus.INACTIVE
        ):
            has_other_default = (
                Campus.objects.filter(
                    tenant_id=tenant_id,
                    is_default=True,
                    status=OrgUnitStatus.ACTIVE,
                )
                .exclude(id=campus.id)
                .select_for_update()
                .exists()
            )
            if not has_other_default:
                raise LabOpsAPIError(
                    "Institution must keep at least one active default campus.",
                    code="CONFLICT",
                    status_code=409,
                )

        if code is not None:
            clean_code = code.strip().upper()
            if not clean_code or len(clean_code) > 32:
                raise ValidationDomainError("Campus code must be 1-32 characters.")
            if (
                clean_code != campus.code
                and Campus.objects.filter(tenant_id=tenant_id, code=clean_code)
                .exclude(id=campus.id)
                .select_for_update()
                .exists()
            ):
                raise LabOpsAPIError(
                    f"Campus code '{clean_code}' already exists in this institution.",
                    code="DUPLICATE_RESOURCE",
                    status_code=409,
                )
            campus.code = clean_code

        if is_default is True:
            Campus.objects.filter(tenant_id=tenant_id, is_default=True).exclude(
                id=campus.id
            ).select_for_update().update(is_default=False)
            campus.is_default = True
        elif is_default is False:
            campus.is_default = False
        if name is not None:
            campus.name = _require_non_blank(name, "Campus name")
        if address is not None:
            campus.address = address.strip()
        if status_value is not None:
            if (
                campus.status != OrgUnitStatus.ACTIVE
                and status_value == OrgUnitStatus.ACTIVE
            ):
                assert_entitlement_quota(
                    tenant_id=tenant_id,
                    entitlement_key="max_campuses",
                    requested_delta=1,
                    lock_for_update=True,
                )
            campus.status = status_value
        campus.save()

        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="organization.campus_updated",
            resource_type="campus",
            resource_id=campus.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"name": campus.name, "code": campus.code, "status": campus.status},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return campus


def delete_campus(
    *,
    tenant_id: uuid.UUID,
    campus: Campus,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> None:
    """Delete an unused non-default campus safely."""
    _require_matching_tenant(tenant_id)
    if campus.is_default:
        raise LabOpsAPIError(
            "Default campus cannot be deleted.",
            code="CONFLICT",
            status_code=409,
        )
    if Department.objects.filter(tenant_id=tenant_id, campus_id=campus.id).exists():
        raise LabOpsAPIError(
            "Remove or reassign departments before deleting this campus.",
            code="CONFLICT",
            status_code=409,
        )
    if Membership.objects.filter(
        tenant_id=tenant_id, primary_campus_id=campus.id
    ).exists():
        raise LabOpsAPIError(
            "Reassign members before deleting this campus.",
            code="CONFLICT",
            status_code=409,
        )
    target_cid = str(campus.id)
    if any(
        target_cid in (str(c) for c in (getattr(m, "scoped_campus_ids", None) or []))
        for m in Membership.objects.filter(tenant_id=tenant_id)
    ):
        raise LabOpsAPIError(
            "Remove campus from member scoped assignments before deleting.",
            code="CONFLICT",
            status_code=409,
        )

    with transaction.atomic():
        campus_id = campus.id
        campus_code = campus.code
        campus.delete()
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="organization.campus_deleted",
            resource_type="campus",
            resource_id=campus_id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"code": campus_code},
            ip_address=ip_address,
            user_agent=user_agent,
        )


def create_department(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID,
    name: str,
    code: str,
    head_membership_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Department:
    """Create a campus-bound department enforcing tenant composite FK integrity."""
    _require_matching_tenant(tenant_id)
    campus = Campus.objects.filter(tenant_id=tenant_id, id=campus_id).first()
    if campus is None:
        raise ResourceNotFoundDomainError("Target campus was not found in institution.")
    clean_name = _require_non_blank(name, "Department name")
    clean_code = code.strip().upper()
    if not clean_code or len(clean_code) > 32:
        raise ValidationDomainError("Department code must be 1-32 characters.")
    if (
        head_membership_id is not None
        and not Membership.objects.filter(
            tenant_id=tenant_id,
            id=head_membership_id,
            status="ACTIVE",
        ).exists()
    ):
        raise ValidationDomainError(
            "Department head membership must be an active member of this institution."
        )

    with transaction.atomic():
        if (
            Department.objects.filter(
                tenant_id=tenant_id, campus_id=campus.id, code=clean_code
            )
            .select_for_update()
            .exists()
        ):
            raise LabOpsAPIError(
                f"Department code '{clean_code}' already exists in "
                f"campus '{campus.code}'.",
                code="DUPLICATE_RESOURCE",
                status_code=409,
            )
        department = cast(
            Department,
            Department.objects.create(
                tenant_id=tenant_id,
                campus_id=campus.id,
                name=clean_name,
                code=clean_code,
                head_membership_id=head_membership_id,
                status=OrgUnitStatus.ACTIVE,
            ),
        )
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="organization.department_created",
            resource_type="department",
            resource_id=department.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"campus_id": str(campus.id), "code": department.code},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return department


def update_department(
    *,
    tenant_id: uuid.UUID,
    department: Department,
    name: str | None = None,
    code: str | None = None,
    head_membership_id: uuid.UUID | None = None,
    clear_head: bool = False,
    status_value: str | None = None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Department:
    """Update department attributes safely."""
    _require_matching_tenant(tenant_id)
    if status_value is not None and status_value not in OrgUnitStatus.values:
        raise ValidationDomainError(f"Unsupported department status '{status_value}'.")
    if code is not None:
        clean_code = code.strip().upper()
        if (
            clean_code != department.code
            and Department.objects.filter(
                tenant_id=tenant_id,
                campus_id=department.campus_id,
                code=clean_code,
            )
            .exclude(id=department.id)
            .exists()
        ):
            raise LabOpsAPIError(
                f"Department code '{clean_code}' already exists in this campus.",
                code="DUPLICATE_RESOURCE",
                status_code=409,
            )
        department.code = clean_code
    if clear_head:
        department.head_membership_id = None
    elif head_membership_id is not None:
        if not Membership.objects.filter(
            tenant_id=tenant_id,
            id=head_membership_id,
            status="ACTIVE",
        ).exists():
            raise ValidationDomainError(
                "Department head membership must be an active member of this "
                "institution."
            )
        department.head_membership_id = head_membership_id
    if name is not None:
        department.name = _require_non_blank(name, "Department name")
    if status_value is not None:
        department.status = status_value

    with transaction.atomic():
        department.save()
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="organization.department_updated",
            resource_type="department",
            resource_id=department.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "name": department.name,
                "code": department.code,
                "status": department.status,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return department


def delete_department(
    *,
    tenant_id: uuid.UUID,
    department: Department,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> None:
    """Delete an unused department safely."""
    _require_matching_tenant(tenant_id)
    if Membership.objects.filter(
        tenant_id=tenant_id, primary_department_id=department.id
    ).exists():
        raise LabOpsAPIError(
            "Reassign department members before deleting this department.",
            code="CONFLICT",
            status_code=409,
        )
    target_did = str(department.id)
    if any(
        target_did
        in (str(d) for d in (getattr(m, "scoped_department_ids", None) or []))
        for m in Membership.objects.filter(tenant_id=tenant_id)
    ):
        raise LabOpsAPIError(
            "Remove department from member scoped assignments before deleting.",
            code="CONFLICT",
            status_code=409,
        )
    with transaction.atomic():
        dept_id = department.id
        dept_code = department.code
        department.delete()
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="organization.department_deleted",
            resource_type="department",
            resource_id=dept_id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"code": dept_code},
            ip_address=ip_address,
            user_agent=user_agent,
        )


def create_relationship(
    *,
    tenant_id: uuid.UUID,
    related_institution_name: str,
    relationship_type: str,
    related_tenant_id: uuid.UUID | None = None,
    effective_from: date | None = None,
    effective_to: date | None = None,
    notes: str = "",
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> InstitutionRelationship:
    """Record metadata-only affiliation/consortium link (Workflow E)."""
    _require_matching_tenant(tenant_id)
    clean_rel_name = _require_non_blank(
        related_institution_name, "Related institution name"
    )
    if relationship_type not in InstitutionRelationshipType.values:
        raise ValidationDomainError(
            f"Unsupported relationship_type '{relationship_type}'."
        )
    if effective_from and effective_to and effective_to < effective_from:
        raise ValidationDomainError("effective_to must be on or after effective_from.")
    if related_tenant_id == tenant_id:
        raise ValidationDomainError("Institution cannot link to itself.")
    if related_tenant_id is not None:
        with platform_admin_db_context():
            if not Tenant.objects.filter(id=related_tenant_id).exists():
                raise ValidationDomainError(
                    "Referenced related_tenant_id does not exist."
                )

    with transaction.atomic():
        rel = cast(
            InstitutionRelationship,
            InstitutionRelationship.objects.create(
                tenant_id=tenant_id,
                related_tenant_id=related_tenant_id,
                related_institution_name=clean_rel_name,
                relationship_type=relationship_type,
                effective_from=effective_from,
                effective_to=effective_to,
                status=InstitutionRelationshipStatus.ACTIVE,
                notes=notes.strip(),
            ),
        )
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="organization.relationship_created",
            resource_type="institution_relationship",
            resource_id=rel.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"relationship_type": rel.relationship_type},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return rel


def create_invitation(
    *,
    tenant_id: uuid.UUID,
    email: str,
    full_name: str = "",
    intended_role_ids: list[uuid.UUID],
    primary_campus_id: uuid.UUID | None = None,
    primary_department_id: uuid.UUID | None = None,
    invited_by_membership_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
) -> tuple[Invitation, str]:
    """Create hashed 72-hour staff invitation inside matching tenant_context."""
    _require_matching_tenant(tenant_id)
    clean_email = User.objects.normalize_email(email)
    if not clean_email or "@" not in clean_email:
        raise ValidationDomainError("A valid invitee email address is required.")
    if not intended_role_ids:
        raise ValidationDomainError("At least one intended role is required.")

    existing_member = (
        Membership.objects.filter(
            tenant_id=tenant_id,
            user__email__iexact=clean_email,
        )
        .exclude(status="REVOKED")
        .exists()
    )
    if existing_member:
        raise LabOpsAPIError(
            "An active or suspended membership already exists for this email.",
            code="DUPLICATE_RESOURCE",
            status_code=409,
        )

    now = timezone.now()
    if Invitation.objects.filter(
        tenant_id=tenant_id,
        email__iexact=clean_email,
        status=InvitationStatus.PENDING,
        expires_at__gt=now,
    ).exists():
        raise LabOpsAPIError(
            "An active pending invitation already exists for this email.",
            code="DUPLICATE_RESOURCE",
            status_code=409,
        )

    if (
        primary_campus_id is not None
        and not Campus.objects.filter(
            tenant_id=tenant_id, id=primary_campus_id
        ).exists()
    ):
        raise ValidationDomainError("Primary campus was not found in this institution.")
    if primary_department_id is not None:
        dept = Department.objects.filter(
            tenant_id=tenant_id, id=primary_department_id
        ).first()
        if dept is None:
            raise ValidationDomainError(
                "Primary department was not found in this institution."
            )
        if primary_campus_id is None:
            primary_campus_id = dept.campus_id
        elif dept.campus_id != primary_campus_id:
            raise ValidationDomainError(
                "Primary department does not belong to primary campus."
            )

    expiry_hours = int(getattr(settings, "AUTH_INVITATION_EXPIRY_HOURS", 72))
    raw_token = generate_opaque_token(32)
    token_hash = hash_token(raw_token)
    expires_at = now + timedelta(hours=max(1, expiry_hours))

    with transaction.atomic():
        assert_entitlement_quota(
            tenant_id=tenant_id,
            entitlement_key="max_staff_users",
            requested_delta=1,
            lock_for_update=True,
        )
        now_locked = timezone.now()
        if Invitation.objects.filter(
            tenant_id=tenant_id,
            email__iexact=clean_email,
            status=InvitationStatus.PENDING,
            expires_at__gt=now_locked,
        ).exists():
            raise LabOpsAPIError(
                "An active pending invitation already exists for this email.",
                code="DUPLICATE_RESOURCE",
                status_code=409,
            )
        invitation = Invitation.objects.create(
            tenant_id=tenant_id,
            email=clean_email,
            full_name=full_name.strip(),
            token_hash=token_hash,
            intended_role_ids=[str(rid) for rid in intended_role_ids],
            primary_campus_id=primary_campus_id,
            primary_department_id=primary_department_id,
            invited_by_membership_id=invited_by_membership_id,
            status=InvitationStatus.PENDING,
            expires_at=expires_at,
        )
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="organization.invitation_created",
            resource_type="invitation",
            resource_id=invitation.id,
            actor_user_id=actor_user_id,
            actor_membership_id=invited_by_membership_id,
            changes={"email": clean_email, "role_count": len(intended_role_ids)},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="organization.invitation.sent",
            aggregate_type="invitation",
            aggregate_id=invitation.id,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            actor_membership_id=invited_by_membership_id,
            data={
                "invitation_id": str(invitation.id),
                "recipient_email": clean_email,
                "full_name": full_name.strip(),
                "expires_at": expires_at.isoformat(),
            },
            idempotency_key=f"invite:{invitation.id}",
        )
        return invitation, raw_token


def revoke_invitation(
    *,
    tenant_id: uuid.UUID,
    invitation: Invitation,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> Invitation:
    """Revoke a PENDING invitation so its token can no longer be accepted."""
    _require_matching_tenant(tenant_id)
    if invitation.status != InvitationStatus.PENDING:
        raise LabOpsAPIError(
            "Only pending invitations can be revoked.",
            code="CONFLICT",
            status_code=409,
        )
    with transaction.atomic():
        invitation.status = InvitationStatus.REVOKED
        invitation.save(update_fields=["status"])
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="organization.invitation_revoked",
            resource_type="invitation",
            resource_id=invitation.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"email": invitation.email},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return invitation
