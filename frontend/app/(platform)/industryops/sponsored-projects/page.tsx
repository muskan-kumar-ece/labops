"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  FolderKanban,
  Plus,
  RotateCcw,
  Search,
  ShieldAlert,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import {
  canAccessSponsoredProjects,
  canQueryCompanyOptionsSelector,
  canQueryMouSelector,
  filterM66ScopedOrgUnits,
  formatMouOptionLabel,
  SPONSORED_PROJECT_STATUS_LABELS,
} from "@/components/industryops/M66Helpers";
import {
  formatIsoDateShort,
  formatOrgScopeLabel,
} from "@/components/industryops/MouBadges";
import { PaginatedSearchSelect } from "@/components/industryops/PaginatedSearchSelect";
import {
  SponsoredProjectSowStatusBadge,
  SponsoredProjectStatusBadge,
} from "@/components/industryops/SponsoredProjectBadges";
import { SponsoredProjectCreateDialog } from "@/components/industryops/SponsoredProjectDialogs";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, type DataTableColumn } from "@/components/shared/DataTable";
import { StatCard } from "@/components/shared/StatCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  formatCompanyOptionLabel,
  listCompanyOptions,
  listIndustryOpsCampuses,
  listIndustryOpsDepartments,
  listMous,
  listSponsoredProjects,
  type SponsoredProjectRecord,
  type SponsoredProjectStatus,
  toIndustryOpsFormError,
} from "@/lib/api/industryops";
import { formatPaiseToCurrency } from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

