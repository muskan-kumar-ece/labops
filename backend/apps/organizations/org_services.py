"""Tenant-scoped Organization domain services (campuses, depts, invites)."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.db import IntegrityError, connection, transaction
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
    MembershipStatus,
    OrgUnitStatus,
    ScopeLevel,
    Tenant,
    TenantStatus,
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


_UNSET: Any = object()


def _validate_relationship_dates(
    effective_from: date | None,
    effective_to: date | None,
) -> None:
    if (
        effective_from is not None
        and effective_to is not None
        and effective_to < effective_from
    ):
        raise ValidationDomainError(
            "effective_to must be on or after effective_from.",
            field_errors={
                "effective_to": [
                    {
                        "code": "INVALID_DATE_RANGE",
                        "message": "End date cannot be earlier than start date.",
                    }
                ]
            },
        )


def _validate_relationship_external_tenant_link(
    *,
    tenant_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    related_tenant_id: uuid.UUID,
) -> None:
    """Authorize related_tenant_id without global tenant oracles (FND-P7-09)."""
    if related_tenant_id == tenant_id:
        raise ValidationDomainError("Institution cannot link to itself.")

    # Resolve purely through caller-scoped SECURITY DEFINER helper; never open
    # platform_admin_db_context() or return distinct errors across nonexistent,
    # unauthorized, and ineligible external tenants.
    eligible = False
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT tenant_id, tenant_status, membership_status
            FROM auth_get_user_memberships(%s);
            """,
            [str(actor_user_id)],
        )
        rows = cursor.fetchall()
    for row in rows:
        row_tid = uuid.UUID(str(row[0]))
        t_status = str(row[1])
        m_status = str(row[2])
        if (
            row_tid == related_tenant_id
            and m_status == MembershipStatus.ACTIVE
            and t_status in {TenantStatus.ACTIVE, TenantStatus.PILOT}
        ):
            eligible = True
            break
    if not eligible:
        msg = (
            "Referenced external tenant is unavailable or cannot be linked "
            "from this workspace."
        )
        raise ValidationDomainError(
            msg,
            field_errors={
                "related_tenant_id": [
                    {
                        "code": "INVALID_RELATED_TENANT",
                        "message": msg,
                    }
                ]
            },
        )


