"use client";

import {
  AlertTriangle,
  Building2,
  CalendarClock,
  Mail,
  Phone,
  Users,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type {
  CompanyQuotaSummary,
  CompanyStatus,
  InteractionType,
} from "@/lib/api/industryops";

const COMPANY_STATUS_META: Record<
  CompanyStatus,
  { label: string; variant: "success" | "warning" | "neutral" }
> = {
  ACTIVE: { label: "Active", variant: "success" },
  PROSPECT: { label: "Prospect", variant: "warning" },
  INACTIVE: { label: "Inactive", variant: "neutral" },
};

const INTERACTION_TYPE_META: Record<
  InteractionType,
  { label: string; variant: "industryops" | "outline" | "neutral" }
> = {
  MEETING: { label: "Meeting", variant: "industryops" },
  CAMPUS_VISIT: { label: "Campus Visit", variant: "industryops" },
  CALL: { label: "Call", variant: "outline" },
  EMAIL: { label: "Email", variant: "outline" },
  FOLLOW_UP: { label: "Follow Up", variant: "neutral" },
};

export function CompanyStatusBadge({ status }: { status: CompanyStatus }) {
  const meta = COMPANY_STATUS_META[status] ?? {
    label: status,
    variant: "neutral" as const,
  };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

export function InteractionTypeBadge({ type }: { type: InteractionType }) {
  const meta = INTERACTION_TYPE_META[type] ?? {
    label: type,
    variant: "neutral" as const,
  };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

export function InteractionTypeIcon({ type }: { type: InteractionType }) {
  switch (type) {
    case "CALL":
      return <Phone className="size-4 text-[var(--primary)]" aria-hidden="true" />;
    case "EMAIL":
      return <Mail className="size-4 text-[var(--primary)]" aria-hidden="true" />;
    case "CAMPUS_VISIT":
      return (
        <Building2
          className="size-4 text-[var(--module-industryops)]"
          aria-hidden="true"
        />
      );
    case "MEETING":
      return (
        <Users className="size-4 text-[var(--module-industryops)]" aria-hidden="true" />
      );
    case "FOLLOW_UP":
    default:
      return (
        <CalendarClock
          className="size-4 text-[var(--muted-foreground)]"
          aria-hidden="true"
        />
      );
  }
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) {
    return "0 B";
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatDateTimeShort(isoString?: string | null): string {
  if (!isoString) {
    return "—";
  }
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) {
    return isoString;
  }
  return date.toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatSafeHttpUrl(raw?: string | null): string | null {
  if (!raw) {
    return null;
  }
  const trimmed = raw.trim();
  if (!trimmed) {
    return null;
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return parsed.toString();
    }
    return null;
  } catch {
    return null;
  }
}

export function QuotaUsageStrip({
  quota,
  isLoading = false,
}: {
  quota?: CompanyQuotaSummary;
  isLoading?: boolean;
}) {
  if (isLoading) {
    return (
      <div className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] px-4 py-3 text-[13px] text-[var(--muted-foreground)]">
        Checking partner capacity entitlement...
      </div>
    );
  }
  if (!quota) {
    return null;
  }

  const limitDisplay = quota.is_unlimited
    ? "Unlimited"
    : quota.is_configured && quota.limit_value !== null
      ? String(quota.limit_value)
      : "Not Configured";

  const pct =
    !quota.is_unlimited &&
    quota.is_configured &&
    quota.limit_value !== null &&
    quota.limit_value > 0
      ? Math.min(100, Math.round((quota.current_usage / quota.limit_value) * 100))
      : 0;

  const atLimit =
    !quota.is_configured ||
    (!quota.is_unlimited && quota.remaining !== null && quota.remaining <= 0);
  const nearLimit = !atLimit && !quota.is_unlimited && pct >= 85;

  return (
    <section
      aria-label="Partner company capacity quota"
      className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] px-4 py-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-0.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[12px] font-semibold uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
              Company Portfolio Quota
            </span>
            <span className="font-mono text-[13px] font-semibold tabular-nums text-[var(--foreground)]">
              {quota.current_usage} / {limitDisplay}
            </span>
            {atLimit ? (
              <Badge variant="warning">
                {quota.is_configured ? "Capacity Reached" : "Quota Unconfigured"}
              </Badge>
            ) : nearLimit ? (
              <Badge variant="warning">{pct}% Used</Badge>
            ) : (
              <Badge variant="success">
                {quota.is_unlimited
                  ? "Unlimited Capacity"
                  : `${quota.remaining ?? 0} slot${quota.remaining === 1 ? "" : "s"} remaining`}
              </Badge>
            )}
          </div>
          <p className="text-[12px] text-[var(--muted-foreground)]">
            Both <span className="font-medium text-[var(--foreground)]">Prospect</span>{" "}
            and <span className="font-medium text-[var(--foreground)]">Active</span>{" "}
            partners consume <code>max_companies</code> slots. Deactivating a partner to{" "}
            <span className="font-medium text-[var(--foreground)]">Inactive</span> frees
            capacity while preserving history.
          </p>
        </div>

        {!quota.is_unlimited &&
        quota.is_configured &&
        quota.limit_value !== null &&
        quota.limit_value > 0 ? (
          <div className="w-full max-w-[200px]">
            <div className="h-2 w-full overflow-hidden rounded-full bg-[var(--muted)]">
              <div
                className={
                  atLimit
                    ? "h-full rounded-full bg-[var(--destructive)] transition-all"
                    : nearLimit
                      ? "h-full rounded-full bg-[var(--warning)] transition-all"
                      : "h-full rounded-full bg-[var(--primary)] transition-all"
                }
                style={{ width: `${pct}%` }}
              />
            </div>
          </div>
        ) : null}
      </div>

      {atLimit ? (
        <p className="mt-2 flex items-center gap-1.5 text-[12px] text-[var(--warning)]">
          <AlertTriangle className="size-3.5 shrink-0" aria-hidden="true" />
          <span>
            {quota.is_configured
              ? "Creating or reactivating a Prospect/Active company requires freeing a slot or expanding capacity add-ons."
              : "Entitlement 'max_companies' is missing on the institutional subscription; fail-closed quota prevents new billable companies."}
          </span>
        </p>
      ) : null}
    </section>
  );
}
