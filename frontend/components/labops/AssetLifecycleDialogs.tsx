"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { FormEvent, useState } from "react";

import { ErrorState } from "@/components/shared/ErrorState";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  assignAssetCustodian,
  decommissionAsset,
  listLaboratories,
  reactivateAsset,
  regenerateAssetQr,
  transferAsset,
  transitionAssetStatus,
  unassignAssetCustodian,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import { MemberRecord, PaginatedResponse } from "@/lib/auth/types";
import { AssetCondition, AssetRecord } from "@/lib/types/labops";

interface BaseActionDialogProps {
  open: boolean;
  onClose: () => void;
  asset: AssetRecord;
  onCompleted: (note?: string) => void;
  onRefreshStale?: () => void;
}

function formatErr(err: unknown): {
  message: string;
  code?: string;
  requestId?: string;
} {
  if (err instanceof LabOpsClientError) {
    return { message: err.message, code: err.code, requestId: err.requestId };
  }
  return { message: "Operation failed. Please verify inputs and retry." };
}

export function AssetTransitionDialog({
  open,
  onClose,
  asset,
  onCompleted,
  onRefreshStale,
}: BaseActionDialogProps) {
  const [toStatus, setToStatus] = useState<"ACTIVE" | "UNDER_MAINTENANCE" | "INACTIVE">(
    asset.operational_status === "ACTIVE" ? "UNDER_MAINTENANCE" : "ACTIVE"
  );
  const [toCondition, setToCondition] = useState<AssetCondition>(asset.condition);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<ReturnType<typeof formatErr> | null>(null);

  const mut = useMutation({
    mutationFn: () =>
      transitionAssetStatus(asset.id, {
        expected_updated_at: asset.updated_at,
        to_status: toStatus,
        to_condition: toCondition,
        reason: reason.trim(),
      }),
    onSuccess: (res) => {
      setError(null);
      setReason("");
      onCompleted(
        res.impacted_bookings_count > 0
          ? `Status updated. ${res.impacted_bookings_count} upcoming booking(s) flagged & requesters notified.`
          : "Asset status updated and recorded in immutable history."
      );
    },
    onError: (err) => setError(formatErr(err)),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    mut.mutate();
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Transition Asset Status"
      description="Changes append an immutable row to asset status history and flag affected upcoming bookings."
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error ? (
          <ErrorState
            message={error.message}
            requestId={error.requestId}
            onRetry={
              error.code === "OPTIMISTIC_CONCURRENCY_CONFLICT"
                ? onRefreshStale
                : undefined
            }
          />
        ) : null}
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <label htmlFor="trans-status" className="block text-[13px] font-medium">
              Target Status
            </label>
            <Select
              id="trans-status"
              value={toStatus}
              onChange={(e) =>
                setToStatus(e.target.value as "ACTIVE" | "UNDER_MAINTENANCE" | "INACTIVE")
              }
            >
              <option value="ACTIVE">Active</option>
              <option value="UNDER_MAINTENANCE">Under Maintenance</option>
              <option value="INACTIVE">Inactive</option>
            </Select>
          </div>
          <div className="space-y-1.5">
            <label htmlFor="trans-cond" className="block text-[13px] font-medium">
              Condition Assessment
            </label>
            <Select
              id="trans-cond"
              value={toCondition}
              onChange={(e) => setToCondition(e.target.value as AssetCondition)}
            >
              <option value="EXCELLENT">Excellent</option>
              <option value="GOOD">Good</option>
              <option value="FAIR">Fair</option>
              <option value="POOR">Poor</option>
              <option value="DAMAGED">Damaged</option>
            </Select>
          </div>
        </div>
        <div className="space-y-1.5">
          <label htmlFor="trans-reason" className="block text-[13px] font-medium">
            Transition Reason
          </label>
          <Input
            id="trans-reason"
            required
            placeholder="Scheduled preventive calibration or optical alignment"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </div>
        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" isLoading={mut.isPending}>
            Apply Transition
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function AssetDecommissionDialog({
  open,
  onClose,
  asset,
  onCompleted,
  onRefreshStale,
}: BaseActionDialogProps) {
  const [targetStatus, setTargetStatus] = useState<"DECOMMISSIONED" | "DISPOSED">(
    "DECOMMISSIONED"
  );
  const [reason, setReason] = useState("");
  const [error, setError] = useState<ReturnType<typeof formatErr> | null>(null);

  const mut = useMutation({
    mutationFn: () =>
      decommissionAsset(asset.id, {
        expected_updated_at: asset.updated_at,
        target_status: targetStatus,
        reason: reason.trim(),
      }),
    onSuccess: (res) => {
      setError(null);
      setReason("");
      onCompleted(
        res.impacted_bookings_count > 0
          ? `Asset retired to ${targetStatus}. ${res.impacted_bookings_count} upcoming booking(s) flagged.`
          : `Asset retired to ${targetStatus}.`
      );
    },
    onError: (err) => setError(formatErr(err)),
  });

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Retire Asset (Decommission / Dispose)"
      description="DECOMMISSIONED assets free quota and may be reactivated later; DISPOSED assets are permanently terminal."
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          mut.mutate();
        }}
        className="space-y-4"
      >
        {error ? (
          <ErrorState
            message={error.message}
            requestId={error.requestId}
            onRetry={
              error.code === "OPTIMISTIC_CONCURRENCY_CONFLICT"
                ? onRefreshStale
                : undefined
            }
          />
        ) : null}
        <div className="space-y-1.5">
          <label htmlFor="retire-target" className="block text-[13px] font-medium">
            Retirement Action
          </label>
          <Select
            id="retire-target"
            value={targetStatus}
            onChange={(e) =>
              setTargetStatus(e.target.value as "DECOMMISSIONED" | "DISPOSED")
            }
          >
            <option value="DECOMMISSIONED">Decommission (Reversible with quota)</option>
            <option value="DISPOSED">Permanent Disposal (Irreversible)</option>
          </Select>
        </div>
        <div className="space-y-1.5">
          <label htmlFor="retire-reason" className="block text-[13px] font-medium">
            Audit Reason
          </label>
          <Input
            id="retire-reason"
            required
            placeholder="End-of-life condemnation certificate reference"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </div>
        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="destructive" isLoading={mut.isPending}>
            {targetStatus === "DISPOSED" ? "Permanently Dispose" : "Decommission Asset"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function AssetReactivateDialog({
  open,
  onClose,
  asset,
  onCompleted,
  onRefreshStale,
}: BaseActionDialogProps) {
  const [targetStatus, setTargetStatus] = useState<
    "ACTIVE" | "UNDER_MAINTENANCE" | "INACTIVE"
  >("ACTIVE");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<ReturnType<typeof formatErr> | null>(null);

  const mut = useMutation({
    mutationFn: () =>
      reactivateAsset(asset.id, {
        expected_updated_at: asset.updated_at,
        target_status: targetStatus,
        reason: reason.trim(),
      }),
    onSuccess: () => {
      setError(null);
      setReason("");
      onCompleted("Asset reactivated after commercial quota verification.");
    },
    onError: (err) => setError(formatErr(err)),
  });

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Reactivate Decommissioned Asset"
      description="Validates available active-asset capacity quota before returning equipment to operational use."
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          mut.mutate();
        }}
        className="space-y-4"
      >
        {error ? (
          <ErrorState
            message={error.message}
            requestId={error.requestId}
            onRetry={
              error.code === "OPTIMISTIC_CONCURRENCY_CONFLICT"
                ? onRefreshStale
                : undefined
            }
          />
        ) : null}
        <div className="space-y-1.5">
          <label htmlFor="reactivate-target" className="block text-[13px] font-medium">
            Target Operational State
          </label>
          <Select
            id="reactivate-target"
            value={targetStatus}
            onChange={(e) =>
              setTargetStatus(
                e.target.value as "ACTIVE" | "UNDER_MAINTENANCE" | "INACTIVE"
              )
            }
          >
            <option value="ACTIVE">Active</option>
            <option value="UNDER_MAINTENANCE">Under Maintenance</option>
            <option value="INACTIVE">Inactive</option>
          </Select>
        </div>
        <div className="space-y-1.5">
          <label htmlFor="reactivate-reason" className="block text-[13px] font-medium">
            Reactivation Reason
          </label>
          <Input
            id="reactivate-reason"
            required
            placeholder="Refurbished and passed calibration bench inspection"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </div>
        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" isLoading={mut.isPending}>
            Reactivate Asset
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function AssetTransferDialog({
  open,
  onClose,
  asset,
  onCompleted,
  onRefreshStale,
}: BaseActionDialogProps) {
  const { auth } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const [toLabId, setToLabId] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<ReturnType<typeof formatErr> | null>(null);

  const labsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-transfer-labs")
      : ["idle", "transfer-labs"],
    queryFn: () => listLaboratories({ page_size: 100 }),
    enabled: open && Boolean(tenantId),
  });

  const mut = useMutation({
    mutationFn: () =>
      transferAsset(asset.id, {
        expected_updated_at: asset.updated_at,
        to_laboratory_id: toLabId,
        reason: reason.trim(),
      }),
    onSuccess: (res) => {
      setError(null);
      setReason("");
      const extras: string[] = ["Asset transferred atomically."];
      if (res.closed_assignment_id) {
        extras.push("Previous custodian assignment closed automatically.");
      }
      if (res.impacted_bookings_count > 0) {
        extras.push(
          `${res.impacted_bookings_count} upcoming booking(s) flagged and requesters notified.`
        );
      }
      onCompleted(extras.join(" "));
    },
    onError: (err) => setError(formatErr(err)),
  });

  const destinationLabs = (labsQuery.data?.results ?? []).filter(
    (l) => l.id !== asset.laboratory_id && l.status !== "INACTIVE"
  );

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Transfer Asset to Another Laboratory"
      description="Atomically relocates the equipment, closes any active custodian assignment, and flags impacted upcoming bookings."
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          mut.mutate();
        }}
        className="space-y-4"
      >
        {error ? (
          <ErrorState
            message={error.message}
            requestId={error.requestId}
            onRetry={
              error.code === "OPTIMISTIC_CONCURRENCY_CONFLICT"
                ? onRefreshStale
                : undefined
            }
          />
        ) : null}
        <div className="space-y-1.5">
          <label htmlFor="transfer-dest-lab" className="block text-[13px] font-medium">
            Destination Laboratory
          </label>
          <Select
            id="transfer-dest-lab"
            required
            value={toLabId}
            onChange={(e) => setToLabId(e.target.value)}
          >
            <option value="">Select destination laboratory...</option>
            {destinationLabs.map((l) => (
              <option key={l.id} value={l.id}>
                {l.code} — {l.name} ({l.department_name || l.department_id})
              </option>
            ))}
          </Select>
        </div>
        <div className="space-y-1.5">
          <label htmlFor="transfer-reason" className="block text-[13px] font-medium">
            Transfer Reason
          </label>
          <Input
            id="transfer-reason"
            required
            placeholder="Reallocation for Photonics Winter Term experiments"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </div>
        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" isLoading={mut.isPending}>
            Confirm Transfer
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function AssetCustodianDialog({
  open,
  onClose,
  asset,
  onCompleted,
  onRefreshStale,
}: BaseActionDialogProps) {
  const { auth, canAny } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const canListMembers = canAny("organization.users.invite", "organization.roles.manage");
  const isUnassign = Boolean(asset.active_assignment);

  const [assigneeId, setAssigneeId] = useState(auth?.membership?.id ?? "");
  const [notes, setNotes] = useState("");
  const [error, setError] = useState<ReturnType<typeof formatErr> | null>(null);

  const membersQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-custodian-members")
      : ["idle", "custodian-members"],
    queryFn: () =>
      apiFetch<PaginatedResponse<MemberRecord>>(
        "/organization/memberships/?page_size=100"
      ),
    enabled: open && Boolean(tenantId) && canListMembers && !isUnassign,
  });

  const mut = useMutation({
    mutationFn: () =>
      isUnassign
        ? unassignAssetCustodian(asset.id, {
            expected_updated_at: asset.updated_at,
            notes: notes.trim(),
          })
        : assignAssetCustodian(asset.id, {
            expected_updated_at: asset.updated_at,
            assignee_membership_id: assigneeId.trim(),
            notes: notes.trim(),
          }),
    onSuccess: () => {
      setError(null);
      setNotes("");
      onCompleted(
        isUnassign ? "Custodian assignment closed." : "Equipment custodian assigned."
      );
    },
    onError: (err) => setError(formatErr(err)),
  });

  const activeMembers = (membersQuery.data?.results ?? []).filter(
    (m) => m.status === "ACTIVE"
  );

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={isUnassign ? "End Custodian Assignment" : "Assign Equipment Custodian"}
      description={
        isUnassign
          ? "Marks the active custodian handover complete."
          : "Bind a single active responsible staff custodian to this asset."
      }
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          mut.mutate();
        }}
        className="space-y-4"
      >
        {error ? (
          <ErrorState
            message={error.message}
            requestId={error.requestId}
            onRetry={
              error.code === "OPTIMISTIC_CONCURRENCY_CONFLICT"
                ? onRefreshStale
                : undefined
            }
          />
        ) : null}

        {!isUnassign ? (
          <div className="space-y-1.5">
            <label htmlFor="custodian-member" className="block text-[13px] font-medium">
              Custodian Staff Member
            </label>
            {canListMembers ? (
              <Select
                id="custodian-member"
                required
                value={assigneeId}
                onChange={(e) => setAssigneeId(e.target.value)}
              >
                <option value="">Select member...</option>
                {activeMembers.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.full_name} ({m.email})
                  </option>
                ))}
              </Select>
            ) : (
              <Input
                id="custodian-member"
                variant="monospace"
                required
                placeholder="Target membership UUID"
                value={assigneeId}
                onChange={(e) => setAssigneeId(e.target.value)}
              />
            )}
          </div>
        ) : null}

        <div className="space-y-1.5">
          <label htmlFor="custodian-notes" className="block text-[13px] font-medium">
            Handover Notes
          </label>
          <Input
            id="custodian-notes"
            placeholder="Bench keys and accessories verified"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
          />
        </div>

        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" isLoading={mut.isPending}>
            {isUnassign ? "Close Assignment" : "Assign Custodian"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function AssetQrRegenerateDialog({
  open,
  onClose,
  asset,
  onCompleted,
  onRefreshStale,
}: BaseActionDialogProps) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState<ReturnType<typeof formatErr> | null>(null);

  const mut = useMutation({
    mutationFn: () =>
      regenerateAssetQr(asset.id, {
        expected_updated_at: asset.updated_at,
        reason: reason.trim(),
      }),
    onSuccess: () => {
      setError(null);
      setReason("");
      onCompleted("Opaque QR identifier rotated. Reprint and replace physical sticker.");
    },
    onError: (err) => setError(formatErr(err)),
  });

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Regenerate Asset QR Identifier"
      description="Immediately invalidates previously printed QR stickers and issues a fresh opaque cryptographic token."
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          mut.mutate();
        }}
        className="space-y-4"
      >
        {error ? (
          <ErrorState
            message={error.message}
            requestId={error.requestId}
            onRetry={
              error.code === "OPTIMISTIC_CONCURRENCY_CONFLICT"
                ? onRefreshStale
                : undefined
            }
          />
        ) : null}
        <div className="space-y-1.5">
          <label htmlFor="qr-regen-reason" className="block text-[13px] font-medium">
            Regeneration Reason
          </label>
          <Input
            id="qr-regen-reason"
            required
            placeholder="Physical label damaged or security rotation"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </div>
        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="destructive" isLoading={mut.isPending}>
            Rotate QR Identifier
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
