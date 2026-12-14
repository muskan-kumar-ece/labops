"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FilterX, Plus, Search, Users } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ResearchOpsFacultyCreateDialog } from "@/components/researchops/ResearchOpsFacultyDialogs";
import { canReadResearchOpsMembers } from "@/components/researchops/ResearchOpsHelpers";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { EmptyState } from "@/components/shared/EmptyState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
  listFacultyProfiles,
} from "@/lib/api/researchops";
import type { FacultyProfileSummary } from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

export default function ResearchOpsFacultyPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const membershipId = auth?.membership?.id ?? "";
  const queryClient = useQueryClient();

  const canView = can("researchops.projects.view") || can("researchops.profiles.manage");
  const canApproveProjects = can("researchops.projects.approve");
  const canManage = can("researchops.profiles.manage") && canReadResearchOpsMembers(can);

  const [campusId, setCampusId] = useState("");
  const [departmentId, setDepartmentId] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [createOpen, setCreateOpen] = useState(false);

  const campusesQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "campuses", "all") : ["idle"],
    queryFn: listAllOrganizationCampuses,
    enabled: Boolean(tenantId && canView),
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "departments", "all") : ["idle"],
    queryFn: listAllOrganizationDepartments,
    enabled: Boolean(tenantId && canView),
  });

  const profilesQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(tenantId, "researchops", "faculty"),
          campusId,
          departmentId,
          search.trim(),
          page,
        ]
      : ["idle"],
    queryFn: () =>
      listFacultyProfiles({
        campus_id: campusId || undefined,
        department_id: departmentId || undefined,
        search: search.trim() || undefined,
        page,
        page_size: 20,
      }),
    enabled: Boolean(tenantId && canView),
  });

  if (!auth?.active_tenant) {
    return (
      <EmptyState
        title="No active institutional workspace"
        description="Switch to an institutional workspace to browse faculty research profiles."
      />
    );
  }

  if (!canView) {
    return (
      <EmptyState
        title="Faculty directory access required"
        description="Your role requires researchops.projects.view or researchops.profiles.manage."
      />
    );
  }

  const campuses = campusesQuery.data ?? [];
  const departments = departmentsQuery.data ?? [];
  const campusMap = new Map(campuses.map((c) => [c.id, c.name]));
  const deptMap = new Map(departments.map((d) => [d.id, d.name]));
  const visibleDepartments = campusId
    ? departments.filter((d) => d.campus_id === campusId)
    : departments;

  const pageData = profilesQuery.data;
  const rows = pageData?.results ?? [];

  const columns: DataTableColumn<FacultyProfileSummary>[] = [
    {
      id: "faculty",
      header: "Faculty Member",
      cell: (row) => (
        <div>
          <Link
            href={`/researchops/faculty/${row.id}`}
            className="font-medium text-[var(--foreground)] underline-offset-2 hover:text-[var(--primary)] hover:underline"
          >
            {row.full_name}
          </Link>
          {row.employee_code ? (
            <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
              {row.employee_code}
            </p>
          ) : null}
        </div>
      ),
    },
    {
      id: "designation",
      header: "Designation & Qualification",
      cell: (row) => (
        <div className="text-[13px]">
          <p className="text-[var(--foreground)]">{row.designation || "—"}</p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            {row.highest_qualification || "—"}
          </p>
        </div>
      ),
    },
    {
      id: "unit",
      header: "Campus / Department",
      cell: (row) => (
        <div className="text-[12px] text-[var(--muted-foreground)]">
          <p className="text-[var(--foreground)]">
            {deptMap.get(row.department_id) ?? row.department_id.slice(0, 8)}
          </p>
          <p>{campusMap.get(row.campus_id) ?? row.campus_id.slice(0, 8)}</p>
        </div>
      ),
    },
    {
      id: "areas",
      header: "Research Areas",
      cell: (row) =>
        row.research_areas.length ? (
          <div className="flex flex-wrap gap-1">
            {row.research_areas.slice(0, 3).map((area) => (
              <Badge key={area} variant="outline">
                {area}
              </Badge>
            ))}
            {row.research_areas.length > 3 ? (
              <Badge variant="neutral">+{row.research_areas.length - 3}</Badge>
            ) : null}
          </div>
        ) : (
          <span className="text-[12px] text-[var(--muted-foreground)]">—</span>
        ),
    },
    {
      id: "orcid",
      header: "ORCID / Scopus",
      cell: (row) => (
        <span className="font-mono text-[12px] text-[var(--muted-foreground)]">
          {row.orcid_id || row.scopus_id || "—"}
        </span>
      ),
    },
  ];

  const hasFilters = Boolean(campusId || departmentId || search.trim());
  const selfProfileVisibleInDirectory = Boolean(
    membershipId && rows.some((r) => r.membership_id === membershipId)
  );
  const showAddFacultyButton =
    canManage && (canApproveProjects || !selfProfileVisibleInDirectory);

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Badge variant="researchops">ResearchOps Directory</Badge>
          <h1 className="mt-2 text-[24px] font-semibold leading-8 tracking-[-0.02em]">
            Faculty Research Profiles
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            1:1 research profiles linked to active institutional staff memberships within
            your scope.
          </p>
        </div>

        {showAddFacultyButton ? (
          <Button onClick={() => setCreateOpen(true)}>
            <Plus className="size-4" aria-hidden="true" />
            <span>Add Faculty Profile</span>
          </Button>
        ) : null}
      </header>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle as="h2" className="text-[14px]">
            Filter Directory
          </CardTitle>
          <CardDescription>
            Filter by campus, department, researcher name, designation, or ORCID.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex flex-wrap items-end gap-3">
            <div className="min-w-[180px] flex-1">
              <label
                htmlFor="fac-filter-campus"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Campus
              </label>
              <Select
                id="fac-filter-campus"
                value={campusId}
                onChange={(e) => {
                  const next = e.target.value;
                  setCampusId(next);
                  if (
                    departmentId &&
                    next &&
                    !departments.some(
                      (d) => d.id === departmentId && d.campus_id === next
                    )
                  ) {
                    setDepartmentId("");
                  }
                  setPage(1);
                }}
              >
                <option value="">All accessible campuses</option>
                {campuses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} ({c.code})
                  </option>
                ))}
              </Select>
            </div>

            <div className="min-w-[180px] flex-1">
              <label
                htmlFor="fac-filter-dept"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Department
              </label>
              <Select
                id="fac-filter-dept"
                value={departmentId}
                onChange={(e) => {
                  setDepartmentId(e.target.value);
                  setPage(1);
                }}
              >
                <option value="">All accessible departments</option>
                {visibleDepartments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} ({d.code})
                  </option>
                ))}
              </Select>
            </div>

            <div className="min-w-[220px] flex-[2]">
              <label
                htmlFor="fac-filter-search"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Search Faculty
              </label>
              <div className="relative">
                <Search
                  className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                  aria-hidden="true"
                />
                <Input
                  id="fac-filter-search"
                  className="pl-9"
                  placeholder="Name, employee code, ORCID, area"
                  value={search}
                  onChange={(e) => {
                    setSearch(e.target.value);
                    setPage(1);
                  }}
                />
              </div>
            </div>

            {hasFilters ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  setCampusId("");
                  setDepartmentId("");
                  setSearch("");
                  setPage(1);
                }}
              >
                <FilterX className="size-3.5" aria-hidden="true" />
                <span>Reset</span>
              </Button>
            ) : null}
          </div>
        </CardContent>
      </Card>

      <DataTable
        columns={columns}
        rows={rows}
        getRowKey={(r) => r.id}
        isLoading={profilesQuery.isLoading}
        error={
          profilesQuery.isError
            ? {
                message:
                  profilesQuery.error instanceof Error
                    ? profilesQuery.error.message
                    : "Unable to load faculty directory.",
                requestId:
                  profilesQuery.error instanceof LabOpsClientError
                    ? profilesQuery.error.requestId
                    : undefined,
              }
            : null
        }
        onRetry={() => void profilesQuery.refetch()}
        emptyIcon={<Users className="size-5" aria-hidden="true" />}
        emptyTitle="No faculty profiles found"
        emptyDescription="Add a faculty research profile or adjust your active campus and department filters."
        pagination={
          pageData
            ? {
                page,
                pageSize: 20,
                totalCount: pageData.count ?? rows.length,
                onPageChange: setPage,
              }
            : undefined
        }
      />

      <ResearchOpsFacultyCreateDialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onSuccess={() => {
          void queryClient.invalidateQueries({
            queryKey: tenantQueryKey(tenantId, "researchops", "faculty"),
          });
          void queryClient.invalidateQueries({
            queryKey: tenantQueryKey(tenantId, "researchops", "members"),
          });
        }}
      />
    </div>
  );
}
