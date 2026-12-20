/** Typed API wrappers for IndustryOps M6.2 Company Portfolio workspaces. */

import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import type { components } from "@/lib/api/generated/v1";
import {
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
} from "@/lib/api/labops";
import type { CampusRecord, DepartmentRecord } from "@/lib/auth/types";
import type { FileRecordItem } from "@/lib/types/phase3";

export interface PaginatedResult<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export type CompanyStatus = components["schemas"]["CompanyStatusEnum"];
export type InteractionType = components["schemas"]["InteractionTypeEnum"];
export type MouStatus = components["schemas"]["MouStatusEnum"];
export type MouRenewalStatus = components["schemas"]["MouRenewalStatusEnum"];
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

export type MouAgreementRecord = components["schemas"]["MouAgreement"];
export type MouCreateRequestPayload = components["schemas"]["MouCreateRequest"];
export type MouUpdateInput = Omit<
  components["schemas"]["PatchedMouUpdateRequest"],
  "remarks"
> & {
  remarks?: string;
};
export type MouRenewRequestPayload = components["schemas"]["MouRenewRequest"];
export type MouRenewResponse = components["schemas"]["MouRenewResponse"];
export type MouStatusHistoryRecord = components["schemas"]["MouStatusHistory"];
export type MouSignedDocumentUploadUrlRequest =
  components["schemas"]["MouSignedDocumentUploadUrlRequestRequest"];
export type MouSignedDocumentDownloadUrlResponse =
  components["schemas"]["MouSignedDocumentDownloadUrlResponse"];

export type InternshipSourceChannel =
  components["schemas"]["InternshipSourceChannelEnum"];
export type InternshipOpportunityStatus =
  components["schemas"]["InternshipOpportunityStatusEnum"];
export type InternshipApplicationStatus =
  components["schemas"]["InternshipApplicationStatusEnum"];
export type StudentInternshipStatus =
  components["schemas"]["StudentInternshipStatusEnum"];
export type IndustryOpsStudentSelectorRecord =
  components["schemas"]["IndustryOpsStudentSelector"];
export type InternshipOpportunityRecord = components["schemas"]["InternshipOpportunity"];
export type InternshipOpportunityCreatePayload =
  components["schemas"]["InternshipOpportunityCreateRequest"];
export type InternshipOpportunityCreateInput = Omit<
  InternshipOpportunityCreatePayload,
  "description" | "openings_count" | "status"
> & {
  description?: string;
  openings_count?: number;
  status?: InternshipOpportunityStatus;
};
export type InternshipOpportunityUpdateInput =
  components["schemas"]["PatchedInternshipOpportunityUpdateRequest"];
export type InternshipApplicationRecord = components["schemas"]["InternshipApplication"];
export type InternshipApplicationCreateInput =
  components["schemas"]["InternshipApplicationCreateRequest"];
export type InternshipApplicationUpdateInput =
  components["schemas"]["PatchedInternshipApplicationUpdateRequest"];
export type StudentInternshipRecord = components["schemas"]["StudentInternship"];
export type StudentInternshipCreateInput =
  components["schemas"]["StudentInternshipCreateRequest"];
export type StudentInternshipUpdateInput =
  components["schemas"]["PatchedStudentInternshipUpdateRequest"];
export type InternshipCertificateUploadUrlRequest =
  components["schemas"]["InternshipCertificateUploadUrlRequestRequest"];
export type InternshipCertificateDownloadUrlResponse =
  components["schemas"]["InternshipCertificateDownloadUrlResponse"];

export type CompanyOptionRecord = components["schemas"]["CompanyOption"];
export type IndustryVisitStatus = components["schemas"]["IndustryVisitStatusEnum"];
export type IndustryOpsVisitRecord = components["schemas"]["IndustryOpsVisit"];
export type IndustryOpsVisitCreatePayload =
  components["schemas"]["IndustryOpsVisitCreateRequest"];
export type IndustryOpsVisitCreateInput = Omit<
  IndustryOpsVisitCreatePayload,
  "participant_count" | "summary" | "status"
> & {
  participant_count?: number;
  summary?: string;
  status?: IndustryVisitStatus;
};
export type IndustryOpsVisitUpdateInput =
  components["schemas"]["PatchedIndustryOpsVisitUpdateRequest"];

export type ExpertSessionStatus = components["schemas"]["ExpertSessionStatusEnum"];
export type ExpertSessionRecord = components["schemas"]["ExpertSession"];
export type ExpertSessionCreatePayload =
  components["schemas"]["ExpertSessionCreateRequest"];
export type ExpertSessionCreateInput = Omit<
  ExpertSessionCreatePayload,
  "speaker_designation" | "attendee_count" | "status"
> & {
  speaker_designation?: string;
  attendee_count?: number | null;
  status?: ExpertSessionStatus;
};
export type ExpertSessionUpdateInput =
  components["schemas"]["PatchedExpertSessionUpdateRequest"];

