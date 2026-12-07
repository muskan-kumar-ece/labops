"""Scoped M4.7 LabOps operational dashboard aggregations (AC-LAB-10, GOV-013/037)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, cast

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db.models import (
    Count,
    DecimalField,
    DurationField,
    ExpressionWrapper,
    F,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Sum,
    Value,
)
from django.db.models.functions import Coalesce, Greatest, Least
from django.utils import timezone

from apps.core.exceptions import ValidationDomainError
from apps.labops.concurrency import require_matching_tenant
from apps.labops.enums import (
    BLOCKING_BOOKING_STATUSES,
    AssetOperationalStatus,
    BookingResourceType,
    BookingStatus,
    MaintenanceTicketStatus,
)
from apps.labops.models import (
    Asset,
    Booking,
    CalibrationRecord,
    Consumable,
    InventoryBalance,
    Laboratory,
    MaintenanceAssignment,
    MaintenanceRecord,
    MaintenanceTicket,
)
from apps.labops.selectors import (
    _scoped_assets_queryset,
    _scoped_bookings_queryset,
    _scoped_inventory_locations_queryset,
)
from apps.organizations.models import ScopeLevel
from apps.permissions.evaluator import ScopeResolver

NON_RETIRED_ASSET_STATUSES: tuple[str, ...] = (
    AssetOperationalStatus.ACTIVE,
    AssetOperationalStatus.UNDER_MAINTENANCE,
    AssetOperationalStatus.INACTIVE,
)

OPEN_MAINTENANCE_STATUSES: tuple[str, ...] = (
    MaintenanceTicketStatus.OPEN,
    MaintenanceTicketStatus.IN_REVIEW,
    MaintenanceTicketStatus.ASSIGNED,
    MaintenanceTicketStatus.IN_PROGRESS,
    MaintenanceTicketStatus.WAITING_PARTS,
)

UTILIZATION_BOOKING_STATUSES: tuple[str, ...] = (
    BookingStatus.APPROVED,
    BookingStatus.CHECKED_IN,
    BookingStatus.COMPLETED,
)

DEFAULT_DASHBOARD_WINDOW_DAYS = 30
UPCOMING_CALIBRATION_DAYS = 30
MAX_DASHBOARD_WINDOW_DAYS = 3650
_QUANTUM_2DP = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class LabOpsDashboardFilters:
    """Normalized filter & centralized policy parameters for M4.7 metrics."""

    campus_id: uuid.UUID | None
    department_id: uuid.UUID | None
    date_from: date
    date_to: date
    include_retired: bool
    scope_level: str
    bookable_hours_per_day: int
    days_in_period: int


@dataclass(frozen=True, slots=True)
class LabOpsDashboardMetrics:
    """Exact 11 operational summary metrics defined in LABOPS_SPECIFICATION §3.8."""

    total_assets: int
    active_assets: int
    assets_under_maintenance: int
    open_maintenance_requests: int
    overdue_calibration_count: int
    upcoming_calibration_30d_count: int
    low_stock_inventory_count: int
    active_bookings_count: int
    upcoming_bookings_today_count: int
    pending_booking_approvals_count: int
    asset_utilization_percent: Decimal
    bookable_asset_count: int
    booked_asset_hours: Decimal
    bookable_hours_in_period: int
    maintenance_expenditure_paise: int


@dataclass(frozen=True, slots=True)
class LabOpsDashboardSummary:
    """Combined Phase-4 basic operational dashboard payload (GOV-037)."""

    as_of_date: date
    filters: LabOpsDashboardFilters
    metrics: LabOpsDashboardMetrics


def resolve_bookable_hours_per_day() -> int:
    """Read centralized GOV-013 daily open-hours setting without client override."""
    raw = getattr(settings, "LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY", 8)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ImproperlyConfigured(
            "LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY must be an integer."
        )
    if not 1 <= raw <= 24:
        raise ImproperlyConfigured(
            "LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY must be between 1 and 24."
        )
    return raw


def resolve_dashboard_window(
    *,
    date_from: date | None,
    date_to: date | None,
    today: date,
) -> tuple[date, date, datetime, datetime, int]:
    """Validate and resolve inclusive calendar dates and half-open UTC bounds."""
    resolved_to = date_to if date_to is not None else today
    resolved_from = (
        date_from
        if date_from is not None
        else resolved_to - timedelta(days=DEFAULT_DASHBOARD_WINDOW_DAYS - 1)
    )
    if resolved_from > resolved_to:
        raise ValidationDomainError("date_from cannot be later than date_to.")
    span_days = (resolved_to - resolved_from).days + 1
    if span_days > MAX_DASHBOARD_WINDOW_DAYS:
        raise ValidationDomainError(
            f"Dashboard date range cannot exceed {MAX_DASHBOARD_WINDOW_DAYS} days."
        )
    period_start = datetime.combine(resolved_from, time.min, tzinfo=UTC)
    period_end = datetime.combine(resolved_to + timedelta(days=1), time.min, tzinfo=UTC)
    return resolved_from, resolved_to, period_start, period_end, span_days


def _scoped_filtered_assets(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    campus_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
) -> QuerySet[Asset, Asset]:
    qs = _scoped_assets_queryset(tenant_id=tenant_id, scope=scope)
    if campus_id is not None:
        qs = qs.filter(campus_id=campus_id)
    if department_id is not None:
        qs = qs.filter(department_id=department_id)
    return qs


def _scoped_filtered_tickets(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    scoped_assets: QuerySet[Asset, Asset],
    campus_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
) -> QuerySet[MaintenanceTicket, MaintenanceTicket]:
    qs = cast(
        QuerySet[MaintenanceTicket, MaintenanceTicket],
        MaintenanceTicket.objects.for_tenant(tenant_id),
    )
    if scope is not None and scope.scope_level == ScopeLevel.OWNED_ONLY:
        member_id = scope.membership.id
        owned_assets = _scoped_assets_queryset(tenant_id=tenant_id, scope=scope)
        assigned_ids = (
            MaintenanceAssignment.objects.for_tenant(tenant_id)
            .filter(technician_membership_id=member_id, is_current=True)
            .values("ticket_id")
        )
        qs = qs.filter(
            Q(asset_id__in=owned_assets.values("id"))
            | Q(reported_by_membership_id=member_id)
            | Q(id__in=assigned_ids)
        )
        if campus_id is not None or department_id is not None:
            loc_assets = Asset.objects.for_tenant(tenant_id)
            if campus_id is not None:
                loc_assets = loc_assets.filter(campus_id=campus_id)
            if department_id is not None:
                loc_assets = loc_assets.filter(department_id=department_id)
            qs = qs.filter(asset_id__in=loc_assets.values("id"))
        return qs

    return qs.filter(asset_id__in=scoped_assets.values("id"))


def _compute_low_stock_inventory_count(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    campus_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
) -> int:
    scoped_locs = _scoped_inventory_locations_queryset(
        tenant_id=tenant_id, scope=scope
    ).filter(is_active=True)
    if campus_id is not None:
        scoped_locs = scoped_locs.filter(campus_id=campus_id)
    if department_id is not None:
        scoped_locs = scoped_locs.filter(department_id=department_id)

    is_unfiltered_tenant = (
        (scope is None or scope.scope_level == ScopeLevel.TENANT)
        and campus_id is None
        and department_id is None
    )
    active_loc_ids = list(scoped_locs.values_list("id", flat=True))
    if not active_loc_ids and not is_unfiltered_tenant:
        return 0

    zero = Decimal("0.000")
    consumables = Consumable.objects.for_tenant(tenant_id).filter(is_active=True)
    if not is_unfiltered_tenant:
        loc_consumable_ids = (
            InventoryBalance.objects.for_tenant(tenant_id)
            .filter(location_id__in=active_loc_ids)
            .values("consumable_id")
        )
        consumables = consumables.filter(id__in=loc_consumable_ids)

    decimal_field: DecimalField[Any, Any] = DecimalField(
        max_digits=14, decimal_places=3
    )
    if active_loc_ids:
        bal_subq = (
            InventoryBalance.objects.for_tenant(tenant_id)
            .filter(consumable_id=OuterRef("id"), location_id__in=active_loc_ids)
            .values("consumable_id")
            .annotate(total=Sum("current_quantity"))
            .values("total")[:1]
        )
        stock_expr = Coalesce(
            Subquery(bal_subq, output_field=decimal_field),
            zero,
            output_field=decimal_field,
        )
    else:
        stock_expr = Coalesce(zero, zero, output_field=decimal_field)

    return int(
        consumables.annotate(_active_stock=stock_expr)
        .filter(_active_stock__lte=F("minimum_threshold"))
        .values("id")
        .distinct()
        .count()
    )


def _compute_booking_counts(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    campus_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
    now_dt: datetime,
    today_end: datetime,
) -> tuple[int, int, int]:
    scoped_bookings = _scoped_bookings_queryset(tenant_id=tenant_id, scope=scope)
    if campus_id is not None or department_id is not None:
        loc_labs = Laboratory.objects.for_tenant(tenant_id)
        loc_assets = Asset.objects.for_tenant(tenant_id)
        if campus_id is not None:
            loc_labs = loc_labs.filter(campus_id=campus_id)
            loc_assets = loc_assets.filter(campus_id=campus_id)
        if department_id is not None:
            loc_labs = loc_labs.filter(department_id=department_id)
            loc_assets = loc_assets.filter(department_id=department_id)
        scoped_bookings = scoped_bookings.filter(
            Q(
                resource_type=BookingResourceType.LABORATORY,
                laboratory_id__in=loc_labs.values("id"),
            )
            | Q(
                resource_type=BookingResourceType.ASSET,
                asset_id__in=loc_assets.values("id"),
            )
        )

    agg: dict[str, Any] = scoped_bookings.aggregate(
        active_bookings_count=Count(
            "id",
            filter=Q(
                status__in=BLOCKING_BOOKING_STATUSES,
                starts_at__lte=now_dt,
                ends_at__gte=now_dt,
            ),
        ),
        upcoming_bookings_today_count=Count(
            "id",
            filter=Q(
                status__in=BLOCKING_BOOKING_STATUSES,
                starts_at__gt=now_dt,
                starts_at__lt=today_end,
            ),
        ),
        pending_booking_approvals_count=Count(
            "id",
            filter=Q(status=BookingStatus.PENDING, ends_at__gt=now_dt),
        ),
    )
    return (
        int(agg.get("active_bookings_count") or 0),
        int(agg.get("upcoming_bookings_today_count") or 0),
        int(agg.get("pending_booking_approvals_count") or 0),
    )


def _compute_asset_utilization(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    scoped_assets: QuerySet[Asset, Asset],
    bookable_asset_count: int,
    bookable_hours_in_period: int,
    period_start: datetime,
    period_end: datetime,
) -> tuple[Decimal, Decimal]:
    denominator_seconds = Decimal(
        bookable_hours_in_period * bookable_asset_count * 3600
    )
    if denominator_seconds <= 0:
        return Decimal("0.00"), Decimal("0.00")

    bookable_asset_ids = scoped_assets.filter(
        is_bookable=True,
        operational_status__in=NON_RETIRED_ASSET_STATUSES,
    ).values("id")
    util_bookings = Booking.objects.for_tenant(tenant_id).filter(
        resource_type=BookingResourceType.ASSET,
        asset_id__in=bookable_asset_ids,
        status__in=UTILIZATION_BOOKING_STATUSES,
        starts_at__lt=period_end,
        ends_at__gt=period_start,
    )
    if scope is not None and scope.scope_level == ScopeLevel.OWNED_ONLY:
        util_bookings = util_bookings.filter(
            requested_by_membership_id=scope.membership.id
        )

    clipped_expr = ExpressionWrapper(
        Least(F("ends_at"), Value(period_end))
        - Greatest(F("starts_at"), Value(period_start)),
        output_field=DurationField(),
    )
    util_row: dict[str, Any] = util_bookings.aggregate(total_duration=Sum(clipped_expr))
    total_duration = util_row.get("total_duration")
    if isinstance(total_duration, timedelta):
        booked_seconds = Decimal(str(total_duration.total_seconds()))
    elif total_duration is not None:
        booked_seconds = Decimal(str(total_duration))
    else:
        booked_seconds = Decimal("0")

    if booked_seconds <= 0:
        return Decimal("0.00"), Decimal("0.00")

    booked_hours = (booked_seconds / Decimal("3600")).quantize(
        _QUANTUM_2DP, rounding=ROUND_HALF_UP
    )
    utilization_pct = (
        (booked_seconds / denominator_seconds) * Decimal("100")
    ).quantize(_QUANTUM_2DP, rounding=ROUND_HALF_UP)
    return utilization_pct, booked_hours


def get_labops_dashboard_summary(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    include_retired: bool = False,
    now: datetime | None = None,
) -> LabOpsDashboardSummary:
    """Compute the 11 scoped Phase-4 LabOps operational KPIs (LABOPS §3.8)."""
    validated_tenant = require_matching_tenant(tenant_id)
    now_dt = now if now is not None else timezone.now()
    today = now_dt.date()
    today_end = datetime.combine(today + timedelta(days=1), time.min, tzinfo=UTC)

    bookable_hours_per_day = resolve_bookable_hours_per_day()
    resolved_from, resolved_to, period_start, period_end, span_days = (
        resolve_dashboard_window(
            date_from=date_from,
            date_to=date_to,
            today=today,
        )
    )
    bookable_hours_in_period = span_days * bookable_hours_per_day

    scoped_assets = _scoped_filtered_assets(
        tenant_id=validated_tenant,
        scope=scope,
        campus_id=campus_id,
        department_id=department_id,
    )

    asset_agg: dict[str, Any] = scoped_assets.aggregate(
        total_non_retired=Count(
            "id", filter=Q(operational_status__in=NON_RETIRED_ASSET_STATUSES)
        ),
        total_all=Count("id"),
        active_assets=Count(
            "id", filter=Q(operational_status=AssetOperationalStatus.ACTIVE)
        ),
        assets_under_maintenance=Count(
            "id", filter=Q(operational_status=AssetOperationalStatus.UNDER_MAINTENANCE)
        ),
        bookable_non_retired=Count(
            "id",
            filter=Q(
                is_bookable=True, operational_status__in=NON_RETIRED_ASSET_STATUSES
            ),
        ),
    )
    total_assets = int(
        (
            asset_agg.get("total_all")
            if include_retired
            else asset_agg.get("total_non_retired")
        )
        or 0
    )
    active_assets = int(asset_agg.get("active_assets") or 0)
    assets_under_maintenance = int(asset_agg.get("assets_under_maintenance") or 0)
    bookable_asset_count = int(asset_agg.get("bookable_non_retired") or 0)

    scoped_tickets = _scoped_filtered_tickets(
        tenant_id=validated_tenant,
        scope=scope,
        scoped_assets=scoped_assets,
        campus_id=campus_id,
        department_id=department_id,
    )
    open_maintenance_requests = int(
        scoped_tickets.filter(status__in=OPEN_MAINTENANCE_STATUSES).count()
    )

    due_horizon = today + timedelta(days=UPCOMING_CALIBRATION_DAYS)
    non_retired_asset_ids = scoped_assets.filter(
        operational_status__in=NON_RETIRED_ASSET_STATUSES
    ).values("id")
    calib_agg: dict[str, Any] = (
        CalibrationRecord.objects.for_tenant(validated_tenant)
        .filter(
            is_latest=True,
            next_due_date__isnull=False,
            asset_id__in=non_retired_asset_ids,
        )
        .aggregate(
            overdue_calibration_count=Count("id", filter=Q(next_due_date__lt=today)),
            upcoming_calibration_30d_count=Count(
                "id",
                filter=Q(next_due_date__gte=today, next_due_date__lte=due_horizon),
            ),
        )
    )
    overdue_calibration_count = int(calib_agg.get("overdue_calibration_count") or 0)
    upcoming_calibration_30d_count = int(
        calib_agg.get("upcoming_calibration_30d_count") or 0
    )

    low_stock_inventory_count = _compute_low_stock_inventory_count(
        tenant_id=validated_tenant,
        scope=scope,
        campus_id=campus_id,
        department_id=department_id,
    )

    (
        active_bookings_count,
        upcoming_bookings_today_count,
        pending_booking_approvals_count,
    ) = _compute_booking_counts(
        tenant_id=validated_tenant,
        scope=scope,
        campus_id=campus_id,
        department_id=department_id,
        now_dt=now_dt,
        today_end=today_end,
    )

    asset_utilization_percent, booked_asset_hours = _compute_asset_utilization(
        tenant_id=validated_tenant,
        scope=scope,
        scoped_assets=scoped_assets,
        bookable_asset_count=bookable_asset_count,
        bookable_hours_in_period=bookable_hours_in_period,
        period_start=period_start,
        period_end=period_end,
    )

    spend_row: dict[str, Any] = (
        MaintenanceRecord.objects.for_tenant(validated_tenant)
        .filter(
            ticket_id__in=scoped_tickets.values("id"),
            performed_at__gte=period_start,
            performed_at__lt=period_end,
        )
        .aggregate(total=Coalesce(Sum("repair_cost_paise"), 0))
    )
    maintenance_expenditure_paise = int(spend_row.get("total") or 0)

    scope_label = scope.scope_level if scope is not None else ScopeLevel.TENANT
    return LabOpsDashboardSummary(
        as_of_date=today,
        filters=LabOpsDashboardFilters(
            campus_id=campus_id,
            department_id=department_id,
            date_from=resolved_from,
            date_to=resolved_to,
            include_retired=include_retired,
            scope_level=scope_label,
            bookable_hours_per_day=bookable_hours_per_day,
            days_in_period=span_days,
        ),
        metrics=LabOpsDashboardMetrics(
            total_assets=total_assets,
            active_assets=active_assets,
            assets_under_maintenance=assets_under_maintenance,
            open_maintenance_requests=open_maintenance_requests,
            overdue_calibration_count=overdue_calibration_count,
            upcoming_calibration_30d_count=upcoming_calibration_30d_count,
            low_stock_inventory_count=low_stock_inventory_count,
            active_bookings_count=active_bookings_count,
            upcoming_bookings_today_count=upcoming_bookings_today_count,
            pending_booking_approvals_count=pending_booking_approvals_count,
            asset_utilization_percent=asset_utilization_percent,
            bookable_asset_count=bookable_asset_count,
            booked_asset_hours=booked_asset_hours,
            bookable_hours_in_period=bookable_hours_in_period,
            maintenance_expenditure_paise=maintenance_expenditure_paise,
        ),
    )
