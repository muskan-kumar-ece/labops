"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { FileCheck2, Search, ShieldAlert } from "lucide-react";
import { FormEvent, useRef, useState } from "react";

import { formatIsoDateShort } from "@/components/industryops/MouBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  createIndustryOpsIdempotencyKey,
  createInternshipOpportunity,
  DepartmentRecord,
  getInternshipCertificateDownloadUrl,
  IndustryOpsStudentSelectorRecord,
  InternshipOpportunityRecord,
  InternshipOpportunityStatus,
  listCompanies,
  listIndustryOpsDepartments,
  listIndustryOpsStudents,
  listMous,
  StudentInternshipRecord,
  toIndustryOpsFormError,
  updateInternshipOpportunity,
  uploadAndLinkInternshipCertificatePdf,
  validateInternshipCertificatePdfFile,
} from "@/lib/api/industryops";
import { ActiveMembership } from "@/lib/auth/types";

function filterScopedDepartments(
  departments: DepartmentRecord[],
  membership?: ActiveMembership | null
) {
  if (!membership || membership.scope_level === "TENANT") {
    return { departments, isTenantScope: true };
  }
  const allowedCampuses = new Set(
    membership.scoped_campus_ids.length > 0
      ? membership.scoped_campus_ids
      : membership.primary_campus_id
        ? [membership.primary_campus_id]
        : []
  );
  const allowedDepts = new Set(
    membership.scoped_department_ids.length > 0
      ? membership.scoped_department_ids
      : membership.primary_department_id
        ? [membership.primary_department_id]
        : []
  );
  const filtered = departments.filter((dept) => {
    if (membership.scope_level === "DEPARTMENT" && allowedDepts.size > 0) {
      return allowedDepts.has(dept.id);
    }
    if (allowedCampuses.size > 0) {
      return allowedCampuses.has(dept.campus_id);
    }
    return false;
  });
  return { departments: filtered, isTenantScope: false };
}

function parseOptionalRupeesToPaise(raw: string): number | null | "invalid" {
  const clean = raw.trim();
  if (!clean) {
    return null;
  }
  const num = Number(clean);
  if (!Number.isFinite(num) || num < 0) {
    return "invalid";
  }
  return Math.round(num * 100);
}

