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
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { getLabOpsDashboard } from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import { CampusRecord, DepartmentRecord, PaginatedResponse } from "@/lib/auth/types";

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
    queryFn: () =>
      apiFetch<PaginatedResponse<CampusRecord>>("/organization/campuses/?page_size=100"),
    enabled: Boolean(tenantId) && canViewDashboard,
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-dash-departments")
      : ["idle", "labops-dash-departments"],
    queryFn: () =>
      apiFetch<PaginatedResponse<DepartmentRecord>>(
        "/organization/departments/?page_size=100"
      ),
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

  const campuses = campusesQuery.data?.results ?? [];
  const departments = departmentsQuery.data?.results ?? [];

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
        hasCustomFilters={hasCustomFilters}
        onCampusChange={handleCampusChange}
        onDepartmentChange={setDepartmentId}
        onDateRangeChange={setDateRange}
        onToggleIncludeRetired={() => setIncludeRetired((prev) => !prev)}
        onResetFilters={handleResetFilters}
      />

      {isDateRangeInvalid ? (
        <ErrorState
          title="Invalid date range filter"
          message="From Date must be on or before To Date before loading period utilization and maintenance spend."
          onRetry={handleResetFilters}
        />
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
