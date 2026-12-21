"""Calibration provider, immutable record & daily Beat alert sweep services."""

from __future__ import annotations

import threading
import uuid
from datetime import date, datetime
from typing import cast

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, connections, transaction
from django.utils import timezone

from apps.audit.services import AuditService
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import active_tenant_id, tenant_context
from apps.labops.concurrency import require_matching_tenant
from apps.labops.enums import (
    RETIRED_ASSET_STATUSES,
    AssetOperationalStatus,
    CalibrationResult,
)
from apps.labops.events import (
    MAINTENANCE_IMPACTED_BOOKING_STATUSES,
    flag_impacted_bookings_and_notify,
)
from apps.labops.exceptions import DuplicateResourceError, InvalidStateTransitionError
from apps.labops.locks import lock_asset_hierarchy
from apps.labops.models import (
    Asset,
    AssetStatusHistory,
    CalibrationProvider,
    CalibrationRecord,
    Laboratory,
)
from apps.labops.services.documents import validate_labops_file_for_linking
from apps.labops.services.maintenance import resolve_scoped_lab_recipients
from apps.organizations.models import ScopeLevel, Tenant, TenantStatus
from apps.outbox.models import OutboxEvent
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver
from config.db_routers import platform_admin_db_context

_ALLOWED_CALIBRATION_MANAGER_SCOPES: frozenset[str] = frozenset(
    {
        ScopeLevel.TENANT,
        ScopeLevel.CAMPUS,
        ScopeLevel.DEPARTMENT,
    }
)

_LOCAL_PROVIDER_NAME_LOCK = threading.Lock()


def _acquire_provider_name_lock(*, tenant_id: uuid.UUID, normalized_name: str) -> None:
    conn = connections["default"]
    if getattr(conn, "vendor", "") == "postgresql":
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0));",
                [f"calib-provider:{tenant_id}:{normalized_name}"],
            )


def _assert_provider_manage_scope(scope: ScopeResolver | None) -> None:
    if (
        scope is not None
        and scope.scope_level not in _ALLOWED_CALIBRATION_MANAGER_SCOPES
    ):
        raise PermissionDeniedDomainError(
            "Managing calibration providers requires department, campus, "
            "or tenant scope."
        )


def _validate_optional_email(raw_email: str) -> str:
    clean = (raw_email or "").strip()
    if not clean:
        return ""
    if len(clean) > 254:
        raise ValidationDomainError("Contact email cannot exceed 254 characters.")
    try:
        validate_email(clean)
    except DjangoValidationError as exc:
        raise ValidationDomainError("Invalid provider contact email address.") from exc
    return clean