function OpportunityCreateFormBody({
  tenantId,
  membership,
  onCreated,
  onClose,
}: {
  tenantId: string;
  membership?: ActiveMembership | null;
  onCreated: (opp: InternshipOpportunityRecord) => void;
  onClose: () => void;
}) {
  const [companyId, setCompanyId] = useState("");
  const [mouId, setMouId] = useState("");
  const [departmentId, setDepartmentId] = useState(
    membership?.scope_level === "DEPARTMENT"
      ? (membership.scoped_department_ids[0] ?? membership.primary_department_id ?? "")
      : ""
  );
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [openingsCount, setOpeningsCount] = useState("1");
  const [stipendInr, setStipendInr] = useState("");
  const [applicationDeadline, setApplicationDeadline] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const idemRef = useRef<string | null>(null);

  const companiesQuery = useQuery({
    queryKey: tenantQueryKey(tenantId, "internships-eligible-companies"),
    queryFn: () => listCompanies({ page: 1, page_size: 100 }),
    enabled: Boolean(tenantId),
  });

  const mousQuery = useQuery({
    queryKey: tenantQueryKey(tenantId, "internships-company-mous", companyId),
    queryFn: () => listMous({ company_id: companyId, page: 1, page_size: 100 }),
    enabled: Boolean(tenantId && companyId),
  });

  const deptsQuery = useQuery({
    queryKey: tenantQueryKey(tenantId, "industryops-departments-list"),
    queryFn: listIndustryOpsDepartments,
    enabled: Boolean(tenantId),
  });

  const { departments: scopedDepts, isTenantScope } = filterScopedDepartments(
    deptsQuery.data ?? [],
    membership
  );

  const eligibleCompanies = (companiesQuery.data?.results ?? []).filter(
    (c) => c.status !== "INACTIVE"
  );

  const createMut = useMutation({
    mutationFn: async () => {
      const openings = Number(openingsCount);
      if (!Number.isInteger(openings) || openings < 1) {
        throw new Error("Openings count must be a positive whole number.");
      }
      const parsedPaise = parseOptionalRupeesToPaise(stipendInr);
      if (parsedPaise === "invalid") {
        throw new Error("Monthly stipend must be a non-negative amount in INR.");
      }
      if (!isTenantScope && !departmentId) {
        throw new Error("Select a department within your campus or department scope.");
      }
      if (!idemRef.current) {
        idemRef.current = createIndustryOpsIdempotencyKey();
      }
      return createInternshipOpportunity(
        {
          company_id: companyId,
          mou_id: mouId || null,
          department_id: departmentId || null,
          title: title.trim(),
          description: description.trim(),
          openings_count: openings,
          stipend_paise: parsedPaise,
          application_deadline: applicationDeadline || null,
        },
        { idempotencyKey: idemRef.current }
      );
    },
    onSuccess: (created) => {
      idemRef.current = null;
      onCreated(created);
      onClose();
    },
    onError: (err) => {
      const mapped = toIndustryOpsFormError(
        err,
        "Unable to create internship opportunity."
      );
      setFormError(mapped.message);
    },
  });

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    if (!companyId) {
      setFormError("Please select a PROSPECT or ACTIVE partner company.");
      return;
    }
    if (!title.trim()) {
      setFormError("Opportunity title cannot be blank.");
      return;
    }
    createMut.mutate();
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {formError ? <ErrorState message={formError} /> : null}
      <div className="space-y-1.5">
        <label
          htmlFor="opp-create-company"
          className="block text-[12px] font-medium text-[var(--foreground)]"
        >
          Partner Company (PROSPECT or ACTIVE only) *
        </label>
        <Select
          id="opp-create-company"
          value={companyId}
          onChange={(e) => {
            setCompanyId(e.target.value);
            setMouId("");
          }}
        >
          <option value="">Select partner company…</option>
          {eligibleCompanies.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name} ({c.status})
            </option>
          ))}
        </Select>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <label
            htmlFor="opp-create-dept"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Department Scope {isTenantScope ? "(Optional)" : "*"}
          </label>
          <Select
            id="opp-create-dept"
            value={departmentId}
            onChange={(e) => setDepartmentId(e.target.value)}
          >
            {isTenantScope ? (
              <option value="">Institution-Wide (No department)</option>
            ) : (
              <option value="">Select department…</option>
            )}
            {scopedDepts.map((d) => (
              <option key={d.id} value={d.id}>
                {d.code} — {d.name}
              </option>
            ))}
          </Select>
        </div>

        <div className="space-y-1.5">
          <label
            htmlFor="opp-create-mou"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Governing MoU (Optional)
          </label>
          <Select
            id="opp-create-mou"
            value={mouId}
            onChange={(e) => setMouId(e.target.value)}
            disabled={!companyId}
          >
            <option value="">None linked</option>
            {(mousQuery.data?.results ?? []).map((m) => (
              <option key={m.id} value={m.id}>
                {m.reference_number} ({m.status})
              </option>
            ))}
          </Select>
        </div>
      </div>

      <div className="space-y-1.5">
        <label
          htmlFor="opp-create-title"
          className="block text-[12px] font-medium text-[var(--foreground)]"
        >
          Role / Opportunity Title *
        </label>
        <Input
          id="opp-create-title"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Embedded Firmware Intern"
          maxLength={200}
        />
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className="space-y-1.5">
          <label
            htmlFor="opp-create-openings"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Openings Count *
          </label>
          <Input
            id="opp-create-openings"
            type="number"
            min={1}
            value={openingsCount}
            onChange={(e) => setOpeningsCount(e.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <label
            htmlFor="opp-create-stipend"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Monthly Stipend (INR)
          </label>
          <Input
            id="opp-create-stipend"
            type="number"
            min={0}
            step="1"
            value={stipendInr}
            onChange={(e) => setStipendInr(e.target.value)}
            placeholder="15000"
          />
        </div>
        <div className="space-y-1.5">
          <label
            htmlFor="opp-create-deadline"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Application Deadline
          </label>
          <Input
            id="opp-create-deadline"
            type="date"
            value={applicationDeadline}
            onChange={(e) => setApplicationDeadline(e.target.value)}
          />
        </div>
      </div>

      <div className="space-y-1.5">
        <label
          htmlFor="opp-create-desc"
          className="block text-[12px] font-medium text-[var(--foreground)]"
        >
          Description & Required Skills
        </label>
        <textarea
          id="opp-create-desc"
          rows={3}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          className="w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[13px] text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
          placeholder="Eligibility criteria, required skills, location details..."
        />
      </div>

      <div className="flex justify-end gap-2 pt-2">
        <Button type="button" variant="outline" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={createMut.isPending}>
          {createMut.isPending ? "Creating…" : "Create Opportunity"}
        </Button>
      </div>
    </form>
  );
}

