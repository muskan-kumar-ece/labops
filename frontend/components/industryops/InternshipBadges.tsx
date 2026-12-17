"use client";

import { FileCheck2, FileWarning, ShieldAlert } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type {
  InternshipApplicationStatus,
  InternshipOpportunityStatus,
  StudentInternshipStatus,
} from "@/lib/api/industryops";

const OPP_STATUS_META: Record<
  InternshipOpportunityStatus,
  { label: string; variant: "success" | "warning" | "industryops" | "neutral" }
> = {
  OPEN: { label: "Open", variant: "success" },
  FILLED: { label: "Filled", variant: "industryops" },
  CLOSED: { label: "Closed", variant: "warning" },
  CANCELLED: { label: "Cancelled", variant: "neutral" },
};

const APP_STATUS_META: Record<
  InternshipApplicationStatus,
  {
    label: string;
    variant: "outline" | "warning" | "success" | "destructive" | "neutral";
  }
> = {
  APPLIED: { label: "Applied", variant: "outline" },
  SHORTLISTED: { label: "Shortlisted", variant: "warning" },
  SELECTED: { label: "Selected", variant: "success" },
  REJECTED: { label: "Rejected", variant: "destructive" },
  WITHDRAWN: { label: "Withdrawn", variant: "neutral" },
};

const PLACEMENT_STATUS_META: Record<
  StudentInternshipStatus,
  { label: string; variant: "outline" | "industryops" | "success" | "neutral" }
> = {
  OFFERED: { label: "Offered", variant: "outline" },
  IN_PROGRESS: { label: "In Progress", variant: "industryops" },
  COMPLETED: { label: "Completed", variant: "success" },
  DROPPED: { label: "Dropped", variant: "neutral" },
};

export function OpportunityStatusBadge({
  status,
}: {
  status: InternshipOpportunityStatus;
}) {
  const meta = OPP_STATUS_META[status] ?? {
    label: status,
    variant: "neutral" as const,
  };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

export function ApplicationStatusBadge({
  status,
}: {
  status: InternshipApplicationStatus;
}) {
  const meta = APP_STATUS_META[status] ?? {
    label: status,
    variant: "neutral" as const,
  };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

export function StudentInternshipStatusBadge({
  status,
}: {
  status: StudentInternshipStatus;
}) {
  const meta = PLACEMENT_STATUS_META[status] ?? {
    label: status,
    variant: "neutral" as const,
  };
  return <Badge variant={meta.variant}>{meta.label}</Badge>;
}

export function InternshipCertificateBadge({
  hasCertificate,
  uploadStatus,
  filename,
}: {
  hasCertificate: boolean;
  uploadStatus: string | null;
  filename: string | null;
}) {
  if (!hasCertificate) {
    return (
      <span className="inline-flex items-center gap-1 text-[12px] text-[var(--muted-foreground)]">
        <FileWarning className="size-3.5" aria-hidden="true" />
        <span>No PDF</span>
      </span>
    );
  }
  const clean = uploadStatus === "AVAILABLE";
  return (
    <span className="inline-flex items-center gap-1.5 text-[12px]">
      {clean ? (
        <FileCheck2 className="size-3.5 text-[var(--success)]" aria-hidden="true" />
      ) : (
        <ShieldAlert className="size-3.5 text-[var(--warning)]" aria-hidden="true" />
      )}
      <span className="max-w-[140px] truncate text-[var(--foreground)]">
        {filename ?? "certificate.pdf"}
      </span>
    </span>
  );
}

export function formatStipendPaise(stipendPaise: number | null | undefined): string {
  if (stipendPaise === null || stipendPaise === undefined) {
    return "Unpaid / Not specified";
  }
  if (stipendPaise === 0) {
    return "₹0 / mo";
  }
  const rupees = stipendPaise / 100;
  return `₹${rupees.toLocaleString("en-IN", { maximumFractionDigits: 0 })} / mo`;
}
