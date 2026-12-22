"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Download,
  FileText,
  PauseCircle,
  Play,
  Plus,
  ShieldCheck,
  Trash2,
  Upload,
  UserPlus,
  Wrench,
  XCircle,
} from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { FormEvent, useState } from "react";

import {
  MaintenanceAssignDialog,
  MaintenanceRecordDialog,
  MaintenanceTriageDialog,
} from "@/components/labops/MaintenanceDialogs";
import {
  AssetStatusBadge,
  MaintenancePriorityBadge,
  MaintenanceTicketStatusBadge,
  formatLabopsTimestamp,
  formatPaiseCurrency,
} from "@/components/labops/StatusBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ConfirmDialog } from "@/components/shared/ConfirmDialog";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Tabs } from "@/components/ui/tabs";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  LABOPS_MAINTENANCE_ALLOWED_EXTENSIONS,
  cancelMaintenanceTicket,
  closeMaintenanceTicket,
  detachMaintenanceAttachment,
  getMaintenanceAttachmentDownloadUrl,
  getMaintenanceTicketDetail,
  patchMaintenanceTicket,
  resolveMaintenanceTicket,
  uploadAndAttachMaintenanceAttachment,
  validateLabopsUploadFile,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import { MaintenanceMutationResponse } from "@/lib/types/labops";

