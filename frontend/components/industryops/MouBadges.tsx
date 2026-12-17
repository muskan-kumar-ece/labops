"use client";

import { Clock, FileCheck2, FileWarning } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { MouRenewalStatus, MouStatus } from "@/lib/api/industryops";

const MOU_STATUS_META: Record<
  MouStatus,
  {
    label: string;
    variant:
      "outline" | "success" | "warning" | "destructive" | "industryops" | "neutral";
  }
> = {
  DRAFT: { label: "Draft", variant: "outline" },
  ACTIVE: { label: "Active", variant: "success" },
  EXPIRING_SOON: { label: "Expiring Soon", variant: "warning" },
  EXPIRED: { label: "Expired", variant: "destructive" },
  RENEWED: { label: "Renewed", variant: "industryops" },
  TERMINATED: { label: "Terminated", variant: "neutral" },
};

const MOU_RENEWAL_STATUS_META: Record<
  MouRenewalStatus,
  { label: string; variant: "outline" | "warning" | "success" | "neutral" }
> = {
  NOT_STARTED: { label: "Renewal Not Started", variant: "outline" },
  IN_RENEWAL: { label: "In Renewal", variant: "warning" },
  RENEWED: { label: "Renewed", variant: "success" },
  DECLINED: { label: "Renewal Declined", variant: "neutral" },
};

export function MouStatusBadge({ status }: { status: MouStatus }) {
  const meta = MOU_STATUS_META[status] ?? {
    label: status,
    variant: "neutral" as const,
  };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

export function MouRenewalStatusBadge({
  renewalStatus,
}: {
  renewalStatus: MouRenewalStatus;
}) {
  const meta = MOU_RENEWAL_STATUS_META[renewalStatus] ?? {
    label: renewalStatus,
    variant: "neutral" as const,
  };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

export function MouDaysRemainingBadge({
  daysRemaining,
  status,
  endDate,
}: {
  daysRemaining: number | null;
  status: MouStatus;
  endDate: string | null;
}) {
  if (!endDate || daysRemaining === null) {
    return (
      <span className="inline-flex items-center gap-1 text-[12px] text-[var(--muted-foreground)]">
        <Clock className="size-3.5" aria-hidden="true" />
        <span>Open-ended</span>
      </span>
    );
  }
  if (status === "RENEWED" || status === "TERMINATED") {
    return (
      <span className="text-[12px] text-[var(--muted-foreground)]">
        Ended {formatIsoDateShort(endDate)}
      </span>
    );
  }
  if (daysRemaining < 0) {
    return <Badge variant="destructive">Overdue by {Math.abs(daysRemaining)}d</Badge>;
  }
  if (daysRemaining === 0) {
    return <Badge variant="warning">Expires today</Badge>;
  }
  if (daysRemaining <= 60) {
    return (
      <Badge variant={daysRemaining <= 7 ? "destructive" : "warning"}>
        {daysRemaining}d left
      </Badge>
    );
  }
  return (
    <span className="font-mono text-[12px] tabular-nums text-[var(--muted-foreground)]">
      {daysRemaining}d left
    </span>
  );
}

export function MouSignedPdfIndicator({
  signedDocumentId,
  filename,
}: {
  signedDocumentId: string | null;
  filename?: string | null;
}) {
  if (signedDocumentId) {
    return (
      <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-[var(--success)]">
        <FileCheck2 className="size-3.5 shrink-0" aria-hidden="true" />
        <span className="max-w-[180px] truncate">
          {filename || "Signed PDF attached"}
        </span>
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 text-[12px] text-[var(--warning)]">
      <FileWarning className="size-3.5 shrink-0" aria-hidden="true" />
      <span>Signed PDF missing</span>
    </span>
  );
}

export function formatIsoDateShort(isoDate?: string | null): string {
  if (!isoDate) {
    return "—";
  }
  const parsed = new Date(`${isoDate}T00:00:00`);
  if (Number.isNaN(parsed.getTime())) {
    return isoDate;
  }
  return parsed.toLocaleDateString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
  });
}

export function formatOrgScopeLabel(
  campusName?: string | null,
  departmentName?: string | null
): string {
  if (campusName && departmentName) {
    return `${campusName} / ${departmentName}`;
  }
  if (campusName) {
    return campusName;
  }
  if (departmentName) {
    return departmentName;
  }
  return "Institution-wide";
}
