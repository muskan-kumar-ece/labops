"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CalendarDays,
  Check,
  CheckCheck,
  CheckCircle2,
  Eye,
  Play,
  Plus,
  Search,
  X,
} from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import {
  BookingActionDialog,
  BookingActionKind,
} from "@/components/labops/BookingActionDialog";
import {
  BookingPrefillIssues,
  BookingRequestDialog,
} from "@/components/labops/BookingRequestDialog";
import {
  BookingStatusBadge,
  formatLabopsTimestamp,
} from "@/components/labops/StatusBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { StatCard } from "@/components/shared/StatCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import { listBookings } from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import { BookingRecord, BookingResourceType, BookingStatus } from "@/lib/types/labops";
import { parseUuidQueryParam } from "@/lib/utils";

function BookingsWorkspaceContent() {
  const { auth, can, canAny } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const membershipId = auth?.membership?.id ?? "";
  const queryClient = useQueryClient();
  const searchParams = useSearchParams();

  const canViewBookings = canAny(
    "labops.bookings.request",
    "labops.bookings.approve",
    "labops.laboratories.view",
    "labops.assets.view"
  );
  const canRequest = can("labops.bookings.request");
  const canViewLaboratories = can("labops.laboratories.view");
  const defaultResourceTypeFallback: BookingResourceType = canViewLaboratories
    ? "LABORATORY"
    : "ASSET";
  const canApprove =
    can("labops.bookings.approve") && auth?.membership?.scope_level !== "OWNED_ONLY";

  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [search, setSearch] = useState("");
  const [resourceTypeFilter, setResourceTypeFilter] = useState<"" | BookingResourceType>(
    ""
  );
  const [statusFilter, setStatusFilter] = useState<"" | BookingStatus>("");
  const [impactOnly, setImpactOnly] = useState(false);

  const qNew = searchParams.get("new") === "1";
  const qType = searchParams.get("resource_type");
  const parsedLabParam = parseUuidQueryParam(searchParams.get("laboratory_id"));
  const parsedAssetParam = parseUuidQueryParam(searchParams.get("asset_id"));
  const parsedProjectParam = parseUuidQueryParam(searchParams.get("research_project_id"));
  const initialPrefillType: BookingResourceType =
    qType === "ASSET" || qType === "LABORATORY"
      ? qType
      : parsedAssetParam.value
        ? "ASSET"
        : defaultResourceTypeFallback;
  const initialPrefillLabId = parsedLabParam.value;
  const initialPrefillAssetId = parsedAssetParam.value;
  const initialPrefillProjectId = parsedProjectParam.value;

  const [requestOpen, setRequestOpen] = useState(() => qNew && canRequest);
  const [prefillType, setPrefillType] = useState<BookingResourceType>(initialPrefillType);
  const [prefillLabId, setPrefillLabId] = useState(initialPrefillLabId);
  const [prefillAssetId, setPrefillAssetId] = useState(initialPrefillAssetId);
  const [prefillProjectId, setPrefillProjectId] = useState(initialPrefillProjectId);
  const [prefillIssues, setPrefillIssues] = useState<BookingPrefillIssues>(() => ({
    invalidResearchProjectId: parsedProjectParam.isInvalid,
    invalidLaboratoryId: parsedLabParam.isInvalid,
    invalidAssetId: parsedAssetParam.isInvalid,
  }));

  const [activeBooking, setActiveBooking] = useState<BookingRecord | null>(null);
  const [activeAction, setActiveAction] = useState<BookingActionKind | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const bookingsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "labops-bookings",
          page,
          pageSize,
          search,
          resourceTypeFilter,
          statusFilter,
          impactOnly
        )
      : ["idle", "labops-bookings"],
    queryFn: () =>
      listBookings({
        page,
        page_size: pageSize,
        resource_type: resourceTypeFilter || undefined,
        status: statusFilter || undefined,
        impact_flagged: impactOnly ? true : undefined,
        search: search.trim() || undefined,
      }),
    enabled: Boolean(tenantId) && canViewBookings,
  });

  const rows = bookingsQuery.data?.results ?? [];
  const totalCount = bookingsQuery.data?.count ?? 0;
  const pendingCount = rows.filter((r) => r.status === "PENDING").length;
  const activeSessionCount = rows.filter(
    (r) => r.status === "APPROVED" || r.status === "CHECKED_IN"
  ).length;
  const impactedCount = rows.filter((r) => r.impact_flagged).length;

  const queryError =
    bookingsQuery.error instanceof LabOpsClientError
      ? {
          message: bookingsQuery.error.message,
          requestId: bookingsQuery.error.requestId,
        }
      : bookingsQuery.error
        ? { message: "Unable to load booking schedule." }
        : null;

  function openAction(row: BookingRecord, kind: BookingActionKind) {
    setActiveBooking(row);
    setActiveAction(kind);
  }

  function refreshBookings(msg: string) {
    setNotice(msg);
    if (!tenantId) {
      return;
    }
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-bookings"),
    });
  }

  const columns: DataTableColumn<BookingRecord>[] = [
    {
      id: "target",
      header: "Target Resource",
      cell: (row) => (
        <div>
          <Link
            href={`/labops/bookings/${row.id}`}
            className="font-medium text-[var(--foreground)] hover:underline"
          >
            {row.resource_type === "ASSET"
              ? `${row.asset_code} — ${row.asset_name}`
              : `${row.laboratory_code} — ${row.laboratory_name}`}
          </Link>
          <p className="text-[12px] text-[var(--muted-foreground)]">
            {row.resource_type === "ASSET"
              ? `Equipment · Lab ${row.laboratory_code}`
              : "Laboratory Space"}
            {row.research_project_code ? ` · Project ${row.research_project_code}` : ""}
          </p>
        </div>
      ),
    },
    {
      id: "window",
      header: "Schedule Window",
      cell: (row) => (
        <div className="text-[12px] tabular-nums">
          <p className="font-medium text-[var(--foreground)]">
            {formatLabopsTimestamp(row.starts_at)}
          </p>
          <p className="text-[var(--muted-foreground)]">
            to {formatLabopsTimestamp(row.ends_at)}
          </p>
        </div>
      ),
    },
    {
      id: "requester",
      header: "Requester",
      cell: (row) => (
        <div className="text-[12px]">
          <p className="font-medium text-[var(--foreground)]">
            {row.requested_by_name || "Member"}
          </p>
          <p className="max-w-[220px] truncate text-[var(--muted-foreground)]">
            {row.purpose}
          </p>
        </div>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => {
        const hasClearedHistory =
          !row.impact_flagged &&
          (row.status === "PENDING" || row.status === "APPROVED") &&
          (row.timeline ?? []).some((evt) => evt.event_type === "IMPACT_CLEARED");
        const isProjectCancelled =
          row.impact_flagged && row.impact_reason === "RESEARCH_PROJECT_CANCELLED";
        return (
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <BookingStatusBadge status={row.status} />
              {row.impact_flagged ? (
                isProjectCancelled ? (
                  <Badge variant="destructive" className="gap-1">
                    <AlertTriangle className="size-3" aria-hidden="true" />
                    <span>Project Cancelled Review</span>
                  </Badge>
                ) : (
                  <Badge variant="warning" className="gap-1">
                    <AlertTriangle className="size-3" aria-hidden="true" />
                    <span>Outage Impact</span>
                  </Badge>
                )
              ) : null}
              {hasClearedHistory ? (
                <Badge variant="success" className="gap-1">
                  <CheckCircle2 className="size-3" aria-hidden="true" />
                  <span>Restored</span>
                </Badge>
              ) : null}
            </div>
            {row.impact_flagged ? (
              <p className="text-[11px] text-[var(--muted-foreground)]">
                Active (not cancelled) ·{" "}
                {isProjectCancelled && row.research_project_id ? (
                  <Link
                    href={`/researchops/projects/${row.research_project_id}`}
                    className="font-medium text-[var(--primary)] hover:underline"
                  >
                    Inspect project cancellation
                  </Link>
                ) : (
                  <Link
                    href={
                      row.asset_id
                        ? `/labops/maintenance?asset_id=${row.asset_id}`
                        : `/labops/laboratories/${row.laboratory_id}`
                    }
                    className="font-medium text-[var(--primary)] hover:underline"
                  >
                    {row.asset_id ? "Inspect maintenance" : "View laboratory"}
                  </Link>
                )}
              </p>
            ) : hasClearedHistory ? (
              <p className="text-[11px] text-[var(--success)]">
                Outage cleared after restoration
              </p>
            ) : null}
          </div>
        );
      },
    },
    {
      id: "actions",
      header: "Actions",
      cell: (row) => {
        const isOwn = row.requested_by_membership_id === membershipId;
        const canWorkSession = canApprove || (canRequest && isOwn);
        return (
          <div className="flex flex-wrap items-center gap-1.5">
            {row.status === "PENDING" && canApprove ? (
              <>
                <Button
                  type="button"
                  size="sm"
                  onClick={() => openAction(row, "approve")}
                >
                  <Check className="size-3.5" aria-hidden="true" />
                  <span>Approve</span>
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => openAction(row, "reject")}
                >
                  <X className="size-3.5" aria-hidden="true" />
                  <span>Reject</span>
                </Button>
              </>
            ) : null}
            {row.status === "APPROVED" && canWorkSession ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => openAction(row, "check-in")}
              >
                <Play className="size-3.5" aria-hidden="true" />
                <span>Check In</span>
              </Button>
            ) : null}
            {row.status === "CHECKED_IN" && canWorkSession ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => openAction(row, "complete")}
              >
                <CheckCheck className="size-3.5" aria-hidden="true" />
                <span>Complete</span>
              </Button>
            ) : null}
            {(row.status === "PENDING" || row.status === "APPROVED") && canWorkSession ? (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => openAction(row, "cancel")}
              >
                <span>Cancel</span>
              </Button>
            ) : null}
            <Link
              href={`/labops/bookings/${row.id}`}
              className="inline-flex h-9 items-center gap-1 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-2.5 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
            >
              <Eye className="size-3.5" aria-hidden="true" />
              <span>Details</span>
            </Link>
          </div>
        );
      },
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Badge variant="labops">Lab &amp; Equipment Scheduling</Badge>
          <h1 className="mt-2 text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
            Bookings &amp; Reservations
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Schedule laboratory bays and equipment units with conflict exclusion, parent
            lab lock visibility, and approval history.
          </p>
        </div>
        {canRequest ? (
          <Button
            type="button"
            className="min-h-11"
            onClick={() => {
              setPrefillType(defaultResourceTypeFallback);
              setPrefillLabId("");
              setPrefillAssetId("");
              setPrefillProjectId("");
              setPrefillIssues({
                invalidResearchProjectId: false,
                invalidLaboratoryId: false,
                invalidAssetId: false,
              });
              setRequestOpen(true);
            }}
          >
            <Plus className="size-4" aria-hidden="true" />
            <span>Request Booking</span>
          </Button>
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

      {Boolean(auth) && !canViewBookings ? (
        <div
          role="alert"
          className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-6 text-[13px] text-[var(--muted-foreground)]"
        >
          <p className="font-semibold text-[var(--foreground)]">
            Booking workspace access restricted
          </p>
          <p className="mt-1">
            Your active institutional role does not grant permission to view or request
            laboratory and equipment bookings.
          </p>
        </div>
      ) : (
        <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard
              label="Total Bookings"
              value={totalCount}
              helperText="Filtered by your scope & criteria"
              isLoading={bookingsQuery.isLoading}
            />
            <StatCard
              label="Pending Approval"
              value={pendingCount}
              helperText="Awaiting lab coordinator approval"
              isLoading={bookingsQuery.isLoading}
            />
            <StatCard
              label="Approved & Active"
              value={activeSessionCount}
              helperText="Blocking overlap window slots"
              isLoading={bookingsQuery.isLoading}
            />
            <StatCard
              label="Outage Impacted"
              value={impactedCount}
              helperText="Flagged after lab/asset changes"
              isLoading={bookingsQuery.isLoading}
            />
          </div>

          <div className="grid gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-4 sm:grid-cols-5">
            <div className="relative sm:col-span-2">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                aria-label="Search bookings"
                placeholder="Search lab, asset, or purpose..."
                className="pl-9"
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setPage(1);
                }}
              />
            </div>
            <Select
              aria-label="Filter by resource type"
              value={resourceTypeFilter}
              onChange={(e) => {
                setResourceTypeFilter(e.target.value as "" | BookingResourceType);
                setPage(1);
              }}
            >
              <option value="">All Resource Types</option>
              <option value="LABORATORY">Laboratory</option>
              <option value="ASSET">Equipment Asset</option>
            </Select>
            <Select
              aria-label="Filter by booking status"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value as "" | BookingStatus);
                setPage(1);
              }}
            >
              <option value="">All Statuses</option>
              <option value="PENDING">Pending Approval</option>
              <option value="APPROVED">Approved</option>
              <option value="CHECKED_IN">Checked In</option>
              <option value="COMPLETED">Completed</option>
              <option value="REJECTED">Rejected</option>
              <option value="CANCELLED">Cancelled</option>
            </Select>
            <label className="flex min-h-10 cursor-pointer items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border)] px-3 text-[13px] font-medium text-[var(--foreground)]">
              <input
                type="checkbox"
                checked={impactOnly}
                onChange={(e) => {
                  setImpactOnly(e.target.checked);
                  setPage(1);
                }}
              />
              <span>Impact Flagged Only</span>
            </label>
          </div>

          {impactedCount > 0 ? (
            <div
              role="region"
              aria-label="Operational outage impact summary"
              className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-4 py-3 text-[13px] text-[var(--foreground)]"
            >
              <div className="flex items-start gap-2.5">
                <AlertTriangle
                  className="mt-0.5 size-4 shrink-0 text-[var(--warning)]"
                  aria-hidden="true"
                />
                <div>
                  <p className="font-semibold">
                    {impactedCount} reservation{impactedCount === 1 ? "" : "s"} flagged
                    for equipment or laboratory outage
                  </p>
                  <p className="mt-0.5 text-[12px] text-[var(--muted-foreground)]">
                    Impacted reservations remain active (not cancelled). New approvals
                    stay paused until the equipment or parent laboratory returns to Active
                    status.
                  </p>
                </div>
              </div>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => {
                  setImpactOnly((prev) => !prev);
                  setPage(1);
                }}
              >
                {impactOnly ? "Show All Bookings" : "Filter Impacted Only"}
              </Button>
            </div>
          ) : null}

          <DataTable
            columns={columns}
            rows={rows}
            getRowKey={(r) => r.id}
            isLoading={bookingsQuery.isLoading}
            error={queryError}
            onRetry={() => void bookingsQuery.refetch()}
            emptyTitle="No bookings matched"
            emptyDescription="Request a new reservation or adjust active schedule filters."
            emptyIcon={<CalendarDays className="size-6" aria-hidden="true" />}
            pagination={{
              page,
              pageSize,
              totalCount,
              onPageChange: setPage,
              onPageSizeChange: (nextSize) => {
                setPageSize(nextSize);
                setPage(1);
              },
            }}
          />
        </>
      )}

      {requestOpen ? (
        <BookingRequestDialog
          open={requestOpen}
          onClose={() => setRequestOpen(false)}
          defaultResourceType={prefillType}
          defaultLaboratoryId={prefillLabId}
          defaultAssetId={prefillAssetId}
          defaultResearchProjectId={prefillProjectId}
          prefillIssues={prefillIssues}
          onSuccess={(created) => {
            setRequestOpen(false);
            refreshBookings(
              created.existing_conflict_count > 0
                ? `Submitted booking request (${created.existing_conflict_count} existing overlap(s) noted).`
                : "Submitted booking request for approval."
            );
          }}
        />
      ) : null}

      <BookingActionDialog
        booking={activeBooking}
        action={activeAction}
        onClose={() => {
          setActiveBooking(null);
          setActiveAction(null);
        }}
        onStaleRefresh={() => {
          void bookingsQuery.refetch();
        }}
        onSuccess={(updated, kind) => {
          setActiveBooking(null);
          setActiveAction(null);
          refreshBookings(`Booking ${updated.id.slice(0, 8)} updated (${kind}).`);
        }}
      />
    </div>
  );
}

export default function BookingsPage() {
  return (
    <Suspense
      fallback={
        <div className="p-6 text-[13px] text-[var(--muted-foreground)]">
          Loading booking workspace...
        </div>
      }
    >
      <BookingsWorkspaceContent />
    </Suspense>
  );
}
