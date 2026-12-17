"""Transactional IndustryOps B2B CompanyContact CRUD & deactivation services."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Final, cast

from django.db import IntegrityError, transaction

from apps.audit.services import AuditService
from apps.core.exceptions import ResourceNotFoundDomainError, ValidationDomainError
from apps.industryops.exceptions import DuplicateResourceError, ResourceInUseError
from apps.industryops.models import CompanyContact, CompanyInteraction
from apps.industryops.services.access import (
    COMPANY_WRITE_PERMISSIONS,
    assert_expected_updated_at,
    assert_has_any_permission,
    get_company_for_scope,
    mask_contact_audit_changes,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
    run_model_clean,
)
from apps.permissions.evaluator import ScopeResolver

MAX_CONTACT_FULL_NAME_LENGTH: Final[int] = 150
MAX_CONTACT_DESIGNATION_LENGTH: Final[int] = 100
MAX_CONTACT_DEPARTMENT_LENGTH: Final[int] = 100
MAX_CONTACT_EMAIL_LENGTH: Final[int] = 254
MAX_CONTACT_PHONE_LENGTH: Final[int] = 24

__all__ = [
    "MAX_CONTACT_DEPARTMENT_LENGTH",
    "MAX_CONTACT_DESIGNATION_LENGTH",
    "MAX_CONTACT_EMAIL_LENGTH",
    "MAX_CONTACT_FULL_NAME_LENGTH",
    "MAX_CONTACT_PHONE_LENGTH",
    "create_company_contact",
    "update_company_contact",
]


def _clear_other_primary_contacts(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    exclude_contact_id: uuid.UUID | None = None,
) -> list[str]:
    """Demote any other active primary contact on the same company under lock."""
    qs = (
        CompanyContact.objects.for_tenant(tenant_id)
        .select_for_update()
        .filter(company_id=company_id, is_primary=True)
    )
    if exclude_contact_id is not None:
        qs = qs.exclude(id=exclude_contact_id)
    demoted_ids: list[str] = []
    for prior in qs:
        prior.is_primary = False
        prior.save(update_fields=["is_primary", "updated_at"])
        demoted_ids.append(str(prior.id))
    return demoted_ids


def create_company_contact(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    full_name: str,
    designation: str = "",
    department: str = "",
    email: str = "",
    phone: str = "",
    is_primary: bool = False,
    is_active: bool = True,
    scope: ScopeResolver | None,
    caller_permissions: Any,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> CompanyContact:
    """Create a B2B contact with atomic primary switch and masked audit."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        COMPANY_WRITE_PERMISSIONS,
        detail=(
            "Creating partner contacts requires "
            "industryops.companies.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    with transaction.atomic():
        company = get_company_for_scope(
            tenant_id=validated_tenant,
            company_id=company_id,
            scope=scope,
            action_label="Managing contacts for this partner company",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )

        contact = CompanyContact(
            tenant_id=validated_tenant,
            company_id=company.id,
            full_name=full_name,
            designation=designation,
            department=department,
            email=email,
            phone=phone,
            is_primary=bool(is_primary),
            is_active=bool(is_active),
        )
        run_model_clean(contact)

        demoted_ids: list[str] = []
        if contact.is_primary and contact.is_active:
            demoted_ids = _clear_other_primary_contacts(
                tenant_id=validated_tenant,
                company_id=company.id,
            )

        try:
            with transaction.atomic():
                contact.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "Only one active primary contact may exist per partner company."
            ) from exc

        audit_changes = mask_contact_audit_changes(
            raw_changes={
                "contact_id": str(contact.id),
                "full_name": contact.full_name,
                "designation": contact.designation,
                "department": contact.department,
                "is_primary": contact.is_primary,
                "is_active": contact.is_active,
                "demoted_primary_contact_ids": demoted_ids,
            },
            has_email=bool(contact.email),
            has_phone=bool(contact.phone),
        )
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.company_contact.created",
            resource_type="company",
            resource_id=company.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=audit_changes,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return contact


