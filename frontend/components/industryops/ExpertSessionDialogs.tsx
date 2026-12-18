"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { RefreshCw, ShieldAlert } from "lucide-react";
import { FormEvent, useRef, useState } from "react";

import { ExpertSessionStatusBadge } from "@/components/industryops/ExpertSessionBadges";
import { formatOrgScopeLabel } from "@/components/industryops/MouBadges";
import { PaginatedSearchSelect } from "@/components/industryops/PaginatedSearchSelect";
import {
  filterVisitSessionScopedDepartments,
  formatTenantLocalDateTime,
  formatUtcIsoToTenantDatetimeLocalInput,
  getDefaultDepartmentId,
  isVisitSessionSelfOnlyActor,
  localDateTimeInputToTzIso,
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
  createExpertSession,
  createIndustryOpsIdempotencyKey,
  ExpertSessionRecord,
  ExpertSessionStatus,
  formatCandidateMemberLabel,
  formatCompanyOptionLabel,
  getExpertSession,
  IndustryOpsCandidateMember,
  IndustryOpsFormError,
  listCompanyOptions,
  listIndustryOpsCandidateMembers,
  listIndustryOpsDepartments,
  toIndustryOpsFormError,
  updateExpertSession,
} from "@/lib/api/industryops";
import type { AuthContextPayload } from "@/lib/auth/types";

