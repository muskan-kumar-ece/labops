"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { FileCheck2, RefreshCw, ShieldAlert } from "lucide-react";
import { FormEvent, useRef, useState } from "react";

import { formatIsoDateShort, MouStatusBadge } from "@/components/industryops/MouBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ErrorState } from "@/components/shared/ErrorState";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  CampusRecord,
  createIndustryOpsIdempotencyKey,
  createMou,
  DepartmentRecord,
  listCompanies,
  listIndustryOpsCampuses,
  listIndustryOpsDepartments,
  MouAgreementRecord,
  MouRenewalStatus,
  MouRenewResponse,
  renewMou,
  toIndustryOpsFormError,
  updateMou,
  uploadAndLinkMouSignedPdf,
  validateMouSignedPdfFile,
} from "@/lib/api/industryops";
import { ActiveMembership } from "@/lib/auth/types";

function filterScopedOrgUnits(
  campuses: CampusRecord[],
  departments: DepartmentRecord[],
  membership?: ActiveMembership | null
) {
  if (!membership || membership.scope_level === "TENANT") {
    return { campuses, departments, isTenantScope: true };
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
  const filteredCampuses =
    allowedCampuses.size > 0
      ? campuses.filter((c) => allowedCampuses.has(c.id))
      : campuses;
  const filteredDepts =
    allowedDepts.size > 0
      ? departments.filter((d) => allowedDepts.has(d.id))
      : allowedCampuses.size > 0
        ? departments.filter((d) => allowedCampuses.has(d.campus_id))
        : departments;
  return {
    campuses: filteredCampuses,
    departments: filteredDepts,
    isTenantScope: false,
  };
}

function MouCreateFormBody({
  tenantId,
  membership,
  defaultCompanyId,
  onCreated,
  onClose,
}: {
  tenantId: string;
  membership?: ActiveMembership | null;
  defaultCompanyId?: string;
  onCreated: (mou: MouAgreementRecord) => void;
  onClose: () => void;
}) {
  const isTenantScope = !membership || membership.scope_level === "TENANT";
  const initialCampus = !isTenantScope
    ? (membership?.scoped_campus_ids[0] ?? membership?.primary_campus_id ?? "")
    : "";
  const initialDept =
    membership?.scope_level === "DEPARTMENT"
      ? (membership.scoped_department_ids[0] ?? membership.primary_department_id ?? "")
      : "";

  const [companyId, setCompanyId] = useState(defaultCompanyId ?? "");
  const [referenceNumber, setReferenceNumber] = useState("");
  const [title, setTitle] = useState("");
  const [campusId, setCampusId] = useState(initialCampus);
  const [departmentId, setDepartmentId] = useState(initialDept);
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [scopeSummary, setScopeSummary] = useState("");
  const [remarks, setRemarks] = useState("");
  const [idempotencyKey] = useState(() => createIndustryOpsIdempotencyKey());
  const [formError, setFormError] = useState<{
    message: string;
    requestId?: string;
  } | null>(null);

  const companiesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-mou-company-options")
      : ["idle", "industryops-mou-company-options"],
    queryFn: () => listCompanies({ page_size: 100 }),
    enabled: Boolean(tenantId),
  });

  const campusesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-mou-campuses")
      : ["idle", "industryops-mou-campuses"],
    queryFn: () => listIndustryOpsCampuses(),
    enabled: Boolean(tenantId),
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-mou-departments")
      : ["idle", "industryops-mou-departments"],
    queryFn: () => listIndustryOpsDepartments(),
    enabled: Boolean(tenantId),
  });

  const eligibleCompanies = (companiesQuery.data?.results ?? []).filter(
    (c) => c.status !== "INACTIVE"
  );
  const scopedOrgs = filterScopedOrgUnits(
    campusesQuery.data ?? [],
    departmentsQuery.data ?? [],
    membership
  );
  const visibleDepartments = campusId
    ? scopedOrgs.departments.filter((d) => d.campus_id === campusId)
    : scopedOrgs.departments;

  const mutation = useMutation({
    mutationFn: () =>
      createMou(
        {
          company_id: companyId,
          reference_number: referenceNumber.trim(),
          title: title.trim(),
          campus_id: campusId || null,
          department_id: departmentId || null,
          start_date: startDate,
          end_date: endDate || null,
          scope_summary: scopeSummary.trim(),
          status: "DRAFT",
          renewal_status: "NOT_STARTED",
          remarks: remarks.trim(),
        },
        { idempotencyKey }
      ),
    onSuccess: (saved) => onCreated(saved),
    onError: (err) =>
      setFormError(toIndustryOpsFormError(err, "Unable to create draft MoU.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setFormError(null);
    if (!companyId) {
      setFormError({ message: "Select a non-inactive partner company." });
      return;
    }
    if (!referenceNumber.trim()) {
      setFormError({ message: "MoU reference number cannot be blank." });
      return;
    }
    if (!title.trim() || !startDate) {
      setFormError({ message: "Agreement title and start date are required." });
      return;
    }
    if (endDate && endDate < startDate) {
      setFormError({ message: "End date cannot be earlier than start date." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {formError ? (
        <ErrorState
          title="Unable to save Draft MoU"
          message={formError.message}
          requestId={formError.requestId}
        />
      ) : null}

      <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-3 py-2 text-[12px] text-[var(--muted-foreground)]">
        New agreements always start in <strong>DRAFT</strong>. Attach a signed PDF after
        creation to activate the MoU.
      </div>

      <div>
        <label
          htmlFor="mou-create-company"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Partner Company (Prospect / Active){" "}
          <span className="text-[var(--destructive)]">*</span>
        </label>
        <Select
          id="mou-create-company"
          value={companyId}
          onChange={(e) => setCompanyId(e.target.value)}
          required
        >
          <option value="">Select partner company...</option>
          {eligibleCompanies.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name} ({c.status})
            </option>
          ))}
        </Select>
        {companiesQuery.data && eligibleCompanies.length === 0 ? (
          <p className="mt-1 text-[11px] text-[var(--warning)]">
            No active or prospect partner companies found. Inactive companies cannot sign
            new MoUs.
          </p>
        ) : null}
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="mou-create-ref"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Reference Number <span className="text-[var(--destructive)]">*</span>
          </label>
          <Input
            id="mou-create-ref"
            value={referenceNumber}
            onChange={(e) => setReferenceNumber(e.target.value)}
            placeholder="e.g., MOU-IIT-2026-001"
            maxLength={80}
            required
          />
        </div>
        <div>
          <label
            htmlFor="mou-create-title"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Agreement Title <span className="text-[var(--destructive)]">*</span>
          </label>
          <Input
            id="mou-create-title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="e.g., Joint VLSI Research & Internship MoU"
            maxLength={220}
            required
          />
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="mou-create-campus"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Campus Scope (D-07)
          </label>
          <Select
            id="mou-create-campus"
            value={campusId}
            onChange={(e) => {
              const nextCampus = e.target.value;
              setCampusId(nextCampus);
              if (departmentId) {
                const match = scopedOrgs.departments.find((d) => d.id === departmentId);
                if (!match || (nextCampus && match.campus_id !== nextCampus)) {
                  setDepartmentId("");
                }
              }
            }}
          >
            {scopedOrgs.isTenantScope ? (
              <option value="">Institution-wide (All Campuses)</option>
            ) : (
              <option value="">Select campus...</option>
            )}
            {scopedOrgs.campuses.map((c) => (
              <option key={c.id} value={c.id}>
                {c.code} — {c.name}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label
            htmlFor="mou-create-department"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Department Scope
          </label>
          <Select
            id="mou-create-department"
            value={departmentId}
            onChange={(e) => {
              const nextDept = e.target.value;
              setDepartmentId(nextDept);
              if (nextDept) {
                const deptObj = scopedOrgs.departments.find((d) => d.id === nextDept);
                if (deptObj) {
                  setCampusId(deptObj.campus_id);
                }
              }
            }}
          >
            <option value="">
              {membership?.scope_level === "DEPARTMENT"
                ? "Select department..."
                : "Campus / Institution-wide (No specific dept)"}
            </option>
            {visibleDepartments.map((d) => (
              <option key={d.id} value={d.id}>
                {d.code} — {d.name}
              </option>
            ))}
          </Select>
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="mou-create-start"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Start Date <span className="text-[var(--destructive)]">*</span>
          </label>
          <Input
            id="mou-create-start"
            type="date"
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
            required
          />
        </div>
        <div>
          <label
            htmlFor="mou-create-end"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            End Date (Optional)
          </label>
          <Input
            id="mou-create-end"
            type="date"
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
          />
        </div>
      </div>

      <div>
        <label
          htmlFor="mou-create-summary"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Scope Summary
        </label>
        <textarea
          id="mou-create-summary"
          rows={2}
          value={scopeSummary}
          onChange={(e) => setScopeSummary(e.target.value)}
          placeholder="Internships, funded lab sponsorship, joint workshops..."
          className="w-full rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--card)] px-3 py-2 text-[14px] text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
        />
      </div>

      <div>
        <label
          htmlFor="mou-create-remarks"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Initial Remarks
        </label>
        <Input
          id="mou-create-remarks"
          value={remarks}
          onChange={(e) => setRemarks(e.target.value)}
          placeholder="Draft prepared for legal sign-off"
        />
      </div>

      <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] pt-4">
        <Button variant="outline" onClick={onClose} disabled={mutation.isPending}>
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          Create Draft MoU
        </Button>
      </div>
    </form>
  );
}

export function MouCreateDialog({
  open,
  onClose,
  tenantId,
  membership,
  defaultCompanyId,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  tenantId: string;
  membership?: ActiveMembership | null;
  defaultCompanyId?: string;
  onCreated: (mou: MouAgreementRecord) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Register Draft MoU Agreement"
      description="Create a partner MoU starting in DRAFT status with D-07 organizational scope."
      className="max-w-xl"
    >
      {open ? (
        <MouCreateFormBody
          tenantId={tenantId}
          membership={membership}
          defaultCompanyId={defaultCompanyId}
          onCreated={onCreated}
          onClose={onClose}
        />
      ) : null}
    </Dialog>
  );
}

function MouEditFormBody({
  mou,
  onSaved,
  onClose,
}: {
  mou: MouAgreementRecord;
  onSaved: (updated: MouAgreementRecord) => void;
  onClose: () => void;
}) {
  const [referenceNumber, setReferenceNumber] = useState(mou.reference_number);
  const [title, setTitle] = useState(mou.title);
  const [startDate, setStartDate] = useState(mou.start_date);
  const [endDate, setEndDate] = useState(mou.end_date ?? "");
  const [scopeSummary, setScopeSummary] = useState(mou.scope_summary ?? "");
  const [renewalStatus, setRenewalStatus] = useState<MouRenewalStatus>(
    mou.renewal_status
  );
  const [reactivateActive, setReactivateActive] = useState(false);
  const [remarks, setRemarks] = useState("");
  const [formError, setFormError] = useState<{
    message: string;
    requestId?: string;
  } | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      updateMou(mou.id, {
        reference_number: referenceNumber.trim(),
        title: title.trim(),
        start_date: startDate,
        end_date: endDate || null,
        scope_summary: scopeSummary.trim(),
        renewal_status: renewalStatus,
        ...(mou.status === "EXPIRING_SOON" && reactivateActive
          ? { status: "ACTIVE" }
          : {}),
        remarks: remarks.trim(),
        expected_updated_at: mou.updated_at,
      }),
    onSuccess: (updated) => onSaved(updated),
    onError: (err) => setFormError(toIndustryOpsFormError(err, "Unable to update MoU.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setFormError(null);
    if (!referenceNumber.trim() || !title.trim() || !startDate) {
      setFormError({ message: "Reference number, title, and start date are required." });
      return;
    }
    if (endDate && endDate < startDate) {
      setFormError({ message: "End date cannot be earlier than start date." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {formError ? (
        <ErrorState
          title="MoU update failed"
          message={formError.message}
          requestId={formError.requestId}
        />
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="mou-edit-ref"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Reference Number <span className="text-[var(--destructive)]">*</span>
          </label>
          <Input
            id="mou-edit-ref"
            value={referenceNumber}
            onChange={(e) => setReferenceNumber(e.target.value)}
            maxLength={80}
            required
          />
        </div>
        <div>
          <label
            htmlFor="mou-edit-renewal-status"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Renewal Tracking Status
          </label>
          <Select
            id="mou-edit-renewal-status"
            value={renewalStatus}
            onChange={(e) => setRenewalStatus(e.target.value as MouRenewalStatus)}
          >
            <option value="NOT_STARTED">Not Started</option>
            <option value="IN_RENEWAL">In Renewal</option>
            <option value="DECLINED">Declined</option>
          </Select>
        </div>
      </div>

      <div>
        <label
          htmlFor="mou-edit-title"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Agreement Title <span className="text-[var(--destructive)]">*</span>
        </label>
        <Input
          id="mou-edit-title"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          maxLength={220}
          required
        />
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="mou-edit-start"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Start Date <span className="text-[var(--destructive)]">*</span>
          </label>
          <Input
            id="mou-edit-start"
            type="date"
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
            required
          />
        </div>
        <div>
          <label
            htmlFor="mou-edit-end"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            End Date
          </label>
          <Input
            id="mou-edit-end"
            type="date"
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
          />
        </div>
      </div>

      {mou.status === "EXPIRING_SOON" ? (
        <label className="flex items-start gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-3 py-2.5 text-[13px] text-[var(--foreground)]">
          <input
            type="checkbox"
            checked={reactivateActive}
            onChange={(e) => setReactivateActive(e.target.checked)}
            className="mt-0.5 size-4 rounded border-[var(--border-strong)]"
          />
          <span>
            Transition status back to <strong>ACTIVE</strong> (requires extending{" "}
            <code>end_date</code> more than 60 calendar days beyond institution local
            today).
          </span>
        </label>
      ) : null}

      <div>
        <label
          htmlFor="mou-edit-summary"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Scope Summary
        </label>
        <textarea
          id="mou-edit-summary"
          rows={2}
          value={scopeSummary}
          onChange={(e) => setScopeSummary(e.target.value)}
          className="w-full rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--card)] px-3 py-2 text-[14px] text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
        />
      </div>

      <div>
        <label
          htmlFor="mou-edit-remarks"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Update Remarks
        </label>
        <Input
          id="mou-edit-remarks"
          value={remarks}
          onChange={(e) => setRemarks(e.target.value)}
          placeholder="Reason for metadata update or extension"
        />
      </div>

      <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] pt-4">
        <Button variant="outline" onClick={onClose} disabled={mutation.isPending}>
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          Save MoU Changes
        </Button>
      </div>
    </form>
  );
}

export function MouEditDialog({
  mou,
  onClose,
  onSaved,
}: {
  mou: MouAgreementRecord | null;
  onClose: () => void;
  onSaved: (updated: MouAgreementRecord) => void;
}) {
  return (
    <Dialog
      open={Boolean(mou)}
      onClose={onClose}
      title={mou ? `Edit MoU ${mou.reference_number}` : "Edit MoU"}
      description="Updates validate reference uniqueness, date ordering, and optimistic concurrency."
      className="max-w-lg"
    >
      {mou ? <MouEditFormBody mou={mou} onSaved={onSaved} onClose={onClose} /> : null}
    </Dialog>
  );
}

function MouSignedPdfFormBody({
  mou,
  activateOnLink,
  onCompleted,
  onClose,
}: {
  mou: MouAgreementRecord;
  activateOnLink: boolean;
  onCompleted: (updated: MouAgreementRecord) => void;
  onClose: () => void;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [remarks, setRemarks] = useState("");
  const [phaseLabel, setPhaseLabel] = useState<string | null>(null);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const activateExistingMutation = useMutation({
    mutationFn: () =>
      updateMou(mou.id, {
        status: "ACTIVE",
        remarks: remarks.trim() || "Activated MoU with verified signed PDF.",
        expected_updated_at: mou.updated_at,
      }),
    onSuccess: (updated) => onCompleted(updated),
    onError: (err) => setError(toIndustryOpsFormError(err, "Unable to activate MoU.")),
  });

  const uploadMutation = useMutation({
    mutationFn: async (selectedFile: File) => {
      try {
        return await uploadAndLinkMouSignedPdf({
          mouId: mou.id,
          file: selectedFile,
          expectedUpdatedAt: mou.updated_at,
          remarks: remarks.trim(),
          activate: activateOnLink,
          onPhaseChange: setPhaseLabel,
        });
      } finally {
        setPhaseLabel(null);
      }
    },
    onSuccess: (updated) => onCompleted(updated),
    onError: (err) =>
      setError(toIndustryOpsFormError(err, "Signed MoU PDF upload failed.")),
  });

  function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    setError(null);
    const picked = e.target.files?.[0] ?? null;
    if (!picked) {
      setFile(null);
      return;
    }
    const validation = validateMouSignedPdfFile(picked);
    if ("error" in validation) {
      setFile(null);
      setError({ message: validation.error });
      return;
    }
    setFile(picked);
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (activateOnLink && !file) {
      if (mou.signed_document_id) {
        activateExistingMutation.mutate();
        return;
      }
      setError({
        message:
          "Activating a DRAFT MoU requires attaching a valid signed PDF (.pdf / application/pdf).",
      });
      return;
    }
    if (!file) {
      setError({ message: "Select a signed PDF file (.pdf) to upload." });
      return;
    }
    uploadMutation.mutate(file);
  }

  const busy = uploadMutation.isPending || activateExistingMutation.isPending;

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title="Signed PDF verification error"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      {activateOnLink && mou.signed_document_id ? (
        <div className="flex items-start gap-2 rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-3 py-2.5 text-[13px] text-[var(--foreground)]">
          <FileCheck2
            className="mt-0.5 size-4 shrink-0 text-[var(--success)]"
            aria-hidden="true"
          />
          <div>
            <p className="font-medium">
              Attached signed PDF:{" "}
              {mou.signed_document_filename || mou.signed_document_id}
            </p>
            <p className="text-[12px] text-[var(--muted-foreground)]">
              You may activate immediately using this attached PDF or select a replacement
              PDF below.
            </p>
          </div>
        </div>
      ) : null}

      <div>
        <label
          htmlFor="mou-signed-pdf-file"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Signed Agreement PDF (.pdf only){" "}
          {activateOnLink && mou.signed_document_id ? "(Optional replacement)" : "*"}
        </label>
        <input
          ref={inputRef}
          id="mou-signed-pdf-file"
          type="file"
          accept=".pdf,application/pdf"
          onChange={handleFileChange}
          className="block w-full cursor-pointer rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[13px] text-[var(--foreground)] file:mr-3 file:rounded-[var(--radius-sm)] file:border-0 file:bg-[var(--muted)] file:px-3 file:py-1 file:text-[12px] file:font-medium"
        />
        <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
          Strict PDF-only policy: requires <code>.pdf</code> extension,{" "}
          <code>application/pdf</code> MIME type, and valid PDF magic bytes (max 25 MB).
        </p>
      </div>

      <div>
        <label
          htmlFor="mou-pdf-remarks"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Audit Remarks
        </label>
        <Input
          id="mou-pdf-remarks"
          value={remarks}
          onChange={(e) => setRemarks(e.target.value)}
          placeholder={
            activateOnLink
              ? "Signed MoU verified and activated"
              : "Uploaded countersigned agreement PDF"
          }
        />
      </div>

      {phaseLabel ? (
        <p className="text-[12px] font-medium text-[var(--primary)]">{phaseLabel}</p>
      ) : null}

      <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] pt-4">
        <Button variant="outline" onClick={onClose} disabled={busy}>
          Cancel
        </Button>
        <Button type="submit" isLoading={busy}>
          {activateOnLink
            ? file
              ? "Upload PDF & Activate MoU"
              : "Activate MoU"
            : "Upload & Link PDF"}
        </Button>
      </div>
    </form>
  );
}

export function MouSignedPdfDialog({
  mou,
  activateOnLink = false,
  onClose,
  onCompleted,
}: {
  mou: MouAgreementRecord | null;
  activateOnLink?: boolean;
  onClose: () => void;
  onCompleted: (updated: MouAgreementRecord) => void;
}) {
  return (
    <Dialog
      open={Boolean(mou)}
      onClose={onClose}
      title={
        activateOnLink
          ? `Activate MoU ${mou?.reference_number ?? ""}`
          : `Attach Signed PDF (${mou?.reference_number ?? ""})`
      }
      description={
        activateOnLink
          ? "Activating a DRAFT MoU strictly requires a verified signed PDF agreement."
          : "Upload a private countersigned agreement PDF verified via magic-byte & AV checks."
      }
      className="max-w-lg"
    >
      {mou ? (
        <MouSignedPdfFormBody
          mou={mou}
          activateOnLink={activateOnLink}
          onCompleted={onCompleted}
          onClose={onClose}
        />
      ) : null}
    </Dialog>
  );
}

function MouRenewFormBody({
  mou,
  onRenewed,
  onClose,
}: {
  mou: MouAgreementRecord;
  onRenewed: (result: MouRenewResponse) => void;
  onClose: () => void;
}) {
  const [referenceNumber, setReferenceNumber] = useState(`${mou.reference_number}-R1`);
  const [title, setTitle] = useState(mou.title);
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [scopeSummary, setScopeSummary] = useState(mou.scope_summary ?? "");
  const [remarks, setRemarks] = useState("");
  const [idempotencyKey] = useState(() => createIndustryOpsIdempotencyKey());
  const [formError, setFormError] = useState<{
    message: string;
    requestId?: string;
  } | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      renewMou(
        mou.id,
        {
          reference_number: referenceNumber.trim(),
          title: title.trim() || mou.title,
          scope_summary: scopeSummary.trim(),
          start_date: startDate,
          end_date: endDate || null,
          remarks: remarks.trim(),
          expected_updated_at: mou.updated_at,
        },
        { idempotencyKey }
      ),
    onSuccess: (res) => onRenewed(res),
    onError: (err) => setFormError(toIndustryOpsFormError(err, "Unable to renew MoU.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setFormError(null);
    if (!referenceNumber.trim() || !startDate) {
      setFormError({
        message: "Successor reference number and start date are required.",
      });
      return;
    }
    if (endDate && endDate < startDate) {
      setFormError({ message: "Successor end date cannot precede start date." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {formError ? (
        <ErrorState
          title="Successor renewal failed"
          message={formError.message}
          requestId={formError.requestId}
        />
      ) : null}

      <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-3 py-2.5 text-[12px] text-[var(--foreground)]">
        <div className="flex flex-wrap items-center gap-2">
          <RefreshCw className="size-3.5 text-[var(--primary)]" aria-hidden="true" />
          <span className="font-medium">Predecessor {mou.reference_number}</span>
          <MouStatusBadge status={mou.status} />
          <span className="text-[var(--muted-foreground)]">
            ({formatIsoDateShort(mou.start_date)} – {formatIsoDateShort(mou.end_date)})
          </span>
        </div>
        <p className="mt-1 text-[var(--muted-foreground)]">
          Renewing atomically marks this predecessor as <strong>RENEWED</strong> and
          creates a linked successor MoU starting in <strong>DRAFT</strong>.
        </p>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="mou-renew-ref"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            New Successor Reference <span className="text-[var(--destructive)]">*</span>
          </label>
          <Input
            id="mou-renew-ref"
            value={referenceNumber}
            onChange={(e) => setReferenceNumber(e.target.value)}
            maxLength={80}
            required
          />
        </div>
        <div>
          <label
            htmlFor="mou-renew-title"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Successor Title
          </label>
          <Input
            id="mou-renew-title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            maxLength={220}
            required
          />
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="mou-renew-start"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Successor Start Date <span className="text-[var(--destructive)]">*</span>
          </label>
          <Input
            id="mou-renew-start"
            type="date"
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
            required
          />
        </div>
        <div>
          <label
            htmlFor="mou-renew-end"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Successor End Date
          </label>
          <Input
            id="mou-renew-end"
            type="date"
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
          />
        </div>
      </div>

      <div>
        <label
          htmlFor="mou-renew-summary"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Successor Scope Summary
        </label>
        <textarea
          id="mou-renew-summary"
          rows={2}
          value={scopeSummary}
          onChange={(e) => setScopeSummary(e.target.value)}
          className="w-full rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--card)] px-3 py-2 text-[14px] text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
        />
      </div>

      <div>
        <label
          htmlFor="mou-renew-remarks"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Renewal Remarks
        </label>
        <Input
          id="mou-renew-remarks"
          value={remarks}
          onChange={(e) => setRemarks(e.target.value)}
          placeholder="Approved for 3-year successor term"
        />
      </div>

      <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] pt-4">
        <Button variant="outline" onClick={onClose} disabled={mutation.isPending}>
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          Renew & Create Successor
        </Button>
      </div>
    </form>
  );
}

export function MouRenewDialog({
  mou,
  onClose,
  onRenewed,
}: {
  mou: MouAgreementRecord | null;
  onClose: () => void;
  onRenewed: (result: MouRenewResponse) => void;
}) {
  return (
    <Dialog
      open={Boolean(mou)}
      onClose={onClose}
      title={mou ? `Renew MoU ${mou.reference_number}` : "Renew MoU"}
      description="Creates an independent successor MoU linked via predecessor_mou_id."
      className="max-w-lg"
    >
      {mou ? (
        <MouRenewFormBody mou={mou} onRenewed={onRenewed} onClose={onClose} />
      ) : null}
    </Dialog>
  );
}

function MouTerminateFormBody({
  mou,
  onTerminated,
  onClose,
}: {
  mou: MouAgreementRecord;
  onTerminated: (updated: MouAgreementRecord) => void;
  onClose: () => void;
}) {
  const [remarks, setRemarks] = useState("");
  const [formError, setFormError] = useState<{
    message: string;
    requestId?: string;
  } | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      updateMou(mou.id, {
        status: "TERMINATED",
        remarks: remarks.trim() || "Agreement terminated by authorized officer.",
        expected_updated_at: mou.updated_at,
      }),
    onSuccess: (updated) => onTerminated(updated),
    onError: (err) =>
      setFormError(toIndustryOpsFormError(err, "Unable to terminate MoU.")),
  });

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        setFormError(null);
        mutation.mutate();
      }}
      className="space-y-4"
    >
      {formError ? (
        <ErrorState
          title="Termination failed"
          message={formError.message}
          requestId={formError.requestId}
        />
      ) : null}

      <div className="flex items-start gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-3 py-2.5 text-[13px] text-[var(--foreground)]">
        <ShieldAlert
          className="mt-0.5 size-4 shrink-0 text-[var(--destructive)]"
          aria-hidden="true"
        />
        <p>
          Terminating <strong>{mou.reference_number}</strong> is permanent. Terminated
          MoUs retain full historical audit records and cannot return to ACTIVE or be
          renewed.
        </p>
      </div>

      <div>
        <label
          htmlFor="mou-terminate-remarks"
          className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
        >
          Termination Remarks
        </label>
        <Input
          id="mou-terminate-remarks"
          value={remarks}
          onChange={(e) => setRemarks(e.target.value)}
          placeholder="Reason for ending agreement"
        />
      </div>

      <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] pt-4">
        <Button variant="outline" onClick={onClose} disabled={mutation.isPending}>
          Cancel
        </Button>
        <Button type="submit" variant="destructive" isLoading={mutation.isPending}>
          Confirm Termination
        </Button>
      </div>
    </form>
  );
}

export function MouTerminateDialog({
  mou,
  onClose,
  onTerminated,
}: {
  mou: MouAgreementRecord | null;
  onClose: () => void;
  onTerminated: (updated: MouAgreementRecord) => void;
}) {
  return (
    <Dialog
      open={Boolean(mou)}
      onClose={onClose}
      title={mou ? `Terminate MoU ${mou.reference_number}` : "Terminate MoU"}
      description="Marks this agreement terminally TERMINATED in immutable audit history."
    >
      {mou ? (
        <MouTerminateFormBody mou={mou} onTerminated={onTerminated} onClose={onClose} />
      ) : null}
    </Dialog>
  );
}
