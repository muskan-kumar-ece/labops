"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { Edit3, GitCommitHorizontal, Lock } from "lucide-react";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  ProjectStatusBadge,
  formatResearchOpsDate,
} from "@/components/researchops/ResearchOpsBadges";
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
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  PROJECT_STATUS_TRANSITIONS,
  listAllResearchOpsMembers,
  toResearchOpsFormError,
  updateResearchProject,
} from "@/lib/api/researchops";
import type {
  ResearchOpsFormError,
  ResearchProjectDetail,
  ResearchProjectStatusEnum,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

import {
  RESEARCHOPS_TEXTAREA_CLASS,
  canReadResearchOpsMembers,
} from "./ResearchOpsHelpers";

const REVIEW_TARGET_STATUSES = new Set<ResearchProjectStatusEnum>([
  "UNDER_REVIEW",
  "APPROVED",
  "REJECTED",
]);

function MetadataEditForm({
  project,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  project: ResearchProjectDetail;
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const canMembers = canReadResearchOpsMembers(can);

  const membersQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "members", "all")
      : ["idle"],
    queryFn: () => listAllResearchOpsMembers(),
    enabled: Boolean(tenantId && canMembers),
  });
  const members = membersQuery.data ?? [];

  const [title, setTitle] = useState(project.title);
  const [description, setDescription] = useState(project.description);
  const [piId, setPiId] = useState(project.principal_investigator_id ?? "");
  const [startDate, setStartDate] = useState(project.start_date ?? "");
  const [expectedEndDate, setExpectedEndDate] = useState(project.expected_end_date ?? "");
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      updateResearchProject(project.id, {
        title: title.trim(),
        description: description.trim(),
        principal_investigator_id: piId || null,
        start_date: startDate || null,
        expected_end_date: expectedEndDate || null,
        expected_updated_at: project.updated_at,
      }),
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) =>
      setError(toResearchOpsFormError(err, "Unable to update project metadata.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!title.trim()) {
      setError({ message: "Project title is required." });
      return;
    }
    if (project.project_type === "FACULTY_RESEARCH" && !piId) {
      setError({
        message: "FACULTY_RESEARCH projects must retain a Principal Investigator.",
      });
      return;
    }
    if (startDate && expectedEndDate && startDate > expectedEndDate) {
      setError({ message: "Expected end date cannot precede start date." });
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

      <div className="space-y-3">
        <div>
          <label htmlFor="proj-meta-title" className="mb-1 block text-[12px] font-medium">
            Title
          </label>
          <Input
            id="proj-meta-title"
            required
            maxLength={255}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
        </div>

        <div>
          <label htmlFor="proj-meta-desc" className="mb-1 block text-[12px] font-medium">
            Description
          </label>
          <textarea
            id="proj-meta-desc"
            className={RESEARCHOPS_TEXTAREA_CLASS}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </div>

        {canMembers ? (
          <div>
            <label htmlFor="proj-meta-pi" className="mb-1 block text-[12px] font-medium">
              Principal Investigator
            </label>
            <Select
              id="proj-meta-pi"
              value={piId}
              required={project.project_type === "FACULTY_RESEARCH"}
              onChange={(e) => setPiId(e.target.value)}
            >
              <option value="">Unassigned</option>
              {members.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.full_name}
                  {m.employee_code ? ` (${m.employee_code})` : ""}
                </option>
              ))}
            </Select>
          </div>
        ) : null}

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label
              htmlFor="proj-meta-start"
              className="mb-1 block text-[12px] font-medium"
            >
              Start date
            </label>
            <Input
              id="proj-meta-start"
              type="date"
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
            />
          </div>
          <div>
            <label htmlFor="proj-meta-end" className="mb-1 block text-[12px] font-medium">
              Expected end date
            </label>
            <Input
              id="proj-meta-end"
              type="date"
              value={expectedEndDate}
              onChange={(e) => setExpectedEndDate(e.target.value)}
            />
          </div>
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
          Save Metadata
        </Button>
      </div>
    </form>
  );
}