function ExpertSessionFormBody({
  auth,
  session,
  onSaved,
  onClose,
}: {
  auth: AuthContextPayload | null;
  session: ExpertSessionRecord | null;
  onSaved: (saved: ExpertSessionRecord, message: string) => void;
  onClose: () => void;
}) {
  const tenantId = auth?.active_tenant?.id ?? "";
  const membership = auth?.membership ?? null;
  const tenantTz = resolveSafeTimeZone(auth?.active_tenant?.timezone);
  const selfOnly = isVisitSessionSelfOnlyActor(auth);
  const isEdit = session !== null;
  const isCompletedCorrection = session?.status === "COMPLETED";

  const [activeSession, setActiveSession] = useState<ExpertSessionRecord | null>(session);
  const idempotencyKeyRef = useRef<string>(createIndustryOpsIdempotencyKey());

  const [status, setStatus] = useState<ExpertSessionStatus>(
    session?.status ?? "SCHEDULED"
  );
  const [companyId, setCompanyId] = useState(session?.company_id ?? "");
  const [departmentId, setDepartmentId] = useState(session?.department_id ?? "");
  const [coordinatorId, setCoordinatorId] = useState(
    session?.coordinator_membership_id ?? membership?.id ?? ""
  );
  const [speakerName, setSpeakerName] = useState(session?.speaker_name ?? "");
  const [speakerDesignation, setSpeakerDesignation] = useState(
    session?.speaker_designation ?? ""
  );
  const [topic, setTopic] = useState(session?.topic ?? "");
  const [sessionDateLocal, setSessionDateLocal] = useState(
    session ? formatUtcIsoToTenantDatetimeLocalInput(session.session_date, tenantTz) : ""
  );
  const [attendeeCount, setAttendeeCount] = useState(
    session !== null ? String(session.attendee_count) : ""
  );
  const [formError, setFormError] = useState<IndustryOpsFormError | null>(null);
  const [reloadingLatest, setReloadingLatest] = useState(false);

  const departmentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-departments-session-form")
      : ["idle", "industryops-departments-session-form"],
    queryFn: listIndustryOpsDepartments,
    enabled: Boolean(tenantId && !isCompletedCorrection),
  });

  const scopedDepartments = filterVisitSessionScopedDepartments(
    departmentsQuery.data ?? [],
    membership
  );
  const effectiveDepartmentId =
    departmentId || getDefaultDepartmentId(membership, scopedDepartments);
  const effectiveCoordinatorId = selfOnly
    ? (membership?.id ?? coordinatorId)
    : coordinatorId || (membership?.id ?? "");

  const saveMutation = useMutation({
    mutationFn: async () => {
      const cleanSpeaker = speakerName.trim();
      const cleanDesignation = speakerDesignation.trim();
      const cleanTopic = topic.trim();
      if (!cleanSpeaker) {
        throw new Error("Speaker name cannot be blank.");
      }
      if (!cleanTopic) {
        throw new Error("Session topic cannot be blank.");
      }
      const tzAwareIso = localDateTimeInputToTzIso(sessionDateLocal, tenantTz);
      if (!tzAwareIso) {
        throw new Error(`Provide a valid date and time interpreted in ${tenantTz}.`);
      }

      const trimmedCount = attendeeCount.trim();
      let parsedAttendees: number | undefined;
      if (trimmedCount !== "") {
        if (!/^\d+$/.test(trimmedCount)) {
          throw new Error("Attendee count must be a whole number (0 or greater).");
        }
        parsedAttendees = Number(trimmedCount);
      }

      if (
        (!activeSession && status === "COMPLETED") ||
        activeSession?.status === "COMPLETED"
      ) {
        if (parsedAttendees === undefined) {
          throw new Error(
            "Explicit attendee count (0 or more) is required for COMPLETED expert sessions."
          );
        }
      }

      if (!activeSession) {
        if (!companyId) {
          throw new Error("Select a PROSPECT or ACTIVE partner company.");
        }
        if (!effectiveDepartmentId) {
          throw new Error("Select a hosting department.");
        }
        return createExpertSession(
          {
            company_id: companyId,
            department_id: effectiveDepartmentId,
            coordinator_membership_id: effectiveCoordinatorId || undefined,
            speaker_name: cleanSpeaker,
            speaker_designation: cleanDesignation,
            topic: cleanTopic,
            session_date: tzAwareIso,
            ...(parsedAttendees !== undefined ? { attendee_count: parsedAttendees } : {}),
            status,
          },
          { idempotencyKey: idempotencyKeyRef.current }
        );
      }

      if (activeSession.status === "COMPLETED") {
        return updateExpertSession(activeSession.id, {
          speaker_name: cleanSpeaker,
          speaker_designation: cleanDesignation,
          topic: cleanTopic,
          session_date: tzAwareIso,
          attendee_count: parsedAttendees ?? activeSession.attendee_count,
          expected_updated_at: activeSession.updated_at,
        });
      }

      return updateExpertSession(activeSession.id, {
        company_id: companyId,
        department_id: effectiveDepartmentId,
        coordinator_membership_id: effectiveCoordinatorId,
        speaker_name: cleanSpeaker,
        speaker_designation: cleanDesignation,
        topic: cleanTopic,
        session_date: tzAwareIso,
        attendee_count: parsedAttendees ?? 0,
        status,
        expected_updated_at: activeSession.updated_at,
      });
    },
    onSuccess: (saved) => {
      if (!activeSession) {
        onSaved(
          saved,
          saved.status === "COMPLETED"
            ? "Recorded historical completed expert session."
            : "Scheduled expert session."
        );
        return;
      }
      if (activeSession.status === "COMPLETED") {
        onSaved(saved, "Applied audited correction to completed expert session.");
        return;
      }
      onSaved(
        saved,
        saved.status !== activeSession.status
          ? `Expert session transitioned to ${saved.status}.`
          : "Updated scheduled expert session."
      );
    },
    onError: (err) => {
      setFormError(toIndustryOpsFormError(err, "Unable to save expert session."));
    },
  });

  async function handleReloadLatest() {
    if (!activeSession) {
      return;
    }
    setReloadingLatest(true);
    setFormError(null);
    try {
      const latest = await getExpertSession(activeSession.id);
      setActiveSession(latest);
      setStatus(latest.status);
      setCompanyId(latest.company_id);
      setDepartmentId(latest.department_id);
      setCoordinatorId(latest.coordinator_membership_id);
      setSpeakerName(latest.speaker_name);
      setSpeakerDesignation(latest.speaker_designation);
      setTopic(latest.topic);
      setSessionDateLocal(
        formatUtcIsoToTenantDatetimeLocalInput(latest.session_date, tenantTz)
      );
      setAttendeeCount(String(latest.attendee_count));
    } catch (err) {
      setFormError(
        toIndustryOpsFormError(err, "Unable to reload latest expert session.")
      );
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
  const preservedCompanyOption = activeSession
    ? {
        id: activeSession.company_id,
        label: `${activeSession.company_name ?? activeSession.company_id} (${activeSession.company_status ?? "Historical"})`,
      }
    : null;
  const preservedMemberOption = activeSession
    ? {
        id: activeSession.coordinator_membership_id,
        label: `${activeSession.coordinator_name ?? activeSession.coordinator_membership_id}${
          activeSession.coordinator_employee_code
            ? ` (${activeSession.coordinator_employee_code})`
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
              Partner company, hosting department, coordinator, and COMPLETED status are
              immutable. Edits enforce optimistic concurrency and record structured audit
              diffs.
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
              variant={status === "SCHEDULED" ? "primary" : "outline"}
              size="sm"
              onClick={() => setStatus("SCHEDULED")}
            >
              Schedule Session (SCHEDULED)
            </Button>
            <Button
              type="button"
              variant={status === "COMPLETED" ? "primary" : "outline"}
              size="sm"
              onClick={() => setStatus("COMPLETED")}
            >
              Record Historical Session (COMPLETED)
            </Button>
          </div>
        </div>
      ) : (
        <div className="space-y-1.5">
          <label
            htmlFor="session-edit-status"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Lifecycle Status
          </label>
          {isCompletedCorrection ? (
            <div className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-3 py-2 text-[13px]">
              <ExpertSessionStatusBadge status="COMPLETED" />
              <span className="text-[12px] text-[var(--muted-foreground)]">
                Terminal status locked
              </span>
            </div>
          ) : (
            <Select
              id="session-edit-status"
              value={status}
              onChange={(e) => setStatus(e.target.value as ExpertSessionStatus)}
            >
              <option value="SCHEDULED">Scheduled</option>
              <option value="COMPLETED">Completed</option>
              <option value="CANCELLED">Cancelled (Terminal & Immutable)</option>
            </Select>
          )}
          {status === "CANCELLED" && activeSession?.status === "SCHEDULED" ? (
            <p className="text-[12px] text-[var(--warning)]">
              Warning: transitioning an expert session to CANCELLED is terminal and
              irreversible.
            </p>
          ) : null}
        </div>
      )}

      {isCompletedCorrection && activeSession ? (
        <div className="grid grid-cols-1 gap-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] p-3 text-[12px] sm:grid-cols-3">
          <div>
            <p className="font-medium text-[var(--muted-foreground)]">Partner Company</p>
            <p className="font-semibold text-[var(--foreground)]">
              {activeSession.company_name ?? activeSession.company_id}
            </p>
          </div>
          <div>
            <p className="font-medium text-[var(--muted-foreground)]">Hosting Unit</p>
            <p className="font-semibold text-[var(--foreground)]">
              {formatOrgScopeLabel(
                activeSession.campus_name,
                activeSession.department_name
              )}
            </p>
          </div>
          <div>
            <p className="font-medium text-[var(--muted-foreground)]">Coordinator</p>
            <p className="font-semibold text-[var(--foreground)]">
              {activeSession.coordinator_name ?? activeSession.coordinator_membership_id}
            </p>
          </div>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="sm:col-span-2">
            <PaginatedSearchSelect<CompanyOptionRecord>
              id="session-company"
              tenantId={tenantId}
              queryKeyScope="session-form-companies"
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
              htmlFor="session-department"
              className="block text-[12px] font-medium text-[var(--foreground)]"
            >
              Hosting Department
            </label>
            <Select
              id="session-department"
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
                Institutional Coordinator
              </span>
              <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-3 py-2 text-[13px] text-[var(--foreground)]">
                <span className="font-medium">
                  {auth?.user.full_name ?? "Current Faculty Member"}
                </span>
                <span className="ml-1.5 text-[11px] text-[var(--muted-foreground)]">
                  (Self-coordinated scope)
                </span>
              </div>
            </div>
          ) : (
            <div className="sm:col-span-2">
              <PaginatedSearchSelect<IndustryOpsCandidateMember>
                id="session-coordinator"
                tenantId={tenantId}
                queryKeyScope="session-form-members"
                enabled={Boolean(tenantId && !isCompletedCorrection && !selfOnly)}
                value={effectiveCoordinatorId}
                onChange={setCoordinatorId}
                required
                label="Institutional Coordinator"
                placeholderOption="Select staff coordinator..."
                searchLabel="Search institutional coordinators"
                searchPlaceholder="Search by staff name or employee code..."
                emptyMessage="No eligible active staff coordinators found."
                emptySearchMessage="No matching staff coordinators found"
                errorTitle="Unable to load eligible staff coordinators"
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
            htmlFor="session-speaker-name"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Guest Speaker Name
          </label>
          <Input
            id="session-speaker-name"
            maxLength={150}
            placeholder="e.g., Dr. Kavitha Nair"
            value={speakerName}
            onChange={(e) => setSpeakerName(e.target.value)}
            required
          />
        </div>

        <div className="space-y-1">
          <label
            htmlFor="session-speaker-designation"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Speaker Designation
          </label>
          <Input
            id="session-speaker-designation"
            maxLength={120}
            placeholder="e.g., Principal Robotics Architect"
            value={speakerDesignation}
            onChange={(e) => setSpeakerDesignation(e.target.value)}
          />
        </div>
      </div>

      <div className="space-y-1">
        <label
          htmlFor="session-topic"
          className="block text-[12px] font-medium text-[var(--foreground)]"
        >
          Session Topic
        </label>
        <Input
          id="session-topic"
          maxLength={220}
          placeholder="e.g., Fault-Tolerant Industrial Edge Firmware"
          value={topic}
          onChange={(e) => setTopic(e.target.value)}
          required
        />
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <label
            htmlFor="session-date"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Session Date &amp; Time ({tenantTz})
          </label>
          <Input
            id="session-date"
            type="datetime-local"
            value={sessionDateLocal}
            onChange={(e) => setSessionDateLocal(e.target.value)}
            required
          />
          <p className="text-[11px] text-[var(--muted-foreground)]">
            Transmitted with explicit timezone offset for {tenantTz}.
          </p>
        </div>

        <div className="space-y-1">
          <label
            htmlFor="session-attendee-count"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Attendee Count{" "}
            {status === "COMPLETED" ? (
              <span className="text-[var(--destructive)]">(Required, 0 or more)</span>
            ) : (
              <span className="text-[var(--muted-foreground)]">
                (Optional, default 0)
              </span>
            )}
          </label>
          <Input
            id="session-attendee-count"
            type="number"
            min={0}
            step={1}
            placeholder={status === "COMPLETED" ? "Enter 0 or higher" : "0"}
            value={attendeeCount}
            onChange={(e) => setAttendeeCount(e.target.value)}
            required={status === "COMPLETED"}
          />
        </div>
      </div>

      {formError ? (
        <div className="space-y-2">
          <ErrorState
            title={
              isConflict
                ? "Concurrency conflict — session was modified elsewhere"
                : "Could not save expert session"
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
                {reloadingLatest ? "Reloading latest..." : "Reload Latest Session Record"}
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
                ? "Update Session"
                : status === "COMPLETED"
                  ? "Record Completed Session"
                  : "Schedule Session"}
        </Button>
      </div>
    </form>
  );
}

export function ExpertSessionFormDialog({
  open,
  onClose,
  auth,
  session,
  onSaved,
}: {
  open: boolean;
  onClose: () => void;
  auth: AuthContextPayload | null;
  session: ExpertSessionRecord | null;
  onSaved: (saved: ExpertSessionRecord, message: string) => void;
}) {
  const formKey = `${auth?.active_tenant?.id ?? "none"}-${session?.id ?? "new"}-${session?.updated_at ?? "0"}`;
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={
        session === null
          ? "Log / Schedule Expert Session"
          : session.status === "COMPLETED"
            ? "Correct Completed Expert Session"
            : "Manage Scheduled Expert Session"
      }
      description="Schedule partner guest lectures or backfill completed expert sessions with explicit tenant-timezone timestamps."
      className="max-w-2xl"
    >
      <ExpertSessionFormBody
        key={formKey}
        auth={auth}
        session={session}
        onSaved={onSaved}
        onClose={onClose}
      />
    </Dialog>
  );
}

export function ExpertSessionReadOnlyDetailDialog({
  session,
  timeZone,
  onClose,
}: {
  session: ExpertSessionRecord | null;
  timeZone?: string | null;
  onClose: () => void;
}) {
  return (
    <Dialog
      open={Boolean(session)}
      onClose={onClose}
      title="Expert Session Details"
      description="Read-only institutional record (terminal or view-only access)."
      className="max-w-xl"
    >
      {session ? (
        <div className="space-y-4 text-[13px]">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <ExpertSessionStatusBadge status={session.status} />
            <span className="font-mono text-[12px] text-[var(--muted-foreground)]">
              {formatTenantLocalDateTime(session.session_date, timeZone)}
            </span>
          </div>
          <div className="grid grid-cols-1 gap-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] p-3 sm:grid-cols-2">
            <div>
              <p className="text-[11px] font-medium uppercase text-[var(--muted-foreground)]">
                Partner Company
              </p>
              <p className="font-medium text-[var(--foreground)]">
                {session.company_name ?? session.company_id}
              </p>
            </div>
            <div>
              <p className="text-[11px] font-medium uppercase text-[var(--muted-foreground)]">
                Department / Campus
              </p>
              <p className="font-medium text-[var(--foreground)]">
                {formatOrgScopeLabel(session.campus_name, session.department_name)}
              </p>
            </div>
            <div>
              <p className="text-[11px] font-medium uppercase text-[var(--muted-foreground)]">
                Speaker
              </p>
              <p className="font-medium text-[var(--foreground)]">
                {session.speaker_name}
                {session.speaker_designation ? ` — ${session.speaker_designation}` : ""}
              </p>
            </div>
            <div>
              <p className="text-[11px] font-medium uppercase text-[var(--muted-foreground)]">
                Attendee Count
              </p>
              <p className="font-mono font-medium tabular-nums text-[var(--foreground)]">
                {session.attendee_count}
              </p>
            </div>
          </div>
          <div>
            <p className="text-[11px] font-medium uppercase text-[var(--muted-foreground)]">
              Topic
            </p>
            <p className="mt-1 text-[var(--foreground)]">{session.topic}</p>
          </div>
          <div>
            <p className="text-[11px] font-medium uppercase text-[var(--muted-foreground)]">
              Coordinator
            </p>
            <p className="mt-1 text-[var(--foreground)]">
              {session.coordinator_name ?? session.coordinator_membership_id}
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
