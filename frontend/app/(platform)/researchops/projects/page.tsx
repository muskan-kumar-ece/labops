"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FilterX, FolderKanban, Plus, Search } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  ProjectStatusBadge,
  ProjectTypeBadge,
  formatResearchOpsDate,
} from "@/components/researchops/ResearchOpsBadges";
import { canReadResearchOpsMembers } from "@/components/researchops/ResearchOpsHelpers";
import { ResearchOpsProjectCreateDialog } from "@/components/researchops/ResearchOpsProjectCreateDialog";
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
  listAllResearchOpsMembers,
  listResearchProjects,
} from "@/lib/api/researchops";
import type {
  ResearchProjectStatusEnum,
  ResearchProjectSummary,
  ResearchProjectTypeEnum,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const TYPE_TABS: { value: "" | ResearchProjectTypeEnum; label: string }[] = [
  { value: "", label: "All Projects" },
  { value: "FACULTY_RESEARCH", label: "Faculty Research" },
  { value: "STUDENT_PROJECT", label: "Student Projects" },
  { value: "INNOVATION", label: "Innovation" },
];

const PROJECT_STATUSES: ResearchProjectStatusEnum[] = [
  "DRAFT",
  "PROPOSED",
  "UNDER_REVIEW",
  "APPROVED",
  "IN_PROGRESS",
  "ON_HOLD",
  "COMPLETED",
  "CANCELLED",
  "REJECTED",
];

export default function ResearchOpsProjectsPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();
  const canView = can("researchops.projects.view");
  const canCreate = can("researchops.projects.create");
  const canMembers = canReadResearchOpsMembers(can);

  const [projectType, setProjectType] = useState<"" | ResearchProjectTypeEnum>("");
  const [statusFilter, setStatusFilter] = useState<"" | ResearchProjectStatusEnum>("");
  const [campusId, setCampusId] = useState("");
  const [departmentId, setDepartmentId] = useState("");
  const [piId, setPiId] = useState("");
  const [guideId, setGuideId] = useState("");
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

  const membersQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "members", "all")
      : ["idle"],
    queryFn: () => listAllResearchOpsMembers(),
    enabled: Boolean(tenantId && canView && canMembers),
  });

  const guideCandidatesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "members", "eligible-guides")
      : ["idle"],
    queryFn: () => listAllResearchOpsMembers({ eligible_guide_only: true }),
    enabled: Boolean(tenantId && canView && canMembers),
  });

  const projectsQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(tenantId, "researchops", "projects"),
          projectType,
          statusFilter,
          campusId,
          departmentId,
          piId,
          guideId,
          search.trim(),
          page,
        ]
      : ["idle"],
    queryFn: () =>
      listResearchProjects({
        project_type: projectType || undefined,
        status: statusFilter || undefined,
        campus_id: campusId || undefined,
        department_id: departmentId || undefined,
        principal_investigator_id: piId || undefined,
        guide_id: guideId || undefined,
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
        description="Switch to an institutional tenant to view ResearchOps projects."
      />
    );
  }

  if (!canView) {
    return (
      <EmptyState
        title="Research project access restricted"
        description="Your role requires researchops.projects.view to browse research projects."
      />
    );
  }

  const campuses = campusesQuery.data ?? [];
  const departments = departmentsQuery.data ?? [];
  const visibleDepartments = campusId
    ? departments.filter((d) => d.campus_id === campusId)
    : departments;
  const members = membersQuery.data ?? [];
  const eligibleGuides = guideCandidatesQuery.data ?? [];

  const pageData = projectsQuery.data;
  const rows = pageData?.results ?? [];
  const hasFilters = Boolean(
    projectType ||
    statusFilter ||
    campusId ||
    departmentId ||
    piId ||
    guideId ||
    search.trim()
  );

  const columns: DataTableColumn<ResearchProjectSummary>[] = [
    {
      id: "project",
      header: "Project",
      cell: (row) => (
        <div>
          <Link
            href={`/researchops/projects/${row.id}`}
            className="font-medium text-[var(--foreground)] underline-offset-2 hover:text-[var(--primary)] hover:underline"
          >
            {row.title}
          </Link>
          <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
            {row.project_code}
          </p>
        </div>
      ),
    },
    {
      id: "type_status",
      header: "Category & Status",
      cell: (row) => (
        <div className="flex flex-wrap gap-1.5">
          <ProjectTypeBadge type={row.project_type} />
          <ProjectStatusBadge status={row.status} />
        </div>
      ),
    },
    {
      id: "leads",
      header: "PI & Primary Guide",
      cell: (row) => (
        <div className="text-[12px]">
          <p className="text-[var(--foreground)]">
            PI: {row.principal_investigator_name || "Unassigned"}
          </p>
          <p className="text-[var(--muted-foreground)]">
            Guide: {row.primary_guide_name || "Unassigned"}
          </p>
        </div>
      ),
    },
    {
      id: "timeline",
      header: "Timeline",
      cell: (row) => (
        <div className="text-[12px] text-[var(--muted-foreground)]">
          <p>Start: {formatResearchOpsDate(row.start_date)}</p>
          <p>Target: {formatResearchOpsDate(row.expected_end_date)}</p>
        </div>
      ),
    },
    {
      id: "counts",
      header: "Workspace",
      cell: (row) => (
        <span className="tabular-nums text-[12px] text-[var(--muted-foreground)]">
          {row.active_members_count} members · {row.milestones_count} milestones ·{" "}
          {row.funding_grants_count} grants
        </span>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Badge variant="researchops">ResearchOps Portfolio</Badge>
          <h1 className="mt-2 text-[24px] font-semibold leading-8 tracking-[-0.02em]">
            Research Projects Explorer
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Manage Faculty Research, Student Projects, and Innovation ventures with scoped
            access and milestone tracking.
          </p>
        </div>

        {canCreate ? (
          <Button onClick={() => setCreateOpen(true)}>
            <Plus className="size-4" aria-hidden="true" />
            <span>New Research Project</span>
          </Button>
        ) : null}
      </header>

      <div
        role="tablist"
        aria-label="Project category tabs"
        className="flex flex-wrap gap-2 border-b border-[var(--border)] pb-3"
      >
        {TYPE_TABS.map((tab) => {
          const active = projectType === tab.value;
          return (
            <Button
              key={tab.label}
              type="button"
              role="tab"
              aria-selected={active}
              variant={active ? "primary" : "outline"}
              size="sm"
              onClick={() => {
                setProjectType(tab.value);
                setPage(1);
              }}
            >
              {tab.label}
            </Button>
          );
        })}
      </div>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle as="h2" className="text-[14px]">
            Filter Projects
          </CardTitle>
          <CardDescription>
            Filter by lifecycle stage, campus, department, investigator, guide, or search
            terms.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <label
                htmlFor="proj-filter-status"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Lifecycle Status
              </label>
              <Select
                id="proj-filter-status"
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value as "" | ResearchProjectStatusEnum);
                  setPage(1);
                }}
              >
                <option value="">All statuses</option>
                {PROJECT_STATUSES.map((st) => (
                  <option key={st} value={st}>
                    {st}
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="proj-filter-campus"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Campus
              </label>
              <Select
                id="proj-filter-campus"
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

            <div>
              <label
                htmlFor="proj-filter-dept"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Department
              </label>
              <Select
                id="proj-filter-dept"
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

            {canMembers ? (
              <>
                <div>
                  <label
                    htmlFor="proj-filter-pi"
                    className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
                  >
                    Principal Investigator
                  </label>
                  <Select
                    id="proj-filter-pi"
                    value={piId}
                    onChange={(e) => {
                      setPiId(e.target.value);
                      setPage(1);
                    }}
                  >
                    <option value="">All investigators</option>
                    {members.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.full_name}
                      </option>
                    ))}
                  </Select>
                </div>

                <div>
                  <label
                    htmlFor="proj-filter-guide"
                    className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
                  >
                    Faculty Guide
                  </label>
                  <Select
                    id="proj-filter-guide"
                    value={guideId}
                    onChange={(e) => {
                      setGuideId(e.target.value);
                      setPage(1);
                    }}
                  >
                    <option value="">All faculty guides</option>
                    {eligibleGuides.map((g) => (
                      <option key={g.id} value={g.id}>
                        {g.full_name}
                      </option>
                    ))}
                  </Select>
                </div>
              </>
            ) : null}

            <div>
              <label
                htmlFor="proj-filter-search"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Search Projects
              </label>
              <div className="relative">
                <Search
                  className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                  aria-hidden="true"
                />
                <Input
                  id="proj-filter-search"
                  className="pl-9"
                  placeholder="Code, title, description"
                  value={search}
                  onChange={(e) => {
                    setSearch(e.target.value);
                    setPage(1);
                  }}
                />
              </div>
            </div>
          </div>

          {hasFilters ? (
            <div className="mt-3 flex justify-end">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  setProjectType("");
                  setStatusFilter("");
                  setCampusId("");
                  setDepartmentId("");
                  setPiId("");
                  setGuideId("");
                  setSearch("");
                  setPage(1);
                }}
              >
                <FilterX className="size-3.5" aria-hidden="true" />
                <span>Reset filters</span>
              </Button>
            </div>
          ) : null}
        </CardContent>
      </Card>

      <DataTable
        columns={columns}
        rows={rows}
        getRowKey={(r) => r.id}
        isLoading={projectsQuery.isLoading}
        error={
          projectsQuery.isError
            ? {
                message:
                  projectsQuery.error instanceof Error
                    ? projectsQuery.error.message
                    : "Unable to load research projects.",
                requestId:
                  projectsQuery.error instanceof LabOpsClientError
                    ? projectsQuery.error.requestId
                    : undefined,
              }
            : null
        }
        onRetry={() => void projectsQuery.refetch()}
        emptyIcon={<FolderKanban className="size-5" aria-hidden="true" />}
        emptyTitle="No research projects found"
        emptyDescription="Create a ResearchOps project or adjust your category and scope filters."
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

      <ResearchOpsProjectCreateDialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        defaultProjectType={projectType || undefined}
        onSuccess={() => {
          void queryClient.invalidateQueries({
            queryKey: tenantQueryKey(tenantId, "researchops", "projects"),
          });
          void queryClient.invalidateQueries({
            queryKey: tenantQueryKey(tenantId, "researchops", "dashboard"),
          });
        }}
      />
    </div>
  );
}
