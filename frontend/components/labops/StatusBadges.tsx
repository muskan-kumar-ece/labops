"use client";

import { Badge } from "@/components/ui/badge";
import {
  AssetCondition,
  AssetOperationalStatus,
  BookingStatus,
  CalibrationDueStatus,
  CalibrationResult,
  ImportJobStatus,
  LaboratoryStatus,
  MaintenancePriority,
  MaintenanceTicketStatus,
  StockAdjustmentStatus,
  StockTransactionType,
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

export function MaintenanceTicketStatusBadge({
  status,
}: {
  status: MaintenanceTicketStatus;
}) {
  const map: Record<
    MaintenanceTicketStatus,
    { label: string; variant: React.ComponentProps<typeof Badge>["variant"] }
  > = {
    OPEN: { label: "Open", variant: "info" },
    IN_REVIEW: { label: "In Review", variant: "warning" },
    ASSIGNED: { label: "Assigned", variant: "labops" },
    IN_PROGRESS: { label: "In Progress", variant: "info" },
    WAITING_PARTS: { label: "Waiting Parts", variant: "warning" },
    RESOLVED: { label: "Resolved", variant: "success" },
    CLOSED: { label: "Closed", variant: "neutral" },
    CANCELLED: { label: "Cancelled", variant: "destructive" },
  };
  const cfg = map[status] ?? { label: status, variant: "neutral" as const };
  return <Badge variant={cfg.variant}>{cfg.label}</Badge>;
}

export function MaintenancePriorityBadge({
  priority,
}: {
  priority: MaintenancePriority;
}) {
  const map: Record<
    MaintenancePriority,
    { label: string; variant: React.ComponentProps<typeof Badge>["variant"] }
  > = {
    CRITICAL: { label: "Critical", variant: "destructive" },
    HIGH: { label: "High", variant: "warning" },
    MEDIUM: { label: "Medium", variant: "info" },
    LOW: { label: "Low", variant: "neutral" },
  };
  const cfg = map[priority] ?? { label: priority, variant: "neutral" as const };
  return <Badge variant={cfg.variant}>{cfg.label}</Badge>;
}

export function CalibrationResultBadge({ result }: { result: CalibrationResult }) {
  const map: Record<
    CalibrationResult,
    { label: string; variant: React.ComponentProps<typeof Badge>["variant"] }
  > = {
    PASS: { label: "Pass", variant: "success" },
    CONDITIONAL: { label: "Conditional", variant: "warning" },
    FAIL: { label: "Fail", variant: "destructive" },
    SCHEDULED: { label: "Scheduled", variant: "info" },
  };
  const cfg = map[result] ?? { label: result, variant: "neutral" as const };
  return <Badge variant={cfg.variant}>{cfg.label}</Badge>;
}

export function CalibrationDueBadge({
  dueStatus,
  daysUntilDue,
}: {
  dueStatus: CalibrationDueStatus;
  daysUntilDue?: number | null;
}) {
  if (dueStatus === "OVERDUE") {
    const overdueDays = typeof daysUntilDue === "number" ? Math.abs(daysUntilDue) : null;
    return (
      <Badge variant="destructive">
        {overdueDays !== null ? `Overdue (${overdueDays}d)` : "Overdue"}
      </Badge>
    );
  }
  if (dueStatus === "DUE_7D") {
    return (
      <Badge variant="warning">
        {daysUntilDue === 0
          ? "Due Today"
          : typeof daysUntilDue === "number"
            ? `Due in ${daysUntilDue}d`
            : "Due Soon"}
      </Badge>
    );
  }
  if (dueStatus === "DUE_30D") {
    return (
      <Badge variant="info">
        {typeof daysUntilDue === "number" ? `Due in ${daysUntilDue}d` : "Due <= 30d"}
      </Badge>
    );
  }
  if (dueStatus === "COMPLIANT") {
    return <Badge variant="success">Compliant</Badge>;
  }
  return <Badge variant="neutral">No Due Date</Badge>;
}

export function LowStockBadge({ isLowStock }: { isLowStock: boolean }) {
  return isLowStock ? (
    <Badge variant="destructive">Low Stock</Badge>
  ) : (
    <Badge variant="success">Healthy</Badge>
  );
}

export function StockTransactionTypeBadge({ type }: { type: StockTransactionType }) {
  const map: Record<
    StockTransactionType,
    { label: string; variant: React.ComponentProps<typeof Badge>["variant"] }
  > = {
    OPENING: { label: "Opening", variant: "info" },
    RECEIPT: { label: "Receipt", variant: "success" },
    ISSUE: { label: "Issue", variant: "warning" },
    RETURN: { label: "Return", variant: "labops" },
    ADJUSTMENT_IN: { label: "Adj (+)", variant: "success" },
    ADJUSTMENT_OUT: { label: "Adj (-)", variant: "destructive" },
    TRANSFER_IN: { label: "Transfer In", variant: "info" },
    TRANSFER_OUT: { label: "Transfer Out", variant: "neutral" },
  };
  const cfg = map[type] ?? { label: type, variant: "neutral" as const };
  return <Badge variant={cfg.variant}>{cfg.label}</Badge>;
}

export function StockAdjustmentStatusBadge({
  status,
}: {
  status: StockAdjustmentStatus;
}) {
  const map: Record<
    StockAdjustmentStatus,
    { label: string; variant: React.ComponentProps<typeof Badge>["variant"] }
  > = {
    PENDING: { label: "Pending Approval", variant: "warning" },
    APPROVED: { label: "Approved", variant: "success" },
    REJECTED: { label: "Rejected", variant: "destructive" },
  };
  const cfg = map[status] ?? { label: status, variant: "neutral" as const };
  return <Badge variant={cfg.variant}>{cfg.label}</Badge>;
}

export function BookingStatusBadge({ status }: { status: BookingStatus }) {
  const map: Record<
    BookingStatus,
    { label: string; variant: React.ComponentProps<typeof Badge>["variant"] }
  > = {
    PENDING: { label: "Pending Approval", variant: "warning" },
    APPROVED: { label: "Approved", variant: "success" },
    CHECKED_IN: { label: "Checked In", variant: "info" },
    COMPLETED: { label: "Completed", variant: "labops" },
    REJECTED: { label: "Rejected", variant: "destructive" },
    CANCELLED: { label: "Cancelled", variant: "neutral" },
  };
  const cfg = map[status] ?? { label: status, variant: "neutral" as const };
  return <Badge variant={cfg.variant}>{cfg.label}</Badge>;
}

export function ImportJobStatusBadge({ status }: { status: ImportJobStatus }) {
  const map: Record<
    ImportJobStatus,
    { label: string; variant: React.ComponentProps<typeof Badge>["variant"] }
  > = {
    VALIDATING: { label: "Validating", variant: "info" },
    PREVIEW_READY: { label: "Preview Ready", variant: "warning" },
    IMPORTING: { label: "Importing", variant: "info" },
    COMPLETED: { label: "Completed", variant: "success" },
    FAILED: { label: "Failed", variant: "destructive" },
  };
  const cfg = map[status] ?? { label: status, variant: "neutral" as const };
  return <Badge variant={cfg.variant}>{cfg.label}</Badge>;
}
