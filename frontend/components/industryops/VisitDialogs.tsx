"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { RefreshCw, ShieldAlert } from "lucide-react";
import { FormEvent, useRef, useState } from "react";

import {
  formatIsoDateShort,
  formatOrgScopeLabel,
} from "@/components/industryops/MouBadges";
import { PaginatedSearchSelect } from "@/components/industryops/PaginatedSearchSelect";
import { VisitStatusBadge } from "@/components/industryops/VisitBadges";
import {
  filterVisitSessionScopedDepartments,
  getDefaultDepartmentId,
  getTenantTodayIso,
  isVisitSessionSelfOnlyActor,
  resolveSafeTimeZone,
} from "@/components/industryops/VisitSessionTime";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ErrorState } from "@/components/shared/ErrorState";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  CompanyOptionRecord,
  createIndustryOpsIdempotencyKey,
  createVisit,
  formatCandidateMemberLabel,
  formatCompanyOptionLabel,
  getVisit,
  IndustryOpsCandidateMember,
  IndustryOpsFormError,
  IndustryOpsVisitRecord,
  IndustryVisitStatus,
  listCompanyOptions,
  listIndustryOpsCandidateMembers,
  listIndustryOpsDepartments,
  toIndustryOpsFormError,
  updateVisit,
} from "@/lib/api/industryops";
import type { AuthContextPayload } from "@/lib/auth/types";

