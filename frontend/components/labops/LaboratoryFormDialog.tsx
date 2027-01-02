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
  createLaboratory,
  listLaboratoryTypes,
  updateLaboratory,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import {
  CampusRecord,
  DepartmentRecord,
  MemberRecord,
  PaginatedResponse,
} from "@/lib/auth/types";
import { LaboratoryRecord, LaboratoryStatus } from "@/lib/types/labops";

export interface LaboratoryFormDialogProps {
  open: boolean;
  onClose: () => void;
  editing: LaboratoryRecord | null;
  onSuccess: (impactedBookingsCount?: number) => void;
  onRefreshStale?: () => void;
}

export function LaboratoryFormDialog({
  open,
  onClose,
  editing,
  onSuccess,
  onRefreshStale,
}: LaboratoryFormDialogProps) {
  const { auth, canAny } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const canListMembers = canAny("organization.users.invite", "organization.roles.manage");

  const [campusId, setCampusId] = useState(
    editing?.campus_id ?? auth?.membership?.primary_campus_id ?? ""
  );
  const [departmentId, setDepartmentId] = useState(
    editing?.department_id ?? auth?.membership?.primary_department_id ?? ""
  );
  const [laboratoryTypeId, setLaboratoryTypeId] = useState(
    editing?.laboratory_type_id ?? ""
  );
  const [code, setCode] = useState(editing?.code ?? "");
  const [name, setName] = useState(editing?.name ?? "");
  const [roomNumber, setRoomNumber] = useState(editing?.room_number ?? "");
  const [capacity, setCapacity] = useState(String(editing?.capacity ?? 0));
  const [inchargeId, setInchargeId] = useState(editing?.incharge_membership_id ?? "");
  const [status, setStatus] = useState<LaboratoryStatus>(editing?.status ?? "ACTIVE");
  const [isBookable, setIsBookable] = useState(editing?.is_bookable ?? true);
  const [lockContained, setLockContained] = useState(
    editing?.lock_contained_assets ?? true
  );
  const [reason, setReason] = useState("");
  const [error, setError] = useState<{
    message: string;
    code?: string;
    requestId?: string;
  } | null>(null);

  const campusesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-form-campuses")
      : ["idle", "form-campuses"],
    queryFn: () =>
      apiFetch<PaginatedResponse<CampusRecord>>("/organization/campuses/?page_size=100"),
    enabled: open && Boolean(tenantId) && !editing,
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-form-departments", campusId)
      : ["idle", "form-departments", campusId],
    queryFn: () =>
      apiFetch<PaginatedResponse<DepartmentRecord>>(
        `/organization/departments/?page_size=100${campusId ? `&campus_id=${encodeURIComponent(campusId)}` : ""}`
      ),
    enabled: open && Boolean(tenantId) && !editing,
  });

  const labTypesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-form-lab-types")
      : ["idle", "form-lab-types"],
    queryFn: () => listLaboratoryTypes({ page_size: 100, is_active: true }),
    enabled: open && Boolean(tenantId),
  });

  const membersQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-form-members")
      : ["idle", "form-members"],
    queryFn: () =>
      apiFetch<PaginatedResponse<MemberRecord>>(
        "/organization/memberships/?page_size=100"
      ),
    enabled: open && Boolean(tenantId) && canListMembers,
  });

  const saveMutation = useMutation({
    mutationFn: async () => {
      const parsedCap = Math.max(0, Number.parseInt(capacity || "0", 10) || 0);
      if (editing) {
        return updateLaboratory(editing.id, {
          expected_updated_at: editing.updated_at,
          laboratory_type_id: laboratoryTypeId || undefined,
          code: code.trim(),
          name: name.trim(),
          room_number: roomNumber.trim(),
          capacity: parsedCap,
          incharge_membership_id: inchargeId.trim() || null,
          is_bookable: isBookable,
          lock_contained_assets: lockContained,
          status,
          reason: reason.trim(),
        });
      }
      const created = await createLaboratory({
        campus_id: campusId,
        department_id: departmentId,
        laboratory_type_id: laboratoryTypeId,
        code: code.trim(),
        name: name.trim(),
        room_number: roomNumber.trim(),
        capacity: parsedCap,
        incharge_membership_id: inchargeId.trim() || null,
        is_bookable: isBookable,
        lock_contained_assets: lockContained,
        status,
      });
      return {
        laboratory: created,
        impacted_bookings_count: 0,
        impacted_booking_ids: [],
      };
    },
    onSuccess: (res) => {
      setError(null);
      onSuccess(res.impacted_bookings_count);
    },
    onError: (err) => {
      if (err instanceof LabOpsClientError) {
        setError({
          message: err.message,
          code: err.code,
          requestId: err.requestId,
        });
      } else {
        setError({ message: "Unable to save laboratory record." });
      }
    },
  });

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    saveMutation.mutate();
  }

  const activeCampuses = campusesQuery.data?.results ?? [];
  const activeDepartments = departmentsQuery.data?.results ?? [];
  const activeLabTypes = labTypesQuery.data?.results ?? [];
  const activeMembers = (membersQuery.data?.results ?? []).filter(
    (m) => m.status === "ACTIVE"
  );

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={editing ? `Edit Laboratory (${editing.code})` : "Register Laboratory"}
      description={
        editing
          ? "Modify configuration, availability, or asset lock behavior."
          : "Assign laboratory to an active campus, department, and institutional taxonomy."
      }
      className="max-w-2xl"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error ? (
          <ErrorState
            title={
              error.code === "QUOTA_EXCEEDED"
                ? "Laboratory quota reached"
                : error.code === "OPTIMISTIC_CONCURRENCY_CONFLICT"
                  ? "Concurrent edit detected"
                  : "Save failed"
            }
            message={error.message}
            requestId={error.requestId}
            onRetry={
              error.code === "OPTIMISTIC_CONCURRENCY_CONFLICT"
                ? onRefreshStale
                : undefined
            }
          />
        ) : null}

        {!editing ? (
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <label
                htmlFor="lab-campus"
                className="block text-[13px] font-medium text-[var(--foreground)]"
              >
                Campus
              </label>
              <Select
                id="lab-campus"
                required
                value={campusId}
                onChange={(e) => {
                  setCampusId(e.target.value);
                  setDepartmentId("");
                }}
              >
                <option value="">Select campus...</option>
                {activeCampuses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.code} — {c.name}
                  </option>
                ))}
              </Select>
            </div>
            <div className="space-y-1.5">
              <label
                htmlFor="lab-department"
                className="block text-[13px] font-medium text-[var(--foreground)]"
              >
                Department
              </label>
              <Select
                id="lab-department"
                required
                value={departmentId}
                onChange={(e) => setDepartmentId(e.target.value)}
              >
                <option value="">Select department...</option>
                {activeDepartments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.code} — {d.name}
                  </option>
                ))}
              </Select>
            </div>
          </div>
        ) : null}

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <label
              htmlFor="lab-type"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Laboratory Type
            </label>
            <Select
              id="lab-type"
              required
              value={laboratoryTypeId}
              onChange={(e) => setLaboratoryTypeId(e.target.value)}
            >
              <option value="">Select type...</option>
              {activeLabTypes.map((lt) => (
                <option key={lt.id} value={lt.id}>
                  {lt.code} — {lt.name}
                </option>
              ))}
            </Select>
          </div>
          <div className="space-y-1.5">
            <label
              htmlFor="lab-status"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Operational Status
            </label>
            <Select
              id="lab-status"
              value={status}
              onChange={(e) => setStatus(e.target.value as LaboratoryStatus)}
            >
              <option value="ACTIVE">Active (counts toward quota)</option>
              <option value="UNDER_MAINTENANCE">
                Under Maintenance (counts toward quota)
              </option>
              <option value="INACTIVE">Inactive (excluded from quota)</option>
            </Select>
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-3">
          <div className="space-y-1.5">
            <label
              htmlFor="lab-code"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Lab Code
            </label>
            <Input
              id="lab-code"
              variant="monospace"
              required
              maxLength={40}
              placeholder="ECE-VLSI-01"
              value={code}
              onChange={(e) => setCode(e.target.value)}
            />
          </div>
          <div className="space-y-1.5 sm:col-span-2">
            <label
              htmlFor="lab-name"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Laboratory Name
            </label>
            <Input
              id="lab-name"
              required
              maxLength={160}
              placeholder="Photonics & Fiber Optics Laboratory"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-3">
          <div className="space-y-1.5">
            <label
              htmlFor="lab-room"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Room / Block
            </label>
            <Input
              id="lab-room"
              maxLength={60}
              placeholder="B-204"
              value={roomNumber}
              onChange={(e) => setRoomNumber(e.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <label
              htmlFor="lab-capacity"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Bench Capacity
            </label>
            <Input
              id="lab-capacity"
              type="number"
              min={0}
              value={capacity}
              onChange={(e) => setCapacity(e.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <label
              htmlFor="lab-incharge"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Lab In-Charge
            </label>
            {canListMembers ? (
              <Select
                id="lab-incharge"
                value={inchargeId}
                onChange={(e) => setInchargeId(e.target.value)}
              >
                <option value="">Unassigned</option>
                {activeMembers.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.full_name} ({m.email})
                  </option>
                ))}
              </Select>
            ) : (
              <Input
                id="lab-incharge"
                variant="monospace"
                placeholder="Optional membership UUID"
                value={inchargeId}
                onChange={(e) => setInchargeId(e.target.value)}
              />
            )}
          </div>
        </div>

        <div className="grid gap-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/40 p-3 sm:grid-cols-2">
          <label className="flex cursor-pointer items-start gap-2.5 text-[13px]">
            <input
              type="checkbox"
              className="mt-0.5 size-4 rounded border-[var(--border-strong)]"
              checked={isBookable}
              onChange={(e) => setIsBookable(e.target.checked)}
            />
            <span>
              <span className="font-medium text-[var(--foreground)]">
                Allow room bookings
              </span>
              <span className="block text-[12px] text-[var(--muted-foreground)]">
                Disabling flags existing room reservations for review.
              </span>
            </span>
          </label>
          <label className="flex cursor-pointer items-start gap-2.5 text-[13px]">
            <input
              type="checkbox"
              className="mt-0.5 size-4 rounded border-[var(--border-strong)]"
              checked={lockContained}
              onChange={(e) => setLockContained(e.target.checked)}
            />
            <span>
              <span className="font-medium text-[var(--foreground)]">
                Lock contained assets on outage
              </span>
              <span className="block text-[12px] text-[var(--muted-foreground)]">
                Blocks FOLLOW_LAB_LOCK instruments during lab maintenance/inactive states.
              </span>
            </span>
          </label>
        </div>

        {editing ? (
          <div className="space-y-1.5">
            <label
              htmlFor="lab-reason"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              Change Note (optional)
            </label>
            <Input
              id="lab-reason"
              placeholder="Document reason for configuration or status change"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </div>
        ) : null}

        <div className="flex items-center justify-end gap-2 pt-2">
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" isLoading={saveMutation.isPending}>
            {editing ? "Save Changes" : "Register Laboratory"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
