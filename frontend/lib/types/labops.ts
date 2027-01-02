/** Domain types for LabOps M4.3 Laboratory & Asset Operations. */

import { ScopeLevel } from "@/lib/auth/types";

export type LaboratoryStatus = "ACTIVE" | "UNDER_MAINTENANCE" | "INACTIVE";

export type AssetCondition = "EXCELLENT" | "GOOD" | "FAIR" | "POOR" | "DAMAGED";

export type AssetOperationalStatus =
  "ACTIVE" | "UNDER_MAINTENANCE" | "INACTIVE" | "DECOMMISSIONED" | "DISPOSED";

export type AssetBookingMode = "FOLLOW_LAB_LOCK" | "EXCLUSIVE_INDEPENDENT";

export type AssetDocumentType =
  "MANUAL" | "INVOICE" | "WARRANTY" | "DATASHEET" | "PHOTO" | "OTHER";

export interface LaboratoryTypeRecord {
  id: string;
  code: string;
  name: string;
  description: string;
  is_active: boolean;
}

export interface AssetCategoryRecord {
  id: string;
  parent_id: string | null;
  code: string;
  name: string;
  requires_calibration: boolean;
  is_active: boolean;
}

export interface LaboratoryRecord {
  id: string;
  campus_id: string;
  department_id: string;
  laboratory_type_id: string;
  laboratory_type_name: string;
  campus_name: string;
  department_name: string;
  code: string;
  name: string;
  room_number: string;
  capacity: number;
  incharge_membership_id: string | null;
  is_bookable: boolean;
  lock_contained_assets: boolean;
  status: LaboratoryStatus;
  active_asset_count: number;
  created_at: string;
  updated_at: string;
}

export interface AssetAssignmentRecord {
  id: string;
  asset_id: string;
  assignee_membership_id: string;
  assigned_by_membership_id: string | null;
  assigned_at: string;
  unassigned_at: string | null;
  notes: string;
  asset_updated_at?: string;
}

export interface AssetRecord {
  id: string;
  campus_id: string;
  department_id: string;
  laboratory_id: string;
  laboratory_code: string;
  laboratory_name: string;
  category_id: string;
  category_name: string;
  supplier_id: string | null;
  supplier_name: string;
  asset_code: string;
  name: string;
  manufacturer: string;
  model_number: string;
  serial_number: string;
  purchase_date: string | null;
  purchase_cost_paise: number | null;
  warranty_expiry: string | null;
  condition: AssetCondition;
  operational_status: AssetOperationalStatus;
  qr_identifier: string;
  qr_url?: string;
  qr_svg: string;
  is_bookable: boolean;
  booking_mode: AssetBookingMode;
  effective_is_bookable: boolean;
  specifications: string;
  created_by_membership_id: string | null;
  active_assignment: AssetAssignmentRecord | null;
  created_at: string;
  updated_at: string;
}

export interface AssetStatusHistoryRecord {
  id: string;
  asset_id: string;
  from_status: AssetOperationalStatus | null;
  to_status: AssetOperationalStatus;
  from_condition: AssetCondition | null;
  to_condition: AssetCondition | null;
  changed_by_membership_id: string | null;
  reason: string;
  changed_at: string;
}

export interface AssetTransferRecord {
  id: string;
  asset_id: string;
  from_laboratory_id: string;
  to_laboratory_id: string;
  transferred_by_membership_id: string;
  reason: string;
  transferred_at: string;
}

export interface AssetHistoryResponse {
  status_history: AssetStatusHistoryRecord[];
  transfers: AssetTransferRecord[];
  assignments: AssetAssignmentRecord[];
}

export interface AssetDocumentRecord {
  id: string;
  asset_id: string;
  file_record_id: string;
  document_type: AssetDocumentType;
  title: string;
  created_at: string;
  original_filename: string;
  mime_type: string;
  size_bytes: number;
  upload_status: string;
  scan_status: string;
}

export interface SupplierSummaryRecord {
  id: string;
  name: string;
  gstin: string | null;
  contact_name: string;
  email: string;
  phone: string;
  is_active: boolean;
}

