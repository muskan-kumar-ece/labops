/** Typed client API wrappers for LabOps M4.3 Laboratory & Asset Operations. */

import { apiFetch, refreshSessionWithCsrf } from "@/lib/api/client";
import { isApiErrorEnvelope, LabOpsClientError } from "@/lib/api/errors";
import { CampusRecord, DepartmentRecord, PaginatedResponse } from "@/lib/auth/types";
import {
  AssetAssignmentRecord,
  AssetBookingMode,
  AssetCategoryRecord,
  AssetCondition,
  AssetDocumentDownloadResponse,
  AssetDocumentRecord,
  AssetDocumentType,
  AssetHistoryResponse,
  AssetMutationResponse,
  AssetOperationalStatus,
  AssetQrRegenerateResponse,
  AssetRecord,
  AssetTransferResponse,
  BookableAssetOptionRecord,
  BookingAvailabilityResponse,
  BookingRecord,
  BookingResourceType,
  BookingStatus,
  CalibrationAlertsResponse,
  CalibrationCertificateDownloadResponse,
  CalibrationListFilters,
  CalibrationProviderFilters,
  CalibrationProviderRecord,
  CalibrationRecordItem,
  CalibrationResult,
  ConsumableRecord,
  ImportErrorDownloadResponse,
  ImportJobRecord,
  ImportJobStatus,
  InventoryBalanceRecord,
  InventoryCategoryRecord,
  InventoryLocationRecord,
  LabOpsDashboardQueryParams,
  LabOpsDashboardResponse,
  LaboratoryMutationResponse,
  LaboratoryRecord,
  LaboratoryStatus,
  LaboratoryTypeRecord,
  LinkableResearchProjectRecord,
  MaintenanceAttachmentDownloadResponse,
  MaintenanceAttachmentRecord,
  MaintenanceListFilters,
  MaintenanceMutationResponse,
  MaintenancePriority,
  MaintenanceTechnicianOption,
  MaintenanceTicketDetailResponse,
  MaintenanceTicketRecord,
  MaintenanceTicketStatus,
  MaintenanceWorklogRecord,
  P0PublicMovementType,
  PurchaseInvoiceDownloadResponse,
  PurchaseRecordItem,
  StockAdjustmentRecord,
  StockAdjustmentStatus,
  StockTransactionRecord,
  StockTransactionType,
  SupplierRecord,
  SupplierSummaryRecord,
} from "@/lib/types/labops";
import { FileRecordItem, UploadUrlResponse } from "@/lib/types/phase3";

function buildQuery(
  params: Record<string, string | number | boolean | undefined>
): string {
  const qs = new URLSearchParams();
  for (const [key, val] of Object.entries(params)) {
    if (val !== undefined && val !== "") {
      qs.set(key, String(val));
    }
  }
  const encoded = qs.toString();
  return encoded ? `?${encoded}` : "";
}

export function listLaboratoryTypes(params?: {
  page?: number;
  page_size?: number;
  is_active?: boolean;
  search?: string;
}) {
  return apiFetch<PaginatedResponse<LaboratoryTypeRecord>>(
    `/labops/laboratory-types/${buildQuery(params ?? {})}`
  );
}

export function createLaboratoryType(body: {
  code: string;
  name: string;
  description?: string;
  is_active?: boolean;
}) {
  return apiFetch<LaboratoryTypeRecord>("/labops/laboratory-types/", {
    method: "POST",
    body,
  });
}

export function updateLaboratoryType(
  id: string,
  body: Partial<{
    code: string;
    name: string;
    description: string;
    is_active: boolean;
  }>
) {
  return apiFetch<LaboratoryTypeRecord>(`/labops/laboratory-types/${id}/`, {
    method: "PATCH",
    body,
  });
}

export function deleteLaboratoryType(id: string) {
  return apiFetch<void>(`/labops/laboratory-types/${id}/`, {
    method: "DELETE",
  });
}

export function listAssetCategories(params?: {
  page?: number;
  page_size?: number;
  parent_id?: string;
  is_active?: boolean;
  requires_calibration?: boolean;
  search?: string;
}) {
  return apiFetch<PaginatedResponse<AssetCategoryRecord>>(
    `/labops/asset-categories/${buildQuery(params ?? {})}`
  );
}

export function createAssetCategory(body: {
  parent_id?: string | null;
  code: string;
  name: string;
  requires_calibration?: boolean;
  is_active?: boolean;
}) {
  return apiFetch<AssetCategoryRecord>("/labops/asset-categories/", {
    method: "POST",
    body,
  });
}

export function updateAssetCategory(
  id: string,
  body: Partial<{
    parent_id: string | null;
    code: string;
    name: string;
    requires_calibration: boolean;
    is_active: boolean;
  }>
) {
  return apiFetch<AssetCategoryRecord>(`/labops/asset-categories/${id}/`, {
    method: "PATCH",
    body,
  });
}

export function deleteAssetCategory(id: string) {
  return apiFetch<void>(`/labops/asset-categories/${id}/`, {
    method: "DELETE",
  });
}

export function listLaboratories(params?: {
  page?: number;
  page_size?: number;
  campus_id?: string;
  department_id?: string;
  status?: LaboratoryStatus;
  laboratory_type_id?: string;
  is_bookable?: boolean;
  search?: string;
}) {
  return apiFetch<PaginatedResponse<LaboratoryRecord>>(
    `/labops/laboratories/${buildQuery(params ?? {})}`
  );
}

export function getLaboratory(id: string) {
  return apiFetch<LaboratoryRecord>(`/labops/laboratories/${id}/`);
}

export function createLaboratory(body: {
  campus_id: string;
  department_id: string;
  laboratory_type_id: string;
  code: string;
  name: string;
  room_number?: string;
  capacity?: number;
  incharge_membership_id?: string | null;
  is_bookable?: boolean;
  lock_contained_assets?: boolean;
  status?: LaboratoryStatus;
}) {
  return apiFetch<LaboratoryRecord>("/labops/laboratories/", {
    method: "POST",
    body,
  });
}

export function updateLaboratory(
  id: string,
  body: {
    expected_updated_at: string;
    laboratory_type_id?: string;
    code?: string;
    name?: string;
    room_number?: string;
    capacity?: number;
    incharge_membership_id?: string | null;
    is_bookable?: boolean;
    lock_contained_assets?: boolean;
    status?: LaboratoryStatus;
    reason?: string;
  }
) {
  return apiFetch<LaboratoryMutationResponse>(`/labops/laboratories/${id}/`, {
    method: "PATCH",
    body,
  });
}

