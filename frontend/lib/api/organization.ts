/** Typed Organization & Institution Relationship API wrappers (P7.6 / ADR-007). */

import { apiFetch } from "@/lib/api/client";
import { components } from "@/lib/api/generated/v1";

export type InstitutionRelationshipRecord =
  components["schemas"]["InstitutionRelationship"];
export type InstitutionRelationshipCreateInput =
  components["schemas"]["InstitutionRelationshipCreateRequest"];
export type InstitutionRelationshipUpdateInput =
  components["schemas"]["PatchedInstitutionRelationshipUpdateRequest"];
export type InstitutionRelationshipType = components["schemas"]["RelationshipTypeEnum"];
export type InstitutionRelationshipStatus =
  components["schemas"]["InstitutionRelationshipStatusEnum"];
export type PaginatedInstitutionRelationshipList =
  components["schemas"]["PaginatedInstitutionRelationshipList"];

export const INSTITUTION_RELATIONSHIP_TYPE_LABELS: Record<
  InstitutionRelationshipType,
  string
> = {
  AFFILIATING_UNIVERSITY: "Affiliating University",
  AFFILIATED_COLLEGE: "Affiliated College",
  CONSTITUENT_INSTITUTE: "Constituent Institute",
  RESEARCH_CONSORTIUM: "Research Consortium",
};

export const INSTITUTION_RELATIONSHIP_STATUS_LABELS: Record<
  InstitutionRelationshipStatus,
  string
> = {
  ACTIVE: "Active",
  INACTIVE: "Inactive",
  ENDED: "Ended",
};

export interface ListRelationshipsParams {
  page?: number;
  page_size?: number;
  status?: InstitutionRelationshipStatus | "";
  relationship_type?: InstitutionRelationshipType | "";
  search?: string;
}

export async function listOrganizationRelationships(
  params: ListRelationshipsParams = {}
): Promise<PaginatedInstitutionRelationshipList> {
  const qs = new URLSearchParams();
  if (params.page) {
    qs.set("page", String(params.page));
  }
  if (params.page_size) {
    qs.set("page_size", String(params.page_size));
  }
  if (params.status) {
    qs.set("status", params.status);
  }
  if (params.relationship_type) {
    qs.set("relationship_type", params.relationship_type);
  }
  if (params.search && params.search.trim()) {
    qs.set("search", params.search.trim());
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<PaginatedInstitutionRelationshipList>(
    `/organization/relationships/${suffix}`
  );
}

export async function getOrganizationRelationship(
  relationshipId: string
): Promise<InstitutionRelationshipRecord> {
  return apiFetch<InstitutionRelationshipRecord>(
    `/organization/relationships/${relationshipId}/`
  );
}

export async function createOrganizationRelationship(
  payload: InstitutionRelationshipCreateInput
): Promise<InstitutionRelationshipRecord> {
  return apiFetch<InstitutionRelationshipRecord>("/organization/relationships/", {
    method: "POST",
    body: payload,
  });
}

export async function updateOrganizationRelationship(
  relationshipId: string,
  payload: InstitutionRelationshipUpdateInput
): Promise<InstitutionRelationshipRecord> {
  return apiFetch<InstitutionRelationshipRecord>(
    `/organization/relationships/${relationshipId}/`,
    {
      method: "PATCH",
      body: payload,
    }
  );
}
