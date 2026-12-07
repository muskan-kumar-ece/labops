"""Offline unit tests for LabOps M4.7 Operational Dashboard (M47-01 & M47-02)."""

from __future__ import annotations

import inspect
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.models import UserStatus
from apps.core.env_validation import validate_environment
from apps.core.exceptions import ValidationDomainError
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.tenancy import _CURRENT_TENANT_ID, TenantContextMissingError
from apps.labops.enums import BookingResourceType, BookingStatus
from apps.labops.services.dashboard import (
    LabOpsDashboardFilters,
    LabOpsDashboardMetrics,
    LabOpsDashboardSummary,
    _compute_asset_utilization,
    get_labops_dashboard_summary,
    resolve_bookable_hours_per_day,
    resolve_dashboard_window,
)
from apps.labops.views import LabOpsDashboardView
from apps.organizations.auth import ACCESS_COOKIE_NAME
from apps.organizations.models import MembershipStatus, ScopeLevel, TenantStatus
from apps.permissions.auth_services import AuthSessionTokens, _create_session_for_user
from apps.permissions.evaluator import EvaluatedRBAC, ScopeResolver

pytestmark = pytest.mark.unit


@contextmanager
def _fake_tenant_ctx(tid: uuid.UUID | str) -> Iterator[uuid.UUID]:
    uid_tid = tid if isinstance(tid, uuid.UUID) else uuid.UUID(str(tid))
    tok = _CURRENT_TENANT_ID.set(uid_tid)
    try:
        yield uid_tid
    finally:
        _CURRENT_TENANT_ID.reset(tok)


def _scope(
    level: str,
    *,
    campus_ids: list[str] | None = None,
    dept_ids: list[str] | None = None,
    member_id: uuid.UUID | None = None,
) -> ScopeResolver:
    member = SimpleNamespace(
        id=member_id or generate_uuid7(),
        scope_level=level,
        primary_campus_id=uuid.UUID(campus_ids[0]) if campus_ids else None,
        primary_department_id=uuid.UUID(dept_ids[0]) if dept_ids else None,
        scoped_campus_ids=list(campus_ids or []),
        scoped_department_ids=list(dept_ids or []),
    )
    return ScopeResolver(member)  # type: ignore[arg-type]


def test_resolve_bookable_hours_per_day_and_env_validation() -> None:
    """GOV-013 daily open-hours remains centrally configured and range-validated."""
    assert resolve_bookable_hours_per_day() == 8

    with override_settings(LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY=10):
        assert resolve_bookable_hours_per_day() == 10
        validate_environment(strict=False)

    for bad_value in (0, -2, 25, True, "8"):
        with (
            override_settings(LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY=bad_value),
            pytest.raises(ImproperlyConfigured),
        ):
            resolve_bookable_hours_per_day()

    with (
        override_settings(LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY=25),
        pytest.raises(
            ImproperlyConfigured, match="LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY"
        ),
    ):
        validate_environment(strict=False)


def test_resolve_dashboard_window_defaults_and_boundaries() -> None:
    """Dashboard window resolves 30-day defaults and rejects invalid date bounds."""
    today = date(2026, 12, 7)

    df, dt, p_start, p_end, days = resolve_dashboard_window(
        date_from=None, date_to=None, today=today
    )
    assert df == date(2026, 11, 8)
    assert dt == date(2026, 12, 7)
    assert p_start == datetime(2026, 11, 8, 0, 0, tzinfo=UTC)
    assert p_end == datetime(2026, 12, 8, 0, 0, tzinfo=UTC)
    assert days == 30

    df2, dt2, p_start2, p_end2, days2 = resolve_dashboard_window(
        date_from=None, date_to=date(2026, 12, 1), today=today
    )
    assert df2 == date(2026, 11, 2)
    assert dt2 == date(2026, 12, 1)
    assert p_start2 == datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
    assert p_end2 == datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
    assert days2 == 30

    with pytest.raises(ValidationDomainError, match="later than"):
        resolve_dashboard_window(
            date_from=date(2026, 12, 8),
            date_to=date(2026, 12, 7),
            today=today,
        )

    with pytest.raises(ValidationDomainError, match="cannot exceed"):
        resolve_dashboard_window(
            date_from=date(2010, 1, 1),
            date_to=date(2026, 12, 7),
            today=today,
        )


