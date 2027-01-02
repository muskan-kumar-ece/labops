"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  CheckCheck,
  CheckCircle2,
  Clock,
  Play,
  ShieldCheck,
  Wrench,
  X,
} from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import {
  BookingActionDialog,
  BookingActionKind,
} from "@/components/labops/BookingActionDialog";
import {
  BookingStatusBadge,
  formatLabopsTimestamp,
} from "@/components/labops/StatusBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { LabOpsClientError } from "@/lib/api/errors";
import { getBooking } from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";

export default function BookingDetailPage() {
  const params = useParams<{ id: string }>();
  const bookingId = params.id;
  const { auth, can, canAny } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const membershipId = auth?.membership?.id ?? "";
  const queryClient = useQueryClient();

  const canViewBookings = canAny(
    "labops.bookings.request",
    "labops.bookings.approve",
    "labops.laboratories.view",
    "labops.assets.view"
  );
  const canRequest = can("labops.bookings.request");
  const canApprove =
    can("labops.bookings.approve") && auth?.membership?.scope_level !== "OWNED_ONLY";

  const [activeAction, setActiveAction] = useState<BookingActionKind | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const detailQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-booking-detail", bookingId)
      : ["idle", "booking-detail"],
    queryFn: () => getBooking(bookingId),
    enabled: Boolean(tenantId && bookingId) && canViewBookings,
  });

  if (Boolean(auth) && !canViewBookings) {
    return (
      <div className="space-y-4">
        <Link
          href="/labops/bookings"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          <span>Back to Bookings</span>
        </Link>
        <Card>
          <CardHeader>
            <CardTitle className="text-[15px]">Booking access restricted</CardTitle>
          </CardHeader>
          <CardContent className="text-[13px] text-[var(--muted-foreground)]">
            Your active role does not grant permission to inspect laboratory or equipment
            reservations in this institution.
          </CardContent>
        </Card>
      </div>
    );
  }

  if (detailQuery.error) {
    const err = detailQuery.error;
    return (
      <div className="space-y-4">
        <Link
          href="/labops/bookings"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          <span>Back to Bookings</span>
        </Link>
        <ErrorState
          title="Unable to load booking"
          message={
            err instanceof LabOpsClientError ? err.message : "Booking unavailable."
          }
          requestId={err instanceof LabOpsClientError ? err.requestId : undefined}
          onRetry={() => void detailQuery.refetch()}
        />
      </div>
    );
  }

  const booking = detailQuery.data;
  const isOwn = booking?.requested_by_membership_id === membershipId;
  const canWorkSession = Boolean(booking && (canApprove || (canRequest && isOwn)));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Link
            href="/labops/bookings"
            className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
          >
            <ArrowLeft className="size-4" aria-hidden="true" />
            <span>Bookings &amp; Reservations</span>
          </Link>
          <div className="mt-2 flex flex-wrap items-center gap-2.5">
            <h1 className="text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
              {booking
                ? booking.resource_type === "ASSET"
                  ? `${booking.asset_code} — ${booking.asset_name}`
                  : `${booking.laboratory_code} — ${booking.laboratory_name}`
                : "Loading booking..."}
            </h1>
            {booking ? <BookingStatusBadge status={booking.status} /> : null}
          </div>
          {booking ? (
            <p className="mt-1 text-[13px] text-[var(--muted-foreground)] tabular-nums">
              {formatLabopsTimestamp(booking.starts_at)} to{" "}
              {formatLabopsTimestamp(booking.ends_at)}
            </p>
          ) : null}
        </div>

        {booking ? (
          <div className="flex flex-wrap items-center gap-2">
            {booking.status === "PENDING" && canApprove ? (
              <>
                <Button type="button" onClick={() => setActiveAction("approve")}>
                  <Check className="size-4" aria-hidden="true" />
                  <span>Approve</span>
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  onClick={() => setActiveAction("reject")}
                >
                  <X className="size-4" aria-hidden="true" />
                  <span>Reject</span>
                </Button>
              </>
            ) : null}
            {booking.status === "APPROVED" && canWorkSession ? (
              <Button
                type="button"
                variant="outline"
                onClick={() => setActiveAction("check-in")}
              >
                <Play className="size-4" aria-hidden="true" />
                <span>Check In</span>
              </Button>
            ) : null}
            {booking.status === "CHECKED_IN" && canWorkSession ? (
              <Button
                type="button"
                variant="outline"
                onClick={() => setActiveAction("complete")}
              >
                <CheckCheck className="size-4" aria-hidden="true" />
                <span>Complete Session</span>
              </Button>
            ) : null}
            {(booking.status === "PENDING" || booking.status === "APPROVED") &&
            canWorkSession ? (
              <Button
                type="button"
                variant="outline"
                onClick={() => setActiveAction("cancel")}
              >
                <span>Cancel Reservation</span>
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

      {booking?.impact_flagged ? (
        booking.impact_reason === "RESEARCH_PROJECT_CANCELLED" ? (
          <div
            role="alert"
            className="flex items-start gap-3 rounded-[var(--radius-md)] border border-[var(--destructive)] bg-[var(--destructive-subtle)] px-4 py-3 text-[13px] text-[var(--foreground)]"
          >
            <AlertTriangle
              className="mt-0.5 size-4 shrink-0 text-[var(--destructive)]"
              aria-hidden="true"
            />
            <div className="space-y-2">
              <div>
                <p className="font-semibold">
                  Project Cancelled Review — Reservation Requires Attention
                </p>
                <p className="mt-0.5 text-[var(--muted-foreground)]">
                  The linked Research Project was cancelled or rejected, while this
                  reservation remains {booking.status} rather than being auto-cancelled.
                  Review project cancellation details or cancel the reservation if no
                  longer needed.
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                {booking.research_project_id ? (
                  <Link
                    href={`/researchops/projects/${booking.research_project_id}`}
                    className="inline-flex min-h-9 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
                  >
                    <span>Inspect Linked Research Project</span>
                  </Link>
                ) : null}
                {booking.asset_id ? (
                  <Link
                    href={`/labops/assets/${booking.asset_id}`}
                    className="inline-flex min-h-9 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
                  >
                    <span>View Equipment Asset</span>
                  </Link>
                ) : booking.laboratory_id ? (
                  <Link
                    href={`/labops/laboratories/${booking.laboratory_id}`}
                    className="inline-flex min-h-9 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
                  >
                    <span>View Laboratory Status</span>
                  </Link>
                ) : null}
              </div>
            </div>
          </div>
        ) : (
          <div
            role="alert"
            className="flex items-start gap-3 rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-4 py-3 text-[13px] text-[var(--foreground)]"
          >
            <AlertTriangle
              className="mt-0.5 size-4 shrink-0 text-[var(--warning)]"
              aria-hidden="true"
            />
            <div className="space-y-2">
              <div>
                <p className="font-semibold">Resource Outage or Status Impact Flagged</p>
                <p className="mt-0.5 text-[var(--muted-foreground)]">
                  Your reservation has NOT been cancelled and remains {booking.status}.
                  The underlying laboratory or equipment entered maintenance, transfer, or
                  availability restriction after submission, and approvals remain paused
                  until restoration.
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                {booking.asset_id ? (
                  <>
                    <Link
                      href={`/labops/assets/${booking.asset_id}`}
                      className="inline-flex min-h-9 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
                    >
                      <span>View Equipment Asset</span>
                    </Link>
                    <Link
                      href={`/labops/maintenance?asset_id=${booking.asset_id}`}
                      className="inline-flex min-h-9 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
                    >
                      <Wrench className="size-3.5" aria-hidden="true" />
                      <span>Inspect Maintenance Status</span>
                    </Link>
                  </>
                ) : booking.laboratory_id ? (
                  <Link
                    href={`/labops/laboratories/${booking.laboratory_id}`}
                    className="inline-flex min-h-9 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
                  >
                    <span>View Laboratory Status</span>
                  </Link>
                ) : null}
              </div>
            </div>
          </div>
        )
      ) : booking &&
        (booking.status === "PENDING" || booking.status === "APPROVED") &&
        booking.timeline.some((evt) => evt.event_type === "IMPACT_CLEARED") ? (
        <div
          role="status"
          className="flex items-start gap-3 rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-4 py-3 text-[13px] text-[var(--foreground)]"
        >
          <CheckCircle2
            className="mt-0.5 size-4 shrink-0 text-[var(--success)]"
            aria-hidden="true"
          />
          <div>
            <p className="font-semibold text-[var(--success)]">
              Equipment Restored — Outage Impact Cleared
            </p>
            <p className="mt-0.5 text-[var(--muted-foreground)]">
              The underlying resource returned to active bookable service with zero
              remaining outage restrictions, and this reservation&apos;s impact flag was
              reconciled automatically.
            </p>
          </div>
        </div>
      ) : null}

      {booking ? (
        <div className="grid gap-6 lg:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle className="text-[15px]">Reservation Details</CardTitle>
            </CardHeader>
            <CardContent className="grid gap-4 text-[13px] sm:grid-cols-2">
              <div>
                <p className="text-[var(--muted-foreground)]">Resource Type</p>
                <p className="mt-0.5 font-medium">{booking.resource_type}</p>
              </div>
              <div>
                <p className="text-[var(--muted-foreground)]">Laboratory</p>
                {booking.laboratory_id || booking.laboratory_code ? (
                  <p className="mt-0.5 font-medium">
                    {booking.laboratory_code} — {booking.laboratory_name}
                  </p>
                ) : (
                  <p className="mt-0.5">—</p>
                )}
              </div>
              {booking.asset_id ? (
                <div>
                  <p className="text-[var(--muted-foreground)]">Equipment Asset</p>
                  <Link
                    href={`/labops/assets/${booking.asset_id}`}
                    className="mt-0.5 inline-block font-medium text-[var(--primary)] hover:underline"
                  >
                    {booking.asset_code} — {booking.asset_name}
                  </Link>
                </div>
              ) : null}
              <div>
                <p className="text-[var(--muted-foreground)]">Requester</p>
                <p className="mt-0.5 font-medium">
                  {booking.requested_by_name || booking.requested_by_email || "Member"}
                </p>
              </div>
              <div>
                <p className="text-[var(--muted-foreground)]">Linked Research Project</p>
                <p className="mt-0.5 font-medium">
                  {booking.research_project_code
                    ? `${booking.research_project_code} — ${booking.research_project_title}`
                    : "None"}
                </p>
              </div>
              <div className="sm:col-span-2">
                <p className="text-[var(--muted-foreground)]">Purpose</p>
                <p className="mt-0.5 text-[var(--foreground)]">{booking.purpose}</p>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-[15px]">
                <ShieldCheck
                  className="size-4 text-[var(--primary)]"
                  aria-hidden="true"
                />
                <span>Immutable Approval History</span>
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 text-[13px]">
              {booking.approvals.length === 0 ? (
                <p className="text-[var(--muted-foreground)]">
                  No approval decisions recorded yet.
                </p>
              ) : (
                booking.approvals.map((appr) => (
                  <div
                    key={appr.id}
                    className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-3.5 py-2.5"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <Badge
                        variant={
                          appr.decision === "APPROVED"
                            ? "success"
                            : appr.decision === "REJECTED"
                              ? "destructive"
                              : "neutral"
                        }
                      >
                        {appr.decision}
                      </Badge>
                      <span className="text-[12px] text-[var(--muted-foreground)] tabular-nums">
                        {formatLabopsTimestamp(appr.decided_at)}
                      </span>
                    </div>
                    <p className="mt-1.5 font-medium">
                      Decided by{" "}
                      {appr.decided_by_name || appr.decided_by_email || "Approver"}
                    </p>
                    {appr.remarks ? (
                      <p className="mt-0.5 text-[12px] text-[var(--muted-foreground)]">
                        {appr.remarks}
                      </p>
                    ) : null}
                  </div>
                ))
              )}
            </CardContent>
          </Card>

          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-[15px]">
                <Clock className="size-4 text-[var(--primary)]" aria-hidden="true" />
                <span>Audit Timeline</span>
              </CardTitle>
            </CardHeader>
            <CardContent>
              <ol className="space-y-3 border-l-2 border-[var(--border)] pl-4 text-[13px]">
                {booking.timeline.map((evt, idx) => (
                  <li key={`${evt.event_type}-${idx}`} className="relative">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold text-[var(--foreground)]">
                        {evt.event_type}
                      </span>
                      <span className="text-[12px] text-[var(--muted-foreground)] tabular-nums">
                        {formatLabopsTimestamp(evt.timestamp)}
                      </span>
                    </div>
                    <p className="text-[12px] text-[var(--muted-foreground)]">
                      {evt.actor_name || evt.actor_email || "System"}
                      {evt.remarks ? ` — ${evt.remarks}` : ""}
                    </p>
                  </li>
                ))}
              </ol>
            </CardContent>
          </Card>
        </div>
      ) : null}

      <BookingActionDialog
        booking={booking ?? null}
        action={activeAction}
        onClose={() => setActiveAction(null)}
        onStaleRefresh={() => {
          void detailQuery.refetch();
        }}
        onSuccess={(updated, kind) => {
          setActiveAction(null);
          setNotice(`Booking updated (${kind}). Current status: ${updated.status}.`);
          if (!tenantId) {
            return;
          }
          void queryClient.invalidateQueries({
            queryKey: tenantQueryKey(tenantId, "labops-booking-detail", bookingId),
          });
          void queryClient.invalidateQueries({
            queryKey: tenantQueryKey(tenantId, "labops-bookings"),
          });
        }}
      />
    </div>
  );
}
