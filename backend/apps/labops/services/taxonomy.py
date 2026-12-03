"""Tenant-administrator CRUD services for shared LabOps taxonomy tables."""

from __future__ import annotations

import uuid
from typing import cast

from django.db import IntegrityError, transaction

from apps.audit.services import AuditService
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.labops.concurrency import require_matching_tenant
from apps.labops.exceptions import DuplicateResourceError
from apps.labops.models import Asset, AssetCategory, Laboratory, LaboratoryType
from apps.organizations.models import ScopeLevel
from apps.permissions.evaluator import ScopeResolver


def assert_tenant_admin_scope(
    scope: ScopeResolver | None, *, action_label: str
) -> None:
    """Enforce TENANT institutional scope for shared taxonomy mutations."""
    if scope is not None and scope.scope_level != ScopeLevel.TENANT:
        raise PermissionDeniedDomainError(
            f"{action_label} requires institution-wide (TENANT) administrator scope."
        )


def _normalize_code(raw: str, *, max_len: int, field_label: str) -> str:
    clean = (raw or "").strip().upper()
    if not clean or len(clean) > max_len:
        raise ValidationDomainError(f"{field_label} must be 1-{max_len} characters.")
    return clean


def _normalize_name(raw: str, *, max_len: int, field_label: str) -> str:
    clean = (raw or "").strip()
    if not clean or len(clean) > max_len:
        raise ValidationDomainError(f"{field_label} must be 1-{max_len} characters.")
    return clean


def _assert_no_category_cycle(
    *,
    tenant_id: uuid.UUID,
    category_id: uuid.UUID | None,
    candidate_parent_id: uuid.UUID | None,
) -> None:
    """Prevent self-parenting and cyclic AssetCategory ancestor chains."""
    if candidate_parent_id is None:
        return
    if category_id is not None and candidate_parent_id == category_id:
        raise ValidationDomainError("Asset category cannot be its own parent.")

    visited: set[uuid.UUID] = {category_id} if category_id is not None else set()
    cursor: uuid.UUID | None = candidate_parent_id
    depth = 0
    while cursor is not None:
        if cursor in visited:
            raise ValidationDomainError(
                "Asset category parent assignment would create a hierarchy cycle."
            )
        visited.add(cursor)
        parent = (
            AssetCategory.objects.for_tenant(tenant_id)
            .filter(id=cursor)
            .only("id", "parent_id")
            .first()
        )
        if parent is None:
            if depth == 0:
                raise ResourceNotFoundDomainError(
                    "Parent asset category was not found in this institution."
                )
            break
        cursor = parent.parent_id
        depth += 1
        if depth > 64:
            raise ValidationDomainError(
                "Asset category hierarchy depth limit exceeded."
            )


