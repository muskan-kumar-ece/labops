"use client";

import { Badge } from "@/components/ui/badge";
import {
  AssetCondition,
  AssetOperationalStatus,
  LaboratoryStatus,
} from "@/lib/types/labops";

const LAB_STATUS_CONFIG: Record<
  LaboratoryStatus,
  { label: string; variant: "success" | "warning" | "neutral" }
> = {
  ACTIVE: { label: "Active", variant: "success" },
  UNDER_MAINTENANCE: { label: "Under Maintenance", variant: "warning" },
  INACTIVE: { label: "Inactive", variant: "neutral" },
};

const ASSET_STATUS_CONFIG: Record<
  AssetOperationalStatus,
  { label: string; variant: "success" | "warning" | "neutral" | "destructive" | "info" }
> = {
  ACTIVE: { label: "Active", variant: "success" },
  UNDER_MAINTENANCE: { label: "Maintenance", variant: "warning" },
  INACTIVE: { label: "Inactive", variant: "neutral" },
  DECOMMISSIONED: { label: "Decommissioned", variant: "info" },
  DISPOSED: { label: "Disposed", variant: "destructive" },
};

const ASSET_CONDITION_CONFIG: Record<
  AssetCondition,
  { label: string; variant: "success" | "info" | "neutral" | "warning" | "destructive" }
> = {
  EXCELLENT: { label: "Excellent", variant: "success" },
  GOOD: { label: "Good", variant: "info" },
  FAIR: { label: "Fair", variant: "neutral" },
  POOR: { label: "Poor", variant: "warning" },
  DAMAGED: { label: "Damaged", variant: "destructive" },
};

export function LaboratoryStatusBadge({ status }: { status: LaboratoryStatus }) {
  const cfg = LAB_STATUS_CONFIG[status] ?? { label: status, variant: "neutral" };
  return <Badge variant={cfg.variant}>{cfg.label}</Badge>;
}

export function AssetStatusBadge({ status }: { status: AssetOperationalStatus }) {
  const cfg = ASSET_STATUS_CONFIG[status] ?? { label: status, variant: "neutral" };
  return <Badge variant={cfg.variant}>{cfg.label}</Badge>;
}

export function AssetConditionBadge({ condition }: { condition: AssetCondition }) {
  const cfg = ASSET_CONDITION_CONFIG[condition] ?? {
    label: condition,
    variant: "neutral",
  };
  return <Badge variant={cfg.variant}>{cfg.label}</Badge>;
}

export function formatPaiseCurrency(paise: number | null | undefined): string {
  if (paise === null || paise === undefined) {
    return "—";
  }
  const rupees = paise / 100;
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
  }).format(rupees);
}

export function formatLabopsTimestamp(iso: string | null | undefined): string {
  if (!iso) {
    return "—";
  }
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(d);
}
