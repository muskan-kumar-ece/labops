/** Typed client API wrappers for LabOps Phase 5 ResearchOps (M5.1–M5.7). */

import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { components } from "@/lib/api/generated/v1";
import {
  createSubmissionIdempotencyKey,
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
  rupeesInputToPaise,
} from "@/lib/api/labops";
import { PaginatedResponse } from "@/lib/auth/types";
import { BookingRecord, StockTransactionRecord } from "@/lib/types/labops";
import { FileRecordItem } from "@/lib/types/phase3";

export type ResearchOpsDashboardResponse =
  components["schemas"]["ResearchOpsDashboardResponse"];
export type ResearchOpsMemberCandidate =
  components["schemas"]["ResearchOpsMemberCandidate"];
export type FacultyProfileSummary = components["schemas"]["FacultyProfileSummary"];
export type FacultyProfileAggregated = components["schemas"]["FacultyProfileAggregated"];
export type FacultyProfileCreateRequest =
  components["schemas"]["FacultyProfileCreateRequest"];
export type FacultyProfileUpdateRequest =
  components["schemas"]["PatchedFacultyProfileUpdateRequest"];

export type StudentProfile = components["schemas"]["StudentProfile"];
export type StudentProfileDetail = components["schemas"]["StudentProfileDetail"];
export type StudentProfileCreateRequest =
  components["schemas"]["StudentProfileCreateRequest"];
export type StudentProfileUpdateRequest =
  components["schemas"]["PatchedStudentProfileUpdateRequest"];
export type StudentProfileStatusEnum = components["schemas"]["StudentProfileStatusEnum"];

export type ResearchProjectSummary = components["schemas"]["ResearchProjectSummary"];
export type ResearchProjectDetail = components["schemas"]["ResearchProjectDetail"];
export type ResearchProjectCreateRequest =
  components["schemas"]["ResearchProjectCreateRequest"];
export type ResearchProjectUpdateRequest =
  components["schemas"]["PatchedResearchProjectUpdateRequest"];
export type ResearchProjectTypeEnum = components["schemas"]["ResearchProjectTypeEnum"];
export type ResearchProjectStatusEnum =
  components["schemas"]["ResearchProjectStatusEnum"];

export type ProjectMember = components["schemas"]["ProjectMember"];
export type ProjectMemberCreateRequest =
  components["schemas"]["ProjectMemberCreateRequest"];
export type ProjectMemberRoleEnum = components["schemas"]["ProjectMemberRoleEnum"];

export type ProjectGuide = components["schemas"]["ProjectGuide"];
export type ProjectGuideAssignRequest =
  components["schemas"]["ProjectGuideAssignRequest"];
export type GuideRoleEnum = components["schemas"]["GuideRoleEnum"];

export type ResearchMilestone = components["schemas"]["ResearchMilestone"];
export type ResearchMilestoneCreateRequest =
  components["schemas"]["ResearchMilestoneCreateRequest"];
export type ResearchMilestoneUpdateRequest =
  components["schemas"]["PatchedResearchMilestoneUpdateRequest"];
export type ResearchMilestoneStatusEnum =
  components["schemas"]["ResearchMilestoneStatusEnum"];

export type ResearchFunding = components["schemas"]["ResearchFunding"];
export type ResearchFundingCreateRequest =
  components["schemas"]["ResearchFundingCreateRequest"];
export type FundingSourceTypeEnum = components["schemas"]["FundingSourceTypeEnum"];
export type ResearchFundingStatusEnum =
  components["schemas"]["ResearchFundingStatusEnum"];
export type FundingTransaction = components["schemas"]["FundingTransaction"];
export type FundingTransactionCreateRequest =
  components["schemas"]["FundingTransactionCreateRequest"];
export type FundingTransactionCreateResponse =
  components["schemas"]["FundingTransactionCreateResponse"];
export type FundingTransactionTypeEnum =
  components["schemas"]["FundingTransactionTypeEnum"];