export default function MaintenanceTicketDetailPage() {
  const params = useParams<{ id: string }>();
  const ticketId = params.id;
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const membershipId = auth?.membership?.id ?? "";
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);
  const queryClient = useQueryClient();

  const canCreate = can("labops.maintenance.create");
  const canAssign = can("labops.maintenance.assign");
  const canClose = can("labops.maintenance.close");

  const [activeTab, setActiveTab] = useState<"worklogs" | "attachments" | "history">(
    "worklogs"
  );
  const [notice, setNotice] = useState<string | null>(null);
  const [impactNotice, setImpactNotice] = useState<number>(0);
  const [actionError, setActionError] = useState<{
    message: string;
    requestId?: string;
  } | null>(null);

  const [triageOpen, setTriageOpen] = useState(false);
  const [assignOpen, setAssignOpen] = useState(false);
  const [recordOpen, setRecordOpen] = useState(false);
  const [closeOpen, setCloseOpen] = useState(false);
  const [restoreAssetActive, setRestoreAssetActive] = useState(true);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [cancelRestoreAsset, setCancelRestoreAsset] = useState(false);

  const [attCaption, setAttCaption] = useState("");
  const [attFile, setAttFile] = useState<File | null>(null);

  const detailQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-maintenance-detail", ticketId)
      : ["idle", "labops-maintenance-detail"],
    queryFn: () => getMaintenanceTicketDetail(ticketId),
    enabled: Boolean(tenantId && ticketId),
  });

  function refreshTicket(msg?: string, impactCount = 0) {
    if (msg) {
      setNotice(msg);
    }
    if (impactCount > 0) {
      setImpactNotice(impactCount);
    }
    setActionError(null);
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-maintenance-detail", ticketId),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-maintenance-tickets"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-bookings"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-booking-detail"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-asset-detail"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-qr-resolve-entry"),
    });
  }

  function handleMutationOutcome(res: MaintenanceMutationResponse, message: string) {
    refreshTicket(message, res.impacted_bookings_count);
  }

  function setClientError(err: unknown, fallback: string) {
    setActionError(
      err instanceof LabOpsClientError
        ? { message: err.message, requestId: err.requestId }
        : { message: err instanceof Error ? err.message : fallback }
    );
  }

  const transitionMutation = useMutation({
    mutationFn: (vars: {
      nextStatus: "IN_PROGRESS" | "WAITING_PARTS";
      reason?: string;
    }) => {
      const current = detailQuery.data?.ticket;
      if (!current) {
        throw new Error("Ticket details are still loading.");
      }
      return patchMaintenanceTicket(ticketId, {
        expected_updated_at: current.updated_at,
        status: vars.nextStatus,
        reason: vars.reason ?? "",
      });
    },
    onSuccess: (res, vars) =>
      handleMutationOutcome(
        res,
        vars.nextStatus === "IN_PROGRESS"
          ? "Repair execution marked IN_PROGRESS."
          : "Ticket moved to WAITING_PARTS."
      ),
    onError: (err) => setClientError(err, "Unable to transition ticket status."),
  });

  const resolveMutation = useMutation({
    mutationFn: () => {
      const current = detailQuery.data?.ticket;
      if (!current) {
        throw new Error("Ticket details are still loading.");
      }
      return resolveMaintenanceTicket(ticketId, {
        expected_updated_at: current.updated_at,
      });
    },
    onSuccess: (res) =>
      handleMutationOutcome(
        res,
        "Ticket marked RESOLVED and queued for manager closure."
      ),
    onError: (err) => setClientError(err, "Unable to resolve maintenance ticket."),
  });

  const closeMutation = useMutation({
    mutationFn: (closingNotes: string) => {
      const current = detailQuery.data?.ticket;
      if (!current) {
        throw new Error("Ticket details are still loading.");
      }
      return closeMaintenanceTicket(ticketId, {
        expected_updated_at: current.updated_at,
        restore_asset_active: restoreAssetActive,
        closing_notes: closingNotes,
      });
    },
    onSuccess: (res) => {
      setCloseOpen(false);
      handleMutationOutcome(res, "Maintenance ticket verified and CLOSED.");
    },
    onError: (err) => {
      setCloseOpen(false);
      setClientError(err, "Unable to close maintenance ticket.");
    },
  });

  const cancelMutation = useMutation({
    mutationFn: (reason: string) => {
      const current = detailQuery.data?.ticket;
      if (!current) {
        throw new Error("Ticket details are still loading.");
      }
      const allowRestore = canAssign || canClose;
      return cancelMaintenanceTicket(ticketId, {
        expected_updated_at: current.updated_at,
        reason,
        restore_asset_active: allowRestore ? cancelRestoreAsset : false,
      });
    },
    onSuccess: (res) => {
      setCancelOpen(false);
      setCancelRestoreAsset(false);
      handleMutationOutcome(res, "Maintenance ticket cancelled.");
    },
    onError: (err) => {
      setCancelOpen(false);
      setClientError(err, "Unable to cancel maintenance ticket.");
    },
  });

  const uploadAttachmentMutation = useMutation({
    mutationFn: async () => {
      if (!attFile) {
        throw new Error("Select a file to upload.");
      }
      const { mimeType } = validateLabopsUploadFile(
        attFile,
        LABOPS_MAINTENANCE_ALLOWED_EXTENSIONS
      );
      return uploadAndAttachMaintenanceAttachment({
        ticketId,
        file: attFile,
        mimeType,
        caption: attCaption.trim() || attFile.name,
      });
    },
    onSuccess: () => {
      setAttCaption("");
      setAttFile(null);
      refreshTicket("Attachment uploaded and linked to maintenance ticket.");
    },
    onError: (err) => setClientError(err, "Unable to upload ticket attachment."),
  });

  const detachAttachmentMutation = useMutation({
    mutationFn: (attachmentId: string) =>
      detachMaintenanceAttachment(ticketId, attachmentId),
    onSuccess: () => refreshTicket("Attachment detached from ticket."),
    onError: (err) => setClientError(err, "Unable to detach ticket attachment."),
  });

  async function handleDownloadAttachment(attachmentId: string) {
    try {
      const res = await getMaintenanceAttachmentDownloadUrl(ticketId, attachmentId);
      window.open(res.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setClientError(err, "Unable to issue attachment download URL.");
    }
  }

  function handleAttachmentSubmit(e: FormEvent) {
    e.preventDefault();
    setActionError(null);
    if (!attFile) {
      setActionError({ message: "Select a file to upload." });
      return;
    }
    try {
      validateLabopsUploadFile(attFile, LABOPS_MAINTENANCE_ALLOWED_EXTENSIONS);
    } catch (err) {
      setClientError(err, "Unsupported attachment file type.");
      return;
    }
    uploadAttachmentMutation.mutate();
  }

  if (detailQuery.error) {
    const err = detailQuery.error;
    return (
      <div className="space-y-4">
        <Link
          href="/labops/maintenance"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          <span>Back to Maintenance Queue</span>
        </Link>
        <ErrorState
          title="Unable to load maintenance ticket"
          message={
            err instanceof LabOpsClientError
              ? err.message
              : "Maintenance ticket unavailable."
          }
          requestId={err instanceof LabOpsClientError ? err.requestId : undefined}
          onRetry={() => void detailQuery.refetch()}
        />
      </div>
    );
  }

  const bundle = detailQuery.data;
  const ticket = bundle?.ticket;
  const asset = bundle?.asset;
  const laboratory = bundle?.laboratory;
  const assignments = bundle?.assignments ?? [];
  const records = bundle?.records ?? [];
  const attachments = bundle?.attachments ?? [];

  const isTerminal = ticket?.status === "CLOSED" || ticket?.status === "CANCELLED";
  const isAssignee =
    Boolean(ticket?.current_technician_membership_id) &&
    ticket?.current_technician_membership_id === membershipId;
  const isReporter =
    Boolean(ticket?.reported_by_membership_id) &&
    ticket?.reported_by_membership_id === membershipId;

  const canWorkTicket =
    !writeRestricted &&
    !isTerminal &&
    (canAssign || canClose || (isAssignee && canCreate));
  const canCancelTicket =
    !writeRestricted &&
    !isTerminal &&
    ["OPEN", "IN_REVIEW", "ASSIGNED"].includes(ticket?.status ?? "") &&
    (canAssign || canClose || (isReporter && canCreate));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Link
            href="/labops/maintenance"
            className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
          >
            <ArrowLeft className="size-4" aria-hidden="true" />
            <span>Maintenance Queue</span>
          </Link>
          <div className="mt-2 flex flex-wrap items-center gap-2.5">
            <h1 className="text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
              {ticket ? `${ticket.ticket_number} — ${ticket.title}` : "Loading ticket..."}
            </h1>
            {ticket ? <MaintenanceTicketStatusBadge status={ticket.status} /> : null}
            {ticket ? <MaintenancePriorityBadge priority={ticket.priority} /> : null}
            {asset ? <AssetStatusBadge status={asset.operational_status} /> : null}
          </div>
          {ticket && asset && laboratory ? (
            <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
              Equipment:{" "}
              <Link
                href={`/labops/assets/${asset.id}`}
                className="font-medium text-[var(--primary)] hover:underline"
              >
                {asset.asset_code} — {asset.name}
              </Link>{" "}
              · Lab:{" "}
              <Link
                href={`/labops/laboratories/${laboratory.id}`}
                className="font-medium text-[var(--primary)] hover:underline"
              >
                {laboratory.code} — {laboratory.name}
              </Link>
            </p>
          ) : null}
        </div>

        {ticket ? (
          <div className="flex flex-wrap items-center gap-2">
            {!writeRestricted && canAssign && ticket.status === "OPEN" ? (
              <Button type="button" variant="outline" onClick={() => setTriageOpen(true)}>
                <ShieldCheck className="size-4" aria-hidden="true" />
                <span>Triage</span>
              </Button>
            ) : null}
            {!writeRestricted && canAssign && !isTerminal ? (
              <Button type="button" variant="outline" onClick={() => setAssignOpen(true)}>
                <UserPlus className="size-4" aria-hidden="true" />
                <span>
                  {ticket.current_technician_membership_id ? "Reassign" : "Assign"}
                </span>
              </Button>
            ) : null}
            {canWorkTicket &&
            (ticket.status === "ASSIGNED" ||
              ticket.status === "WAITING_PARTS" ||
              ticket.status === "RESOLVED") ? (
              <Button
                type="button"
                variant="outline"
                disabled={transitionMutation.isPending}
                onClick={() => transitionMutation.mutate({ nextStatus: "IN_PROGRESS" })}
              >
                <Play className="size-4" aria-hidden="true" />
                <span>Start Repair</span>
              </Button>
            ) : null}
            {canWorkTicket &&
            (ticket.status === "ASSIGNED" || ticket.status === "IN_PROGRESS") ? (
              <Button
                type="button"
                variant="outline"
                disabled={transitionMutation.isPending}
                onClick={() => transitionMutation.mutate({ nextStatus: "WAITING_PARTS" })}
              >
                <PauseCircle className="size-4" aria-hidden="true" />
                <span>Waiting Parts</span>
              </Button>
            ) : null}
            {canWorkTicket ? (
              <Button type="button" variant="outline" onClick={() => setRecordOpen(true)}>
                <Plus className="size-4" aria-hidden="true" />
                <span>Log Repair Work</span>
              </Button>
            ) : null}
            {canWorkTicket &&
            (ticket.status === "IN_PROGRESS" || ticket.status === "WAITING_PARTS") ? (
              <Button
                type="button"
                disabled={resolveMutation.isPending || detailQuery.isFetching}
                onClick={() => resolveMutation.mutate()}
              >
                <CheckCircle2 className="size-4" aria-hidden="true" />
                <span>Mark Resolved</span>
              </Button>
            ) : null}
            {!writeRestricted && canClose && ticket.status === "RESOLVED" ? (
              <Button type="button" onClick={() => setCloseOpen(true)}>
                <CheckCircle2 className="size-4" aria-hidden="true" />
                <span>Verify &amp; Close</span>
              </Button>
            ) : null}
            {canCancelTicket ? (
              <Button
                type="button"
                variant="destructive"
                onClick={() => {
                  setCancelRestoreAsset(false);
                  setCancelOpen(true);
                }}
              >
                <XCircle className="size-4" aria-hidden="true" />
                <span>Cancel Ticket</span>
              </Button>
            ) : null}
          </div>
        ) : null}
      </div>

      {notice ? (
        <div
          role="status"
          className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--success-subtle)] px-4 py-3 text-[13px] font-medium text-[var(--success)]"
        >
          {notice}
        </div>
      ) : null}

      {impactNotice > 0 ? (
        <div
          role="status"
          className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--warning)]/40 bg-[var(--warning-subtle)] px-4 py-3 text-[13px] text-[var(--foreground)]"
        >
          <AlertTriangle
            className="mt-0.5 size-4 shrink-0 text-[var(--warning)]"
            aria-hidden="true"
          />
          <span>
            Equipment placed <strong>UNDER_MAINTENANCE</strong>. Flagged{" "}
            <strong className="tabular-nums">{impactNotice}</strong> upcoming{" "}
            <code>PENDING</code>/<code>APPROVED</code> booking(s) for staff review and
            notification (not auto-cancelled).
          </span>
        </div>
      ) : null}

      {actionError ? (
        <ErrorState
          title="Maintenance action failed"
          message={actionError.message}
          requestId={actionError.requestId}
        />
      ) : null}

      {ticket ? (
        <div className="grid gap-4 lg:grid-cols-3">
          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle className="text-[15px]">Fault Report Summary</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 text-[13px]">
              <p className="whitespace-pre-wrap leading-relaxed text-[var(--foreground)]">
                {ticket.description}
              </p>
              <dl className="grid gap-3 border-t border-[var(--border)] pt-3 sm:grid-cols-3">
                <div>
                  <dt className="text-[11px] uppercase tracking-wide text-[var(--muted-foreground)]">
                    Reported By
                  </dt>
                  <dd className="mt-0.5 font-medium text-[var(--foreground)]">
                    {ticket.reported_by_name || ticket.reported_by_membership_id}
                  </dd>
                  <dd className="text-[12px] text-[var(--muted-foreground)]">
                    {formatLabopsTimestamp(ticket.reported_at)}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] uppercase tracking-wide text-[var(--muted-foreground)]">
                    Current Technician
                  </dt>
                  <dd className="mt-0.5 font-medium text-[var(--foreground)]">
                    {ticket.current_technician_name || "Unassigned"}
                  </dd>
                  {ticket.current_technician_email ? (
                    <dd className="text-[12px] text-[var(--muted-foreground)]">
                      {ticket.current_technician_email}
                    </dd>
                  ) : null}
                </div>
                <div>
                  <dt className="text-[11px] uppercase tracking-wide text-[var(--muted-foreground)]">
                    Resolution &amp; Closure
                  </dt>
                  <dd className="mt-0.5 text-[12px] text-[var(--foreground)]">
                    Resolved: {formatLabopsTimestamp(ticket.resolved_at)}
                  </dd>
                  <dd className="text-[12px] text-[var(--muted-foreground)]">
                    Closed: {formatLabopsTimestamp(ticket.closed_at)}
                  </dd>
                </div>
              </dl>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="text-[15px]">Repair Cost &amp; Downtime</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 text-[13px] tabular-nums">
              <div className="flex items-center justify-between">
                <span className="text-[var(--muted-foreground)]">Total Repair Spend</span>
                <span className="text-[16px] font-semibold text-[var(--foreground)]">
                  {formatPaiseCurrency(ticket.total_repair_cost_paise)}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[var(--muted-foreground)]">Logged Downtime</span>
                <span className="font-medium text-[var(--foreground)]">
                  {ticket.total_downtime_minutes} min
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[var(--muted-foreground)]">Repair Records</span>
                <span className="font-medium text-[var(--foreground)]">
                  {records.length}
                </span>
              </div>
              {ticket.status === "RESOLVED" && records.length === 0 ? (
                <div className="rounded-[var(--radius-md)] border border-[var(--warning)]/40 bg-[var(--warning-subtle)] p-2.5 text-[12px] text-[var(--foreground)]">
                  At least one repair log record must be appended before a manager can
                  close this ticket.
                </div>
              ) : null}
            </CardContent>
          </Card>
        </div>
      ) : null}

      <Tabs
        tabs={[
          {
            id: "worklogs",
            label: "Repair Worklogs",
            count: records.length,
          },
          {
            id: "attachments",
            label: "Evidence & Receipts",
            count: attachments.length,
          },
          {
            id: "history",
            label: "Technician Assignments",
            count: assignments.length,
          },
        ]}
        activeTab={activeTab}
        onChange={(id) => setActiveTab(id as "worklogs" | "attachments" | "history")}
      />

      {activeTab === "worklogs" ? (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between gap-3">
            <CardTitle className="text-[15px]">
              Immutable Repair Worklogs &amp; Expenses
            </CardTitle>
            {canWorkTicket ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setRecordOpen(true)}
              >
                <Plus className="size-4" aria-hidden="true" />
                <span>Append Worklog</span>
              </Button>
            ) : null}
          </CardHeader>
          <CardContent className="space-y-3">
            {records.length === 0 ? (
              <div className="rounded-[var(--radius-md)] border border-dashed border-[var(--border)] py-8 text-center text-[13px] text-[var(--muted-foreground)]">
                <Wrench className="mx-auto mb-2 size-5 opacity-70" aria-hidden="true" />
                <p>No repair records logged yet.</p>
                <p className="mt-1 text-[12px]">
                  Log diagnostic steps, parts replaced, downtime, and cost in INR before
                  closing the ticket.
                </p>
              </div>
            ) : (
              records.map((rec) => (
                <div
                  key={rec.id}
                  className="rounded-[var(--radius-md)] border border-[var(--border)] p-4 text-[13px]"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <p className="font-medium text-[var(--foreground)]">
                        {rec.work_summary}
                      </p>
                      <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
                        Logged by{" "}
                        {rec.performed_by_name || rec.performed_by_membership_id} ·{" "}
                        {formatLabopsTimestamp(rec.performed_at)}
                      </p>
                    </div>
                    <div className="text-right tabular-nums">
                      <Badge variant="labops">
                        {formatPaiseCurrency(rec.repair_cost_paise)}
                      </Badge>
                      <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
                        {rec.downtime_minutes} min downtime
                      </p>
                    </div>
                  </div>
                  {rec.parts_replaced || rec.external_vendor_name ? (
                    <div className="mt-2.5 flex flex-wrap gap-x-6 gap-y-1 border-t border-[var(--border)] pt-2 text-[12px] text-[var(--muted-foreground)]">
                      {rec.parts_replaced ? (
                        <span>
                          <strong>Parts:</strong> {rec.parts_replaced}
                        </span>
                      ) : null}
                      {rec.external_vendor_name ? (
                        <span>
                          <strong>Vendor:</strong> {rec.external_vendor_name}
                        </span>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              ))
            )}
          </CardContent>
        </Card>
      ) : null}

      {activeTab === "attachments" ? (
        <div className="grid gap-4 lg:grid-cols-3">
          {canWorkTicket ? (
            <Card>
              <CardHeader>
                <CardTitle className="text-[15px]">
                  Upload Fault Photo / Invoice
                </CardTitle>
              </CardHeader>
              <CardContent>
                <form onSubmit={handleAttachmentSubmit} className="space-y-3">
                  <div>
                    <label
                      htmlFor="mnt-att-caption"
                      className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
                    >
                      Caption (Optional)
                    </label>
                    <Input
                      id="mnt-att-caption"
                      value={attCaption}
                      onChange={(e) => setAttCaption(e.target.value)}
                      maxLength={200}
                      placeholder="e.g. Burnt relay board photo / Vendor GST invoice"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="mnt-att-file"
                      className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
                    >
                      Select File
                    </label>
                    <input
                      id="mnt-att-file"
                      type="file"
                      accept=".pdf,.png,.jpg,.jpeg,.webp,.csv"
                      onChange={(e) => setAttFile(e.target.files?.[0] ?? null)}
                      className="block w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--background)] px-3 py-2 text-[13px] text-[var(--foreground)]"
                      required
                    />
                    <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
                      Allowed: PDF, PNG, JPEG, WEBP, or CSV (.txt and .svg rejected).
                    </p>
                  </div>
                  <Button
                    type="submit"
                    disabled={uploadAttachmentMutation.isPending || !attFile}
                    className="w-full"
                  >
                    <Upload className="size-4" aria-hidden="true" />
                    <span>
                      {uploadAttachmentMutation.isPending
                        ? "Uploading to S3..."
                        : "Upload & Attach"}
                    </span>
                  </Button>
                </form>
              </CardContent>
            </Card>
          ) : null}

          <Card className={canWorkTicket ? "lg:col-span-2" : "lg:col-span-3"}>
            <CardHeader>
              <CardTitle className="text-[15px]">Scoped Ticket Attachments</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              {attachments.length === 0 ? (
                <p className="py-6 text-center text-[13px] text-[var(--muted-foreground)]">
                  No attachments uploaded for this ticket.
                </p>
              ) : (
                attachments.map((att) => (
                  <div
                    key={att.id}
                    className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--border)] p-3 text-[13px]"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <FileText
                          className="size-4 shrink-0 text-[var(--primary)]"
                          aria-hidden="true"
                        />
                        <span className="truncate font-medium text-[var(--foreground)]">
                          {att.caption || att.original_filename}
                        </span>
                        <Badge variant="outline">{att.mime_type || "file"}</Badge>
                      </div>
                      <p className="mt-0.5 text-[12px] text-[var(--muted-foreground)]">
                        {att.original_filename} ·{" "}
                        {Math.max(1, Math.round(att.size_bytes / 1024))} KB ·{" "}
                        {formatLabopsTimestamp(att.created_at)}
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => void handleDownloadAttachment(att.id)}
                      >
                        <Download className="size-4" aria-hidden="true" />
                        <span>Download</span>
                      </Button>
                      {canWorkTicket ? (
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={detachAttachmentMutation.isPending}
                          onClick={() => detachAttachmentMutation.mutate(att.id)}
                        >
                          <Trash2 className="size-4" aria-hidden="true" />
                          <span>Detach</span>
                        </Button>
                      ) : null}
                    </div>
                  </div>
                ))
              )}
            </CardContent>
          </Card>
        </div>
      ) : null}

      {activeTab === "history" ? (
        <Card>
          <CardHeader>
            <CardTitle className="text-[15px]">Technician Assignment History</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {assignments.length === 0 ? (
              <p className="py-6 text-center text-[13px] text-[var(--muted-foreground)]">
                No technician assignments recorded yet.
              </p>
            ) : (
              assignments.map((assign) => (
                <div
                  key={assign.id}
                  className="flex flex-wrap items-start justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--border)] p-3 text-[13px]"
                >
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-medium text-[var(--foreground)]">
                        {assign.technician_name || assign.technician_membership_id}
                      </span>
                      <Badge variant={assign.is_current ? "success" : "neutral"}>
                        {assign.is_current ? "Current Assignee" : "Previous"}
                      </Badge>
                    </div>
                    <p className="mt-0.5 text-[12px] text-[var(--muted-foreground)]">
                      Assigned by{" "}
                      {assign.assigned_by_name || assign.assigned_by_membership_id} ·{" "}
                      {formatLabopsTimestamp(assign.assigned_at)}
                    </p>
                    {assign.notes ? (
                      <p className="mt-1 text-[12px] text-[var(--foreground)]">
                        {assign.notes}
                      </p>
                    ) : null}
                  </div>
                </div>
              ))
            )}
          </CardContent>
        </Card>
      ) : null}

      {ticket ? (
        <>
          <MaintenanceTriageDialog
            open={triageOpen}
            onClose={() => setTriageOpen(false)}
            ticket={ticket}
            onSuccess={(res) =>
              handleMutationOutcome(
                res,
                `Ticket ${res.ticket.ticket_number} triaged into IN_REVIEW.`
              )
            }
          />
          <MaintenanceAssignDialog
            open={assignOpen}
            onClose={() => setAssignOpen(false)}
            ticket={ticket}
            onSuccess={(res) =>
              handleMutationOutcome(
                res,
                `Technician assigned to ${res.ticket.ticket_number}.`
              )
            }
          />
          <MaintenanceRecordDialog
            open={recordOpen}
            onClose={() => setRecordOpen(false)}
            ticket={ticket}
            onSuccess={() =>
              refreshTicket("Repair worklog and expense recorded (append-only).")
            }
          />
          <ConfirmDialog
            open={closeOpen}
            onClose={() => setCloseOpen(false)}
            title={`Verify & Close ${ticket.ticket_number}`}
            description="Confirm that repair quality checks passed and lock this maintenance ticket."
            confirmLabel="Verify & Close Ticket"
            isPending={closeMutation.isPending}
            requireReason={false}
            reasonLabel="Verification / Closing Notes (Optional)"
            onConfirm={(notes) => closeMutation.mutateAsync(notes).then(() => undefined)}
          >
            <div className="space-y-3">
              {records.length === 0 ? (
                <p className="rounded-[var(--radius-md)] border border-[var(--destructive)]/40 bg-[var(--destructive-subtle)] p-2.5 text-[12px] font-medium text-[var(--destructive)]">
                  Cannot close: at least one MaintenanceRecord repair log is required.
                </p>
              ) : null}
              <label className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 p-3 text-[13px] text-[var(--foreground)]">
                <input
                  type="checkbox"
                  checked={restoreAssetActive}
                  onChange={(e) => setRestoreAssetActive(e.target.checked)}
                  className="mt-0.5 size-4 rounded border-[var(--border)]"
                />
                <span>
                  Restore equipment operational status to <strong>ACTIVE</strong> if no
                  other open outage remains
                </span>
              </label>
            </div>
          </ConfirmDialog>
          <ConfirmDialog
            open={cancelOpen}
            onClose={() => {
              setCancelOpen(false);
              setCancelRestoreAsset(false);
            }}
            title={`Cancel ${ticket.ticket_number}`}
            description="Cancelling closes the ticket cleanly without modifying equipment status unless you explicitly choose to restore an active outage when no other open ticket remains."
            confirmLabel="Confirm Cancellation"
            confirmVariant="destructive"
            isPending={cancelMutation.isPending}
            requireReason={true}
            reasonLabel="Cancellation Reason"
            reasonPlaceholder="e.g. Duplicate report or false alarm verified on bench..."
            onConfirm={(reason) =>
              cancelMutation.mutateAsync(reason).then(() => undefined)
            }
          >
            {(canAssign || canClose) &&
            asset?.operational_status === "UNDER_MAINTENANCE" ? (
              <label className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 p-3 text-[13px] text-[var(--foreground)]">
                <input
                  type="checkbox"
                  checked={cancelRestoreAsset}
                  onChange={(e) => setCancelRestoreAsset(e.target.checked)}
                  className="mt-0.5 size-4 rounded border-[var(--border)]"
                />
                <span>
                  Restore equipment operational status to <strong>ACTIVE</strong> if no
                  other non-terminal maintenance ticket remains open
                </span>
              </label>
            ) : null}
          </ConfirmDialog>
        </>
      ) : null}
    </div>
  );
}