export function OpportunityCreateDialog({
  open,
  onClose,
  tenantId,
  membership,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  tenantId: string;
  membership?: ActiveMembership | null;
  onCreated: (opp: InternshipOpportunityRecord) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Create Internship Opportunity"
      description="Register an officer-entered INTERNAL_OFFICER internship opening (non-INACTIVE companies only)."
      className="max-w-xl"
    >
      {open ? (
        <OpportunityCreateFormBody
          tenantId={tenantId}
          membership={membership}
          onCreated={onCreated}
          onClose={onClose}
        />
      ) : null}
    </Dialog>
  );
}

function OpportunityEditFormBody({
  opportunity,
  onUpdated,
  onClose,
}: {
  opportunity: InternshipOpportunityRecord;
  onUpdated: (opp: InternshipOpportunityRecord) => void;
  onClose: () => void;
}) {
  const [title, setTitle] = useState(opportunity.title);
  const [description, setDescription] = useState(opportunity.description);
  const [openingsCount, setOpeningsCount] = useState(String(opportunity.openings_count));
  const [stipendInr, setStipendInr] = useState(
    opportunity.stipend_paise !== null && opportunity.stipend_paise !== undefined
      ? String(Math.round(opportunity.stipend_paise / 100))
      : ""
  );
  const [deadline, setDeadline] = useState(opportunity.application_deadline ?? "");
  const [status, setStatus] = useState<InternshipOpportunityStatus>(opportunity.status);
  const [formError, setFormError] = useState<string | null>(null);

  const editMut = useMutation({
    mutationFn: async () => {
      const openings = Number(openingsCount);
      if (!Number.isInteger(openings) || openings < 1) {
        throw new Error("Openings count must be a positive whole number.");
      }
      const parsedPaise = parseOptionalRupeesToPaise(stipendInr);
      if (parsedPaise === "invalid") {
        throw new Error("Monthly stipend must be non-negative.");
      }
      return updateInternshipOpportunity(opportunity.id, {
        title: title.trim(),
        description: description.trim(),
        openings_count: openings,
        stipend_paise: parsedPaise,
        application_deadline: deadline || null,
        status,
        expected_updated_at: opportunity.updated_at,
      });
    },
    onSuccess: (updated) => {
      onUpdated(updated);
      onClose();
    },
    onError: (err) => {
      const mapped = toIndustryOpsFormError(
        err,
        "Unable to update internship opportunity."
      );
      setFormError(mapped.message);
    },
  });

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    if (!title.trim()) {
      setFormError("Opportunity title cannot be blank.");
      return;
    }
    editMut.mutate();
  };

  const isCancelled = opportunity.status === "CANCELLED";

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {formError ? <ErrorState message={formError} /> : null}
      <div className="space-y-1.5">
        <label
          htmlFor="opp-edit-title"
          className="block text-[12px] font-medium text-[var(--foreground)]"
        >
          Title *
        </label>
        <Input
          id="opp-edit-title"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          disabled={isCancelled}
          maxLength={200}
        />
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className="space-y-1.5">
          <label
            htmlFor="opp-edit-openings"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Openings ({opportunity.selected_count} filled)
          </label>
          <Input
            id="opp-edit-openings"
            type="number"
            min={Math.max(1, opportunity.selected_count)}
            value={openingsCount}
            onChange={(e) => setOpeningsCount(e.target.value)}
            disabled={isCancelled}
          />
        </div>
        <div className="space-y-1.5">
          <label
            htmlFor="opp-edit-deadline"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Deadline
          </label>
          <Input
            id="opp-edit-deadline"
            type="date"
            value={deadline}
            onChange={(e) => setDeadline(e.target.value)}
            disabled={isCancelled}
          />
        </div>
        <div className="space-y-1.5">
          <label
            htmlFor="opp-edit-status"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Status
          </label>
          <Select
            id="opp-edit-status"
            value={status}
            onChange={(e) => setStatus(e.target.value as InternshipOpportunityStatus)}
            disabled={isCancelled}
          >
            <option value="OPEN">OPEN</option>
            <option value="CLOSED">CLOSED</option>
            <option value="FILLED">FILLED</option>
            <option value="CANCELLED">CANCELLED</option>
          </Select>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <label
            htmlFor="opp-edit-stipend"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Monthly Stipend (INR)
          </label>
          <Input
            id="opp-edit-stipend"
            type="number"
            min={0}
            value={stipendInr}
            onChange={(e) => setStipendInr(e.target.value)}
            disabled={isCancelled}
          />
        </div>
      </div>

      <div className="space-y-1.5">
        <label
          htmlFor="opp-edit-desc"
          className="block text-[12px] font-medium text-[var(--foreground)]"
        >
          Description
        </label>
        <textarea
          id="opp-edit-desc"
          rows={3}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          disabled={isCancelled}
          className="w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[13px] text-[var(--foreground)]"
        />
      </div>

      <div className="flex justify-end gap-2 pt-2">
        <Button type="button" variant="outline" onClick={onClose}>
          Close
        </Button>
        {!isCancelled ? (
          <Button type="submit" disabled={editMut.isPending}>
            {editMut.isPending ? "Saving…" : "Save Changes"}
          </Button>
        ) : null}
      </div>
    </form>
  );
}