export type ResearchProjectType = components["schemas"]["ResearchProjectTypeEnum"];
export type ResearchProjectStatus = components["schemas"]["ResearchProjectStatusEnum"];
export type IncubationStage = components["schemas"]["IncubationStageEnum"];

export type SponsoredProjectStatus = components["schemas"]["SponsoredProjectStatusEnum"];
export type SponsoredProjectLinkedResearchSummary =
  components["schemas"]["SponsoredProjectLinkedResearchSummary"];
export type SponsoredProjectSowSummary =
  components["schemas"]["SponsoredProjectSowSummary"];
export type SponsoredProjectRecord = components["schemas"]["SponsoredProject"];
export type SponsorableResearchProjectOptionRecord =
  components["schemas"]["SponsorableResearchProjectOption"];
export type InlineResearchProjectInnovationInput =
  components["schemas"]["InlineResearchProjectInnovationCreateRequest"];
export type InlineResearchProjectCreatePayload =
  components["schemas"]["InlineResearchProjectCreateRequest"];
export type InlineResearchProjectCreateInput = Omit<
  InlineResearchProjectCreatePayload,
  "description" | "initial_status" | "innovation"
> & {
  description?: string;
  initial_status?: ResearchProjectStatus;
  innovation?: Partial<InlineResearchProjectInnovationInput> | null;
};
export type SponsoredProjectCreatePayload =
  components["schemas"]["SponsoredProjectCreateRequest"];
export type SponsoredProjectCreateInput = Omit<
  SponsoredProjectCreatePayload,
  "status" | "create_research_project"
> & {
  status?: SponsoredProjectStatus;
  create_research_project?: InlineResearchProjectCreateInput | null;
};
export type SponsoredProjectUpdateInput =
  components["schemas"]["PatchedSponsoredProjectUpdateRequest"];
export type SponsoredProjectSowUploadUrlRequest =
  components["schemas"]["SponsoredProjectSowUploadUrlRequestRequest"];
export type SponsoredProjectSowConfirmRequest =
  components["schemas"]["SponsoredProjectSowConfirmRequestRequest"];
export type SponsoredProjectSowConfirmResponse =
  components["schemas"]["SponsoredProjectSowConfirmResponse"];
export type SponsoredProjectSowDownloadUrlResponse =
  components["schemas"]["SponsoredProjectSowDownloadUrlResponse"];

export type IndustryOpsDashboardResponse =
  components["schemas"]["IndustryOpsDashboardResponse"];

export interface IndustryOpsDashboardParams {
  campus_id?: string;
  department_id?: string;
  date_from?: string;
  date_to?: string;
  industry_sector?: string;
}

export type CollaborationOutcomeType = components["schemas"]["OutcomeTypeEnum"];
export type OutcomeSponsoredProjectSummary =
  components["schemas"]["OutcomeSponsoredProjectSummary"];
export type OutcomePublicationSummary =
  components["schemas"]["OutcomePublicationSummary"];
export type OutcomePatentSummary = components["schemas"]["OutcomePatentSummary"];
export type CollaborationOutcomeRecord = components["schemas"]["CollaborationOutcome"];
export type CollaborationOutcomeCreatePayload =
  components["schemas"]["CollaborationOutcomeCreateRequest"];
export type CollaborationOutcomeCreateInput = Omit<
  CollaborationOutcomeCreatePayload,
  "description"
> & {
  description?: string;
};
export type CollaborationOutcomeUpdateInput =
  components["schemas"]["PatchedCollaborationOutcomeUpdateRequest"];

export type MouCreateInput = Omit<
  MouCreateRequestPayload,
  "scope_summary" | "renewal_status" | "status" | "remarks"
> & {
  scope_summary?: string;
  renewal_status?: MouRenewalStatus;
  status?: MouStatus;
  remarks?: string;
};

export type MouRenewInput = Omit<MouRenewRequestPayload, "remarks"> & {
  remarks?: string;
};

export type { CampusRecord, DepartmentRecord };

