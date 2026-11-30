"use client";

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Lock } from "lucide-react";
import Link from "next/link";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { apiFetch } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/context";
import { TenantSubscriptionOverview } from "@/lib/types/phase3";

function computeGraceDaysRemaining(
  expiresAtIso: string | null | undefined,
  graceDays: number | null | undefined,
  graceEndsAtIso?: string | null
): number | null {
  if (graceEndsAtIso) {
    const endMs = Date.parse(graceEndsAtIso);
    if (!Number.isNaN(endMs)) {
      return Math.max(0, Math.ceil((endMs - Date.now()) / (24 * 60 * 60 * 1000)));
    }
  }
  if (!expiresAtIso || graceDays == null) {
    return null;
  }
  const expiresMs = Date.parse(expiresAtIso);
  if (Number.isNaN(expiresMs)) {
    return null;
  }
  const graceEndMs = expiresMs + graceDays * 24 * 60 * 60 * 1000;
  return Math.max(0, Math.ceil((graceEndMs - Date.now()) / (24 * 60 * 60 * 1000)));
}

export function SubscriptionBanner() {
  const { auth, canAny } = useAuth();
  const tenant = auth?.active_tenant;
  const tenantId = tenant?.id ?? "";
  const canViewBilling = canAny(
    "billing.subscription.view",
    "billing.subscription.manage"
  );

  const subQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "billing", "subscription")
      : ["idle", "billing", "subscription"],
    queryFn: () => apiFetch<TenantSubscriptionOverview>("/billing/subscription/"),
    enabled: Boolean(
      tenantId && canViewBilling && (!auth?.requires_mfa || auth?.mfa_verified)
    ),
  });

  const subSummary = subQuery.data?.subscription ?? auth?.subscription ?? null;
  const isWriteRestricted = Boolean(
    subQuery.data?.is_write_restricted || auth?.subscription?.is_write_restricted
  );
  const effectiveStatus = subSummary?.status ?? tenant?.status;
  if (
    !effectiveStatus ||
    ((effectiveStatus === "ACTIVE" || effectiveStatus === "PILOT") && !isWriteRestricted)
  ) {
    return null;
  }

  const daysLeft = subSummary
    ? computeGraceDaysRemaining(
        subSummary.expires_at,
        subSummary.grace_period_days,
        "grace_ends_at" in subSummary ? subSummary.grace_ends_at : null
      )
    : null;

  const isExpired =
    effectiveStatus === "EXPIRED_RESTRICTED" ||
    (isWriteRestricted && (effectiveStatus === "ACTIVE" || effectiveStatus === "PILOT"));
  const isGrace = effectiveStatus === "GRACE_PERIOD";
  const isCancelled = effectiveStatus === "CANCELLED";
  const isSuspendedOrTerminated =
    effectiveStatus === "SUSPENDED" || effectiveStatus === "TERMINATED";
  const isCritical = isExpired || isCancelled || isSuspendedOrTerminated;

  const heading = isExpired
    ? "Subscription Expired — Read-Only & Export Access Only"
    : isGrace
      ? `Subscription In Renewal Grace Period${daysLeft !== null ? ` (${daysLeft} day${daysLeft === 1 ? "" : "s"} remaining)` : ""}`
      : isCancelled
        ? "Subscription Cancelled — Read-Only & Export Access Only"
        : isSuspendedOrTerminated
          ? `Workspace ${effectiveStatus === "TERMINATED" ? "Terminated" : "Suspended"}`
          : "Subscription Pending Activation";

  const detail = isExpired
    ? "Operational writes are paused to preserve existing data. Historical reads, billing payment submission, and full tenant data exports remain active."
    : isGrace
      ? "New operational writes are paused until annual settlement proof is verified. Billing and institutional exports remain open."
      : isCancelled
        ? "Your annual institutional subscription is cancelled. Historical records remain readable and full tenant data exports remain open."
        : isSuspendedOrTerminated
          ? "Workspace access has been restricted by the LabOps Platform Control Plane. Contact Platform Support for account resolution."
          : "Your institutional tenant is awaiting initial annual settlement verification before operational writes unlock.";

  return (
    <div
      role={isCritical ? "alert" : "status"}
      className={
        isCritical
          ? "mb-6 flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-[var(--destructive)] bg-[var(--destructive-subtle)] p-4 text-[13px]"
          : "mb-6 flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-[var(--warning)] bg-[var(--warning-subtle)] p-4 text-[13px]"
      }
    >
      <div className="flex items-start gap-2.5">
        {isCritical ? (
          <Lock
            className="mt-0.5 size-4 shrink-0 text-[var(--destructive)]"
            aria-hidden="true"
          />
        ) : (
          <AlertTriangle
            className="mt-0.5 size-4 shrink-0 text-[var(--warning)]"
            aria-hidden="true"
          />
        )}
        <div>
          <p className="font-semibold text-[var(--foreground)]">{heading}</p>
          <p className="mt-0.5 text-[var(--muted-foreground)]">{detail}</p>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {canAny("billing.subscription.view", "billing.subscription.manage") ? (
          <Link
            href="/billing"
            className="inline-flex h-8 items-center rounded-[var(--radius-md)] bg-[var(--primary)] px-3 text-[12px] font-medium text-[var(--primary-foreground)] hover:opacity-95"
          >
            Go to Billing
          </Link>
        ) : null}
        {canAny("organization.exports.manage") ? (
          <Link
            href="/organization/exports"
            className="inline-flex h-8 items-center rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--card)] px-3 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
          >
            Export Tenant Data
          </Link>
        ) : null}
      </div>
    </div>
  );
}
