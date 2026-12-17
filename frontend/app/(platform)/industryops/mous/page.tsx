"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Clock, FileText, Plus, RotateCcw, Search } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import {
  formatIsoDateShort,
  formatOrgScopeLabel,
  MouDaysRemainingBadge,
  MouSignedPdfIndicator,
  MouStatusBadge,
} from "@/components/industryops/MouBadges";
import { MouCreateDialog } from "@/components/industryops/MouDialogs";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { ErrorState } from "@/components/shared/ErrorState";
import { StatCard } from "@/components/shared/StatCard";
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
import { Skeleton } from "@/components/ui/skeleton";
import {
  listCompanies,
  listExpiringMous,
  listIndustryOpsCampuses,
  listMous,
  MouAgreementRecord,
  MouStatus,
  toIndustryOpsFormError,
} from "@/lib/api/industryops";
import { useAuth } from "@/lib/auth/context";

type RegistryViewMode = "all" | "expiring";

function MousRegistryContent() {
  const searchParams = useSearchParams();
  const { auth, canAny } = useAuth();
  const queryClient = useQueryClient();
  const tenantId = auth?.active_tenant?.id ?? "";
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);

  const canView = canAny("industryops.mous.manage", "industryops.companies.view");
  const canManageMous = canAny("industryops.mous.manage") && !writeRestricted;

  const initialMode: RegistryViewMode =
    searchParams?.get("view") === "expiring" ? "expiring" : "all";
  const initialCompany = searchParams?.get("company_id") ?? "";

  const [viewMode, setViewMode] = useState<RegistryViewMode>(initialMode);
  const [expiringDays, setExpiringDays] = useState<number>(60);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<"" | MouStatus>("");
  const [companyFilter, setCompanyFilter] = useState(initialCompany);
  const [campusFilter, setCampusFilter] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const mousQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "industryops-mous-list",
          viewMode,
          expiringDays,
          page,
          pageSize,
          statusFilter,
          companyFilter,
          campusFilter,
          search
        )
      : ["idle", "industryops-mous-list"],
    queryFn: () =>
      viewMode === "expiring"
        ? listExpiringMous({ days: expiringDays, page, page_size: pageSize })
        : listMous({
            page,
            page_size: pageSize,
            status: statusFilter || undefined,
            company_id: companyFilter || undefined,
            campus_id: campusFilter || undefined,
            search: search.trim() || undefined,
          }),
    enabled: Boolean(tenantId && canView),
  });

  const expiringSummaryQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-mous-expiring-summary")
      : ["idle", "industryops-mous-expiring-summary"],
    queryFn: () => listExpiringMous({ days: 60, page: 1, page_size: 1 }),
    enabled: Boolean(tenantId && canView),
  });

  const companiesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-mou-filter-companies")
      : ["idle", "industryops-mou-filter-companies"],
    queryFn: () => listCompanies({ page_size: 100 }),
    enabled: Boolean(tenantId && canView),
  });

  const campusesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-mou-filter-campuses")
      : ["idle", "industryops-mou-filter-campuses"],
    queryFn: () => listIndustryOpsCampuses(),
    enabled: Boolean(tenantId && canView),
  });

  if (auth && !canView) {
    return (
      <ErrorState
        title="Access restricted"
        message="Viewing MoU agreements requires industryops.mous.manage or industryops.companies.view permission."
      />
    );
  }

  const rows = mousQuery.data?.results ?? [];
  const totalCount = mousQuery.data?.count ?? 0;
  const expiring60Count = expiringSummaryQuery.data?.count ?? 0;
  const hasFilters = Boolean(search || statusFilter || companyFilter || campusFilter);

  const queryError = mousQuery.error
    ? toIndustryOpsFormError(mousQuery.error, "Unable to load MoU agreements.")
    : null;

  function refreshMous() {
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-mous-list"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-mous-expiring-summary"),
    });
  }

  const columns: DataTableColumn<MouAgreementRecord>[] = [
    {
      id: "reference",
      header: "MoU Reference & Title",
      cell: (row) => (
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Link
              href={`/industryops/mous/${row.id}`}
              className="font-mono text-[13px] font-semibold text-[var(--primary)] hover:underline"
            >
              {row.reference_number}
            </Link>
            {row.predecessor_mou_id ? (
              <Badge variant="outline">
                Renewed from {row.predecessor_reference_number || "predecessor"}
              </Badge>
            ) : null}
          </div>
          <p className="text-[13px] font-medium text-[var(--foreground)]">{row.title}</p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            Scope: {formatOrgScopeLabel(row.campus_name, row.department_name)}
          </p>
        </div>
      ),
    },
    {
      id: "company",
      header: "Partner Company",
      cell: (row) => (
        <div>
          <Link
            href={`/industryops/companies/${row.company_id}`}
            className="text-[13px] font-medium text-[var(--foreground)] hover:text-[var(--primary)] hover:underline"
          >
            {row.company_name || row.company_id}
          </Link>
          {row.company_status ? (
            <p className="text-[11px] text-[var(--muted-foreground)]">
              Partner status: {row.company_status}
            </p>
          ) : null}
        </div>
      ),
    },
    {
      id: "validity",
      header: "Validity Window",
      cell: (row) => (
        <div className="space-y-1">
          <p className="font-mono text-[12px] tabular-nums text-[var(--foreground)]">
            {formatIsoDateShort(row.start_date)} –{" "}
            {row.end_date ? formatIsoDateShort(row.end_date) : "Open-ended"}
          </p>
          <MouDaysRemainingBadge
            daysRemaining={row.days_remaining}
            status={row.status}
            endDate={row.end_date}
          />
        </div>
      ),
    },
    {
      id: "status",
      header: "Lifecycle & PDF",
      cell: (row) => (
        <div className="space-y-1.5">
          <MouStatusBadge status={row.status} />
          <div>
            <MouSignedPdfIndicator
              signedDocumentId={row.signed_document_id}
              filename={row.signed_document_filename}
            />
          </div>
        </div>
      ),
    },
    {
      id: "actions",
      header: "Workspace",
      align: "right",
      cell: (row) => (
        <Link
          href={`/industryops/mous/${row.id}`}
          className="inline-flex h-8 items-center rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-2.5 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
        >
          Inspect MoU
        </Link>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Badge variant="industryops">IndustryOps Agreements</Badge>
          <h1 className="mt-2 text-[24px] font-semibold leading-8 tracking-[-0.02em]">
            MoU Agreements
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Manage Memoranda of Understanding, D-07 organizational scope, verified signed
            PDFs, renewal lineage, and automated institution-timezone expiry alerts.
          </p>
        </div>

        {canManageMous ? (
          <Button onClick={() => setCreateOpen(true)}>
            <Plus className="size-4" aria-hidden="true" />
            <span>Create Draft MoU</span>
          </Button>
        ) : null}
      </header>

      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <StatCard
          label={
            viewMode === "expiring"
              ? `Expiring / Overdue (${expiringDays}d)`
              : "Scoped MoU Records"
          }
          value={String(totalCount)}
          helperText="Filtered by your D-07 institutional scope"
        />
        <StatCard
          label="60-Day Expiry Horizon"
          value={String(expiring60Count)}
          helperText={`Evaluated in ${auth?.active_tenant?.timezone || "Asia/Kolkata"} (incl. overdue active)`}
        />
        <StatCard
          label="Signed PDF Access (D-02)"
          value={canAny("industryops.mous.manage") ? "Authorized" : "Metadata Only"}
          helperText={
            canAny("industryops.mous.manage")
              ? "May upload & download signed PDFs"
              : "Signed PDF download requires industryops.mous.manage"
          }
        />
      </section>

      {notice ? (
        <div className="rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-4 py-2.5 text-[13px] text-[var(--foreground)]">
          {notice}
        </div>
      ) : null}

      <div
        role="group"
        aria-label="MoU registry mode"
        className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-3"
      >
        <div className="inline-flex flex-wrap items-center gap-1 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] p-1">
          <button
            type="button"
            onClick={() => {
              setViewMode("all");
              setPage(1);
            }}
            aria-pressed={viewMode === "all"}
            className={`inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-sm)] px-3 text-[13px] font-medium transition-colors ${
              viewMode === "all"
                ? "bg-[var(--card)] text-[var(--foreground)] shadow-xs"
                : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
            }`}
          >
            <FileText className="size-3.5" aria-hidden="true" />
            <span>All Agreements</span>
          </button>
          <button
            type="button"
            onClick={() => {
              setViewMode("expiring");
              setPage(1);
            }}
            aria-pressed={viewMode === "expiring"}
            className={`inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-sm)] px-3 text-[13px] font-medium transition-colors ${
              viewMode === "expiring"
                ? "bg-[var(--card)] text-[var(--foreground)] shadow-xs"
                : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
            }`}
          >
            <Clock className="size-3.5" aria-hidden="true" />
            <span>Expiring &amp; Overdue Horizon ({expiring60Count})</span>
          </button>
        </div>

        {viewMode === "expiring" ? (
          <div className="flex flex-wrap items-center gap-2">
            {[7, 30, 60].map((preset) => (
              <Button
                key={preset}
                size="sm"
                variant={expiringDays === preset ? "primary" : "outline"}
                onClick={() => {
                  setExpiringDays(preset);
                  setPage(1);
                }}
              >
                {preset} days
              </Button>
            ))}
            <label
              htmlFor="mou-expiring-days"
              className="ml-1 text-[12px] font-medium text-[var(--muted-foreground)]"
            >
              Days:
            </label>
            <Input
              id="mou-expiring-days"
              type="number"
              min={0}
              max={3650}
              value={expiringDays}
              onChange={(e) => {
                const parsed = Number.parseInt(e.target.value, 10);
                setExpiringDays(Number.isFinite(parsed) && parsed >= 0 ? parsed : 0);
                setPage(1);
              }}
              className="h-8 w-24"
            />
          </div>
        ) : null}
      </div>

      {viewMode === "all" ? (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle as="h2" className="text-[14px]">
              Filter MoU Agreements
            </CardTitle>
            <CardDescription>
              Filter by reference number, title, partner company, lifecycle state, or
              campus scope.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="flex flex-wrap items-end gap-3">
              <div className="min-w-[200px] flex-1">
                <label
                  htmlFor="mou-search"
                  className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
                >
                  Search Reference or Title
                </label>
                <div className="relative">
                  <Search
                    className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                    aria-hidden="true"
                  />
                  <Input
                    id="mou-search"
                    value={search}
                    onChange={(e) => {
                      setSearch(e.target.value);
                      setPage(1);
                    }}
                    placeholder="Reference number, title, partner..."
                    className="pl-9"
                  />
                </div>
              </div>

              <div className="w-44">
                <label
                  htmlFor="mou-filter-status"
                  className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
                >
                  Status
                </label>
                <Select
                  id="mou-filter-status"
                  value={statusFilter}
                  onChange={(e) => {
                    setStatusFilter(e.target.value as "" | MouStatus);
                    setPage(1);
                  }}
                >
                  <option value="">All statuses</option>
                  <option value="DRAFT">Draft</option>
                  <option value="ACTIVE">Active</option>
                  <option value="EXPIRING_SOON">Expiring Soon</option>
                  <option value="EXPIRED">Expired</option>
                  <option value="RENEWED">Renewed</option>
                  <option value="TERMINATED">Terminated</option>
                </Select>
              </div>

              <div className="w-48">
                <label
                  htmlFor="mou-filter-company"
                  className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
                >
                  Partner Company
                </label>
                <Select
                  id="mou-filter-company"
                  value={companyFilter}
                  onChange={(e) => {
                    setCompanyFilter(e.target.value);
                    setPage(1);
                  }}
                >
                  <option value="">All companies</option>
                  {(companiesQuery.data?.results ?? []).map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </Select>
              </div>

              <div className="w-44">
                <label
                  htmlFor="mou-filter-campus"
                  className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
                >
                  Campus Scope
                </label>
                <Select
                  id="mou-filter-campus"
                  value={campusFilter}
                  onChange={(e) => {
                    setCampusFilter(e.target.value);
                    setPage(1);
                  }}
                >
                  <option value="">All accessible</option>
                  {(campusesQuery.data ?? []).map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </Select>
              </div>

              {hasFilters ? (
                <Button
                  variant="outline"
                  onClick={() => {
                    setSearch("");
                    setStatusFilter("");
                    setCompanyFilter("");
                    setCampusFilter("");
                    setPage(1);
                  }}
                >
                  <RotateCcw className="size-3.5" aria-hidden="true" />
                  <span>Clear</span>
                </Button>
              ) : null}
            </div>
          </CardContent>
        </Card>
      ) : null}

      <DataTable
        columns={columns}
        rows={rows}
        getRowKey={(row) => row.id}
        isLoading={mousQuery.isLoading}
        error={queryError}
        onRetry={() => void mousQuery.refetch()}
        emptyTitle={
          viewMode === "expiring"
            ? "No MoUs expiring within horizon"
            : "No MoU agreements found"
        }
        emptyDescription={
          viewMode === "expiring"
            ? `No ACTIVE or EXPIRING_SOON agreements within your scope have an end date on or before ${expiringDays} day(s) from today.`
            : hasFilters
              ? "Adjust your search or filter selections to view matching MoU agreements."
              : "Create your first DRAFT MoU agreement to track signed PDFs, validity windows, and renewals."
        }
        emptyIcon={
          <FileText
            className="size-6 text-[var(--muted-foreground)]"
            aria-hidden="true"
          />
        }
        pagination={{
          page,
          pageSize,
          totalCount,
          onPageChange: setPage,
          onPageSizeChange: (next) => {
            setPageSize(next);
            setPage(1);
          },
        }}
      />

      <MouCreateDialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        tenantId={tenantId}
        membership={auth?.membership}
        defaultCompanyId={companyFilter || undefined}
        onCreated={(saved) => {
          setCreateOpen(false);
          setNotice(
            `Draft MoU '${saved.reference_number}' registered. Attach a signed PDF to activate.`
          );
          refreshMous();
        }}
      />
    </div>
  );
}

export default function IndustryOpsMousPage() {
  return (
    <Suspense
      fallback={
        <div className="space-y-4">
          <Skeleton className="h-12 w-64" />
          <Skeleton className="h-28 w-full" />
          <Skeleton className="h-64 w-full" />
        </div>
      }
    >
      <MousRegistryContent />
    </Suspense>
  );
}
