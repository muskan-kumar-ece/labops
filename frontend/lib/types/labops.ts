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