export default function IndustryOpsSponsoredProjectsPage() {
  const { auth, can, canAny } = useAuth();
  const queryClient = useQueryClient();
  const tenantId = auth?.active_tenant?.id ?? "";
  const membership = auth?.membership ?? null;
  const scopeLevel = membership?.scope_level ?? null;
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);

  const allowed = canAccessSponsoredProjects(can, scopeLevel);
  const canPickCompanies = allowed && canQueryCompanyOptionsSelector(canAny);
  const canPickMous = allowed && canQueryMouSelector(canAny);

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<"" | SponsoredProjectStatus>("");
  const [companyFilter, setCompanyFilter] = useState("");
  const [mouFilter, setMouFilter] = useState("");
  const [campusFilter, setCampusFilter] = useState("");
  const [departmentFilter, setDepartmentFilter] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [createOpen, setCreateOpen] = useState(false);
  const [notice, setNotice] = useState<{ text: string; createdId?: string } | null>(null);

  const campusesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-sp-filter-campuses")
      : ["idle", "industryops-sp-filter-campuses"],
    queryFn: listIndustryOpsCampuses,
    enabled: allowed && Boolean(tenantId),
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-sp-filter-departments")
      : ["idle", "industryops-sp-filter-departments"],
    queryFn: listIndustryOpsDepartments,
    enabled: allowed && Boolean(tenantId),
  });

  const { campuses: visibleCampuses, departments: scopedDepartments } =
    filterM66ScopedOrgUnits(
      campusesQuery.data ?? [],
      departmentsQuery.data ?? [],
      membership
    );

  const visibleDepartments = campusFilter
    ? scopedDepartments.filter((d) => d.campus_id === campusFilter)
    : scopedDepartments;

  const projectsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "industryops-sponsored-projects-list",
          search,
          statusFilter,
          companyFilter,
          mouFilter,
          campusFilter,
          departmentFilter,
          page,
          pageSize
        )
      : ["idle", "industryops-sponsored-projects-list"],
    queryFn: () =>
      listSponsoredProjects({
        search: search.trim() || undefined,
        status: statusFilter || undefined,
        company_id: companyFilter || undefined,
        mou_id: mouFilter || undefined,
        campus_id: campusFilter || undefined,
        department_id: departmentFilter || undefined,
        page,
        page_size: pageSize,
      }),
    enabled: allowed && Boolean(tenantId),
  });

  if (!allowed) {
    return (
      <div className="mx-auto max-w-2xl py-8">
        <Card>
          <CardContent className="space-y-3 py-8 text-center">
            <ShieldAlert
              className="mx-auto size-8 text-[var(--destructive)]"
              aria-hidden="true"
            />
            <h1 className="text-[20px] font-semibold text-[var(--foreground)]">
              Access Restricted — Sponsored Projects
            </h1>
            <p className="text-[14px] text-[var(--muted-foreground)]">
              {scopeLevel === "OWNED_ONLY" ? (
                <>
                  Sponsored Projects require <code>TENANT</code>, <code>CAMPUS</code>, or{" "}
                  <code>DEPARTMENT</code> organizational scope. Your active membership is{" "}
                  <code>OWNED_ONLY</code>, so IndustryOps sponsorship workflows are not
                  accessible.
                </>
              ) : (
                <>
                  Your active role does not include{" "}
                  <code>industryops.sponsored_projects.manage</code> permission. Only
                  authorized IndustryOps sponsorship managers can view financial
                  commitments and Statements of Work.
                </>
              )}
            </p>
          </CardContent>
        </Card>
      </div>
    );
  }

  const rows = projectsQuery.data?.results ?? [];
  const totalCount = projectsQuery.data?.count ?? 0;
  const pageValuePaise = rows.reduce(
    (sum, item) => sum + Number(item.sponsorship_amount_paise ?? 0),
    0
  );
  const availableSowCount = rows.filter(
    (item) => item.sow_document?.upload_status === "AVAILABLE"
  ).length;

  function invalidateSponsoredProjects() {
    if (tenantId) {
      queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "industryops-sponsored-projects-list"),
      });
    }
  }

  function resetFilters() {
    setSearch("");
    setStatusFilter("");
    setCompanyFilter("");
    setMouFilter("");
    setCampusFilter("");
    setDepartmentFilter("");
    setPage(1);
  }

  const columns: DataTableColumn<SponsoredProjectRecord>[] = [
    {
      id: "title",
      header: "Sponsored Project & Linked Research",
      cell: (row) => (
        <div className="max-w-[320px] space-y-1">
          <Link
            href={`/industryops/sponsored-projects/${row.id}`}
            className="block font-medium text-[var(--primary)] hover:underline"
          >
            {row.title}
          </Link>
          {row.research_project ? (
            <p className="truncate text-[12px] text-[var(--muted-foreground)]">
              <span className="font-mono text-[var(--foreground)]">
                {row.research_project.project_code}
              </span>{" "}
              · {row.research_project.title}
            </p>
          ) : (
            <p className="text-[12px] text-[var(--muted-foreground)]">
              No linked research project record
            </p>
          )}
        </div>
      ),
    },
    {
      id: "partner",
      header: "Partner Company & MoU",
      cell: (row) => (
        <div className="space-y-0.5">
          <p className="font-medium text-[var(--foreground)]">
            {row.company_name ?? row.company_id}
          </p>
          {row.company_status === "INACTIVE" ? (
            <Badge variant="outline" className="text-[10px]">
              Partner INACTIVE
            </Badge>
          ) : null}
          {row.mou_reference_number ? (
            <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
              MoU: {row.mou_reference_number}
            </p>
          ) : (
            <p className="text-[11px] text-[var(--muted-foreground)]">
              Direct sponsorship
            </p>
          )}
        </div>
      ),
    },
    {
      id: "scope",
      header: "Org Scope",
      cell: (row) => (
        <span className="text-[13px] text-[var(--foreground)]">
          {row.campus_name || row.department_name
            ? formatOrgScopeLabel(row.campus_name, row.department_name)
            : "Institution-wide (Tenant)"}
        </span>
      ),
    },
    {
      id: "commitment",
      header: "Commitment & Timeline",
      cell: (row) => (
        <div className="space-y-0.5">
          <p className="font-medium tabular-nums text-[var(--foreground)]">
            {formatPaiseToCurrency(row.sponsorship_amount_paise)}
          </p>
          <p className="whitespace-nowrap font-mono text-[11px] tabular-nums text-[var(--muted-foreground)]">
            {row.start_date ? formatIsoDateShort(row.start_date) : "Unset"} –{" "}
            {row.end_date ? formatIsoDateShort(row.end_date) : "Open-ended"}
          </p>
        </div>
      ),
    },
    {
      id: "status",
      header: "Status & SOW PDF",
      cell: (row) => (
        <div className="flex flex-col items-start gap-1.5">
          <SponsoredProjectStatusBadge status={row.status} />
          <SponsoredProjectSowStatusBadge sowDocument={row.sow_document} />
        </div>
      ),
    },
    {
      id: "actions",
      header: "Workspace",
      cell: (row) => (
        <Link
          href={`/industryops/sponsored-projects/${row.id}`}
          className="inline-flex items-center gap-1 rounded-[var(--radius-sm)] border border-[var(--border)] px-2.5 py-1 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
        >
          <span>Open</span>
          <ArrowRight className="size-3.5" aria-hidden="true" />
        </Link>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <Badge variant="industryops">IndustryOps</Badge>
            <span className="text-[12px] text-[var(--muted-foreground)]">
              Financial Sponsorships & SOW Vault
            </span>
          </div>
          <h1 className="text-[24px] font-semibold leading-8 tracking-[-0.02em] text-[var(--foreground)]">
            Sponsored Projects
          </h1>
          <p className="max-w-3xl text-[14px] text-[var(--muted-foreground)]">
            Manage corporate sponsorships, 1:1 ResearchOps project bindings, active
            amendments, and isolated Statement of Work (SOW) PDF contracts.
          </p>
        </div>

        {!writeRestricted ? (
          <Button type="button" onClick={() => setCreateOpen(true)}>
            <Plus className="size-4" aria-hidden="true" />
            <span>Create Sponsored Project</span>
          </Button>
        ) : null}
      </div>

      {writeRestricted ? (
        <div className="rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-4 py-2.5 text-[12px] text-[var(--foreground)]">
          Subscription write restriction active (<code>GOV-005</code>): existing sponsored
          projects remain readable while creation, lifecycle updates, and SOW uploads are
          paused.
        </div>
      ) : null}

      {notice ? (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-4 py-2.5 text-[13px] text-[var(--foreground)]"
        >
          <div className="flex flex-wrap items-center gap-3">
            <span>{notice.text}</span>
            {notice.createdId ? (
              <Link
                href={`/industryops/sponsored-projects/${notice.createdId}`}
                className="font-medium text-[var(--primary)] underline"
              >
                Open Sponsored Project Workspace
              </Link>
            ) : null}
          </div>
          <Button type="button" variant="ghost" size="sm" onClick={() => setNotice(null)}>
            Dismiss
          </Button>
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <StatCard
          label="Matching Sponsorships"
          value={projectsQuery.isLoading ? "..." : totalCount}
          helperText="Filtered by your current scope & query"
        />
        <StatCard
          label="Committed Value (Current Page)"
          value={projectsQuery.isLoading ? "..." : formatPaiseToCurrency(pageValuePaise)}
          helperText="Financial visibility restricted by M6-PO-10-A4"
        />
        <StatCard
          label="Verified SOW PDFs (Current Page)"
          value={
            projectsQuery.isLoading ? "..." : `${availableSowCount} / ${rows.length}`
          }
          helperText="Private /sow/* vault isolated from company docs"
        />
      </div>

      <Card>
        <CardContent className="space-y-4 pt-5">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-4">
            <div className="relative lg:col-span-2">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                aria-label="Search sponsored projects"
                placeholder="Search sponsorship title, project code, or partner company..."
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setPage(1);
                }}
                className="pl-9"
              />
            </div>

            <Select
              aria-label="Filter by sponsored project status"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value as "" | SponsoredProjectStatus);
                setPage(1);
              }}
            >
              <option value="">All Statuses</option>
              {(
                Object.keys(SPONSORED_PROJECT_STATUS_LABELS) as SponsoredProjectStatus[]
              ).map((st) => (
                <option key={st} value={st}>
                  {SPONSORED_PROJECT_STATUS_LABELS[st]}
                </option>
              ))}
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
              {visibleDepartments.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name} ({d.code})
                </option>
              ))}
            </Select>
          </div>

          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
            {visibleCampuses.length > 0 ? (
              <div className="space-y-1">
                <label
                  htmlFor="sp-filter-campus"
                  className="block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
                >
                  Campus Scope
                </label>
                <Select
                  id="sp-filter-campus"
                  value={campusFilter}
                  onChange={(e) => {
                    setCampusFilter(e.target.value);
                    setDepartmentFilter("");
                    setPage(1);
                  }}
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

            {canPickCompanies ? (
              <PaginatedSearchSelect
                id="sp-filter-company"
                tenantId={tenantId}
                queryKeyScope="sp-filter-company"
                enabled={canPickCompanies}
                value={companyFilter}
                onChange={(next) => {
                  setCompanyFilter(next);
                  setPage(1);
                }}
                label="Filter by Partner Company"
                placeholderOption="All Partner Companies"
                searchLabel="Search partner companies"
                searchPlaceholder="Type company name..."
                emptyMessage="No companies available."
                emptySearchMessage="No matching companies."
                errorTitle="Unable to load partner companies"
                fetchPage={(params) =>
                  listCompanyOptions({
                    search: params.search,
                    page: params.page,
                    page_size: params.pageSize,
                  })
                }
                getOptionId={(c) => c.id}
                getOptionLabel={formatCompanyOptionLabel}
              />
            ) : null}

            {canPickMous ? (
              <PaginatedSearchSelect
                id="sp-filter-mou"
                tenantId={tenantId}
                queryKeyScope="sp-filter-mou"
                enabled={canPickMous}
                value={mouFilter}
                onChange={(next) => {
                  setMouFilter(next);
                  setPage(1);
                }}
                label="Filter by Supporting MoU"
                placeholderOption="All MoUs"
                searchLabel="Search MoU reference or title"
                searchPlaceholder="Type MoU reference or title..."
                emptyMessage="No MoUs found."
                emptySearchMessage="No matching MoUs."
                errorTitle="Unable to load MoUs"
                fetchPage={(params) =>
                  listMous({
                    search: params.search,
                    page: params.page,
                    page_size: params.pageSize,
                  })
                }
                getOptionId={(m) => m.id}
                getOptionLabel={formatMouOptionLabel}
              />
            ) : null}
          </div>

          <div className="flex justify-end">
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
        isLoading={projectsQuery.isLoading}
        error={
          projectsQuery.isError
            ? toIndustryOpsFormError(
                projectsQuery.error,
                "Unable to load sponsored projects."
              )
            : null
        }
        onRetry={() => projectsQuery.refetch()}
        emptyTitle="No sponsored projects found"
        emptyDescription="Initiate a corporate sponsorship linked to an existing or new ResearchProject."
        emptyIcon={
          <FolderKanban
            className="size-6 text-[var(--muted-foreground)]"
            aria-hidden="true"
          />
        }
        pagination={
          projectsQuery.data
            ? {
                page,
                pageSize,
                totalCount,
                onPageChange: setPage,
                onPageSizeChange: (next) => {
                  setPageSize(next);
                  setPage(1);
                },
              }
            : undefined
        }
      />

      <SponsoredProjectCreateDialog
        open={createOpen}
        auth={auth}
        canAny={canAny}
        onClose={() => setCreateOpen(false)}
        onCreated={(created) => {
          setCreateOpen(false);
          setNotice({
            text: `Sponsored project "${created.title}" created successfully.`,
            createdId: created.id,
          });
          invalidateSponsoredProjects();
        }}
      />
    </div>
  );
}