export type ProjectDocument = components["schemas"]["ProjectDocument"];
export type ProjectDocumentAttachRequest =
  components["schemas"]["ProjectDocumentAttachRequest"];
export type ProjectDocumentTypeEnum = components["schemas"]["ProjectDocumentTypeEnum"];
export type ProjectDocumentDownloadUrlResponse =
  components["schemas"]["ProjectDocumentDownloadUrlResponse"];
export type ProjectDocumentUploadUrlResponse =
  components["schemas"]["ProjectDocumentUploadUrlResponse"];

export type InnovationProject = components["schemas"]["InnovationProject"];
export type InnovationProjectUpdateRequest =
  components["schemas"]["PatchedInnovationProjectUpdateRequest"];
export type IncubationStageEnum = components["schemas"]["IncubationStageEnum"];
export type PrototypeRecord = components["schemas"]["PrototypeRecord"];
export type PrototypeRecordCreateRequest =
  components["schemas"]["PrototypeRecordCreateRequest"];
export type PrototypeRecordUpdateRequest =
  components["schemas"]["PatchedPrototypeRecordUpdateRequest"];
export type PrototypeStatusEnum = components["schemas"]["PrototypeStatusEnum"];

export type Publication = components["schemas"]["Publication"];
export type PublicationAuthor = components["schemas"]["PublicationAuthor"];
export type PublicationAuthorInputRequest =
  components["schemas"]["PublicationAuthorInputRequest"];
export type PublicationCreateRequest = components["schemas"]["PublicationCreateRequest"];
export type PublicationUpdateRequest =
  components["schemas"]["PatchedPublicationUpdateRequest"];
export type PublicationVerifyRequest = components["schemas"]["PublicationVerifyRequest"];
export type PublicationResubmitRequest =
  components["schemas"]["PublicationResubmitRequest"];
export type PublicationTypeEnum = components["schemas"]["PublicationTypeEnum"];
export type VerificationStatusEnum = components["schemas"]["VerificationStatusEnum"];

export type Patent = components["schemas"]["Patent"];
export type PatentCreateRequest = components["schemas"]["PatentCreateRequest"];
export type PatentUpdateRequest = components["schemas"]["PatchedPatentUpdateRequest"];
export type PatentVerifyRequest = components["schemas"]["PatentVerifyRequest"];
export type PatentResubmitRequest = components["schemas"]["PatentResubmitRequest"];
export type PatentStatusEnum = components["schemas"]["PatentStatusEnum"];

export interface ResearchOpsDashboardParams {
  campus_id?: string;
  department_id?: string;
  project_type?: string;
  date_from?: string;
  date_to?: string;
  currency?: string;
}

export interface ResearchOpsFormError {
  message: string;
  requestId?: string;
  status?: number;
  code?: string;
  fieldErrors?: Record<string, { code: string; message: string }[]>;
}

export const RESEARCHOPS_PROJECT_DOC_ALLOWED_EXTENSIONS = [
  ".pdf",
  ".docx",
  ".xlsx",
  ".csv",
  ".zip",
  ".png",
  ".jpg",
  ".jpeg",
  ".webp",
] as const;

export const RESEARCHOPS_PATENT_DOC_ALLOWED_EXTENSIONS = [".pdf", ".docx"] as const;

export const RESEARCHOPS_PROTOTYPE_PHOTO_ALLOWED_EXTENSIONS = [
  ".png",
  ".jpg",
  ".jpeg",
  ".webp",
] as const;

const MIME_BY_EXT: Record<string, string> = {
  ".pdf": "application/pdf",
  ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  ".csv": "text/csv",
  ".zip": "application/zip",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
};

export const PROJECT_STATUS_TRANSITIONS: Record<
  ResearchProjectStatusEnum,
  readonly ResearchProjectStatusEnum[]