export interface AssetMutationResponse {
  asset: AssetRecord;
  history_entry_id: string | null;
  impacted_bookings_count: number;
  impacted_booking_ids: string[];
}

export interface LaboratoryMutationResponse {
  laboratory: LaboratoryRecord;
  impacted_bookings_count: number;
  impacted_booking_ids: string[];
}

export interface AssetTransferResponse {
  asset: AssetRecord;
  transfer: AssetTransferRecord;
  closed_assignment_id: string | null;
  impacted_bookings_count: number;
  impacted_booking_ids: string[];
}

export interface AssetQrRegenerateResponse {
  asset: AssetRecord;
  qr_identifier: string;
  qr_url?: string;
  qr_svg: string;
}

export interface AssetDocumentDownloadResponse {
  document_id: string;
  file_record_id: string;
  original_filename: string;
  mime_type: string;
  size_bytes: number;
  download_url: string;
  expires_in: number;
}

// ---------------------------------------------------------------------------
// M4.4 Corrective Maintenance & Calibration Tracking Types
// ---------------------------------------------------------------------------

export type MaintenancePriority = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";

export type MaintenanceTicketStatus =
  | "OPEN"
  | "IN_REVIEW"
  | "ASSIGNED"
  | "IN_PROGRESS"
  | "WAITING_PARTS"
  | "RESOLVED"
  | "CLOSED"
  | "CANCELLED";

export type CalibrationResult = "PASS" | "FAIL" | "CONDITIONAL" | "SCHEDULED";

export type CalibrationDueStatus =
  "NO_DUE_DATE" | "OVERDUE" | "DUE_7D" | "DUE_30D" | "COMPLIANT";

export interface MaintenanceTicketRecord {
  id: string;
  tenant_id: string;
  asset_id: string;
  laboratory_id: string;
  ticket_number: string;
  title: string;
  description: string;
  priority: MaintenancePriority;
  status: MaintenanceTicketStatus;
  reported_by_membership_id: string;
  reported_at: string;
  resolved_at: string | null;
  closed_at: string | null;
  created_at: string;
  updated_at: string;
  asset_code: string;
  asset_name: string;
  asset_operational_status: string;
  laboratory_code: string;
  laboratory_name: string;
  campus_id: string | null;
  department_id: string | null;
  reported_by_name: string;
  reported_by_email: string;
  current_technician_membership_id: string | null;
  current_technician_name: string;
  current_technician_email: string;
  records_count: number;
  total_repair_cost_paise: number;
  total_downtime_minutes: number;
  attachments_count: number;
}

export interface MaintenanceAssignmentRecord {
  id: string;
  ticket_id: string;
  technician_membership_id: string;
  technician_name: string;
  technician_email: string;
  assigned_by_membership_id: string;
  assigned_by_name: string;
  is_current: boolean;
  assigned_at: string;
  notes: string;
}

export interface MaintenanceWorklogRecord {
  id: string;
  ticket_id: string;
  performed_by_membership_id: string;
  performed_by_name: string;
  performed_by_email: string;
  work_summary: string;
  parts_replaced: string;
  repair_cost_paise: number;
  external_vendor_name: string;
  downtime_minutes: number;
  performed_at: string;
}

export interface MaintenanceAttachmentRecord {
  id: string;
  ticket_id: string;
  maintenance_record_id: string | null;
  file_record_id: string;
  caption: string;
  created_at: string;
  uploaded_by_membership_id: string | null;
  original_filename: string;
  mime_type: string;
  size_bytes: number;
  upload_status: string;
  scan_status: string;
}

export interface MaintenanceTicketDetailResponse {
  ticket: MaintenanceTicketRecord;
  asset: AssetRecord;
  laboratory: LaboratoryRecord;
  assignments: MaintenanceAssignmentRecord[];
  records: MaintenanceWorklogRecord[];
  attachments: MaintenanceAttachmentRecord[];
}

