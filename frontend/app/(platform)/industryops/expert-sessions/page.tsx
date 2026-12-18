"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, Pencil, Plus, Presentation, RotateCcw, Search } from "lucide-react";
import { Suspense, useState } from "react";

import {
  ExpertSessionStatusBadge,
  SessionAttendeeCountCell,
} from "@/components/industryops/ExpertSessionBadges";
import {
  ExpertSessionFormDialog,
  ExpertSessionReadOnlyDetailDialog,
} from "@/components/industryops/ExpertSessionDialogs";
import { formatOrgScopeLabel } from "@/components/industryops/MouBadges";
import {
  filterVisitSessionScopedDepartments,
  formatTenantLocalDateTime,
  isVisitSessionSelfOnlyActor,
  resolveSafeTimeZone,
} from "@/components/industryops/VisitSessionTime";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import {
  DateRangePicker,
  type DateRangeValue,
} from "@/components/shared/DateRangePicker";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  ExpertSessionRecord,
  ExpertSessionStatus,
  listCompanyOptions,
  listExpertSessions,
  listIndustryOpsCampuses,
  listIndustryOpsDepartments,
  toIndustryOpsFormError,
} from "@/lib/api/industryops";
import { useAuth } from "@/lib/auth/context";

function ExpertSessionsWorkspaceContent() {
  const { auth, canAny } = useAuth();
  const queryClient = useQueryClient();
  const tenantId = auth?.active_tenant?.id ?? "";
  const membership = auth?.membership ?? null;
  const tenantTz = resolveSafeTimeZone(auth?.active_tenant?.timezone);
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);

  const canView = canAny(
    "industryops.visits.manage",
    "industryops.companies.manage",
    "industryops.companies.view"
  );
  const hasWritePerm = canAny(
    "industryops.visits.manage",
    "industryops.companies.manage"
  );
  const canWrite = hasWritePerm && !writeRestricted;
  const selfOnly = isVisitSessionSelfOnlyActor(auth);

  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<"" | ExpertSessionStatus>("");
  const [companyFilter, setCompanyFilter] = useState("");
  const [campusFilter, setCampusFilter] = useState("");
  const [departmentFilter, setDepartmentFilter] = useState("");
  const [dateRange, setDateRange] = useState<DateRangeValue>({ from: "", to: "" });

  const [createOpen, setCreateOpen] = useState(false);
  const [editingSession, setEditingSession] = useState<ExpertSessionRecord | null>(null);
  const [viewingSession, setViewingSession] = useState<ExpertSessionRecord | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const invalidDateOrder = Boolean(
    dateRange.from && dateRange.to && dateRange.from > dateRange.to
  );

  const sessionsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "industryops-expert-sessions-list",
          page,
          pageSize,
          search,
          statusFilter,
          companyFilter,
          campusFilter,
          departmentFilter,
          dateRange.from,
          dateRange.to
        )
      : ["idle", "industryops-expert-sessions-list"],
    queryFn: () =>
      listExpertSessions({
        page,
        page_size: pageSize,
        search: search.trim() || undefined,
        status: statusFilter || undefined,
        company_id: companyFilter || undefined,
        campus_id: campusFilter || undefined,
        department_id: departmentFilter || undefined,
        date_from: dateRange.from || undefined,
        date_to: dateRange.to || undefined,
      }),
    enabled: Boolean(tenantId && canView && !invalidDateOrder),
  });

  const companiesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-company-options-sessions-filter")
      : ["idle", "industryops-company-options-sessions-filter"],
    queryFn: () => listCompanyOptions({ page_size: 100 }),
    enabled: Boolean(tenantId && canView),
  });

  const campusesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-sessions-campuses")
      : ["idle", "industryops-sessions-campuses"],
    queryFn: listIndustryOpsCampuses,
    enabled: Boolean(tenantId && canView),
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-sessions-departments")
      : ["idle", "industryops-sessions-departments"],
    queryFn: listIndustryOpsDepartments,
    enabled: Boolean(tenantId && canView),
  });

  if (!canView) {
    return (
      <Card>
        <CardContent className="space-y-2 py-8">
          <h1 className="text-[20px] font-semibold text-[var(--foreground)]">
            Industry Expert Sessions
          </h1>
          <p className="text-[13px] text-[var(--muted-foreground)]">
            Viewing expert sessions requires <code>industryops.visits.manage</code>,{" "}
            <code>industryops.companies.manage</code>, or{" "}
            <code>industryops.companies.view</code> permission.
          </p>
        </CardContent>
      </Card>
    );
  }

  const scopedDepartments = filterVisitSessionScopedDepartments(
    departmentsQuery.data ?? [],
    membership
  ).filter((d) => !campusFilter || d.campus_id === campusFilter);

  const allowedCampusIds =
    membership && membership.scope_level !== "TENANT"
      ? new Set(
          membership.scoped_campus_ids.length > 0
            ? membership.scoped_campus_ids
            : membership.primary_campus_id
              ? [membership.primary_campus_id]
              : []
        )
      : null;

  const visibleCampuses = (campusesQuery.data ?? []).filter(
    (c) => !allowedCampusIds || allowedCampusIds.size === 0 || allowedCampusIds.has(c.id)
  );

  function invalidateSessions() {
    if (tenantId) {
      queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "industryops-expert-sessions-list"),
      });
    }
  }

  function resetFilters() {
    setSearch("");
    setStatusFilter("");
    setCompanyFilter("");
    setCampusFilter("");
    setDepartmentFilter("");
    setDateRange({ from: "", to: "" });
    setPage(1);
  }

  const columns: DataTableColumn<ExpertSessionRecord>[] = [
    {
      id: "session_date",
      header: `Session Time (${tenantTz})`,
      cell: (row) => (
        <span className="whitespace-nowrap font-mono text-[12px] tabular-nums text-[var(--foreground)]">
          {formatTenantLocalDateTime(row.session_date, tenantTz)}
        </span>
      ),
    },
    {
      id: "company",
      header: "Partner Company",
      cell: (row) => (
        <div className="space-y-0.5">
          <p className="font-medium text-[var(--foreground)]">
            {row.company_name ?? row.company_id}
          </p>
          {row.company_status === "INACTIVE" ? (
            <span className="text-[11px] text-[var(--muted-foreground)]">
              Partner archived (INACTIVE)
            </span>
          ) : null}
        </div>
      ),
    },
    {
      id: "topic_speaker",
      header: "Topic & Speaker",
      cell: (row) => (
        <div className="max-w-[300px] space-y-0.5">
          <p className="truncate font-medium text-[var(--foreground)]" title={row.topic}>
            {row.topic}
          </p>
          <p className="truncate text-[12px] text-[var(--muted-foreground)]">
            {row.speaker_name}
            {row.speaker_designation ? ` · ${row.speaker_designation}` : ""}
          </p>
        </div>
      ),
    },
    {
      id: "coordinator",
      header: "Coordinator",
      cell: (row) => (
        <div className="space-y-0.5">
          <p className="text-[var(--foreground)]">
            {row.coordinator_name ?? row.coordinator_membership_id}
          </p>
          {row.coordinator_employee_code ? (
            <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
              {row.coordinator_employee_code}
            </p>
          ) : null}
        </div>
      ),
    },
    {
      id: "org_scope",
      header: "Hosting Unit",
      cell: (row) => (
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {formatOrgScopeLabel(row.campus_name, row.department_name)}
        </span>
      ),
    },
    {
      id: "attendees",
      header: "Attendees",
      cell: (row) => <SessionAttendeeCountCell count={row.attendee_count} />,
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => <ExpertSessionStatusBadge status={row.status} />,
    },
    {
      id: "actions",
      header: "Actions",
      className: "text-right",
      cell: (row) => (
        <div className="flex flex-wrap justify-end gap-1.5">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => setViewingSession(row)}
          >
            <Eye className="size-3.5" aria-hidden="true" />
            <span>View</span>
          </Button>
          {canWrite && row.status === "SCHEDULED" ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setEditingSession(row)}
            >
              <Pencil className="size-3.5" aria-hidden="true" />
              <span>Manage</span>
            </Button>
          ) : null}
          {canWrite && row.status === "COMPLETED" ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setEditingSession(row)}
            >
              <Pencil className="size-3.5" aria-hidden="true" />
              <span>Correct</span>
            </Button>
          ) : null}
          {row.status === "CANCELLED" ? <Badge variant="neutral">Terminal</Badge> : null}
        </div>
      ),
    },
  ];

  const rows = sessionsQuery.data?.results ?? [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="industryops">Module: IndustryOps</Badge>
            <Badge variant="outline">Tenant TZ: {tenantTz}</Badge>
            {selfOnly ? <Badge variant="outline">Self-Coordinated Scope</Badge> : null}
          </div>
          <h1 className="text-[24px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
            Industry Expert Sessions
          </h1>
          <p className="text-[13px] text-[var(--muted-foreground)]">
            Coordinate partner guest talks and backfill completed sessions using explicit{" "}
            {tenantTz} timestamps without external speaker logins, file uploads, or
            student PII.
          </p>
        </div>

        {canWrite ? (
          <Button type="button" onClick={() => setCreateOpen(true)}>
            <Plus className="size-4" aria-hidden="true" />
            <span>Log / Schedule Session</span>
          </Button>
        ) : null}
      </div>

      {writeRestricted && hasWritePerm ? (
        <div className="rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-4 py-2.5 text-[12px] text-[var(--foreground)]">
          Subscription write restriction active (`GOV-005`): existing expert sessions
          remain readable while scheduling, transitions, and corrections are paused.
        </div>
      ) : null}

      {notice ? (
        <div
          role="status"
          className="flex items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-4 py-2.5 text-[13px] text-[var(--foreground)]"
        >
          <span>{notice}</span>
          <Button type="button" variant="ghost" size="sm" onClick={() => setNotice(null)}>
            Dismiss
          </Button>
        </div>
      ) : null}

      <Card>
        <CardContent className="space-y-4 pt-5">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-5">
            <div className="relative lg:col-span-2">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                aria-label="Search expert sessions"
                placeholder="Search topic, speaker, designation, or partner..."
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setPage(1);
                }}
                className="pl-9"
              />
            </div>

            <Select
              aria-label="Filter by partner company"
              value={companyFilter}
              onChange={(e) => {
                setCompanyFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All Partner Companies</option>
              {(companiesQuery.data?.results ?? []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </Select>

            <Select
              aria-label="Filter by session status"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value as "" | ExpertSessionStatus);
                setPage(1);
              }}
            >
              <option value="">All Statuses</option>
              <option value="SCHEDULED">Scheduled</option>
              <option value="COMPLETED">Completed</option>
              <option value="CANCELLED">Cancelled</option>
            </Select>

            <Select
              aria-label="Filter by hosting department"
              value={departmentFilter}
              onChange={(e) => {
                setDepartmentFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All Departments</option>
              {scopedDepartments.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name} ({d.code})
                </option>
              ))}
            </Select>
          </div>

          <div className="flex flex-wrap items-end justify-between gap-3">
            <div className="flex flex-wrap items-end gap-3">
              {visibleCampuses.length > 0 ? (
                <div className="space-y-1">
                  <label
                    htmlFor="session-filter-campus"
                    className="block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
                  >
                    Campus
                  </label>
                  <Select
                    id="session-filter-campus"
                    value={campusFilter}
                    onChange={(e) => {
                      setCampusFilter(e.target.value);
                      setDepartmentFilter("");
                      setPage(1);
                    }}
                    className="w-48"
                  >
                    <option value="">All Campuses</option>
                    {visibleCampuses.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                  </Select>
                </div>
              ) : null}

              <DateRangePicker
                value={dateRange}
                onChange={(next) => {
                  setDateRange(next);
                  setPage(1);
                }}
                fromLabel={`From (${tenantTz})`}
                toLabel={`To (${tenantTz})`}
              />
            </div>

            <Button type="button" variant="outline" size="sm" onClick={resetFilters}>
              <RotateCcw className="size-3.5" aria-hidden="true" />
              <span>Reset Filters</span>
            </Button>
          </div>
        </CardContent>
      </Card>

      <DataTable
        columns={columns}
        rows={rows}
        getRowKey={(row) => row.id}
        isLoading={sessionsQuery.isLoading}
        error={
          sessionsQuery.isError
            ? toIndustryOpsFormError(
                sessionsQuery.error,
                "Unable to load expert sessions."
              )
            : null
        }
        onRetry={() => sessionsQuery.refetch()}
        emptyTitle="No expert sessions recorded"
        emptyDescription="Schedule an upcoming expert session or record a completed session with explicit attendee counts."
        emptyIcon={
          <Presentation
            className="size-6 text-[var(--muted-foreground)]"
            aria-hidden="true"
          />
        }
        pagination={
          sessionsQuery.data
            ? {
                page,
                pageSize,
                totalCount: sessionsQuery.data.count,
                onPageChange: setPage,
                onPageSizeChange: (next) => {
                  setPageSize(next);
                  setPage(1);
                },
              }
            : undefined
        }
      />

      <ExpertSessionFormDialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        auth={auth}
        session={null}
        onSaved={(_saved, message) => {
          setCreateOpen(false);
          setNotice(message);
          invalidateSessions();
        }}
      />

      <ExpertSessionFormDialog
        open={Boolean(editingSession)}
        onClose={() => setEditingSession(null)}
        auth={auth}
        session={editingSession}
        onSaved={(_saved, message) => {
          setEditingSession(null);
          setNotice(message);
          invalidateSessions();
        }}
      />

      <ExpertSessionReadOnlyDetailDialog
        session={viewingSession}
        timeZone={tenantTz}
        onClose={() => setViewingSession(null)}
      />
    </div>
  );
}

export default function IndustryOpsExpertSessionsPage() {
  return (
    <Suspense
      fallback={
        <div className="space-y-4">
          <Skeleton className="h-10 w-64" />
          <Skeleton className="h-48 w-full" />
        </div>
      }
    >
      <ExpertSessionsWorkspaceContent />
    </Suspense>
  );
}
