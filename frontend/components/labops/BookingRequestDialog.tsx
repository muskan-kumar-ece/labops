"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { AlertTriangle, CalendarCheck2, CheckCircle2, Lock } from "lucide-react";
import { FormEvent, useId, useMemo, useState } from "react";

import { formatLabopsTimestamp } from "@/components/labops/StatusBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  checkBookingAvailability,
  createSubmissionIdempotencyKey,
  listAssets,
  listLaboratories,
  listLinkableResearchProjects,
  requestBooking,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import {
  BookingAvailabilityResponse,
  BookingRecord,
  BookingResourceType,
} from "@/lib/types/labops";

export interface BookingRequestDialogProps {
  open: boolean;
  onClose: () => void;
  onSuccess: (created: BookingRecord) => void;
  defaultResourceType?: BookingResourceType;
  defaultLaboratoryId?: string;
  defaultAssetId?: string;
}

function toLocalInputValue(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function buildDefaultWindow(): { starts: string; ends: string } {
  const base = new Date();
  base.setDate(base.getDate() + 1);
  base.setHours(9, 0, 0, 0);
  const end = new Date(base.getTime() + 2 * 60 * 60 * 1000);
  return {
    starts: toLocalInputValue(base),
    ends: toLocalInputValue(end),
  };
}

export function BookingRequestDialog(props: BookingRequestDialogProps) {
  if (!props.open) {
    return null;
  }
  const key = `${props.defaultResourceType ?? "LABORATORY"}-${props.defaultLaboratoryId ?? ""}-${props.defaultAssetId ?? ""}`;
  return <BookingRequestDialogContent key={key} {...props} />;
}

function BookingRequestDialogContent({
  open,
  onClose,
  onSuccess,
  defaultResourceType = "LABORATORY",
  defaultLaboratoryId = "",
  defaultAssetId = "",
}: BookingRequestDialogProps) {
  const { auth } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const formId = useId();
  const initialWindow = useMemo(() => buildDefaultWindow(), []);

  const [resourceType, setResourceType] =
    useState<BookingResourceType>(defaultResourceType);
  const [laboratoryId, setLaboratoryId] = useState(defaultLaboratoryId);
  const [assetId, setAssetId] = useState(defaultAssetId);
  const [researchProjectId, setResearchProjectId] = useState("");
  const [startsLocal, setStartsLocal] = useState(initialWindow.starts);
  const [endsLocal, setEndsLocal] = useState(initialWindow.ends);
  const [purpose, setPurpose] = useState("");
  const [availability, setAvailability] = useState<BookingAvailabilityResponse | null>(
    null
  );
  const [formError, setFormError] = useState<string | null>(null);
  const [idemKey, setIdemKey] = useState(() => createSubmissionIdempotencyKey());

  const labsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-booking-labs")
      : ["idle", "booking-labs"],
    queryFn: () => listLaboratories({ page_size: 100 }),
    enabled: open && Boolean(tenantId) && resourceType === "LABORATORY",
  });

  const assetsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-booking-assets")
      : ["idle", "booking-assets"],
    queryFn: () => listAssets({ page_size: 100 }),
    enabled: open && Boolean(tenantId) && resourceType === "ASSET",
  });

  const projectsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-linkable-projects")
      : ["idle", "booking-projects"],
    queryFn: () => listLinkableResearchProjects(),
    enabled: open && Boolean(tenantId),
  });

  const availabilityMutation = useMutation({
    mutationFn: async () => {
      const startsIso = new Date(startsLocal).toISOString();
      const endsIso = new Date(endsLocal).toISOString();
      return checkBookingAvailability({
        resource_type: resourceType,
        laboratory_id: resourceType === "LABORATORY" ? laboratoryId : null,
        asset_id: resourceType === "ASSET" ? assetId : null,
        starts_at: startsIso,
        ends_at: endsIso,
      });
    },
    onSuccess: (res) => {
      setFormError(null);
      setAvailability(res);
    },
    onError: (err) => {
      setAvailability(null);
      setFormError(
        err instanceof LabOpsClientError
          ? err.message
          : "Unable to check availability for the selected time window."
      );
    },
  });

  const submitMutation = useMutation({
    mutationFn: async () => {
      const startsIso = new Date(startsLocal).toISOString();
      const endsIso = new Date(endsLocal).toISOString();
      return requestBooking(
        {
          resource_type: resourceType,
          laboratory_id: resourceType === "LABORATORY" ? laboratoryId : null,
          asset_id: resourceType === "ASSET" ? assetId : null,
          research_project_id: researchProjectId || null,
          starts_at: startsIso,
          ends_at: endsIso,
          purpose: purpose.trim(),
        },
        { idempotencyKey: idemKey }
      );
    },
    onSuccess: (created) => {
      setIdemKey(createSubmissionIdempotencyKey());
      setFormError(null);
      onSuccess(created);
    },
    onError: (err) => {
      // Preserve idemKey so retries after transient network/5xx failures remain idempotent.
      setFormError(
        err instanceof LabOpsClientError
          ? err.message
          : "Unable to submit booking request."
      );
    },
  });

  const targetMissing = resourceType === "LABORATORY" ? !laboratoryId : !assetId;

  function validateWindow(): boolean {
    if (targetMissing) {
      setFormError(
        resourceType === "LABORATORY"
          ? "Please select a laboratory."
          : "Please select an equipment asset."
      );
      return false;
    }
    const startMs = new Date(startsLocal).getTime();
    const endMs = new Date(endsLocal).getTime();
    if (Number.isNaN(startMs) || Number.isNaN(endMs) || endMs <= startMs) {
      setFormError("End time must be strictly after start time.");
      return false;
    }
    return true;
  }

  function handleCheckAvailability() {
    setFormError(null);
    if (!validateWindow()) {
      return;
    }
    availabilityMutation.mutate();
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setFormError(null);
    if (!validateWindow()) {
      return;
    }
    if (!purpose.trim()) {
      setFormError("Please enter a concise booking purpose.");
      return;
    }
    submitMutation.mutate();
  }

  const labs = labsQuery.data?.results ?? [];
  const assets = (assetsQuery.data?.results ?? []).filter(
    (a) =>
      a.operational_status !== "DECOMMISSIONED" && a.operational_status !== "DISPOSED"
  );
  const projects = projectsQuery.data?.results ?? [];

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Request Resource Booking"
      description="Check live slot availability including parent laboratory lock rules before requesting approval."
      className="max-w-xl"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {formError ? (
          <div
            role="alert"
            className="rounded-[var(--radius-md)] border border-[var(--destructive)] bg-[var(--destructive-subtle)] px-3.5 py-2.5 text-[13px] font-medium text-[var(--destructive)]"
          >
            {formError}
          </div>
        ) : null}

        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label
              htmlFor={`${formId}-rtype`}
              className="mb-1.5 block text-[13px] font-medium text-[var(--foreground)]"
            >
              Resource Type
            </label>
            <Select
              id={`${formId}-rtype`}
              value={resourceType}
              onChange={(e) => {
                setResourceType(e.target.value as BookingResourceType);
                setAvailability(null);
                setIdemKey(createSubmissionIdempotencyKey());
              }}
            >
              <option value="LABORATORY">Laboratory Space</option>
              <option value="ASSET">Equipment Asset</option>
            </Select>
          </div>

          {resourceType === "LABORATORY" ? (
            <div>
              <label
                htmlFor={`${formId}-lab`}
                className="mb-1.5 block text-[13px] font-medium text-[var(--foreground)]"
              >
                Laboratory
              </label>
              <Select
                id={`${formId}-lab`}
                value={laboratoryId}
                onChange={(e) => {
                  setLaboratoryId(e.target.value);
                  setAvailability(null);
                  setIdemKey(createSubmissionIdempotencyKey());
                }}
              >
                <option value="">Select laboratory...</option>
                {labs.map((lab) => (
                  <option key={lab.id} value={lab.id}>
                    {lab.code} — {lab.name}
                  </option>
                ))}
              </Select>
            </div>
          ) : (
            <div>
              <label
                htmlFor={`${formId}-asset`}
                className="mb-1.5 block text-[13px] font-medium text-[var(--foreground)]"
              >
                Equipment Asset
              </label>
              <Select
                id={`${formId}-asset`}
                value={assetId}
                onChange={(e) => {
                  setAssetId(e.target.value);
                  setAvailability(null);
                  setIdemKey(createSubmissionIdempotencyKey());
                }}
              >
                <option value="">Select equipment...</option>
                {assets.map((asset) => (
                  <option key={asset.id} value={asset.id}>
                    {asset.asset_code} — {asset.name} ({asset.laboratory_code})
                  </option>
                ))}
              </Select>
            </div>
          )}
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label
              htmlFor={`${formId}-starts`}
              className="mb-1.5 block text-[13px] font-medium text-[var(--foreground)]"
            >
              Start Time
            </label>
            <Input
              id={`${formId}-starts`}
              type="datetime-local"
              value={startsLocal}
              onChange={(e) => {
                setStartsLocal(e.target.value);
                setAvailability(null);
                setIdemKey(createSubmissionIdempotencyKey());
              }}
              required
            />
          </div>
          <div>
            <label
              htmlFor={`${formId}-ends`}
              className="mb-1.5 block text-[13px] font-medium text-[var(--foreground)]"
            >
              End Time
            </label>
            <Input
              id={`${formId}-ends`}
              type="datetime-local"
              value={endsLocal}
              onChange={(e) => {
                setEndsLocal(e.target.value);
                setAvailability(null);
                setIdemKey(createSubmissionIdempotencyKey());
              }}
              required
            />
          </div>
        </div>

        <div>
          <label
            htmlFor={`${formId}-project`}
            className="mb-1.5 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Linked Research Project (Optional)
          </label>
          <Select
            id={`${formId}-project`}
            value={researchProjectId}
            onChange={(e) => {
              setResearchProjectId(e.target.value);
              setIdemKey(createSubmissionIdempotencyKey());
            }}
          >
            <option value="">None / General Academic Use</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.project_code} — {p.title}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label
            htmlFor={`${formId}-purpose`}
            className="mb-1.5 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Purpose / Session Objective
          </label>
          <Input
            id={`${formId}-purpose`}
            placeholder="e.g. RF S-parameter measurement batch #4"
            maxLength={255}
            value={purpose}
            onChange={(e) => {
              setPurpose(e.target.value);
              setIdemKey(createSubmissionIdempotencyKey());
            }}
            required
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-3.5 py-2.5">
          <div className="flex items-center gap-2 text-[12px] text-[var(--muted-foreground)]">
            <CalendarCheck2 className="size-4 shrink-0" aria-hidden="true" />
            <span>Preview slot availability &amp; parent lab lock status</span>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={handleCheckAvailability}
            disabled={availabilityMutation.isPending}
          >
            {availabilityMutation.isPending ? "Checking..." : "Check Availability"}
          </Button>
        </div>

        {availability ? (
          <div
            role="status"
            className={`space-y-2 rounded-[var(--radius-md)] border p-3 text-[13px] ${
              availability.available
                ? "border-[var(--success)] bg-[var(--success-subtle)] text-[var(--foreground)]"
                : "border-[var(--warning)] bg-[var(--warning-subtle)] text-[var(--foreground)]"
            }`}
          >
            <div className="flex flex-wrap items-center gap-2 font-medium">
              {availability.available ? (
                <CheckCircle2
                  className="size-4 text-[var(--success)]"
                  aria-hidden="true"
                />
              ) : (
                <AlertTriangle
                  className="size-4 text-[var(--warning)]"
                  aria-hidden="true"
                />
              )}
              <span>
                {availability.available
                  ? "Slot available for approval"
                  : availability.reason || "Blocking overlap or lock detected"}
              </span>
              {availability.follow_lab_lock_active ? (
                <Badge variant="info" className="gap-1">
                  <Lock className="size-3" aria-hidden="true" />
                  <span>FOLLOW_LAB_LOCK</span>
                </Badge>
              ) : null}
            </div>

            {availability.conflicts.length > 0 ? (
              <ul className="space-y-1 text-[12px] text-[var(--muted-foreground)]">
                {availability.conflicts.map((c) => (
                  <li key={c.booking_id}>
                    • {c.conflict_source} ({c.status}):{" "}
                    <span className="tabular-nums">
                      {formatLabopsTimestamp(c.starts_at)} –{" "}
                      {formatLabopsTimestamp(c.ends_at)}
                    </span>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}

        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="submit"
            disabled={
              submitMutation.isPending ||
              (availability !== null && !availability.resource_bookable)
            }
          >
            {submitMutation.isPending ? "Submitting..." : "Submit Booking Request"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
