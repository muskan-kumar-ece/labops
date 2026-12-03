/** Typed client API wrappers for LabOps M4.3 Laboratory & Asset Operations. */

import { apiFetch } from "@/lib/api/client";
import { PaginatedResponse } from "@/lib/auth/types";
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
  LaboratoryMutationResponse,
  LaboratoryRecord,
  LaboratoryStatus,
  LaboratoryTypeRecord,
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