function StatusTransitionForm({
  project,
  allowedTargets,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  project: ResearchProjectDetail;
  allowedTargets: ResearchProjectStatusEnum[];
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  const [nextStatus, setNextStatus] = useState<ResearchProjectStatusEnum>(
    allowedTargets[0] ?? project.status
  );
  const [remarks, setRemarks] = useState("");
  const [actualEndDate, setActualEndDate] = useState(project.actual_end_date ?? "");
  const [outcomeSummary, setOutcomeSummary] = useState(project.outcome_summary);
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      updateResearchProject(project.id, {
        status: nextStatus,
        remarks: remarks.trim(),
        ...(nextStatus === "COMPLETED"
          ? {
              actual_end_date: actualEndDate || null,
              outcome_summary: outcomeSummary.trim(),
            }
          : {}),
        expected_updated_at: project.updated_at,
      }),
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) =>
      setError(toResearchOpsFormError(err, "Unable to transition project status.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if ((nextStatus === "CANCELLED" || nextStatus === "REJECTED") && !remarks.trim()) {
      setError({ message: "Provide remarks when cancelling or rejecting a project." });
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

      {project.status === "DRAFT" && nextStatus === "IN_PROGRESS" ? (
        <div className="rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-3 py-2 text-[12px]">
          Direct transition from DRAFT to IN_PROGRESS consumes quota and requires PI or
          institutional approver authority.
        </div>
      ) : null}

      <div>
        <label htmlFor="proj-trans-target" className="mb-1 block text-[12px] font-medium">
          Target status
        </label>
        <Select
          id="proj-trans-target"
          value={nextStatus}
          onChange={(e) => setNextStatus(e.target.value as ResearchProjectStatusEnum)}
        >
          {allowedTargets.map((st) => (
            <option key={st} value={st}>
              {st}
            </option>
          ))}
        </Select>
      </div>

      {nextStatus === "COMPLETED" ? (
        <>
          <div>
            <label
              htmlFor="proj-trans-actual-end"
              className="mb-1 block text-[12px] font-medium"
            >
              Actual completion date (optional)
            </label>
            <Input
              id="proj-trans-actual-end"
              type="date"
              value={actualEndDate}
              onChange={(e) => setActualEndDate(e.target.value)}
            />
          </div>
          <div>
            <label
              htmlFor="proj-trans-outcome"
              className="mb-1 block text-[12px] font-medium"
            >
              Outcome summary
            </label>
            <textarea
              id="proj-trans-outcome"
              className={RESEARCHOPS_TEXTAREA_CLASS}
              placeholder="Summarize research deliverables, findings, or final outcome"
              value={outcomeSummary}
              onChange={(e) => setOutcomeSummary(e.target.value)}
            />
          </div>
        </>
      ) : null}

      <div>
        <label
          htmlFor="proj-trans-remarks"
          className="mb-1 block text-[12px] font-medium"
        >
          Transition remarks{" "}
          {nextStatus === "CANCELLED" || nextStatus === "REJECTED"
            ? "(Required)"
            : "(Optional)"}
        </label>
        <textarea
          id="proj-trans-remarks"
          className={RESEARCHOPS_TEXTAREA_CLASS}
          placeholder="Document the workflow decision for audit history"
          value={remarks}
          onChange={(e) => setRemarks(e.target.value)}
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
          Apply Status Change
        </Button>
      </div>
    </form>
  );
}

export function ProjectOverviewAndLifecycleTab({
  project,
  onMutated,
}: {
  project: ResearchProjectDetail;
  onMutated: () => void;
}) {
  const { auth, can } = useAuth();
  const membershipId = auth?.membership?.id ?? "";
  const [editOpen, setEditOpen] = useState(false);
  const [transitionOpen, setTransitionOpen] = useState(false);
  const [outcomeDraft, setOutcomeDraft] = useState(project.outcome_summary);
  const [trackedProjectId, setTrackedProjectId] = useState(project.id);
  const [trackedServerOutcome, setTrackedServerOutcome] = useState(
    project.outcome_summary
  );
  const [outcomeError, setOutcomeError] = useState<ResearchOpsFormError | null>(null);
  const [outcomeSaved, setOutcomeSaved] = useState(false);

  if (trackedProjectId !== project.id) {
    setTrackedProjectId(project.id);
    setTrackedServerOutcome(project.outcome_summary);
    setOutcomeDraft(project.outcome_summary);
    setOutcomeError(null);
    setOutcomeSaved(false);
  } else if (trackedServerOutcome !== project.outcome_summary) {
    setTrackedServerOutcome(project.outcome_summary);
    setOutcomeDraft(project.outcome_summary);
    setOutcomeError(null);
  }

  const canApprove = can("researchops.projects.approve");
  const canUpdate = can("researchops.projects.update");
  const canWriteStatus = canUpdate || canApprove;
  const isCreator = Boolean(
    membershipId && project.created_by_membership_id === membershipId
  );
  const isPi = Boolean(
    membershipId && project.principal_investigator_id === membershipId
  );
  const isOwner = isCreator || isPi;
  // Matches backend _assert_project_metadata_edit_authorized() & _assert_direct_start_authorized().
  const canEditProject = canApprove || (canUpdate && isOwner);
  const isTerminalReadonly =
    project.status === "CANCELLED" || project.status === "REJECTED";
  const isCompleted = project.status === "COMPLETED";

  const canTransitionTarget = (target: ResearchProjectStatusEnum): boolean => {
    if (REVIEW_TARGET_STATUSES.has(target)) {
      return canApprove;
    }
    if (project.status === "DRAFT" && target === "IN_PROGRESS") {
      return canApprove || (canUpdate && isPi);
    }
    if (project.status === "APPROVED" && target === "IN_PROGRESS") {
      return canWriteStatus;
    }
    return canEditProject;
  };

  const candidateTransitions = (PROJECT_STATUS_TRANSITIONS[project.status] ?? []).filter(
    canTransitionTarget
  );

  const outcomeMutation = useMutation({
    mutationFn: () =>
      updateResearchProject(project.id, {
        outcome_summary: outcomeDraft.trim(),
        expected_updated_at: project.updated_at,
      }),
    onSuccess: () => {
      setOutcomeError(null);
      setOutcomeSaved(true);
      onMutated();
    },
    onError: (err) => {
      setOutcomeSaved(false);
      setOutcomeError(toResearchOpsFormError(err, "Unable to update outcome summary."));
    },
  });

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-wrap items-start justify-between gap-3 sm:flex-row">
          <div>
            <CardTitle as="h2">Project Overview &amp; Scope</CardTitle>
            <CardDescription>
              Authoritative metadata, investigator assignment, and schedule window.
            </CardDescription>
          </div>
          <div className="flex flex-wrap gap-2">
            {canEditProject && !isCompleted && !isTerminalReadonly ? (
              <Button variant="outline" size="sm" onClick={() => setEditOpen(true)}>
                <Edit3 className="size-3.5" aria-hidden="true" />
                <span>Edit Metadata</span>
              </Button>
            ) : null}
            {candidateTransitions.length > 0 ? (
              <Button size="sm" onClick={() => setTransitionOpen(true)}>
                <GitCommitHorizontal className="size-3.5" aria-hidden="true" />
                <span>Transition Status</span>
              </Button>
            ) : null}
          </div>
        </CardHeader>

        <CardContent className="space-y-4 text-[13px]">
          {isCompleted ? (
            <div className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--info)] bg-[var(--info-subtle)] px-3 py-2 text-[12px]">
              <Lock className="size-4 shrink-0" aria-hidden="true" />
              <span>
                Completed projects lock structural metadata (Gate #4). Authorized owners
                or approvers may still update the audited outcome summary below.
              </span>
            </div>
          ) : isTerminalReadonly ? (
            <div className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-3 py-2 text-[12px]">
              <Lock className="size-4 shrink-0" aria-hidden="true" />
              <span>
                {project.status} projects are read-only; no metadata or lifecycle changes
                are permitted.
              </span>
            </div>
          ) : null}

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <p className="text-[11px] uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                Principal Investigator
              </p>
              <p className="mt-1 font-medium">
                {project.principal_investigator_name || "Unassigned"}
              </p>
            </div>
            <div>
              <p className="text-[11px] uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                Primary Faculty Guide
              </p>
              <p className="mt-1 font-medium">
                {project.primary_guide_name || "Unassigned"}
              </p>
            </div>
            <div>
              <p className="text-[11px] uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                Schedule Window
              </p>
              <p className="mt-1">
                {formatResearchOpsDate(project.start_date)} →{" "}
                {formatResearchOpsDate(project.expected_end_date)}
              </p>
            </div>
            <div>
              <p className="text-[11px] uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                Actual End Date
              </p>
              <p className="mt-1">{formatResearchOpsDate(project.actual_end_date)}</p>
            </div>
          </div>

          <div>
            <p className="mb-1 text-[11px] uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
              Project Description
            </p>
            <p className="whitespace-pre-wrap text-[var(--foreground)]">
              {project.description || "No project description recorded."}
            </p>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle as="h2">Outcome Summary</CardTitle>
          <CardDescription>
            Deliverable and impact narrative recorded under audit logging.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {outcomeError ? (
            <ErrorState
              message={outcomeError.message}
              requestId={outcomeError.requestId}
              onRetry={
                outcomeError.status === 409
                  ? () => {
                      setOutcomeError(null);
                      onMutated();
                    }
                  : undefined
              }
            />
          ) : null}
          {outcomeSaved ? (
            <p
              role="status"
              className="rounded border border-[var(--success)] bg-[var(--success-subtle)] px-3 py-2 text-[12px]"
            >
              Outcome summary saved.
            </p>
          ) : null}

          <label
            htmlFor="proj-outcome-input"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Outcome narrative
          </label>
          <textarea
            id="proj-outcome-input"
            className={RESEARCHOPS_TEXTAREA_CLASS}
            disabled={!canEditProject || isTerminalReadonly}
            value={outcomeDraft}
            onChange={(e) => {
              setOutcomeDraft(e.target.value);
              setOutcomeSaved(false);
            }}
          />
          {canEditProject && !isTerminalReadonly ? (
            <div className="flex justify-end">
              <Button
                type="button"
                variant="outline"
                size="sm"
                isLoading={outcomeMutation.isPending}
                onClick={() => outcomeMutation.mutate()}
              >
                Save Outcome Summary
              </Button>
            </div>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle as="h2">Immutable Status History</CardTitle>
          <CardDescription>
            Append-only audit trail of every workflow state transition.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {project.status_history.length ? (
            <div className="space-y-2">
              {project.status_history.map((entry) => (
                <div
                  key={entry.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] p-3 text-[13px]"
                >
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      {entry.from_status ? (
                        <Badge variant="outline">{entry.from_status}</Badge>
                      ) : (
                        <Badge variant="outline">INITIAL</Badge>
                      )}
                      <span aria-hidden="true">→</span>
                      <ProjectStatusBadge status={entry.to_status} />
                      <span className="text-[12px] text-[var(--muted-foreground)]">
                        by {entry.changed_by_name}
                      </span>
                    </div>
                    {entry.remarks ? (
                      <p className="text-[12px] text-[var(--muted-foreground)]">
                        {entry.remarks}
                      </p>
                    ) : null}
                  </div>
                  <span className="text-[11px] text-[var(--muted-foreground)]">
                    {formatResearchOpsDate(entry.changed_at)}
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-[13px] text-[var(--muted-foreground)]">
              No status transitions recorded yet.
            </p>
          )}
        </CardContent>
      </Card>

      <Dialog
        open={editOpen}
        onClose={() => setEditOpen(false)}
        title="Edit Project Metadata"
        description="Modifies non-completed structural fields with expected_updated_at conflict protection."
        className="max-w-xl"
      >
        {editOpen ? (
          <MetadataEditForm
            key={`${project.id}:${project.updated_at}`}
            project={project}
            onClose={() => setEditOpen(false)}
            onSuccess={onMutated}
            onRefreshStale={onMutated}
          />
        ) : null}
      </Dialog>

      <Dialog
        open={transitionOpen}
        onClose={() => setTransitionOpen(false)}
        title="Transition Project Lifecycle Status"
        description="Execute an approved atomic status transition."
        className="max-w-lg"
      >
        {transitionOpen ? (
          <StatusTransitionForm
            key={`${project.id}:${project.status}:${project.updated_at}`}
            project={project}
            allowedTargets={candidateTransitions}
            onClose={() => setTransitionOpen(false)}
            onSuccess={onMutated}
            onRefreshStale={onMutated}
          />
        ) : null}
      </Dialog>
    </div>
  );
}
