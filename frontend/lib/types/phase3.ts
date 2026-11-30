/** Typed client domain models & formatters for Phase-3 commercial & shared services. */

export type SubscriptionStatus =
  | "PENDING_ACTIVATION"
  | "PILOT"
  | "ACTIVE"
  | "GRACE_PERIOD"
  | "EXPIRED_RESTRICTED"
  | "CANCELLED";

export type RenewalStatus = "UPCOMING" | "INVOICE_ISSUED" | "RENEWED" | "NOT_RENEWING";

export type InvoiceStatus = "DRAFT" | "ISSUED" | "PAID" | "VOID";

export type PaymentProofMethod =
  "BANK_TRANSFER_NEFT" | "BANK_TRANSFER_RTGS" | "BANK_TRANSFER_IMPS" | "CHEQUE" | "DD";

export type PaymentMethod = PaymentProofMethod | "MANUAL_ADJUSTMENT" | "RAZORPAY";

export type PaymentVerificationStatus = "PENDING_VERIFICATION" | "VERIFIED" | "REJECTED";

export type NotificationCategory =
  | "SYSTEM_BILLING"
  | "SECURITY"
  | "ORGANIZATION"
  | "MAINTENANCE"
  | "CALIBRATION"
  | "INVENTORY"
  | "BOOKINGS"
  | "RESEARCH_PROJECTS"
  | "RESEARCH_MILESTONES"
  | "INDUSTRY_MOUS";

export const ENTITLEMENT_KEYS = [
  "max_campuses",
  "max_laboratories",
  "max_assets",
  "max_staff_users",
  "max_student_profiles",
  "max_research_projects",
  "max_student_projects",
  "max_innovation_projects",
  "max_companies",
  "max_storage_bytes",
] as const;

export type EntitlementKey = (typeof ENTITLEMENT_KEYS)[number];

export type NotificationChannel = "IN_APP" | "EMAIL" | "BOTH";

export type ExportType =
  | "ORG_STRUCTURE_CSV"
  | "USERS_CSV"
  | "AUDIT_LOGS_CSV"
  | "BILLING_SUMMARY_PDF"
  | "FULL_TENANT_ARCHIVE";

export type ExportFormat = "CSV" | "PDF" | "ZIP_JSON";

export type ExportJobStatus =
  "QUEUED" | "PROCESSING" | "COMPLETED" | "FAILED" | "EXPIRED";

export type SupportTicketStatus =
  "OPEN" | "IN_PROGRESS" | "WAITING_TENANT" | "RESOLVED" | "CLOSED";
export type SupportTicketPriority = "LOW" | "NORMAL" | "HIGH" | "URGENT";

export interface SubscriptionPlanRecord {
  id: string;
  code: string;
  name: string;
  billing_interval: "ANNUAL";
  base_price_paise: number;
  is_custom_pricing: boolean;
  default_grace_period_days: number | null;
  default_limits: Record<string, number>;
  includes_all_modules: boolean;
  is_active: boolean;
  sort_order: number;
  created_at: string;
  updated_at: string;
}

