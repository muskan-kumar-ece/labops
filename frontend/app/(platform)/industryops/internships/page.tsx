"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Briefcase,
  FileCheck2,
  Lock,
  Pencil,
  Plus,
  Search,
  ShieldAlert,
} from "lucide-react";
import { Suspense, useState } from "react";

import {
  ApplicationStatusBadge,
  formatStipendPaise,
  InternshipCertificateBadge,
  OpportunityStatusBadge,
  StudentInternshipStatusBadge,
} from "@/components/industryops/InternshipBadges";
import {
  InternshipCertificateDialog,
  OpportunityCreateDialog,
  OpportunityEditDialog,
  StudentSelectorPanel,
} from "@/components/industryops/InternshipDialogs";
import { formatIsoDateShort } from "@/components/industryops/MouBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { StatCard } from "@/components/shared/StatCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs } from "@/components/ui/tabs";
import {
  InternshipApplicationRecord,
  InternshipApplicationStatus,
  InternshipOpportunityRecord,
  InternshipOpportunityStatus,
  listIndustryOpsDepartments,
  listInternshipApplications,
  listInternshipOpportunities,
  listStudentInternships,
  StudentInternshipRecord,
  StudentInternshipStatus,
  toIndustryOpsFormError,
} from "@/lib/api/industryops";
import { useAuth } from "@/lib/auth/context";

type InternshipTab = "opportunities" | "students" | "applications" | "placements";

function Gov024LegalGateCard({ contextLabel }: { contextLabel: string }) {
  return (
    <section
      aria-label="GOV-024 Fail-Closed Legal Gate"
      className="flex items-start gap-3 rounded-[var(--radius-lg)] border border-[var(--warning)] bg-[var(--warning-subtle)] p-4 text-[13px] text-[var(--foreground)]"
    >
      <Lock className="mt-0.5 size-4 shrink-0 text-[var(--warning)]" aria-hidden="true" />
      <div className="space-y-1">
        <p className="font-semibold">
          GOV-024 Legal Gate Active (M6-PO-08-A) — {contextLabel} Blocked Fail-Closed
        </p>
        <p className="text-[12px] text-[var(--muted-foreground)]">
          Student internship nominations and onboarding remain disabled (`403
          GOVERNANCE_POLICY_PENDING`) until Indian Legal Counsel approves a non-DOB
          adult-eligibility verification mechanism. LabOps never collects student DOB or
          treats self-attestation checkboxes as age verification.
        </p>
      </div>
    </section>
  );
}

