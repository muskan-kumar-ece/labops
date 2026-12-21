"""Asset custodian assignments & single-step atomic transfer services."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import cast

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit.services import AuditService
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.labops.concurrency import assert_expected_updated_at, require_matching_tenant
from apps.labops.enums import RETIRED_ASSET_STATUSES, LaboratoryStatus
from apps.labops.events import BookingImpactSummary, flag_impacted_bookings_and_notify
from apps.labops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.labops.locks import lock_asset_hierarchy
from apps.labops.models import Asset, AssetAssignment, AssetTransfer, Laboratory
from apps.organizations.models import Membership, MembershipStatus, ScopeLevel
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver


@dataclass(frozen=True, slots=True)
class AssetTransferResult:
    """Result wrapping transferred asset, immutable ledger row & booking impact."""

    asset: Asset
    transfer: AssetTransfer
    closed_assignment_id: uuid.UUID | None
    booking_impact: BookingImpactSummary


def assign_asset_custodian(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    assignee_membership_id: uuid.UUID,
    notes: str = "",
    expected_updated_at: datetime,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> tuple[Asset, AssetAssignment]:
    """Assign an active staff custodian enforcing uq_asset_active_custodian."""
    validated_tenant = require_matching_tenant(tenant_id)
    with transaction.atomic():
        _, asset, _ = lock_asset_hierarchy(
            tenant_id=validated_tenant,
            asset_id=asset_id,
            not_found_message="Asset was not found.",
            asset_manager=Asset.objects,
            laboratory_manager=Laboratory.objects,
        )
        if scope is not None and not scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                "Assigning this asset lies outside your institutional scope."
            )
        assert_expected_updated_at(
            current_updated_at=asset.updated_at,
            expected_updated_at=expected_updated_at,
            resource_type="asset",
            resource_id=asset.id,
        )
        if asset.operational_status in RETIRED_ASSET_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot assign custodian in status '{asset.operational_status}'."
            )

        assignee = (
            Membership.objects.filter(
                tenant_id=validated_tenant,
                id=assignee_membership_id,
                status=MembershipStatus.ACTIVE,
            )
            .only("id", "primary_campus_id", "primary_department_id")
            .first()
        )
        if assignee is None:
            raise ValidationDomainError(
                "Custodian must be an active member of this institution."
            )
        if (
            scope is not None
            and scope.scope_level != ScopeLevel.TENANT
            and not scope.allows_location(
                campus_id=assignee.primary_campus_id,
                department_id=assignee.primary_department_id,
            )
        ):
            raise PermissionDeniedDomainError(
                "Selected custodian membership lies outside your institutional scope."
            )

        if (
            AssetAssignment.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(asset_id=asset.id, unassigned_at__isnull=True)
            .exists()
        ):
            raise DuplicateResourceError(
                "Asset already has an active custodian. Unassign before reassigning."
            )

        try:
            assignment = cast(
                AssetAssignment,
                AssetAssignment.objects.create(
                    tenant_id=validated_tenant,
                    asset_id=asset.id,
                    assignee_membership_id=assignee.id,
                    assigned_by_membership_id=actor_membership_id,
                    notes=(notes or "").strip(),
                ),
            )
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "Asset already has an active custodian assignment."
            ) from exc

        asset.save(update_fields=["updated_at"])
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.asset_assigned",
            resource_type="asset",
            resource_id=asset.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "assignment_id": str(assignment.id),
                "assignee_membership_id": str(assignee.id),
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.asset.assigned",
            aggregate_type="asset",
            aggregate_id=asset.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "asset_id": str(asset.id),
                "asset_code": asset.asset_code,
                "name": asset.name,
                "target_membership_id": str(assignee.id),
            },
            idempotency_key=f"labops-asset-assigned:{assignment.id}",
        )
        return asset, assignment


def unassign_asset_custodian(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    notes: str = "",
    expected_updated_at: datetime,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> tuple[Asset, AssetAssignment]:
    """Close the active custodian assignment on an asset."""
    validated_tenant = require_matching_tenant(tenant_id)
    with transaction.atomic():
        _, asset, _ = lock_asset_hierarchy(
            tenant_id=validated_tenant,
            asset_id=asset_id,
            not_found_message="Asset was not found.",
            asset_manager=Asset.objects,
            laboratory_manager=Laboratory.objects,
        )
        if scope is not None and not scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                "Unassigning this asset lies outside your institutional scope."
            )
        assert_expected_updated_at(
            current_updated_at=asset.updated_at,
            expected_updated_at=expected_updated_at,
            resource_type="asset",
            resource_id=asset.id,
        )

        assignment = (
            AssetAssignment.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(asset_id=asset.id, unassigned_at__isnull=True)
            .first()
        )
        if assignment is None:
            raise InvalidStateTransitionError(
                "Asset does not have an active custodian assignment to close."
            )

        assignment.unassigned_at = timezone.now()
        clean_notes = (notes or "").strip()
        if clean_notes:
            assignment.notes = (
                f"{assignment.notes}\nUnassigned: {clean_notes}".strip()
                if assignment.notes
                else f"Unassigned: {clean_notes}"
            )
        assignment.full_clean()
        assignment.save(update_fields=["unassigned_at", "notes"])
        asset.save(update_fields=["updated_at"])

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.asset_unassigned",
            resource_type="asset",
            resource_id=asset.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "assignment_id": str(assignment.id),
                "assignee_membership_id": str(assignment.assignee_membership_id),
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.asset.unassigned",
            aggregate_type="asset",
            aggregate_id=asset.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "asset_id": str(asset.id),
                "asset_code": asset.asset_code,
                "name": asset.name,
                "target_membership_id": str(assignment.assignee_membership_id),
            },
            idempotency_key=f"labops-asset-unassigned:{assignment.id}",
        )
        return asset, assignment


def transfer_asset(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    to_laboratory_id: uuid.UUID,
    reason: str,
    expected_updated_at: datetime,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
) -> AssetTransferResult:
    """Atomically transfer asset, close active custodian & flag affected bookings."""
    validated_tenant = require_matching_tenant(tenant_id)
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ValidationDomainError("A transfer reason is required.")

    with transaction.atomic():
        _, asset, locked_labs = lock_asset_hierarchy(
            tenant_id=validated_tenant,
            asset_id=asset_id,
            extra_laboratory_ids=(to_laboratory_id,),
            not_found_message="Asset was not found.",
            asset_manager=Asset.objects,
            laboratory_manager=Laboratory.objects,
        )
        if scope is not None and not scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                "Transferring this asset lies outside your source scope."
            )
        assert_expected_updated_at(
            current_updated_at=asset.updated_at,
            expected_updated_at=expected_updated_at,
            resource_type="asset",
            resource_id=asset.id,
        )
        if asset.operational_status in RETIRED_ASSET_STATUSES:
            raise InvalidStateTransitionError(
                f"Assets in status '{asset.operational_status}' cannot be transferred."
            )
        if to_laboratory_id == asset.laboratory_id:
            raise ValidationDomainError(
                "Destination laboratory must differ from the current laboratory."
            )

        to_lab = locked_labs.get(to_laboratory_id)
        if to_lab is None:
            raise ResourceNotFoundDomainError("Destination laboratory was not found.")
        if to_lab.status == LaboratoryStatus.INACTIVE:
            raise ValidationDomainError(
                "Cannot transfer an asset into an INACTIVE laboratory."
            )
        if scope is not None and not scope.allows_location(
            campus_id=to_lab.campus_id,
            department_id=to_lab.department_id,
        ):
            raise PermissionDeniedDomainError(
                "Destination laboratory lies outside your institutional scope."
            )

        now = timezone.now()
        closed_assignment_id: uuid.UUID | None = None
        active_assignment = (
            AssetAssignment.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(asset_id=asset.id, unassigned_at__isnull=True)
            .order_by("id")
            .first()
        )
        if active_assignment is not None:
            active_assignment.unassigned_at = now
            note_line = f"Auto-closed upon transfer to {to_lab.code}: {clean_reason}"
            active_assignment.notes = (
                f"{active_assignment.notes}\n{note_line}".strip()
                if active_assignment.notes
                else note_line
            )
            active_assignment.full_clean()
            active_assignment.save(update_fields=["unassigned_at", "notes"])
            closed_assignment_id = active_assignment.id

        from_lab_id = asset.laboratory_id
        asset.laboratory_id = to_lab.id
        asset.campus_id = to_lab.campus_id
        asset.department_id = to_lab.department_id
        asset.full_clean()
        asset.save(
            update_fields=["laboratory_id", "campus_id", "department_id", "updated_at"]
        )

        transfer = cast(
            AssetTransfer,
            AssetTransfer.objects.create(
                tenant_id=validated_tenant,
                asset_id=asset.id,
                from_laboratory_id=from_lab_id,
                to_laboratory_id=to_lab.id,
                transferred_by_membership_id=actor_membership_id,
                reason=clean_reason,
                transferred_at=now,
            ),
        )

        booking_impact = flag_impacted_bookings_and_notify(
            tenant_id=validated_tenant,
            resource_type="asset",
            resource_id=asset.id,
            resource_code=asset.asset_code,
            resource_name=asset.name,
            impact_reason="TRANSFERRED",
            detail_reason=(
                f"Transferred to {to_lab.code} ({to_lab.name}): {clean_reason}"
            ),
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            asset_ids=[asset.id],
        )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.asset_transferred",
            resource_type="asset",
            resource_id=asset.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "transfer_id": str(transfer.id),
                "from_laboratory_id": str(from_lab_id),
                "to_laboratory_id": str(to_lab.id),
                "closed_assignment_id": (
                    str(closed_assignment_id) if closed_assignment_id else None
                ),
                "impacted_bookings_count": booking_impact.impacted_count,
                "reason": clean_reason,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        OutboxService.publish(
            event_type="labops.asset.transferred",
            aggregate_type="asset",
            aggregate_id=asset.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            data={
                "asset_id": str(asset.id),
                "asset_code": asset.asset_code,
                "name": asset.name,
                "transfer_id": str(transfer.id),
                "from_laboratory_id": str(from_lab_id),
                "to_laboratory_id": str(to_lab.id),
                "to_laboratory_code": to_lab.code,
                "impacted_bookings_count": booking_impact.impacted_count,
                "reason": clean_reason,
            },
            idempotency_key=f"labops-asset-transfer:{transfer.id}",
        )
        return AssetTransferResult(
            asset=asset,
            transfer=transfer,
            closed_assignment_id=closed_assignment_id,
            booking_impact=booking_impact,
        )
