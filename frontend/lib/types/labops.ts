/** Domain types for LabOps M4.3 Laboratory & Asset Operations. */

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