> = {
  DRAFT: ["PROPOSED", "IN_PROGRESS"],
  PROPOSED: ["UNDER_REVIEW", "APPROVED", "REJECTED"],
  UNDER_REVIEW: ["APPROVED", "REJECTED", "DRAFT"],
  APPROVED: ["IN_PROGRESS"],
  IN_PROGRESS: ["ON_HOLD", "COMPLETED", "CANCELLED"],
  ON_HOLD: ["IN_PROGRESS", "COMPLETED", "CANCELLED"],
  COMPLETED: [],
  CANCELLED: [],
  REJECTED: [],
};

export {
  createSubmissionIdempotencyKey,
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
  rupeesInputToPaise,
};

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

function buildOptionalIdempotencyHeaders(
  idempotencyKey?: string
): Record<string, string> {
  const clean = idempotencyKey?.trim();
  if (!clean) {
    return {};
  }
  return { "Idempotency-Key": clean };
}

function dedupeById<T extends { id: string }>(items: T[]): T[] {
  const seen = new Map<string, T>();
  for (const item of items) {
    if (!seen.has(item.id)) {
      seen.set(item.id, item);
    }
  }
  return Array.from(seen.values());
}

async function fetchAllResearchOpsPages<T>(
  loader: (page: number) => Promise<PaginatedResponse<T>>
): Promise<T[]> {
  const all: T[] = [];
  let page = 1;
  while (page <= 50) {
    const res = await loader(page);
    all.push(...(res.results ?? []));
    if (!res.next) {
      break;
    }
    page += 1;
  }
  return all;
}

export function formatPaiseToCurrency(
  paise: number | null | undefined,
  currency = "INR"
): string {
  if (paise === null || paise === undefined) {
    return "—";
  }
  const majorUnits = paise / 100;
  const normalizedCurrency = (currency || "INR").trim().toUpperCase() || "INR";
  try {
    return new Intl.NumberFormat(normalizedCurrency === "INR" ? "en-IN" : "en-US", {
      style: "currency",
      currency: normalizedCurrency,
      maximumFractionDigits: 2,
    }).format(majorUnits);
  } catch {
    return `${normalizedCurrency} ${majorUnits.toFixed(2)}`;
  }
}

export function toResearchOpsFormError(
  err: unknown,
  fallback: string
): ResearchOpsFormError {
  if (err instanceof LabOpsClientError) {
    return {
      message: err.message,
      requestId: err.requestId,
      status: err.status,
      code: err.code,
      fieldErrors: err.fieldErrors,
    };
  }
  return {
    message: err instanceof Error ? err.message : fallback,
  };
}

// ---------------------------------------------------------------------------
// Dashboard & Scoped Directory Pickers
// ---------------------------------------------------------------------------

export function getResearchOpsDashboard(params: ResearchOpsDashboardParams = {}) {
  return apiFetch<ResearchOpsDashboardResponse>(
    `/researchops/dashboard/${buildQuery({
      campus_id: params.campus_id,
      department_id: params.department_id,
      project_type: params.project_type,
      date_from: params.date_from,
      date_to: params.date_to,
      currency: params.currency,
    })}`
  );
}

export function listResearchOpsMembers(params?: {
  campus_id?: string;
  department_id?: string;
  search?: string;
  without_faculty_profile?: boolean;
  eligible_guide_only?: boolean;
  page?: number;
  page_size?: number;
}) {
  return apiFetch<PaginatedResponse<ResearchOpsMemberCandidate>>(
    `/researchops/members/${buildQuery(params ?? {})}`
  );
}

export async function listAllResearchOpsMembers(params?: {
  campus_id?: string;
  department_id?: string;
  without_faculty_profile?: boolean;
  eligible_guide_only?: boolean;
}): Promise<ResearchOpsMemberCandidate[]> {
  const rows = await fetchAllResearchOpsPages((page) =>
    listResearchOpsMembers({
      ...params,
      page,
      page_size: 100,
    })
  );
  return dedupeById(rows);
}

// ---------------------------------------------------------------------------
// Faculty Profiles
// ---------------------------------------------------------------------------