function VisitFormBody({
  auth,
  visit,
  onSaved,
  onClose,
}: {
  auth: AuthContextPayload | null;
  visit: IndustryOpsVisitRecord | null;
  onSaved: (saved: IndustryOpsVisitRecord, message: string) => void;
  onClose: () => void;
}) {
  const tenantId = auth?.active_tenant?.id ?? "";
  const membership = auth?.membership ?? null;
  const tenantTz = resolveSafeTimeZone(auth?.active_tenant?.timezone);
  const tenantToday = getTenantTodayIso(tenantTz);
  const selfOnly = isVisitSessionSelfOnlyActor(auth);
  const isEdit = visit !== null;
  const isCompletedCorrection = visit?.status === "COMPLETED";

  const [activeVisit, setActiveVisit] = useState<IndustryOpsVisitRecord | null>(visit);
  const idempotencyKeyRef = useRef<string>(createIndustryOpsIdempotencyKey());

  const [status, setStatus] = useState<IndustryVisitStatus>(visit?.status ?? "PLANNED");
  const [companyId, setCompanyId] = useState(visit?.company_id ?? "");
  const [departmentId, setDepartmentId] = useState(visit?.department_id ?? "");
  const [leadFacultyId, setLeadFacultyId] = useState(
    visit?.lead_faculty_membership_id ?? membership?.id ?? ""
  );
  const [visitDate, setVisitDate] = useState(visit?.visit_date ?? tenantToday);
  const [purpose, setPurpose] = useState(visit?.purpose ?? "");
  const [participantCount, setParticipantCount] = useState(
    visit !== null ? String(visit.participant_count) : "1"
  );
  const [summary, setSummary] = useState(visit?.summary ?? "");
  const [formError, setFormError] = useState<IndustryOpsFormError | null>(null);
  const [reloadingLatest, setReloadingLatest] = useState(false);

  const departmentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-departments-form")
      : ["idle", "industryops-departments-form"],
    queryFn: listIndustryOpsDepartments,
    enabled: Boolean(tenantId && !isCompletedCorrection),
  });

  const scopedDepartments = filterVisitSessionScopedDepartments(
    departmentsQuery.data ?? [],
    membership
  );
  const effectiveDepartmentId =
    departmentId || getDefaultDepartmentId(membership, scopedDepartments);
  const effectiveLeadId = selfOnly
    ? (membership?.id ?? leadFacultyId)
    : leadFacultyId || (membership?.id ?? "");

  const saveMutation = useMutation({
    mutationFn: async () => {
      const cleanPurpose = purpose.trim();
      const cleanSummary = summary.trim();
      if (!cleanPurpose) {
        throw new Error("Visit purpose cannot be blank.");
      }
      if (!/^\d+$/.test(participantCount.trim())) {
        throw new Error("Participant count must be a whole number (0 or greater).");
      }
      const parsedParticipants = Number(participantCount.trim());
      if (status === "COMPLETED" && !cleanSummary) {
        throw new Error("Non-blank summary is required for COMPLETED visits.");
      }
      if (!isEdit && status === "PLANNED" && visitDate < tenantToday) {
        throw new Error(
          `Planned visit date cannot precede tenant local today (${tenantToday} in ${tenantTz}).`
        );
      }
      if (status === "COMPLETED" && visitDate > tenantToday) {
        throw new Error(
          `Completed visit date cannot exceed tenant local today (${tenantToday} in ${tenantTz}).`
        );
      }

      if (!activeVisit) {
        if (!companyId) {
          throw new Error("Select a PROSPECT or ACTIVE partner company.");
        }
        if (!effectiveDepartmentId) {
          throw new Error("Select a hosting department.");
        }
        return createVisit(
          {
            company_id: companyId,
            department_id: effectiveDepartmentId,
            lead_faculty_membership_id: effectiveLeadId || undefined,
            visit_date: visitDate,
            purpose: cleanPurpose,
            participant_count: parsedParticipants,
            summary: cleanSummary,
            status,
          },
          { idempotencyKey: idempotencyKeyRef.current }
        );
      }

      if (activeVisit.status === "COMPLETED") {
        return updateVisit(activeVisit.id, {
          visit_date: visitDate,
          purpose: cleanPurpose,
          participant_count: parsedParticipants,
          summary: cleanSummary,
          expected_updated_at: activeVisit.updated_at,
        });
      }

      return updateVisit(activeVisit.id, {
        company_id: companyId,
        department_id: effectiveDepartmentId,
        lead_faculty_membership_id: effectiveLeadId,
        visit_date: visitDate,
        purpose: cleanPurpose,
        participant_count: parsedParticipants,
        summary: cleanSummary,
        status,
        expected_updated_at: activeVisit.updated_at,
      });
    },
    onSuccess: (saved) => {
      if (!activeVisit) {
        onSaved(
          saved,
          saved.status === "COMPLETED"
            ? "Recorded historical completed industry visit."
            : "Scheduled industry visit."
        );
        return;
      }
      if (activeVisit.status === "COMPLETED") {
        onSaved(saved, "Applied audited correction to completed industry visit.");
        return;
      }
      onSaved(
        saved,
        saved.status !== activeVisit.status
          ? `Industry visit transitioned to ${saved.status}.`
          : "Updated planned industry visit."
      );
    },
    onError: (err) => {
      setFormError(toIndustryOpsFormError(err, "Unable to save industry visit."));
    },
  });

  async function handleReloadLatest() {
    if (!activeVisit) {
      return;
    }
    setReloadingLatest(true);
    setFormError(null);
    try {
      const latest = await getVisit(activeVisit.id);
      setActiveVisit(latest);
      setStatus(latest.status);
      setCompanyId(latest.company_id);
      setDepartmentId(latest.department_id);
      setLeadFacultyId(latest.lead_faculty_membership_id);
      setVisitDate(latest.visit_date);
      setPurpose(latest.purpose);
      setParticipantCount(String(latest.participant_count));
      setSummary(latest.summary);
    } catch (err) {
      setFormError(toIndustryOpsFormError(err, "Unable to reload latest visit."));
    } finally {
      setReloadingLatest(false);
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setFormError(null);
    saveMutation.mutate();
  }

  const isConflict = formError?.code === "CONFLICT";
  const preservedCompanyOption = activeVisit
    ? {
        id: activeVisit.company_id,
        label: `${activeVisit.company_name ?? activeVisit.company_id} (${activeVisit.company_status ?? "Historical"})`,
      }
    : null;
  const preservedMemberOption = activeVisit
    ? {
        id: activeVisit.lead_faculty_membership_id,
        label: `${activeVisit.lead_faculty_name ?? activeVisit.lead_faculty_membership_id}${
          activeVisit.lead_faculty_employee_code
            ? ` (${activeVisit.lead_faculty_employee_code})`
            : ""
        }`,
      }
    : null;
  const currentUserFallbackOption = auth?.membership
    ? {
        id: auth.membership.id,
        label: `${auth.user.full_name} (Current user)`,
      }
    : null;

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {isCompletedCorrection ? (
        <div className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] p-3 text-[12px] text-[var(--foreground)]">
          <ShieldAlert
            className="mt-0.5 size-4 shrink-0 text-[var(--warning)]"
            aria-hidden="true"
          />
          <div>
            <p className="font-semibold">
              Controlled Audited Correction (COMPLETED Record)
            </p>
            <p className="text-[var(--muted-foreground)]">
              Partner company, hosting department, lead faculty, and COMPLETED status are
              immutable. Edits verify optimistic version locking and append before/after
              diffs to the audit trail.
            </p>
          </div>
        </div>
      ) : null}

      {!isEdit ? (
        <div className="space-y-1.5">
          <span className="block text-[12px] font-medium text-[var(--foreground)]">
            Entry Mode
          </span>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <Button
              type="button"
              variant={status === "PLANNED" ? "primary" : "outline"}
              size="sm"
              onClick={() => setStatus("PLANNED")}
            >
              Schedule Upcoming Visit (PLANNED)
            </Button>
            <Button
              type="button"
              variant={status === "COMPLETED" ? "primary" : "outline"}
              size="sm"
              onClick={() => setStatus("COMPLETED")}
            >
              Record Historical Visit (COMPLETED)
            </Button>
          </div>
        </div>
      ) : (
        <div className="space-y-1.5">
          <label
            htmlFor="visit-edit-status"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Lifecycle Status
          </label>
          {isCompletedCorrection ? (
            <div className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-3 py-2 text-[13px]">
              <VisitStatusBadge status="COMPLETED" />
              <span className="text-[12px] text-[var(--muted-foreground)]">
                Terminal status locked
              </span>
            </div>
          ) : (
            <Select
              id="visit-edit-status"
              value={status}
              onChange={(e) => setStatus(e.target.value as IndustryVisitStatus)}
            >
              <option value="PLANNED">Planned</option>
              <option value="COMPLETED">Completed (Requires summary)</option>
              <option value="CANCELLED">Cancelled (Terminal & Immutable)</option>
            </Select>
          )}
          {status === "CANCELLED" && activeVisit?.status === "PLANNED" ? (
            <p className="text-[12px] text-[var(--warning)]">
              Warning: transitioning a visit to CANCELLED is terminal and irreversible.
            </p>
          ) : null}
        </div>
      )}

      {isCompletedCorrection && activeVisit ? (
        <div className="grid grid-cols-1 gap-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] p-3 text-[12px] sm:grid-cols-3">
          <div>
            <p className="font-medium text-[var(--muted-foreground)]">Partner Company</p>
            <p className="font-semibold text-[var(--foreground)]">
              {activeVisit.company_name ?? activeVisit.company_id}
            </p>
          </div>
          <div>
            <p className="font-medium text-[var(--muted-foreground)]">Hosting Unit</p>
            <p className="font-semibold text-[var(--foreground)]">
              {formatOrgScopeLabel(activeVisit.campus_name, activeVisit.department_name)}
            </p>
          </div>
          <div>
            <p className="font-medium text-[var(--muted-foreground)]">Lead Faculty</p>
            <p className="font-semibold text-[var(--foreground)]">
              {activeVisit.lead_faculty_name ?? activeVisit.lead_faculty_membership_id}
            </p>
          </div>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="sm:col-span-2">
            <PaginatedSearchSelect<CompanyOptionRecord>
              id="visit-company"
              tenantId={tenantId}
              queryKeyScope="visit-form-companies"
              enabled={Boolean(tenantId && !isCompletedCorrection)}
              value={companyId}
              onChange={setCompanyId}
              required
              label="Partner Company (Non-INACTIVE)"
              placeholderOption="Select partner company..."
              searchLabel="Search partner companies"
              searchPlaceholder="Search by company name, sector, or city..."
              emptyMessage="No eligible PROSPECT or ACTIVE companies found."
              emptySearchMessage="No matching partner companies found"
              errorTitle="Unable to load partner companies"
              fetchPage={({ search, page, pageSize }) =>
                listCompanyOptions({ search, page, page_size: pageSize })
              }
              getOptionId={(c) => c.id}
              getOptionLabel={formatCompanyOptionLabel}
              preservedOption={preservedCompanyOption}
            />
          </div>

          <div className={selfOnly ? "space-y-1" : "space-y-1 sm:col-span-2"}>
            <label
              htmlFor="visit-department"
              className="block text-[12px] font-medium text-[var(--foreground)]"
            >
              Hosting Department
            </label>
            <Select
              id="visit-department"
              value={effectiveDepartmentId}
              onChange={(e) => setDepartmentId(e.target.value)}
              required
            >
              <option value="">Select department...</option>
              {scopedDepartments.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name} ({d.code})
                </option>
              ))}
            </Select>
          </div>

          {selfOnly ? (
            <div className="space-y-1">
              <span className="block text-[12px] font-medium text-[var(--foreground)]">
                Lead Faculty / Staff Member
              </span>
              <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-3 py-2 text-[13px] text-[var(--foreground)]">
                <span className="font-medium">
                  {auth?.user.full_name ?? "Current Faculty Member"}
                </span>
                <span className="ml-1.5 text-[11px] text-[var(--muted-foreground)]">
                  (Self-led scope)
                </span>
              </div>
            </div>
          ) : (
            <div className="sm:col-span-2">
              <PaginatedSearchSelect<IndustryOpsCandidateMember>
                id="visit-lead-faculty"
                tenantId={tenantId}
                queryKeyScope="visit-form-members"
                enabled={Boolean(tenantId && !isCompletedCorrection && !selfOnly)}
                value={effectiveLeadId}
                onChange={setLeadFacultyId}
                required
                label="Lead Faculty / Staff Member"
                placeholderOption="Select staff member..."
                searchLabel="Search lead faculty or staff"
                searchPlaceholder="Search by staff name or employee code..."
                emptyMessage="No eligible active staff members found."
                emptySearchMessage="No matching staff members found"
                errorTitle="Unable to load eligible staff members"
                fetchPage={({ search, page, pageSize }) =>
                  listIndustryOpsCandidateMembers({
                    search,
                    page,
                    page_size: pageSize,
                  })
                }
                getOptionId={(m) => m.id}
                getOptionLabel={formatCandidateMemberLabel}
                preservedOption={preservedMemberOption}
                extraFallbackOption={currentUserFallbackOption}
              />
            </div>
          )}
        </div>
      )}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <label
            htmlFor="visit-date"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Visit Date ({tenantTz})
          </label>
          <Input
            id="visit-date"
            type="date"
            value={visitDate}
            onChange={(e) => setVisitDate(e.target.value)}
            required
          />
          <p className="text-[11px] text-[var(--muted-foreground)]">
            {status === "COMPLETED"
              ? `Must be on or before today (${tenantToday}).`
              : `Tenant local today: ${tenantToday}.`}
          </p>
        </div>

        <div className="space-y-1">
          <label
            htmlFor="visit-participant-count"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Participant Count (0 or more)
          </label>
          <Input
            id="visit-participant-count"
            type="number"
            min={0}
            step={1}
            value={participantCount}
            onChange={(e) => setParticipantCount(e.target.value)}
            required
          />
        </div>
      </div>

      <div className="space-y-1">
        <label
          htmlFor="visit-purpose"
          className="block text-[12px] font-medium text-[var(--foreground)]"
        >
          Visit Purpose
        </label>
        <Input
          id="visit-purpose"
          maxLength={220}
          placeholder="e.g., Embedded Systems & VLSI R&D Plant Assessment"
          value={purpose}
          onChange={(e) => setPurpose(e.target.value)}
          required
        />
      </div>

      <div className="space-y-1">
        <label
          htmlFor="visit-summary"
          className="block text-[12px] font-medium text-[var(--foreground)]"
        >
          Outcome Summary{" "}
          {status === "COMPLETED" ? (
            <span className="text-[var(--destructive)]">(Required)</span>
          ) : (
            <span className="text-[var(--muted-foreground)]">
              (Optional until completion)
            </span>
          )}
        </label>
        <textarea
          id="visit-summary"
          rows={3}
          placeholder="Document visit discussions, lab collaboration scope, or faculty findings..."
          value={summary}
          onChange={(e) => setSummary(e.target.value)}
          required={status === "COMPLETED"}
          className="w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[13px] text-[var(--foreground)] placeholder:text-[var(--muted-foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
        />
      </div>

      {formError ? (
        <div className="space-y-2">
          <ErrorState
            title={
              isConflict
                ? "Concurrency conflict — visit was modified elsewhere"
                : "Could not save industry visit"
            }
            message={formError.message}
            requestId={formError.requestId}
          />
          {isConflict ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={reloadingLatest}
              onClick={handleReloadLatest}
            >
              <RefreshCw className="size-3.5" aria-hidden="true" />
              <span>
                {reloadingLatest ? "Reloading latest..." : "Reload Latest Visit Record"}
              </span>
            </Button>
          ) : null}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center justify-end gap-2 pt-2">
        <Button type="button" variant="outline" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={saveMutation.isPending}>
          {saveMutation.isPending
            ? "Saving..."
            : isCompletedCorrection
              ? "Save Audited Correction"
              : isEdit
                ? "Update Visit"
                : status === "COMPLETED"
                  ? "Record Completed Visit"
                  : "Schedule Visit"}
        </Button>
      </div>
    </form>
  );
}

