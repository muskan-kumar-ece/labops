"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Handshake } from "lucide-react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ProjectDocumentsTab } from "@/components/researchops/ProjectDocumentsTab";
import { ProjectFundingTab } from "@/components/researchops/ProjectFundingTab";
import { ProjectInnovationTab } from "@/components/researchops/ProjectInnovationTab";
import { ProjectMilestonesTab } from "@/components/researchops/ProjectMilestonesTab";
import {
  ProjectLabResourcesTab,
  ProjectOutputsTab,
} from "@/components/researchops/ProjectOutputsAndLabResourcesTab";
import { ProjectOverviewAndLifecycleTab } from "@/components/researchops/ProjectOverviewAndLifecycleTab";
import { ProjectTeamAndGuidesTab } from "@/components/researchops/ProjectTeamAndGuidesTab";
import {
  ProjectStatusBadge,
  ProjectTypeBadge,
} from "@/components/researchops/ResearchOpsBadges";
import { ProjectSponsorshipBanner } from "@/components/researchops/ProjectSponsorshipBanner";
import {
  canViewLabOpsBookings,
  canViewLabOpsInventory,
} from "@/components/researchops/ResearchOpsHelpers";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { LabOpsClientError } from "@/lib/api/errors";
import { getResearchProjectIntegrationSummary } from "@/lib/api/integrations";
import {
  getResearchProject,
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

type WorkspaceTabId =
  | "overview"
  | "team"
  | "milestones"
  | "funding"
  | "documents"
  | "innovation"
  | "outputs"
  | "lab";

const VALID_TABS = new Set<WorkspaceTabId>([
  "overview",
  "team",
  "milestones",
  "funding",
  "documents",
  "innovation",
  "outputs",
  "lab",
]);

export default function ResearchOpsProjectWorkspacePage() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const id = params.id;
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();

  const canViewProject = can("researchops.projects.view");
  const canViewFunding =
    can("researchops.projects.view") || can("researchops.funding.manage");
  const canViewLabTab = canViewLabOpsBookings(can) || canViewLabOpsInventory(can);

  const rawTab = (searchParams.get("tab") ?? "overview") as WorkspaceTabId;
  const initialTab: WorkspaceTabId = VALID_TABS.has(rawTab) ? rawTab : "overview";
  const [activeTab, setActiveTab] = useState<WorkspaceTabId>(initialTab);

  const projectQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "project", id)
      : ["idle"],
    queryFn: () => getResearchProject(id),
    enabled: Boolean(tenantId && id && canViewProject),
  });

  const integrationSummaryQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "integrations", "research-project", id)
      : ["idle"],
    queryFn: () => getResearchProjectIntegrationSummary(id),
    enabled: Boolean(tenantId && id && canViewProject && projectQuery.isSuccess),
    retry: false,
  });

  const campusesQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "campuses", "all") : ["idle"],
    queryFn: listAllOrganizationCampuses,
    enabled: Boolean(tenantId && canViewProject),
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "departments", "all") : ["idle"],
    queryFn: listAllOrganizationDepartments,
    enabled: Boolean(tenantId && canViewProject),
  });

  if (!auth?.active_tenant) {
    return (
      <EmptyState
        title="No active institutional workspace"
        description="Switch to an active institutional tenant to inspect this research project."
      />
    );
  }

  if (!canViewProject) {
    return (
      <EmptyState
        title="Research project access restricted"
        description="Your role requires researchops.projects.view to access the project workspace."
      />
    );
  }

  const project = projectQuery.data;
  const campusName = campusesQuery.data?.find((c) => c.id === project?.campus_id)?.name;
  const deptName = departmentsQuery.data?.find(
    (d) => d.id === project?.department_id
  )?.name;

  const refreshProject = () => {
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "project", id),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "integrations", "research-project", id),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "projects"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "dashboard"),
    });
  };

  const tabs: { id: WorkspaceTabId; label: string }[] = project
    ? [
        { id: "overview", label: "Overview & Lifecycle" },
        {
          id: "team",
          label: `Team & Guides (${project.active_members_count + project.active_guides_count})`,
        },
        { id: "milestones", label: `Milestones (${project.milestones_count})` },
        ...(canViewFunding
          ? [
              {
                id: "funding" as const,
                label: `Funding (${project.funding_grants_count})`,
              },
            ]
          : []),
        { id: "documents", label: `Documents (${project.documents_count})` },
        ...(project.project_type === "INNOVATION"
          ? [{ id: "innovation" as const, label: "Innovation & Prototypes" }]
          : []),
        { id: "outputs", label: "Outputs" },
        ...(canViewLabTab ? [{ id: "lab" as const, label: "Lab Resources" }] : []),
      ]
    : [];

  const resolvedTab: WorkspaceTabId =
    project && tabs.some((t) => t.id === activeTab) ? activeTab : "overview";

  return (
    <div className="space-y-6">
      <Link
        href="/researchops/projects"
        className="inline-flex items-center gap-2 text-[13px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
      >
        <ArrowLeft className="size-4" aria-hidden="true" />
        <span>All research projects</span>
      </Link>

      {projectQuery.isError ? (
        <ErrorState
          message={
            projectQuery.error instanceof Error
              ? projectQuery.error.message
              : "Unable to load research project."
          }
          requestId={
            projectQuery.error instanceof LabOpsClientError
              ? projectQuery.error.requestId
              : undefined
          }
          onRetry={() => void projectQuery.refetch()}
        />
      ) : null}

      {projectQuery.isLoading ? (
        <div role="status" aria-busy="true" className="space-y-4">
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-12 w-full" />
          <Skeleton className="h-64 w-full" />
        </div>
      ) : project ? (
        <>
          <header className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="outline" className="font-mono">
                {project.project_code}
              </Badge>
              <ProjectTypeBadge type={project.project_type} />
              <ProjectStatusBadge status={project.status} />
              {integrationSummaryQuery.data?.sponsorship.is_sponsored ? (
                <Badge variant="industryops" data-testid="researchops-sponsored-by-badge">
                  <Handshake className="size-3.5" aria-hidden="true" />
                  <span>
                    Sponsored By:{" "}
                    {integrationSummaryQuery.data.sponsorship.company_name ??
                      "Industry Partner"}
                  </span>
                </Badge>
              ) : null}
            </div>
            <h1 className="text-[24px] font-semibold leading-8 tracking-[-0.02em]">
              {project.title}
            </h1>
            <p className="text-[13px] text-[var(--muted-foreground)]">
              {[deptName, campusName, `Created by ${project.created_by_name}`]
                .filter(Boolean)
                .join(" · ")}
            </p>
          </header>

          <ProjectSponsorshipBanner
            summary={integrationSummaryQuery.data}
            isLoading={integrationSummaryQuery.isLoading}
            error={integrationSummaryQuery.error}
            onRetry={() => void integrationSummaryQuery.refetch()}
          />

          <div
            role="tablist"
            aria-label="Research project workspace sections"
            className="flex flex-wrap gap-2 border-b border-[var(--border)] pb-3"
          >
            {tabs.map((tab) => {
              const selected = resolvedTab === tab.id;
              return (
                <Button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  variant={selected ? "primary" : "outline"}
                  size="sm"
                  onClick={() => setActiveTab(tab.id)}
                >
                  {tab.label}
                </Button>
              );
            })}
          </div>

          <section aria-live="polite">
            {resolvedTab === "overview" ? (
              <ProjectOverviewAndLifecycleTab
                project={project}
                onMutated={refreshProject}
              />
            ) : null}
            {resolvedTab === "team" ? (
              <ProjectTeamAndGuidesTab project={project} onMutated={refreshProject} />
            ) : null}
            {resolvedTab === "milestones" ? (
              <ProjectMilestonesTab project={project} onMutated={refreshProject} />
            ) : null}
            {resolvedTab === "funding" ? (
              <ProjectFundingTab project={project} onMutated={refreshProject} />
            ) : null}
            {resolvedTab === "documents" ? (
              <ProjectDocumentsTab project={project} onMutated={refreshProject} />
            ) : null}
            {resolvedTab === "innovation" ? (
              <ProjectInnovationTab project={project} onMutated={refreshProject} />
            ) : null}
            {resolvedTab === "outputs" ? (
              <ProjectOutputsTab projectId={project.id} />
            ) : null}
            {resolvedTab === "lab" ? (
              <ProjectLabResourcesTab
                projectId={project.id}
                projectStatus={project.status}
              />
            ) : null}
          </section>
        </>
      ) : null}
    </div>
  );
}
