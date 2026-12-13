import { apiFetch } from "@/lib/api/client";
import type { components } from "@/lib/api/generated/v1";

export type ResearchOpsDashboardResponse =
  components["schemas"]["ResearchOpsDashboardResponse"];
export type ResearchOpsDashboardParams = {
  campus_id?: string;
  department_id?: string;
  project_type?: "FACULTY_RESEARCH" | "STUDENT_PROJECT" | "INNOVATION";
  date_from?: string;
  date_to?: string;
  currency?: string;
};

function toQueryString(params: Record<string, string | undefined>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value) query.set(key, value);
  }
  const serialized = query.toString();
  return serialized ? \`?\${serialized}\` : "";
}

export function getResearchOpsDashboard(params: ResearchOpsDashboardParams = {}) {
  return apiFetch<ResearchOpsDashboardResponse>(
    \`/researchops/dashboard/\${toQueryString(params)}\`
  );
}