export interface SubscriptionRecord {
  id: string;
  tenant_id: string;
  plan_id: string;
  plan_code: string;
  plan_name: string;
  includes_all_modules: boolean;
  base_price_paise: number;
  status: SubscriptionStatus;
  starts_at: string;
  expires_at: string;
  grace_period_days: number | null;
  renewal_status: RenewalStatus;
  custom_annual_price_paise: number | null;
  activated_by_user_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface SubscriptionEntitlementUsage {
  id: string;
  entitlement_key: string;
  limit_value: number;
  is_unlimited: boolean;
  current_usage: number;
  remaining: number | null;
}

export interface TenantSubscriptionOverview {
  subscription: SubscriptionRecord;
  entitlements: SubscriptionEntitlementUsage[];
  is_write_restricted: boolean;
  all_modules_enabled: boolean;
}

export interface PaymentTransactionRecord {
  id: string;
  tenant_id: string;
  invoice_id: string;
  payment_method: PaymentMethod;
  amount_paise: number;
  reference_number: string;
  paid_on: string;
  verification_status: PaymentVerificationStatus;
  verified_by_user_id: string | null;
  verified_at: string | null;
  proof_file_id: string | null;
  notes: string;
  created_at: string;
}

export interface BillingInvoiceRecord {
  id: string;
  tenant_id: string;
  subscription_id: string;
  invoice_number: string;
  sac_code: string;
  institution_gstin: string;
  tax_inclusive: boolean;
  gst_rate_bps: number;
  subtotal_paise: number;
  cgst_paise: number;
  sgst_paise: number;
  igst_paise: number;
  total_paise: number;
  issued_at: string;
  due_date: string;
  status: InvoiceStatus;
  pdf_file_id: string | null;
  created_at: string;
  payments: PaymentTransactionRecord[];
}

export interface FileRecordItem {
  id: string;
  tenant_id: string;
  module: string;
  original_filename: string;
  s3_key: string;
  mime_type: string;
  size_bytes: number;
  sha256_checksum: string;
  upload_status: "PENDING_UPLOAD" | "AVAILABLE" | "QUARANTINED" | "DELETED";
  scan_status: "PENDING" | "CLEAN" | "INFECTED" | "SKIPPED";
  uploaded_by_membership_id: string | null;
  created_at: string;
}

export interface UploadUrlResponse {
  file_record_id: string;
  upload_url: string;
  headers: Record<string, string>;
  expires_in: number;
  s3_key: string;
}

export interface DownloadUrlResponse {
  file_record_id: string;
  original_filename: string;
  mime_type: string;
  size_bytes: number;
  download_url: string;
  expires_in: number;
}

export interface NotificationRecord {
  id: string;
  tenant_id: string;
  recipient_membership_id: string;
  event_type: string;
  channel: NotificationChannel;
  title: string;
  body: string;
  action_url: string;
  is_read: boolean;
  read_at: string | null;
  delivery_status: "PENDING" | "SENT" | "FAILED" | "SKIPPED";
  created_at: string;
}

export interface NotificationListResponse {
  count?: number;
  next?: string | null;
  previous?: string | null;
  unread_count: number;
  results: NotificationRecord[];
}

export interface NotificationPreferenceRow {
  event_category: NotificationCategory;
  label?: string;
  in_app_enabled: boolean;
  email_enabled: boolean;
  is_mutable?: boolean;
}

export interface DataExportRecord {
  id: string;
  tenant_id: string;
  export_type: ExportType;
  export_format: ExportFormat;
  filters_applied: Record<string, unknown>;
  requested_by_membership_id: string | null;
  file_record_id: string | null;
  status: ExportJobStatus;
  expires_at: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface DataExportDownloadResponse {
  export_id: string;
  file_record_id: string;
  original_filename: string;
  download_url: string;
  expires_in: number;
}

export interface SupportTicketRecord {
  id: string;
  tenant_id: string;
  submitted_by_membership_id: string | null;
  subject: string;
  description: string;
  priority: SupportTicketPriority;
  status: SupportTicketStatus;
  assigned_platform_user_id: string | null;
  created_at: string;
  updated_at: string;
}

const inrFormatter = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  minimumFractionDigits: 2,
});

/** Format integer paise into canonical tabular INR currency text. */
export function formatPaiseToInr(paise: number): string {
  return inrFormatter.format((paise || 0) / 100);
}

/** Format human-readable entitlement keys without hardcoding external copy. */
export function formatEntitlementLabel(key: string): string {
  return key
    .replace(/^max_/, "Max ")
    .split("_")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

/** Format byte-based storage entitlements cleanly into MiB/GiB alongside integer counts. */
export function formatEntitlementQuantity(key: string, value: number): string {
  if (key === "max_storage_bytes") {
    const gib = value / (1024 * 1024 * 1024);
    if (gib >= 1) {
      return `${gib.toFixed(2)} GiB`;
    }
    const mib = value / (1024 * 1024);
    return `${mib.toFixed(1)} MiB`;
  }
  return String(value);
}

/** Generate client-side Idempotency-Key UUID headers for financial mutations. */
export function createIdempotencyKey(prefix = "req"): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  const rand = Math.random().toString(36).slice(2, 12);
  return `${prefix}-${Date.now()}-${rand}`;
}
