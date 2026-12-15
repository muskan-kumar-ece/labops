/** Typed API wrappers for IndustryOps M6.2 Company Portfolio workspaces. */

import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import type { components } from "@/lib/api/generated/v1";
import type { FileRecordItem } from "@/lib/types/phase3";

export interface PaginatedResult<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export type CompanyStatus = components["schemas"]["CompanyStatusEnum"];
export type InteractionType = components["schemas"]["InteractionTypeEnum"];
export type CompanyQuotaSummary = components["schemas"]["CompanyQuota"];
export type IndustryOpsCandidateMember =
  components["schemas"]["IndustryOpsMemberCandidate"];
export type CompanyRecord = components["schemas"]["Company"];
export type CompanyCreateInput = components["schemas"]["CompanyCreateRequest"];
export type CompanyUpdateInput = components["schemas"]["PatchedCompanyUpdateRequest"];
export type CompanyContactRecord = components["schemas"]["CompanyContact"];
export type CompanyContactCreateInput =
  components["schemas"]["CompanyContactCreateRequest"];
export type CompanyContactUpdateInput =
  components["schemas"]["PatchedCompanyContactUpdateRequest"];
export type CompanyInteractionRecord = components["schemas"]["CompanyInteraction"];
export type CompanyInteractionCreateInput =
  components["schemas"]["CompanyInteractionCreateRequest"];
export type CompanyDocumentRecord = components["schemas"]["CompanyDocument"];
export type CompanyDocumentUploadUrlRequest =
  components["schemas"]["CompanyDocumentUploadUrlRequestRequest"];
export type CompanyDocumentUploadUrlResponse =
  components["schemas"]["CompanyDocumentUploadUrlResponse"];
export type CompanyDocumentAttachInput =
  components["schemas"]["CompanyDocumentAttachRequest"];
export type CompanyDocumentDownloadUrlResponse =
  components["schemas"]["CompanyDocumentDownloadUrlResponse"];

export interface IndustryOpsFormError {
  message: string;
  code?: string;
  requestId?: string;
  fieldErrors?: Record<string, string>;
}

const INDUSTRYOPS_ALLOWED_EXTENSIONS = new Set([
  ".pdf",
  ".docx",
  ".xlsx",
  ".png",
  ".jpg",
  ".jpeg",
  ".webp",
  ".csv",
  ".txt",
]);

const INDUSTRYOPS_BLOCKED_EXTENSIONS = new Set([
  ".svg",
  ".svgz",
  ".exe",
  ".dll",
  ".bat",
  ".cmd",
  ".ps1",
  ".sh",
  ".msi",
  ".html",
  ".htm",
  ".xhtml",
  ".js",
  ".mjs",
  ".cjs",
  ".php",
  ".jsp",
  ".asp",
  ".aspx",
  ".py",
  ".pl",
  ".rb",
  ".vbs",
]);

const EXT_TO_MIME: Record<string, string> = {
  ".pdf": "application/pdf",
  ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".csv": "text/csv",
  ".txt": "text/plain",
};

const MAX_INDUSTRYOPS_UPLOAD_BYTES = 25 * 1024 * 1024;