export function listFacultyProfiles(params?: {
  campus_id?: string;
  department_id?: string;
  search?: string;
  page?: number;
  page_size?: number;
}) {
  return apiFetch<PaginatedResponse<FacultyProfileSummary>>(
    `/researchops/faculty-profiles/${buildQuery(params ?? {})}`
  );
}

export function createFacultyProfile(body: FacultyProfileCreateRequest) {
  return apiFetch<FacultyProfileSummary>("/researchops/faculty-profiles/", {
    method: "POST",
    body,
  });
}

export function getFacultyProfile(profileId: string) {
  return apiFetch<FacultyProfileAggregated>(
    `/researchops/faculty-profiles/${profileId}/`
  );
}

export function updateFacultyProfile(
  profileId: string,
  body: FacultyProfileUpdateRequest
) {
  return apiFetch<FacultyProfileSummary>(`/researchops/faculty-profiles/${profileId}/`, {
    method: "PATCH",
    body,
  });
}

// ---------------------------------------------------------------------------
// Institution-Managed Student Profiles (0 contact PII per PO-M57-03 / Gate #1)
// ---------------------------------------------------------------------------

export function listStudentProfiles(params?: {
  campus_id?: string;
  department_id?: string;
  graduation_year?: number;
  status?: StudentProfileStatusEnum;
  search?: string;
  page?: number;
  page_size?: number;
}) {
  return apiFetch<PaginatedResponse<StudentProfile>>(
    `/researchops/student-profiles/${buildQuery(params ?? {})}`
  );
}

export async function listAllStudentProfiles(params?: {
  campus_id?: string;
  department_id?: string;
  status?: StudentProfileStatusEnum;
}): Promise<StudentProfile[]> {
  const rows = await fetchAllResearchOpsPages((page) =>
    listStudentProfiles({
      ...params,
      page,
      page_size: 100,
    })
  );
  return dedupeById(rows);
}

export function createStudentProfile(body: StudentProfileCreateRequest) {
  return apiFetch<StudentProfile>("/researchops/student-profiles/", {
    method: "POST",
    body,
  });
}

export function getStudentProfile(studentProfileId: string) {
  return apiFetch<StudentProfileDetail>(
    `/researchops/student-profiles/${studentProfileId}/`
  );
}

export function updateStudentProfile(
  studentProfileId: string,
  body: StudentProfileUpdateRequest
) {
  return apiFetch<StudentProfile>(`/researchops/student-profiles/${studentProfileId}/`, {
    method: "PATCH",
    body,
  });
}

// ---------------------------------------------------------------------------
// Research Projects & Workspace Sub-Resources
// ---------------------------------------------------------------------------

export function listResearchProjects(params?: {
  project_type?: ResearchProjectTypeEnum;
  status?: ResearchProjectStatusEnum;
  campus_id?: string;
  department_id?: string;
  guide_id?: string;
  principal_investigator_id?: string;
  search?: string;
  page?: number;
  page_size?: number;
}) {
  return apiFetch<PaginatedResponse<ResearchProjectSummary>>(
    `/researchops/projects/${buildQuery(params ?? {})}`
  );
}

export async function listAllResearchProjects(params?: {
  project_type?: ResearchProjectTypeEnum;
  campus_id?: string;
  department_id?: string;
}): Promise<ResearchProjectSummary[]> {
  const rows = await fetchAllResearchOpsPages((page) =>
    listResearchProjects({
      ...params,
      page,
      page_size: 100,
    })
  );
  return dedupeById(rows);
}

