"use client";

import {
  Activity,
  Boxes,
  CalendarClock,
  FilterX,
  FlaskConical,
  RefreshCw,
  ShieldAlert,
  Wrench,
} from "lucide-react";
import Link from "next/link";
import { ComponentType } from "react";

import { DateRangePicker, DateRangeValue } from "@/components/shared/DateRangePicker";
import { EmptyState } from "@/components/shared/EmptyState";
import { StatCard } from "@/components/shared/StatCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import { CampusRecord, DepartmentRecord } from "@/lib/auth/types";
import { LabOpsDashboardMetrics, LabOpsDashboardResponse } from "@/lib/types/labops";
import { formatPaiseToInr } from "@/lib/types/phase3";

export interface DashboardFilterBarProps {
  campusId: string;
  departmentId: string;
  dateRange: DateRangeValue;
  includeRetired: boolean;
  campuses: CampusRecord[];
  departments: DepartmentRecord[];
  isLoadingFilters?: boolean;
  hasCustomFilters: boolean;
  onCampusChange: (campusId: string) => void;
  onDepartmentChange: (departmentId: string) => void;
  onDateRangeChange: (nextRange: DateRangeValue) => void;
  onToggleIncludeRetired: () => void;
  onResetFilters: () => void;
}

export function DashboardFilterBar({
  campusId,
  departmentId,
  dateRange,
  includeRetired,
  campuses,
  departments,
  isLoadingFilters = false,
  hasCustomFilters,
  onCampusChange,
  onDepartmentChange,
  onDateRangeChange,
  onToggleIncludeRetired,
  onResetFilters,
}: DashboardFilterBarProps) {
  const visibleDepartments = campusId
    ? departments.filter((dept) => dept.campus_id === campusId)
    : departments;

  return (
    <section
      aria-label="Operational dashboard filters"
      className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4"
    >
      <div className="flex flex-wrap items-end gap-4">
        <div className="min-w-[180px] flex-1 space-y-1">
          <label
            htmlFor="dash-campus"
            className="block text-[12px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
          >
            Campus
          </label>
          <Select
            id="dash-campus"
            value={campusId}
            onChange={(e) => onCampusChange(e.target.value)}
            disabled={isLoadingFilters && campuses.length === 0}
          >
            <option value="">
              {isLoadingFilters && campuses.length === 0
                ? "Loading campuses..."
                : "All accessible campuses"}
            </option>
            {campuses.map((campus) => (
              <option key={campus.id} value={campus.id}>
                {campus.code} · {campus.name}
              </option>
            ))}
          </Select>
        </div>

        <div className="min-w-[190px] flex-1 space-y-1">
          <label
            htmlFor="dash-department"
            className="block text-[12px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
          >
            Department
          </label>
          <Select
            id="dash-department"
            value={departmentId}
            onChange={(e) => onDepartmentChange(e.target.value)}
            disabled={isLoadingFilters && departments.length === 0}
          >
            <option value="">
              {isLoadingFilters && departments.length === 0
                ? "Loading departments..."
                : "All accessible departments"}
            </option>
            {visibleDepartments.map((dept) => (
              <option key={dept.id} value={dept.id}>
                {dept.code} · {dept.name}
              </option>
            ))}
          </Select>
        </div>

        <div className="min-w-[260px]">
          <DateRangePicker value={dateRange} onChange={onDateRangeChange} />
        </div>

        <div className="flex flex-wrap items-center gap-3 pb-0.5">
          <button
            id="dash-include-retired"
            type="button"
            role="switch"
            aria-checked={includeRetired}
            onClick={onToggleIncludeRetired}
            className="inline-flex min-h-[40px] items-center gap-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--background)] px-3 py-2 text-[13px] font-medium text-[var(--foreground)] transition-colors hover:bg-[var(--muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
          >
            <span
              aria-hidden="true"
              className={`inline-flex h-5 w-9 shrink-0 items-center rounded-full p-0.5 transition-colors ${
                includeRetired
                  ? "bg-[var(--primary)] justify-end"
                  : "bg-[var(--border-strong)] justify-start"
              }`}
            >
              <span className="size-4 rounded-full bg-[var(--card)] shadow-sm" />
            </span>
            <span>Include retired assets</span>
          </button>

          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={onResetFilters}
            disabled={!hasCustomFilters}
            className="min-h-[40px]"
          >
            <FilterX className="size-3.5" aria-hidden="true" />
            <span>Reset filters</span>
          </Button>
        </div>
      </div>
    </section>
  );
}

