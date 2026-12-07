"use client";

import { useQuery } from "@tanstack/react-query";
import { ShieldAlert } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import {
  DashboardEmptyAssetNotice,
  DashboardFilterBar,
  DashboardKpiSections,
  DashboardPolicyBanner,
  DashboardQuickLinks,
} from "@/components/labops/LabOpsDashboardSections";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DateRangeValue } from "@/components/shared/DateRangePicker";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  getLabOpsDashboard,
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
  PaginationLimitExceededError,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";

export default function LabOpsDashboardPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const canViewDashboard = can("analytics.dashboard.view");

  const [campusId, setCampusId] = useState("");
  const [departmentId, setDepartmentId] = useState("");
  const [dateRange, setDateRange] = useState<DateRangeValue>({ from: "", to: "" });
  const [includeRetired, setIncludeRetired] = useState(false);

  const isDateRangeInvalid = Boolean(
    dateRange.from && dateRange.to && dateRange.from > dateRange.to
  );
  const hasCustomFilters = Boolean(
    campusId || departmentId || dateRange.from || dateRange.to || includeRetired
  );

  const campusesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-dash-campuses")
      : ["idle", "labops-dash-campuses"],
    queryFn: listAllOrganizationCampuses,
    enabled: Boolean(tenantId) && canViewDashboard,
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-dash-departments")
      : ["idle", "labops-dash-departments"],
    queryFn: listAllOrganizationDepartments,
    enabled: Boolean(tenantId) && canViewDashboard,
  });

  const dashboardQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "labops-dashboard",
          campusId,
          departmentId,
          dateRange.from,
          dateRange.to,
          includeRetired
        )
      : ["idle", "labops-dashboard"],
    queryFn: () =>
      getLabOpsDashboard({
        campus_id: campusId || undefined,
        department_id: departmentId || undefined,
        date_from: dateRange.from || undefined,
        date_to: dateRange.to || undefined,
        include_retired: includeRetired ? true : undefined,
      }),
    enabled: Boolean(tenantId) && canViewDashboard && !isDateRangeInvalid,
  });

  const campuses = campusesQuery.data ?? [];
  const departments = departmentsQuery.data ?? [];

  const handleCampusChange = (nextCampusId: string) => {
    setCampusId(nextCampusId);
    if (!nextCampusId || !departmentId) {
      return;
    }
    const matchingDept = departments.find((d) => d.id === departmentId);
    if (matchingDept && matchingDept.campus_id !== nextCampusId) {
      setDepartmentId("");
    }
  };

  const handleClearDates = () => {
    setDateRange({ from: "", to: "" });
  };

  const handleResetFilters = () => {
    setCampusId("");
    setDepartmentId("");
    setDateRange({ from: "", to: "" });
    setIncludeRetired(false);
  };

  if (!canViewDashboard) {
    return (
      <div className="space-y-6">
        <div className="space-y-1">
          <Badge variant="labops">LabOps Operations</Badge>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
            Operational Dashboard
          </h1>
        </div>
        <div role="status">
          <EmptyState
            icon={<ShieldAlert className="size-5" aria-hidden="true" />}
            title="Operational dashboard access required"
            description="Your active role does not include analytics.dashboard.view permission. Contact your institutional administrator if you need operational visibility."
          />
        </div>
        <div>
          <Link
            href="/dashboard"
            className="inline-flex h-9 items-center rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[13px] font-medium hover:bg-[var(--muted)]"
          >
            Return to Workspace Overview
          </Link>
        </div>
      </div>
    );
  }

  const orgFilterRawError = campusesQuery.error ?? departmentsQuery.error;
  const orgFilterError =
    orgFilterRawError instanceof LabOpsClientError
      ? {
          message: orgFilterRawError.message,
          requestId: orgFilterRawError.requestId,
        }
      : orgFilterRawError instanceof PaginationLimitExceededError
        ? { message: orgFilterRawError.message }
        : orgFilterRawError
          ? { message: "Unable to load campus and department filter options." }
          : null;

  const dashboardError =
    dashboardQuery.error instanceof LabOpsClientError
      ? {
          message: dashboardQuery.error.message,
          requestId: dashboardQuery.error.requestId,
        }
      : dashboardQuery.error
        ? { message: "Unable to load operational dashboard metrics." }
        : null;

  const isLoading = dashboardQuery.isLoading && !isDateRangeInvalid;
  const isLoadingFilters = campusesQuery.isLoading || departmentsQuery.isLoading;
  const zeroAssetsInView =
    !isLoading &&
    !dashboardError &&
    !isDateRangeInvalid &&
    dashboardQuery.data?.metrics.total_assets === 0;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="labops">LabOps Operations</Badge>
            {auth?.active_tenant ? (
              <span className="text-[12px] text-[var(--muted-foreground)]">
                {auth.active_tenant.name}
              </span>
            ) : null}
          </div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
            Operational Dashboard
          </h1>
          <p className="text-[14px] text-[var(--muted-foreground)]">
            Live scoped summary of equipment readiness, calibrations, low stock, bookings,
            and utilization.
          </p>
        </div>

        <DashboardQuickLinks can={can} />
      </div>

      <DashboardFilterBar
        campusId={campusId}
        departmentId={departmentId}
        dateRange={dateRange}
        includeRetired={includeRetired}
        campuses={campuses}
        departments={departments}
        isLoadingFilters={isLoadingFilters}
        hasCustomFilters={hasCustomFilters}
        onCampusChange={handleCampusChange}
        onDepartmentChange={setDepartmentId}
        onDateRangeChange={setDateRange}
        onToggleIncludeRetired={() => setIncludeRetired((prev) => !prev)}
        onResetFilters={handleResetFilters}
      />

      {orgFilterError ? (
        <ErrorState
          title="Unable to load campus and department filters"
          message={orgFilterError.message}
          requestId={orgFilterError.requestId}
          onRetry={() => {
            if (campusesQuery.error) {
              void campusesQuery.refetch();
            }
            if (departmentsQuery.error) {
              void departmentsQuery.refetch();
            }
          }}
        />
      ) : null}

      {isDateRangeInvalid ? (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-4 py-3 text-[13px] text-[var(--foreground)]">
          <p>
            Period utilization and maintenance spend updates are paused until the date
            order is valid.
          </p>
          <div className="flex items-center gap-2">
            <Button type="button" variant="outline" size="sm" onClick={handleClearDates}>
              Clear dates
            </Button>
          </div>
        </div>
      ) : null}

      <DashboardPolicyBanner
        summary={dashboardQuery.data}
        isFetching={dashboardQuery.isFetching}
        onRefresh={() => void dashboardQuery.refetch()}
      />

      {dashboardError ? (
        <ErrorState
          title="Unable to load operational dashboard"
          message={dashboardError.message}
          requestId={dashboardError.requestId}
          onRetry={() => void dashboardQuery.refetch()}
        />
      ) : null}

      <DashboardKpiSections
        summary={dashboardQuery.data}
        includeRetired={includeRetired}
        isLoading={isLoading}
        can={can}
      />

      {zeroAssetsInView ? (
        <DashboardEmptyAssetNotice
          hasCustomFilters={hasCustomFilters}
          onResetFilters={handleResetFilters}
        />
      ) : null}
    </div>
  );
}