export function createResearchProject(
  body: ResearchProjectCreateRequest,
  options?: { idempotencyKey?: string }
) {
  return apiFetch<ResearchProjectSummary>("/researchops/projects/", {
    method: "POST",
    body,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function getResearchProject(projectId: string) {
  return apiFetch<ResearchProjectDetail>(`/researchops/projects/${projectId}/`);
}

export function updateResearchProject(
  projectId: string,
  body: ResearchProjectUpdateRequest
) {
  return apiFetch<ResearchProjectSummary>(`/researchops/projects/${projectId}/`, {
    method: "PATCH",
    body,
  });
}

export function listProjectMembers(
  projectId: string,
  params?: { include_inactive?: boolean; page?: number; page_size?: number }
) {
  return apiFetch<PaginatedResponse<ProjectMember>>(
    `/researchops/projects/${projectId}/members/${buildQuery(params ?? {})}`
  );
}

export function addProjectMember(projectId: string, body: ProjectMemberCreateRequest) {
  return apiFetch<ProjectMember>(`/researchops/projects/${projectId}/members/`, {
    method: "POST",
    body,
  });
}

export function deactivateProjectMember(projectId: string, memberId: string) {
  return apiFetch<void>(`/researchops/projects/${projectId}/members/${memberId}/`, {
    method: "DELETE",
  });
}

export function listProjectGuides(
  projectId: string,
  params?: { include_inactive?: boolean; page?: number; page_size?: number }
) {
  return apiFetch<PaginatedResponse<ProjectGuide>>(
    `/researchops/projects/${projectId}/guides/${buildQuery(params ?? {})}`
  );
}

export function assignProjectGuide(projectId: string, body: ProjectGuideAssignRequest) {
  return apiFetch<ProjectGuide>(`/researchops/projects/${projectId}/guides/`, {
    method: "POST",
    body,
  });
}

export function deactivateProjectGuide(projectId: string, guideId: string) {
  return apiFetch<void>(`/researchops/projects/${projectId}/guides/${guideId}/`, {
    method: "DELETE",
  });
}

export function listProjectMilestones(
  projectId: string,
  params?: {
    status?: ResearchMilestoneStatusEnum;
    due_after?: string;
    due_before?: string;
    overdue_only?: boolean;
    page?: number;
    page_size?: number;
  }
) {
  return apiFetch<PaginatedResponse<ResearchMilestone>>(
    `/researchops/projects/${projectId}/milestones/${buildQuery(params ?? {})}`
  );
}

export function createProjectMilestone(
  projectId: string,
  body: ResearchMilestoneCreateRequest
) {
  return apiFetch<ResearchMilestone>(`/researchops/projects/${projectId}/milestones/`, {
    method: "POST",
    body,
  });
}

export function updateProjectMilestone(
  projectId: string,
  milestoneId: string,
  body: ResearchMilestoneUpdateRequest
) {
  return apiFetch<ResearchMilestone>(
    `/researchops/projects/${projectId}/milestones/${milestoneId}/`,
    {
      method: "PATCH",
      body,
    }
  );
}

export function listProjectFundings(
  projectId: string,
  params?: {
    status?: ResearchFundingStatusEnum;
    source_type?: FundingSourceTypeEnum;
    page?: number;
    page_size?: number;
  }
) {
  return apiFetch<PaginatedResponse<ResearchFunding>>(
    `/researchops/projects/${projectId}/funding/${buildQuery(params ?? {})}`
  );
}

export function createProjectFunding(
  projectId: string,
  body: ResearchFundingCreateRequest,
  options?: { idempotencyKey?: string }
) {
  return apiFetch<ResearchFunding>(`/researchops/projects/${projectId}/funding/`, {
    method: "POST",
    body,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function listFundingTransactions(
  fundingId: string,
  params?: {
    transaction_type?: FundingTransactionTypeEnum;
    budget_head?: string;
    date_from?: string;
    date_to?: string;
    page?: number;
    page_size?: number;
  }
) {
  return apiFetch<PaginatedResponse<FundingTransaction>>(
    `/researchops/funding/${fundingId}/transactions/${buildQuery(params ?? {})}`
  );
}

export function createFundingTransaction(
  fundingId: string,
  body: FundingTransactionCreateRequest,
  options?: { idempotencyKey?: string }
) {
  const cleanKey = options?.idempotencyKey?.trim() || createSubmissionIdempotencyKey();
  return apiFetch<FundingTransactionCreateResponse>(
    `/researchops/funding/${fundingId}/transactions/`,
    {
      method: "POST",
      body,
      headers: { "Idempotency-Key": cleanKey },
    }
  );
}

export function listProjectDocuments(
  projectId: string,
  params?: {
    milestone_id?: string;
    document_type?: ProjectDocumentTypeEnum;
    page?: number;
    page_size?: number;
  }
) {
  return apiFetch<PaginatedResponse<ProjectDocument>>(
    `/researchops/projects/${projectId}/documents/${buildQuery(params ?? {})}`
  );
}

export async function uploadProjectDocumentFile(params: {
  projectId: string;
  file: File;
  milestoneId?: string | null;
}): Promise<FileRecordItem> {
  const lower = params.file.name.toLowerCase();
  const dotIdx = lower.lastIndexOf(".");
  const ext = dotIdx >= 0 ? lower.slice(dotIdx) : "";
  if (
    !RESEARCHOPS_PROJECT_DOC_ALLOWED_EXTENSIONS.includes(
      ext as (typeof RESEARCHOPS_PROJECT_DOC_ALLOWED_EXTENSIONS)[number]
    )
  ) {
    throw new Error(
      `Unsupported project document file extension '${ext || "(none)"}'. Allowed: PDF, DOCX, XLSX, CSV, ZIP, PNG, JPG, JPEG, WEBP.`
    );
  }
  const mimeType = params.file.type || MIME_BY_EXT[ext] || "application/octet-stream";
  const presigned = await apiFetch<ProjectDocumentUploadUrlResponse>(
    `/researchops/projects/${params.projectId}/documents/upload-url/`,
    {
      method: "POST",
      body: {
        original_filename: params.file.name,
        mime_type: mimeType,
        size_bytes: params.file.size,
        ...(params.milestoneId ? { milestone_id: params.milestoneId } : {}),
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

export function attachProjectDocument(
  projectId: string,
  body: ProjectDocumentAttachRequest
) {
  return apiFetch<ProjectDocument>(`/researchops/projects/${projectId}/documents/`, {
    method: "POST",
    body,
  });
}

export function getProjectDocumentDownloadUrl(projectId: string, documentId: string) {
  return apiFetch<ProjectDocumentDownloadUrlResponse>(
    `/researchops/projects/${projectId}/documents/${documentId}/download-url/`
  );
}

export function unlinkProjectDocument(projectId: string, documentId: string) {
  return apiFetch<void>(`/researchops/projects/${projectId}/documents/${documentId}/`, {
    method: "DELETE",
  });
}

export function getFileDownloadUrl(fileId: string) {
  return apiFetch<{ download_url: string; expires_in: number }>(
    `/documents/${fileId}/download-url/`
  );
}

export function getProjectInnovation(projectId: string) {
  return apiFetch<InnovationProject>(`/researchops/projects/${projectId}/innovation/`);
}

export function updateProjectInnovation(
  projectId: string,
  body: InnovationProjectUpdateRequest
) {
  return apiFetch<InnovationProject>(`/researchops/projects/${projectId}/innovation/`, {
    method: "PATCH",
    body,
  });
}

export function listProjectPrototypes(
  projectId: string,
  params?: {
    status?: PrototypeStatusEnum;
    search?: string;
    page?: number;
    page_size?: number;
  }
) {
  return apiFetch<PaginatedResponse<PrototypeRecord>>(
    `/researchops/projects/${projectId}/prototypes/${buildQuery(params ?? {})}`
  );
}

export function createProjectPrototype(
  projectId: string,
  body: PrototypeRecordCreateRequest
) {
  return apiFetch<PrototypeRecord>(`/researchops/projects/${projectId}/prototypes/`, {
    method: "POST",
    body,
  });
}

export function updateProjectPrototype(
  projectId: string,
  prototypeId: string,
  body: PrototypeRecordUpdateRequest
) {
  return apiFetch<PrototypeRecord>(
    `/researchops/projects/${projectId}/prototypes/${prototypeId}/`,
    {
      method: "PATCH",
      body,
    }
  );
}

// ---------------------------------------------------------------------------
// Publications & Patents
// ---------------------------------------------------------------------------

export function listPublications(params?: {
  campus_id?: string;
  department_id?: string;
  research_project_id?: string;
  publication_type?: PublicationTypeEnum;
  verification_status?: VerificationStatusEnum;
  publication_year?: number;
  search?: string;
  page?: number;
  page_size?: number;
}) {
  return apiFetch<PaginatedResponse<Publication>>(
    `/researchops/publications/${buildQuery(params ?? {})}`
  );
}

export function createPublication(
  body: PublicationCreateRequest,
  options?: { idempotencyKey?: string }
) {
  return apiFetch<Publication>("/researchops/publications/", {
    method: "POST",
    body,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function updatePublication(publicationId: string, body: PublicationUpdateRequest) {
  return apiFetch<Publication>(`/researchops/publications/${publicationId}/`, {
    method: "PATCH",
    body,
  });
}

export function verifyPublication(
  publicationId: string,
  body: PublicationVerifyRequest,
  options?: { idempotencyKey?: string }
) {
  return apiFetch<Publication>(`/researchops/publications/${publicationId}/verify/`, {
    method: "POST",
    body,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function resubmitPublication(
  publicationId: string,
  body: PublicationResubmitRequest,
  options?: { idempotencyKey?: string }
) {
  return apiFetch<Publication>(`/researchops/publications/${publicationId}/resubmit/`, {
    method: "POST",
    body,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function listPatents(params?: {
  campus_id?: string;
  department_id?: string;
  research_project_id?: string;
  status?: PatentStatusEnum;
  verification_status?: VerificationStatusEnum;
  jurisdiction?: string;
  search?: string;
  page?: number;
  page_size?: number;
}) {
  return apiFetch<PaginatedResponse<Patent>>(
    `/researchops/patents/${buildQuery(params ?? {})}`
  );
}

export function createPatent(
  body: PatentCreateRequest,
  options?: { idempotencyKey?: string }
) {
  return apiFetch<Patent>("/researchops/patents/", {
    method: "POST",
    body,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function updatePatent(patentId: string, body: PatentUpdateRequest) {
  return apiFetch<Patent>(`/researchops/patents/${patentId}/`, {
    method: "PATCH",
    body,
  });
}

export function verifyPatent(
  patentId: string,
  body: PatentVerifyRequest,
  options?: { idempotencyKey?: string }
) {
  return apiFetch<Patent>(`/researchops/patents/${patentId}/verify/`, {
    method: "POST",
    body,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

export function resubmitPatent(
  patentId: string,
  body: PatentResubmitRequest,
  options?: { idempotencyKey?: string }
) {
  return apiFetch<Patent>(`/researchops/patents/${patentId}/resubmit/`, {
    method: "POST",
    body,
    headers: buildOptionalIdempotencyHeaders(options?.idempotencyKey),
  });
}

// ---------------------------------------------------------------------------
// Read-only Linked LabOps Resource Summary (Permission-Gated in Caller UI)
// ---------------------------------------------------------------------------

export function listProjectLabBookings(
  projectId: string,
  params?: { page?: number; page_size?: number }
) {
  return apiFetch<PaginatedResponse<BookingRecord>>(
    `/labops/bookings/${buildQuery({
      research_project_id: projectId,
      page: params?.page,
      page_size: params?.page_size ?? 25,
    })}`
  );
}

export function listProjectStockTransactions(
  projectId: string,
  params?: { page?: number; page_size?: number }
) {
  return apiFetch<PaginatedResponse<StockTransactionRecord>>(
    `/labops/stock-transactions/${buildQuery({
      research_project_id: projectId,
      page: params?.page,
      page_size: params?.page_size ?? 25,
    })}`
  );
}