export function OpportunityEditDialog({
  opportunity,
  onClose,
  onUpdated,
}: {
  opportunity: InternshipOpportunityRecord | null;
  onClose: () => void;
  onUpdated: (opp: InternshipOpportunityRecord) => void;
}) {
  return (
    <Dialog
      open={Boolean(opportunity)}
      onClose={onClose}
      title="Edit Internship Opportunity"
      description="Update details or explicitly reopen a CLOSED/FILLED opportunity by adding capacity."
      className="max-w-xl"
    >
      {opportunity ? (
        <OpportunityEditFormBody
          opportunity={opportunity}
          onUpdated={onUpdated}
          onClose={onClose}
        />
      ) : null}
    </Dialog>
  );
}

export function StudentSelectorPanel({ tenantId }: { tenantId: string }) {
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [search, setSearch] = useState("");
  const [departmentFilter, setDepartmentFilter] = useState("");

  const deptsQuery = useQuery({
    queryKey: tenantQueryKey(tenantId, "industryops-departments-list"),
    queryFn: listIndustryOpsDepartments,
    enabled: Boolean(tenantId),
  });

  const studentsQuery = useQuery({
    queryKey: tenantQueryKey(
      tenantId,
      "industryops-student-selector",
      page,
      pageSize,
      departmentFilter,
      search
    ),
    queryFn: () =>
      listIndustryOpsStudents({
        page,
        page_size: pageSize,
        department_id: departmentFilter || undefined,
        search: search.trim() || undefined,
      }),
    enabled: Boolean(tenantId),
  });

  const deptLabelById = new Map(
    (deptsQuery.data ?? []).map((d) => [d.id, `${d.code} — ${d.name}`])
  );

  const columns: DataTableColumn<IndustryOpsStudentSelectorRecord>[] = [
    {
      id: "roll",
      header: "Roll Number",
      cell: (row) => (
        <span className="font-mono text-[12px] font-medium text-[var(--foreground)]">
          {row.roll_number}
        </span>
      ),
    },
    {
      id: "name",
      header: "Student Name",
      cell: (row) => (
        <span className="text-[13px] font-medium text-[var(--foreground)]">
          {row.full_name}
        </span>
      ),
    },
    {
      id: "program",
      header: "Program / Semester",
      cell: (row) => (
        <div className="text-[12px] text-[var(--muted-foreground)]">
          <p className="text-[var(--foreground)]">{row.program || "—"}</p>
          <p>
            Sem {row.current_semester ?? "—"} · Batch {row.graduation_year ?? "—"}
          </p>
        </div>
      ),
    },
    {
      id: "dept",
      header: "Department",
      cell: (row) => (
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {deptLabelById.get(row.department_id) ?? row.department_id}
        </span>
      ),
    },
    {
      id: "status",
      header: "Academic Status",
      cell: (row) => <Badge variant="outline">{row.status}</Badge>,
    },
  ];

  return (
    <div className="space-y-4">
      <div
        aria-label="Student Privacy Policy Notice"
        className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-3.5 py-2.5 text-[12px] text-[var(--muted-foreground)]"
      >
        <ShieldAlert
          className="mt-0.5 size-4 shrink-0 text-[var(--foreground)]"
          aria-hidden="true"
        />
        <p>
          <strong className="text-[var(--foreground)]">
            M6-PO-06 / D-03 Academic Selector Boundary:
          </strong>{" "}
          Strictly read-only 9 academic fields for authorized internal officers. Email,
          phone, DOB, Aadhaar, and home address are excluded; WITHDRAWN students are
          suppressed. Student nomination remains blocked pending GOV-024.
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <div className="relative min-w-[220px] flex-1">
          <Search
            className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-[var(--muted-foreground)]"
            aria-hidden="true"
          />
          <Input
            aria-label="Search student selector"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(1);
            }}
            placeholder="Search roll number, full name, or program…"
            className="pl-8"
          />
        </div>
        <Select
          aria-label="Filter students by department"
          value={departmentFilter}
          onChange={(e) => {
            setDepartmentFilter(e.target.value);
            setPage(1);
          }}
          className="w-full sm:w-56"
        >
          <option value="">All Scoped Departments</option>
          {(deptsQuery.data ?? []).map((d) => (
            <option key={d.id} value={d.id}>
              {d.code} — {d.name}
            </option>
          ))}
        </Select>
      </div>

      <DataTable
        columns={columns}
        rows={studentsQuery.data?.results ?? []}
        getRowKey={(row) => row.id}
        isLoading={studentsQuery.isLoading}
        error={
          studentsQuery.isError
            ? toIndustryOpsFormError(
                studentsQuery.error,
                "Failed to load student selector."
              )
            : null
        }
        onRetry={() => studentsQuery.refetch()}
        emptyTitle="No eligible academic profiles in scope"
        emptyDescription="Only non-WITHDRAWN students inside your assigned campus or department appear here."
        pagination={
          studentsQuery.data
            ? {
                page,
                pageSize,
                totalCount: studentsQuery.data.count,
                onPageChange: setPage,
                onPageSizeChange: (next) => {
                  setPageSize(next);
                  setPage(1);
                },
              }
            : undefined
        }
      />
    </div>
  );
}

