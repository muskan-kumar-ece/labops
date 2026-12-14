"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpen,
  CheckCircle2,
  Edit3,
  Eye,
  FilterX,
  Plus,
  RotateCcw,
  Search,
  XCircle,
} from "lucide-react";
import { useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  VerificationStatusBadge,
  formatPublicationType,
} from "@/components/researchops/ResearchOpsBadges";
import {
  PublicationDetailDialog,
  PublicationFormDialog,
  PublicationResubmitDialog,
  PublicationVerifyDialog,
} from "@/components/researchops/ResearchOpsPublicationDialogs";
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
  listPublications,
} from "@/lib/api/researchops";
import type {
  Publication,
  PublicationTypeEnum,
  VerificationStatusEnum,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const VERIFICATION_STATES: VerificationStatusEnum[] = [
  "SUBMITTED",
  "VERIFIED",
  "REJECTED",
];
const PUB_TYPES: PublicationTypeEnum[] = [
  "JOURNAL",
  "CONFERENCE",
  "BOOK_CHAPTER",
  "BOOK",
  "PREPRINT",
];

export default function ResearchOpsPublicationsPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const membershipId = auth?.membership?.id ?? "";
  const queryClient = useQueryClient();

  const canView =
    can("researchops.projects.view") ||
    can("researchops.publications.manage") ||
    can("researchops.publications.verify");
  const canManage = can("researchops.publications.manage");
  const canVerify = can("researchops.publications.verify");

  const [campusId, setCampusId] = useState("");
  const [departmentId, setDepartmentId] = useState("");
  const [verificationFilter, setVerificationFilter] = useState<
    "" | VerificationStatusEnum
  >("");
  const [typeFilter, setTypeFilter] = useState<"" | PublicationTypeEnum>("");
  const [yearFilter, setYearFilter] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);

  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<Publication | null>(null);
  const [viewing, setViewing] = useState<Publication | null>(null);
  const [verifyTarget, setVerifyTarget] = useState<{
    publication: Publication;
    decision: "VERIFIED" | "REJECTED";
  } | null>(null);
  const [resubmitTarget, setResubmitTarget] = useState<Publication | null>(null);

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

  const parsedYear = yearFilter ? Number(yearFilter) : undefined;
  const validYear =
    parsedYear !== undefined &&
    Number.isInteger(parsedYear) &&
    parsedYear >= 1950 &&
    parsedYear <= 2100
      ? parsedYear
      : undefined;

  const pubsQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(tenantId, "researchops", "publications"),
          campusId,
          departmentId,
          verificationFilter,
          typeFilter,
          validYear ?? "",
          search.trim(),
          page,
        ]
      : ["idle"],
    queryFn: () =>
      listPublications({
        campus_id: campusId || undefined,
        department_id: departmentId || undefined,
        verification_status: verificationFilter || undefined,
        publication_type: typeFilter || undefined,
        publication_year: validYear,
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
        description="Switch to an active institutional tenant to manage publications."
      />
    );
  }

  if (!canView) {
    return (
      <EmptyState
        title="Publications access restricted"
        description="Your role cannot view institutional research publications."
      />
    );
  }

  const campuses = campusesQuery.data ?? [];
  const departments = departmentsQuery.data ?? [];
  const visibleDepartments = campusId
    ? departments.filter((d) => d.campus_id === campusId)
    : departments;
  const pageData = pubsQuery.data;
  const rows = pageData?.results ?? [];

  const invalidatePubs = () => {
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "publications"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "dashboard"),
    });
  };

  const isSelfAuthorOrCreator = (pub: Publication): boolean => {
    if (!membershipId) return false;
    if (pub.created_by_membership_id === membershipId) return true;
    return pub.authors.some((a) => a.membership_id === membershipId);
  };

  const columns: DataTableColumn<Publication>[] = [
    {
      id: "title",
      header: "Publication & Venue",
      cell: (row) => (
        <div>
          <p className="font-medium text-[var(--foreground)]">{row.title}</p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            {formatPublicationType(row.publication_type)} · {row.venue_name} (
            {row.publication_year})
          </p>
        </div>
      ),
    },
    {
      id: "doi",
      header: "DOI & Authors",
      cell: (row) => (
        <div className="text-[12px]">
          <p className="font-mono text-[var(--muted-foreground)]">
            {row.doi || "No DOI"}
          </p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            {row.authors.length} author{row.authors.length === 1 ? "" : "s"}
          </p>
        </div>
      ),
    },
    {
      id: "verification",
      header: "Verification",
      cell: (row) => <VerificationStatusBadge status={row.verification_status} />,
    },
    {
      id: "actions",
      header: "Workflow Actions",
      align: "right",
      cell: (row) => {
        const selfBlocked = isSelfAuthorOrCreator(row);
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
                  title="Creator and internal authors cannot self-verify"
                >
                  Self-verify blocked
                </Badge>
              ) : (
                <>
                  <Button
                    type="button"
                    size="sm"
                    onClick={() =>
                      setVerifyTarget({ publication: row, decision: "VERIFIED" })
                    }
                  >
                    <CheckCircle2 className="size-3.5" aria-hidden="true" />
                    <span>Verify</span>
                  </Button>
                  <Button
                    type="button"
                    variant="destructive"
                    size="sm"
                    onClick={() =>
                      setVerifyTarget({ publication: row, decision: "REJECTED" })
                    }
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
    typeFilter ||
    yearFilter ||
    search.trim()
  );

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Badge variant="researchops">ResearchOps Outputs</Badge>
          <h1 className="mt-2 text-[24px] font-semibold leading-8 tracking-[-0.02em]">
            Institutional Publications &amp; Verification Queue
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Submit ordered-author academic publications, enforce independent reviewer
            verification, and manage REJECTED → SUBMITTED resubmissions.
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
            <span>Submit Publication</span>
          </Button>
        ) : null}
      </header>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle as="h2" className="text-[14px]">
            Filter Publications
          </CardTitle>
          <CardDescription>
            Filter by verification queue status, category, institutional unit, year, DOI,
            or venue.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
            <div>
              <label
                htmlFor="pub-filter-status"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Verification
              </label>
              <Select
                id="pub-filter-status"
                value={verificationFilter}
                onChange={(e) => {
                  setVerificationFilter(e.target.value as "" | VerificationStatusEnum);
                  setPage(1);
                }}
              >
                <option value="">All statuses</option>
                {VERIFICATION_STATES.map((st) => (
                  <option key={st} value={st}>
                    {st}
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="pub-filter-type"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Category
              </label>
              <Select
                id="pub-filter-type"
                value={typeFilter}
                onChange={(e) => {
                  setTypeFilter(e.target.value as "" | PublicationTypeEnum);
                  setPage(1);
                }}
              >
                <option value="">All types</option>
                {PUB_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {formatPublicationType(t)}
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="pub-filter-campus"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Campus
              </label>
              <Select
                id="pub-filter-campus"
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
                htmlFor="pub-filter-dept"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Department
              </label>
              <Select
                id="pub-filter-dept"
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
                htmlFor="pub-filter-year"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Year
              </label>
              <Input
                id="pub-filter-year"
                type="number"
                min={1950}
                max={2100}
                placeholder="e.g. 2026"
                value={yearFilter}
                onChange={(e) => {
                  setYearFilter(e.target.value);
                  setPage(1);
                }}
              />
            </div>

            <div>
              <label
                htmlFor="pub-filter-search"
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
                  id="pub-filter-search"
                  className="pl-9"
                  placeholder="Title, venue, DOI"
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
                  setTypeFilter("");
                  setYearFilter("");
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
        isLoading={pubsQuery.isLoading}
        error={
          pubsQuery.isError
            ? {
                message:
                  pubsQuery.error instanceof Error
                    ? pubsQuery.error.message
                    : "Unable to load publications.",
                requestId:
                  pubsQuery.error instanceof LabOpsClientError
                    ? pubsQuery.error.requestId
                    : undefined,
              }
            : null
        }
        onRetry={() => void pubsQuery.refetch()}
        emptyIcon={<BookOpen className="size-5" aria-hidden="true" />}
        emptyTitle="No publications found"
        emptyDescription="Submit an institutional publication or adjust active verification filters."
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

      <PublicationFormDialog
        open={formOpen}
        onClose={() => {
          setFormOpen(false);
          setEditing(null);
        }}
        editing={editing}
        onRefreshStale={() => void pubsQuery.refetch()}
        onSuccess={invalidatePubs}
      />

      <PublicationDetailDialog publication={viewing} onClose={() => setViewing(null)} />

      <PublicationVerifyDialog
        target={verifyTarget}
        onClose={() => setVerifyTarget(null)}
        onRefreshStale={() => void pubsQuery.refetch()}
        onSuccess={invalidatePubs}
      />

      <PublicationResubmitDialog
        publication={resubmitTarget}
        onClose={() => setResubmitTarget(null)}
        onRefreshStale={() => void pubsQuery.refetch()}
        onSuccess={invalidatePubs}
      />
    </div>
  );
}