export function listBookableAssets(params?: {
  page?: number;
  page_size?: number;
  search?: string;
  campus_id?: string;
  laboratory_id?: string;
  research_project_id?: string;
}) {
  return apiFetch<PaginatedResponse<BookableAssetOptionRecord>>(
    `/labops/bookings/bookable-assets/${buildQuery(params ?? {})}`
  );
}

export function listAssets(params?: {
  page?: number;
  page_size?: number;
  campus_id?: string;
  department_id?: string;
  laboratory_id?: string;
  category_id?: string;
  operational_status?: AssetOperationalStatus;
  condition?: AssetCondition;
  is_bookable?: boolean;
  search?: string;
}) {
  return apiFetch<PaginatedResponse<AssetRecord>>(
    `/labops/assets/${buildQuery(params ?? {})}`
  );
}

export function getAsset(id: string) {
  return apiFetch<AssetRecord>(`/labops/assets/${id}/`);
}

export function createAsset(body: {
  laboratory_id: string;
  category_id: string;
  supplier_id?: string | null;
  asset_code: string;
  name: string;
  manufacturer?: string;
  model_number?: string;
  serial_number?: string;
  purchase_date?: string | null;
  purchase_cost_paise?: number | null;
  warranty_expiry?: string | null;
  condition?: AssetCondition;
  is_bookable?: boolean;
  booking_mode?: AssetBookingMode;
  specifications?: string;
}) {
  return apiFetch<AssetRecord>("/labops/assets/", {
    method: "POST",
    body,
  });
}

export function updateAsset(
  id: string,
  body: {
    expected_updated_at: string;
    category_id?: string;
    supplier_id?: string | null;
    asset_code?: string;
    name?: string;
    manufacturer?: string;
    model_number?: string;
    serial_number?: string;
    purchase_date?: string | null;
    purchase_cost_paise?: number | null;
    warranty_expiry?: string | null;
    condition?: AssetCondition;
    is_bookable?: boolean;
    booking_mode?: AssetBookingMode;
    specifications?: string;
    reason?: string;
  }
) {
  return apiFetch<AssetMutationResponse>(`/labops/assets/${id}/`, {
    method: "PATCH",
    body,
  });
}

export function deleteDraftAsset(id: string, expectedUpdatedAt: string) {
  return apiFetch<void>(
    `/labops/assets/${id}/?expected_updated_at=${encodeURIComponent(expectedUpdatedAt)}`,
    { method: "DELETE" }
  );
}

export function transitionAssetStatus(
  id: string,
  body: {
    expected_updated_at: string;
    to_status: "ACTIVE" | "UNDER_MAINTENANCE" | "INACTIVE";
    to_condition?: AssetCondition;
    reason: string;
  }
) {
  return apiFetch<AssetMutationResponse>(`/labops/assets/${id}/transition-status/`, {
    method: "POST",
    body,
  });
}

export function decommissionAsset(
  id: string,
  body: {
    expected_updated_at: string;
    target_status: "DECOMMISSIONED" | "DISPOSED";
    reason: string;
  }
) {
  return apiFetch<AssetMutationResponse>(`/labops/assets/${id}/decommission/`, {
    method: "POST",
    body,
  });
}

export function reactivateAsset(
  id: string,
  body: {
    expected_updated_at: string;
    target_status?: "ACTIVE" | "UNDER_MAINTENANCE" | "INACTIVE";
    reason: string;
  }
) {
  return apiFetch<AssetMutationResponse>(`/labops/assets/${id}/reactivate/`, {
    method: "POST",
    body,
  });
}

export function transferAsset(
  id: string,
  body: {
    expected_updated_at: string;
    to_laboratory_id: string;
    reason: string;
  }
) {
  return apiFetch<AssetTransferResponse>(`/labops/assets/${id}/transfer/`, {
    method: "POST",
    body,
  });
}

export function assignAssetCustodian(
  id: string,
  body: {
    expected_updated_at: string;
    assignee_membership_id: string;
    notes?: string;
  }
) {
  return apiFetch<AssetAssignmentRecord>(`/labops/assets/${id}/assign/`, {
    method: "POST",
    body,
  });
}

export function unassignAssetCustodian(
  id: string,
  body: {
    expected_updated_at: string;
    notes?: string;
  }
) {
  return apiFetch<AssetAssignmentRecord>(`/labops/assets/${id}/unassign/`, {
    method: "POST",
    body,
  });
}

export function getAssetHistory(id: string) {
  return apiFetch<AssetHistoryResponse>(`/labops/assets/${id}/history/`);
}

export function resolveAssetQr(code: string) {
  return apiFetch<AssetRecord>(
    `/labops/assets/resolve-qr/?code=${encodeURIComponent(code)}`
  );
}

export function regenerateAssetQr(
  id: string,
  body: {
    expected_updated_at: string;
    reason: string;
  }
) {
  return apiFetch<AssetQrRegenerateResponse>(`/labops/assets/${id}/regenerate-qr/`, {
    method: "POST",
    body,
  });
}

export function listAssetDocuments(assetId: string) {
  return apiFetch<{ results: AssetDocumentRecord[] }>(
    `/labops/assets/${assetId}/documents/`
  );
}

export async function uploadAndAttachAssetDocument(params: {
  assetId: string;
  file: File;
  mimeType: string;
  documentType: AssetDocumentType;
  title: string;
}): Promise<AssetDocumentRecord> {
  const presigned = await apiFetch<UploadUrlResponse>(
    `/labops/assets/${params.assetId}/documents/upload-url/`,
    {
      method: "POST",
      body: {
        original_filename: params.file.name,
        mime_type: params.mimeType,
        size_bytes: params.file.size,
      },
    }
  );
  const putRes = await fetch(presigned.upload_url, {
    method: "PUT",
    headers: presigned.headers,
    body: params.file,
  });
  if (!putRes.ok) {
    throw new Error(`Object storage upload failed (${putRes.status}).`);
  }
  await apiFetch<FileRecordItem>(`/documents/${presigned.file_record_id}/confirm/`, {
    method: "POST",
  });
  return apiFetch<AssetDocumentRecord>(`/labops/assets/${params.assetId}/documents/`, {
    method: "POST",
    body: {
      file_record_id: presigned.file_record_id,
      document_type: params.documentType,
      title: params.title,
    },
  });
}