export interface MaintenanceMutationResponse {
  ticket: MaintenanceTicketRecord;
  asset: AssetRecord;
  assignment: MaintenanceAssignmentRecord | null;
  impacted_bookings_count: number;
  impacted_booking_ids: string[];
}

export interface MaintenanceTechnicianOption {
  membership_id: string;
  user_id: string;
  full_name: string;
  email: string;
  scope_level: string;
  primary_campus_id: string | null;
  primary_department_id: string | null;
}

export interface MaintenanceAttachmentDownloadResponse {
  attachment_id: string;
  file_record_id: string;
  original_filename: string;
  mime_type: string;
  size_bytes: number;
  download_url: string;
  expires_in: number;
}

export interface MaintenanceListFilters {
  page?: number;
  page_size?: number;
  campus_id?: string;
  department_id?: string;
  laboratory_id?: string;
  asset_id?: string;
  technician_membership_id?: string;
  status?: string;
  priority?: string;
  search?: string;
}

export interface CalibrationProviderRecord {
  id: string;
  tenant_id: string;
  name: string;
  accreditation_reference: string;
  contact_name: string;
  contact_email: string;
  contact_phone: string;
  is_active: boolean;
  created_at: string;
}

export interface CalibrationRecordItem {
  id: string;
  tenant_id: string;
  asset_id: string;
  provider_id: string | null;
  certificate_number: string;
  certificate_file_id: string | null;
  calibrated_at: string;
  next_due_date: string | null;
  result: CalibrationResult;
  cost_paise: number;
  is_latest: boolean;
  recorded_by_membership_id: string;
  notes: string;
  created_at: string;
  asset_code: string;
  asset_name: string;
  laboratory_id: string | null;
  laboratory_name: string;
  provider_name: string;
  recorded_by_name: string;
  certificate_filename: string;
  certificate_mime_type: string;
  due_status: CalibrationDueStatus;
  days_until_due: number | null;
}

export interface CalibrationAlertsResponse {
  as_of_date: string;
  window_days: number;
  overdue_count: number;
  due_soon_count: number;
  failed_count: number;
  total_alerts: number;
  results: CalibrationRecordItem[];
}

export interface CalibrationCertificateDownloadResponse {
  calibration_id: string;
  file_record_id: string;
  original_filename: string;
  mime_type: string;
  size_bytes: number;
  download_url: string;
  expires_in: number;
}

export interface CalibrationListFilters {
  page?: number;
  page_size?: number;
  asset_id?: string;
  provider_id?: string;
  laboratory_id?: string;
  result?: CalibrationResult | "";
  is_latest?: boolean;
  search?: string;
}

export interface CalibrationProviderFilters {
  page?: number;
  page_size?: number;
  is_active?: boolean;
  search?: string;
}

// ---------------------------------------------------------------------------
// M4.5 Atomic Inventory Ledger, Adjustments, Suppliers & Purchases Types
// ---------------------------------------------------------------------------

export type StockTransactionType =
  | "OPENING"
  | "RECEIPT"
  | "ISSUE"
  | "RETURN"
  | "ADJUSTMENT_IN"
  | "ADJUSTMENT_OUT"
  | "TRANSFER_IN"
  | "TRANSFER_OUT";

export type P0PublicMovementType = "OPENING" | "RECEIPT" | "ISSUE" | "RETURN";

export type StockAdjustmentStatus = "PENDING" | "APPROVED" | "REJECTED";

export interface InventoryCategoryRecord {
  id: string;
  tenant_id: string;
  code: string;
  name: string;
  is_active: boolean;
}

export interface InventoryLocationRecord {
  id: string;
  tenant_id: string;
  campus_id: string;
  department_id: string | null;
  laboratory_id: string | null;
  code: string;
  name: string;
  is_active: boolean;
  campus_name: string;
  department_name: string;
  laboratory_code: string;
  laboratory_name: string;
}

export interface ConsumableLocationBalance {
  id: string;
  location_id: string;
  location_code: string;
  location_name: string;
  is_active_location: boolean;
  current_quantity: string;
  updated_at: string;
}