def test_dashboard_summary_fails_closed_without_tenant_context() -> None:
    """Missing tenant context fails closed inside require_matching_tenant."""
    tid = generate_uuid7()
    with pytest.raises(TenantContextMissingError):
        get_labops_dashboard_summary(tenant_id=tid)


def test_dashboard_summary_metrics_utilization_and_zero_denominator() -> None:
    """Service computes all 11 §3.8 metrics accurately incl. zero-denominator guard."""
    tid = generate_uuid7()
    now_dt = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    tenant_scope = _scope(ScopeLevel.TENANT)

    with (
        _fake_tenant_ctx(tid),
        override_settings(LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY=8),
        patch("apps.labops.services.dashboard._scoped_assets_queryset") as m_assets,
        patch("apps.labops.services.dashboard.MaintenanceTicket.objects") as m_tickets,
        patch("apps.labops.services.dashboard.CalibrationRecord.objects") as m_calib,
        patch(
            "apps.labops.services.dashboard._scoped_inventory_locations_queryset"
        ) as m_locs,
        patch("apps.labops.services.dashboard.Consumable.objects") as m_cons,
        patch("apps.labops.services.dashboard.InventoryBalance.objects") as m_bal,
        patch("apps.labops.services.dashboard._scoped_bookings_queryset") as m_bookings,
        patch("apps.labops.services.dashboard.Booking.objects") as m_util_bookings,
        patch("apps.labops.services.dashboard.MaintenanceRecord.objects") as m_mrec,
    ):
        asset_qs = MagicMock()
        asset_qs.filter.return_value = asset_qs
        asset_qs.aggregate.return_value = {
            "total_non_retired": 9,
            "total_all": 12,
            "active_assets": 6,
            "assets_under_maintenance": 2,
            "bookable_non_retired": 5,
        }
        m_assets.return_value = asset_qs

        tkt_qs = m_tickets.for_tenant.return_value.filter.return_value
        tkt_qs.filter.return_value.count.return_value = 4

        calib_qs = m_calib.for_tenant.return_value.filter.return_value
        calib_qs.aggregate.return_value = {
            "overdue_calibration_count": 2,
            "upcoming_calibration_30d_count": 3,
        }

        m_locs.return_value.filter.return_value.values_list.return_value = [
            generate_uuid7()
        ]
        m_bal.for_tenant.return_value.filter.return_value = MagicMock()
        cons_chain = m_cons.for_tenant.return_value.filter.return_value
        distinct_q = cons_chain.annotate.return_value.filter.return_value.values
        distinct_q.return_value.distinct.return_value.count.return_value = 7

        m_bookings.return_value.aggregate.return_value = {
            "active_bookings_count": 3,
            "upcoming_bookings_today_count": 2,
            "pending_booking_approvals_count": 5,
        }

        # 2 days (Dec 6-7) * 8h * 5 bookable assets = 80h; 20h booked => 25.00%
        util_filter = m_util_bookings.for_tenant.return_value.filter.return_value
        util_filter.aggregate.return_value = {"total_duration": timedelta(hours=20)}
        m_mrec.for_tenant.return_value.filter.return_value.aggregate.return_value = {
            "total": 485000
        }

        summary = get_labops_dashboard_summary(
            tenant_id=tid,
            scope=tenant_scope,
            date_from=date(2026, 12, 6),
            date_to=date(2026, 12, 7),
            include_retired=False,
            now=now_dt,
        )

        assert isinstance(summary, LabOpsDashboardSummary)
        assert summary.as_of_date == date(2026, 12, 7)
        assert summary.filters.bookable_hours_per_day == 8
        assert summary.filters.days_in_period == 2
        assert summary.filters.scope_level == ScopeLevel.TENANT
        assert summary.metrics.total_assets == 9
        assert summary.metrics.active_assets == 6
        assert summary.metrics.assets_under_maintenance == 2
        assert summary.metrics.open_maintenance_requests == 4
        assert summary.metrics.overdue_calibration_count == 2
        assert summary.metrics.upcoming_calibration_30d_count == 3
        assert summary.metrics.low_stock_inventory_count == 7
        assert summary.metrics.active_bookings_count == 3
        assert summary.metrics.upcoming_bookings_today_count == 2
        assert summary.metrics.pending_booking_approvals_count == 5
        assert summary.metrics.bookable_asset_count == 5
        assert summary.metrics.booked_asset_hours == Decimal("20.00")
        assert summary.metrics.bookable_hours_in_period == 16
        assert summary.metrics.asset_utilization_percent == Decimal("25.00")
        assert summary.metrics.maintenance_expenditure_paise == 485000

        # include_retired=True switches to total_all; 0 denominator returns 0.00
        asset_qs.aggregate.return_value["bookable_non_retired"] = 0
        m_util_bookings.for_tenant.reset_mock()

        retired_summary = get_labops_dashboard_summary(
            tenant_id=tid,
            scope=tenant_scope,
            date_from=date(2026, 12, 6),
            date_to=date(2026, 12, 7),
            include_retired=True,
            now=now_dt,
        )
        assert retired_summary.metrics.total_assets == 12
        assert retired_summary.metrics.bookable_asset_count == 0
        assert retired_summary.metrics.booked_asset_hours == Decimal("0.00")
        assert retired_summary.metrics.asset_utilization_percent == Decimal("0.00")
        m_util_bookings.for_tenant.assert_not_called()

        # Zero available booking hours or zero bookings return clean 0.00%
        zero_hrs_pct, zero_hrs_val = _compute_asset_utilization(
            tenant_id=tid,
            scope=tenant_scope,
            scoped_assets=asset_qs,
            bookable_asset_count=5,
            bookable_hours_in_period=0,
            period_start=datetime(2026, 12, 7, 0, 0, tzinfo=UTC),
            period_end=datetime(2026, 12, 8, 0, 0, tzinfo=UTC),
        )
        assert (zero_hrs_pct, zero_hrs_val) == (Decimal("0.00"), Decimal("0.00"))

        util_filter.aggregate.return_value = {"total_duration": None}
        no_bk_pct, no_bk_val = _compute_asset_utilization(
            tenant_id=tid,
            scope=tenant_scope,
            scoped_assets=asset_qs,
            bookable_asset_count=5,
            bookable_hours_in_period=8,
            period_start=datetime(2026, 12, 7, 0, 0, tzinfo=UTC),
            period_end=datetime(2026, 12, 8, 0, 0, tzinfo=UTC),
        )
        assert (no_bk_pct, no_bk_val) == (Decimal("0.00"), Decimal("0.00"))

        # M47-CR-05 A: Exceeding nominal 8h/day yields > 100.00% without arbitrary cap
        util_filter.aggregate.return_value = {"total_duration": timedelta(hours=12)}
        over_pct, over_hrs = _compute_asset_utilization(
            tenant_id=tid,
            scope=tenant_scope,
            scoped_assets=asset_qs,
            bookable_asset_count=1,
            bookable_hours_in_period=8,
            period_start=datetime(2026, 12, 7, 0, 0, tzinfo=UTC),
            period_end=datetime(2026, 12, 8, 0, 0, tzinfo=UTC),
        )
        assert over_hrs == Decimal("12.00")
        assert over_pct == Decimal("150.00")