export function DashboardPolicyBanner({
  summary,
  isFetching,
  onRefresh,
}: {
  summary: LabOpsDashboardResponse | undefined;
  isFetching: boolean;
  onRefresh: () => void;
}) {
  return (
    <div
      aria-live="polite"
      className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/40 px-4 py-2.5 text-[13px] text-[var(--muted-foreground)]"
    >
      <div className="flex flex-wrap items-center gap-2.5">
        {summary ? (
          <>
            <Badge variant="labops">Scope: {summary.filters.scope_level}</Badge>
            <span className="tabular-nums">
              As of{" "}
              <strong className="font-medium text-[var(--foreground)]">
                {summary.as_of_date}
              </strong>{" "}
              (UTC)
            </span>
            <span aria-hidden="true">·</span>
            <span className="tabular-nums">
              Window:{" "}
              <strong className="font-medium text-[var(--foreground)]">
                {summary.filters.date_from}
              </strong>{" "}
              to{" "}
              <strong className="font-medium text-[var(--foreground)]">
                {summary.filters.date_to}
              </strong>{" "}
              ({summary.filters.days_in_period}d)
            </span>
            <span aria-hidden="true">·</span>
            <span className="tabular-nums">
              Capacity policy: {summary.filters.bookable_hours_per_day}h/day (GOV-013
              central default)
            </span>
          </>
        ) : (
          <span>
            Loading live institutional dashboard metrics and scope boundaries...
          </span>
        )}
      </div>

      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={onRefresh}
        disabled={isFetching}
      >
        <RefreshCw
          className={`size-3.5 ${isFetching ? "animate-spin" : ""}`}
          aria-hidden="true"
        />
        <span>{isFetching ? "Refreshing" : "Refresh"}</span>
      </Button>
    </div>
  );
}

interface KpiItem {
  id: string;
  label: string;
  value: string | number;
  helperText: string;
  attentionTone?: "warning" | "destructive" | "info";
}

interface KpiSectionConfig {
  id: string;
  title: string;
  description: string;
  icon: ComponentType<{ className?: string }>;
  actionHref?: string;
  actionLabel?: string;
  items: KpiItem[];
}