export interface IndustryOpsFormError {
  message: string;
  code?: string;
  status?: number;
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
      status: err.status,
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

export function formatCompanyOptionLabel(
  company: Pick<CompanyOptionRecord, "name" | "city" | "status">
): string {
  return `${company.name}${company.city ? ` — ${company.city}` : ""} (${company.status})`;
}

export function formatCandidateMemberLabel(
  member: Pick<IndustryOpsCandidateMember, "full_name" | "employee_code">
): string {
  return `${member.full_name}${member.employee_code ? ` (${member.employee_code})` : ""}`;
}

export function listCompanyOptions(
  params: {
    search?: string;
    page?: number;
    page_size?: number;
  } = {}
): Promise<PaginatedResult<CompanyOptionRecord>> {
  const qs = buildQuery({
    search: params.search,
    page: params.page,
    page_size: params.page_size,
  });
  return apiFetch<PaginatedResult<CompanyOptionRecord>>(
    `/industryops/companies/options/${qs}`
  );
}

export function listIndustryOpsCandidateMembers(
  params: {
    campus_id?: string;
    department_id?: string;
    search?: string;
    page?: number;
    page_size?: number;
  } = {}
): Promise<PaginatedResult<IndustryOpsCandidateMember>> {
  const qs = buildQuery({
    campus_id: params.campus_id,
    department_id: params.department_id,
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
  } = {}
): Promise<PaginatedResult<CompanyDocumentRecord>> {
  const qs = buildQuery({
    page: params.page,
    page_size: params.page_size,
    mou_id: params.mou_id,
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

export function listIndustryOpsCampuses(): Promise<CampusRecord[]> {
  return listAllOrganizationCampuses();
}

export function listIndustryOpsDepartments(): Promise<DepartmentRecord[]> {
  return listAllOrganizationDepartments();
}

function validatePdfOnlyFile(
  file: File,
  messages: {
    extension: string;
    mime: (received: string) => string;
    size: string;
  }
): { mimeType: "application/pdf" } | { error: string } {
  const dotIdx = file.name.lastIndexOf(".");
  const ext = dotIdx >= 0 ? file.name.slice(dotIdx).toLowerCase() : "";
  if (ext !== ".pdf") {
    return { error: messages.extension };
  }
  const normalizedMime = file.type.split(";")[0]?.trim().toLowerCase() ?? "";
  if (normalizedMime && normalizedMime !== "application/pdf") {
    return { error: messages.mime(normalizedMime) };
  }
  if (file.size <= 0 || file.size > MAX_INDUSTRYOPS_UPLOAD_BYTES) {
    return { error: messages.size };
  }
  return { mimeType: "application/pdf" };
}

export function validateMouSignedPdfFile(
  file: File
): { mimeType: "application/pdf" } | { error: string } {
  return validatePdfOnlyFile(file, {
    extension: `Signed MoU agreements must be PDF files (.pdf extension). Selected '${file.name}'.`,
    mime: (received) =>
      `Signed MoU agreements must use application/pdf MIME type (received '${received}').`,
    size: "Signed MoU PDF size must be between 1 byte and 25 MB.",
  });
}

export function listMous(
  params: {
    page?: number;
    page_size?: number;
    status?: MouStatus;
    company_id?: string;
    campus_id?: string;
    department_id?: string;
    search?: string;
  } = {}
): Promise<PaginatedResult<MouAgreementRecord>> {
  const qs = buildQuery({
    page: params.page,
    page_size: params.page_size,
    status: params.status,
    company_id: params.company_id,
    campus_id: params.campus_id,
    department_id: params.department_id,
    search: params.search,
  });
  return apiFetch<PaginatedResult<MouAgreementRecord>>(`/industryops/mous/${qs}`);
}

export function listExpiringMous(
  params: {
    days?: number;
    page?: number;
    page_size?: number;
  } = {}
): Promise<PaginatedResult<MouAgreementRecord>> {
  const qs = buildQuery({
    days: params.days,
    page: params.page,
    page_size: params.page_size,
  });
  return apiFetch<PaginatedResult<MouAgreementRecord>>(
    `/industryops/mous/expiring/${qs}`
  );
}

export function getMou(mouId: string): Promise<MouAgreementRecord> {
  return apiFetch<MouAgreementRecord>(`/industryops/mous/${mouId}/`);
}

export function createMou(
  payload: MouCreateInput,
  options?: { idempotencyKey?: string }
): Promise<MouAgreementRecord> {
  const body: MouCreateRequestPayload = {
    company_id: payload.company_id,
    campus_id: payload.campus_id ?? null,
    department_id: payload.department_id ?? null,
    reference_number: payload.reference_number,
    title: payload.title,
    scope_summary: payload.scope_summary ?? "",
    start_date: payload.start_date,
    end_date: payload.end_date ?? null,
    renewal_status: payload.renewal_status ?? "NOT_STARTED",
    status: payload.status ?? "DRAFT",
    signed_document_id: payload.signed_document_id ?? null,
    remarks: payload.remarks ?? "",
  };
  return apiFetch<MouAgreementRecord>("/industryops/mous/", {
    method: "POST",
    body,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function updateMou(
  mouId: string,
  payload: MouUpdateInput
): Promise<MouAgreementRecord> {
  return apiFetch<MouAgreementRecord>(`/industryops/mous/${mouId}/`, {
    method: "PATCH",
    body: payload,
  });
}

export function renewMou(
  mouId: string,
  payload: MouRenewInput,
  options?: { idempotencyKey?: string }
): Promise<MouRenewResponse> {
  const body: MouRenewRequestPayload = {
    ...payload,
    remarks: payload.remarks ?? "",
  };
  return apiFetch<MouRenewResponse>(`/industryops/mous/${mouId}/renew/`, {
    method: "POST",
    body,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function listMouStatusHistory(
  mouId: string,
  params: { page?: number; page_size?: number } = {}
): Promise<PaginatedResult<MouStatusHistoryRecord>> {
  const qs = buildQuery({
    page: params.page,
    page_size: params.page_size,
  });
  return apiFetch<PaginatedResult<MouStatusHistoryRecord>>(
    `/industryops/mous/${mouId}/history/${qs}`
  );
}

export function requestMouSignedDocumentUploadUrl(
  mouId: string,
  payload: MouSignedDocumentUploadUrlRequest
): Promise<CompanyDocumentUploadUrlResponse> {
  return apiFetch<CompanyDocumentUploadUrlResponse>(
    `/industryops/mous/${mouId}/signed-document/upload-url/`,
    {
      method: "POST",
      body: payload,
    }
  );
}

export async function uploadAndLinkMouSignedPdf(params: {
  mouId: string;
  file: File;
  expectedUpdatedAt?: string | null;
  remarks?: string;
  activate?: boolean;
  onPhaseChange?: (phase: string) => void;
}): Promise<MouAgreementRecord> {
  const checked = validateMouSignedPdfFile(params.file);
  if ("error" in checked) {
    throw new Error(checked.error);
  }
  params.onPhaseChange?.("Requesting PDF upload slot...");
  const presign = await requestMouSignedDocumentUploadUrl(params.mouId, {
    original_filename: params.file.name,
    mime_type: checked.mimeType,
    size_bytes: params.file.size,
  });

  params.onPhaseChange?.("Uploading signed PDF to private storage...");
  const putRes = await fetch(presign.upload_url, {
    method: "PUT",
    headers: presign.headers,
    body: params.file,
  });
  if (!putRes.ok) {
    throw new Error(`Object storage upload failed (${putRes.status}).`);
  }

  params.onPhaseChange?.("Verifying PDF magic bytes and antivirus scan...");
  await apiFetch<FileRecordItem>(`/documents/${presign.file_record_id}/confirm/`, {
    method: "POST",
    body: {},
  });

  params.onPhaseChange?.(
    params.activate
      ? "Linking signed PDF and activating MoU..."
      : "Linking signed PDF to MoU..."
  );
  const updatePayload: MouUpdateInput = {
    signed_document_id: presign.file_record_id,
    remarks: params.remarks ?? "",
  };
  if (params.activate) {
    updatePayload.status = "ACTIVE";
  }
  if (params.expectedUpdatedAt) {
    updatePayload.expected_updated_at = params.expectedUpdatedAt;
  }
  return updateMou(params.mouId, updatePayload);
}

export function getMouSignedDocumentDownloadUrl(
  mouId: string
): Promise<MouSignedDocumentDownloadUrlResponse> {
  return apiFetch<MouSignedDocumentDownloadUrlResponse>(
    `/industryops/mous/${mouId}/signed-document/download-url/`
  );
}

// ---------------------------------------------------------------------------
// M6.4: Internships, Restricted Student Selector, Applications & Certificates
// ---------------------------------------------------------------------------

export function validateInternshipCertificatePdfFile(
  file: File
): { mimeType: "application/pdf" } | { error: string } {
  return validatePdfOnlyFile(file, {
    extension: "Internship completion certificates must be PDF files (.pdf extension).",
    mime: () =>
      "Internship completion certificates must carry the application/pdf MIME type.",
    size: "Certificate PDF size must be between 1 byte and 25 MB.",
  });
}

export function listIndustryOpsStudents(
  params: {
    campus_id?: string;
    department_id?: string;
    graduation_year?: number;
    status?: string;
    search?: string;
    page?: number;
    page_size?: number;
  } = {}
): Promise<PaginatedResult<IndustryOpsStudentSelectorRecord>> {
  const qs = buildQuery({
    campus_id: params.campus_id,
    department_id: params.department_id,
    graduation_year: params.graduation_year,
    status: params.status,
    search: params.search,
    page: params.page,
    page_size: params.page_size,
  });
  return apiFetch<PaginatedResult<IndustryOpsStudentSelectorRecord>>(
    `/industryops/students/${qs}`
  );
}

export function listInternshipOpportunities(
  params: {
    company_id?: string;
    status?: InternshipOpportunityStatus;
    department_id?: string;
    search?: string;
    page?: number;
    page_size?: number;
  } = {}
): Promise<PaginatedResult<InternshipOpportunityRecord>> {
  const qs = buildQuery({
    company_id: params.company_id,
    status: params.status,
    department_id: params.department_id,
    search: params.search,
    page: params.page,
    page_size: params.page_size,
  });
  return apiFetch<PaginatedResult<InternshipOpportunityRecord>>(
    `/industryops/internships/${qs}`
  );
}

export function getInternshipOpportunity(
  opportunityId: string
): Promise<InternshipOpportunityRecord> {
  return apiFetch<InternshipOpportunityRecord>(
    `/industryops/internships/${opportunityId}/`
  );
}

export function createInternshipOpportunity(
  payload: InternshipOpportunityCreateInput,
  options?: { idempotencyKey?: string }
): Promise<InternshipOpportunityRecord> {
  return apiFetch<InternshipOpportunityRecord>("/industryops/internships/", {
    method: "POST",
    body: {
      description: "",
      openings_count: 1,
      status: "OPEN",
      ...payload,
    },
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function updateInternshipOpportunity(
  opportunityId: string,
  payload: InternshipOpportunityUpdateInput
): Promise<InternshipOpportunityRecord> {
  return apiFetch<InternshipOpportunityRecord>(
    `/industryops/internships/${opportunityId}/`,
    {
      method: "PATCH",
      body: payload,
    }
  );
}

export function listInternshipApplications(
  params: {
    opportunity_id?: string;
    company_id?: string;
    status?: InternshipApplicationStatus;
    department_id?: string;
    page?: number;
    page_size?: number;
  } = {}
): Promise<PaginatedResult<InternshipApplicationRecord>> {
  const qs = buildQuery({
    opportunity_id: params.opportunity_id,
    company_id: params.company_id,
    status: params.status,
    department_id: params.department_id,
    page: params.page,
    page_size: params.page_size,
  });
  return apiFetch<PaginatedResult<InternshipApplicationRecord>>(
    `/industryops/internship-applications/${qs}`
  );
}

export function createInternshipApplication(
  payload: InternshipApplicationCreateInput,
  options?: { idempotencyKey?: string }
): Promise<InternshipApplicationRecord> {
  return apiFetch<InternshipApplicationRecord>("/industryops/internship-applications/", {
    method: "POST",
    body: payload,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function updateInternshipApplication(
  applicationId: string,
  payload: InternshipApplicationUpdateInput
): Promise<InternshipApplicationRecord> {
  return apiFetch<InternshipApplicationRecord>(
    `/industryops/internship-applications/${applicationId}/`,
    {
      method: "PATCH",
      body: payload,
    }
  );
}

export function listStudentInternships(
  params: {
    company_id?: string;
    opportunity_id?: string;
    status?: StudentInternshipStatus;
    department_id?: string;
    converted_to_full_time?: boolean;
    page?: number;
    page_size?: number;
  } = {}
): Promise<PaginatedResult<StudentInternshipRecord>> {
  const qs = buildQuery({
    company_id: params.company_id,
    opportunity_id: params.opportunity_id,
    status: params.status,
    department_id: params.department_id,
    converted_to_full_time: params.converted_to_full_time,
    page: params.page,
    page_size: params.page_size,
  });
  return apiFetch<PaginatedResult<StudentInternshipRecord>>(
    `/industryops/student-internships/${qs}`
  );
}

export function createStudentInternship(
  payload: StudentInternshipCreateInput,
  options?: { idempotencyKey?: string }
): Promise<StudentInternshipRecord> {
  return apiFetch<StudentInternshipRecord>("/industryops/student-internships/", {
    method: "POST",
    body: payload,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function updateStudentInternship(
  internshipId: string,
  payload: StudentInternshipUpdateInput
): Promise<StudentInternshipRecord> {
  return apiFetch<StudentInternshipRecord>(
    `/industryops/student-internships/${internshipId}/`,
    {
      method: "PATCH",
      body: payload,
    }
  );
}

export function requestInternshipCertificateUploadUrl(
  internshipId: string,
  payload: InternshipCertificateUploadUrlRequest
): Promise<CompanyDocumentUploadUrlResponse> {
  return apiFetch<CompanyDocumentUploadUrlResponse>(
    `/industryops/student-internships/${internshipId}/certificate/upload-url/`,
    {
      method: "POST",
      body: payload,
    }
  );
}

export async function uploadAndLinkInternshipCertificatePdf(params: {
  internshipId: string;
  file: File;
  expectedUpdatedAt?: string | null;
  onPhaseChange?: (phase: string) => void;
}): Promise<StudentInternshipRecord> {
  const checked = validateInternshipCertificatePdfFile(params.file);
  if ("error" in checked) {
    throw new Error(checked.error);
  }
  params.onPhaseChange?.("Requesting certificate PDF upload slot...");
  const presign = await requestInternshipCertificateUploadUrl(params.internshipId, {
    original_filename: params.file.name,
    mime_type: checked.mimeType,
    size_bytes: params.file.size,
  });

  params.onPhaseChange?.("Uploading certificate PDF to private storage...");
  const putRes = await fetch(presign.upload_url, {
    method: "PUT",
    headers: presign.headers,
    body: params.file,
  });
  if (!putRes.ok) {
    throw new Error(`Object storage upload failed (${putRes.status}).`);
  }

  params.onPhaseChange?.("Verifying PDF structure and antivirus scan...");
  await apiFetch<FileRecordItem>(`/documents/${presign.file_record_id}/confirm/`, {
    method: "POST",
    body: {},
  });

  params.onPhaseChange?.("Linking certificate PDF to placement record...");
  const updatePayload: StudentInternshipUpdateInput = {
    certificate_file_id: presign.file_record_id,
  };
  if (params.expectedUpdatedAt) {
    updatePayload.expected_updated_at = params.expectedUpdatedAt;
  }
  return updateStudentInternship(params.internshipId, updatePayload);
}

export function getInternshipCertificateDownloadUrl(
  internshipId: string
): Promise<InternshipCertificateDownloadUrlResponse> {
  return apiFetch<InternshipCertificateDownloadUrlResponse>(
    `/industryops/student-internships/${internshipId}/certificate/download-url/`
  );
}

// ---------------------------------------------------------------------------
// M6.5: Industry Visits & Expert Sessions
// ---------------------------------------------------------------------------

export function listVisits(
  params: {
    company_id?: string;
    department_id?: string;
    campus_id?: string;
    status?: IndustryVisitStatus | "";
    date_from?: string;
    date_to?: string;
    search?: string;
    page?: number;
    page_size?: number;
  } = {}
): Promise<PaginatedResult<IndustryOpsVisitRecord>> {
  const qs = buildQuery({
    company_id: params.company_id,
    department_id: params.department_id,
    campus_id: params.campus_id,
    status: params.status || undefined,
    date_from: params.date_from,
    date_to: params.date_to,
    search: params.search,
    page: params.page,
    page_size: params.page_size,
  });
  return apiFetch<PaginatedResult<IndustryOpsVisitRecord>>(`/industryops/visits/${qs}`);
}

export function getVisit(visitId: string): Promise<IndustryOpsVisitRecord> {
  return apiFetch<IndustryOpsVisitRecord>(`/industryops/visits/${visitId}/`);
}

export function createVisit(
  payload: IndustryOpsVisitCreateInput,
  options?: { idempotencyKey?: string }
): Promise<IndustryOpsVisitRecord> {
  return apiFetch<IndustryOpsVisitRecord>("/industryops/visits/", {
    method: "POST",
    body: {
      participant_count: 1,
      summary: "",
      status: "PLANNED",
      ...payload,
    },
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function updateVisit(
  visitId: string,
  payload: IndustryOpsVisitUpdateInput
): Promise<IndustryOpsVisitRecord> {
  return apiFetch<IndustryOpsVisitRecord>(`/industryops/visits/${visitId}/`, {
    method: "PATCH",
    body: payload,
  });
}

export function listExpertSessions(
  params: {
    company_id?: string;
    department_id?: string;
    campus_id?: string;
    status?: ExpertSessionStatus | "";
    date_from?: string;
    date_to?: string;
    search?: string;
    page?: number;
    page_size?: number;
  } = {}
): Promise<PaginatedResult<ExpertSessionRecord>> {
  const qs = buildQuery({
    company_id: params.company_id,
    department_id: params.department_id,
    campus_id: params.campus_id,
    status: params.status || undefined,
    date_from: params.date_from,
    date_to: params.date_to,
    search: params.search,
    page: params.page,
    page_size: params.page_size,
  });
  return apiFetch<PaginatedResult<ExpertSessionRecord>>(
    `/industryops/expert-sessions/${qs}`
  );
}

export function getExpertSession(sessionId: string): Promise<ExpertSessionRecord> {
  return apiFetch<ExpertSessionRecord>(`/industryops/expert-sessions/${sessionId}/`);
}

export function createExpertSession(
  payload: ExpertSessionCreateInput,
  options?: { idempotencyKey?: string }
): Promise<ExpertSessionRecord> {
  const body: Record<string, unknown> = {
    speaker_designation: "",
    status: "SCHEDULED",
    ...payload,
  };
  if (payload.attendee_count === undefined) {
    delete body.attendee_count;
  }
  return apiFetch<ExpertSessionRecord>("/industryops/expert-sessions/", {
    method: "POST",
    body,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function updateExpertSession(
  sessionId: string,
  payload: ExpertSessionUpdateInput
): Promise<ExpertSessionRecord> {
  return apiFetch<ExpertSessionRecord>(`/industryops/expert-sessions/${sessionId}/`, {
    method: "PATCH",
    body: payload,
  });
}

// ---------------------------------------------------------------------------
// M6.6 Stage 2C: Sponsored Projects, Isolated SOW PDFs & Collaboration Outcomes
// ---------------------------------------------------------------------------

export function formatSponsorableResearchProjectOptionLabel(
  project: Pick<
    SponsorableResearchProjectOptionRecord,
    "project_code" | "title" | "project_type" | "status"
  >
): string {
  return `${project.project_code} — ${project.title} (${project.project_type}, ${project.status})`;
}

export function validateSponsoredProjectSowPdfFile(
  file: File
): { mimeType: "application/pdf" } | { error: string } {
  return validatePdfOnlyFile(file, {
    extension: `Statement of Work documents must be PDF files (.pdf extension). Selected '${file.name}'.`,
    mime: (received) =>
      `Statement of Work documents must use application/pdf MIME type (received '${received}').`,
    size: "Statement of Work PDF size must be between 1 byte and 25 MB.",
  });
}

export function listSponsorableResearchProjectOptions(
  params: {
    campus_id?: string;
    department_id?: string;
    target_status?: SponsoredProjectStatus;
    search?: string;
    page?: number;
    page_size?: number;
  } = {}
): Promise<PaginatedResult<SponsorableResearchProjectOptionRecord>> {
  const qs = buildQuery({
    campus_id: params.campus_id,
    department_id: params.department_id,
    target_status: params.target_status,
    search: params.search,
    page: params.page,
    page_size: params.page_size,
  });
  return apiFetch<PaginatedResult<SponsorableResearchProjectOptionRecord>>(
    `/industryops/research-projects/options/${qs}`
  );
}

export function listSponsoredProjects(
  params: {
    campus_id?: string;
    department_id?: string;
    company_id?: string;
    mou_id?: string;
    status?: SponsoredProjectStatus | "";
    search?: string;
    page?: number;
    page_size?: number;
  } = {}
): Promise<PaginatedResult<SponsoredProjectRecord>> {
  const qs = buildQuery({
    campus_id: params.campus_id,
    department_id: params.department_id,
    company_id: params.company_id,
    mou_id: params.mou_id,
    status: params.status || undefined,
    search: params.search,
    page: params.page,
    page_size: params.page_size,
  });
  return apiFetch<PaginatedResult<SponsoredProjectRecord>>(
    `/industryops/sponsored-projects/${qs}`
  );
}

export function getSponsoredProject(
  sponsoredProjectId: string
): Promise<SponsoredProjectRecord> {
  return apiFetch<SponsoredProjectRecord>(
    `/industryops/sponsored-projects/${sponsoredProjectId}/`
  );
}

export function createSponsoredProject(
  payload: SponsoredProjectCreateInput,
  options: { idempotencyKey: string }
): Promise<SponsoredProjectRecord> {
  const key = options.idempotencyKey.trim();
  if (!key) {
    throw new Error(
      "A non-empty Idempotency-Key header is required to create a sponsored project."
    );
  }
  const inlinePayload: InlineResearchProjectCreatePayload | null | undefined =
    payload.create_research_project
      ? {
          department_id: payload.create_research_project.department_id,
          ...(payload.create_research_project.campus_id !== undefined
            ? { campus_id: payload.create_research_project.campus_id }
            : {}),
          project_code: payload.create_research_project.project_code,
          title: payload.create_research_project.title,
          description: payload.create_research_project.description ?? "",
          project_type: payload.create_research_project.project_type,
          principal_investigator_id:
            payload.create_research_project.principal_investigator_id ?? null,
          initial_status: payload.create_research_project.initial_status ?? "DRAFT",
          start_date: payload.create_research_project.start_date ?? null,
          expected_end_date: payload.create_research_project.expected_end_date ?? null,
          innovation: payload.create_research_project.innovation
            ? {
                problem_statement:
                  payload.create_research_project.innovation.problem_statement ?? "",
                trl_level: payload.create_research_project.innovation.trl_level ?? 1,
                incubation_stage:
                  payload.create_research_project.innovation.incubation_stage ??
                  "IDEATION",
                target_sector:
                  payload.create_research_project.innovation.target_sector ?? "",
              }
            : null,
        }
      : (payload.create_research_project ?? null);

  const body: SponsoredProjectCreatePayload = {
    company_id: payload.company_id,
    mou_id: payload.mou_id ?? null,
    ...(payload.campus_id !== undefined ? { campus_id: payload.campus_id } : {}),
    ...(payload.department_id !== undefined
      ? { department_id: payload.department_id }
      : {}),
    title: payload.title,
    sponsorship_amount_paise: payload.sponsorship_amount_paise,
    start_date: payload.start_date ?? null,
    end_date: payload.end_date ?? null,
    status: payload.status ?? "PROPOSED",
    research_project_id: payload.research_project_id ?? null,
    create_research_project: inlinePayload,
  };
  return apiFetch<SponsoredProjectRecord>("/industryops/sponsored-projects/", {
    method: "POST",
    body,
    headers: { "Idempotency-Key": key },
  });
}

export function updateSponsoredProject(
  sponsoredProjectId: string,
  payload: SponsoredProjectUpdateInput
): Promise<SponsoredProjectRecord> {
  return apiFetch<SponsoredProjectRecord>(
    `/industryops/sponsored-projects/${sponsoredProjectId}/`,
    {
      method: "PATCH",
      body: payload,
    }
  );
}

export function requestSponsoredProjectSowUploadUrl(
  sponsoredProjectId: string,
  payload: SponsoredProjectSowUploadUrlRequest,
  options?: { idempotencyKey?: string }
): Promise<CompanyDocumentUploadUrlResponse> {
  return apiFetch<CompanyDocumentUploadUrlResponse>(
    `/industryops/sponsored-projects/${sponsoredProjectId}/sow/upload-url/`,
    {
      method: "POST",
      body: payload,
      headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
    }
  );
}

export function confirmSponsoredProjectSowUpload(
  sponsoredProjectId: string,
  payload: SponsoredProjectSowConfirmRequest,
  options?: { idempotencyKey?: string }
): Promise<SponsoredProjectSowConfirmResponse> {
  return apiFetch<SponsoredProjectSowConfirmResponse>(
    `/industryops/sponsored-projects/${sponsoredProjectId}/sow/confirm/`,
    {
      method: "POST",
      body: payload,
      headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
    }
  );
}

export async function uploadAndConfirmSponsoredProjectSowPdf(params: {
  sponsoredProjectId: string;
  file: File;
  title?: string;
  onPhaseChange?: (phase: string) => void;
}): Promise<SponsoredProjectSowConfirmResponse> {
  const checked = validateSponsoredProjectSowPdfFile(params.file);
  if ("error" in checked) {
    throw new Error(checked.error);
  }
  const uploadKey = createIndustryOpsIdempotencyKey();
  const confirmKey = createIndustryOpsIdempotencyKey();
  params.onPhaseChange?.("Requesting isolated SOW upload slot...");
  const presign = await requestSponsoredProjectSowUploadUrl(
    params.sponsoredProjectId,
    {
      original_filename: params.file.name,
      mime_type: checked.mimeType,
      size_bytes: params.file.size,
    },
    { idempotencyKey: uploadKey }
  );

  params.onPhaseChange?.("Uploading SOW PDF to private storage...");
  const putRes = await fetch(presign.upload_url, {
    method: "PUT",
    headers: presign.headers,
    body: params.file,
  });
  if (!putRes.ok) {
    throw new Error(`Object storage upload failed (${putRes.status}).`);
  }

  params.onPhaseChange?.("Verifying SOW PDF structure and antivirus scan...");
  const cleanTitle = params.title?.trim();
  return confirmSponsoredProjectSowUpload(
    params.sponsoredProjectId,
    {
      file_record_id: presign.file_record_id,
      title: cleanTitle ? cleanTitle : null,
    },
    { idempotencyKey: confirmKey }
  );
}

export function getSponsoredProjectSowDownloadUrl(
  sponsoredProjectId: string,
  params: { expires_in?: number } = {}
): Promise<SponsoredProjectSowDownloadUrlResponse> {
  const qs = buildQuery({ expires_in: params.expires_in });
  return apiFetch<SponsoredProjectSowDownloadUrlResponse>(
    `/industryops/sponsored-projects/${sponsoredProjectId}/sow/download-url/${qs}`
  );
}

export function listCollaborationOutcomes(
  params: {
    campus_id?: string;
    department_id?: string;
    company_id?: string;
    outcome_type?: CollaborationOutcomeType | "";
    sponsored_project_id?: string;
    mou_id?: string;
    research_project_id?: string;
    publication_id?: string;
    patent_id?: string;
    date_from?: string;
    date_to?: string;
    search?: string;
    page?: number;
    page_size?: number;
  } = {}
): Promise<PaginatedResult<CollaborationOutcomeRecord>> {
  const qs = buildQuery({
    campus_id: params.campus_id,
    department_id: params.department_id,
    company_id: params.company_id,
    outcome_type: params.outcome_type || undefined,
    sponsored_project_id: params.sponsored_project_id,
    mou_id: params.mou_id,
    research_project_id: params.research_project_id,
    publication_id: params.publication_id,
    patent_id: params.patent_id,
    date_from: params.date_from,
    date_to: params.date_to,
    search: params.search,
    page: params.page,
    page_size: params.page_size,
  });
  return apiFetch<PaginatedResult<CollaborationOutcomeRecord>>(
    `/industryops/outcomes/${qs}`
  );
}

export function getCollaborationOutcome(
  outcomeId: string
): Promise<CollaborationOutcomeRecord> {
  return apiFetch<CollaborationOutcomeRecord>(`/industryops/outcomes/${outcomeId}/`);
}

export function createCollaborationOutcome(
  payload: CollaborationOutcomeCreateInput,
  options?: { idempotencyKey?: string }
): Promise<CollaborationOutcomeRecord> {
  const body: CollaborationOutcomeCreatePayload = {
    company_id: payload.company_id,
    ...(payload.campus_id !== undefined ? { campus_id: payload.campus_id } : {}),
    ...(payload.department_id !== undefined
      ? { department_id: payload.department_id }
      : {}),
    sponsored_project_id: payload.sponsored_project_id ?? null,
    mou_id: payload.mou_id ?? null,
    research_project_id: payload.research_project_id ?? null,
    publication_id: payload.publication_id ?? null,
    patent_id: payload.patent_id ?? null,
    outcome_type: payload.outcome_type,
    title: payload.title,
    description: payload.description ?? "",
    achieved_date: payload.achieved_date,
  };
  return apiFetch<CollaborationOutcomeRecord>("/industryops/outcomes/", {
    method: "POST",
    body,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function updateCollaborationOutcome(
  outcomeId: string,
  payload: CollaborationOutcomeUpdateInput
): Promise<CollaborationOutcomeRecord> {
  return apiFetch<CollaborationOutcomeRecord>(`/industryops/outcomes/${outcomeId}/`, {
    method: "PATCH",
    body: payload,
  });
}

export function getIndustryOpsDashboard(
  params: IndustryOpsDashboardParams = {}
): Promise<IndustryOpsDashboardResponse> {
  const qs = buildQuery({
    campus_id: params.campus_id,
    department_id: params.department_id,
    date_from: params.date_from,
    date_to: params.date_to,
    industry_sector: params.industry_sector,
  });
  return apiFetch<IndustryOpsDashboardResponse>(`/industryops/dashboard/${qs}`);
}
