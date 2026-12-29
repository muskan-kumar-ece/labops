/** Typed API client wrappers for Layer-3 cross-module integrations (P7.1 / P7.7). */

import { apiFetch } from "@/lib/api/client";
import type { components } from "@/lib/api/generated/v1";

export type PublicModuleContract = components["schemas"]["PublicModuleContract"];
export type IntegrationConsumerSpec = components["schemas"]["IntegrationConsumerSpec"];
export type IntegrationContractCatalog =
  components["schemas"]["IntegrationContractCatalog"];
export type SponsorshipIndicator = components["schemas"]["SponsorshipIndicator"];
export type IntegrationBookingSummary =
  components["schemas"]["IntegrationBookingSummary"];
export type IntegrationConsumableUsageSummary =
  components["schemas"]["IntegrationConsumableUsageSummary"];
export type IntegrationOutcomeSummary =
  components["schemas"]["IntegrationOutcomeSummary"];
export type ResearchProjectIntegrationSummary =
  components["schemas"]["ResearchProjectIntegrationSummary"];

export async function getResearchProjectIntegrationSummary(
  projectId: string
): Promise<ResearchProjectIntegrationSummary> {
  return apiFetch<ResearchProjectIntegrationSummary>(
    `/integrations/research-projects/${encodeURIComponent(projectId)}/summary/`
  );
}

export async function listIntegrationContractCatalog(): Promise<IntegrationContractCatalog> {
  return apiFetch<IntegrationContractCatalog>("/integrations/contracts/");
}
