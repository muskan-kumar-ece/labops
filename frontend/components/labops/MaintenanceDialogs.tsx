"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { FormEvent, useState } from "react";

import { formatPaiseCurrency } from "@/components/labops/StatusBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ErrorState } from "@/components/shared/ErrorState";
import { FileUploader } from "@/components/shared/FileUploader";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  LABOPS_MAINTENANCE_ALLOWED_EXTENSIONS,
  assignMaintenanceTicket,
  createMaintenanceRecord,
  createMaintenanceTicket,
  fetchAllPages,
  listAssets,
  listMaintenanceTechnicians,
  rupeesInputToPaise,
  triageMaintenanceTicket,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import {
  MaintenanceMutationResponse,
  MaintenancePriority,
  MaintenanceTicketRecord,
  MaintenanceWorklogRecord,
} from "@/lib/types/labops";
import { FileRecordItem } from "@/lib/types/phase3";

function toFormError(err: unknown, fallback: string) {
  if (err instanceof LabOpsClientError) {
    return { message: err.message, requestId: err.requestId };
  }
  return { message: err instanceof Error ? err.message : fallback };
}

function MaintenanceCreateForm({
  onClose,
  defaultAssetId,
  onCreated,
}: {
  onClose: () => void;
  defaultAssetId: string;
  onCreated: (res: MaintenanceMutationResponse) => void;
}) {
  const { auth } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";

  const [assetId, setAssetId] = useState(defaultAssetId);
  const [title, setTitle] = useState("");
  const [priority, setPriority] = useState<MaintenancePriority>("MEDIUM");
  const [description, setDescription] = useState("");
  const [uploadedFiles, setUploadedFiles] = useState<FileRecordItem[]>([]);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const assetsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-maint-create-assets")
      : ["idle", "labops-maint-create-assets"],
    queryFn: () => fetchAllPages((page) => listAssets({ page, page_size: 100 })),
    enabled: Boolean(tenantId),
  });

  const eligibleAssets = (assetsQuery.data ?? []).filter(
    (a) =>
      a.id === defaultAssetId ||
      (a.operational_status !== "DISPOSED" && a.operational_status !== "DECOMMISSIONED")
  );

  const mutation = useMutation({
    mutationFn: () =>
      createMaintenanceTicket({
        asset_id: assetId,
        title: title.trim(),
        description: description.trim(),
        priority,
        attachment_file_ids: uploadedFiles.map((f) => f.id),
      }),
    onSuccess: (res) => {
      onCreated(res);
      onClose();
    },
    onError: (err) => setError(toFormError(err, "Unable to report maintenance issue.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!assetId) {
      setError({ message: "Select the equipment asset experiencing the fault." });
      return;
    }
    if (!title.trim()) {
      setError({ message: "Fault summary title is required." });
      return;
    }
    if (!description.trim()) {
      setError({ message: "Provide detailed fault symptoms and observations." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title="Could not create ticket"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div>
        <label
          htmlFor="mnt-create-asset"
          className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
        >
          Equipment Asset
        </label>
        <Select
          id="mnt-create-asset"
          value={assetId}
          onChange={(e) => setAssetId(e.target.value)}
          required
        >
          <option value="">Select scoped asset...</option>
          {eligibleAssets.map((a) => (
            <option key={a.id} value={a.id}>
              {a.asset_code} — {a.name} ({a.laboratory_code})
            </option>
          ))}
        </Select>
        {assetsQuery.isLoading ? (
          <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
            Loading scoped equipment...
          </p>
        ) : assetsQuery.error ? (
          <p role="alert" className="mt-1 text-[12px] text-[var(--destructive)]">
            {toFormError(assetsQuery.error, "Unable to load scoped equipment.").message}
          </p>
        ) : null}
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <div className="sm:col-span-2">
          <label
            htmlFor="mnt-create-title"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Fault Summary Title
          </label>
          <Input
            id="mnt-create-title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            maxLength={200}
            placeholder="e.g. Vacuum chamber seal leak during pump-down"
            required
          />
        </div>
        <div>
          <label
            htmlFor="mnt-create-priority"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Priority
          </label>
          <Select
            id="mnt-create-priority"
            value={priority}
            onChange={(e) => setPriority(e.target.value as MaintenancePriority)}
          >
            <option value="LOW">Low</option>
            <option value="MEDIUM">Medium</option>
            <option value="HIGH">High</option>
            <option value="CRITICAL">Critical</option>
          </Select>
        </div>
      </div>

      <div>
        <label
          htmlFor="mnt-create-description"
          className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
        >
          Detailed Fault Description
        </label>
        <textarea
          id="mnt-create-description"
          rows={4}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          placeholder="Describe error codes, abnormal readings, or safety precautions..."
          required
          className="w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--background)] px-3 py-2 text-[14px] text-[var(--foreground)] focus:outline-none focus:ring-2 focus:ring-[var(--ring)]"
        />
      </div>

      <div className="space-y-2">
        <FileUploader
          module="labops"
          resourceType="maintenance"
          accept=".pdf,.png,.jpg,.jpeg,.webp,.csv,application/pdf,image/png,image/jpeg,image/webp,text/csv"
          allowedExtensions={[...LABOPS_MAINTENANCE_ALLOWED_EXTENSIONS]}
          label="Initial Fault Photo or Log (Optional)"
          helperText="PDF, PNG, JPEG, WEBP, or CSV files stored privately in institutional S3 (.txt and .svg rejected)."
          onUploaded={(rec) =>
            setUploadedFiles((prev) =>
              prev.some((f) => f.id === rec.id) ? prev : [...prev, rec]
            )
          }
        />
        {uploadedFiles.length > 0 ? (
          <div className="flex flex-wrap gap-1.5">
            {uploadedFiles.map((f) => (
              <Badge key={f.id} variant="info">
                {f.original_filename}
              </Badge>
            ))}
          </div>
        ) : null}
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
        <Button type="submit" disabled={mutation.isPending}>
          {mutation.isPending ? "Creating Ticket..." : "Create Maintenance Ticket"}
        </Button>
      </div>
    </form>
  );
}

export function MaintenanceCreateDialog({
  open,
  onClose,
  defaultAssetId = "",
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  defaultAssetId?: string;
  onCreated: (res: MaintenanceMutationResponse) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Report Corrective Maintenance"
      description="Create an asset-linked fault ticket and attach optional diagnostic photos or reports."
      className="max-w-xl"
    >
      {open ? (
        <MaintenanceCreateForm
          key={defaultAssetId || "new-ticket"}
          onClose={onClose}
          defaultAssetId={defaultAssetId}
          onCreated={onCreated}
        />
      ) : null}
    </Dialog>
  );
}

function MaintenanceTriageForm({
  onClose,
  ticket,
  onSuccess,
}: {
  onClose: () => void;
  ticket: MaintenanceTicketRecord;
  onSuccess: (res: MaintenanceMutationResponse) => void;
}) {
  const [priority, setPriority] = useState<MaintenancePriority>(ticket.priority);
  const [markOutage, setMarkOutage] = useState(
    ticket.asset_operational_status !== "UNDER_MAINTENANCE"
  );
  const [reason, setReason] = useState("");
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const mutation = useMutation({
    mutationFn: () =>
      triageMaintenanceTicket(ticket.id, {
        expected_updated_at: ticket.updated_at,
        priority,
        mark_asset_under_maintenance: markOutage,
        reason: reason.trim(),
      }),
    onSuccess: (res) => {
      onSuccess(res);
      onClose();
    },
    onError: (err) => setError(toFormError(err, "Unable to triage ticket.")),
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
          title="Triage blocked"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div>
        <label
          htmlFor="mnt-triage-priority"
          className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
        >
          Verified Priority
        </label>
        <Select
          id="mnt-triage-priority"
          value={priority}
          onChange={(e) => setPriority(e.target.value as MaintenancePriority)}
        >
          <option value="LOW">Low</option>
          <option value="MEDIUM">Medium</option>
          <option value="HIGH">High</option>
          <option value="CRITICAL">Critical</option>
        </Select>
      </div>

      <label className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 p-3 text-[13px] text-[var(--foreground)]">
        <input
          type="checkbox"
          checked={markOutage}
          onChange={(e) => setMarkOutage(e.target.checked)}
          className="mt-0.5 size-4 rounded border-[var(--border)]"
        />
        <span>
          <span className="font-medium">
            Transition {ticket.asset_code} to UNDER_MAINTENANCE
          </span>
          <span className="mt-0.5 block text-[12px] text-[var(--muted-foreground)]">
            Blocks new reservations and flags upcoming PENDING or APPROVED bookings for
            staff review without auto-cancelling them.
          </span>
        </span>
      </label>

      <div>
        <label
          htmlFor="mnt-triage-reason"
          className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
        >
          Triage Notes (Optional)
        </label>
        <Input
          id="mnt-triage-reason"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          maxLength={500}
          placeholder="Initial engineering assessment or outage note..."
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
        <Button type="submit" disabled={mutation.isPending}>
          {mutation.isPending ? "Saving..." : "Confirm Triage"}
        </Button>
      </div>
    </form>
  );
}

export function MaintenanceTriageDialog({
  open,
  onClose,
  ticket,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  ticket: MaintenanceTicketRecord;
  onSuccess: (res: MaintenanceMutationResponse) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={`Triage ${ticket.ticket_number}`}
      description="Move ticket from OPEN to IN_REVIEW and optionally place equipment into UNDER_MAINTENANCE."
      className="max-w-lg"
    >
      {open ? (
        <MaintenanceTriageForm
          key={`${ticket.id}-${ticket.updated_at}`}
          onClose={onClose}
          ticket={ticket}
          onSuccess={onSuccess}
        />
      ) : null}
    </Dialog>
  );
}

function MaintenanceAssignForm({
  onClose,
  ticket,
  onSuccess,
}: {
  onClose: () => void;
  ticket: MaintenanceTicketRecord;
  onSuccess: (res: MaintenanceMutationResponse) => void;
}) {
  const { auth } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";

  const [techId, setTechId] = useState(ticket.current_technician_membership_id ?? "");
  const [notes, setNotes] = useState("");
  const [markOutage, setMarkOutage] = useState(false);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const techsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-maint-techs", ticket.asset_id)
      : ["idle", "labops-maint-techs"],
    queryFn: () => listMaintenanceTechnicians({ asset_id: ticket.asset_id }),
    enabled: Boolean(tenantId && ticket.asset_id),
  });

  const technicians = techsQuery.data?.results ?? [];

  const mutation = useMutation({
    mutationFn: () =>
      assignMaintenanceTicket(ticket.id, {
        expected_updated_at: ticket.updated_at,
        technician_membership_id: techId,
        notes: notes.trim(),
        mark_asset_under_maintenance: markOutage,
      }),
    onSuccess: (res) => {
      onSuccess(res);
      onClose();
    },
    onError: (err) => setError(toFormError(err, "Unable to assign technician.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!techId) {
      setError({ message: "Select a scoped technician to assign." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title="Assignment failed"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div>
        <label
          htmlFor="mnt-assign-tech"
          className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
        >
          Assigned Technician
        </label>
        <Select
          id="mnt-assign-tech"
          value={techId}
          onChange={(e) => setTechId(e.target.value)}
          required
        >
          <option value="">Select active technician...</option>
          {technicians.map((t) => (
            <option key={t.membership_id} value={t.membership_id}>
              {t.full_name} ({t.email})
            </option>
          ))}
        </Select>
        {techsQuery.isLoading ? (
          <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
            Loading scoped maintenance personnel...
          </p>
        ) : technicians.length === 0 ? (
          <p className="mt-1 text-[12px] text-[var(--destructive)]">
            No active scoped staff holding maintenance permissions found for this asset.
          </p>
        ) : null}
      </div>

      {ticket.asset_operational_status !== "UNDER_MAINTENANCE" ? (
        <label className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 p-3 text-[13px] text-[var(--foreground)]">
          <input
            type="checkbox"
            checked={markOutage}
            onChange={(e) => setMarkOutage(e.target.checked)}
            className="mt-0.5 size-4 rounded border-[var(--border)]"
          />
          <span>
            <span className="font-medium">Mark equipment UNDER_MAINTENANCE</span>
            <span className="mt-0.5 block text-[12px] text-[var(--muted-foreground)]">
              Flags upcoming PENDING/APPROVED bookings and alerts booking holders.
            </span>
          </span>
        </label>
      ) : null}

      <div>
        <label
          htmlFor="mnt-assign-notes"
          className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
        >
          Assignment Instructions (Optional)
        </label>
        <textarea
          id="mnt-assign-notes"
          rows={3}
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          placeholder="Dispatch instructions, spares locker location, or calibration check..."
          className="w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--background)] px-3 py-2 text-[14px] text-[var(--foreground)] focus:outline-none focus:ring-2 focus:ring-[var(--ring)]"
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
        <Button type="submit" disabled={mutation.isPending}>
          {mutation.isPending ? "Assigning..." : "Save Assignment"}
        </Button>
      </div>
    </form>
  );
}

export function MaintenanceAssignDialog({
  open,
  onClose,
  ticket,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  ticket: MaintenanceTicketRecord;
  onSuccess: (res: MaintenanceMutationResponse) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={
        ticket.current_technician_membership_id
          ? `Reassign ${ticket.ticket_number}`
          : `Assign Technician — ${ticket.ticket_number}`
      }
      description="Assigning an OPEN or IN_REVIEW ticket advances it to ASSIGNED."
      className="max-w-lg"
    >
      {open ? (
        <MaintenanceAssignForm
          key={`${ticket.id}-${ticket.updated_at}`}
          onClose={onClose}
          ticket={ticket}
          onSuccess={onSuccess}
        />
      ) : null}
    </Dialog>
  );
}

function MaintenanceRecordForm({
  onClose,
  ticket,
  onSuccess,
}: {
  onClose: () => void;
  ticket: MaintenanceTicketRecord;
  onSuccess: (record: MaintenanceWorklogRecord) => void;
}) {
  const [workSummary, setWorkSummary] = useState("");
  const [partsReplaced, setPartsReplaced] = useState("");
  const [costInr, setCostInr] = useState("");
  const [vendorName, setVendorName] = useState("");
  const [downtimeMinutes, setDowntimeMinutes] = useState("0");
  const [uploadedFiles, setUploadedFiles] = useState<FileRecordItem[]>([]);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  let previewPaise = 0;
  let costValid = true;
  try {
    previewPaise = costInr.trim() ? rupeesInputToPaise(costInr) : 0;
  } catch {
    costValid = false;
  }

  const mutation = useMutation({
    mutationFn: () => {
      const paise = costInr.trim() ? rupeesInputToPaise(costInr) : 0;
      const downtime = Number(downtimeMinutes || "0");
      return createMaintenanceRecord(ticket.id, {
        work_summary: workSummary.trim(),
        parts_replaced: partsReplaced.trim(),
        repair_cost_paise: paise,
        external_vendor_name: vendorName.trim(),
        downtime_minutes: downtime,
        attachment_file_ids: uploadedFiles.map((f) => f.id),
      });
    },
    onSuccess: (rec) => {
      onSuccess(rec);
      onClose();
    },
    onError: (err) => setError(toFormError(err, "Unable to log repair work.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!workSummary.trim()) {
      setError({ message: "Work summary is required for every repair record." });
      return;
    }
    if (!costValid) {
      setError({ message: "Repair cost in INR must be a valid non-negative number." });
      return;
    }
    const downtime = Number(downtimeMinutes || "0");
    if (!Number.isInteger(downtime) || downtime < 0) {
      setError({ message: "Downtime minutes must be a non-negative whole number." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title="Could not save repair log"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div>
        <label
          htmlFor="mnt-rec-summary"
          className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
        >
          Repair Work Performed
        </label>
        <textarea
          id="mnt-rec-summary"
          rows={3}
          value={workSummary}
          onChange={(e) => setWorkSummary(e.target.value)}
          placeholder="Replaced O-ring Viton kit, flushed foreline trap, verified 1e-5 Torr base vacuum."
          required
          className="w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--background)] px-3 py-2 text-[14px] text-[var(--foreground)] focus:outline-none focus:ring-2 focus:ring-[var(--ring)]"
        />
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="mnt-rec-parts"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Parts Replaced (Optional)
          </label>
          <Input
            id="mnt-rec-parts"
            value={partsReplaced}
            onChange={(e) => setPartsReplaced(e.target.value)}
            placeholder="KF-25 Viton O-ring, Pirani gauge head"
          />
        </div>
        <div>
          <label
            htmlFor="mnt-rec-vendor"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            External Vendor (Optional)
          </label>
          <Input
            id="mnt-rec-vendor"
            value={vendorName}
            onChange={(e) => setVendorName(e.target.value)}
            maxLength={160}
            placeholder="Acme Scientific Service Pvt Ltd"
          />
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="mnt-rec-cost"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Repair Cost (INR ₹)
          </label>
          <Input
            id="mnt-rec-cost"
            type="number"
            min="0"
            step="0.01"
            value={costInr}
            onChange={(e) => setCostInr(e.target.value)}
            placeholder="0.00"
          />
          <p className="mt-1 text-[11px] tabular-nums text-[var(--muted-foreground)]">
            Stored in integer paise:{" "}
            {costValid
              ? `${previewPaise} paise (${formatPaiseCurrency(previewPaise)})`
              : "Invalid"}
          </p>
        </div>
        <div>
          <label
            htmlFor="mnt-rec-downtime"
            className="mb-1 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Equipment Downtime (Minutes)
          </label>
          <Input
            id="mnt-rec-downtime"
            type="number"
            min="0"
            step="1"
            value={downtimeMinutes}
            onChange={(e) => setDowntimeMinutes(e.target.value)}
            required
          />
        </div>
      </div>

      <div className="space-y-2">
        <FileUploader
          module="labops"
          resourceType="maintenance"
          resourceId={ticket.id}
          accept=".pdf,.png,.jpg,.jpeg,.webp,.csv,application/pdf,image/png,image/jpeg,image/webp,text/csv"
          allowedExtensions={[...LABOPS_MAINTENANCE_ALLOWED_EXTENSIONS]}
          label="Receipt or Service Report (Optional)"
          helperText="Links uploaded PDF, PNG, JPEG, WEBP, or CSV invoice directly to this repair log."
          onUploaded={(rec) =>
            setUploadedFiles((prev) =>
              prev.some((f) => f.id === rec.id) ? prev : [...prev, rec]
            )
          }
        />
        {uploadedFiles.length > 0 ? (
          <div className="flex flex-wrap gap-1.5">
            {uploadedFiles.map((f) => (
              <Badge key={f.id} variant="info">
                {f.original_filename}
              </Badge>
            ))}
          </div>
        ) : null}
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
        <Button type="submit" disabled={mutation.isPending}>
          {mutation.isPending ? "Saving Worklog..." : "Append Repair Record"}
        </Button>
      </div>
    </form>
  );
}

export function MaintenanceRecordDialog({
  open,
  onClose,
  ticket,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  ticket: MaintenanceTicketRecord;
  onSuccess: (record: MaintenanceWorklogRecord) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={`Log Repair Work — ${ticket.ticket_number}`}
      description="Repair records are append-only expense & labor logs; at least one log is required before closing."
      className="max-w-xl"
    >
      {open ? (
        <MaintenanceRecordForm
          key={`${ticket.id}-${ticket.records_count}`}
          onClose={onClose}
          ticket={ticket}
          onSuccess={onSuccess}
        />
      ) : null}
    </Dialog>
  );
}
