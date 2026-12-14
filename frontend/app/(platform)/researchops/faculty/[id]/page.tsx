"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Edit3, FolderKanban } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  ProjectStatusBadge,
  ProjectTypeBadge,
} from "@/components/researchops/ResearchOpsBadges";
import { ResearchOpsFacultyEditDialog } from "@/components/researchops/ResearchOpsFacultyDialogs";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { StatCard } from "@/components/shared/StatCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  getFacultyProfile,
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

export default function ResearchOpsFacultyDetailPage() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();

  const canView = can("researchops.projects.view") || can("researchops.profiles.manage");
  const canApproveProjects = can("researchops.projects.approve");
  const [editOpen, setEditOpen] = useState(false);

  const detailQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "faculty", id)
      : ["idle"],
    queryFn: () => getFacultyProfile(id),
    enabled: Boolean(tenantId && id && canView),
  });

  const campusesQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "campuses", "all") : ["idle"],
    queryFn: listAllOrganizationCampuses,
    enabled: Boolean(tenantId && canView),
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "departments", "all") : ["idle"],
    queryFn: listAllOrganizationDepartments,
    enabled: Boolean(tenantId && canView),
  });

  if (!auth?.active_tenant) {
    return (
      <EmptyState
        title="No active institutional workspace"
        description="Switch to an active institutional tenant to view this faculty profile."
      />
    );
  }

  if (!canView) {
    return (
      <EmptyState
        title="Faculty profile access required"
        description="Your role cannot view scoped faculty research profiles."
      />
    );
  }

  const profile = detailQuery.data;
  const isSelfProfile = Boolean(
    auth?.membership?.id && profile?.membership_id === auth.membership.id
  );
  // Backend requires researchops.projects.approve to update colleague faculty profiles.
  const canEdit =
    can("researchops.profiles.manage") && (canApproveProjects || isSelfProfile);
  const campusName = campusesQuery.data?.find((c) => c.id === profile?.campus_id)?.name;
  const deptName = departmentsQuery.data?.find(
    (d) => d.id === profile?.department_id
  )?.name;

  return (
    <div className="space-y-6">
      <Link
        href="/researchops/faculty"
        className="inline-flex items-center gap-2 text-[13px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
      >
        <ArrowLeft className="size-4" aria-hidden="true" />
        <span>Faculty directory</span>
      </Link>

      {detailQuery.isError ? (
        <ErrorState
          message={
            detailQuery.error instanceof Error
              ? detailQuery.error.message
              : "Unable to load faculty profile."
          }
          requestId={
            detailQuery.error instanceof LabOpsClientError
              ? detailQuery.error.requestId
              : undefined
          }
          onRetry={() => void detailQuery.refetch()}
        />
      ) : null}

      {detailQuery.isLoading ? (
        <div role="status" aria-busy="true" className="space-y-4">
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-44 w-full" />
        </div>
      ) : profile ? (
        <>
          <header className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <Badge variant="researchops">Faculty Researcher</Badge>
              <h1 className="mt-2 text-[24px] font-semibold leading-8 tracking-[-0.02em]">
                {profile.full_name}
              </h1>
              <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
                {[
                  profile.designation,
                  profile.highest_qualification,
                  deptName,
                  campusName,
                ]
                  .filter(Boolean)
                  .join(" · ") || "Academic member"}
              </p>
            </div>
            {canEdit ? (
              <Button variant="outline" onClick={() => setEditOpen(true)}>
                <Edit3 className="size-4" aria-hidden="true" />
                <span>Edit Profile</span>
              </Button>
            ) : null}
          </header>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard label="Active Projects" value={profile.active_projects_count} />
            <StatCard
              label="Completed Projects"
              value={profile.completed_projects_count}
            />
            <StatCard
              label="Verified Publications"
              value={profile.verified_publications_count}
              helperText={`${profile.submitted_publications_count} submitted pending`}
            />
            <StatCard
              label="Verified Patents"
              value={profile.verified_patents_count}
              helperText={`${profile.granted_patents_count} granted`}
            />
          </div>

          <Card>
            <CardHeader>
              <CardTitle as="h2">Identifiers &amp; Research Focus</CardTitle>
              <CardDescription>
                Scoped research areas, ORCID/Scopus references, and academic bio.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4 text-[13px]">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                <div>
                  <p className="text-[11px] uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                    Employee Code
                  </p>
                  <p className="mt-1 font-mono">{profile.employee_code || "—"}</p>
                </div>
                <div>
                  <p className="text-[11px] uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                    ORCID iD
                  </p>
                  <p className="mt-1 font-mono">{profile.orcid_id || "—"}</p>
                </div>
                <div>
                  <p className="text-[11px] uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                    Scopus ID
                  </p>
                  <p className="mt-1 font-mono">{profile.scopus_id || "—"}</p>
                </div>
              </div>

              {profile.google_scholar_url ? (
                <div>
                  <p className="text-[11px] uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                    Google Scholar Profile
                  </p>
                  <a
                    href={profile.google_scholar_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="mt-1 inline-block text-[var(--primary)] underline underline-offset-2"
                  >
                    {profile.google_scholar_url}
                  </a>
                </div>
              ) : null}

              <div>
                <p className="mb-1.5 text-[11px] uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                  Research Areas
                </p>
                {profile.research_areas.length ? (
                  <div className="flex flex-wrap gap-1.5">
                    {profile.research_areas.map((area) => (
                      <Badge key={area} variant="outline">
                        {area}
                      </Badge>
                    ))}
                  </div>
                ) : (
                  <p className="text-[var(--muted-foreground)]">
                    No research areas recorded.
                  </p>
                )}
              </div>

              {profile.bio ? (
                <div>
                  <p className="mb-1 text-[11px] uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                    Bio
                  </p>
                  <p className="whitespace-pre-wrap text-[var(--foreground)]">
                    {profile.bio}
                  </p>
                </div>
              ) : null}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle as="h2">Associated Research Projects</CardTitle>
              <CardDescription>
                Scoped projects led as PI or supervised as Primary/Co-Guide.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {profile.projects.length ? (
                <div className="space-y-2">
                  {profile.projects.map((proj) => (
                    <Link
                      key={proj.id}
                      href={`/researchops/projects/${proj.id}`}
                      className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--border)] p-3 transition-colors hover:bg-[var(--muted)]/40"
                    >
                      <div>
                        <p className="text-[14px] font-medium text-[var(--foreground)]">
                          {proj.title}
                        </p>
                        <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
                          {proj.project_code} ·{" "}
                          {proj.roles.length ? proj.roles.join(", ") : "Participant"}
                        </p>
                      </div>
                      <div className="flex flex-wrap gap-2">
                        <ProjectTypeBadge type={proj.project_type} />
                        <ProjectStatusBadge status={proj.status} />
                      </div>
                    </Link>
                  ))}
                </div>
              ) : (
                <EmptyState
                  icon={<FolderKanban className="size-5" aria-hidden="true" />}
                  title="No scoped projects"
                  description="No ResearchOps projects within your scope are linked to this faculty researcher."
                />
              )}
            </CardContent>
          </Card>

          <ResearchOpsFacultyEditDialog
            open={editOpen}
            onClose={() => setEditOpen(false)}
            profile={profile}
            onRefreshStale={() => void detailQuery.refetch()}
            onSuccess={() => {
              void queryClient.invalidateQueries({
                queryKey: tenantQueryKey(tenantId, "researchops", "faculty", id),
              });
              void queryClient.invalidateQueries({
                queryKey: tenantQueryKey(tenantId, "researchops", "faculty"),
              });
            }}
          />
        </>
      ) : null}
    </div>
  );
}
