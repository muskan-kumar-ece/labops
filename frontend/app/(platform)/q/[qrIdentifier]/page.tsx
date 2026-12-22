"use client";

import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  CalendarDays,
  CheckCircle2,
  QrCode,
  ScanLine,
  ShieldAlert,
  Wrench,
} from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useMemo } from "react";

import { AssetConditionBadge, AssetStatusBadge } from "@/components/labops/StatusBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { LabOpsClientError } from "@/lib/api/errors";
import { resolveAssetQr } from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";

function sanitizeQrParam(raw: string | string[] | undefined): string {
  const rawStr = Array.isArray(raw) ? (raw[0] ?? "") : (raw ?? "");
  try {
    const decoded = decodeURIComponent(rawStr).trim();
    if (!decoded || decoded.length > 256) {
      return "";
    }
    for (let i = 0; i < decoded.length; i += 1) {
      const code = decoded.charCodeAt(i);
      if (code < 32 || code === 127) {
        return "";
      }
    }
    return decoded;
  } catch {
    return "";
  }
}

export default function QrIdentifierResolvePage() {
  const params = useParams<{ qrIdentifier: string }>();
  const { auth, can, canAny } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const writeRestricted = Boolean(auth?.subscription?.is_write_restricted);

  const qrIdentifier = useMemo(
    () => sanitizeQrParam(params?.qrIdentifier),
    [params?.qrIdentifier]
  );

  const canViewAssets = can("labops.assets.view");
  const canReportMaintenance = can("labops.maintenance.create") && !writeRestricted;
  const canRequestBooking = can("labops.bookings.request") && !writeRestricted;
  const canViewBookings = canAny(
    "labops.bookings.request",
    "labops.bookings.approve",
    "labops.laboratories.view",
    "labops.assets.view"
  );

  const resolveQuery = useQuery({
    queryKey:
      tenantId && qrIdentifier
        ? tenantQueryKey(tenantId, "labops-qr-resolve-entry", qrIdentifier)
        : ["idle", "labops-qr-resolve-entry"],
    queryFn: () => resolveAssetQr(qrIdentifier),
    enabled: Boolean(tenantId && qrIdentifier && canViewAssets),
    retry: false,
  });

  const resolvedError = resolveQuery.error;
  const isOpaqueAccessOrNotFound =
    !qrIdentifier ||
    (resolvedError instanceof LabOpsClientError &&
      (resolvedError.status === 403 || resolvedError.status === 404));

  const requestId =
    resolvedError instanceof LabOpsClientError ? resolvedError.requestId : undefined;

  if (!auth) {
    return (
      <div className="mx-auto max-w-2xl space-y-4">
        <div
          role="status"
          aria-live="polite"
          className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-6 text-[13px] text-[var(--muted-foreground)]"
        >
          Verifying institutional workspace session...
        </div>
      </div>
    );
  }

  if (Boolean(auth) && !canViewAssets) {
    return (
      <div className="mx-auto max-w-2xl space-y-4">
        <Card>
          <CardHeader>
            <CardTitle as="h1" className="flex items-center gap-2 text-[16px]">
              <ShieldAlert className="size-5 text-[var(--warning)]" aria-hidden="true" />
              <span>Equipment Unavailable or Restricted</span>
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4 text-[13px] text-[var(--muted-foreground)]">
            <p>
              No accessible equipment can be opened from this QR identifier in your active
              institutional role.
            </p>
            <div className="flex flex-wrap gap-2">
              <Link
                href="/dashboard"
                className="inline-flex min-h-11 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-4 text-[13px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
              >
                <ArrowLeft className="size-4" aria-hidden="true" />
                <span>Return to Dashboard</span>
              </Link>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  if (resolveQuery.isLoading) {
    return (
      <div className="mx-auto max-w-2xl space-y-4">
        <div
          role="status"
          aria-live="polite"
          className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-6 shadow-[var(--shadow-sm)]"
        >
          <div className="flex items-center gap-3">
            <QrCode
              className="size-5 animate-pulse text-[var(--primary)]"
              aria-hidden="true"
            />
            <div>
              <h1 className="text-[18px] font-semibold text-[var(--foreground)]">
                Resolving Equipment QR Code
              </h1>
              <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
                Verifying scanned asset within your active institutional workspace...
              </p>
            </div>
          </div>
        </div>
      </div>
    );
  }

  if (isOpaqueAccessOrNotFound) {
    return (
      <div className="mx-auto max-w-2xl space-y-4">
        <Card>
          <CardHeader>
            <CardTitle as="h1" className="flex items-center gap-2 text-[17px]">
              <ShieldAlert className="size-5 text-[var(--warning)]" aria-hidden="true" />
              <span>Equipment QR Not Accessible</span>
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4 text-[13px] text-[var(--muted-foreground)]">
            <p>
              No accessible equipment matches this QR identifier in your active
              institution, or access lies outside your assigned campus/department scope.
            </p>
            {requestId ? (
              <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
                Request ID: {requestId}
              </p>
            ) : null}
            <div className="flex flex-wrap gap-2">
              <Link
                href="/labops/assets/scan"
                className="inline-flex min-h-11 items-center gap-2 rounded-[var(--radius-md)] bg-[var(--primary)] px-4 text-[13px] font-medium text-[var(--primary-foreground)] hover:opacity-95"
              >
                <ScanLine className="size-4" aria-hidden="true" />
                <span>Open QR Scanner</span>
              </Link>
              <Link
                href="/labops/assets"
                className="inline-flex min-h-11 items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-4 text-[13px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
              >
                <span>Equipment Registry</span>
              </Link>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  if (resolvedError) {
    return (
      <div className="mx-auto max-w-2xl space-y-4">
        <ErrorState
          title="Unable to resolve scanned QR code"
          message={
            resolvedError instanceof LabOpsClientError
              ? resolvedError.message
              : "Unexpected error while verifying equipment QR code."
          }
          requestId={requestId}
          onRetry={() => void resolveQuery.refetch()}
        />
        <Link
          href="/labops/assets/scan"
          className="inline-flex min-h-11 items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-4 text-[13px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
        >
          <ScanLine className="size-4" aria-hidden="true" />
          <span>Fallback to Manual Scanner</span>
        </Link>
      </div>
    );
  }

  const asset = resolveQuery.data;
  if (!asset) {
    return null;
  }

  const isRetired =
    asset.operational_status === "DECOMMISSIONED" ||
    asset.operational_status === "DISPOSED";

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Badge variant="labops">Scanned Equipment Workbench</Badge>
          <h1 className="mt-2 text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
            {asset.asset_code} — {asset.name}
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            <Link
              href={`/labops/laboratories/${asset.laboratory_id}`}
              className="font-medium text-[var(--primary)] hover:underline"
            >
              {asset.laboratory_code} — {asset.laboratory_name}
            </Link>{" "}
            · {asset.category_name}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <AssetStatusBadge status={asset.operational_status} />
          <AssetConditionBadge condition={asset.condition} />
          {asset.effective_is_bookable ? (
            <Badge variant="success" className="gap-1">
              <CheckCircle2 className="size-3.5" aria-hidden="true" />
              <span>Bookable</span>
            </Badge>
          ) : (
            <Badge variant="warning" className="gap-1">
              <AlertTriangle className="size-3.5" aria-hidden="true" />
              <span>Unavailable for Booking</span>
            </Badge>
          )}
        </div>
      </div>

      {asset.operational_status === "UNDER_MAINTENANCE" ? (
        <div
          role="alert"
          className="flex items-start gap-3 rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-4 py-3 text-[13px] text-[var(--foreground)]"
        >
          <AlertTriangle
            className="mt-0.5 size-4 shrink-0 text-[var(--warning)]"
            aria-hidden="true"
          />
          <div>
            <p className="font-semibold">Equipment Currently Under Maintenance</p>
            <p className="mt-0.5 text-[var(--muted-foreground)]">
              New reservation approvals are blocked until repair verification restores the
              unit to Active service.
            </p>
          </div>
        </div>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle className="text-[15px]">Quick Operational Actions</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-3 sm:grid-cols-2">
          <Link
            href={`/labops/assets/${asset.id}`}
            className="inline-flex min-h-11 items-center justify-between gap-2 rounded-[var(--radius-md)] bg-[var(--primary)] px-4 text-[13px] font-medium text-[var(--primary-foreground)] hover:opacity-95"
          >
            <span>Open Asset Workbench</span>
            <ArrowRight className="size-4" aria-hidden="true" />
          </Link>

          {!isRetired && canReportMaintenance ? (
            <Link
              href={`/labops/maintenance?asset_id=${asset.id}&new=1`}
              className="inline-flex min-h-11 items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-4 text-[13px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
            >
              <span className="inline-flex items-center gap-2">
                <Wrench className="size-4 text-[var(--primary)]" aria-hidden="true" />
                <span>Report Maintenance / Fault</span>
              </span>
              <ArrowRight className="size-4" aria-hidden="true" />
            </Link>
          ) : null}

          {!isRetired && asset.effective_is_bookable && canRequestBooking ? (
            <Link
              href={`/labops/bookings?new=1&resource_type=ASSET&asset_id=${asset.id}`}
              className="inline-flex min-h-11 items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-4 text-[13px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
            >
              <span className="inline-flex items-center gap-2">
                <CalendarDays
                  className="size-4 text-[var(--primary)]"
                  aria-hidden="true"
                />
                <span>Book Equipment</span>
              </span>
              <ArrowRight className="size-4" aria-hidden="true" />
            </Link>
          ) : null}

          {canViewBookings ? (
            <Link
              href={`/labops/bookings?resource_type=ASSET&asset_id=${asset.id}`}
              className="inline-flex min-h-11 items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-4 text-[13px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
            >
              <span className="inline-flex items-center gap-2">
                <CalendarDays className="size-4" aria-hidden="true" />
                <span>Inspect Equipment Bookings</span>
              </span>
              <ArrowRight className="size-4" aria-hidden="true" />
            </Link>
          ) : null}

          <Link
            href="/labops/assets/scan"
            className="inline-flex min-h-11 items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-4 text-[13px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
          >
            <span className="inline-flex items-center gap-2">
              <ScanLine className="size-4" aria-hidden="true" />
              <span>Scan Another Equipment QR</span>
            </span>
            <ArrowRight className="size-4" aria-hidden="true" />
          </Link>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-[15px]">Equipment Identity &amp; Custody</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4 text-[13px] sm:grid-cols-2">
          <div>
            <p className="text-[var(--muted-foreground)]">QR Identifier</p>
            <p className="mt-0.5 font-mono text-[12px] text-[var(--foreground)]">
              {asset.qr_identifier}
            </p>
          </div>
          <div>
            <p className="text-[var(--muted-foreground)]">Booking Policy</p>
            <p className="mt-0.5 font-medium text-[var(--foreground)]">
              {asset.booking_mode === "FOLLOW_LAB_LOCK"
                ? "Follow Parent Lab Lock"
                : "Exclusive Independent"}
            </p>
          </div>
          <div>
            <p className="text-[var(--muted-foreground)]">Model &amp; Serial</p>
            <p className="mt-0.5 font-medium text-[var(--foreground)]">
              {[asset.manufacturer, asset.model_number, asset.serial_number]
                .filter(Boolean)
                .join(" · ") || "—"}
            </p>
          </div>
          <div>
            <p className="text-[var(--muted-foreground)]">Active Custodian</p>
            <p className="mt-0.5 font-medium text-[var(--foreground)]">
              {asset.active_assignment ? "Assigned custodian linked" : "Unassigned"}
            </p>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