def create_laboratory_type(
    *,
    tenant_id: uuid.UUID,
    code: str,
    name: str,
    description: str = "",
    is_active: bool = True,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> LaboratoryType:
    """Create a shared laboratory type inside active tenant."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_tenant_admin_scope(scope, action_label="Managing laboratory types")
    clean_code = _normalize_code(code, max_len=32, field_label="Laboratory type code")
    clean_name = _normalize_name(name, max_len=100, field_label="Laboratory type name")

    with transaction.atomic():
        if (
            LaboratoryType.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(code=clean_code)
            .exists()
        ):
            raise DuplicateResourceError(
                f"Laboratory type code '{clean_code}' already exists."
            )
        try:
            lab_type = cast(
                LaboratoryType,
                LaboratoryType.objects.create(
                    tenant_id=validated_tenant,
                    code=clean_code,
                    name=clean_name,
                    description=(description or "").strip(),
                    is_active=bool(is_active),
                ),
            )
        except IntegrityError as exc:
            raise DuplicateResourceError(
                f"Laboratory type code '{clean_code}' already exists."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.laboratory_type_created",
            resource_type="laboratory_type",
            resource_id=lab_type.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "code": lab_type.code,
                "name": lab_type.name,
                "is_active": lab_type.is_active,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return lab_type


def update_laboratory_type(
    *,
    tenant_id: uuid.UUID,
    type_id: uuid.UUID,
    code: str | None = None,
    name: str | None = None,
    description: str | None = None,
    is_active: bool | None = None,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> LaboratoryType:
    """Update a shared laboratory type inside active tenant."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_tenant_admin_scope(scope, action_label="Managing laboratory types")

    with transaction.atomic():
        lab_type = (
            LaboratoryType.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=type_id)
            .first()
        )
        if lab_type is None:
            raise ResourceNotFoundDomainError("Laboratory type was not found.")

        changes: dict[str, object] = {}
        if code is not None:
            clean_code = _normalize_code(
                code, max_len=32, field_label="Laboratory type code"
            )
            if (
                clean_code != lab_type.code
                and LaboratoryType.objects.for_tenant(validated_tenant)
                .filter(code=clean_code)
                .exclude(id=lab_type.id)
                .exists()
            ):
                raise DuplicateResourceError(
                    f"Laboratory type code '{clean_code}' already exists."
                )
            if clean_code != lab_type.code:
                changes["code"] = {"from": lab_type.code, "to": clean_code}
                lab_type.code = clean_code
        if name is not None:
            clean_name = _normalize_name(
                name, max_len=100, field_label="Laboratory type name"
            )
            if clean_name != lab_type.name:
                changes["name"] = {"from": lab_type.name, "to": clean_name}
                lab_type.name = clean_name
        if description is not None:
            clean_desc = description.strip()
            if clean_desc != lab_type.description:
                changes["description"] = clean_desc
                lab_type.description = clean_desc
        if is_active is not None and bool(is_active) != lab_type.is_active:
            changes["is_active"] = {"from": lab_type.is_active, "to": bool(is_active)}
            lab_type.is_active = bool(is_active)

        try:
            lab_type.full_clean()
            lab_type.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "Laboratory type code conflicts with an existing entry."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.laboratory_type_updated",
            resource_type="laboratory_type",
            resource_id=lab_type.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return cast(LaboratoryType, lab_type)