def create_calibration_provider(
    *,
    tenant_id: uuid.UUID,
    name: str,
    accreditation_reference: str = "",
    contact_name: str = "",
    contact_email: str = "",
    contact_phone: str = "",
    is_active: bool = True,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> CalibrationProvider:
    """Register an institutional external or internal calibration vendor/lab."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_provider_manage_scope(scope)
    clean_name = (name or "").strip()
    if not clean_name or len(clean_name) > 160:
        raise ValidationDomainError(
            "Calibration provider name must be 1-160 characters."
        )
    clean_email = _validate_optional_email(contact_email)

    with _LOCAL_PROVIDER_NAME_LOCK, transaction.atomic():
        _acquire_provider_name_lock(
            tenant_id=validated_tenant,
            normalized_name=clean_name.casefold(),
        )
        if (
            CalibrationProvider.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(name__iexact=clean_name)
            .exists()
        ):
            raise DuplicateResourceError(
                f"Calibration provider '{clean_name}' already exists."
            )
        try:
            provider = cast(
                CalibrationProvider,
                CalibrationProvider.objects.create(
                    tenant_id=validated_tenant,
                    name=clean_name,
                    accreditation_reference=(accreditation_reference or "").strip()[
                        :100
                    ],
                    contact_name=(contact_name or "").strip()[:120],
                    contact_email=clean_email,
                    contact_phone=(contact_phone or "").strip()[:24],
                    is_active=bool(is_active),
                ),
            )
        except IntegrityError as exc:
            raise DuplicateResourceError(
                f"Calibration provider '{clean_name}' already exists."
            ) from exc
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.calibration_provider_created",
            resource_type="calibration_provider",
            resource_id=provider.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"name": provider.name, "is_active": provider.is_active},
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return provider


def update_calibration_provider(
    *,
    tenant_id: uuid.UUID,
    provider_id: uuid.UUID,
    name: str | None = None,
    accreditation_reference: str | None = None,
    contact_name: str | None = None,
    contact_email: str | None = None,
    contact_phone: str | None = None,
    is_active: bool | None = None,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> CalibrationProvider:
    """Update calibration provider details or toggle active state."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_provider_manage_scope(scope)

    with _LOCAL_PROVIDER_NAME_LOCK, transaction.atomic():
        provider = (
            CalibrationProvider.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=provider_id)
            .first()
        )
        if provider is None:
            raise ResourceNotFoundDomainError("Calibration provider was not found.")

        changes: dict[str, object] = {}
        if name is not None:
            clean_name = name.strip()
            if not clean_name or len(clean_name) > 160:
                raise ValidationDomainError(
                    "Calibration provider name must be 1-160 characters."
                )
            _acquire_provider_name_lock(
                tenant_id=validated_tenant,
                normalized_name=clean_name.casefold(),
            )
            if (
                clean_name.lower() != provider.name.lower()
                and CalibrationProvider.objects.for_tenant(validated_tenant)
                .filter(name__iexact=clean_name)
                .exclude(id=provider.id)
                .exists()
            ):
                raise DuplicateResourceError(
                    f"Calibration provider '{clean_name}' already exists."
                )
            if clean_name != provider.name:
                changes["name"] = {"from": provider.name, "to": clean_name}
                provider.name = clean_name

        if accreditation_reference is not None:
            clean_ref = accreditation_reference.strip()[:100]
            if clean_ref != provider.accreditation_reference:
                changes["accreditation_reference"] = clean_ref
                provider.accreditation_reference = clean_ref

        if contact_name is not None:
            clean_cname = contact_name.strip()[:120]
            if clean_cname != provider.contact_name:
                changes["contact_name"] = clean_cname
                provider.contact_name = clean_cname

        if contact_email is not None:
            clean_cemail = _validate_optional_email(contact_email)
            if clean_cemail != provider.contact_email:
                changes["contact_email"] = clean_cemail
                provider.contact_email = clean_cemail

        if contact_phone is not None:
            clean_cphone = contact_phone.strip()[:24]
            if clean_cphone != provider.contact_phone:
                changes["contact_phone"] = clean_cphone
                provider.contact_phone = clean_cphone

        if is_active is not None and bool(is_active) != provider.is_active:
            changes["is_active"] = {"from": provider.is_active, "to": bool(is_active)}
            provider.is_active = bool(is_active)

        provider.full_clean()
        try:
            provider.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "Calibration provider conflicts with an existing record."
            ) from exc
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.calibration_provider_updated",
            resource_type="calibration_provider",
            resource_id=provider.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return cast(CalibrationProvider, provider)