export function getAssetDocumentDownloadUrl(assetId: string, documentId: string) {
  return apiFetch<AssetDocumentDownloadResponse>(
    `/labops/assets/${assetId}/documents/${documentId}/download-url/`
  );
}

export function detachAssetDocument(assetId: string, documentId: string) {
  return apiFetch<void>(`/labops/assets/${assetId}/documents/${documentId}/`, {
    method: "DELETE",
  });
}

export function listSuppliersSelector(search?: string) {
  return apiFetch<PaginatedResponse<SupplierSummaryRecord>>(
    `/labops/suppliers/${buildQuery({ search, page_size: 100 })}`
  );
}

// ---------------------------------------------------------------------------
// M4.4 Corrective Maintenance & Calibration Tracking APIs
// ---------------------------------------------------------------------------

export const LABOPS_MAINTENANCE_ALLOWED_EXTENSIONS = [
  ".pdf",
  ".png",
  ".jpg",
  ".jpeg",
  ".webp",
  ".csv",
] as const;

export const LABOPS_CALIBRATION_ALLOWED_EXTENSIONS = [
  ".pdf",
  ".png",
  ".jpg",
  ".jpeg",
  ".webp",
] as const;

const LABOPS_EXT_TO_MIME: Record<string, string> = {
  ".pdf": "application/pdf",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".csv": "text/csv",
  ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
};

const LABOPS_ALLOWED_MIMES_BY_EXT: Record<string, readonly string[]> = {
  ".pdf": ["application/pdf"],
  ".png": ["image/png"],
  ".jpg": ["image/jpeg"],
  ".jpeg": ["image/jpeg"],
  ".webp": ["image/webp"],
  ".csv": ["text/csv", "application/csv", "text/plain"],
  ".xlsx": [
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
  ],
};

export function validateLabopsUploadFile(
  file: File,
  allowedExtensions: readonly string[]
): { ext: string; mimeType: string } {
  const dotIdx = file.name.lastIndexOf(".");
  const ext = dotIdx >= 0 ? file.name.slice(dotIdx).toLowerCase() : "";
  if (!ext || !allowedExtensions.includes(ext)) {
    throw new Error(
      `Unsupported or dangerous file type '${ext || "unknown"}'. Allowed: ${allowedExtensions.join(", ")}.`
    );
  }
  const resolvedMime =
    file.type.split(";")[0]?.trim().toLowerCase() || LABOPS_EXT_TO_MIME[ext] || "";
  const validMimes = LABOPS_ALLOWED_MIMES_BY_EXT[ext] ?? [];
  if (!resolvedMime || !validMimes.includes(resolvedMime)) {
    throw new Error(
      `MIME type '${resolvedMime || "unknown"}' is not valid for '${ext}' uploads.`
    );
  }
  return { ext, mimeType: resolvedMime };
}

export class PaginationLimitExceededError extends Error {
  public readonly code = "PAGINATION_LIMIT_EXCEEDED";
  public readonly maxPages: number;
  public readonly collectedCount: number;
  public readonly nextPage: string;

  constructor(options: { maxPages: number; collectedCount: number; nextPage: string }) {
    super(
      `Result set exceeded the ${options.maxPages}-page fetch limit (${options.collectedCount} items loaded); narrow filters or refine search to load all records.`
    );
    this.name = "PaginationLimitExceededError";
    this.maxPages = options.maxPages;
    this.collectedCount = options.collectedCount;
    this.nextPage = options.nextPage;
  }
}

export async function fetchAllPagesWithMeta<T>(
  fetchPage: (page: number) => Promise<PaginatedResponse<T>>,
  maxPages = 50
): Promise<{ results: T[]; count: number }> {
  if (!Number.isInteger(maxPages) || maxPages < 1) {
    throw new RangeError("maxPages must be a positive integer.");
  }
  const all: T[] = [];
  let totalCount: number | undefined;
  for (let page = 1; page <= maxPages; page += 1) {
    const res = await fetchPage(page);
    if (page === 1 && typeof res.count === "number") {
      totalCount = res.count;
    }
    all.push(...res.results);
    if (!res.next) {
      return {
        results: all,
        count: totalCount ?? all.length,
      };
    }
    if (page === maxPages) {
      throw new PaginationLimitExceededError({
        maxPages,
        collectedCount: all.length,
        nextPage: res.next,
      });
    }
  }
  return {
    results: all,
    count: totalCount ?? all.length,
  };
}

export async function fetchAllPages<T>(
  fetchPage: (page: number) => Promise<PaginatedResponse<T>>,
  maxPages = 50
): Promise<T[]> {
  const { results } = await fetchAllPagesWithMeta(fetchPage, maxPages);
  return results;
}

export function rupeesInputToPaise(rawValue: string | number): number {
  if (typeof rawValue === "number") {
    if (!Number.isFinite(rawValue) || rawValue < 0) {
      throw new Error("Amount in INR must be a non-negative number.");
    }
  }
  const trimmed = String(rawValue ?? "").trim();
  if (!trimmed) {
    return 0;
  }
  if (!/^(?:\d+(?:\.\d*)?|\.\d+)$/.test(trimmed)) {
    if (/^-\d/.test(trimmed)) {
      throw new Error("Amount in INR must be a non-negative number.");
    }
    throw new Error("Amount in INR must be a valid decimal number.");
  }
  const [wholePart = "0", fracPart = ""] = trimmed.split(".");
  if (fracPart.length > 2) {
    throw new Error("Amount in INR cannot exceed 2 decimal places (paise).");
  }
  const total = Number(wholePart) * 100 + Number((fracPart + "00").slice(0, 2));
  if (!Number.isSafeInteger(total)) {
    throw new Error("Amount in INR exceeds supported range.");
  }
  return total;
}

export function paiseToRupeesInput(paise: number | null | undefined): string {
  if (paise === null || paise === undefined || paise <= 0) {
    return "";
  }
  return (paise / 100).toFixed(2);
}

export function listMaintenanceTickets(filters: MaintenanceListFilters = {}) {
  return apiFetch<PaginatedResponse<MaintenanceTicketRecord>>(
    `/labops/maintenance/${buildQuery({
      page: filters.page,
      page_size: filters.page_size,
      campus_id: filters.campus_id,
      department_id: filters.department_id,
      laboratory_id: filters.laboratory_id,
      asset_id: filters.asset_id,
      technician_membership_id: filters.technician_membership_id,
      status: filters.status,
      priority: filters.priority,
      search: filters.search,
    })}`
  );
}

