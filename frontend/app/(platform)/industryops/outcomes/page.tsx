"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  Award,
  Filter,
  Plus,
  RotateCcw,
  Search,
  ShieldAlert,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import {
  canAccessSponsoredProjects,
  canManageCollaborationOutcomes,
  canQueryCompanyOptionsSelector,
  canQueryMouSelector,
  canQueryPatentSelector,
  canQueryPublicationSelector,
  canQueryResearchProjectSelector,
  canReadCollaborationOutcomes,
  filterM66ScopedOrgUnits,
  formatMouOptionLabel,
  formatOutcomeSponsoredProjectOptionLabel,
  formatPatentOptionLabel,
  formatPublicationOptionLabel,
  formatResearchProjectOptionLabel,
  OUTCOME_TYPE_LABELS,
  toPaginatedSearchResult,
} from "@/components/industryops/M66Helpers";
import {
  formatIsoDateShort,
  formatOrgScopeLabel,
} from "@/components/industryops/MouBadges";
import { OutcomeTypeBadge } from "@/components/industryops/OutcomeBadges";
import { OutcomeFormDialog } from "@/components/industryops/OutcomeDialogs";
import { PaginatedSearchSelect } from "@/components/industryops/PaginatedSearchSelect";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, type DataTableColumn } from "@/components/shared/DataTable";
import {
  DateRangePicker,
  type DateRangeValue,
} from "@/components/shared/DateRangePicker";
import { StatCard } from "@/components/shared/StatCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  type CollaborationOutcomeRecord,
  type CollaborationOutcomeType,
  formatCompanyOptionLabel,
  listCollaborationOutcomes,
  listCompanyOptions,
  listIndustryOpsCampuses,
  listIndustryOpsDepartments,
  listMous,
  listSponsoredProjects,
  toIndustryOpsFormError,
} from "@/lib/api/industryops";
import {
  listPatents,
  listPublications,
  listResearchProjects,
  type Patent,
  type Publication,
  type ResearchProjectSummary,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const OUTCOME_TYPES = Object.keys(OUTCOME_TYPE_LABELS) as CollaborationOutcomeType[];

export default function IndustryOpsCollaborationOutcomesPage() {
  const { auth, can, canAny } = useAuth();
  const queryClient = useQueryClient();
  const tenantId = auth?.active_tenant?.id ?? "";
  const membership = auth?.membership ?? null;
  const scopeLevel = membership?.scope_level ?? null;
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);

  const allowed = canReadCollaborationOutcomes(can, canAny, scopeLevel);
  const canWrite = canManageCollaborationOutcomes(can, scopeLevel, writeRestricted);
  const isReadOnlyReviewer = allowed && !can("industryops.outcomes.manage");

  const canPickCompanies = allowed && canQueryCompanyOptionsSelector(canAny);
  const canPickSponsoredProjects = allowed && canAccessSponsoredProjects(can, scopeLevel);
  const canPickMous = allowed && canQueryMouSelector(canAny);
  const canPickResearchProjects = allowed && canQueryResearchProjectSelector(can);
  const canPickPublications = allowed && canQueryPublicationSelector(canAny);
  const canPickPatents = allowed && canQueryPatentSelector(canAny);
  const hasAnyLinkFilter =
    canPickSponsoredProjects ||
    canPickMous ||
    canPickResearchProjects ||
    canPickPublications ||
    canPickPatents;

  const [search, setSearch] = useState("");
  const [outcomeTypeFilter, setOutcomeTypeFilter] = useState<
    "" | CollaborationOutcomeType
  >("");
  const [companyFilter, setCompanyFilter] = useState("");
  const [campusFilter, setCampusFilter] = useState("");
  const [departmentFilter, setDepartmentFilter] = useState("");
  const [dateRange, setDateRange] = useState<DateRangeValue>({ from: "", to: "" });
  const [showLinkFilters, setShowLinkFilters] = useState(false);
  const [sponsoredProjectFilter, setSponsoredProjectFilter] = useState("");
  const [mouFilter, setMouFilter] = useState("");
  const [researchProjectFilter, setResearchProjectFilter] = useState("");
  const [publicationFilter, setPublicationFilter] = useState("");
  const [patentFilter, setPatentFilter] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [createOpen, setCreateOpen] = useState(false);
  const [notice, setNotice] = useState<{ text: string; createdId?: string } | null>(null);

  const invalidDateOrder = Boolean(
    dateRange.from && dateRange.to && dateRange.from > dateRange.to
  );

  const campusesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-outcomes-filter-campuses")
      : ["idle", "industryops-outcomes-filter-campuses"],
    queryFn: listIndustryOpsCampuses,
    enabled: allowed && Boolean(tenantId),
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-outcomes-filter-departments")
      : ["idle", "industryops-outcomes-filter-departments"],
    queryFn: listIndustryOpsDepartments,
    enabled: allowed && Boolean(tenantId),
  });

  const scopedOrg = filterM66ScopedOrgUnits(
    campusesQuery.data ?? [],
    departmentsQuery.data ?? [],
    membership
  );

  const visibleDepartments = campusFilter
    ? scopedOrg.departments.filter((d) => d.campus_id === campusFilter)
    : scopedOrg.departments;

  const outcomesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "industryops-outcomes-list",
          search,
          outcomeTypeFilter,
          companyFilter,
          campusFilter,
          departmentFilter,
          dateRange.from,
          dateRange.to,
          sponsoredProjectFilter,
          mouFilter,
          researchProjectFilter,
          publicationFilter,
          patentFilter,
          page,
          pageSize
        )
      : ["idle", "industryops-outcomes-list"],
    queryFn: () =>
      listCollaborationOutcomes({
        search: search.trim() || undefined,
        outcome_type: outcomeTypeFilter || undefined,
        company_id: companyFilter || undefined,
        campus_id: campusFilter || undefined,
        department_id: departmentFilter || undefined,
        date_from: dateRange.from || undefined,
        date_to: dateRange.to || undefined,
        sponsored_project_id: sponsoredProjectFilter || undefined,
        mou_id: mouFilter || undefined,
        research_project_id: researchProjectFilter || undefined,
        publication_id: publicationFilter || undefined,
        patent_id: patentFilter || undefined,
        page,
        page_size: pageSize,
      }),
    enabled: allowed && Boolean(tenantId) && !invalidDateOrder,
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
              Access Restricted — Collaboration Outcomes
            </h1>
            <p className="text-[14px] text-[var(--muted-foreground)]">
              {scopeLevel === "OWNED_ONLY" ? (
                <>
                  Collaboration Outcomes require <code>TENANT</code>, <code>CAMPUS</code>,
                  or <code>DEPARTMENT</code> organizational scope. Your active membership
                  uses <code>OWNED_ONLY</code> scope and cannot read institutional
                  outcomes.
                </>
              ) : (
                <>
                  Viewing Collaboration Outcomes requires{" "}
                  <code>industryops.outcomes.manage</code> or authorized research/audit
                  dashboard permissions (<code>analytics.dashboard.view</code> with{" "}
                  <code>researchops.publications.verify</code>,{" "}
                  <code>researchops.patents.verify</code>, or{" "}
                  <code>organization.audit.view</code>).
                </>
              )}
            </p>
          </CardContent>
        </Card>
      </div>
    );
  }

  const rows = outcomesQuery.data?.results ?? [];
  const totalCount = outcomesQuery.data?.count ?? 0;
  const researchLinkedOnPage = rows.filter(
    (item) =>
      Boolean(item.research_project_id) ||
      Boolean(item.publication_id) ||
      Boolean(item.patent_id)
  ).length;

  function invalidateOutcomes() {
    if (tenantId) {
      queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "industryops-outcomes-list"),
      });
    }
  }

  function resetFilters() {
    setSearch("");
    setOutcomeTypeFilter("");
    setCompanyFilter("");
    setCampusFilter("");
    setDepartmentFilter("");
    setDateRange({ from: "", to: "" });
    setSponsoredProjectFilter("");
    setMouFilter("");
    setResearchProjectFilter("");
    setPublicationFilter("");
    setPatentFilter("");
    setPage(1);
  }

  const columns: DataTableColumn<CollaborationOutcomeRecord>[] = [
    {
      id: "achieved_date",
      header: "Achieved Date",
      cell: (row) => (
        <span className="whitespace-nowrap font-mono text-[12px] tabular-nums text-[var(--foreground)]">
          {formatIsoDateShort(row.achieved_date)}
        </span>
      ),
    },
    {
      id: "title",
      header: "Outcome Title & Category",
      cell: (row) => (
        <div className="max-w-[300px] space-y-1">
          <Link
            href={`/industryops/outcomes/${row.id}`}
            className="block font-medium text-[var(--primary)] hover:underline"
          >
            {row.title}
          </Link>
          <OutcomeTypeBadge outcomeType={row.outcome_type} />
        </div>
      ),
    },
    {
      id: "partner",
      header: "Partner Company",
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
      id: "links",
      header: "Linked Artifacts (Non-Financial)",
      cell: (row) => {
        const badges: string[] = [];
        if (row.sponsored_project) {
          badges.push(`Sponsorship: ${row.sponsored_project.title}`);
        }
        if (row.mou_reference_number) {
          badges.push(`MoU: ${row.mou_reference_number}`);
        }
        if (row.research_project) {
          badges.push(`Project: ${row.research_project.project_code}`);
        }
        if (row.publication) {
          badges.push("Verified Publication");
        }
        if (row.patent) {
          badges.push("Verified Patent");
        }
        if (badges.length === 0) {
          return (
            <span className="text-[12px] text-[var(--muted-foreground)]">
              Standalone outcome
            </span>
          );
        }
        return (
          <div className="flex max-w-[260px] flex-wrap gap-1">
            {badges.map((tag) => (
              <Badge key={tag} variant="outline" className="text-[11px]">
                {tag}
              </Badge>
            ))}
          </div>
        );
      },
    },
    {
      id: "recorded_by",
      header: "Recorded By",
      cell: (row) => (
        <span className="text-[13px] text-[var(--foreground)]">
          {row.recorded_by_name || row.recorded_by_membership_id}
        </span>
      ),
    },
    {
      id: "actions",
      header: "Detail",
      cell: (row) => (
        <Link
          href={`/industryops/outcomes/${row.id}`}
          className="inline-flex items-center gap-1 rounded-[var(--radius-sm)] border border-[var(--border)] px-2.5 py-1 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
        >
          <span>View</span>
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
              Non-Financial Log & Impact Registry
            </span>
          </div>
          <h1 className="text-[24px] font-semibold leading-8 tracking-[-0.02em] text-[var(--foreground)]">
            Collaboration Outcomes
          </h1>
          <p className="max-w-3xl text-[14px] text-[var(--muted-foreground)]">
            Track verified institutional deliverables, lab setups, consultancies, verified
            joint publications/patents, and aggregate placement conversions without
            financial figures or student PII.
          </p>
        </div>

        {canWrite ? (
          <Button type="button" onClick={() => setCreateOpen(true)}>
            <Plus className="size-4" aria-hidden="true" />
            <span>Record Collaboration Outcome</span>
          </Button>
        ) : null}
      </div>

      {isReadOnlyReviewer ? (
        <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-4 py-2.5 text-[12px] text-[var(--foreground)]">
          <strong>Non-Financial Read-Only Access (M6-PO-10-A3 / A4):</strong> Your role
          grants scoped outcome visibility. Sponsorship amounts, SOW contracts, and write
          actions remain restricted.
        </div>
      ) : null}

      {writeRestricted && can("industryops.outcomes.manage") ? (
        <div className="rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-4 py-2.5 text-[12px] text-[var(--foreground)]">
          Subscription write restriction active (<code>GOV-005</code>): existing outcomes
          remain readable while recording and editing outcomes are paused.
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
                href={`/industryops/outcomes/${notice.createdId}`}
                className="font-medium text-[var(--primary)] underline"
              >
                Open Outcome Record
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
          label="Matching Outcomes"
          value={outcomesQuery.isLoading ? "..." : totalCount}
          helperText="Non-financial log filtered by your scope"
        />
        <StatCard
          label="Loaded Outcomes (Page)"
          value={outcomesQuery.isLoading ? "..." : rows.length}
          helperText="No attachments or financial amounts stored"
        />
        <StatCard
          label="Research / IP Linked (Page)"
          value={outcomesQuery.isLoading ? "..." : researchLinkedOnPage}
          helperText="Connected to projects, publications, or patents"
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
                aria-label="Search collaboration outcomes"
                placeholder="Search title, description, or partner company..."
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setPage(1);
                }}
                className="pl-9"
              />
            </div>

            <Select
              aria-label="Filter by outcome type"
              value={outcomeTypeFilter}
              onChange={(e) => {
                setOutcomeTypeFilter(e.target.value as "" | CollaborationOutcomeType);
                setPage(1);
              }}
            >
              <option value="">All Outcome Types</option>
              {OUTCOME_TYPES.map((typeCode) => (
                <option key={typeCode} value={typeCode}>
                  {OUTCOME_TYPE_LABELS[typeCode]}
                </option>
              ))}
            </Select>

            <Select
              aria-label="Filter by department"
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

          <div className="flex flex-wrap items-end justify-between gap-4">
            <div className="flex flex-wrap items-end gap-3">
              {scopedOrg.campuses.length > 0 ? (
                <div className="space-y-1">
                  <label
                    htmlFor="outcome-filter-campus"
                    className="block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
                  >
                    Campus Scope
                  </label>
                  <Select
                    id="outcome-filter-campus"
                    value={campusFilter}
                    onChange={(e) => {
                      setCampusFilter(e.target.value);
                      setDepartmentFilter("");
                      setPage(1);
                    }}
                    className="w-48"
                  >
                    <option value="">All Campuses</option>
                    {scopedOrg.campuses.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                  </Select>
                </div>
              ) : null}

              {canPickCompanies ? (
                <div className="w-64">
                  <PaginatedSearchSelect
                    id="outcome-filter-company"
                    tenantId={tenantId}
                    queryKeyScope="outcome-filter-company"
                    enabled={canPickCompanies}
                    value={companyFilter}
                    onChange={(next) => {
                      setCompanyFilter(next);
                      setPage(1);
                    }}
                    label="Partner Company"
                    placeholderOption="All Partner Companies"
                    searchLabel="Search partner companies"
                    searchPlaceholder="Type company name..."
                    emptyMessage="No companies available."
                    emptySearchMessage="No matching companies."
                    errorTitle="Unable to load companies"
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
                </div>
              ) : null}

              <DateRangePicker
                value={dateRange}
                onChange={(next) => {
                  setDateRange(next);
                  setPage(1);
                }}
                fromLabel="From Achieved Date"
                toLabel="To Achieved Date"
              />
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {hasAnyLinkFilter ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  aria-expanded={showLinkFilters}
                  onClick={() => setShowLinkFilters((prev) => !prev)}
                >
                  <Filter className="size-3.5" aria-hidden="true" />
                  <span>
                    {showLinkFilters ? "Hide Linked Filters" : "Linked Artifact Filters"}
                  </span>
                </Button>
              ) : null}
              <Button type="button" variant="outline" size="sm" onClick={resetFilters}>
                <RotateCcw className="size-3.5" aria-hidden="true" />
                <span>Reset Filters</span>
              </Button>
            </div>
          </div>

          {showLinkFilters && hasAnyLinkFilter ? (
            <div className="grid grid-cols-1 gap-3 border-t border-[var(--border)] pt-4 md:grid-cols-2 lg:grid-cols-3">
              {canPickSponsoredProjects ? (
                <PaginatedSearchSelect
                  id="outcome-filter-sponsored-project"
                  tenantId={tenantId}
                  queryKeyScope="outcome-filter-sp"
                  enabled={canPickSponsoredProjects}
                  value={sponsoredProjectFilter}
                  onChange={(next) => {
                    setSponsoredProjectFilter(next);
                    setPage(1);
                  }}
                  label="Sponsored Project (Non-Financial)"
                  placeholderOption="All Sponsored Projects"
                  searchLabel="Search sponsored projects"
                  searchPlaceholder="Type sponsorship title..."
                  emptyMessage="No sponsored projects found."
                  emptySearchMessage="No matching sponsored projects."
                  errorTitle="Unable to load sponsored projects"
                  fetchPage={(params) =>
                    listSponsoredProjects({
                      search: params.search,
                      page: params.page,
                      page_size: params.pageSize,
                    })
                  }
                  getOptionId={(sp) => sp.id}
                  getOptionLabel={formatOutcomeSponsoredProjectOptionLabel}
                />
              ) : null}

              {canPickMous ? (
                <PaginatedSearchSelect
                  id="outcome-filter-mou"
                  tenantId={tenantId}
                  queryKeyScope="outcome-filter-mou"
                  enabled={canPickMous}
                  value={mouFilter}
                  onChange={(next) => {
                    setMouFilter(next);
                    setPage(1);
                  }}
                  label="MoU Agreement"
                  placeholderOption="All MoUs"
                  searchLabel="Search MoUs"
                  searchPlaceholder="Type MoU reference..."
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

              {canPickResearchProjects ? (
                <PaginatedSearchSelect<ResearchProjectSummary>
                  id="outcome-filter-research-project"
                  tenantId={tenantId}
                  queryKeyScope="outcome-filter-rp"
                  enabled={canPickResearchProjects}
                  value={researchProjectFilter}
                  onChange={(next) => {
                    setResearchProjectFilter(next);
                    setPage(1);
                  }}
                  label="Research Project"
                  placeholderOption="All Research Projects"
                  searchLabel="Search research projects"
                  searchPlaceholder="Type code or title..."
                  emptyMessage="No research projects found."
                  emptySearchMessage="No matching research projects."
                  errorTitle="Unable to load research projects"
                  fetchPage={(params) =>
                    listResearchProjects({
                      search: params.search,
                      page: params.page,
                      page_size: params.pageSize,
                    }).then(toPaginatedSearchResult)
                  }
                  getOptionId={(rp) => rp.id}
                  getOptionLabel={formatResearchProjectOptionLabel}
                />
              ) : null}

              {canPickPublications ? (
                <PaginatedSearchSelect<Publication>
                  id="outcome-filter-publication"
                  tenantId={tenantId}
                  queryKeyScope="outcome-filter-pub"
                  enabled={canPickPublications}
                  value={publicationFilter}
                  onChange={(next) => {
                    setPublicationFilter(next);
                    setPage(1);
                  }}
                  label="Verified Publication"
                  placeholderOption="All Verified Publications"
                  searchLabel="Search verified publications"
                  searchPlaceholder="Type title or DOI..."
                  emptyMessage="No verified publications."
                  emptySearchMessage="No matching verified publications."
                  errorTitle="Unable to load verified publications"
                  fetchPage={(params) =>
                    listPublications({
                      verification_status: "VERIFIED",
                      search: params.search,
                      page: params.page,
                      page_size: params.pageSize,
                    }).then(toPaginatedSearchResult)
                  }
                  getOptionId={(pub) => pub.id}
                  getOptionLabel={formatPublicationOptionLabel}
                />
              ) : null}

              {canPickPatents ? (
                <PaginatedSearchSelect<Patent>
                  id="outcome-filter-patent"
                  tenantId={tenantId}
                  queryKeyScope="outcome-filter-patent"
                  enabled={canPickPatents}
                  value={patentFilter}
                  onChange={(next) => {
                    setPatentFilter(next);
                    setPage(1);
                  }}
                  label="Verified Patent"
                  placeholderOption="All Verified Patents"
                  searchLabel="Search verified patents"
                  searchPlaceholder="Type title or patent number..."
                  emptyMessage="No verified patents."
                  emptySearchMessage="No matching verified patents."
                  errorTitle="Unable to load verified patents"
                  fetchPage={(params) =>
                    listPatents({
                      verification_status: "VERIFIED",
                      search: params.search,
                      page: params.page,
                      page_size: params.pageSize,
                    }).then(toPaginatedSearchResult)
                  }
                  getOptionId={(pat) => pat.id}
                  getOptionLabel={formatPatentOptionLabel}
                />
              ) : null}
            </div>
          ) : null}
        </CardContent>
      </Card>

      <DataTable
        columns={columns}
        rows={rows}
        getRowKey={(row) => row.id}
        isLoading={outcomesQuery.isLoading}
        error={
          outcomesQuery.isError
            ? toIndustryOpsFormError(
                outcomesQuery.error,
                "Unable to load collaboration outcomes."
              )
            : null
        }
        onRetry={() => outcomesQuery.refetch()}
        emptyTitle="No collaboration outcomes recorded"
        emptyDescription="Record prototypes, lab setups, verified joint IP/publications, consultancies, or aggregate placement conversions."
        emptyIcon={
          <Award className="size-6 text-[var(--muted-foreground)]" aria-hidden="true" />
        }
        pagination={
          outcomesQuery.data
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

      {canWrite ? (
        <OutcomeFormDialog
          open={createOpen}
          auth={auth}
          can={can}
          canAny={canAny}
          outcome={null}
          onClose={() => setCreateOpen(false)}
          onSaved={(saved, message) => {
            setCreateOpen(false);
            setNotice({ text: message, createdId: saved.id });
            invalidateOutcomes();
          }}
        />
      ) : null}
    </div>
  );
}