function buildKpiSections(
  metrics: LabOpsDashboardMetrics | undefined,
  filters: { includeRetired: boolean; daysInPeriod: number },
  can: (perm: string) => boolean
): KpiSectionConfig[] {
  const overdueCal = metrics?.overdue_calibration_count ?? 0;
  const lowStock = metrics?.low_stock_inventory_count ?? 0;
  const openTickets = metrics?.open_maintenance_requests ?? 0;
  const pendingApprovals = metrics?.pending_booking_approvals_count ?? 0;
  const upcomingToday = metrics?.upcoming_bookings_today_count ?? 0;

  const canViewCalibration =
    can("labops.assets.view") || can("labops.calibration.manage");
  const canViewInventory =
    can("labops.inventory.view") ||
    can("labops.inventory.transact") ||
    can("labops.inventory.adjust");
  const canViewBookings =
    can("labops.bookings.approve") ||
    can("labops.bookings.request") ||
    can("labops.laboratories.view") ||
    can("labops.assets.view");

  return [
    {
      id: "fleet-maintenance",
      title: "Equipment Fleet & Maintenance",
      description:
        "Live scoped inventory of laboratory equipment and active maintenance workload.",
      icon: FlaskConical,
      actionHref: can("labops.assets.view") ? "/labops/assets" : undefined,
      actionLabel: "Open Asset Registry",
      items: [
        {
          id: "total-assets",
          label: "Total Assets",
          value: metrics?.total_assets ?? 0,
          helperText: filters.includeRetired
            ? "Includes decommissioned and disposed equipment"
            : "Excludes decommissioned and disposed equipment",
        },
        {
          id: "active-assets",
          label: "Active Assets",
          value: metrics?.active_assets ?? 0,
          helperText: "Operational and ready for laboratory allocation",
        },
        {
          id: "assets-under-maintenance",
          label: "Assets Under Maintenance",
          value: metrics?.assets_under_maintenance ?? 0,
          helperText: "Currently offline pending servicing or repair",
          attentionTone:
            (metrics?.assets_under_maintenance ?? 0) > 0 ? "warning" : undefined,
        },
        {
          id: "open-maintenance-requests",
          label: "Maintenance Requests (Open / Pending)",
          value: openTickets,
          helperText:
            "Tickets in OPEN, IN_REVIEW, ASSIGNED, IN_PROGRESS, or WAITING_PARTS",
          attentionTone: openTickets > 0 ? "warning" : undefined,
        },
      ],
    },
    {
      id: "calibration-inventory",
      title: "Calibration & Inventory",
      description: "Compliance expiries and threshold-breached consumable stores.",
      icon: ShieldAlert,
      actionHref: canViewCalibration
        ? "/labops/calibration"
        : canViewInventory
          ? "/labops/inventory"
          : undefined,
      actionLabel: canViewCalibration ? "Review Calibrations" : "Review Inventory",
      items: [
        {
          id: "overdue-calibration-count",
          label: "Overdue Calibration",
          value: overdueCal,
          helperText: "Latest non-retired calibration certificates past due",
          attentionTone: overdueCal > 0 ? "destructive" : undefined,
        },
        {
          id: "upcoming-calibration-30d",
          label: "Upcoming Calibration (Next 30 Days)",
          value: metrics?.upcoming_calibration_30d_count ?? 0,
          helperText: "Due between UTC today and the next 30 days",
          attentionTone:
            (metrics?.upcoming_calibration_30d_count ?? 0) > 0 ? "info" : undefined,
        },
        {
          id: "low-stock-inventory",
          label: "Low-Stock Inventory",
          value: lowStock,
          helperText: "Active consumables at or below minimum threshold",
          attentionTone: lowStock > 0 ? "warning" : undefined,
        },
      ],
    },
    {
      id: "bookings-utilization-spend",
      title: "Bookings, Utilization & Spend",
      description:
        "Live reservation activity, boundary-clipped utilization, and period repair spend.",
      icon: CalendarClock,
      actionHref: canViewBookings ? "/labops/bookings" : undefined,
      actionLabel: "Open Bookings",
      items: [
        {
          id: "current-active-bookings",
          label: "Current / Active Bookings",
          value: metrics?.active_bookings_count ?? 0,
          helperText: `${upcomingToday} upcoming later today (UTC) · Approved or checked-in now`,
        },
        {
          id: "pending-booking-approvals",
          label: "Pending Booking Approvals",
          value: pendingApprovals,
          helperText: "Unexpired requests awaiting supervisor review",
          attentionTone: pendingApprovals > 0 ? "info" : undefined,
        },
        {
          id: "asset-utilization-percent",
          label: "Asset Utilization (%)",
          value: `${metrics?.asset_utilization_percent ?? "0.00"}%`,
          helperText: `${metrics?.booked_asset_hours ?? "0.00"}h booked / ${
            metrics?.bookable_hours_in_period ?? 0
          }h capacity (${metrics?.bookable_asset_count ?? 0} bookable)`,
        },
        {
          id: "maintenance-expenditure",
          label: "Maintenance Expenditure",
          value: formatPaiseToInr(metrics?.maintenance_expenditure_paise ?? 0),
          helperText: `Repair spend recorded over the ${filters.daysInPeriod}-day window`,
        },
      ],
    },
  ];
}