export function createMaintenanceTicket(payload: {
  asset_id: string;
  title: string;
  description: string;
  priority?: MaintenancePriority;
  attachment_file_ids?: string[];
}) {
  return apiFetch<MaintenanceMutationResponse>("/labops/maintenance/", {
    method: "POST",
    body: payload,
  });
}

export function getMaintenanceTicketDetail(ticketId: string) {
  return apiFetch<MaintenanceTicketDetailResponse>(`/labops/maintenance/${ticketId}/`);
}

export function patchMaintenanceTicket(
  ticketId: string,
  payload: {
    expected_updated_at: string;
    status?: MaintenanceTicketStatus | null;
    priority?: MaintenancePriority | null;
    title?: string;
    description?: string;
    mark_asset_under_maintenance?: boolean;
    restore_asset_active?: boolean;
    reason?: string;
  }
) {
  return apiFetch<MaintenanceMutationResponse>(`/labops/maintenance/${ticketId}/`, {
    method: "PATCH",
    body: payload,
  });
}

export function triageMaintenanceTicket(
  ticketId: string,
  payload: {
    expected_updated_at: string;
    priority?: MaintenancePriority | null;
    mark_asset_under_maintenance?: boolean;
    reason?: string;
  }
) {
  return apiFetch<MaintenanceMutationResponse>(
    `/labops/maintenance/${ticketId}/triage/`,
    {
      method: "POST",
      body: payload,
    }
  );
}

export function assignMaintenanceTicket(
  ticketId: string,
  payload: {
    expected_updated_at: string;
    technician_membership_id: string;
    notes?: string;
    mark_asset_under_maintenance?: boolean;
  }
) {
  return apiFetch<MaintenanceMutationResponse>(
    `/labops/maintenance/${ticketId}/assign/`,
    {
      method: "POST",
      body: payload,
    }
  );
}

export function listMaintenanceRecords(ticketId: string) {
  return apiFetch<{ results: MaintenanceWorklogRecord[] }>(
    `/labops/maintenance/${ticketId}/records/`
  );
}

export function createMaintenanceRecord(
  ticketId: string,
  payload: {
    work_summary: string;
    parts_replaced?: string;
    repair_cost_paise?: number;
    external_vendor_name?: string;
    downtime_minutes?: number;
    performed_at?: string | null;
    attachment_file_ids?: string[];
  }
) {
  return apiFetch<MaintenanceWorklogRecord>(`/labops/maintenance/${ticketId}/records/`, {
    method: "POST",
    body: payload,
  });
}

export function resolveMaintenanceTicket(
  ticketId: string,
  payload: {
    expected_updated_at: string;
    reason?: string;
  }
) {
  return apiFetch<MaintenanceMutationResponse>(
    `/labops/maintenance/${ticketId}/resolve/`,
    {
      method: "POST",
      body: payload,
    }
  );
}

export function closeMaintenanceTicket(
  ticketId: string,
  payload: {
    expected_updated_at: string;
    restore_asset_active?: boolean;
    closing_notes?: string;
  }
) {
  return apiFetch<MaintenanceMutationResponse>(`/labops/maintenance/${ticketId}/close/`, {
    method: "POST",
    body: payload,
  });
}

export function cancelMaintenanceTicket(
  ticketId: string,
  payload: {
    expected_updated_at: string;
    reason?: string;
    restore_asset_active?: boolean;
  }
) {
  return apiFetch<MaintenanceMutationResponse>(
    `/labops/maintenance/${ticketId}/cancel/`,
    {
      method: "POST",
      body: payload,
    }
  );
}

export function listMaintenanceTechnicians(
  params: { laboratory_id?: string; asset_id?: string } = {}
) {
  return apiFetch<{ results: MaintenanceTechnicianOption[] }>(
    `/labops/maintenance/technicians/${buildQuery({
      laboratory_id: params.laboratory_id,
      asset_id: params.asset_id,
    })}`
  );
}

export function listMaintenanceAttachments(ticketId: string) {
  return apiFetch<{ results: MaintenanceAttachmentRecord[] }>(
    `/labops/maintenance/${ticketId}/attachments/`
  );
}

export async function uploadAndAttachMaintenanceAttachment(params: {
  ticketId: string;
  file: File;
  mimeType?: string;
  caption?: string;
  maintenanceRecordId?: string | null;
}): Promise<MaintenanceAttachmentRecord> {
  const validated = validateLabopsUploadFile(
    params.file,
    LABOPS_MAINTENANCE_ALLOWED_EXTENSIONS
  );
  const resolvedMime = params.mimeType?.trim() || validated.mimeType;
  const presigned = await apiFetch<UploadUrlResponse>(
    `/labops/maintenance/${params.ticketId}/attachments/upload-url/`,
    {
      method: "POST",
      body: {
        original_filename: params.file.name,
        mime_type: resolvedMime,
        size_bytes: params.file.size,
      },
    }
  );
  const putRes = await fetch(presigned.upload_url, {
    method: "PUT",
    headers: presigned.headers,
    body: params.file,
  });
  if (!putRes.ok) {
    throw new Error(`Object storage upload failed (${putRes.status}).`);
  }
  await apiFetch<FileRecordItem>(`/documents/${presigned.file_record_id}/confirm/`, {
    method: "POST",
  });
  return apiFetch<MaintenanceAttachmentRecord>(
    `/labops/maintenance/${params.ticketId}/attachments/`,
    {
      method: "POST",
      body: {
        file_record_id: presigned.file_record_id,
        maintenance_record_id: params.maintenanceRecordId ?? null,
        caption: params.caption ?? "",
      },
    }
  );
}

export function getMaintenanceAttachmentDownloadUrl(
  ticketId: string,
  attachmentId: string
) {
  return apiFetch<MaintenanceAttachmentDownloadResponse>(
    `/labops/maintenance/${ticketId}/attachments/${attachmentId}/download-url/`
  );
}

export function detachMaintenanceAttachment(ticketId: string, attachmentId: string) {
  return apiFetch<void>(`/labops/maintenance/${ticketId}/attachments/${attachmentId}/`, {
    method: "DELETE",
  });
}