def delete_calibration_provider(
    *,
    tenant_id: uuid.UUID,
    provider_id: uuid.UUID,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> None:
    """Delete an unreferenced calibration provider (409 if history exists)."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_provider_manage_scope(scope)

    with transaction.atomic():
        provider = (
            CalibrationProvider.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=provider_id)
            .first()
        )
        if provider is None:
            raise ResourceNotFoundDomainError("Calibration provider was not found.")
        if (
            CalibrationRecord.objects.for_tenant(validated_tenant)
            .filter(provider_id=provider.id)
            .exists()
        ):
            raise DuplicateResourceError(
                "Cannot delete a calibration provider referenced by existing "
                "calibration history; deactivate it instead."
            )
        snapshot = {"name": provider.name}
        provider.delete()
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.calibration_provider_deleted",
            resource_type="calibration_provider",
            resource_id=provider_id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=snapshot,
            ip_address=ip_address,
            user_agent=user_agent,
        )


def record_calibration(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    provider_id: uuid.UUID | None = None,
    calibrated_at: date,
    next_due_date: date | None = None,
    result: str = CalibrationResult.PASS,
    certificate_number: str = "",
    certificate_file_id: uuid.UUID | None = None,
    cost_paise: int = 0,
    notes: str = "",
    mark_asset_under_maintenance: bool = False,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> CalibrationRecord:
    """Append an immutable CalibrationRecord and atomically transition is_latest."""
    validated_tenant = require_matching_tenant(tenant_id)
    if actor_membership_id is None:
        raise ValidationDomainError(
            "An active tenant membership is required to record calibration events."
        )
    if result not in CalibrationResult.values:
        raise ValidationDomainError(f"Unsupported calibration result '{result}'.")
    if int(cost_paise) < 0:
        raise ValidationDomainError("Calibration cost (paise) cannot be negative.")
    if next_due_date is not None and next_due_date < calibrated_at:
        raise ValidationDomainError(
            "next_due_date must be on or after calibrated_at.",
            code="INVALID_DATE_RANGE",
            field_errors={
                "next_due_date": [
                    {
                        "code": "INVALID_DATE_RANGE",
                        "message": "next_due_date must be on or after calibrated_at.",
                    }
                ]
            },
        )

    with transaction.atomic():
        _, asset, _ = lock_asset_hierarchy(
            tenant_id=validated_tenant,
            asset_id=asset_id,
            not_found_message="Referenced equipment asset was not found.",
            asset_manager=Asset.objects,
            laboratory_manager=Laboratory.objects,
        )
        if scope is not None and not scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                "Recording calibration for this asset lies outside your "
                "institutional scope."
            )
        if asset.operational_status in RETIRED_ASSET_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot record calibration for '{asset.operational_status}' equipment."
            )

        if provider_id is not None:
            provider = (
                CalibrationProvider.objects.for_tenant(validated_tenant)
                .select_for_update()
                .filter(id=provider_id)
                .only("id", "is_active")
                .first()
            )
            if provider is None:
                raise ResourceNotFoundDomainError(
                    "Referenced calibration provider was not found."
                )
            if not provider.is_active:
                raise ValidationDomainError(
                    "Selected calibration provider is inactive."
                )

        if certificate_file_id is not None:
            validate_labops_file_for_linking(
                tenant_id=validated_tenant,
                file_record_id=certificate_file_id,
                scope=scope,
                actor_membership_id=actor_membership_id,
            )

        # Lock existing latest calibration row(s) while already holding Asset FOR UPDATE
        # so concurrent inserts safely supersede previous history under uq_calib_latest.
        list(
            CalibrationRecord.objects.for_tenant(validated_tenant)
            .filter(asset_id=asset.id, is_latest=True)
            .select_for_update()
            .values_list("id", flat=True)
        )
        CalibrationRecord.objects.for_tenant(validated_tenant).filter(
            asset_id=asset.id,
            is_latest=True,
        ).update(is_latest=False)

        try:
            record = cast(
                CalibrationRecord,
                CalibrationRecord.objects.create(
                    tenant_id=validated_tenant,
                    asset_id=asset.id,
                    provider_id=provider_id,
                    certificate_number=(certificate_number or "").strip()[:100],
                    certificate_file_id=certificate_file_id,
                    calibrated_at=calibrated_at,
                    next_due_date=next_due_date,
                    result=result,
                    cost_paise=int(cost_paise),
                    is_latest=True,
                    recorded_by_membership_id=actor_membership_id,
                    notes=(notes or "").strip(),
                ),
            )
        except IntegrityError as exc:
            if "fk_calib_records_provider" in str(exc):
                raise ResourceNotFoundDomainError(
                    "Referenced calibration provider was not found."
                ) from exc
            raise DuplicateResourceError(
                "Concurrent calibration update conflicted on uq_calib_latest; "
                "please retry."
            ) from exc

        lab = (
            Laboratory.objects.for_tenant(validated_tenant)
            .filter(id=asset.laboratory_id)
            .only("id", "incharge_membership_id")
            .first()
        )
        recipients = resolve_scoped_lab_recipients(
            tenant_id=validated_tenant,
            campus_id=asset.campus_id,
            department_id=asset.department_id,
            permission_codes=("labops.calibration.manage", "labops.maintenance.assign"),
            explicit_membership_ids=((lab.incharge_membership_id,) if lab else ()),
        )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.calibration_recorded",
            resource_type="calibration_record",
            resource_id=record.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "asset_id": str(asset.id),
                "asset_code": asset.asset_code,
                "result": record.result,
                "calibrated_at": record.calibrated_at.isoformat(),
                "next_due_date": (
                    record.next_due_date.isoformat() if record.next_due_date else None
                ),
                "cost_paise": record.cost_paise,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )

        if result == CalibrationResult.FAIL:
            outage_reason = (
                record.notes
                or f"Calibration failure recorded ({record.calibrated_at.isoformat()})."
            )
            if mark_asset_under_maintenance:
                if asset.operational_status != AssetOperationalStatus.UNDER_MAINTENANCE:
                    old_status = asset.operational_status
                    asset.operational_status = AssetOperationalStatus.UNDER_MAINTENANCE
                    asset.full_clean()
                    asset.save(update_fields=["operational_status", "updated_at"])
                    hist = AssetStatusHistory.objects.create(
                        tenant_id=validated_tenant,
                        asset_id=asset.id,
                        from_status=old_status,
                        to_status=AssetOperationalStatus.UNDER_MAINTENANCE,
                        from_condition=asset.condition,
                        to_condition=asset.condition,
                        changed_by_membership_id=actor_membership_id,
                        reason=outage_reason,
                    )
                    booking_impact = flag_impacted_bookings_and_notify(
                        tenant_id=validated_tenant,
                        resource_type="asset",
                        resource_id=asset.id,
                        resource_code=asset.asset_code,
                        resource_name=asset.name,
                        impact_reason="CALIBRATION_FAILED",
                        detail_reason=outage_reason,
                        actor_user_id=actor_user_id,
                        actor_membership_id=actor_membership_id,
                        asset_ids=[asset.id],
                        impacted_statuses=MAINTENANCE_IMPACTED_BOOKING_STATUSES,
                        extra_event_data={"calibration_id": str(record.id)},
                        idempotency_key=f"labops-cal-impact:{record.id}:{hist.id}",
                        skip_already_flagged=True,
                    )
                    AuditService.log_tenant_event(
                        tenant_id=validated_tenant,
                        action="labops.asset_status_changed",
                        resource_type="asset",
                        resource_id=asset.id,
                        actor_user_id=actor_user_id,
                        actor_membership_id=actor_membership_id,
                        changes={
                            "from_status": old_status,
                            "to_status": AssetOperationalStatus.UNDER_MAINTENANCE,
                            "calibration_id": str(record.id),
                            "reason": outage_reason,
                            "impacted_bookings_count": booking_impact.impacted_count,
                        },
                        ip_address=ip_address,
                        user_agent=user_agent,
                    )
                    OutboxService.publish(
                        event_type="labops.asset.status_changed",
                        aggregate_type="asset",
                        aggregate_id=asset.id,
                        tenant_id=validated_tenant,
                        actor_user_id=actor_user_id,
                        actor_membership_id=actor_membership_id,
                        data={
                            "asset_id": str(asset.id),
                            "asset_code": asset.asset_code,
                            "name": asset.name,
                            "from_status": old_status,
                            "to_status": AssetOperationalStatus.UNDER_MAINTENANCE,
                            "calibration_id": str(record.id),
                            "reason": outage_reason,
                            "impacted_bookings_count": booking_impact.impacted_count,
                        },
                        idempotency_key=f"labops-asset-status:{asset.id}:{hist.id}",
                    )
                else:
                    flag_impacted_bookings_and_notify(
                        tenant_id=validated_tenant,
                        resource_type="asset",
                        resource_id=asset.id,
                        resource_code=asset.asset_code,
                        resource_name=asset.name,
                        impact_reason="CALIBRATION_FAILED",
                        detail_reason=outage_reason,
                        actor_user_id=actor_user_id,
                        actor_membership_id=actor_membership_id,
                        asset_ids=[asset.id],
                        impacted_statuses=MAINTENANCE_IMPACTED_BOOKING_STATUSES,
                        extra_event_data={"calibration_id": str(record.id)},
                        idempotency_key=f"labops-cal-impact:{record.id}:outage",
                        skip_already_flagged=True,
                    )

            OutboxService.publish(
                event_type="labops.calibration.failed",
                aggregate_type="calibration_record",
                aggregate_id=record.id,
                tenant_id=validated_tenant,
                actor_user_id=actor_user_id,
                actor_membership_id=actor_membership_id,
                data={
                    "calibration_id": str(record.id),
                    "asset_id": str(asset.id),
                    "asset_code": asset.asset_code,
                    "asset_name": asset.name,
                    "calibrated_at": record.calibrated_at.isoformat(),
                    "recipient_membership_ids": [str(mid) for mid in recipients],
                    "action_url": "/labops/calibration",
                },
                idempotency_key=f"cal_fail:{record.id}",
            )

        return record


def _sweep_tenant_calibration_alerts(
    *,
    tenant_id: uuid.UUID,
    ref_date: date,
    windows: tuple[int, ...],
) -> tuple[int, int, int]:
    """Process one bound tenant_context() returning (due_soon, overdue, skipped)."""
    due_soon_count = 0
    overdue_count = 0
    skipped_count = 0

    eligible_assets = {
        asset.id: asset
        for asset in Asset.objects.for_tenant(tenant_id)
        .exclude(operational_status__in=RETIRED_ASSET_STATUSES)
        .only(
            "id",
            "asset_code",
            "name",
            "laboratory_id",
            "campus_id",
            "department_id",
        )
    }
    if not eligible_assets:
        return 0, 0, 0

    max_window = max(windows) if windows else 0
    latest_records = list(
        CalibrationRecord.objects.for_tenant(tenant_id)
        .filter(
            is_latest=True,
            next_due_date__isnull=False,
            asset_id__in=eligible_assets.keys(),
        )
        .order_by("next_due_date", "id")
    )
    if not latest_records:
        return 0, 0, 0

    lab_ids = {asset.laboratory_id for asset in eligible_assets.values()}
    labs_by_id = {
        lab.id: lab
        for lab in Laboratory.objects.for_tenant(tenant_id)
        .filter(id__in=lab_ids)
        .only("id", "incharge_membership_id")
    }

    for rec in latest_records:
        if rec.next_due_date is None:
            continue
        asset = eligible_assets.get(rec.asset_id)
        if asset is None:
            continue
        days_left = (rec.next_due_date - ref_date).days
        if days_left < 0:
            event_type = "labops.calibration.overdue"
            idempotency_key = f"cal_over:{rec.id}:{rec.next_due_date.isoformat()}"
            perm_codes: tuple[str, ...] = (
                "labops.calibration.manage",
                "labops.maintenance.assign",
            )
            window_days = 0
        elif max_window > 0 and 0 <= days_left <= max_window:
            matching_windows = [w for w in windows if days_left <= w]
            if not matching_windows:
                continue
            window_days = min(matching_windows)
            event_type = "labops.calibration.due_soon"
            idempotency_key = f"cal_due:{rec.id}:{window_days}d"
            perm_codes = ("labops.calibration.manage",)
        else:
            continue

        if (
            OutboxEvent.objects.for_tenant(tenant_id)
            .filter(event_type=event_type, idempotency_key=idempotency_key)
            .exists()
        ):
            skipped_count += 1
            continue

        lab = labs_by_id.get(asset.laboratory_id)
        recipients = resolve_scoped_lab_recipients(
            tenant_id=tenant_id,
            campus_id=asset.campus_id,
            department_id=asset.department_id,
            permission_codes=perm_codes,
            explicit_membership_ids=((lab.incharge_membership_id,) if lab else ()),
        )
        OutboxService.publish(
            event_type=event_type,
            aggregate_type="calibration_record",
            aggregate_id=rec.id,
            tenant_id=tenant_id,
            data={
                "calibration_id": str(rec.id),
                "asset_id": str(asset.id),
                "asset_code": asset.asset_code,
                "asset_name": asset.name,
                "next_due_date": rec.next_due_date.isoformat(),
                "days_left": days_left,
                "window_days": window_days,
                "recipient_membership_ids": [str(mid) for mid in recipients],
                "action_url": "/labops/calibration",
            },
            idempotency_key=idempotency_key,
        )
        if event_type == "labops.calibration.overdue":
            overdue_count += 1
        else:
            due_soon_count += 1

    return due_soon_count, overdue_count, skipped_count


def run_daily_calibration_alert_sweep(
    *,
    now: datetime | None = None,
    as_of_date: date | None = None,
    due_windows: tuple[int, ...] | None = None,
) -> dict[str, int]:
    """Identify due/overdue calibrations and publish idempotent alerts."""
    ref_date = as_of_date or (now or timezone.now()).date()
    raw_windows = (
        due_windows
        if due_windows is not None
        else getattr(settings, "CALIBRATION_DUE_ALERT_WINDOWS", (30, 7))
    )
    windows = tuple(sorted({int(w) for w in raw_windows if int(w) > 0}))

    due_soon_total = 0
    overdue_total = 0
    dedup_skipped = 0
    tenants_scanned = 0

    bound_tenant = active_tenant_id()
    if bound_tenant is not None:
        with transaction.atomic():
            ds, ov, sk = _sweep_tenant_calibration_alerts(
                tenant_id=bound_tenant,
                ref_date=ref_date,
                windows=windows,
            )
        return {
            "tenants_scanned": 1,
            "due_soon_alerts_emitted": ds,
            "overdue_alerts_emitted": ov,
            "deduplicated_skipped": sk,
        }

    with platform_admin_db_context():
        tenant_ids = list(
            Tenant.objects.filter(
                status__in=[TenantStatus.ACTIVE, TenantStatus.PILOT]
            ).values_list("id", flat=True)
        )

    for tid in tenant_ids:
        with tenant_context(tid), transaction.atomic():
            ds, ov, sk = _sweep_tenant_calibration_alerts(
                tenant_id=tid,
                ref_date=ref_date,
                windows=windows,
            )
            tenants_scanned += 1
            due_soon_total += ds
            overdue_total += ov
            dedup_skipped += sk

    return {
        "tenants_scanned": tenants_scanned,
        "due_soon_alerts_emitted": due_soon_total,
        "overdue_alerts_emitted": overdue_total,
        "deduplicated_skipped": dedup_skipped,
    }