export interface ConsumableRecord {
  id: string;
  tenant_id: string;
  category_id: string;
  sku: string;
  name: string;
  unit_of_measure: string;
  minimum_threshold: string;
  description: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
  category_code: string;
  category_name: string;
  current_quantity: string;
  scoped_quantity: string;
  is_low_stock: boolean;
  location_balances: ConsumableLocationBalance[];
}

export interface InventoryBalanceRecord {
  id: string;
  tenant_id: string;
  consumable_id: string;
  location_id: string;
  current_quantity: string;
  updated_at: string;
  consumable_sku: string;
  consumable_name: string;
  unit_of_measure: string;
  minimum_threshold: string;
  location_code: string;
  location_name: string;
  campus_id: string | null;
  department_id: string | null;
  is_active_location: boolean;
}

export interface LinkableResearchProjectRecord {
  id: string;
  project_code: string;
  title: string;
  project_type: string;
  status: string;
  campus_id: string;
  department_id: string;
}

export interface StockTransactionRecord {
  id: string;
  tenant_id: string;
  consumable_id: string;
  location_id: string;
  transaction_type: StockTransactionType;
  delta_quantity: string;
  balance_after: string;
  research_project_id: string | null;
  purchase_record_id: string | null;
  performed_by_membership_id: string;
  reference_note: string;
  created_at: string;
  consumable_sku: string;
  consumable_name: string;
  unit_of_measure: string;
  location_code: string;
  location_name: string;
  performed_by_name: string;
  research_project_code: string;
  research_project_title: string;
  purchase_invoice_reference: string;
}

export interface StockAdjustmentRecord {
  id: string;
  tenant_id: string;
  consumable_id: string;
  location_id: string;
  adjustment_quantity: string;
  reason_code: string;
  justification: string;
  status: StockAdjustmentStatus;
  requested_by_membership_id: string;
  approved_by_membership_id: string | null;
  stock_transaction_id: string | null;
  created_at: string;
  decided_at: string | null;
  consumable_sku: string;
  consumable_name: string;
  unit_of_measure: string;
  location_code: string;
  location_name: string;
  requested_by_name: string;
  approved_by_name: string;
}

export interface SupplierRecord extends SupplierSummaryRecord {
  address: string;
  created_at: string;
}

export type PurchaseReceiptStatus =
  "ASSET" | "UNRECEIVED" | "PARTIALLY_RECEIVED" | "RECEIVED";

export interface PurchaseLinkedReceiptSummary {
  id: string;
  location_id: string;
  location_code: string;
  location_name: string;
  delta_quantity: string;
  created_at: string;
}

export interface PurchaseRecordItem {
  id: string;
  tenant_id: string;
  supplier_id: string;
  consumable_id: string | null;
  asset_id: string | null;
  invoice_reference: string;
  purchase_date: string;
  quantity: string;
  total_cost_paise: number;
  invoice_file_id: string | null;
  recorded_by_membership_id: string;
  created_at: string;
  supplier_name: string;
  consumable_sku: string;
  consumable_name: string;
  consumable_uom: string;
  asset_code: string;
  asset_name: string;
  item_kind: "CONSUMABLE" | "ASSET";
  invoice_filename: string;
  invoice_mime_type: string;
  recorded_by_name: string;
  received_quantity: string;
  remaining_quantity: string;
  receipt_status: PurchaseReceiptStatus;
  linked_receipt_count: number;
  linked_receipts: PurchaseLinkedReceiptSummary[];
  linked_stock_transaction_id: string | null;
  linked_location_id: string | null;
  linked_location_code: string;
  linked_location_name: string;
  is_stock_received: boolean;
}

export interface PurchaseInvoiceDownloadResponse {
  purchase_id: string;
  file_record_id: string;
  original_filename: string;
  mime_type: string;
  size_bytes: number;
  download_url: string;
  expires_in: number;
}

export type BookingResourceType = "LABORATORY" | "ASSET";

export type BookingStatus =
  "PENDING" | "APPROVED" | "REJECTED" | "CHECKED_IN" | "COMPLETED" | "CANCELLED";