def delete_laboratory_type(
    *,
    tenant_id: uuid.UUID,
    type_id: uuid.UUID,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> None:
    """Delete an unreferenced laboratory type."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_tenant_admin_scope(scope, action_label="Deleting laboratory types")

    with transaction.atomic():
        lab_type = (
            LaboratoryType.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=type_id)
            .first()
        )
        if lab_type is None:
            raise ResourceNotFoundDomainError("Laboratory type was not found.")
        if (
            Laboratory.objects.for_tenant(validated_tenant)
            .filter(laboratory_type_id=lab_type.id)
            .exists()
        ):
            raise DuplicateResourceError(
                "Laboratory type is assigned to existing laboratories and "
                "cannot be deleted."
            )
        code_snapshot = lab_type.code
        lab_type.delete()
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.laboratory_type_deleted",
            resource_type="laboratory_type",
            resource_id=type_id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"code": code_snapshot},
            ip_address=ip_address,
            user_agent=user_agent,
        )


def create_asset_category(
    *,
    tenant_id: uuid.UUID,
    code: str,
    name: str,
    parent_id: uuid.UUID | None = None,
    requires_calibration: bool = False,
    is_active: bool = True,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> AssetCategory:
    """Create a tenant-shared equipment category enforcing parent integrity."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_tenant_admin_scope(scope, action_label="Managing asset categories")
    clean_code = _normalize_code(code, max_len=40, field_label="Asset category code")
    clean_name = _normalize_name(name, max_len=120, field_label="Asset category name")

    with transaction.atomic():
        _assert_no_category_cycle(
            tenant_id=validated_tenant,
            category_id=None,
            candidate_parent_id=parent_id,
        )
        if (
            AssetCategory.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(code=clean_code)
            .exists()
        ):
            raise DuplicateResourceError(
                f"Asset category code '{clean_code}' already exists."
            )
        try:
            category = cast(
                AssetCategory,
                AssetCategory.objects.create(
                    tenant_id=validated_tenant,
                    parent_id=parent_id,
                    code=clean_code,
                    name=clean_name,
                    requires_calibration=bool(requires_calibration),
                    is_active=bool(is_active),
                ),
            )
        except IntegrityError as exc:
            raise DuplicateResourceError(
                f"Asset category code '{clean_code}' already exists."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.asset_category_created",
            resource_type="asset_category",
            resource_id=category.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "code": category.code,
                "name": category.name,
                "parent_id": str(category.parent_id) if category.parent_id else None,
                "requires_calibration": category.requires_calibration,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return category


def update_asset_category(
    *,
    tenant_id: uuid.UUID,
    category_id: uuid.UUID,
    parent_id: uuid.UUID | None = None,
    clear_parent: bool = False,
    code: str | None = None,
    name: str | None = None,
    requires_calibration: bool | None = None,
    is_active: bool | None = None,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> AssetCategory:
    """Update a shared equipment category with ancestor cycle protection."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_tenant_admin_scope(scope, action_label="Managing asset categories")

    with transaction.atomic():
        category = (
            AssetCategory.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=category_id)
            .first()
        )
        if category is None:
            raise ResourceNotFoundDomainError("Asset category was not found.")

        changes: dict[str, object] = {}
        if clear_parent:
            if category.parent_id is not None:
                changes["parent_id"] = {"from": str(category.parent_id), "to": None}
                category.parent_id = None
        elif parent_id is not None and parent_id != category.parent_id:
            _assert_no_category_cycle(
                tenant_id=validated_tenant,
                category_id=category.id,
                candidate_parent_id=parent_id,
            )
            changes["parent_id"] = {
                "from": str(category.parent_id) if category.parent_id else None,
                "to": str(parent_id),
            }
            category.parent_id = parent_id

        if code is not None:
            clean_code = _normalize_code(
                code, max_len=40, field_label="Asset category code"
            )
            if (
                clean_code != category.code
                and AssetCategory.objects.for_tenant(validated_tenant)
                .filter(code=clean_code)
                .exclude(id=category.id)
                .exists()
            ):
                raise DuplicateResourceError(
                    f"Asset category code '{clean_code}' already exists."
                )
            if clean_code != category.code:
                changes["code"] = {"from": category.code, "to": clean_code}
                category.code = clean_code

        if name is not None:
            clean_name = _normalize_name(
                name, max_len=120, field_label="Asset category name"
            )
            if clean_name != category.name:
                changes["name"] = {"from": category.name, "to": clean_name}
                category.name = clean_name

        if (
            requires_calibration is not None
            and bool(requires_calibration) != category.requires_calibration
        ):
            changes["requires_calibration"] = bool(requires_calibration)
            category.requires_calibration = bool(requires_calibration)

        if is_active is not None and bool(is_active) != category.is_active:
            changes["is_active"] = bool(is_active)
            category.is_active = bool(is_active)

        try:
            category.full_clean()
            category.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "Asset category code conflicts with an existing entry."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.asset_category_updated",
            resource_type="asset_category",
            resource_id=category.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return cast(AssetCategory, category)


def delete_asset_category(
    *,
    tenant_id: uuid.UUID,
    category_id: uuid.UUID,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> None:
    """Delete an unreferenced asset category."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_tenant_admin_scope(scope, action_label="Deleting asset categories")

    with transaction.atomic():
        category = (
            AssetCategory.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=category_id)
            .first()
        )
        if category is None:
            raise ResourceNotFoundDomainError("Asset category was not found.")
        if (
            AssetCategory.objects.for_tenant(validated_tenant)
            .filter(parent_id=category.id)
            .exists()
        ):
            raise DuplicateResourceError(
                "Asset category has child categories and cannot be deleted."
            )
        if (
            Asset.objects.for_tenant(validated_tenant)
            .filter(category_id=category.id)
            .exists()
        ):
            raise DuplicateResourceError(
                "Asset category is referenced by assets and cannot be deleted."
            )
        code_snapshot = category.code
        category.delete()
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.asset_category_deleted",
            resource_type="asset_category",
            resource_id=category_id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"code": code_snapshot},
            ip_address=ip_address,
            user_agent=user_agent,
        )
