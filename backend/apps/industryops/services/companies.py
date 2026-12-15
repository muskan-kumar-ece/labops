"""Transactional IndustryOps partner Company CRUD & quota lifecycle services."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Final

from django.db import IntegrityError, transaction
from django.db.models.functions import Lower, Trim

from apps.audit.services import AuditService
from apps.core.exceptions import ValidationDomainError
from apps.industryops.enums import BILLABLE_COMPANY_STATUSES, CompanyStatus
from apps.industryops.exceptions import DuplicateResourceError
from apps.industryops.models import Company
from apps.industryops.quota_guards import assert_company_quota
from apps.industryops.services.access import (
    COMPANY_WRITE_PERMISSIONS,
    assert_expected_updated_at,
    assert_has_any_permission,
    get_company_for_scope,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
    resolve_and_validate_owner_membership,
    run_model_clean,
)
from apps.permissions.evaluator import ScopeResolver

ALLOWED_COMPANY_CREATE_STATUSES: Final[frozenset[str]] = frozenset(
    {CompanyStatus.PROSPECT, CompanyStatus.ACTIVE}
)
MAX_COMPANY_NAME_LENGTH: Final[int] = 200
MAX_SECTOR_LENGTH: Final[int] = 100
MAX_WEBSITE_LENGTH: Final[int] = 255
MAX_CITY_LENGTH: Final[int] = 100

__all__ = [
    "ALLOWED_COMPANY_CREATE_STATUSES",
    "MAX_CITY_LENGTH",
    "MAX_COMPANY_NAME_LENGTH",
    "MAX_SECTOR_LENGTH",
    "MAX_WEBSITE_LENGTH",
    "create_company",
    "update_company",
]


def _normalize_company_name(name: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ValidationDomainError(
            "Company name cannot be blank.",
            field_errors={
                "name": [
                    {"code": "REQUIRED", "message": "Company name cannot be blank."}
                ]
            },
        )
    cleaned = name.strip()
    if len(cleaned) > MAX_COMPANY_NAME_LENGTH:
        raise ValidationDomainError(
            f"Company name must not exceed {MAX_COMPANY_NAME_LENGTH} characters.",
            field_errors={
                "name": [
                    {
                        "code": "MAX_LENGTH",
                        "message": (
                            f"Company name must not exceed "
                            f"{MAX_COMPANY_NAME_LENGTH} characters."
                        ),
                    }
                ]
            },
        )
    return cleaned


def _assert_unique_company_name(
    *,
    tenant_id: uuid.UUID,
    cleaned_name: str,
    exclude_company_id: uuid.UUID | None = None,
) -> None:
    qs = (
        Company.objects.for_tenant(tenant_id)
        .annotate(normalized_name=Lower(Trim("name")))
        .filter(normalized_name=cleaned_name.lower())
    )
    if exclude_company_id is not None:
        qs = qs.exclude(id=exclude_company_id)
    if qs.exists():
        raise DuplicateResourceError(
            f"A partner company named '{cleaned_name}' already exists "
            "in this institution."
        )


def create_company(
    *,
    tenant_id: uuid.UUID,
    name: str,
    industry_sector: str = "",
    website: str = "",
    city: str = "",
    address: str = "",
    status: str = CompanyStatus.ACTIVE,
    owner_membership_id: uuid.UUID | None = None,
    owner_provided: bool = False,
    scope: ScopeResolver | None,
    caller_permissions: Any,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> Company:
    """Register a partner Company enforcing normalized uniqueness & max_companies."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        COMPANY_WRITE_PERMISSIONS,
        detail=(
            "Creating a partner company requires "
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
    if status not in ALLOWED_COMPANY_CREATE_STATUSES:
        raise ValidationDomainError(
            "New partner companies must be created with status 'PROSPECT' or 'ACTIVE'.",
            field_errors={
                "status": [
                    {
                        "code": "INVALID_CHOICE",
                        "message": (
                            "Status must be PROSPECT or ACTIVE when creating a company."
                        ),
                    }
                ]
            },
        )
    cleaned_name = _normalize_company_name(name)
    resolved_owner_id = resolve_and_validate_owner_membership(
        tenant_id=validated_tenant,
        requested_owner_id=owner_membership_id,
        owner_provided=owner_provided or (owner_membership_id is not None),
        actor_membership=actor,
        scope=scope,
        trusted_internal=trusted_internal,
        is_create=True,
    )

    candidate = Company(
        tenant_id=validated_tenant,
        name=cleaned_name,
        industry_sector=industry_sector,
        website=website,
        city=city,
        address=address,
        status=status,
        owner_membership_id=resolved_owner_id,
    )
    run_model_clean(candidate)

    with transaction.atomic():
        assert_company_quota(
            tenant_id=validated_tenant,
            requested_delta=1,
            lock_for_update=True,
        )
        _assert_unique_company_name(
            tenant_id=validated_tenant,
            cleaned_name=candidate.name,
        )
        try:
            with transaction.atomic():
                candidate.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                f"A partner company named '{candidate.name}' already exists "
                "in this institution."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.company.created",
            resource_type="company",
            resource_id=candidate.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "name": candidate.name,
                "industry_sector": candidate.industry_sector,
                "website": candidate.website,
                "city": candidate.city,
                "status": candidate.status,
                "owner_membership_id": (
                    str(candidate.owner_membership_id)
                    if candidate.owner_membership_id
                    else None
                ),
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return candidate


def update_company(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: Any,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    name: str | None = None,
    industry_sector: str | None = None,
    website: str | None = None,
    city: str | None = None,
    address: str | None = None,
    status: str | None = None,
    owner_membership_id: uuid.UUID | None = None,
    owner_provided: bool = False,
    expected_updated_at: datetime | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> Company:
    """Update a partner Company and enforce quota on INACTIVE reactivation."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        COMPANY_WRITE_PERMISSIONS,
        detail=(
            "Updating a partner company requires "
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

    if status is not None and status not in CompanyStatus.values:
        raise ValidationDomainError(
            f"Unsupported company status '{status}'.",
            field_errors={
                "status": [
                    {"code": "INVALID_CHOICE", "message": f"Invalid status '{status}'."}
                ]
            },
        )

    with transaction.atomic():
        company = get_company_for_scope(
            tenant_id=validated_tenant,
            company_id=company_id,
            scope=scope,
            action_label="Updating this partner company",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        assert_expected_updated_at(
            actual=company.updated_at,
            expected=expected_updated_at,
            resource_label="Partner company",
        )

        old_status = company.status
        target_status = status if status is not None else old_status
        reactivating = (
            old_status == CompanyStatus.INACTIVE
            and target_status in BILLABLE_COMPANY_STATUSES
        )
        if reactivating:
            assert_company_quota(
                tenant_id=validated_tenant,
                requested_delta=1,
                lock_for_update=True,
            )

        changes: dict[str, Any] = {}
        name_changed = False
        if name is not None:
            cleaned_name = _normalize_company_name(name)
            if cleaned_name != company.name:
                if cleaned_name.lower() != company.name.lower():
                    _assert_unique_company_name(
                        tenant_id=validated_tenant,
                        cleaned_name=cleaned_name,
                        exclude_company_id=company.id,
                    )
                changes["name"] = {"from": company.name, "to": cleaned_name}
                company.name = cleaned_name
                name_changed = True

        if (
            industry_sector is not None
            and industry_sector.strip() != company.industry_sector
        ):
            changes["industry_sector"] = {
                "from": company.industry_sector,
                "to": industry_sector.strip(),
            }
            company.industry_sector = industry_sector

        if website is not None and website.strip() != company.website:
            changes["website"] = {"from": company.website, "to": website.strip()}
            company.website = website

        if city is not None and city.strip() != company.city:
            changes["city"] = {"from": company.city, "to": city.strip()}
            company.city = city

        if address is not None and address.strip() != company.address:
            changes["address"] = {"from": company.address, "to": address.strip()}
            company.address = address

        if owner_provided:
            resolved_owner = resolve_and_validate_owner_membership(
                tenant_id=validated_tenant,
                requested_owner_id=owner_membership_id,
                owner_provided=True,
                actor_membership=actor,
                scope=scope,
                trusted_internal=trusted_internal,
                is_create=False,
            )
            if resolved_owner != company.owner_membership_id:
                changes["owner_membership_id"] = {
                    "from": (
                        str(company.owner_membership_id)
                        if company.owner_membership_id
                        else None
                    ),
                    "to": str(resolved_owner) if resolved_owner else None,
                }
                company.owner_membership_id = resolved_owner

        status_changed = target_status != old_status
        if status_changed:
            changes["status"] = {"from": old_status, "to": target_status}
            company.status = target_status

        if not changes:
            return company

        run_model_clean(company)
        try:
            with transaction.atomic():
                company.save()
        except IntegrityError as exc:
            if name_changed:
                raise DuplicateResourceError(
                    f"A partner company named '{company.name}' already exists "
                    "in this institution."
                ) from exc
            raise

        non_status_changes = {k: v for k, v in changes.items() if k != "status"}
        if non_status_changes:
            AuditService.log_tenant_event(
                tenant_id=validated_tenant,
                action="industryops.company.updated",
                resource_type="company",
                resource_id=company.id,
                actor_user_id=actor_user_id,
                actor_membership_id=actor.id,
                changes=non_status_changes,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )
        if status_changed:
            AuditService.log_tenant_event(
                tenant_id=validated_tenant,
                action="industryops.company.status_changed",
                resource_type="company",
                resource_id=company.id,
                actor_user_id=actor_user_id,
                actor_membership_id=actor.id,
                changes={
                    "status": changes["status"],
                    "reactivated": reactivating,
                    "billable_quota_applied": reactivating,
                },
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=request_id,
            )
        return company