export type BookingApprovalDecision = "APPROVED" | "REJECTED" | "CANCELLED";

export type ImportJobStatus =
  "VALIDATING" | "PREVIEW_READY" | "IMPORTING" | "COMPLETED" | "FAILED";

export interface BookingConflictItem {
  booking_id: string;
  resource_type: BookingResourceType;
  laboratory_id: string | null;
  asset_id: string | null;
  starts_at: string;
  ends_at: string;
  status: BookingStatus;
  conflict_source: string;
}

export interface BookingAvailabilityResponse {
  available: boolean;
  resource_bookable: boolean;
  follow_lab_lock_active: boolean;
  resource_type: BookingResourceType;
  laboratory_id: string | null;
  asset_id: string | null;
  reason: string;
  blocking_conflict_count: number;
  conflicts: BookingConflictItem[];
}

export interface BookingApprovalEntry {
  id: string;
  decision: BookingApprovalDecision;
  remarks: string;
  decided_at: string;
  decided_by_membership_id: string;
  decided_by_name: string;
  decided_by_email: string;
}

export interface BookingTimelineEvent {
  event_type: string;
  timestamp: string;
  actor_membership_id: string | null;
  actor_name: string;
  actor_email: string;
  remarks: string;
}

export interface BookableAssetOptionRecord {
  id: string;
  asset_code: string;
  name: string;
  laboratory_id: string;
  laboratory_code: string;
  laboratory_name: string;
  campus_id: string;
  department_id: string;
  operational_status: AssetOperationalStatus;
  is_bookable: boolean;
  booking_mode: AssetBookingMode;
  effective_is_bookable: boolean;
}

export interface BookingRecord {
  id: string;
  tenant_id: string;
  resource_type: BookingResourceType;
  laboratory_id: string | null;
  laboratory_code: string;
  laboratory_name: string;
  asset_id: string | null;
  asset_code: string;
  asset_name: string;
  campus_id: string | null;
  department_id: string | null;
  research_project_id: string | null;
  research_project_code: string;
  research_project_title: string;
  requested_by_membership_id: string;
  requested_by_name: string;
  requested_by_email: string;
  starts_at: string;
  ends_at: string;
  purpose: string;
  status: BookingStatus;
  impact_flagged: boolean;
  impact_reason?: string | null;
  created_at: string;
  updated_at: string;
  approvals: BookingApprovalEntry[];
  timeline: BookingTimelineEvent[];
  existing_conflict_count: number;
}

export interface ImportQuotaPreview {
  quota_key: string;
  current_usage: number;
  incoming_billable_count: number;
  projected_usage: number;
  limit_value: number | null;
  would_exceed: boolean;
  message: string;
}

export interface ImportRowError {
  row_number: number;
  asset_code: string;
  field: string;
  error_code: string;
  message: string;
}

export interface ImportSampleAssetRow {
  row_number: number;
  asset_code: string;
  name: string;
  laboratory_code: string;
  category_code: string;
  operational_status: string;
  condition: string;
  purchase_cost_paise: number | null;
}

export interface ImportJobRecord {
  id: string;
  tenant_id: string;
  import_type: string;
  source_file_id: string;
  source_filename: string;
  source_size_bytes: number;
  error_report_file_id: string | null;
  error_report_filename: string;
  initiated_by_membership_id: string;
  initiated_by_name: string;
  initiated_by_email: string;
  status: ImportJobStatus;
  total_rows: number;
  valid_rows: number;
  imported_rows: number;
  failed_rows: number;
  file_format: string;
  detected_headers: string[];
  column_mapping: Record<string, string>;
  quota_preview: ImportQuotaPreview | null;
  sample_valid_rows: ImportSampleAssetRow[];
  row_errors: ImportRowError[];
  errors_truncated: boolean;
  fatal_error: string;
  error_report_note: string;
  created_at: string;
  completed_at: string | null;
}

export interface ImportErrorDownloadResponse {
  import_job_id: string;
  file_record_id: string;
  original_filename: string;
  mime_type: string;
  size_bytes: number;
  download_url: string;
  expires_in: number;
}