function InternshipsWorkspaceContent() {
  const { auth, can } = useAuth();
  const queryClient = useQueryClient();
  const tenantId = auth?.active_tenant?.id ?? "";
  const membership = auth?.membership;
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);

  const isOwnedOnly = membership?.scope_level === "OWNED_ONLY";
  const hasPermission = can("industryops.internships.manage");
  const canAccess = hasPermission && !isOwnedOnly;
  const canWrite = canAccess && !writeRestricted;

  const [activeTab, setActiveTab] = useState<InternshipTab>("opportunities");
  const [oppPage, setOppPage] = useState(1);
  const [oppPageSize, setOppPageSize] = useState(25);
  const [oppSearch, setOppSearch] = useState("");
  const [oppStatus, setOppStatus] = useState<"" | InternshipOpportunityStatus>("");
  const [oppDept, setOppDept] = useState("");

  const [appPage, setAppPage] = useState(1);
  const [appPageSize, setAppPageSize] = useState(25);
  const [appStatus, setAppStatus] = useState<"" | InternshipApplicationStatus>("");

  const [placePage, setPlacePage] = useState(1);
  const [placePageSize, setPlacePageSize] = useState(25);
  const [placeStatus, setPlaceStatus] = useState<"" | StudentInternshipStatus>("");

  const [createOppOpen, setCreateOppOpen] = useState(false);
  const [editOpp, setEditOpp] = useState<InternshipOpportunityRecord | null>(null);
  const [certInternship, setCertInternship] = useState<StudentInternshipRecord | null>(
    null
  );
  const [notice, setNotice] = useState<string | null>(null);

  const deptsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-departments-list")
      : ["idle", "industryops-departments-list"],
    queryFn: listIndustryOpsDepartments,
    enabled: Boolean(tenantId && canAccess),
  });

  const oppsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "industryops-internships-list",
          oppPage,
          oppPageSize,
          oppStatus,
          oppDept,
          oppSearch
        )
      : ["idle", "industryops-internships-list"],
    queryFn: () =>
      listInternshipOpportunities({
        page: oppPage,
        page_size: oppPageSize,
        status: oppStatus || undefined,
        department_id: oppDept || undefined,
        search: oppSearch.trim() || undefined,
      }),
    enabled: Boolean(tenantId && canAccess),
  });

  const appsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "industryops-internship-applications-list",
          appPage,
          appPageSize,
          appStatus
        )
      : ["idle", "industryops-internship-applications-list"],
    queryFn: () =>
      listInternshipApplications({
        page: appPage,
        page_size: appPageSize,
        status: appStatus || undefined,
      }),
    enabled: Boolean(tenantId && canAccess),
  });

  const placementsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "industryops-student-internships-list",
          placePage,
          placePageSize,
          placeStatus
        )
      : ["idle", "industryops-student-internships-list"],
    queryFn: () =>
      listStudentInternships({
        page: placePage,
        page_size: placePageSize,
        status: placeStatus || undefined,
      }),
    enabled: Boolean(tenantId && canAccess),
  });

  if (!canAccess) {
    return (
      <Card>
        <CardContent className="flex items-start gap-3 py-6">
          <ShieldAlert
            className="mt-0.5 size-5 shrink-0 text-[var(--destructive)]"
            aria-hidden="true"
          />
          <div className="space-y-1">
            <h1 className="text-[18px] font-semibold text-[var(--foreground)]">
              Internship Management Access Restricted
            </h1>
            <p className="text-[13px] text-[var(--muted-foreground)]">
              {isOwnedOnly
                ? "OWNED_ONLY memberships are denied access to internship records under M6-PO-08-C."
                : "Accessing internship opportunities, applications, students, and certificates requires industryops.internships.manage permission (M6-PO-08-B)."}
            </p>
          </div>
        </CardContent>
      </Card>
    );
  }

  const invalidateAllInternshipQueries = () => {
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-internships-list"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-internship-applications-list"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "industryops-student-internships-list"),
    });
  };

  const oppColumns: DataTableColumn<InternshipOpportunityRecord>[] = [
    {
      id: "title",
      header: "Opportunity",
      cell: (row) => (
        <div>
          <p className="text-[13px] font-medium text-[var(--foreground)]">{row.title}</p>
          <p className="text-[12px] text-[var(--muted-foreground)]">
            {row.company_name ?? row.company_id}
            {row.mou_reference_number ? ` · MoU ${row.mou_reference_number}` : ""}
          </p>
        </div>
      ),
    },
    {
      id: "scope",
      header: "Scope / Department",
      cell: (row) => (
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {row.department_name ?? "Institution-Wide (NULL dept)"}
        </span>
      ),
    },
    {
      id: "capacity",
      header: "Openings",
      cell: (row) => (
        <div className="text-[12px] tabular-nums">
          <p className="font-medium text-[var(--foreground)]">
            {row.selected_count} / {row.openings_count} filled
          </p>
          <p className="text-[var(--muted-foreground)]">
            {row.remaining_openings} remaining
          </p>
        </div>
      ),
    },
    {
      id: "stipend",
      header: "Stipend & Deadline",
      cell: (row) => (
        <div className="text-[12px] text-[var(--muted-foreground)]">
          <p>{formatStipendPaise(row.stipend_paise)}</p>
          <p>
            Deadline:{" "}
            {row.application_deadline
              ? formatIsoDateShort(row.application_deadline)
              : "None"}
          </p>
        </div>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => <OpportunityStatusBadge status={row.status} />,
    },
    {
      id: "actions",
      header: "Actions",
      align: "right",
      cell: (row) => (
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={!canWrite}
          onClick={() => setEditOpp(row)}
        >
          <Pencil className="mr-1 size-3.5" aria-hidden="true" />
          Edit
        </Button>
      ),
    },
  ];

  const appColumns: DataTableColumn<InternshipApplicationRecord>[] = [
    {
      id: "student",
      header: "Student Reference (UUID)",
      cell: (row) => (
        <span className="font-mono text-[12px] text-[var(--foreground)]">
          {row.student_profile_id}
        </span>
      ),
    },
    {
      id: "opp",
      header: "Opportunity",
      cell: (row) => (
        <div className="text-[12px]">
          <p className="font-medium text-[var(--foreground)]">
            {row.opportunity_title ?? row.opportunity_id}
          </p>
          <p className="text-[var(--muted-foreground)]">{row.company_name ?? "—"}</p>
        </div>
      ),
    },
    {
      id: "applied_at",
      header: "Applied At",
      cell: (row) => (
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {formatIsoDateShort(row.applied_at)}
        </span>
      ),
    },
    {
      id: "status",
      header: "Stage",
      cell: (row) => <ApplicationStatusBadge status={row.status} />,
    },
  ];

  const placementColumns: DataTableColumn<StudentInternshipRecord>[] = [
    {
      id: "student",
      header: "Student Reference (UUID)",
      cell: (row) => (
        <span className="font-mono text-[12px] text-[var(--foreground)]">
          {row.student_profile_id}
        </span>
      ),
    },
    {
      id: "role",
      header: "Placement Role",
      cell: (row) => (
        <div className="text-[12px]">
          <p className="font-medium text-[var(--foreground)]">{row.role_title}</p>
          <p className="text-[var(--muted-foreground)]">
            {row.company_name ?? row.company_id}
          </p>
        </div>
      ),
    },
    {
      id: "dates",
      header: "Dates",
      cell: (row) => (
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {formatIsoDateShort(row.start_date)} →{" "}
          {row.end_date ? formatIsoDateShort(row.end_date) : "Ongoing"}
        </span>
      ),
    },
    {
      id: "status",
      header: "Status & PPO",
      cell: (row) => (
        <div className="flex flex-wrap items-center gap-1.5">
          <StudentInternshipStatusBadge status={row.status} />
          {row.converted_to_full_time ? (
            <Badge variant="success">PPO Converted</Badge>
          ) : null}
        </div>
      ),
    },
    {
      id: "cert",
      header: "Certificate PDF",
      cell: (row) => (
        <InternshipCertificateBadge
          hasCertificate={row.has_certificate}
          uploadStatus={row.certificate_upload_status}
          filename={row.certificate_filename}
        />
      ),
    },
    {
      id: "actions",
      header: "Actions",
      align: "right",
      cell: (row) => (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => setCertInternship(row)}
        >
          <FileCheck2 className="mr-1 size-3.5" aria-hidden="true" />
          Certificate
        </Button>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <Briefcase className="size-5 text-[var(--foreground)]" aria-hidden="true" />
            <h1 className="text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
              Internship Management
            </h1>
          </div>
          <p className="text-[13px] text-[var(--muted-foreground)]">
            Officer-managed internship openings, restricted 9-field student picker,
            capacities, and completion certificates (M6.4 · AC-IND-03).
          </p>
        </div>
        <Button
          type="button"
          disabled={!canWrite}
          onClick={() => {
            setNotice(null);
            setCreateOppOpen(true);
          }}
        >
          <Plus className="mr-1.5 size-4" aria-hidden="true" />
          New Opportunity
        </Button>
      </div>

      {writeRestricted ? (
        <section
          aria-label="Subscription Read-Only Notice"
          className="rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-4 py-2.5 text-[12px] text-[var(--foreground)]"
        >
          Workspace subscription is in grace or expired read-only mode. Creating or
          editing internship records and uploading certificates is disabled.
        </section>
      ) : null}

      {notice ? (
        <div
          role="status"
          className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-4 py-2.5 text-[13px] text-[var(--foreground)]"
        >
          {notice}
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <StatCard
          label="Opportunities Tracked"
          value={oppsQuery.data?.count ?? 0}
          helperText="Filtered to tenant & org scope"
          isLoading={oppsQuery.isLoading}
        />
        <StatCard
          label="Applications Tracked"
          value={appsQuery.data?.count ?? 0}
          helperText="Nomination stage blocked under GOV-024"
          isLoading={appsQuery.isLoading}
        />
        <StatCard
          label="Student Internships"
          value={placementsQuery.data?.count ?? 0}
          helperText="Onboarding starts in OFFERED post-clearance"
          isLoading={placementsQuery.isLoading}
        />
      </div>

      <Tabs
        activeTab={activeTab}
        onChange={(next) => setActiveTab(next as InternshipTab)}
        tabs={[
          {
            id: "opportunities",
            label: "Opportunities",
            count: oppsQuery.data?.count,
          },
          { id: "students", label: "Student Selector" },
          {
            id: "applications",
            label: "Applications",
            count: appsQuery.data?.count,
          },
          {
            id: "placements",
            label: "Student Internships",
            count: placementsQuery.data?.count,
          },
        ]}
      />

      {activeTab === "opportunities" ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-3">
            <div className="relative min-w-[220px] flex-1">
              <Search
                className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                aria-label="Search opportunities"
                value={oppSearch}
                onChange={(e) => {
                  setOppSearch(e.target.value);
                  setOppPage(1);
                }}
                placeholder="Search title or description…"
                className="pl-8"
              />
            </div>
            <Select
              aria-label="Filter opportunities by status"
              value={oppStatus}
              onChange={(e) => {
                setOppStatus(e.target.value as "" | InternshipOpportunityStatus);
                setOppPage(1);
              }}
              className="w-full sm:w-44"
            >
              <option value="">All Statuses</option>
              <option value="OPEN">OPEN</option>
              <option value="FILLED">FILLED</option>
              <option value="CLOSED">CLOSED</option>
              <option value="CANCELLED">CANCELLED</option>
            </Select>
            <Select
              aria-label="Filter opportunities by department"
              value={oppDept}
              onChange={(e) => {
                setOppDept(e.target.value);
                setOppPage(1);
              }}
              className="w-full sm:w-52"
            >
              <option value="">All Departments</option>
              {(deptsQuery.data ?? []).map((d) => (
                <option key={d.id} value={d.id}>
                  {d.code} — {d.name}
                </option>
              ))}
            </Select>
          </div>

          <DataTable
            columns={oppColumns}
            rows={oppsQuery.data?.results ?? []}
            getRowKey={(row) => row.id}
            isLoading={oppsQuery.isLoading}
            error={
              oppsQuery.isError
                ? toIndustryOpsFormError(
                    oppsQuery.error,
                    "Unable to load internship opportunities."
                  )
                : null
            }
            onRetry={() => oppsQuery.refetch()}
            emptyTitle="No internship opportunities logged yet"
            emptyDescription="Create an INTERNAL_OFFICER internship opening for a PROSPECT or ACTIVE partner company."
            pagination={
              oppsQuery.data
                ? {
                    page: oppPage,
                    pageSize: oppPageSize,
                    totalCount: oppsQuery.data.count,
                    onPageChange: setOppPage,
                    onPageSizeChange: (next) => {
                      setOppPageSize(next);
                      setOppPage(1);
                    },
                  }
                : undefined
            }
          />
        </div>
      ) : null}

      {activeTab === "students" ? <StudentSelectorPanel tenantId={tenantId} /> : null}

      {activeTab === "applications" ? (
        <div className="space-y-4">
          <Gov024LegalGateCard contextLabel="Student Nomination & Selection" />
          <div className="flex flex-wrap items-center justify-between gap-3">
            <Select
              aria-label="Filter applications by stage"
              value={appStatus}
              onChange={(e) => {
                setAppStatus(e.target.value as "" | InternshipApplicationStatus);
                setAppPage(1);
              }}
              className="w-full sm:w-52"
            >
              <option value="">All Stages</option>
              <option value="APPLIED">APPLIED</option>
              <option value="SHORTLISTED">SHORTLISTED</option>
              <option value="SELECTED">SELECTED</option>
              <option value="REJECTED">REJECTED</option>
              <option value="WITHDRAWN">WITHDRAWN</option>
            </Select>
          </div>
          <DataTable
            columns={appColumns}
            rows={appsQuery.data?.results ?? []}
            getRowKey={(row) => row.id}
            isLoading={appsQuery.isLoading}
            error={
              appsQuery.isError
                ? toIndustryOpsFormError(
                    appsQuery.error,
                    "Unable to load internship applications."
                  )
                : null
            }
            onRetry={() => appsQuery.refetch()}
            emptyTitle="No internship nominations recorded"
            emptyDescription="Student nomination creation stays fail-closed (403 GOVERNANCE_POLICY_PENDING) until GOV-024 legal clearance."
            pagination={
              appsQuery.data
                ? {
                    page: appPage,
                    pageSize: appPageSize,
                    totalCount: appsQuery.data.count,
                    onPageChange: setAppPage,
                    onPageSizeChange: (next) => {
                      setAppPageSize(next);
                      setAppPage(1);
                    },
                  }
                : undefined
            }
          />
        </div>
      ) : null}

      {activeTab === "placements" ? (
        <div className="space-y-4">
          <Gov024LegalGateCard contextLabel="Student Internship Creation & Activation" />
          <div className="flex flex-wrap items-center justify-between gap-3">
            <Select
              aria-label="Filter placements by status"
              value={placeStatus}
              onChange={(e) => {
                setPlaceStatus(e.target.value as "" | StudentInternshipStatus);
                setPlacePage(1);
              }}
              className="w-full sm:w-52"
            >
              <option value="">All Statuses</option>
              <option value="OFFERED">OFFERED</option>
              <option value="IN_PROGRESS">IN_PROGRESS</option>
              <option value="COMPLETED">COMPLETED</option>
              <option value="DROPPED">DROPPED</option>
            </Select>
          </div>
          <DataTable
            columns={placementColumns}
            rows={placementsQuery.data?.results ?? []}
            getRowKey={(row) => row.id}
            isLoading={placementsQuery.isLoading}
            error={
              placementsQuery.isError
                ? toIndustryOpsFormError(
                    placementsQuery.error,
                    "Unable to load student internships."
                  )
                : null
            }
            onRetry={() => placementsQuery.refetch()}
            emptyTitle="No student internships recorded"
            emptyDescription="Explicit OFFERED placement creation stays blocked fail-closed until GOV-024 clears."
            pagination={
              placementsQuery.data
                ? {
                    page: placePage,
                    pageSize: placePageSize,
                    totalCount: placementsQuery.data.count,
                    onPageChange: setPlacePage,
                    onPageSizeChange: (next) => {
                      setPlacePageSize(next);
                      setPlacePage(1);
                    },
                  }
                : undefined
            }
          />
        </div>
      ) : null}

      <OpportunityCreateDialog
        open={createOppOpen}
        onClose={() => setCreateOppOpen(false)}
        tenantId={tenantId}
        membership={membership}
        onCreated={(opp) => {
          setNotice(`Created internship opportunity '${opp.title}'.`);
          invalidateAllInternshipQueries();
        }}
      />

      <OpportunityEditDialog
        opportunity={editOpp}
        onClose={() => setEditOpp(null)}
        onUpdated={(opp) => {
          setNotice(`Updated internship opportunity '${opp.title}'.`);
          invalidateAllInternshipQueries();
        }}
      />

      <InternshipCertificateDialog
        internship={certInternship}
        canManage={canWrite}
        onClose={() => setCertInternship(null)}
        onUpdated={() => {
          setNotice("Updated completion certificate PDF.");
          invalidateAllInternshipQueries();
        }}
      />
    </div>
  );
}

export default function IndustryOpsInternshipsPage() {
  return (
    <Suspense
      fallback={
        <div className="space-y-4">
          <Skeleton className="h-10 w-64" />
          <Skeleton className="h-48 w-full" />
        </div>
      }
    >
      <InternshipsWorkspaceContent />
    </Suspense>
  );
}
