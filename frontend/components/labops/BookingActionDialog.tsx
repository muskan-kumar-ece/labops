"use client";

import { useMutation } from "@tanstack/react-query";
import { FormEvent, useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  approveBooking,
  cancelBooking,
  checkInBooking,
  completeBooking,
  createSubmissionIdempotencyKey,
  rejectBooking,
} from "@/lib/api/labops";
import { BookingRecord } from "@/lib/types/labops";

export type BookingActionKind = "approve" | "reject" | "cancel" | "check-in" | "complete";

const ACTION_COPY: Record<
  BookingActionKind,
  {
    title: string;
    description: string;
    submitLabel: string;
    remarksLabel: string;
    remarksPlaceholder: string;
    destructive?: boolean;
    required?: boolean;
  }
> = {
  approve: {
    title: "Approve Booking Request",
    description:
      "Confirms exclusive reservation window under lab & equipment conflict locking.",
    submitLabel: "Confirm Approval",
    remarksLabel: "Approval Remarks (Optional)",
    remarksPlaceholder: "e.g. Cleared for bench session; safety briefing completed.",
  },
  reject: {
    title: "Reject Booking Request",
    description: "Declines the PENDING reservation request and notifies the requester.",
    submitLabel: "Reject Request",
    remarksLabel: "Rejection Reason (Required)",
    remarksPlaceholder: "e.g. Scheduled preventive calibration window.",
    destructive: true,
    required: true,
  },
  cancel: {
    title: "Cancel Booking",
    description: "Cancels the reservation and releases the time slot for other bookings.",
    submitLabel: "Cancel Booking",
    remarksLabel: "Cancellation Reason (Optional)",
    remarksPlaceholder: "e.g. Test plan rescheduled to next week.",
    destructive: true,
  },
  "check-in": {
    title: "Check In Session",
    description: "Records active session arrival for this approved reservation.",
    submitLabel: "Check In",
    remarksLabel: "Check-In Notes (Optional)",
    remarksPlaceholder: "e.g. Key issued & pre-run check verified.",
  },
  complete: {
    title: "Complete Session",
    description: "Marks the session completed and releases future exclusion constraints.",
    submitLabel: "Mark Completed",
    remarksLabel: "Completion Notes (Optional)",
    remarksPlaceholder: "e.g. Probes calibrated & bench cleared.",
  },
};

export interface BookingActionDialogProps {
  booking: BookingRecord | null;
  action: BookingActionKind | null;
  onClose: () => void;
  onSuccess: (updated: BookingRecord, action: BookingActionKind) => void;
  onStaleRefresh?: () => void;
}

export function BookingActionDialog({
  booking,
  action,
  onClose,
  onSuccess,
  onStaleRefresh,
}: BookingActionDialogProps) {
  if (!booking || !action) {
    return null;
  }

  return (
    <BookingActionDialogContent
      key={`${booking.id}-${action}`}
      booking={booking}
      action={action}
      onClose={onClose}
      onSuccess={onSuccess}
      onStaleRefresh={onStaleRefresh}
    />
  );
}

function BookingActionDialogContent({
  booking,
  action,
  onClose,
  onSuccess,
  onStaleRefresh,
}: BookingActionDialogProps & {
  booking: BookingRecord;
  action: BookingActionKind;
}) {
  const inputId = useId();
  const [remarks, setRemarks] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [idemKey, setIdemKey] = useState(() => createSubmissionIdempotencyKey());

  const mutation = useMutation({
    mutationFn: async () => {
      const payload = {
        remarks: remarks.trim(),
        expected_updated_at: booking.updated_at,
      };
      const requestOptions = { idempotencyKey: idemKey };
      if (action === "approve") {
        return approveBooking(booking.id, payload, requestOptions);
      }
      if (action === "reject") {
        return rejectBooking(booking.id, payload, requestOptions);
      }
      if (action === "cancel") {
        return cancelBooking(booking.id, payload, requestOptions);
      }
      if (action === "check-in") {
        return checkInBooking(booking.id, payload, requestOptions);
      }
      return completeBooking(booking.id, payload, requestOptions);
    },
    onSuccess: (updated) => {
      setIdemKey(createSubmissionIdempotencyKey());
      setErrorMsg(null);
      onSuccess(updated, action);
    },
    onError: (err) => {
      if (err instanceof LabOpsClientError) {
        setErrorMsg(err.message);
        if (err.code === "CONCURRENT_MODIFICATION" && onStaleRefresh) {
          onStaleRefresh();
        }
      } else {
        setErrorMsg("Unable to complete booking action.");
      }
    },
  });

  const copy = ACTION_COPY[action];
  const targetLabel =
    booking.resource_type === "ASSET"
      ? `${booking.asset_code} — ${booking.asset_name}`
      : `${booking.laboratory_code} — ${booking.laboratory_name}`;

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);
    if (copy.required && !remarks.trim()) {
      setErrorMsg("Please provide a rejection reason before submitting.");
      return;
    }
    mutation.mutate();
  }

  return (
    <Dialog
      open={Boolean(booking && action)}
      onClose={onClose}
      title={copy.title}
      description={`${targetLabel} · ${copy.description}`}
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {errorMsg ? (
          <div
            role="alert"
            className="rounded-[var(--radius-md)] border border-[var(--destructive)] bg-[var(--destructive-subtle)] px-3.5 py-2.5 text-[13px] font-medium text-[var(--destructive)]"
          >
            {errorMsg}
          </div>
        ) : null}

        <div>
          <label
            htmlFor={inputId}
            className="mb-1.5 block text-[13px] font-medium text-[var(--foreground)]"
          >
            {copy.remarksLabel}
          </label>
          <Input
            id={inputId}
            placeholder={copy.remarksPlaceholder}
            maxLength={500}
            required={Boolean(copy.required)}
            value={remarks}
            onChange={(e) => {
              setRemarks(e.target.value);
              setIdemKey(createSubmissionIdempotencyKey());
            }}
          />
        </div>

        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="outline" onClick={onClose}>
            Close
          </Button>
          <Button
            type="submit"
            variant={copy.destructive ? "destructive" : "primary"}
            disabled={mutation.isPending || (Boolean(copy.required) && !remarks.trim())}
          >
            {mutation.isPending ? "Processing..." : copy.submitLabel}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