export function listCalibrationProviders(filters: CalibrationProviderFilters = {}) {
  return apiFetch<PaginatedResponse<CalibrationProviderRecord>>(
    `/labops/calibration-providers/${buildQuery({
      page: filters.page,
      page_size: filters.page_size,
      is_active: filters.is_active,
      search: filters.search,
    })}`
  );
}

export function createCalibrationProvider(payload: {
  name: string;
  accreditation_reference?: string;
  contact_name?: string;
  contact_email?: string;
  contact_phone?: string;
  is_active?: boolean;
}) {
  return apiFetch<CalibrationProviderRecord>("/labops/calibration-providers/", {
    method: "POST",
    body: payload,
  });
}

export function updateCalibrationProvider(
  providerId: string,
  payload: {
    name?: string;
    accreditation_reference?: string;
    contact_name?: string;
    contact_email?: string;
    contact_phone?: string;
    is_active?: boolean;
  }
) {
  return apiFetch<CalibrationProviderRecord>(
    `/labops/calibration-providers/${providerId}/`,
    {
      method: "PATCH",
      body: payload,
    }
  );
}

export function deleteCalibrationProvider(providerId: string) {
  return apiFetch<void>(`/labops/calibration-providers/${providerId}/`, {
    method: "DELETE",
  });
}

export function listCalibrationRecords(filters: CalibrationListFilters = {}) {
  return apiFetch<PaginatedResponse<CalibrationRecordItem>>(
    `/labops/calibration/${buildQuery({
      page: filters.page,
      page_size: filters.page_size,
      asset_id: filters.asset_id,
      provider_id: filters.provider_id,
      laboratory_id: filters.laboratory_id,
      result: filters.result,
      is_latest: filters.is_latest,
      search: filters.search,
    })}`
  );
}

export function getCalibrationRecord(calibrationId: string) {
  return apiFetch<CalibrationRecordItem>(`/labops/calibration/${calibrationId}/`);
}

export function createCalibrationRecord(payload: {
  asset_id: string;
  provider_id?: string | null;
  calibrated_at: string;
  next_due_date?: string | null;
  result?: CalibrationResult;
  certificate_number?: string;
  certificate_file_id?: string | null;
  cost_paise?: number;
  notes?: string;
  mark_asset_under_maintenance?: boolean;
}) {
  return apiFetch<CalibrationRecordItem>("/labops/calibration/", {
    method: "POST",
    body: payload,
  });
}

export function getCalibrationAlerts(
  params: {
    window_days?: number;
    include_overdue?: boolean;
    include_failed?: boolean;
    asset_id?: string;
    laboratory_id?: string;
    search?: string;
  } = {}
) {
  return apiFetch<CalibrationAlertsResponse>(
    `/labops/calibration/alerts/${buildQuery({
      window_days: params.window_days,
      include_overdue: params.include_overdue,
      include_failed: params.include_failed,
      asset_id: params.asset_id,
      laboratory_id: params.laboratory_id,
      search: params.search,
    })}`
  );
}

export async function uploadCalibrationCertificate(params: {
  assetId: string;
  file: File;
  mimeType?: string;
}): Promise<FileRecordItem> {
  const validated = validateLabopsUploadFile(
    params.file,
    LABOPS_CALIBRATION_ALLOWED_EXTENSIONS
  );
  const resolvedMime = params.mimeType?.trim() || validated.mimeType;
  const presigned = await apiFetch<UploadUrlResponse>(
    "/labops/calibration/certificates/upload-url/",
    {
      method: "POST",
      body: {
        original_filename: params.file.name,
        mime_type: resolvedMime,
        size_bytes: params.file.size,
        asset_id: params.assetId,
      },
    }
  );
  const putRes = await fetch(presigned.upload_url, {
    method: "PUT",
    headers: presigned.headers,
    body: params.file,
  });
  if (!putRes.ok) {
    throw new Error(`Object storage upload failed (${putRes.status}).`);
  }
  return apiFetch<FileRecordItem>(`/documents/${presigned.file_record_id}/confirm/`, {
    method: "POST",
  });
}

export function getCalibrationCertificateDownloadUrl(calibrationId: string) {
  return apiFetch<CalibrationCertificateDownloadResponse>(
    `/labops/calibration/${calibrationId}/certificate/download-url/`
  );
}

// ---------------------------------------------------------------------------
// M4.5 Atomic Inventory Ledger, Adjustments, Suppliers & Purchases APIs
// ---------------------------------------------------------------------------

export const LABOPS_PURCHASE_INVOICE_ALLOWED_EXTENSIONS = [
  ".pdf",
  ".png",
  ".jpg",
  ".jpeg",
  ".webp",
] as const;

export function listInventoryCategories(params?: {
  page?: number;
  page_size?: number;
  is_active?: boolean;
  search?: string;
}) {
  return apiFetch<PaginatedResponse<InventoryCategoryRecord>>(
    `/labops/inventory-categories/${buildQuery(params ?? {})}`
  );
}

export function createInventoryCategory(body: {
  code: string;
  name: string;
  is_active?: boolean;
}) {
  return apiFetch<InventoryCategoryRecord>("/labops/inventory-categories/", {
    method: "POST",
    body,
  });
}

export function updateInventoryCategory(
  id: string,
  body: Partial<{
    code: string;
    name: string;
    is_active: boolean;
  }>
) {
  return apiFetch<InventoryCategoryRecord>(`/labops/inventory-categories/${id}/`, {
    method: "PATCH",
    body,
  });
}

export function deleteInventoryCategory(id: string) {
  return apiFetch<void>(`/labops/inventory-categories/${id}/`, {
    method: "DELETE",
  });
}

export function listInventoryLocations(params?: {
  page?: number;
  page_size?: number;
  campus_id?: string;
  department_id?: string;
  laboratory_id?: string;
  is_active?: boolean;
  search?: string;
}) {
  return apiFetch<PaginatedResponse<InventoryLocationRecord>>(
    `/labops/inventory-locations/${buildQuery(params ?? {})}`
  );
}

export function createInventoryLocation(body: {
  campus_id: string;
  department_id?: string | null;
  laboratory_id?: string | null;
  code: string;
  name: string;
  is_active?: boolean;
}) {
  return apiFetch<InventoryLocationRecord>("/labops/inventory-locations/", {
    method: "POST",
    body,
  });
}

