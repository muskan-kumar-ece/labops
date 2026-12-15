"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, ExternalLink, Plus, RotateCcw, Search } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import {
  CompanyStatusBadge,
  QuotaUsageStrip,
  formatSafeHttpUrl,
} from "@/components/industryops/CompanyBadges";
import {
  CompanyFormDialog,
  CompanyStatusTransitionDialog,
} from "@/components/industryops/CompanyDialogs";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { ErrorState } from "@/components/shared/ErrorState";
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
import {
  CompanyRecord,
  CompanyStatus,
  getCompanyQuota,
  listCompanies,
  toIndustryOpsFormError,
} from "@/lib/api/industryops";
import { useAuth } from "@/lib/auth/context";

export default function IndustryOpsCompaniesPage() {
  const { auth, canAny } = useAuth();
  const queryClient = useQueryClient();
  const tenantId = auth?.active_tenant?.id ?? "";
  const membershipId = auth?.membership?.id ?? "";
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);

  const canView = canAny("industryops.companies.view", "industryops.companies.manage");
  const canManage = canAny("industryops.companies.manage") && !writeRestricted;

  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<"" | CompanyStatus>("");
  const [sectorFilter, setSectorFilter] = useState("");

  const [formOpen, setFormOpen] = useState(false);
  const [editingCompany, setEditingCompany] = useState<CompanyRecord | null>(null);
  const [transitionTarget, setTransitionTarget] = useState<{
    company: CompanyRecord;
    targetStatus: CompanyStatus;
  } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const quotaQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-company-quota")
      : ["idle", "industryops-company-quota"],
    queryFn: () => getCompanyQuota(),
    enabled: Boolean(tenantId && canView),
  });

  const companiesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "industryops-companies",
          page,
          pageSize,
          statusFilter,
          sectorFilter,
          search
        )
      : ["idle", "industryops-companies"],
    queryFn: () =>
      listCompanies({
        page,
        page_size: pageSize,
        status: statusFilter || undefined,
        industry_sector: sectorFilter.trim() || undefined,
        search: search.trim() || undefined,
      }),
    enabled: Boolean(tenantId && canView),
  });

  function refreshPortfolio() {
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-companies"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-company-quota"),
    });
  }

  if (auth && !canView) {
    return (
      <div className="space-y-6">
        <header>
          <Badge variant="industryops">IndustryOps Portfolio</Badge>
          <h1 className="mt-2 text-[24px] font-semibold leading-8 tracking-[-0.02em]">
            Partner Companies
          </h1>
        </header>
        <ErrorState
          title="Access restricted"
          message="Your assigned role does not include industryops.companies.view permission."
        />
      </div>
    );
  }

  const rows = companiesQuery.data?.results ?? [];
  const totalCount = companiesQuery.data?.count ?? 0;
  const queryError = companiesQuery.error
    ? toIndustryOpsFormError(companiesQuery.error, "Unable to load partner companies.")
    : null;

  const hasFilters = Boolean(search.trim() || statusFilter || sectorFilter.trim());

  const columns: DataTableColumn<CompanyRecord>[] = [
    {
      id: "name",
      header: "Partner Company",
      cell: (row) => {
        const safeWebsite = formatSafeHttpUrl(row.website);
        return (
          <div>
            <Link
              href={`/industryops/companies/${row.id}`}
              className="font-semibold text-[var(--primary)] hover:underline"
            >
              {row.name}
            </Link>
            <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[12px] text-[var(--muted-foreground)]">
              <span>{row.city || "Location unspecified"}</span>
              {safeWebsite ? (
                <a
                  href={safeWebsite}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 hover:text-[var(--foreground)] hover:underline"
                >
                  <span>Website</span>
                  <ExternalLink className="size-3" aria-hidden="true" />
                </a>
              ) : null}
            </div>
          </div>
        );
      },
    },
    {
      id: "sector",
      header: "Sector",
      cell: (row) => (
        <span className="text-[13px] text-[var(--foreground)]">
          {row.industry_sector || "—"}
        </span>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => <CompanyStatusBadge status={row.status} />,
    },
    {
      id: "primary_contact",
      header: "Primary Contact",
      cell: (row) =>
        row.primary_contact_name ? (
          <div>
            <p className="text-[13px] font-medium text-[var(--foreground)]">
              {row.primary_contact_name}
            </p>
            <p className="text-[11px] text-[var(--muted-foreground)]">
              {row.primary_contact_designation || "Primary B2B Contact"}
            </p>
          </div>
        ) : (
          <span className="text-[12px] text-[var(--muted-foreground)]">
            {row.active_contacts_count > 0
              ? `${row.active_contacts_count} active (no primary)`
              : "No contacts"}
          </span>
        ),
    },
    {
      id: "owner",
      header: "Owner & Activity",
      cell: (row) => (
        <div>
          <p className="text-[13px] text-[var(--foreground)]">
            {row.owner_name || "Tenant-wide"}
          </p>
          <p className="font-mono text-[11px] tabular-nums text-[var(--muted-foreground)]">
            {row.contacts_count} contacts · {row.interactions_count} logs ·{" "}
            {row.documents_count} docs
          </p>
        </div>
      ),
    },
    {
      id: "actions",
      header: "Actions",
      align: "right",
      cell: (row) => (
        <div className="flex flex-wrap items-center justify-end gap-1.5">
          <Link
            href={`/industryops/companies/${row.id}`}
            className="inline-flex h-8 items-center rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-2.5 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
          >
            Workspace
          </Link>
          {canManage ? (
            row.status === "INACTIVE" ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() =>
                  setTransitionTarget({ company: row, targetStatus: "ACTIVE" })
                }
              >
                Reactivate
              </Button>
            ) : (
              <Button
                size="sm"
                variant="outline"
                onClick={() =>
                  setTransitionTarget({ company: row, targetStatus: "INACTIVE" })
                }
              >
                Deactivate
              </Button>
            )
          ) : null}
        </div>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Badge variant="industryops">IndustryOps Portfolio</Badge>
          <h1 className="mt-2 text-[24px] font-semibold leading-8 tracking-[-0.02em]">
            Partner Companies
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Manage corporate partners, non-login institutional contacts, interaction logs,
            and private documents under tenant capacity limits.
          </p>
        </div>

        {canManage ? (
          <Button
            onClick={() => {
              setEditingCompany(null);
              setFormOpen(true);
            }}
          >
            <Plus className="size-4" aria-hidden="true" />
            <span>Register Company</span>
          </Button>
        ) : null}
      </header>

      <QuotaUsageStrip quota={quotaQuery.data} isLoading={quotaQuery.isLoading} />

      {notice ? (
        <div className="rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-4 py-2.5 text-[13px] text-[var(--foreground)]">
          {notice}
        </div>
      ) : null}

      <Card>
        <CardHeader className="pb-3">
          <CardTitle as="h2" className="text-[14px]">
            Filter Partner Directory
          </CardTitle>
          <CardDescription>
            Filter by partner name, city, industry sector, or lifecycle status.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex flex-wrap items-end gap-3">
            <div className="min-w-[220px] flex-1">
              <label
                htmlFor="comp-search"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Search Partner or City
              </label>
              <div className="relative">
                <Search
                  className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                  aria-hidden="true"
                />
                <Input
                  id="comp-search"
                  value={search}
                  onChange={(e) => {
                    setSearch(e.target.value);
                    setPage(1);
                  }}
                  placeholder="Company name, sector, or city..."
                  className="pl-9"
                />
              </div>
            </div>

            <div className="w-44">
              <label
                htmlFor="comp-filter-status"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Status
              </label>
              <Select
                id="comp-filter-status"
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value as "" | CompanyStatus);
                  setPage(1);
                }}
              >
                <option value="">All statuses</option>
                <option value="ACTIVE">Active</option>
                <option value="PROSPECT">Prospect</option>
                <option value="INACTIVE">Inactive</option>
              </Select>
            </div>

            <div className="w-48">
              <label
                htmlFor="comp-filter-sector"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Industry Sector
              </label>
              <Input
                id="comp-filter-sector"
                value={sectorFilter}
                onChange={(e) => {
                  setSectorFilter(e.target.value);
                  setPage(1);
                }}
                placeholder="e.g., Semiconductors"
              />
            </div>

            {hasFilters ? (
              <Button
                variant="outline"
                onClick={() => {
                  setSearch("");
                  setStatusFilter("");
                  setSectorFilter("");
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

      <DataTable
        columns={columns}
        rows={rows}
        getRowKey={(row) => row.id}
        isLoading={companiesQuery.isLoading}
        error={queryError}
        onRetry={() => void companiesQuery.refetch()}
        emptyTitle="No partner companies matched"
        emptyDescription={
          hasFilters
            ? "Adjust or clear the search filters to inspect your institutional partner directory."
            : "Register your first industry partner to coordinate contacts, engagement logs, and agreements."
        }
        emptyIcon={
          <Building2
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

      <CompanyFormDialog
        open={formOpen}
        onClose={() => setFormOpen(false)}
        tenantId={tenantId}
        company={editingCompany}
        quota={quotaQuery.data}
        defaultOwnerMembershipId={
          auth?.membership?.scope_level !== "TENANT" ? membershipId : ""
        }
        onSuccess={(_, msg) => {
          setNotice(msg);
          refreshPortfolio();
        }}
      />

      <CompanyStatusTransitionDialog
        open={Boolean(transitionTarget)}
        onClose={() => setTransitionTarget(null)}
        company={transitionTarget?.company ?? null}
        targetStatus={transitionTarget?.targetStatus ?? null}
        quota={quotaQuery.data}
        onSuccess={(_, msg) => {
          setNotice(msg);
          refreshPortfolio();
        }}
      />
    </div>
  );
}
