"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  Building2,
  Edit3,
  ExternalLink,
  MapPin,
  Power,
  RefreshCw,
} from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import {
  CompanyStatusBadge,
  QuotaUsageStrip,
  formatDateTimeShort,
  formatSafeHttpUrl,
} from "@/components/industryops/CompanyBadges";
import { CompanyContactsTab } from "@/components/industryops/CompanyContactsTab";
import {
  CompanyFormDialog,
  CompanyStatusTransitionDialog,
} from "@/components/industryops/CompanyDialogs";
import { CompanyDocumentsTab } from "@/components/industryops/CompanyDocumentsTab";
import { CompanyInteractionsTab } from "@/components/industryops/CompanyInteractionsTab";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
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
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs } from "@/components/ui/tabs";
import {
  CompanyStatus,
  getCompany,
  getCompanyQuota,
  toIndustryOpsFormError,
} from "@/lib/api/industryops";
import { useAuth } from "@/lib/auth/context";

type WorkspaceTab = "overview" | "contacts" | "interactions" | "documents";

export default function CompanyDetailPage() {
  const params = useParams<{ id: string }>();
  const companyId = params?.id ?? "";
  const queryClient = useQueryClient();
  const { auth, canAny } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);

  const canView = canAny("industryops.companies.view", "industryops.companies.manage");
  const canManageCompany = canAny("industryops.companies.manage") && !writeRestricted;
  const canManageDocs = canManageCompany;

  const [activeTab, setActiveTab] = useState<WorkspaceTab>("overview");
  const [editOpen, setEditOpen] = useState(false);
  const [transitionTarget, setTransitionTarget] = useState<CompanyStatus | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const quotaQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-company-quota")
      : ["idle", "industryops-company-quota"],
    queryFn: () => getCompanyQuota(),
    enabled: Boolean(tenantId && canView),
  });

  const companyQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-company-detail", companyId)
      : ["idle", "industryops-company-detail", companyId],
    queryFn: () => getCompany(companyId),
    enabled: Boolean(tenantId && companyId && canView),
  });

  function refreshWorkspace() {
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-company-detail", companyId),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-companies"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-company-quota"),
    });
  }

  if (auth && !canView) {
    return (
      <div className="space-y-4">
        <Link
          href="/industryops/companies"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          <span>Back to Partner Companies</span>
        </Link>
        <ErrorState
          title="Access restricted"
          message="Your role does not include industryops.companies.view permission."
        />
      </div>
    );
  }

  if (companyQuery.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-28 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (companyQuery.error || !companyQuery.data) {
    const errInfo = toIndustryOpsFormError(
      companyQuery.error,
      "Unable to load partner workspace."
    );
    return (
      <div className="space-y-4">
        <Link
          href="/industryops/companies"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          <span>Back to Partner Companies</span>
        </Link>
        <ErrorState
          title="Partner workspace unavailable"
          message={errInfo.message}
          requestId={errInfo.requestId}
          onRetry={() => void companyQuery.refetch()}
        />
      </div>
    );
  }

  const company = companyQuery.data;
  const safeWebsite = formatSafeHttpUrl(company.website);

  return (
    <div className="space-y-6">
      <div className="space-y-3">
        <Link
          href="/industryops/companies"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          <span>Back to Partner Companies</span>
        </Link>

        <header className="flex flex-wrap items-start justify-between gap-4 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-5">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="industryops">Industry Partner</Badge>
              <CompanyStatusBadge status={company.status} />
            </div>
            <h1 className="text-[24px] font-semibold leading-8 tracking-[-0.02em] text-[var(--foreground)]">
              {company.name}
            </h1>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] text-[var(--muted-foreground)]">
              <span className="inline-flex items-center gap-1.5">
                <Building2 className="size-3.5" aria-hidden="true" />
                {company.industry_sector || "Sector unspecified"}
              </span>
              <span className="inline-flex items-center gap-1.5">
                <MapPin className="size-3.5" aria-hidden="true" />
                {company.city || "City unspecified"}
              </span>
              {safeWebsite ? (
                <a
                  href={safeWebsite}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 text-[var(--primary)] hover:underline"
                >
                  <span>{safeWebsite}</span>
                  <ExternalLink className="size-3.5" aria-hidden="true" />
                </a>
              ) : null}
            </div>
          </div>

          {canManageCompany ? (
            <div className="flex flex-wrap items-center gap-2">
              <Button variant="outline" onClick={() => setEditOpen(true)}>
                <Edit3 className="size-4" aria-hidden="true" />
                <span>Edit Company</span>
              </Button>
              {company.status === "INACTIVE" ? (
                <Button onClick={() => setTransitionTarget("ACTIVE")}>
                  <RefreshCw className="size-4" aria-hidden="true" />
                  <span>Reactivate to Active</span>
                </Button>
              ) : (
                <>
                  {company.status === "PROSPECT" ? (
                    <Button
                      variant="outline"
                      onClick={() => setTransitionTarget("ACTIVE")}
                    >
                      Mark Active
                    </Button>
                  ) : null}
                  <Button
                    variant="destructive"
                    onClick={() => setTransitionTarget("INACTIVE")}
                  >
                    <Power className="size-4" aria-hidden="true" />
                    <span>Deactivate</span>
                  </Button>
                </>
              )}
            </div>
          ) : null}
        </header>
      </div>

      {notice ? (
        <div className="rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-4 py-2.5 text-[13px] text-[var(--foreground)]">
          {notice}
        </div>
      ) : null}

      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Active Contacts"
          value={`${company.active_contacts_count} / ${company.contacts_count}`}
          helperText={
            company.primary_contact_name
              ? `Primary: ${company.primary_contact_name}`
              : "No primary contact designated"
          }
        />
        <StatCard
          label="Logged Interactions"
          value={String(company.interactions_count)}
          helperText="Create-only engagement trail"
        />
        <StatCard
          label="Private Documents"
          value={String(company.documents_count)}
          helperText="Stored in encrypted S3"
        />
        <StatCard
          label="Quota Footprint"
          value={company.status === "INACTIVE" ? "0 slots" : "1 slot"}
          helperText={
            company.status === "INACTIVE"
              ? "Inactive partners do not count"
              : `${company.status} counts toward max_companies`
          }
        />
      </section>

      <QuotaUsageStrip quota={quotaQuery.data} isLoading={quotaQuery.isLoading} />

      <Tabs
        activeTab={activeTab}
        onChange={(next) => setActiveTab(next as WorkspaceTab)}
        tabs={[
          { id: "overview", label: "Overview" },
          { id: "contacts", label: "Contacts", count: company.contacts_count },
          {
            id: "interactions",
            label: "Interactions",
            count: company.interactions_count,
          },
          { id: "documents", label: "Documents", count: company.documents_count },
        ]}
      />

      {activeTab === "overview" ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle as="h2">Institutional Profile & Ownership</CardTitle>
              <CardDescription>
                Authoritative portfolio record and quota classification.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3 text-[13px]">
              <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
                <span className="text-[var(--muted-foreground)]">
                  Institutional Owner
                </span>
                <span className="font-medium text-[var(--foreground)]">
                  {company.owner_name
                    ? `${company.owner_name}${
                        company.owner_employee_code
                          ? ` (${company.owner_employee_code})`
                          : ""
                      }`
                    : "Tenant-wide / Unassigned"}
                </span>
              </div>
              <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
                <span className="text-[var(--muted-foreground)]">Industry Sector</span>
                <span className="font-medium text-[var(--foreground)]">
                  {company.industry_sector || "Unspecified"}
                </span>
              </div>
              <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
                <span className="text-[var(--muted-foreground)]">Primary Contact</span>
                <span className="font-medium text-[var(--foreground)]">
                  {company.primary_contact_name
                    ? `${company.primary_contact_name}${
                        company.primary_contact_designation
                          ? ` (${company.primary_contact_designation})`
                          : ""
                      }`
                    : "None marked primary"}
                </span>
              </div>
              <div className="flex justify-between gap-4 border-b border-[var(--border)] pb-2">
                <span className="text-[var(--muted-foreground)]">Registered</span>
                <span className="font-mono text-[12px] text-[var(--foreground)]">
                  {formatDateTimeShort(company.created_at)}
                </span>
              </div>
              <div className="flex justify-between gap-4">
                <span className="text-[var(--muted-foreground)]">Last Updated</span>
                <span className="font-mono text-[12px] text-[var(--foreground)]">
                  {formatDateTimeShort(company.updated_at)}
                </span>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle as="h2">Address & Quick Actions</CardTitle>
              <CardDescription>
                Jump directly to B2B contacts, interaction logs, or document uploads.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/40 p-3 text-[13px]">
                <p className="text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                  Office Address
                </p>
                <p className="mt-1 whitespace-pre-wrap text-[var(--foreground)]">
                  {company.address || "No registered address recorded."}
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button variant="outline" onClick={() => setActiveTab("contacts")}>
                  Manage Contacts ({company.contacts_count})
                </Button>
                <Button variant="outline" onClick={() => setActiveTab("interactions")}>
                  View Interactions ({company.interactions_count})
                </Button>
                <Button variant="outline" onClick={() => setActiveTab("documents")}>
                  Open Documents ({company.documents_count})
                </Button>
              </div>
            </CardContent>
          </Card>
        </div>
      ) : null}

      {activeTab === "contacts" ? (
        <CompanyContactsTab
          tenantId={tenantId}
          companyId={company.id}
          canManage={canManageCompany}
          onCompanyStatsChanged={refreshWorkspace}
        />
      ) : null}

      {activeTab === "interactions" ? (
        <CompanyInteractionsTab
          tenantId={tenantId}
          companyId={company.id}
          canManage={canManageCompany}
          onCompanyStatsChanged={refreshWorkspace}
        />
      ) : null}

      {activeTab === "documents" ? (
        <CompanyDocumentsTab
          tenantId={tenantId}
          companyId={company.id}
          canManageDocs={canManageDocs}
          onCompanyStatsChanged={refreshWorkspace}
        />
      ) : null}

      <CompanyFormDialog
        open={editOpen}
        onClose={() => setEditOpen(false)}
        tenantId={tenantId}
        company={company}
        quota={quotaQuery.data}
        onSuccess={(_, msg) => {
          setNotice(msg);
          refreshWorkspace();
        }}
      />

      <CompanyStatusTransitionDialog
        open={Boolean(transitionTarget)}
        onClose={() => setTransitionTarget(null)}
        company={company}
        targetStatus={transitionTarget}
        quota={quotaQuery.data}
        onSuccess={(_, msg) => {
          setNotice(msg);
          refreshWorkspace();
        }}
      />
    </div>
  );
}