export function updateInventoryLocation(
  id: string,
  body: Partial<{
    department_id: string | null;
    laboratory_id: string | null;
    code: string;
    name: string;
    is_active: boolean;
  }>
) {
  return apiFetch<InventoryLocationRecord>(`/labops/inventory-locations/${id}/`, {
    method: "PATCH",
    body,
  });
}

export function deleteInventoryLocation(id: string) {
  return apiFetch<void>(`/labops/inventory-locations/${id}/`, {
    method: "DELETE",
  });
}

export function listConsumables(params?: {
  page?: number;
  page_size?: number;
  category_id?: string;
  is_active?: boolean;
  low_stock?: boolean;
  location_id?: string;
  search?: string;
}) {
  return apiFetch<PaginatedResponse<ConsumableRecord>>(
    `/labops/consumables/${buildQuery(params ?? {})}`
  );
}

export function getConsumable(id: string) {
  return apiFetch<ConsumableRecord>(`/labops/consumables/${id}/`);
}

export function createConsumable(body: {
  category_id: string;
  sku: string;
  name: string;
  unit_of_measure?: string;
  minimum_threshold?: string | number;
  description?: string;
  is_active?: boolean;
}) {
  return apiFetch<ConsumableRecord>("/labops/consumables/", {
    method: "POST",
    body,
  });
}

export function updateConsumable(
  id: string,
  body: {
    expected_updated_at?: string;
    category_id?: string;
    sku?: string;
    name?: string;
    unit_of_measure?: string;
    minimum_threshold?: string | number;
    description?: string;
    is_active?: boolean;
  }
) {
  return apiFetch<ConsumableRecord>(`/labops/consumables/${id}/`, {
    method: "PATCH",
    body,
  });
}

export function listInventoryBalances(params?: {
  page?: number;
  page_size?: number;
  consumable_id?: string;
  location_id?: string;
  campus_id?: string;
  department_id?: string;
  non_zero_only?: boolean;
  search?: string;
}) {
  return apiFetch<PaginatedResponse<InventoryBalanceRecord>>(
    `/labops/inventory-balances/${buildQuery(params ?? {})}`
  );
}

export function listLinkableResearchProjects(params?: {
  campus_id?: string;
  department_id?: string;
}) {
  return apiFetch<{ results: LinkableResearchProjectRecord[] }>(
    `/labops/inventory/linkable-projects/${buildQuery(params ?? {})}`
  );
}