export function VisitFormDialog({
  open,
  onClose,
  auth,
  visit,
  onSaved,
}: {
  open: boolean;
  onClose: () => void;
  auth: AuthContextPayload | null;
  visit: IndustryOpsVisitRecord | null;
  onSaved: (saved: IndustryOpsVisitRecord, message: string) => void;
}) {
  const formKey = `${auth?.active_tenant?.id ?? "none"}-${visit?.id ?? "new"}-${visit?.updated_at ?? "0"}`;
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={
        visit === null
          ? "Log / Schedule Industry Visit"
          : visit.status === "COMPLETED"
            ? "Correct Completed Industry Visit"
            : "Manage Planned Industry Visit"
      }
      description="Plan upcoming faculty-industry visits or record completed historical visits without file attachments or student roster PII."
      className="max-w-2xl"
    >
      <VisitFormBody
        key={formKey}
        auth={auth}
        visit={visit}
        onSaved={onSaved}
        onClose={onClose}
      />
    </Dialog>
  );
}

export function VisitReadOnlyDetailDialog({
  visit,
  onClose,
}: {
  visit: IndustryOpsVisitRecord | null;
  onClose: () => void;
}) {
  return (
    <Dialog
      open={Boolean(visit)}
      onClose={onClose}
      title="Industry Visit Details"
      description="Read-only institutional record (terminal or view-only access)."
      className="max-w-xl"
    >
      {visit ? (
        <div className="space-y-4 text-[13px]">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <VisitStatusBadge status={visit.status} />
            <span className="font-mono text-[12px] text-[var(--muted-foreground)]">
              {formatIsoDateShort(visit.visit_date)}
            </span>
          </div>
          <div className="grid grid-cols-1 gap-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] p-3 sm:grid-cols-2">
            <div>
              <p className="text-[11px] font-medium uppercase text-[var(--muted-foreground)]">
                Partner Company
              </p>
              <p className="font-medium text-[var(--foreground)]">
                {visit.company_name ?? visit.company_id}
              </p>
            </div>
            <div>
              <p className="text-[11px] font-medium uppercase text-[var(--muted-foreground)]">
                Department / Campus
              </p>
              <p className="font-medium text-[var(--foreground)]">
                {formatOrgScopeLabel(visit.campus_name, visit.department_name)}
              </p>
            </div>
            <div>
              <p className="text-[11px] font-medium uppercase text-[var(--muted-foreground)]">
                Lead Faculty / Staff
              </p>
              <p className="font-medium text-[var(--foreground)]">
                {visit.lead_faculty_name ?? visit.lead_faculty_membership_id}
              </p>
            </div>
            <div>
              <p className="text-[11px] font-medium uppercase text-[var(--muted-foreground)]">
                Participant Count
              </p>
              <p className="font-mono font-medium tabular-nums text-[var(--foreground)]">
                {visit.participant_count}
              </p>
            </div>
          </div>
          <div>
            <p className="text-[11px] font-medium uppercase text-[var(--muted-foreground)]">
              Purpose
            </p>
            <p className="mt-1 text-[var(--foreground)]">{visit.purpose}</p>
          </div>
          <div>
            <p className="text-[11px] font-medium uppercase text-[var(--muted-foreground)]">
              Outcome Summary
            </p>
            <p className="mt-1 whitespace-pre-wrap text-[var(--foreground)]">
              {visit.summary || "No outcome summary recorded."}
            </p>
          </div>
          <div className="flex justify-end">
            <Button type="button" variant="outline" onClick={onClose}>
              Close
            </Button>
          </div>
        </div>
      ) : null}
    </Dialog>
  );
}
