"use client";

import { useQuery } from "@tanstack/react-query";
import {
  ArrowLeft,
  BookOpen,
  ExternalLink,
  FileCheck2,
  FlaskConical,
  GraduationCap,
} from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { useAuth } from "@/lib/auth/context";
import type { components } from "@/lib/api/generated/v1";

type FacultyDetail = components["schemas"]["FacultyProfileAggregated"];

export default function ResearchOpsFacultyDetailPage() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const { auth, canAny } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const query = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "faculty-profile", id)
      : ["idle"],
    queryFn: () => apiFetch<FacultyDetail>(`/researchops/faculty-profiles/${id}/`),
    enabled: Boolean(
      tenantId && id && canAny("researchops.projects.view", "researchops.profiles.manage")
    ),
  });

  if (!auth?.active_tenant)
    return (
      <EmptyState
        title="No active institutional workspace"
        description="Switch to an active institution to view this faculty profile."
      />
    );
  if (!canAny("researchops.projects.view", "researchops.profiles.manage"))
    return (
      <EmptyState
        title="Faculty profile access required"
        description="Your role does not have permission to view faculty profiles."
      />
    );

  return (
    <div className="space-y-5">
      <Link
        href="/researchops/faculty"
        className="inline-flex items-center gap-2 text-[13px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
      >
        <ArrowLeft className="size-4" aria-hidden="true" /> Faculty directory
      </Link>
      {query.isError ? (
        <ErrorState
          message={
            query.error instanceof Error
              ? query.error.message
              : "Unable to load faculty profile."
          }
          requestId={
            query.error instanceof LabOpsClientError ? query.error.requestId : undefined
          }
          onRetry={() => void query.refetch()}
        />
      ) : null}
      {query.isLoading ? (
        <div
          aria-busy="true"
          className="h-64 animate-pulse rounded border bg-[var(--muted)]"
        />
      ) : query.data ? (
        <>
          <header>
            <Badge variant="researchops">Faculty profile</Badge>
            <h1 className="mt-2 text-[24px] font-semibold">{query.data.full_name}</h1>
            <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
              {query.data.designation || "Faculty member"} ·{" "}
              {query.data.highest_qualification || "Qualification not specified"}
            </p>
          </header>
          <section className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Card>
              <CardHeader className="pb-2">
                <CardTitle>Active projects</CardTitle>
              </CardHeader>
              <CardContent>
                <p className="text-[24px] font-semibold tabular-nums">
                  {query.data.active_projects_count}
                </p>
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardTitle>Completed projects</CardTitle>
              </CardHeader>
              <CardContent>
                <p className="text-[24px] font-semibold tabular-nums">
                  {query.data.completed_projects_count}
                </p>
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardTitle>Verified publications</CardTitle>
              </CardHeader>
              <CardContent>
                <p className="text-[24px] font-semibold tabular-nums">
                  {query.data.verified_publications_count}
                </p>
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardTitle>Verified patents</CardTitle>
              </CardHeader>
              <CardContent>
                <p className="text-[24px] font-semibold tabular-nums">
                  {query.data.verified_patents_count}
                </p>
              </CardContent>
            </Card>
          </section>
          <Card>
            <CardHeader>
              <CardTitle as="h2">Research profile</CardTitle>
              <CardDescription>
                Institutional academic identifiers and research interests.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <div>
                <p className="text-[11px] font-semibold uppercase text-[var(--muted-foreground)]">
                  Research areas
                </p>
                <div className="mt-2 flex flex-wrap gap-2">
                  {query.data.research_areas.length ? (
                    query.data.research_areas.map((area) => (
                      <Badge key={area} variant="outline">
                        {area}
                      </Badge>
                    ))
                  ) : (
                    <span className="text-[13px]">Not specified</span>
                  )}
                </div>
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <p className="text-[13px]">
                  <span className="block text-[11px] text-[var(--muted-foreground)]">
                    ORCID
                  </span>
                  {query.data.orcid_id || "—"}
                </p>
                <p className="text-[13px]">
                  <span className="block text-[11px] text-[var(--muted-foreground)]">
                    Scopus ID
                  </span>
                  {query.data.scopus_id || "—"}
                </p>
                <div className="text-[13px]">
                  <span className="block text-[11px] text-[var(--muted-foreground)]">
                    Google Scholar
                  </span>
                  {query.data.google_scholar_url ? (
                    <a
                      className="inline-flex items-center gap-1 text-[var(--primary)] underline"
                      href={query.data.google_scholar_url}
                      target="_blank"
                      rel="noreferrer"
                    >
                      Open profile <ExternalLink className="size-3" aria-hidden="true" />
                    </a>
                  ) : (
                    "—"
                  )}
                </div>
              </div>
              {query.data.bio ? (
                <p className="text-[13px] leading-6">{query.data.bio}</p>
              ) : null}
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <div className="flex items-center gap-2">
                <FlaskConical
                  className="size-4 text-[var(--module-researchops)]"
                  aria-hidden="true"
                />
                <CardTitle as="h2">Research projects</CardTitle>
              </div>
              <CardDescription>
                Scoped projects associated with this faculty member.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {query.data.projects.length ? (
                <div className="space-y-2">
                  {query.data.projects.map((project) => (
                    <div
                      key={project.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--border)] p-3"
                    >
                      <div>
                        <p className="font-medium text-[13px]">{project.title}</p>
                        <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
                          {project.project_code} · {project.roles.join(", ")}
                        </p>
                      </div>
                      <div className="flex items-center gap-2">
                        <Badge variant="outline">{project.status}</Badge>
                        <Link
                          className="text-[12px] text-[var(--primary)] underline"
                          href={`/researchops/projects/${project.id}`}
                        >
                          Open
                        </Link>
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <EmptyState
                  icon={<GraduationCap className="size-5" />}
                  title="No linked projects"
                  description="No scoped research projects are currently linked to this faculty profile."
                />
              )}
            </CardContent>
          </Card>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Card>
              <CardHeader>
                <div className="flex items-center gap-2">
                  <BookOpen className="size-4" aria-hidden="true" />
                  <CardTitle>Publications</CardTitle>
                </div>
              </CardHeader>
              <CardContent>
                <p className="text-[13px]">
                  {query.data.verified_publications_count} verified ·{" "}
                  {query.data.submitted_publications_count} pending
                </p>
                <Link
                  href="/researchops/publications"
                  className="mt-2 inline-block text-[12px] text-[var(--primary)] underline"
                >
                  Open publications
                </Link>
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <div className="flex items-center gap-2">
                  <FileCheck2 className="size-4" aria-hidden="true" />
                  <CardTitle>Patents</CardTitle>
                </div>
              </CardHeader>
              <CardContent>
                <p className="text-[13px]">
                  {query.data.verified_patents_count} verified ·{" "}
                  {query.data.granted_patents_count} granted
                </p>
                <Link
                  href="/researchops/patents"
                  className="mt-2 inline-block text-[12px] text-[var(--primary)] underline"
                >
                  Open patents
                </Link>
              </CardContent>
            </Card>
          </div>
        </>
      ) : null}
    </div>
  );
}