export function createSubmissionIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `idem-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

function buildIdempotencyHeaders(options?: {
  idempotencyKey?: string;
}): Record<string, string> {
  const cleanKey = options?.idempotencyKey?.trim();
  return {
    "Idempotency-Key": cleanKey || createSubmissionIdempotencyKey(),
  };
}

export function listStockTransactions(params?: {
  page?: number;
  page_size?: number;
  consumable_id?: string;
  location_id?: string;
  transaction_type?: StockTransactionType;
  research_project_id?: string;
  purchase_record_id?: string;
  search?: string;
}) {
  return apiFetch<PaginatedResponse<StockTransactionRecord>>(
    `/labops/stock-transactions/${buildQuery(params ?? {})}`
  );
}

export function createStockTransaction(
  body: {
    consumable_id: string;
    location_id: string;
    transaction_type: P0PublicMovementType;
    delta_quantity: string;
    research_project_id?: string | null;
    purchase_record_id?: string | null;
    reference_note?: string;
  },
  options?: { idempotencyKey?: string }
) {
  return apiFetch<StockTransactionRecord>("/labops/stock-transactions/", {
    method: "POST",
    body,
    headers: buildIdempotencyHeaders(options),
  });
}

export function listStockAdjustments(params?: {
  page?: number;
  page_size?: number;
  status?: StockAdjustmentStatus;
  consumable_id?: string;
  location_id?: string;
  reason_code?: string;
  search?: string;
}) {
  return apiFetch<PaginatedResponse<StockAdjustmentRecord>>(
    `/labops/stock-adjustments/${buildQuery(params ?? {})}`
  );
}

export function requestStockAdjustment(
  body: {
    consumable_id: string;
    location_id: string;
    adjustment_quantity: string;
    reason_code?: string;
    justification: string;
  },
  options?: { idempotencyKey?: string }
) {
  return apiFetch<StockAdjustmentRecord>("/labops/stock-adjustments/", {
    method: "POST",
    body,
    headers: buildIdempotencyHeaders(options),
  });
}

export function decideStockAdjustment(
  adjustmentId: string,
  body: {
    decision: "APPROVED" | "REJECTED";
    review_note?: string;
  },
  options?: { idempotencyKey?: string }
) {
  return apiFetch<StockAdjustmentRecord>(
    `/labops/stock-adjustments/${adjustmentId}/decide/`,
    {
      method: "POST",
      body,
      headers: buildIdempotencyHeaders(options),
    }
  );
}

export function listSuppliers(params?: {
  page?: number;
  page_size?: number;
  is_active?: boolean;
  include_inactive?: boolean;
  search?: string;
}) {
  return apiFetch<PaginatedResponse<SupplierRecord>>(
    `/labops/suppliers/${buildQuery(params ?? {})}`
  );
}

export function createSupplier(body: {
  name: string;
  gstin?: string | null;
  contact_name?: string;
  email?: string;
  phone?: string;
  address?: string;
  is_active?: boolean;
}) {
  return apiFetch<SupplierRecord>("/labops/suppliers/", {
    method: "POST",
    body,
  });
}

export function updateSupplier(
  supplierId: string,
  body: Partial<{
    name: string;
    gstin: string | null;
    contact_name: string;
    email: string;
    phone: string;
    address: string;
    is_active: boolean;
  }>
) {
  return apiFetch<SupplierRecord>(`/labops/suppliers/${supplierId}/`, {
    method: "PATCH",
    body,
  });
}

export function deleteSupplier(supplierId: string) {
  return apiFetch<void>(`/labops/suppliers/${supplierId}/`, {
    method: "DELETE",
  });
}

export function listPurchaseRecords(params?: {
  page?: number;
  page_size?: number;
  supplier_id?: string;
  consumable_id?: string;
  asset_id?: string;
  campus_id?: string;
  department_id?: string;
  item_kind?: "CONSUMABLE" | "ASSET";
  date_from?: string;
  date_to?: string;
  search?: string;
}) {
  return apiFetch<PaginatedResponse<PurchaseRecordItem>>(
    `/labops/purchase-records/${buildQuery(params ?? {})}`
  );
}

export function createPurchaseRecord(
  body: {
    supplier_id: string;
    consumable_id?: string | null;
    asset_id?: string | null;
    location_id?: string | null;
    invoice_reference?: string;
    purchase_date: string;
    quantity: string;
    total_cost_paise: number;
    invoice_file_id?: string | null;
  },
  options?: { idempotencyKey?: string }
) {
  return apiFetch<PurchaseRecordItem>("/labops/purchase-records/", {
    method: "POST",
    body,
    headers: buildIdempotencyHeaders(options),
  });
}

export async function uploadPurchaseInvoice(params: {
  file: File;
  mimeType?: string;
  purchaseId?: string | null;
}): Promise<FileRecordItem> {
  const validated = validateLabopsUploadFile(
    params.file,
    LABOPS_PURCHASE_INVOICE_ALLOWED_EXTENSIONS
  );
  const resolvedMime = params.mimeType?.trim() || validated.mimeType;
  const presigned = await apiFetch<UploadUrlResponse>(
    "/labops/purchase-records/invoices/upload-url/",
    {
      method: "POST",
      body: {
        original_filename: params.file.name,
        mime_type: resolvedMime,
        size_bytes: params.file.size,
        purchase_id: params.purchaseId ?? null,
      },
    }
  );
  const putRes = await fetch(presigned.upload_url, {
    method: "PUT",
    headers: presigned.headers,
    body: params.file,
  });
  if (!putRes.ok) {
    throw new Error(`Object storage upload failed (${putRes.status}).`);
  }
  return apiFetch<FileRecordItem>(`/documents/${presigned.file_record_id}/confirm/`, {
    method: "POST",
  });
}

export function attachPurchaseInvoice(purchaseId: string, fileRecordId: string) {
  return apiFetch<PurchaseRecordItem>(`/labops/purchase-records/${purchaseId}/invoice/`, {
    method: "POST",
    body: { file_record_id: fileRecordId },
  });
}

export function getPurchaseInvoiceDownloadUrl(purchaseId: string) {
  return apiFetch<PurchaseInvoiceDownloadResponse>(
    `/labops/purchase-records/${purchaseId}/invoice/download-url/`
  );
}

// ---------------------------------------------------------------------------
// M4.6 Bookings & Bulk Asset Imports Client API
// ---------------------------------------------------------------------------

export function listBookings(params?: {
  page?: number;
  page_size?: number;
  resource_type?: BookingResourceType;
  status?: BookingStatus;
  laboratory_id?: string;
  asset_id?: string;
  research_project_id?: string;
  requested_by_membership_id?: string;
  starts_after?: string;
  ends_before?: string;
  impact_flagged?: boolean;
  search?: string;
}) {
  return apiFetch<PaginatedResponse<BookingRecord>>(
    `/labops/bookings/${buildQuery(params ?? {})}`
  );
}

export function getBooking(bookingId: string) {
  return apiFetch<BookingRecord>(`/labops/bookings/${bookingId}/`);
}

export function checkBookingAvailability(body: {
  resource_type: BookingResourceType;
  laboratory_id?: string | null;
  asset_id?: string | null;
  research_project_id?: string | null;
  starts_at: string;
  ends_at: string;
  exclude_booking_id?: string | null;
}) {
  return apiFetch<BookingAvailabilityResponse>("/labops/bookings/availability/", {
    method: "POST",
    body,
  });
}

export function requestBooking(
  body: {
    resource_type: BookingResourceType;
    laboratory_id?: string | null;
    asset_id?: string | null;
    research_project_id?: string | null;
    starts_at: string;
    ends_at: string;
    purpose: string;
  },
  options?: { idempotencyKey?: string }
) {
  const headers: Record<string, string> = {};
  if (options?.idempotencyKey) {
    headers["Idempotency-Key"] = options.idempotencyKey;
  }
  return apiFetch<BookingRecord>("/labops/bookings/", {
    method: "POST",
    body,
    headers,
  });
}

export function approveBooking(
  bookingId: string,
  body?: { remarks?: string; expected_updated_at?: string | null },
  options?: { idempotencyKey?: string }
) {
  const headers: Record<string, string> = {};
  if (options?.idempotencyKey) {
    headers["Idempotency-Key"] = options.idempotencyKey;
  }
  return apiFetch<BookingRecord>(`/labops/bookings/${bookingId}/approve/`, {
    method: "POST",
    body: body ?? {},
    headers,
  });
}

export function rejectBooking(
  bookingId: string,
  body?: { remarks?: string; expected_updated_at?: string | null },
  options?: { idempotencyKey?: string }
) {
  const headers: Record<string, string> = {};
  if (options?.idempotencyKey) {
    headers["Idempotency-Key"] = options.idempotencyKey;
  }
  return apiFetch<BookingRecord>(`/labops/bookings/${bookingId}/reject/`, {
    method: "POST",
    body: body ?? {},
    headers,
  });
}

export function cancelBooking(
  bookingId: string,
  body?: { remarks?: string; reason?: string; expected_updated_at?: string | null },
  options?: { idempotencyKey?: string }
) {
  const headers: Record<string, string> = {};
  if (options?.idempotencyKey) {
    headers["Idempotency-Key"] = options.idempotencyKey;
  }
  return apiFetch<BookingRecord>(`/labops/bookings/${bookingId}/cancel/`, {
    method: "POST",
    body: body ?? {},
    headers,
  });
}

export function checkInBooking(
  bookingId: string,
  body?: { remarks?: string; expected_updated_at?: string | null },
  options?: { idempotencyKey?: string }
) {
  const headers: Record<string, string> = {};
  if (options?.idempotencyKey) {
    headers["Idempotency-Key"] = options.idempotencyKey;
  }
  return apiFetch<BookingRecord>(`/labops/bookings/${bookingId}/check-in/`, {
    method: "POST",
    body: body ?? {},
    headers,
  });
}

export function completeBooking(
  bookingId: string,
  body?: { remarks?: string; expected_updated_at?: string | null },
  options?: { idempotencyKey?: string }
) {
  const headers: Record<string, string> = {};
  if (options?.idempotencyKey) {
    headers["Idempotency-Key"] = options.idempotencyKey;
  }
  return apiFetch<BookingRecord>(`/labops/bookings/${bookingId}/complete/`, {
    method: "POST",
    body: body ?? {},
    headers,
  });
}

export const LABOPS_ASSET_IMPORT_ALLOWED_EXTENSIONS = [".csv", ".xlsx"] as const;

export function getAssetImportTemplatePath(fileFormat: "csv" | "xlsx"): string {
  const base = (process.env.NEXT_PUBLIC_API_BASE_PATH ?? "/api/v1").replace(/\/+$/, "");
  return `${base}/labops/assets/imports/template/?file_format=${fileFormat}`;
}

export async function downloadAssetImportTemplate(
  fileFormat: "csv" | "xlsx"
): Promise<void> {
  const targetUrl = getAssetImportTemplatePath(fileFormat);
  let res = await fetch(targetUrl, {
    method: "GET",
    credentials: "include",
  });
  if (res.status === 401) {
    const refreshed = await refreshSessionWithCsrf();
    if (refreshed) {
      res = await fetch(targetUrl, {
        method: "GET",
        credentials: "include",
      });
    }
  }
  if (!res.ok) {
    let payload: unknown = null;
    try {
      payload = await res.json();
    } catch {
      payload = null;
    }
    if (isApiErrorEnvelope(payload)) {
      throw new LabOpsClientError(payload.error);
    }
    throw new LabOpsClientError({
      code: res.status >= 500 ? "INTERNAL_SERVER_ERROR" : "REQUEST_ERROR",
      message: "Unable to download asset import template.",
      status: res.status,
      request_id: res.headers.get("X-Request-ID") ?? "req_unknown",
      timestamp: new Date().toISOString(),
      details: {},
      field_errors: {},
    });
  }
  const blob = await res.blob();
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download =
    fileFormat === "xlsx"
      ? "labops-assets-import-template.xlsx"
      : "labops-assets-import-template.csv";
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(objectUrl);
}

export async function uploadAssetImportFile(params: {
  file: File;
  mimeType?: string;
}): Promise<FileRecordItem> {
  const validated = validateLabopsUploadFile(
    params.file,
    LABOPS_ASSET_IMPORT_ALLOWED_EXTENSIONS
  );
  const resolvedMime = params.mimeType?.trim() || validated.mimeType;
  const presigned = await apiFetch<UploadUrlResponse>(
    "/labops/assets/imports/upload-url/",
    {
      method: "POST",
      body: {
        original_filename: params.file.name,
        mime_type: resolvedMime,
        size_bytes: params.file.size,
      },
    }
  );
  const putRes = await fetch(presigned.upload_url, {
    method: "PUT",
    headers: presigned.headers,
    body: params.file,
  });
  if (!putRes.ok) {
    throw new Error(`Object storage upload failed (${putRes.status}).`);
  }
  return apiFetch<FileRecordItem>(`/documents/${presigned.file_record_id}/confirm/`, {
    method: "POST",
  });
}

export function listImportJobs(params?: {
  page?: number;
  page_size?: number;
  import_type?: string;
  status?: ImportJobStatus;
}) {
  return apiFetch<PaginatedResponse<ImportJobRecord>>(
    `/labops/assets/imports/${buildQuery(params ?? {})}`
  );
}

export function getImportJob(jobId: string) {
  return apiFetch<ImportJobRecord>(`/labops/assets/imports/${jobId}/`);
}

export function createImportJob(
  body: {
    source_file_id: string;
    import_type?: string;
    column_mapping?: Record<string, string> | null;
    run_async?: boolean;
  },
  options?: { idempotencyKey?: string }
) {
  const headers: Record<string, string> = {};
  if (options?.idempotencyKey) {
    headers["Idempotency-Key"] = options.idempotencyKey;
  }
  return apiFetch<ImportJobRecord>("/labops/assets/imports/", {
    method: "POST",
    body,
    headers,
  });
}

export function validateImportJob(
  jobId: string,
  body: { column_mapping?: Record<string, string> | null }
) {
  return apiFetch<ImportJobRecord>(`/labops/assets/imports/${jobId}/validate/`, {
    method: "POST",
    body,
  });
}

export function confirmImportJob(
  jobId: string,
  body: { skip_invalid_rows?: boolean; run_async?: boolean },
  options?: { idempotencyKey?: string }
) {
  const headers: Record<string, string> = {};
  if (options?.idempotencyKey) {
    headers["Idempotency-Key"] = options.idempotencyKey;
  }
  return apiFetch<ImportJobRecord>(`/labops/assets/imports/${jobId}/confirm/`, {
    method: "POST",
    body,
    headers,
  });
}

export function retryImportJob(
  jobId: string,
  body?: { column_mapping?: Record<string, string> | null }
) {
  return apiFetch<ImportJobRecord>(`/labops/assets/imports/${jobId}/retry/`, {
    method: "POST",
    body: body ?? {},
  });
}

export function getImportErrorReportDownloadUrl(jobId: string) {
  return apiFetch<ImportErrorDownloadResponse>(
    `/labops/assets/imports/${jobId}/error-report/download-url/`
  );
}

// ---------------------------------------------------------------------------
// M4.7 Basic Operational Dashboard Client API (AC-LAB-10, GOV-037)
// ---------------------------------------------------------------------------

function dedupeById<T extends { id: string }>(items: T[]): T[] {
  const seen = new Map<string, T>();
  for (const item of items) {
    if (!seen.has(item.id)) {
      seen.set(item.id, item);
    }
  }
  return Array.from(seen.values());
}

export async function listAllOrganizationCampuses(): Promise<CampusRecord[]> {
  const all = await fetchAllPages((page) =>
    apiFetch<PaginatedResponse<CampusRecord>>(
      `/organization/campuses/${buildQuery({ page, page_size: 100 })}`
    )
  );
  return dedupeById(all);
}

export async function listAllOrganizationDepartments(): Promise<DepartmentRecord[]> {
  const all = await fetchAllPages((page) =>
    apiFetch<PaginatedResponse<DepartmentRecord>>(
      `/organization/departments/${buildQuery({ page, page_size: 100 })}`
    )
  );
  return dedupeById(all);
}

export function getLabOpsDashboard(params: LabOpsDashboardQueryParams = {}) {
  return apiFetch<LabOpsDashboardResponse>(
    `/labops/dashboard/${buildQuery({
      campus_id: params.campus_id,
      department_id: params.department_id,
      date_from: params.date_from,
      date_to: params.date_to,
      include_retired: params.include_retired,
    })}`
  );
}