export function createIndustryOpsIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `ind-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function buildOptionalIdempotencyHeaders(
  idempotencyKey?: string
): Record<string, string> | undefined {
  const clean = idempotencyKey?.trim();
  if (!clean) {
    return undefined;
  }
  return { "Idempotency-Key": clean };
}

export function toIndustryOpsFormError(
  err: unknown,
  fallback: string
): IndustryOpsFormError {
  if (err instanceof LabOpsClientError) {
    const fieldErrors: Record<string, string> = {};
    for (const [field, items] of Object.entries(err.fieldErrors ?? {})) {
      const first = items?.[0]?.message;
      if (first) {
        fieldErrors[field] = first;
      }
    }
    return {
      message: err.message,
      code: err.code,
      requestId: err.requestId,
      fieldErrors: Object.keys(fieldErrors).length > 0 ? fieldErrors : undefined,
    };
  }
  if (err instanceof Error) {
    return { message: err.message };
  }
  return { message: fallback };
}

export function validateIndustryOpsDocumentFile(
  file: File
): { mimeType: string } | { error: string } {
  const dotIdx = file.name.lastIndexOf(".");
  const ext = dotIdx >= 0 ? file.name.slice(dotIdx).toLowerCase() : "";
  if (
    !ext ||
    INDUSTRYOPS_BLOCKED_EXTENSIONS.has(ext) ||
    !INDUSTRYOPS_ALLOWED_EXTENSIONS.has(ext)
  ) {
    return {
      error: `Unsupported or blocked file type '${ext || "unknown"}'. Allowed: PDF, DOCX, XLSX, PNG, JPG, WEBP, CSV, TXT.`,
    };
  }
  if (file.size <= 0 || file.size > MAX_INDUSTRYOPS_UPLOAD_BYTES) {
    return { error: "File size must be between 1 byte and 25 MB." };
  }
  return {
    mimeType: file.type.trim() || EXT_TO_MIME[ext] || "application/octet-stream",
  };
}

function buildQuery(
  params: Record<string, string | number | boolean | undefined>
): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== "") {
      sp.set(k, String(v));
    }
  }
  const encoded = sp.toString();
  return encoded ? `?${encoded}` : "";
}

export function getCompanyQuota(): Promise<CompanyQuotaSummary> {
  return apiFetch<CompanyQuotaSummary>("/industryops/companies/quota/");
}

export function listIndustryOpsCandidateMembers(
  params: {
    search?: string;
    page?: number;
    page_size?: number;
  } = {}
): Promise<PaginatedResult<IndustryOpsCandidateMember>> {
  const qs = buildQuery({
    search: params.search,
    page: params.page,
    page_size: params.page_size,
  });
  return apiFetch<PaginatedResult<IndustryOpsCandidateMember>>(
    `/industryops/members/${qs}`
  );
}

export function listCompanies(
  params: {
    page?: number;
    page_size?: number;
    status?: CompanyStatus | "";
    industry_sector?: string;
    owner_membership_id?: string;
    search?: string;
  } = {}
): Promise<PaginatedResult<CompanyRecord>> {
  const qs = buildQuery({
    page: params.page,
    page_size: params.page_size,
    status: params.status || undefined,
    industry_sector: params.industry_sector,
    owner_membership_id: params.owner_membership_id,
    search: params.search,
  });
  return apiFetch<PaginatedResult<CompanyRecord>>(`/industryops/companies/${qs}`);
}

export function getCompany(companyId: string): Promise<CompanyRecord> {
  return apiFetch<CompanyRecord>(`/industryops/companies/${companyId}/`);
}

export function createCompany(
  payload: CompanyCreateInput,
  options?: { idempotencyKey?: string }
): Promise<CompanyRecord> {
  return apiFetch<CompanyRecord>("/industryops/companies/", {
    method: "POST",
    body: payload,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function updateCompany(
  companyId: string,
  payload: CompanyUpdateInput
): Promise<CompanyRecord> {
  return apiFetch<CompanyRecord>(`/industryops/companies/${companyId}/`, {
    method: "PATCH",
    body: payload,
  });
}

export function listCompanyContacts(
  companyId: string,
  params: {
    page?: number;
    page_size?: number;
    is_active?: boolean;
    search?: string;
  } = {}
): Promise<PaginatedResult<CompanyContactRecord>> {
  const qs = buildQuery({
    page: params.page,
    page_size: params.page_size,
    is_active: params.is_active,
    search: params.search,
  });
  return apiFetch<PaginatedResult<CompanyContactRecord>>(
    `/industryops/companies/${companyId}/contacts/${qs}`
  );
}

export function createCompanyContact(
  companyId: string,
  payload: CompanyContactCreateInput,
  options?: { idempotencyKey?: string }
): Promise<CompanyContactRecord> {
  return apiFetch<CompanyContactRecord>(`/industryops/companies/${companyId}/contacts/`, {
    method: "POST",
    body: payload,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function updateCompanyContact(
  companyId: string,
  contactId: string,
  payload: CompanyContactUpdateInput
): Promise<CompanyContactRecord> {
  return apiFetch<CompanyContactRecord>(
    `/industryops/companies/${companyId}/contacts/${contactId}/`,
    {
      method: "PATCH",
      body: payload,
    }
  );
}

export function listCompanyInteractions(
  companyId: string,
  params: {
    page?: number;
    page_size?: number;
    interaction_type?: InteractionType | "";
    contact_id?: string;
    search?: string;
  } = {}
): Promise<PaginatedResult<CompanyInteractionRecord>> {
  const qs = buildQuery({
    page: params.page,
    page_size: params.page_size,
    interaction_type: params.interaction_type || undefined,
    contact_id: params.contact_id,
    search: params.search,
  });
  return apiFetch<PaginatedResult<CompanyInteractionRecord>>(
    `/industryops/companies/${companyId}/interactions/${qs}`
  );
}

export function logCompanyInteraction(
  companyId: string,
  payload: CompanyInteractionCreateInput,
  options?: { idempotencyKey?: string }
): Promise<CompanyInteractionRecord> {
  return apiFetch<CompanyInteractionRecord>(
    `/industryops/companies/${companyId}/interactions/`,
    {
      method: "POST",
      body: payload,
      headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
    }
  );
}

export function listCompanyDocuments(
  companyId: string,
  params: {
    page?: number;
    page_size?: number;
    mou_id?: string;
    sponsored_project_id?: string;
  } = {}
): Promise<PaginatedResult<CompanyDocumentRecord>> {
  const qs = buildQuery({
    page: params.page,
    page_size: params.page_size,
    mou_id: params.mou_id,
    sponsored_project_id: params.sponsored_project_id,
  });
  return apiFetch<PaginatedResult<CompanyDocumentRecord>>(
    `/industryops/companies/${companyId}/documents/${qs}`
  );
}

export function requestCompanyDocumentUploadUrl(
  companyId: string,
  payload: CompanyDocumentUploadUrlRequest
): Promise<CompanyDocumentUploadUrlResponse> {
  return apiFetch<CompanyDocumentUploadUrlResponse>(
    `/industryops/companies/${companyId}/documents/upload-url/`,
    {
      method: "POST",
      body: payload,
    }
  );
}

export function attachCompanyDocument(
  companyId: string,
  payload: CompanyDocumentAttachInput,
  options?: { idempotencyKey?: string }
): Promise<CompanyDocumentRecord> {
  return apiFetch<CompanyDocumentRecord>(
    `/industryops/companies/${companyId}/documents/`,
    {
      method: "POST",
      body: payload,
      headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
    }
  );
}

export async function uploadAndAttachCompanyDocument(params: {
  companyId: string;
  file: File;
  title: string;
  idempotencyKey?: string;
  onPhaseChange?: (phase: string) => void;
}): Promise<CompanyDocumentRecord> {
  const checked = validateIndustryOpsDocumentFile(params.file);
  if ("error" in checked) {
    throw new Error(checked.error);
  }
  params.onPhaseChange?.("Requesting private upload slot...");
  const presign = await requestCompanyDocumentUploadUrl(params.companyId, {
    original_filename: params.file.name,
    mime_type: checked.mimeType,
    size_bytes: params.file.size,
  });

  params.onPhaseChange?.("Uploading encrypted object to private storage...");
  const putRes = await fetch(presign.upload_url, {
    method: "PUT",
    headers: presign.headers,
    body: params.file,
  });
  if (!putRes.ok) {
    throw new Error(`Object storage upload failed (${putRes.status}).`);
  }

  params.onPhaseChange?.("Confirming magic bytes and antivirus scan...");
  await apiFetch<FileRecordItem>(`/documents/${presign.file_record_id}/confirm/`, {
    method: "POST",
    body: {},
  });

  params.onPhaseChange?.("Linking document to partner company...");
  return attachCompanyDocument(
    params.companyId,
    {
      file_record_id: presign.file_record_id,
      title: params.title.trim(),
    },
    { idempotencyKey: params.idempotencyKey }
  );
}

export function getCompanyDocumentDownloadUrl(
  companyId: string,
  documentId: string
): Promise<CompanyDocumentDownloadUrlResponse> {
  return apiFetch<CompanyDocumentDownloadUrlResponse>(
    `/industryops/companies/${companyId}/documents/${documentId}/download-url/`
  );
}
