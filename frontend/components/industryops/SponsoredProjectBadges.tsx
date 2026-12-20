"use client";

import { FileCheck2, FileWarning, ShieldAlert } from "lucide-react";

import { SPONSORED_PROJECT_STATUS_LABELS } from "@/components/industryops/M66Helpers";
import { Badge } from "@/components/ui/badge";
import type {
  SponsoredProjectSowSummary,
  SponsoredProjectStatus,
} from "@/lib/api/industryops";

type BadgeVariant =
  "outline" | "success" | "warning" | "destructive" | "industryops" | "neutral" | "info";

const SPONSORED_PROJECT_STATUS_VARIANTS: Record<SponsoredProjectStatus, BadgeVariant> = {
  PROPOSED: "info",
  ACTIVE: "success",
  COMPLETED: "industryops",
  CANCELLED: "destructive",
};

export function SponsoredProjectStatusBadge({
  status,
}: {
  status: SponsoredProjectStatus;
}) {
  return (
    <Badge variant={SPONSORED_PROJECT_STATUS_VARIANTS[status] ?? "neutral"}>
      {SPONSORED_PROJECT_STATUS_LABELS[status] ?? status}
    </Badge>
  );
}

export function SponsoredProjectSowStatusBadge({
  sowDocument,
}: {
  sowDocument: SponsoredProjectSowSummary | null;
}) {
  if (!sowDocument) {
    return (
      <span className="inline-flex items-center gap-1.5 text-[12px] text-[var(--muted-foreground)]">
        <FileWarning className="size-3.5 shrink-0" aria-hidden="true" />
        <span>No SOW attached</span>
      </span>
    );
  }

  const blocked =
    sowDocument.upload_status === "QUARANTINED" || sowDocument.scan_status === "INFECTED";
  if (blocked) {
    return (
      <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-[var(--destructive)]">
        <ShieldAlert className="size-3.5 shrink-0" aria-hidden="true" />
        <span>Quarantined / Blocked</span>
      </span>
    );
  }

  if (sowDocument.upload_status !== "AVAILABLE") {
    return (
      <span className="inline-flex items-center gap-1.5 text-[12px] text-[var(--warning)]">
        <FileWarning className="size-3.5 shrink-0" aria-hidden="true" />
        <span>Pending Verification ({sowDocument.scan_status})</span>
      </span>
    );
  }

  return (
    <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-[var(--success)]">
      <FileCheck2 className="size-3.5 shrink-0" aria-hidden="true" />
      <span className="max-w-[180px] truncate">{sowDocument.original_filename}</span>
    </span>
  );
}