export interface CanonicalImportFieldSpec {
  key: string;
  label: string;
  required: boolean;
  hint: string;
}

export const CANONICAL_ASSET_IMPORT_FIELDS: readonly CanonicalImportFieldSpec[] = [
  {
    key: "asset_code",
    label: "Asset Code",
    required: true,
    hint: "Unique code (e.g. EQP-2026-001)",
  },
  {
    key: "name",
    label: "Asset Name",
    required: true,
    hint: "Equipment title",
  },
  {
    key: "laboratory_code",
    label: "Laboratory Code",
    required: true,
    hint: "Target lab code (e.g. ECE-101)",
  },
  {
    key: "category_code",
    label: "Category Code",
    required: true,
    hint: "Active AssetCategory code",
  },
  {
    key: "campus_code",
    label: "Campus Code",
    required: false,
    hint: "Disambiguates shared lab codes",
  },
  {
    key: "supplier_name",
    label: "Supplier Name",
    required: false,
    hint: "Unique active supplier name",
  },
  {
    key: "supplier_id",
    label: "Supplier UUID",
    required: false,
    hint: "Explicit supplier UUID",
  },
  {
    key: "manufacturer",
    label: "Manufacturer",
    required: false,
    hint: "OEM / maker",
  },
  {
    key: "model_number",
    label: "Model Number",
    required: false,
    hint: "Model code",
  },
  {
    key: "serial_number",
    label: "Serial Number",
    required: false,
    hint: "Manufacturer serial",
  },
  {
    key: "purchase_date",
    label: "Purchase Date",
    required: false,
    hint: "YYYY-MM-DD",
  },
  {
    key: "purchase_cost_paise",
    label: "Purchase Cost (Paise)",
    required: false,
    hint: "Integer paise >= 0",
  },
  {
    key: "warranty_expiry",
    label: "Warranty Expiry",
    required: false,
    hint: "YYYY-MM-DD",
  },
  {
    key: "condition",
    label: "Condition",
    required: false,
    hint: "EXCELLENT | GOOD | FAIR | POOR | DAMAGED",
  },
  {
    key: "operational_status",
    label: "Operational Status",
    required: false,
    hint: "ACTIVE | UNDER_MAINTENANCE | INACTIVE | DECOMMISSIONED",
  },
  {
    key: "is_bookable",
    label: "Bookable",
    required: false,
    hint: "true / false",
  },
  {
    key: "booking_mode",
    label: "Booking Mode",
    required: false,
    hint: "FOLLOW_LAB_LOCK | EXCLUSIVE_INDEPENDENT",
  },
  {
    key: "specifications",
    label: "Specifications",
    required: false,
    hint: "Technical notes",
  },
];

// ---------------------------------------------------------------------------
// M4.7 Basic Operational Dashboard Types (AC-LAB-10, GOV-037)
// ---------------------------------------------------------------------------

export interface LabOpsDashboardQueryParams {
  campus_id?: string;
  department_id?: string;
  date_from?: string;
  date_to?: string;
  include_retired?: boolean;
}

export interface LabOpsDashboardFilters {
  campus_id: string | null;
  department_id: string | null;
  date_from: string;
  date_to: string;
  include_retired: boolean;
  scope_level: ScopeLevel;
  bookable_hours_per_day: number;
  days_in_period: number;
}

export interface LabOpsDashboardMetrics {
  total_assets: number;
  active_assets: number;
  assets_under_maintenance: number;
  open_maintenance_requests: number;
  overdue_calibration_count: number;
  upcoming_calibration_30d_count: number;
  low_stock_inventory_count: number;
  active_bookings_count: number;
  upcoming_bookings_today_count: number;
  pending_booking_approvals_count: number;
  asset_utilization_percent: string;
  bookable_asset_count: number;
  booked_asset_hours: string;
  bookable_hours_in_period: number;
  maintenance_expenditure_paise: number;
}

export interface LabOpsDashboardResponse {
  as_of_date: string;
  filters: LabOpsDashboardFilters;
  metrics: LabOpsDashboardMetrics;
}