def update_company_contact(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    contact_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: Any,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    full_name: str | None = None,
    designation: str | None = None,
    department: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    is_primary: bool | None = None,
    is_active: bool | None = None,
    expected_updated_at: datetime | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> CompanyContact:
    """Update or soft-deactivate a B2B contact, blocking referenced deactivation."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        COMPANY_WRITE_PERMISSIONS,
        detail=(
            "Updating partner contacts requires "
            "industryops.companies.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    with transaction.atomic():
        company = get_company_for_scope(
            tenant_id=validated_tenant,
            company_id=company_id,
            scope=scope,
            action_label="Updating contacts for this partner company",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        contact = (
            CompanyContact.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=contact_id, company_id=company.id)
            .first()
        )
        if contact is None:
            raise ResourceNotFoundDomainError(
                "Referenced company contact was not found."
            )

        assert_expected_updated_at(
            actual=contact.updated_at,
            expected=expected_updated_at,
            resource_label="Company contact",
        )

        was_active = bool(contact.is_active)
        target_active = was_active if is_active is None else bool(is_active)
        deactivating = was_active and not target_active

        if not target_active and is_primary is True:
            msg = "Inactive company contacts cannot be marked primary."
            raise ValidationDomainError(
                msg,
                field_errors={"is_primary": [{"code": "INVALID", "message": msg}]},
            )

        if deactivating:
            has_interactions = (
                CompanyInteraction.objects.for_tenant(validated_tenant)
                .filter(company_id=company.id, contact_id=contact.id)
                .exists()
            )
            if has_interactions:
                raise ResourceInUseError(
                    "Cannot deactivate a contact referenced by existing "
                    "company interactions."
                )

        raw_changes: dict[str, Any] = {"contact_id": str(contact.id)}
        email_updated: bool | None = None
        phone_updated: bool | None = None

        if full_name is not None and full_name.strip() != contact.full_name:
            raw_changes["full_name"] = {
                "from": contact.full_name,
                "to": full_name.strip(),
            }
            contact.full_name = full_name

        if designation is not None and designation.strip() != contact.designation:
            raw_changes["designation"] = {
                "from": contact.designation,
                "to": designation.strip(),
            }
            contact.designation = designation

        if department is not None and department.strip() != contact.department:
            raw_changes["department"] = {
                "from": contact.department,
                "to": department.strip(),
            }
            contact.department = department

        if email is not None:
            normalized_email_in = email.strip().lower()
            if normalized_email_in != contact.email:
                contact.email = email
                email_updated = True

        if phone is not None:
            normalized_phone_in = phone.strip()
            if normalized_phone_in != contact.phone:
                contact.phone = phone
                phone_updated = True

        if is_active is not None and target_active != contact.is_active:
            raw_changes["is_active"] = {"from": contact.is_active, "to": target_active}
            contact.is_active = target_active

        if not target_active and contact.is_primary:
            raw_changes["is_primary"] = {"from": True, "to": False}
            contact.is_primary = False
        elif is_primary is not None and bool(is_primary) != contact.is_primary:
            raw_changes["is_primary"] = {
                "from": contact.is_primary,
                "to": bool(is_primary),
            }
            contact.is_primary = bool(is_primary)

        if len(raw_changes) == 1 and email_updated is None and phone_updated is None:
            return cast(CompanyContact, contact)

        run_model_clean(contact)

        demoted_ids: list[str] = []
        if contact.is_primary and contact.is_active:
            demoted_ids = _clear_other_primary_contacts(
                tenant_id=validated_tenant,
                company_id=company.id,
                exclude_contact_id=contact.id,
            )
            if demoted_ids:
                raw_changes["demoted_primary_contact_ids"] = demoted_ids

        try:
            with transaction.atomic():
                contact.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "Only one active primary contact may exist per partner company."
            ) from exc

        audit_changes = mask_contact_audit_changes(
            raw_changes=raw_changes,
            email_updated=email_updated,
            phone_updated=phone_updated,
            has_email=bool(contact.email),
            has_phone=bool(contact.phone),
        )
        action = (
            "industryops.company_contact.deactivated"
            if deactivating
            else "industryops.company_contact.updated"
        )
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=action,
            resource_type="company",
            resource_id=company.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=audit_changes,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return cast(CompanyContact, contact)
