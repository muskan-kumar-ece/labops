"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Award,
  CheckCircle2,
  Edit3,
  Eye,
  FileCheck2,
  FilterX,
  Plus,
  RotateCcw,
  Search,
  XCircle,
} from "lucide-react";
import { useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  PatentStatusBadge,
  VerificationStatusBadge,
  formatResearchOpsDate,
} from "@/components/researchops/ResearchOpsBadges";
import {
  PatentDetailDialog,
  PatentFormDialog,
  PatentProsecutionDialog,
  PatentResubmitDialog,
  PatentVerifyDialog,
} from "@/components/researchops/ResearchOpsPatentDialogs";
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
  listPatents,
} from "@/lib/api/researchops";
import type {
  Patent,
  PatentStatusEnum,
  VerificationStatusEnum,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const VERIFICATION_STATES: VerificationStatusEnum[] = [
  "SUBMITTED",
  "VERIFIED",
  "REJECTED",
];
const PATENT_STAGES: PatentStatusEnum[] = [
  "FILED",
  "PUBLISHED",
  "EXAMINATION",
  "GRANTED",
  "ABANDONED",
  "REJECTED",
];

export default function ResearchOpsPatentsPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const membershipId = auth?.membership?.id ?? "";
  const queryClient = useQueryClient();

  const canView =
    can("researchops.projects.view") ||
    can("researchops.patents.manage") ||
    can("researchops.patents.verify");
  const canManage = can("researchops.patents.manage");
  const canVerify = can("researchops.patents.verify");

  const [campusId, setCampusId] = useState("");
  const [departmentId, setDepartmentId] = useState("");
  const [verificationFilter, setVerificationFilter] = useState<
    "" | VerificationStatusEnum
  >("");
  const [stageFilter, setStageFilter] = useState<"" | PatentStatusEnum>("");
  const [jurisdictionFilter, setJurisdictionFilter] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);

  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<Patent | null>(null);
  const [prosecutionTarget, setProsecutionTarget] = useState<Patent | null>(null);
  const [viewing, setViewing] = useState<Patent | null>(null);
  const [verifyTarget, setVerifyTarget] = useState<{
    patent: Patent;
    decision: "VERIFIED" | "REJECTED";
  } | null>(null);
  const [resubmitTarget, setResubmitTarget] = useState<Patent | null>(null);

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

  const patentsQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(tenantId, "researchops", "patents"),
          campusId,
          departmentId,
          verificationFilter,
          stageFilter,
          jurisdictionFilter.trim().toUpperCase(),
          search.trim(),
          page,
        ]
      : ["idle"],
    queryFn: () =>
      listPatents({
        campus_id: campusId || undefined,
        department_id: departmentId || undefined,
        verification_status: verificationFilter || undefined,
        status: stageFilter || undefined,
        jurisdiction: jurisdictionFilter.trim().toUpperCase() || undefined,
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
        description="Switch to an active institutional tenant to manage patents."
      />
    );
  }

  if (!canView) {
    return (
      <EmptyState
        title="Patents access restricted"
        description="Your role cannot view institutional patent records."
      />
    );
  }

  const campuses = campusesQuery.data ?? [];
  const departments = departmentsQuery.data ?? [];
  const visibleDepartments = campusId
    ? departments.filter((d) => d.campus_id === campusId)
    : departments;
  const pageData = patentsQuery.data;
  const rows = pageData?.results ?? [];

  const invalidatePatents = () => {
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "patents"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "dashboard"),
    });
  };

  const isSelfCreatorOrLeadInventor = (patent: Patent): boolean => {
    if (!membershipId) return false;
    if (patent.created_by_membership_id === membershipId) return true;
    return patent.lead_inventor_membership_id === membershipId;
  };

  const columns: DataTableColumn<Patent>[] = [
    {
      id: "patent",
      header: "Patent Title & App No.",
      cell: (row) => (
        <div>
          <p className="font-medium text-[var(--foreground)]">{row.title}</p>
          <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
            {row.jurisdiction} · {row.application_number}
            {row.patent_number ? ` · Granted: ${row.patent_number}` : ""}
          </p>
        </div>
      ),
    },
    {
      id: "inventor",
      header: "Lead Inventor & Filing Date",
      cell: (row) => (
        <div className="text-[12px]">
          <p className="text-[var(--foreground)]">
            {row.lead_inventor_name || "Unassigned"}
          </p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            Filed: {formatResearchOpsDate(row.filing_date)}
          </p>
        </div>
      ),
    },
    {
      id: "stage",
      header: "Prosecution & Verification",
      cell: (row) => (
        <div className="flex flex-wrap gap-1.5">
          <PatentStatusBadge status={row.status} />
          <VerificationStatusBadge status={row.verification_status} />
        </div>
      ),
    },
    {
      id: "actions",
      header: "Workflow Actions",
      align: "right",
      cell: (row) => {
        const selfBlocked = isSelfCreatorOrLeadInventor(row);
        return (
          <div className="flex flex-wrap justify-end gap-1">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => setViewing(row)}
            >
              <Eye className="size-3.5" aria-hidden="true" />
              <span>Details</span>
            </Button>

            {canManage && row.verification_status !== "VERIFIED" ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  setEditing(row);
                  setFormOpen(true);
                }}
              >
                <Edit3 className="size-3.5" aria-hidden="true" />
                <span>Edit</span>
              </Button>
            ) : null}

            {canManage && row.verification_status === "VERIFIED" ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setProsecutionTarget(row)}
              >
                <FileCheck2 className="size-3.5" aria-hidden="true" />
                <span>Prosecution</span>
              </Button>
            ) : null}

            {canManage && row.verification_status === "REJECTED" ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setResubmitTarget(row)}
              >
                <RotateCcw className="size-3.5" aria-hidden="true" />
                <span>Resubmit</span>
              </Button>
            ) : null}

            {canVerify && row.verification_status === "SUBMITTED" ? (
              selfBlocked ? (
                <Badge
                  variant="outline"
                  title="Creator and lead inventor cannot self-verify"
                >
                  Self-verify blocked
                </Badge>
              ) : (
                <>
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => setVerifyTarget({ patent: row, decision: "VERIFIED" })}
                  >
                    <CheckCircle2 className="size-3.5" aria-hidden="true" />
                    <span>Verify</span>
                  </Button>
                  <Button
                    type="button"
                    variant="destructive"
                    size="sm"
                    onClick={() => setVerifyTarget({ patent: row, decision: "REJECTED" })}
                  >
                    <XCircle className="size-3.5" aria-hidden="true" />
                    <span>Reject</span>
                  </Button>
                </>
              )
            ) : null}
          </div>
        );
      },
    },
  ];

  const hasFilters = Boolean(
    campusId ||
    departmentId ||
    verificationFilter ||
    stageFilter ||
    jurisdictionFilter.trim() ||
    search.trim()
  );

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Badge variant="researchops">ResearchOps IP Portfolio</Badge>
          <h1 className="mt-2 text-[24px] font-semibold leading-8 tracking-[-0.02em]">
            Institutional Patents &amp; Verification Queue
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Manage patent filings, independent IP verification, PO-M56-03 audited
            prosecution updates, and controlled resubmissions.
          </p>
        </div>

        {canManage ? (
          <Button
            onClick={() => {
              setEditing(null);
              setFormOpen(true);
            }}
          >
            <Plus className="size-4" aria-hidden="true" />
            <span>Submit Patent Filing</span>
          </Button>
        ) : null}
      </header>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle as="h2" className="text-[14px]">
            Filter Patent Filings
          </CardTitle>
          <CardDescription>
            Filter by verification status, prosecution stage, jurisdiction, institutional
            unit, title, or application number.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
            <div>
              <label
                htmlFor="pat-filter-verif"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Verification
              </label>
              <Select
                id="pat-filter-verif"
                value={verificationFilter}
                onChange={(e) => {
                  setVerificationFilter(e.target.value as "" | VerificationStatusEnum);
                  setPage(1);
                }}
              >
                <option value="">All verification</option>
                {VERIFICATION_STATES.map((st) => (
                  <option key={st} value={st}>
                    {st}
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="pat-filter-stage"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Prosecution Stage
              </label>
              <Select
                id="pat-filter-stage"
                value={stageFilter}
                onChange={(e) => {
                  setStageFilter(e.target.value as "" | PatentStatusEnum);
                  setPage(1);
                }}
              >
                <option value="">All stages</option>
                {PATENT_STAGES.map((st) => (
                  <option key={st} value={st}>
                    {st}
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="pat-filter-campus"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Campus
              </label>
              <Select
                id="pat-filter-campus"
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
                <option value="">All campuses</option>
                {campuses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="pat-filter-dept"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Department
              </label>
              <Select
                id="pat-filter-dept"
                value={departmentId}
                onChange={(e) => {
                  setDepartmentId(e.target.value);
                  setPage(1);
                }}
              >
                <option value="">All departments</option>
                {visibleDepartments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="pat-filter-juris"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Jurisdiction
              </label>
              <Input
                id="pat-filter-juris"
                variant="monospace"
                placeholder="e.g. IN / US"
                value={jurisdictionFilter}
                onChange={(e) => {
                  setJurisdictionFilter(e.target.value);
                  setPage(1);
                }}
              />
            </div>

            <div>
              <label
                htmlFor="pat-filter-search"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Search
              </label>
              <div className="relative">
                <Search
                  className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                  aria-hidden="true"
                />
                <Input
                  id="pat-filter-search"
                  className="pl-9"
                  placeholder="Title, application no."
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
                  setCampusId("");
                  setDepartmentId("");
                  setVerificationFilter("");
                  setStageFilter("");
                  setJurisdictionFilter("");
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
        isLoading={patentsQuery.isLoading}
        error={
          patentsQuery.isError
            ? {
                message:
                  patentsQuery.error instanceof Error
                    ? patentsQuery.error.message
                    : "Unable to load patents.",
                requestId:
                  patentsQuery.error instanceof LabOpsClientError
                    ? patentsQuery.error.requestId
                    : undefined,
              }
            : null
        }
        onRetry={() => void patentsQuery.refetch()}
        emptyIcon={<Award className="size-5" aria-hidden="true" />}
        emptyTitle="No patent filings found"
        emptyDescription="Submit an institutional patent filing or adjust active filters."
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

      <PatentFormDialog
        open={formOpen}
        onClose={() => {
          setFormOpen(false);
          setEditing(null);
        }}
        editing={editing}
        onRefreshStale={() => void patentsQuery.refetch()}
        onSuccess={invalidatePatents}
      />

      <PatentProsecutionDialog
        patent={prosecutionTarget}
        onClose={() => setProsecutionTarget(null)}
        onRefreshStale={() => void patentsQuery.refetch()}
        onSuccess={invalidatePatents}
      />

      <PatentDetailDialog patent={viewing} onClose={() => setViewing(null)} />

      <PatentVerifyDialog
        target={verifyTarget}
        onClose={() => setVerifyTarget(null)}
        onRefreshStale={() => void patentsQuery.refetch()}
        onSuccess={invalidatePatents}
      />

      <PatentResubmitDialog
        patent={resubmitTarget}
        onClose={() => setResubmitTarget(null)}
        onRefreshStale={() => void patentsQuery.refetch()}
        onSuccess={invalidatePatents}
      />
    </div>
  );
}