def test_dashboard_summary_scoping_owned_only_and_location_filters() -> None:
    """OWNED_ONLY returns 0 store items without leaks & clamps booking/asset queries."""
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    member_id = generate_uuid7()
    now_dt = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    owned_scope = _scope(ScopeLevel.OWNED_ONLY, member_id=member_id)

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.dashboard._scoped_assets_queryset") as m_assets,
        patch("apps.labops.services.dashboard.Asset.objects") as m_raw_asset,
        patch("apps.labops.services.dashboard.Laboratory.objects") as m_raw_lab,
        patch(
            "apps.labops.services.dashboard.MaintenanceAssignment.objects"
        ) as m_assign,
        patch("apps.labops.services.dashboard.MaintenanceTicket.objects") as m_tickets,
        patch("apps.labops.services.dashboard.CalibrationRecord.objects") as m_calib,
        patch(
            "apps.labops.services.dashboard._scoped_inventory_locations_queryset"
        ) as m_locs,
        patch("apps.labops.services.dashboard.Consumable.objects") as m_cons,
        patch("apps.labops.services.dashboard._scoped_bookings_queryset") as m_bookings,
        patch("apps.labops.services.dashboard.Booking.objects") as m_util_bookings,
        patch("apps.labops.services.dashboard.MaintenanceRecord.objects") as m_mrec,
    ):
        asset_qs = MagicMock()
        asset_qs.filter.return_value = asset_qs
        asset_qs.aggregate.return_value = {
            "total_non_retired": 1,
            "total_all": 1,
            "active_assets": 1,
            "assets_under_maintenance": 0,
            "bookable_non_retired": 1,
        }
        m_assets.return_value = asset_qs
        m_raw_asset.for_tenant.return_value.filter.return_value = (
            m_raw_asset.for_tenant.return_value
        )
        m_raw_lab.for_tenant.return_value.filter.return_value = (
            m_raw_lab.for_tenant.return_value
        )
        m_assign.for_tenant.return_value.filter.return_value.values.return_value = []

        tkt_filtered = m_tickets.for_tenant.return_value.filter.return_value
        tkt_filtered.filter.return_value = tkt_filtered
        tkt_filtered.count.return_value = 1

        m_calib.for_tenant.return_value.filter.return_value.aggregate.return_value = {
            "overdue_calibration_count": 0,
            "upcoming_calibration_30d_count": 1,
        }

        loc_chain = m_locs.return_value.filter.return_value
        loc_chain.filter.return_value = loc_chain
        loc_chain.values_list.return_value = []

        bk_chain = m_bookings.return_value.filter.return_value
        bk_chain.aggregate.return_value = {
            "active_bookings_count": 1,
            "upcoming_bookings_today_count": 0,
            "pending_booking_approvals_count": 0,
        }

        util_chain = m_util_bookings.for_tenant.return_value.filter.return_value
        util_chain.filter.return_value = util_chain
        util_chain.aggregate.return_value = {"total_duration": timedelta(hours=4)}

        m_mrec.for_tenant.return_value.filter.return_value.aggregate.return_value = {
            "total": 12000
        }

        summary = get_labops_dashboard_summary(
            tenant_id=tid,
            scope=owned_scope,
            campus_id=cid,
            department_id=did,
            date_from=date(2026, 12, 7),
            date_to=date(2026, 12, 7),
            now=now_dt,
        )

        # Low-stock returns 0 immediately without querying global Consumable catalog
        assert summary.metrics.low_stock_inventory_count == 0
        m_cons.for_tenant.assert_not_called()

        # Asset queryset receives explicit campus_id and department_id filters
        asset_qs.filter.assert_any_call(campus_id=cid)
        asset_qs.filter.assert_any_call(department_id=did)

        # OWNED_ONLY clamps utilization bookings to requested_by_membership_id
        util_chain.filter.assert_any_call(requested_by_membership_id=member_id)
        util_kwargs = m_util_bookings.for_tenant.return_value.filter.call_args.kwargs
        assert util_kwargs["resource_type"] == BookingResourceType.ASSET
        assert util_kwargs["status__in"] == (
            BookingStatus.APPROVED,
            BookingStatus.CHECKED_IN,
            BookingStatus.COMPLETED,
        )
        assert summary.metrics.booked_asset_hours == Decimal("4.00")
        assert summary.metrics.asset_utilization_percent == Decimal("50.00")


