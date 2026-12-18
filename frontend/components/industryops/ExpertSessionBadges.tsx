"use client";

import { Ban, CalendarClock, CheckCircle2, Users } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { ExpertSessionStatus } from "@/lib/api/industryops";

const SESSION_STATUS_META: Record<
  ExpertSessionStatus,
  { label: string; variant: "info" | "success" | "neutral" }
> = {
  SCHEDULED: { label: "Scheduled", variant: "info" },
  COMPLETED: { label: "Completed", variant: "success" },
  CANCELLED: { label: "Cancelled", variant: "neutral" },
};

export function ExpertSessionStatusBadge({ status }: { status: ExpertSessionStatus }) {
  const meta = SESSION_STATUS_META[status] ?? {
    label: status,
    variant: "neutral" as const,
  };
  return (
    <Badge variant={meta.variant}>
      {status === "COMPLETED" ? (
        <CheckCircle2 className="size-3" aria-hidden="true" />
      ) : status === "CANCELLED" ? (
        <Ban className="size-3" aria-hidden="true" />
      ) : (
        <CalendarClock className="size-3" aria-hidden="true" />
      )}
      <span>{meta.label}</span>
    </Badge>
  );
}

export function SessionAttendeeCountCell({ count }: { count: number }) {
  return (
    <span className="inline-flex items-center gap-1.5 font-mono text-[12px] tabular-nums text-[var(--foreground)]">
      <Users className="size-3.5 text-[var(--muted-foreground)]" aria-hidden="true" />
      <span>{count}</span>
    </span>
  );
}
