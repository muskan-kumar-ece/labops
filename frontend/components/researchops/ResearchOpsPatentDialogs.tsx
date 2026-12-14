"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  PatentStatusBadge,
  VerificationStatusBadge,
  formatResearchOpsDate,
} from "@/components/researchops/ResearchOpsBadges";
import { canReadResearchOpsMembers } from "@/components/researchops/ResearchOpsHelpers";
import { ErrorState } from "@/components/shared/ErrorState";
import { FileUploader } from "@/components/shared/FileUploader";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  RESEARCHOPS_PATENT_DOC_ALLOWED_EXTENSIONS,
  createPatent,
  createSubmissionIdempotencyKey,
  getFileDownloadUrl,
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
  listAllResearchOpsMembers,
  listAllResearchProjects,
  resubmitPatent,
  toResearchOpsFormError,
  updatePatent,
  verifyPatent,
} from "@/lib/api/researchops";
import type {
  Patent,
  PatentStatusEnum,
  ResearchOpsFormError,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const PATENT_STAGES: PatentStatusEnum[] = [
  "FILED",
  "PUBLISHED",
  "EXAMINATION",
  "GRANTED",
  "ABANDONED",
  "REJECTED",
];

function PatentCreateEditForm({
  editing,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  editing: Patent | null;
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const membership = auth?.membership;
  const isEdit = Boolean(editing);

  const canMembers = canReadResearchOpsMembers(can);
  const canProjects = can("researchops.projects.view");

  const campusesQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "campuses", "all") : ["idle"],
    queryFn: listAllOrganizationCampuses,
    enabled: Boolean(tenantId),
  });
  const departmentsQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "departments", "all") : ["idle"],
    queryFn: listAllOrganizationDepartments,
    enabled: Boolean(tenantId),
  });
  const projectsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "projects", "picker")
      : ["idle"],
    queryFn: () => listAllResearchProjects(),
    enabled: Boolean(tenantId && canProjects),
  });
  const membersQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "members", "all")
      : ["idle"],
    queryFn: () => listAllResearchOpsMembers(),
    enabled: Boolean(tenantId && canMembers),
  });

  const campuses = campusesQuery.data ?? [];
  const departments = departmentsQuery.data ?? [];

  const [campusId, setCampusId] = useState(
    editing?.campus_id ?? membership?.primary_campus_id ?? ""
  );
  const [departmentId, setDepartmentId] = useState(
    editing?.department_id ?? membership?.primary_department_id ?? ""
  );
  const [researchProjectId, setResearchProjectId] = useState(
    editing?.research_project_id ?? ""
  );
  const [title, setTitle] = useState(editing?.title ?? "");
  const [applicationNumber, setApplicationNumber] = useState(
    editing?.application_number ?? ""
  );
  const [patentNumber, setPatentNumber] = useState(editing?.patent_number ?? "");
  const [jurisdiction, setJurisdiction] = useState(editing?.jurisdiction ?? "IN");
  const [filingDate, setFilingDate] = useState(editing?.filing_date ?? "");
  const [grantDate, setGrantDate] = useState(editing?.grant_date ?? "");
  const [status, setStatus] = useState<PatentStatusEnum>(editing?.status ?? "FILED");
  const [leadInventorId, setLeadInventorId] = useState(
    editing?.lead_inventor_membership_id ?? ""
  );
  const [documentFileId, setDocumentFileId] = useState<string | null>(
    editing?.document_file_id ?? null
  );
  const [idempotencyKey, setIdempotencyKey] = useState(() =>
    createSubmissionIdempotencyKey()
  );
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const visibleDepartments = campusId
    ? departments.filter((d) => d.campus_id === campusId)
    : departments;
  const rotateKey = () => setIdempotencyKey(createSubmissionIdempotencyKey());

  const mutation = useMutation({
    mutationFn: () =>
      isEdit && editing
        ? updatePatent(editing.id, {
            campus_id: campusId,
            department_id: departmentId,
            research_project_id: researchProjectId || null,
            title: title.trim(),
            application_number: applicationNumber.trim(),
            patent_number: patentNumber.trim(),
            jurisdiction: jurisdiction.trim().toUpperCase(),
            filing_date: filingDate,
            grant_date: grantDate || null,
            status,
            lead_inventor_membership_id: leadInventorId || null,
            document_file_id: documentFileId,
            expected_updated_at: editing.updated_at,
          })
        : createPatent(
            {
              campus_id: campusId,
              department_id: departmentId,
              research_project_id: researchProjectId || null,
              title: title.trim(),
              application_number: applicationNumber.trim(),
              patent_number: patentNumber.trim(),
              jurisdiction: jurisdiction.trim().toUpperCase() || "IN",
              filing_date: filingDate,
              grant_date: grantDate || null,
              status,
              lead_inventor_membership_id: leadInventorId || null,
              document_file_id: documentFileId,
            },
            { idempotencyKey }
          ),
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) => setError(toResearchOpsFormError(err, "Unable to save patent.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!campusId || !departmentId) {
      setError({ message: "Campus and department are required." });
      return;
    }
    if (!title.trim() || !applicationNumber.trim() || !filingDate) {
      setError({ message: "Title, application number, and filing date are required." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          message={error.message}
          requestId={error.requestId}
          onRetry={
            error.status === 409 && isEdit
              ? () => {
                  onRefreshStale();
                  onClose();
                }
              : undefined
          }
        />
      ) : null}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label htmlFor="pat-form-campus" className="mb-1 block text-[12px] font-medium">
            Campus
          </label>
          <Select
            id="pat-form-campus"
            required
            value={campusId}
            onChange={(e) => {
              const next = e.target.value;
              setCampusId(next);
              if (
                departmentId &&
                next &&
                !departments.some((d) => d.id === departmentId && d.campus_id === next)
              ) {
                setDepartmentId("");
              }
              rotateKey();
            }}
          >
            <option value="">Select campus</option>
            {campuses.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} ({c.code})
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label htmlFor="pat-form-dept" className="mb-1 block text-[12px] font-medium">
            Department
          </label>
          <Select
            id="pat-form-dept"
            required
            value={departmentId}
            onChange={(e) => {
              setDepartmentId(e.target.value);
              rotateKey();
            }}
          >
            <option value="">Select department</option>
            {visibleDepartments.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name} ({d.code})
              </option>
            ))}
          </Select>
        </div>

        <div className="sm:col-span-2">
          <label htmlFor="pat-form-title" className="mb-1 block text-[12px] font-medium">
            Patent / Invention Title
          </label>
          <Input
            id="pat-form-title"
            required
            maxLength={255}
            value={title}
            onChange={(e) => {
              setTitle(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label htmlFor="pat-form-app" className="mb-1 block text-[12px] font-medium">
            Application number
          </label>
          <Input
            id="pat-form-app"
            variant="monospace"
            required
            value={applicationNumber}
            onChange={(e) => {
              setApplicationNumber(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label htmlFor="pat-form-juris" className="mb-1 block text-[12px] font-medium">
            Jurisdiction
          </label>
          <Input
            id="pat-form-juris"
            variant="monospace"
            required
            maxLength={40}
            placeholder="IN / US / WO / EP"
            value={jurisdiction}
            onChange={(e) => {
              setJurisdiction(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label htmlFor="pat-form-stage" className="mb-1 block text-[12px] font-medium">
            Prosecution stage
          </label>
          <Select
            id="pat-form-stage"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value as PatentStatusEnum);
              rotateKey();
            }}
          >
            {PATENT_STAGES.map((st) => (
              <option key={st} value={st}>
                {st}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label htmlFor="pat-form-num" className="mb-1 block text-[12px] font-medium">
            Granted patent number (if granted)
          </label>
          <Input
            id="pat-form-num"
            variant="monospace"
            maxLength={80}
            value={patentNumber}
            onChange={(e) => {
              setPatentNumber(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label htmlFor="pat-form-filing" className="mb-1 block text-[12px] font-medium">
            Filing date
          </label>
          <Input
            id="pat-form-filing"
            type="date"
            required
            value={filingDate}
            onChange={(e) => {
              setFilingDate(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label htmlFor="pat-form-grant" className="mb-1 block text-[12px] font-medium">
            Grant date (optional)
          </label>
          <Input
            id="pat-form-grant"
            type="date"
            value={grantDate}
            onChange={(e) => {
              setGrantDate(e.target.value);
              rotateKey();
            }}
          />
        </div>

        {canMembers ? (
          <div>
            <label htmlFor="pat-form-lead" className="mb-1 block text-[12px] font-medium">
              Lead inventor (optional)
            </label>
            <Select
              id="pat-form-lead"
              value={leadInventorId}
              onChange={(e) => {
                setLeadInventorId(e.target.value);
                rotateKey();
              }}
            >
              <option value="">Unassigned</option>
              {(membersQuery.data ?? []).map((m) => (
                <option key={m.id} value={m.id}>
                  {m.full_name}
                </option>
              ))}
            </Select>
          </div>
        ) : null}

        {canProjects ? (
          <div>
            <label htmlFor="pat-form-proj" className="mb-1 block text-[12px] font-medium">
              Linked Research Project (optional)
            </label>
            <Select
              id="pat-form-proj"
              value={researchProjectId}
              onChange={(e) => {
                setResearchProjectId(e.target.value);
                rotateKey();
              }}
            >
              <option value="">Independent filing</option>
              {(projectsQuery.data ?? []).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.project_code} — {p.title}
                </option>
              ))}
            </Select>
          </div>
        ) : null}
      </div>

      <FileUploader
        module="researchops"
        resourceType="patent"
        resourceId={editing?.id}
        accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        allowedExtensions={[...RESEARCHOPS_PATENT_DOC_ALLOWED_EXTENSIONS]}
        label="Patent specification / certificate (Optional PDF or DOCX)"
        helperText="Optional scanned or electronic patent filing specification (.pdf, .docx)."
        onUploaded={(rec) => {
          setDocumentFileId(rec.id);
          rotateKey();
        }}
      />

      <div className="flex justify-end gap-2 pt-2">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={mutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          {isEdit ? "Update Filing" : "Submit Patent Filing"}
        </Button>
      </div>
    </form>
  );
}

export function PatentFormDialog({
  open,
  onClose,
  editing,
  onSuccess,
  onRefreshStale,
}: {
  open: boolean;
  onClose: () => void;
  editing: Patent | null;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={editing ? "Edit Patent Filing Metadata" : "Submit Institutional Patent"}
      description={
        editing
          ? "Bibliographic fields remain editable while verification is SUBMITTED or REJECTED."
          : "Register a patent filing for institutional verification."
      }
      className="max-w-2xl"
    >
      {open ? (
        <PatentCreateEditForm
          key={editing ? `${editing.id}:${editing.updated_at}` : "create"}
          editing={editing}
          onClose={onClose}
          onSuccess={onSuccess}
          onRefreshStale={onRefreshStale}
        />
      ) : null}
    </Dialog>
  );
}

function PatentProsecutionForm({
  patent,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  patent: Patent;
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  const [status, setStatus] = useState<PatentStatusEnum>(patent.status);
  const [patentNumber, setPatentNumber] = useState(patent.patent_number);
  const [grantDate, setGrantDate] = useState(patent.grant_date ?? "");
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      updatePatent(patent.id, {
        status,
        patent_number: patentNumber.trim(),
        grant_date: grantDate || null,
        expected_updated_at: patent.updated_at,
      }),
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) =>
      setError(toResearchOpsFormError(err, "Unable to update prosecution status.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      <div className="rounded-[var(--radius-md)] border border-[var(--info)] bg-[var(--info-subtle)] px-3 py-2 text-[12px]">
        PO-M56-03 Prosecution Update: Bibliographic metadata ({patent.jurisdiction}{" "}
        {patent.application_number}) is locked after verification. Updating prosecution
        stage preserves VERIFIED status.
      </div>
      {error ? (
        <ErrorState
          message={error.message}
          requestId={error.requestId}
          onRetry={
            error.status === 409
              ? () => {
                  onRefreshStale();
                  onClose();
                }
              : undefined
          }
        />
      ) : null}

      <div className="space-y-3">
        <div>
          <label htmlFor="pat-pros-stage" className="mb-1 block text-[12px] font-medium">
            Prosecution stage
          </label>
          <Select
            id="pat-pros-stage"
            value={status}
            onChange={(e) => setStatus(e.target.value as PatentStatusEnum)}
          >
            {PATENT_STAGES.map((st) => (
              <option key={st} value={st}>
                {st}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label htmlFor="pat-pros-num" className="mb-1 block text-[12px] font-medium">
            Granted patent number
          </label>
          <Input
            id="pat-pros-num"
            variant="monospace"
            maxLength={80}
            value={patentNumber}
            onChange={(e) => setPatentNumber(e.target.value)}
          />
        </div>

        <div>
          <label htmlFor="pat-pros-grant" className="mb-1 block text-[12px] font-medium">
            Grant date
          </label>
          <Input
            id="pat-pros-grant"
            type="date"
            value={grantDate}
            onChange={(e) => setGrantDate(e.target.value)}
          />
        </div>
      </div>

      <div className="flex justify-end gap-2 pt-2">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={mutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          Update Prosecution
        </Button>
      </div>
    </form>
  );
}

export function PatentProsecutionDialog({
  patent,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  patent: Patent | null;
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  return (
    <Dialog
      open={Boolean(patent)}
      onClose={onClose}
      title="Update Patent Prosecution Status"
      description={patent?.title ?? ""}
    >
      {patent ? (
        <PatentProsecutionForm
          key={`${patent.id}:${patent.updated_at}`}
          patent={patent}
          onClose={onClose}
          onSuccess={onSuccess}
          onRefreshStale={onRefreshStale}
        />
      ) : null}
    </Dialog>
  );
}

export function PatentDetailDialog({
  patent,
  onClose,
}: {
  patent: Patent | null;
  onClose: () => void;
}) {
  const [downloadError, setDownloadError] = useState<ResearchOpsFormError | null>(null);

  async function handleDownload(fileId: string) {
    setDownloadError(null);
    try {
      const link = await getFileDownloadUrl(fileId);
      window.open(link.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setDownloadError(toResearchOpsFormError(err, "Unable to fetch patent document."));
    }
  }

  return (
    <Dialog
      open={Boolean(patent)}
      onClose={onClose}
      title={patent?.title ?? "Patent Detail"}
      description="Filing metadata, prosecution stage, and verification record."
      className="max-w-xl"
    >
      {patent ? (
        <div className="space-y-4 text-[13px]">
          {downloadError ? (
            <ErrorState
              message={downloadError.message}
              requestId={downloadError.requestId}
            />
          ) : null}
          <div className="flex flex-wrap gap-2">
            <PatentStatusBadge status={patent.status} />
            <VerificationStatusBadge status={patent.verification_status} />
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <p className="text-[11px] uppercase text-[var(--muted-foreground)]">
                Jurisdiction &amp; Application No.
              </p>
              <p className="font-mono">
                {patent.jurisdiction} · {patent.application_number}
              </p>
            </div>
            <div>
              <p className="text-[11px] uppercase text-[var(--muted-foreground)]">
                Granted Patent No.
              </p>
              <p className="font-mono">{patent.patent_number || "—"}</p>
            </div>
            <div>
              <p className="text-[11px] uppercase text-[var(--muted-foreground)]">
                Filing / Grant Date
              </p>
              <p>
                {formatResearchOpsDate(patent.filing_date)} →{" "}
                {formatResearchOpsDate(patent.grant_date)}
              </p>
            </div>
            <div>
              <p className="text-[11px] uppercase text-[var(--muted-foreground)]">
                Lead Inventor
              </p>
              <p>{patent.lead_inventor_name || "Unassigned"}</p>
            </div>
            <div>
              <p className="text-[11px] uppercase text-[var(--muted-foreground)]">
                Created By
              </p>
              <p>{patent.created_by_name}</p>
            </div>
            <div>
              <p className="text-[11px] uppercase text-[var(--muted-foreground)]">
                Verified By
              </p>
              <p>
                {patent.verified_by_name
                  ? `${patent.verified_by_name} (${formatResearchOpsDate(patent.verified_at)})`
                  : "Pending"}
              </p>
            </div>
          </div>

          {patent.document_file_id ? (
            <div className="flex justify-end">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void handleDownload(patent.document_file_id!)}
              >
                <Download className="size-3.5" aria-hidden="true" />
                <span>Download Attached Specification</span>
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}
    </Dialog>
  );
}

function PatentVerifyForm({
  patent,
  initialDecision,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  patent: Patent;
  initialDecision: "VERIFIED" | "REJECTED";
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  const [decision, setDecision] = useState<"VERIFIED" | "REJECTED">(initialDecision);
  const [remarks, setRemarks] = useState("");
  const [idempotencyKey, setIdempotencyKey] = useState(() =>
    createSubmissionIdempotencyKey()
  );
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const rotateKey = () => {
    setIdempotencyKey(createSubmissionIdempotencyKey());
  };

  const mutation = useMutation({
    mutationFn: () =>
      verifyPatent(
        patent.id,
        {
          decision,
          remarks: remarks.trim(),
          expected_updated_at: patent.updated_at,
        },
        { idempotencyKey }
      ),
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) =>
      setError(toResearchOpsFormError(err, "Unable to complete verification decision.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (decision === "REJECTED" && !remarks.trim()) {
      setError({ message: "Remarks are required when rejecting a patent." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          message={error.message}
          requestId={error.requestId}
          onRetry={
            error.status === 409
              ? () => {
                  onRefreshStale();
                  onClose();
                }
              : undefined
          }
        />
      ) : null}

      <div>
        <label
          htmlFor="pat-verify-decision"
          className="mb-1 block text-[12px] font-medium"
        >
          Verification decision
        </label>
        <Select
          id="pat-verify-decision"
          value={decision}
          onChange={(e) => {
            setDecision(e.target.value as "VERIFIED" | "REJECTED");
            rotateKey();
          }}
        >
          <option value="VERIFIED">VERIFIED</option>
          <option value="REJECTED">REJECTED</option>
        </Select>
      </div>

      <div>
        <label
          htmlFor="pat-verify-remarks"
          className="mb-1 block text-[12px] font-medium"
        >
          Reviewer remarks {decision === "REJECTED" ? "(Required)" : "(Optional)"}
        </label>
        <Input
          id="pat-verify-remarks"
          required={decision === "REJECTED"}
          placeholder="Document filing verification or rejection feedback"
          value={remarks}
          onChange={(e) => {
            setRemarks(e.target.value);
            rotateKey();
          }}
        />
      </div>

      <div className="flex justify-end gap-2 pt-2">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={mutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          Submit Decision
        </Button>
      </div>
    </form>
  );
}

export function PatentVerifyDialog({
  target,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  target: { patent: Patent; decision: "VERIFIED" | "REJECTED" } | null;
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  return (
    <Dialog
      open={Boolean(target)}
      onClose={onClose}
      title="Patent Verification Decision"
      description={target?.patent.title ?? ""}
    >
      {target ? (
        <PatentVerifyForm
          key={`${target.patent.id}:${target.decision}:${target.patent.updated_at}`}
          patent={target.patent}
          initialDecision={target.decision}
          onClose={onClose}
          onSuccess={onSuccess}
          onRefreshStale={onRefreshStale}
        />
      ) : null}
    </Dialog>
  );
}

function PatentResubmitForm({
  patent,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  patent: Patent;
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  const [remarks, setRemarks] = useState("");
  const [idempotencyKey, setIdempotencyKey] = useState(() =>
    createSubmissionIdempotencyKey()
  );
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const rotateKey = () => {
    setIdempotencyKey(createSubmissionIdempotencyKey());
  };

  const mutation = useMutation({
    mutationFn: () =>
      resubmitPatent(
        patent.id,
        {
          remarks: remarks.trim(),
          expected_updated_at: patent.updated_at,
        },
        { idempotencyKey }
      ),
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) => setError(toResearchOpsFormError(err, "Unable to resubmit patent.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          message={error.message}
          requestId={error.requestId}
          onRetry={
            error.status === 409
              ? () => {
                  onRefreshStale();
                  onClose();
                }
              : undefined
          }
        />
      ) : null}

      <div>
        <label
          htmlFor="pat-resubmit-remarks"
          className="mb-1 block text-[12px] font-medium"
        >
          Resubmission note
        </label>
        <Input
          id="pat-resubmit-remarks"
          placeholder="Describe filing corrections completed"
          value={remarks}
          onChange={(e) => {
            setRemarks(e.target.value);
            rotateKey();
          }}
        />
      </div>

      <div className="flex justify-end gap-2 pt-2">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={mutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          Resubmit Patent Filing
        </Button>
      </div>
    </form>
  );
}

export function PatentResubmitDialog({
  patent,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  patent: Patent | null;
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  return (
    <Dialog
      open={Boolean(patent)}
      onClose={onClose}
      title="Resubmit Rejected Patent"
      description={
        patent
          ? `Execute REJECTED -> SUBMITTED workflow transition for "${patent.title}".`
          : ""
      }
    >
      {patent ? (
        <PatentResubmitForm
          key={`${patent.id}:${patent.updated_at}`}
          patent={patent}
          onClose={onClose}
          onSuccess={onSuccess}
          onRefreshStale={onRefreshStale}
        />
      ) : null}
    </Dialog>
  );
}