export function InternshipCertificateDialog({
  internship,
  canManage,
  onClose,
  onUpdated,
}: {
  internship: StudentInternshipRecord | null;
  canManage: boolean;
  onClose: () => void;
  onUpdated: (row: StudentInternshipRecord) => void;
}) {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [phase, setPhase] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  const uploadMut = useMutation({
    mutationFn: async () => {
      if (!internship || !selectedFile) {
        throw new Error("Please select a .pdf certificate file first.");
      }
      return uploadAndLinkInternshipCertificatePdf({
        internshipId: internship.id,
        file: selectedFile,
        expectedUpdatedAt: internship.updated_at,
        onPhaseChange: setPhase,
      });
    },
    onSuccess: (updated) => {
      setSelectedFile(null);
      setPhase(null);
      onUpdated(updated);
      onClose();
    },
    onError: (err) => {
      setPhase(null);
      const mapped = toIndustryOpsFormError(
        err,
        "Certificate upload or PDF verification failed."
      );
      setFormError(mapped.message);
    },
  });

  const downloadMut = useMutation({
    mutationFn: async () => {
      if (!internship) {
        throw new Error("No internship selected.");
      }
      return getInternshipCertificateDownloadUrl(internship.id);
    },
    onSuccess: (res) => {
      window.open(res.download_url, "_blank", "noopener,noreferrer");
    },
    onError: (err) => {
      const mapped = toIndustryOpsFormError(
        err,
        "Unable to generate private certificate download link."
      );
      setFormError(mapped.message);
    },
  });

  return (
    <Dialog
      open={Boolean(internship)}
      onClose={onClose}
      title="Completion Certificate PDF"
      description="Strict PDF-only private S3 storage (.pdf + application/pdf + full structure verification)."
      className="max-w-lg"
    >
      {internship ? (
        <div className="space-y-4">
          {formError ? <ErrorState message={formError} /> : null}

          <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-3.5 py-2.5 text-[12px]">
            <p className="font-medium text-[var(--foreground)]">
              Placement ID: <span className="font-mono">{internship.id}</span>
            </p>
            <p className="mt-0.5 text-[var(--muted-foreground)]">
              Role: {internship.role_title} · Started{" "}
              {formatIsoDateShort(internship.start_date)}
            </p>
            <p className="mt-1 text-[var(--muted-foreground)]">
              Current certificate:{" "}
              <span className="font-medium text-[var(--foreground)]">
                {internship.has_certificate
                  ? `${internship.certificate_filename ?? "certificate.pdf"} (${internship.certificate_upload_status ?? "LINKED"})`
                  : "None attached"}
              </span>
            </p>
          </div>

          {internship.has_certificate ? (
            <div className="flex justify-start">
              <Button
                type="button"
                variant="outline"
                onClick={() => {
                  setFormError(null);
                  downloadMut.mutate();
                }}
                disabled={downloadMut.isPending}
              >
                <FileCheck2 className="mr-1.5 size-4" aria-hidden="true" />
                {downloadMut.isPending ? "Signing URL…" : "Download Signed PDF"}
              </Button>
            </div>
          ) : null}

          {canManage ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                setFormError(null);
                if (!selectedFile) {
                  setFormError("Please select a .pdf certificate file.");
                  return;
                }
                const check = validateInternshipCertificatePdfFile(selectedFile);
                if ("error" in check) {
                  setFormError(check.error);
                  return;
                }
                uploadMut.mutate();
              }}
              className="space-y-3 border-t border-[var(--border)] pt-3"
            >
              <div className="space-y-1.5">
                <label
                  htmlFor="internship-cert-file"
                  className="block text-[12px] font-medium text-[var(--foreground)]"
                >
                  Upload Verified Completion Certificate (.pdf only, max 25 MB)
                </label>
                <Input
                  id="internship-cert-file"
                  type="file"
                  accept="application/pdf,.pdf"
                  onChange={(e) => {
                    setFormError(null);
                    setSelectedFile(e.target.files?.[0] ?? null);
                  }}
                />
              </div>
              {phase ? (
                <p className="text-[12px] text-[var(--muted-foreground)]">{phase}</p>
              ) : null}
              <div className="flex justify-end gap-2">
                <Button type="button" variant="outline" onClick={onClose}>
                  Close
                </Button>
                <Button type="submit" disabled={uploadMut.isPending}>
                  {uploadMut.isPending ? "Uploading…" : "Upload & Link Certificate"}
                </Button>
              </div>
            </form>
          ) : null}
        </div>
      ) : null}
    </Dialog>
  );
}