def get_relationship(
    *,
    tenant_id: uuid.UUID,
    relationship_id: uuid.UUID,
) -> InstitutionRelationship:
    """Fetch a tenant-owned institutional relationship or fail closed with 404."""
    _require_matching_tenant(tenant_id)
    rel = InstitutionRelationship.objects.filter(
        tenant_id=tenant_id, id=relationship_id
    ).first()
    if rel is None:
        raise ResourceNotFoundDomainError("Institution relationship was not found.")
    return cast(InstitutionRelationship, rel)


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
    """Record metadata-only affiliation/consortium link (Workflow E / ADR-007)."""
    _require_matching_tenant(tenant_id)
    clean_rel_name = _require_non_blank(
        related_institution_name, "Related institution name"
    )
    if len(clean_rel_name) > 255:
        raise ValidationDomainError(
            "Related institution name cannot exceed 255 characters."
        )
    if relationship_type not in InstitutionRelationshipType.values:
        raise ValidationDomainError(
            f"Unsupported relationship_type '{relationship_type}'."
        )
    _validate_relationship_dates(effective_from, effective_to)
    if related_tenant_id is not None:
        _validate_relationship_external_tenant_link(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            related_tenant_id=related_tenant_id,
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
            changes={
                "relationship_type": rel.relationship_type,
                "related_institution_name": rel.related_institution_name,
                "status": rel.status,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return rel


def update_relationship(
    *,
    tenant_id: uuid.UUID,
    relationship_id: uuid.UUID,
    related_institution_name: str | None = None,
    relationship_type: str | None = None,
    related_tenant_id: Any = _UNSET,
    effective_from: Any = _UNSET,
    effective_to: Any = _UNSET,
    status_value: str | None = None,
    notes: str | None = None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> InstitutionRelationship:
    """Update metadata or lifecycle state (`ACTIVE <-> INACTIVE -> ENDED`) safely."""
    _require_matching_tenant(tenant_id)
    with transaction.atomic():
        rel = (
            InstitutionRelationship.objects.select_for_update()
            .filter(tenant_id=tenant_id, id=relationship_id)
            .first()
        )
        if rel is None:
            raise ResourceNotFoundDomainError("Institution relationship was not found.")
        if rel.status == InstitutionRelationshipStatus.ENDED:
            raise LabOpsAPIError(
                "Ended institution relationships are terminal and immutable.",
                code="INVALID_STATE_TRANSITION",
                status_code=409,
            )

        changes: dict[str, Any] = {}
        update_fields: list[str] = []

        if related_institution_name is not None:
            clean_rel_name = _require_non_blank(
                related_institution_name, "Related institution name"
            )
            if len(clean_rel_name) > 255:
                raise ValidationDomainError(
                    "Related institution name cannot exceed 255 characters."
                )
            if clean_rel_name != rel.related_institution_name:
                changes["related_institution_name"] = {
                    "from": rel.related_institution_name,
                    "to": clean_rel_name,
                }
                rel.related_institution_name = clean_rel_name
                update_fields.append("related_institution_name")

        if relationship_type is not None:
            if relationship_type not in InstitutionRelationshipType.values:
                raise ValidationDomainError(
                    f"Unsupported relationship_type '{relationship_type}'."
                )
            if relationship_type != rel.relationship_type:
                changes["relationship_type"] = {
                    "from": rel.relationship_type,
                    "to": relationship_type,
                }
                rel.relationship_type = relationship_type
                update_fields.append("relationship_type")

        if related_tenant_id is not _UNSET:
            target_related_tid = (
                uuid.UUID(str(related_tenant_id))
                if related_tenant_id is not None
                else None
            )
            if target_related_tid != rel.related_tenant_id:
                if target_related_tid is not None:
                    _validate_relationship_external_tenant_link(
                        tenant_id=tenant_id,
                        actor_user_id=actor_user_id,
                        related_tenant_id=target_related_tid,
                    )
                changes["related_tenant_id"] = {
                    "from": (
                        str(rel.related_tenant_id) if rel.related_tenant_id else None
                    ),
                    "to": str(target_related_tid) if target_related_tid else None,
                }
                rel.related_tenant_id = target_related_tid
                update_fields.append("related_tenant_id")

        next_effective_from = (
            effective_from if effective_from is not _UNSET else rel.effective_from
        )
        next_effective_to = (
            effective_to if effective_to is not _UNSET else rel.effective_to
        )
        _validate_relationship_dates(next_effective_from, next_effective_to)

        if effective_from is not _UNSET and next_effective_from != rel.effective_from:
            changes["effective_from"] = {
                "from": rel.effective_from.isoformat() if rel.effective_from else None,
                "to": (
                    next_effective_from.isoformat() if next_effective_from else None
                ),
            }
            rel.effective_from = next_effective_from
            update_fields.append("effective_from")

        if effective_to is not _UNSET and next_effective_to != rel.effective_to:
            changes["effective_to"] = {
                "from": rel.effective_to.isoformat() if rel.effective_to else None,
                "to": next_effective_to.isoformat() if next_effective_to else None,
            }
            rel.effective_to = next_effective_to
            update_fields.append("effective_to")

        if notes is not None:
            clean_notes = notes.strip()
            if clean_notes != rel.notes:
                changes["notes"] = {"from": rel.notes, "to": clean_notes}
                rel.notes = clean_notes
                update_fields.append("notes")

        if status_value is not None:
            if status_value not in InstitutionRelationshipStatus.values:
                raise ValidationDomainError(
                    f"Unsupported relationship status '{status_value}'."
                )
            if status_value != rel.status:
                changes["status"] = {"from": rel.status, "to": status_value}
                rel.status = status_value
                update_fields.append("status")

        if update_fields:
            rel.save(update_fields=update_fields)
            AuditService.log_tenant_event(
                tenant_id=tenant_id,
                action="organization.relationship_updated",
                resource_type="institution_relationship",
                resource_id=rel.id,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                changes=changes,
                ip_address=ip_address,
                user_agent=user_agent,
            )
        return cast(InstitutionRelationship, rel)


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