def _bind_view_request(
    req: object,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    member_id: uuid.UUID,
    scope: ScopeResolver,
) -> None:
    user = SimpleNamespace(
        id=user_id,
        email="dash@labops.internal",
        is_authenticated=True,
        status=UserStatus.ACTIVE,
        is_platform_admin=False,
        mfa_enabled=False,
    )
    membership = SimpleNamespace(
        id=member_id,
        status=MembershipStatus.ACTIVE,
        scope_level=scope.scope_level,
        primary_campus_id=scope.membership.primary_campus_id,
        primary_department_id=scope.membership.primary_department_id,
        scoped_campus_ids=list(scope.membership.scoped_campus_ids),
        scoped_department_ids=list(scope.membership.scoped_department_ids),
    )
    bind_verified_request_context(
        req,  # type: ignore[arg-type]
        tenant_id=tenant_id,
        user=user,
        membership=membership,
        mfa_verified=True,
    )
    force_authenticate(req, user=user)  # type: ignore[arg-type]


def test_dashboard_view_rbac_filter_validation_and_gov013_non_override() -> None:
    """View requires analytics.dashboard.view, allows grace read, blocks overrides."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    factory = APIRequestFactory()
    view = LabOpsDashboardView.as_view()
    scope = _scope(ScopeLevel.DEPARTMENT, campus_ids=[str(cid)], dept_ids=[str(did)])

    # 1. Unauthenticated request returns 401
    unauth_req = factory.get("/api/v1/labops/dashboard/")
    unauth_resp = view(unauth_req)
    assert unauth_resp.status_code == 401

    # 2. Missing analytics.dashboard.view returns 403
    no_perm_req = factory.get("/api/v1/labops/dashboard/")
    _bind_view_request(
        no_perm_req, tenant_id=tid, user_id=uid, member_id=mid, scope=scope
    )
    with (
        _fake_tenant_ctx(tid),
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=EvaluatedRBAC(
                roles=("custom_no_dash",),
                permissions=frozenset({"labops.assets.view"}),
                requires_mfa=False,
            ),
        ),
    ):
        denied_resp = view(no_perm_req)
        assert denied_resp.status_code == 403

    # 3. GOV-013: user-controlled override parameter & unknown filters rejected (400)
    for bad_query in (
        "/api/v1/labops/dashboard/?bookable_hours_per_day=12",
        "/api/v1/labops/dashboard/?unknown_param=1",
        "/api/v1/labops/dashboard/?campus_id=not-a-uuid",
        "/api/v1/labops/dashboard/?date_from=2026-99-99",
        "/api/v1/labops/dashboard/?include_retired=maybe",
        "/api/v1/labops/dashboard/?date_from=2026-12-10&date_to=2026-12-01",
        "/api/v1/labops/dashboard/?date_from=2010-01-01&date_to=2026-12-07",
    ):
        bad_req = factory.get(bad_query)
        _bind_view_request(
            bad_req, tenant_id=tid, user_id=uid, member_id=mid, scope=scope
        )
        with (
            _fake_tenant_ctx(tid),
            patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                return_value=EvaluatedRBAC(
                    roles=("department_head",),
                    permissions=frozenset({"analytics.dashboard.view"}),
                    requires_mfa=False,
                ),
            ),
        ):
            bad_resp = view(bad_req)
            assert bad_resp.status_code == 400

    # 4. Permitted GET succeeds (even during restricted subscription) w/ clean payload
    ok_req = factory.get(
        f"/api/v1/labops/dashboard/?campus_id={cid}&department_id={did}"
        "&date_from=2026-12-01&date_to=2026-12-07&include_retired=true"
    )
    _bind_view_request(ok_req, tenant_id=tid, user_id=uid, member_id=mid, scope=scope)
    fake_summary = LabOpsDashboardSummary(
        as_of_date=date(2026, 12, 7),
        filters=LabOpsDashboardFilters(
            campus_id=cid,
            department_id=did,
            date_from=date(2026, 12, 1),
            date_to=date(2026, 12, 7),
            include_retired=True,
            scope_level=ScopeLevel.DEPARTMENT,
            bookable_hours_per_day=8,
            days_in_period=7,
        ),
        metrics=LabOpsDashboardMetrics(
            total_assets=10,
            active_assets=7,
            assets_under_maintenance=2,
            open_maintenance_requests=3,
            overdue_calibration_count=1,
            upcoming_calibration_30d_count=2,
            low_stock_inventory_count=4,
            active_bookings_count=2,
            upcoming_bookings_today_count=1,
            pending_booking_approvals_count=3,
            asset_utilization_percent=Decimal("37.50"),
            bookable_asset_count=4,
            booked_asset_hours=Decimal("84.00"),
            bookable_hours_in_period=56,
            maintenance_expenditure_paise=125000,
        ),
    )
    with (
        _fake_tenant_ctx(tid),
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=EvaluatedRBAC(
                roles=("department_head",),
                permissions=frozenset({"analytics.dashboard.view"}),
                requires_mfa=False,
            ),
        ),
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=True),
        ),
        patch(
            "apps.labops.views.get_labops_dashboard_summary",
            return_value=fake_summary,
        ) as m_svc,
    ):
        ok_resp = view(ok_req)
        assert ok_resp.status_code == 200
        assert ok_resp.data["as_of_date"] == "2026-12-07"
        assert ok_resp.data["filters"]["campus_id"] == str(cid)
        assert ok_resp.data["filters"]["department_id"] == str(did)
        assert ok_resp.data["filters"]["include_retired"] is True
        assert ok_resp.data["filters"]["bookable_hours_per_day"] == 8
        assert ok_resp.data["metrics"]["asset_utilization_percent"] == "37.50"
        assert ok_resp.data["metrics"]["booked_asset_hours"] == "84.00"
        assert ok_resp.data["metrics"]["maintenance_expenditure_paise"] == 125000
        assert m_svc.call_args.kwargs["include_retired"] is True
        assert m_svc.call_args.kwargs["date_from"] == date(2026, 12, 1)
        assert m_svc.call_args.kwargs["date_to"] == date(2026, 12, 7)


def test_dashboard_empty_scope_fail_closed_and_filter_branches() -> None:
    """Empty scopes fail closed; zero-loc & scoped low-stock stay isolated."""
    empty_camp = _scope(ScopeLevel.CAMPUS)
    empty_dept = _scope(ScopeLevel.DEPARTMENT)
    fake_qs = MagicMock()
    empty_camp.filter_queryset(fake_qs)
    empty_dept.filter_queryset(fake_qs)
    assert fake_qs.none.call_count == 2

    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    now_dt = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)

    # Zero-location unfiltered tenant checks active consumables against 0 stock
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.dashboard._scoped_assets_queryset") as m_assets,
        patch("apps.labops.services.dashboard.MaintenanceTicket.objects") as m_tickets,
        patch("apps.labops.services.dashboard.CalibrationRecord.objects") as m_calib,
        patch(
            "apps.labops.services.dashboard._scoped_inventory_locations_queryset"
        ) as m_locs,
        patch("apps.labops.services.dashboard.Consumable.objects") as m_cons,
        patch("apps.labops.services.dashboard.InventoryBalance.objects") as m_bal,
        patch("apps.labops.services.dashboard._scoped_bookings_queryset") as m_bookings,
        patch("apps.labops.services.dashboard.MaintenanceRecord.objects") as m_mrec,
    ):
        asset_qs = MagicMock()
        asset_qs.filter.return_value = asset_qs
        asset_qs.aggregate.return_value = {
            "total_non_retired": 0,
            "total_all": 0,
            "active_assets": 0,
            "assets_under_maintenance": 0,
            "bookable_non_retired": 0,
        }
        m_assets.return_value = asset_qs
        tkt_leaf = (
            m_tickets.for_tenant.return_value.filter.return_value.filter.return_value
        )
        tkt_leaf.count.return_value = 0
        m_calib.for_tenant.return_value.filter.return_value.aggregate.return_value = {
            "overdue_calibration_count": 0,
            "upcoming_calibration_30d_count": 0,
        }
        m_locs.return_value.filter.return_value.values_list.return_value = []
        cons_chain = m_cons.for_tenant.return_value.filter.return_value
        cons_vals = cons_chain.annotate.return_value.filter.return_value.values
        cons_vals.return_value.distinct.return_value.count.return_value = 2
        m_bookings.return_value.aggregate.return_value = {}
        m_mrec.for_tenant.return_value.filter.return_value.aggregate.return_value = {
            "total": 0
        }

        zero_loc_summary = get_labops_dashboard_summary(
            tenant_id=tid, scope=_scope(ScopeLevel.TENANT), now=now_dt
        )
        assert zero_loc_summary.metrics.low_stock_inventory_count == 2
        m_bal.for_tenant.assert_not_called()

    # Sub-scoped DEPARTMENT w/ active store filters consumables to stocked locations
    dept_scope = _scope(
        ScopeLevel.DEPARTMENT, campus_ids=[str(cid)], dept_ids=[str(did)]
    )
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.dashboard._scoped_assets_queryset") as m_assets,
        patch("apps.labops.services.dashboard.Asset.objects") as m_raw_asset,
        patch("apps.labops.services.dashboard.Laboratory.objects") as m_raw_lab,
        patch("apps.labops.services.dashboard.MaintenanceTicket.objects") as m_tickets,
        patch("apps.labops.services.dashboard.CalibrationRecord.objects") as m_calib,
        patch(
            "apps.labops.services.dashboard._scoped_inventory_locations_queryset"
        ) as m_locs,
        patch("apps.labops.services.dashboard.Consumable.objects") as m_cons,
        patch("apps.labops.services.dashboard.InventoryBalance.objects") as m_bal,
        patch("apps.labops.services.dashboard._scoped_bookings_queryset") as m_bookings,
        patch("apps.labops.services.dashboard.MaintenanceRecord.objects") as m_mrec,
    ):
        asset_qs = MagicMock()
        asset_qs.filter.return_value = asset_qs
        asset_qs.aggregate.return_value = {
            "total_non_retired": 1,
            "total_all": 1,
            "active_assets": 1,
            "assets_under_maintenance": 0,
            "bookable_non_retired": 0,
        }
        m_assets.return_value = asset_qs
        m_raw_asset.for_tenant.return_value.filter.return_value = (
            m_raw_asset.for_tenant.return_value
        )
        m_raw_lab.for_tenant.return_value.filter.return_value = (
            m_raw_lab.for_tenant.return_value
        )
        tkt_leaf2 = (
            m_tickets.for_tenant.return_value.filter.return_value.filter.return_value
        )
        tkt_leaf2.count.return_value = 0
        m_calib.for_tenant.return_value.filter.return_value.aggregate.return_value = {
            "overdue_calibration_count": 0,
            "upcoming_calibration_30d_count": 0,
        }
        loc_chain = m_locs.return_value.filter.return_value
        loc_chain.filter.return_value = loc_chain
        loc_chain.values_list.return_value = [generate_uuid7()]
        cons_qs = m_cons.for_tenant.return_value.filter.return_value
        cons_qs.filter.return_value = cons_qs
        cons_vals2 = cons_qs.annotate.return_value.filter.return_value.values
        cons_vals2.return_value.distinct.return_value.count.return_value = 1
        m_bookings.return_value.filter.return_value.aggregate.return_value = {}
        m_mrec.for_tenant.return_value.filter.return_value.aggregate.return_value = {
            "total": 0
        }

        scoped_summary = get_labops_dashboard_summary(
            tenant_id=tid,
            scope=dept_scope,
            campus_id=cid,
            now=now_dt,
        )
        assert scoped_summary.metrics.low_stock_inventory_count == 1
        assert m_bal.for_tenant.call_count >= 2
        assert cons_qs.filter.called


def test_m47_postgres_auth_helper_matches_session_contract() -> None:
    """Verify M47 PG test auth helper matches _create_session_for_user contract."""
    from tests import test_phase4_m47_postgres as m47_pg

    sig = inspect.signature(_create_session_for_user)
    tid = generate_uuid7()
    user = SimpleNamespace(id=generate_uuid7())
    membership = SimpleNamespace(id=generate_uuid7())

    seen_calls: list[dict[str, object]] = []

    def _fake_create_session(**kwargs: object) -> AuthSessionTokens:
        sig.bind(**kwargs)
        seen_calls.append(kwargs)
        return AuthSessionTokens(
            user=user,  # type: ignore[arg-type]
            session=SimpleNamespace(id=generate_uuid7()),  # type: ignore[arg-type]
            membership=membership,  # type: ignore[arg-type]
            tenant_id=tid,
            access_jwt="jwt-m47-test",
            refresh_token="ref-m47-test",
            mfa_required=False,
            mfa_enrollment_required=False,
            challenge_token=None,
        )

    with (
        patch.object(m47_pg, "tenant_context", _fake_tenant_ctx),
        patch.object(
            m47_pg, "_create_session_for_user", side_effect=_fake_create_session
        ),
    ):
        verified_client = m47_pg._auth_client_for_member(
            user=user,  # type: ignore[arg-type]
            tenant_id=tid,
            membership=membership,  # type: ignore[arg-type]
            mfa_verified=True,
        )
        unverified_client = m47_pg._auth_client_for_member(
            user=user,  # type: ignore[arg-type]
            tenant_id=tid,
            membership=membership,  # type: ignore[arg-type]
            mfa_verified=False,
        )

    assert len(seen_calls) == 2
    assert isinstance(seen_calls[0]["mfa_verified_at"], datetime)
    assert seen_calls[1]["mfa_verified_at"] is None
    assert "mfa_verified" not in seen_calls[0]
    assert verified_client.cookies[ACCESS_COOKIE_NAME].value == "jwt-m47-test"
    assert unverified_client.cookies[ACCESS_COOKIE_NAME].value == "jwt-m47-test"


def test_m47_postgres_fixture_lifecycle_initializes_and_cleans_up() -> None:
    """Verify PG test lifecycle initializes cleanup lists and clears teardown state."""
    from tests import test_phase4_m47_postgres as m47_pg

    case = m47_pg.TestPhase4M47PostgresIntegration(
        "test_m47_postgres_boundaries_upcoming_today_empty_scopes_and_owned_only"
    )
    fake_conn = MagicMock()
    tid = generate_uuid7()
    uid = generate_uuid7()

    with (
        patch.object(
            m47_pg,
            "assert_disposable_postgres_test_environment",
            return_value="test_labops_ci",
        ),
        patch.object(
            m47_pg,
            "assert_live_connections_are_disposable_test_db",
            return_value=("labops_app", "labops_platform_admin"),
        ),
    ):
        case.setUp()

    assert case._cleanup_tenants == []
    assert case._cleanup_users == []
    case._cleanup_tenants.append(tid)
    case._cleanup_users.append(uid)

    with (
        patch.object(
            m47_pg,
            "assert_disposable_postgres_test_environment",
            return_value="test_labops_ci",
        ),
        patch.object(m47_pg, "platform_admin_db_context", return_value=nullcontext()),
        patch("apps.accounts.models.UserSession.objects") as m_sess,
        patch("apps.organizations.models.Tenant.objects") as m_tenant,
        patch("django.db.connections.all", return_value=[fake_conn]),
    ):
        case._fixture_teardown()

    m_sess.filter.assert_called_once_with(user_id__in=[uid])
    m_sess.filter.return_value.delete.assert_called_once_with()
    m_tenant.filter.assert_called_once_with(id__in=[tid])
    m_tenant.filter.return_value.update.assert_called_once_with(
        status=TenantStatus.TERMINATED
    )
    fake_conn.close.assert_called_once_with()