export function DashboardKpiSections({
  summary,
  includeRetired,
  isLoading,
  can,
}: {
  summary: LabOpsDashboardResponse | undefined;
  includeRetired: boolean;
  isLoading: boolean;
  can: (perm: string) => boolean;
}) {
  const sections = buildKpiSections(
    summary?.metrics,
    {
      includeRetired: summary?.filters.include_retired ?? includeRetired,
      daysInPeriod: summary?.filters.days_in_period ?? 30,
    },
    can
  );

  return (
    <div className="space-y-6">
      {sections.map((section) => {
        const Icon = section.icon;
        const gridClass =
          section.items.length === 3
            ? "grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3"
            : "grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4";
        return (
          <section
            key={section.id}
            aria-labelledby={`dash-sec-${section.id}`}
            className="space-y-3"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Icon className="size-4 text-[var(--primary)]" aria-hidden="true" />
                <div>
                  <h2
                    id={`dash-sec-${section.id}`}
                    className="text-[15px] font-semibold text-[var(--foreground)]"
                  >
                    {section.title}
                  </h2>
                  <p className="text-[13px] text-[var(--muted-foreground)]">
                    {section.description}
                  </p>
                </div>
              </div>

              {section.actionHref && section.actionLabel ? (
                <Link
                  href={section.actionHref}
                  className="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
                >
                  <span>{section.actionLabel}</span>
                </Link>
              ) : null}
            </div>

            <div className={gridClass}>
              {section.items.map((item) => (
                <div
                  key={item.id}
                  data-testid={`kpi-card-${item.id}`}
                  className="relative"
                >
                  <StatCard
                    label={item.label}
                    value={item.value}
                    helperText={item.helperText}
                    isLoading={isLoading}
                  />
                  {!isLoading && item.attentionTone ? (
                    <span className="sr-only">
                      Attention status: {item.attentionTone}
                    </span>
                  ) : null}
                </div>
              ))}
            </div>
          </section>
        );
      })}
    </div>
  );
}

export function DashboardQuickLinks({ can }: { can: (perm: string) => boolean }) {
  const canViewMaintenance =
    can("labops.assets.view") ||
    can("labops.maintenance.create") ||
    can("labops.maintenance.assign") ||
    can("labops.maintenance.close");
  const canViewInventory =
    can("labops.inventory.view") ||
    can("labops.inventory.transact") ||
    can("labops.inventory.adjust");
  const canViewBookings =
    can("labops.bookings.approve") ||
    can("labops.bookings.request") ||
    can("labops.laboratories.view") ||
    can("labops.assets.view");

  const links = [
    {
      href: "/labops/maintenance",
      label: "Maintenance Queue",
      icon: Wrench,
      visible: canViewMaintenance,
    },
    {
      href: "/labops/inventory",
      label: "Inventory & Ledger",
      icon: Boxes,
      visible: canViewInventory,
    },
    {
      href: "/labops/bookings",
      label: "Bookings & Approvals",
      icon: Activity,
      visible: canViewBookings,
    },
  ].filter((link) => link.visible);

  if (links.length === 0) {
    return null;
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      {links.map((item) => {
        const Icon = item.icon;
        return (
          <Link
            key={item.href}
            href={item.href}
            className="inline-flex h-9 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[13px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
          >
            <Icon className="size-3.5 text-[var(--primary)]" aria-hidden="true" />
            <span>{item.label}</span>
          </Link>
        );
      })}
    </div>
  );
}

export function DashboardEmptyAssetNotice({
  hasCustomFilters,
  onResetFilters,
}: {
  hasCustomFilters: boolean;
  onResetFilters: () => void;
}) {
  return (
    <EmptyState
      title={
        hasCustomFilters
          ? "No assets match the selected campus or department filter"
          : "No laboratory assets in your active scope yet"
      }
      description={
        hasCustomFilters
          ? "Try clearing your campus, department, or retired-asset filter to inspect broader operational totals."
          : "Register equipment in your assigned laboratory scope to populate asset lifecycle, calibration, and utilization metrics."
      }
      actionLabel={hasCustomFilters ? "Reset filters" : undefined}
      onAction={hasCustomFilters ? onResetFilters : undefined}
    />
  );
}
