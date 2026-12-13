"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  BookOpen,
  CalendarDays,
  FileText,
  FlaskConical,
  Lightbulb,
  Users,
} from "lucide-react";
import Link from "next/link";
import { FormEvent, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { useAuth } from "@/lib/auth/context";
import type { components } from "@/lib/api/generated/v1";

type Project = components["schemas"]["ResearchProjectDetail"];
type ProjectUpdate = components["schemas"]["PatchedResearchProjectUpdateRequest"];
type Member = components["schemas"]["ProjectMember"];
type MemberList = components["schemas"]["PaginatedProjectMemberList"];
type Guide = components["schemas"]["ProjectGuide"];
type GuideList = components["schemas"]["PaginatedProjectGuideList"];
type Milestone = components["schemas"]["ResearchMilestone"];
type MilestoneList = components["schemas"]["PaginatedResearchMilestoneList"];
type MilestoneCreate = components["schemas"]["ResearchMilestoneCreateRequest"];
type FundingList = components["schemas"]["PaginatedResearchFundingList"];
type DocumentList = components["schemas"]["PaginatedProjectDocumentList"];
type PublicationList = components["schemas"]["PaginatedPublicationList"];
type PatentList = components["schemas"]["PaginatedPatentList"];
type PrototypeList = components["schemas"]["PaginatedPrototypeRecordList"];

const tabs = [
  ["overview", "Overview", FlaskConical],
  ["team", "Team & guides", Users],
  ["milestones", "Milestones", CalendarDays],
  ["funding", "Funding", BookOpen],
  ["documents", "Documents", FileText],
  ["outputs", "Publications & patents", BookOpen],
  ["innovation", "Innovation", Lightbulb],
  ["lab", "Lab resources", FlaskConical],
] as const;

export default function ResearchOpsProjectDetailPage() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const router = useRouter();
  const searchParams = useSearchParams();
  const tab = searchParams.get("tab") ?? "overview";
  const { auth, can, canAny } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();
  const [saving, setSaving] = useState(false);
  const [milestoneForm, setMilestoneForm] = useState({
    title: "",
    description: "",
    due_date: "",
  });
  const [outcomeSummary, setOutcomeSummary] = useState("");

  const projectQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "project", id)
      : ["idle"],
    queryFn: () => apiFetch<Project>(`/researchops/projects/${id}/`),
    enabled: Boolean(tenantId && id && can("researchops.projects.view")),
  });
  const project = projectQuery.data;
  const membersQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "project-members", id)
      : ["idle"],
    queryFn: () => apiFetch<MemberList>(`/researchops/projects/${id}/members/`),
    enabled: Boolean(project && tab === "team"),
  });
  const guidesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "project-guides", id)
      : ["idle"],
    queryFn: () => apiFetch<GuideList>(`/researchops/projects/${id}/guides/`),
    enabled: Boolean(project && tab === "team"),
  });
  const milestonesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "project-milestones", id)
      : ["idle"],
    queryFn: () => apiFetch<MilestoneList>(`/researchops/projects/${id}/milestones/`),
    enabled: Boolean(project && tab === "milestones"),
  });
  const fundingQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "project-funding", id)
      : ["idle"],
    queryFn: () => apiFetch<FundingList>(`/researchops/projects/${id}/funding/`),
    enabled: Boolean(project && tab === "funding"),
  });
  const documentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "project-documents", id)
      : ["idle"],
    queryFn: () => apiFetch<DocumentList>(`/researchops/projects/${id}/documents/`),
    enabled: Boolean(project && tab === "documents"),
  });
  const publicationsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "project-publications", id)
      : ["idle"],
    queryFn: () =>
      apiFetch<PublicationList>(`/researchops/publications/?research_project_id=${id}`),
    enabled: Boolean(project && tab === "outputs"),
  });
  const patentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "project-patents", id)
      : ["idle"],
    queryFn: () =>
      apiFetch<PatentList>(`/researchops/patents/?research_project_id=${id}`),
    enabled: Boolean(project && tab === "outputs"),
  });
  const prototypesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "project-prototypes", id)
      : ["idle"],
    queryFn: () => apiFetch<PrototypeList>(`/researchops/projects/${id}/prototypes/`),
    enabled: Boolean(
      project && tab === "innovation" && project.project_type === "INNOVATION"
    ),
  });
  const innovationQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "project-innovation", id)
      : ["idle"],
    queryFn: () =>
      apiFetch<components["schemas"]["InnovationProject"]>(
        `/researchops/projects/${id}/innovation/`
      ),
    enabled: Boolean(
      project && tab === "innovation" && project.project_type === "INNOVATION"
    ),
  });
  const bookingsAllowed = canAny(
    "labops.bookings.request",
    "labops.bookings.approve",
    "labops.laboratories.view",
    "labops.assets.view"
  );
  const stockAllowed = can("labops.inventory.view");
  const bookingsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "project-lab-bookings", id)
      : ["idle"],
    queryFn: () => apiFetch<unknown>(`/labops/bookings/?research_project_id=${id}`),
    enabled: Boolean(project && tab === "lab" && bookingsAllowed),
  });
  const stockQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "project-stock-usage", id)
      : ["idle"],
    queryFn: () =>
      apiFetch<unknown>(`/labops/stock-transactions/?research_project_id=${id}`),
    enabled: Boolean(project && tab === "lab" && stockAllowed),
  });

  const openTab = (next: string) =>
    router.push(`/researchops/projects/${id}?tab=${next}`);
  const refreshProject = async () =>
    queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "project", id),
    });
  const updateProject = async (payload: ProjectUpdate) => {
    if (!project) return;
    setSaving(true);
    try {
      await apiFetch<Project>(`/researchops/projects/${id}/`, {
        method: "PATCH",
        body: { ...payload, expected_updated_at: project.updated_at },
      });
      await refreshProject();
    } finally {
      setSaving(false);
    }
  };
  const addMilestone = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const payload: MilestoneCreate = {
      title: milestoneForm.title.trim(),
      description: milestoneForm.description.trim(),
      due_date: milestoneForm.due_date,
      sort_order: 0,
      status: "PENDING",
    };
    await apiFetch<Milestone>(`/researchops/projects/${id}/milestones/`, {
      method: "POST",
      body: payload,
    });
    setMilestoneForm({ title: "", description: "", due_date: "" });
    await queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "project-milestones", id),
    });
    await refreshProject();
  };

  if (!auth?.active_tenant)
    return (
      <EmptyState
        title="No active institutional workspace"
        description="Switch to an active institution to open a research project."
      />
    );
  if (!can("researchops.projects.view"))
    return (
      <EmptyState
        title="Project access required"
        description="Your role cannot view ResearchOps project workspaces."
      />
    );

  return (
    <div className="space-y-5">
      <Link
        href="/researchops/projects"
        className="inline-flex items-center gap-2 text-[13px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
      >
        <ArrowLeft className="size-4" aria-hidden="true" /> Project explorer
      </Link>
      {projectQuery.isError ? (
        <ErrorState
          message={
            projectQuery.error instanceof Error
              ? projectQuery.error.message
              : "Unable to load project."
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
        <div
          aria-busy="true"
          className="h-48 animate-pulse rounded border bg-[var(--muted)]"
        />
      ) : project ? (
        <>
          <header className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="researchops">
                  {project.project_type.replace("_", " ")}
                </Badge>
                <Badge
                  variant={
                    project.status === "COMPLETED"
                      ? "success"
                      : project.status === "ON_HOLD"
                        ? "warning"
                        : "outline"
                  }
                >
                  {project.status}
                </Badge>
                <span className="font-mono text-[11px] text-[var(--muted-foreground)]">
                  {project.project_code}
                </span>
              </div>
              <h1 className="mt-2 text-[24px] font-semibold tracking-[-0.02em]">
                {project.title}
              </h1>
              <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
                Principal investigator:{" "}
                {project.principal_investigator_name ?? "Not assigned"} · Created by{" "}
                {project.created_by_name}
              </p>
            </div>
            {can("researchops.projects.approve") ? (
              <Button
                variant="outline"
                disabled={
                  project.status === "COMPLETED" ||
                  project.status === "CANCELLED" ||
                  project.status === "REJECTED"
                }
                onClick={() =>
                  void updateProject({
                    status:
                      project.status === "DRAFT"
                        ? "PROPOSED"
                        : project.status === "PROPOSED"
                          ? "UNDER_REVIEW"
                          : project.status === "UNDER_REVIEW"
                            ? "APPROVED"
                            : project.status === "APPROVED"
                              ? "IN_PROGRESS"
                              : project.status === "IN_PROGRESS"
                                ? "ON_HOLD"
                                : "IN_PROGRESS",
                  })
                }
              >
                Advance lifecycle
              </Button>
            ) : null}
          </header>

          <nav
            aria-label="Project workspace sections"
            className="flex gap-1 overflow-x-auto border-b border-[var(--border)] pb-2"
          >
            {tabs
              .filter(
                ([key]) => key !== "innovation" || project.project_type === "INNOVATION"
              )
              .map(([key, label, Icon]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => openTab(key)}
                  aria-current={tab === key ? "page" : undefined}
                  className={`inline-flex shrink-0 items-center gap-2 rounded px-3 py-2 text-[12px] font-medium ${tab === key ? "bg-[var(--primary-subtle)] text-[var(--primary)]" : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]"}`}
                >
                  <Icon className="size-3.5" aria-hidden="true" />
                  {label}
                </button>
              ))}
          </nav>

          {tab === "overview" ? (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
              <Card className="lg:col-span-2">
                <CardHeader>
                  <CardTitle as="h2">Project overview</CardTitle>
                  <CardDescription>Core project metadata and ownership.</CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                  <p className="whitespace-pre-wrap text-[13px] leading-6">
                    {project.description || "No project description provided."}
                  </p>
                  <div className="grid grid-cols-2 gap-3 text-[13px]">
                    <p>
                      <span className="block text-[11px] text-[var(--muted-foreground)]">
                        Start date
                      </span>
                      {project.start_date ?? "—"}
                    </p>
                    <p>
                      <span className="block text-[11px] text-[var(--muted-foreground)]">
                        Expected end
                      </span>
                      {project.expected_end_date ?? "—"}
                    </p>
                    <p>
                      <span className="block text-[11px] text-[var(--muted-foreground)]">
                        Active members
                      </span>
                      {project.active_members_count}
                    </p>
                    <p>
                      <span className="block text-[11px] text-[var(--muted-foreground)]">
                        Guides
                      </span>
                      {project.active_guides_count}
                    </p>
                  </div>
                  {project.status === "COMPLETED" ? (
                    <div className="rounded border border-[var(--info)] bg-[var(--info-subtle)] p-3">
                      <p className="text-[12px] font-semibold">
                        Completed project — structural fields are locked
                      </p>
                      <p className="mt-1 text-[12px]">
                        Authorized owners and approvers may update the audited outcome
                        summary.
                      </p>
                      <textarea
                        aria-label="Outcome summary"
                        className="mt-2 min-h-24 w-full rounded border border-[var(--border)] bg-[var(--card)] p-2 text-[13px]"
                        value={outcomeSummary || project.outcome_summary}
                        onChange={(event) => setOutcomeSummary(event.target.value)}
                      />
                      <Button
                        className="mt-2"
                        size="sm"
                        disabled={
                          !can("researchops.projects.approve") &&
                          project.principal_investigator_id !== auth.membership?.id
                        }
                        isLoading={saving}
                        onClick={() =>
                          void updateProject({
                            outcome_summary: outcomeSummary || project.outcome_summary,
                          })
                        }
                      >
                        Save outcome summary
                      </Button>
                    </div>
                  ) : null}
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle as="h2">Workspace summary</CardTitle>
                </CardHeader>
                <CardContent className="space-y-3 text-[13px]">
                  <p>{project.milestones_count} milestones</p>
                  <p>{project.funding_grants_count} funding grants</p>
                  <p>{project.documents_count} documents</p>
                  <p>Primary guide: {project.primary_guide_name ?? "Not assigned"}</p>
                </CardContent>
              </Card>
              <Card className="lg:col-span-3">
                <CardHeader>
                  <CardTitle as="h2">Lifecycle history</CardTitle>
                  <CardDescription>Immutable status transition history.</CardDescription>
                </CardHeader>
                <CardContent>
                  <ol className="space-y-3">
                    {project.status_history.map((entry) => (
                      <li
                        key={entry.id}
                        className="flex gap-3 border-l-2 border-[var(--border)] pl-4"
                      >
                        <div>
                          <p className="text-[13px] font-medium">
                            {entry.from_status ?? "Created"} → {entry.to_status}
                          </p>
                          <p className="text-[12px] text-[var(--muted-foreground)]">
                            {entry.changed_by_name} ·{" "}
                            {new Date(entry.changed_at).toLocaleString("en-IN")}
                          </p>
                          {entry.remarks ? (
                            <p className="mt-1 text-[12px]">{entry.remarks}</p>
                          ) : null}
                        </div>
                      </li>
                    ))}
                  </ol>
                </CardContent>
              </Card>
            </div>
          ) : null}

          {tab === "team" ? (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <Card>
                <CardHeader>
                  <CardTitle as="h2">Project members</CardTitle>
                  <CardDescription>
                    Staff and student participant assignments.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {membersQuery.isLoading ? (
                    "Loading members…"
                  ) : membersQuery.data?.results.length ? (
                    <div className="space-y-2">
                      {membersQuery.data.results.map((member: Member) => (
                        <div
                          key={member.id}
                          className="flex items-center justify-between gap-2 rounded border p-3"
                        >
                          <div>
                            <p className="text-[13px] font-medium">
                              {member.display_name}
                            </p>
                            <p className="text-[11px] text-[var(--muted-foreground)]">
                              {member.participant_type} · {member.member_role}
                            </p>
                          </div>
                          <Badge variant={member.is_active ? "success" : "outline"}>
                            {member.is_active ? "Active" : "Inactive"}
                          </Badge>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <EmptyState
                      title="No project members"
                      description="No staff or student participants are assigned yet."
                    />
                  )}
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle as="h2">Faculty guides</CardTitle>
                  <CardDescription>Primary and co-guide assignments.</CardDescription>
                </CardHeader>
                <CardContent>
                  {guidesQuery.isLoading ? (
                    "Loading guides…"
                  ) : guidesQuery.data?.results.length ? (
                    <div className="space-y-2">
                      {guidesQuery.data.results.map((guide: Guide) => (
                        <div key={guide.id} className="rounded border p-3">
                          <p className="text-[13px] font-medium">{guide.guide_name}</p>
                          <p className="text-[11px] text-[var(--muted-foreground)]">
                            {guide.guide_role.replace("_", " ")} ·{" "}
                            {guide.guide_designation}
                          </p>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <EmptyState
                      title="No guides assigned"
                      description="No active faculty guides are linked to this project."
                    />
                  )}
                </CardContent>
              </Card>
            </div>
          ) : null}

          {tab === "milestones" ? (
            <Card>
              <CardHeader>
                <CardTitle as="h2">Milestones</CardTitle>
                <CardDescription>
                  Project delivery schedule and overdue tracking.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                {can("researchops.projects.update") &&
                !auth.subscription?.is_write_restricted ? (
                  <form
                    className="grid grid-cols-1 gap-2 sm:grid-cols-4"
                    onSubmit={(event) => void addMilestone(event)}
                  >
                    <Input
                      required
                      placeholder="Milestone title"
                      value={milestoneForm.title}
                      onChange={(event) =>
                        setMilestoneForm({ ...milestoneForm, title: event.target.value })
                      }
                    />
                    <Input
                      type="date"
                      required
                      value={milestoneForm.due_date}
                      onChange={(event) =>
                        setMilestoneForm({
                          ...milestoneForm,
                          due_date: event.target.value,
                        })
                      }
                    />
                    <Input
                      placeholder="Description (optional)"
                      value={milestoneForm.description}
                      onChange={(event) =>
                        setMilestoneForm({
                          ...milestoneForm,
                          description: event.target.value,
                        })
                      }
                    />
                    <Button type="submit">Add milestone</Button>
                  </form>
                ) : null}
                {milestonesQuery.isLoading ? (
                  "Loading milestones…"
                ) : milestonesQuery.data?.results.length ? (
                  <div className="space-y-2">
                    {milestonesQuery.data.results.map((milestone: Milestone) => (
                      <div
                        key={milestone.id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded border p-3"
                      >
                        <div>
                          <p className="text-[13px] font-medium">{milestone.title}</p>
                          <p className="text-[11px] text-[var(--muted-foreground)]">
                            Due {milestone.due_date}
                          </p>
                        </div>
                        <Badge
                          variant={
                            milestone.status === "OVERDUE"
                              ? "destructive"
                              : milestone.status === "COMPLETED"
                                ? "success"
                                : "outline"
                          }
                        >
                          {milestone.status}
                        </Badge>
                      </div>
                    ))}
                  </div>
                ) : (
                  <EmptyState
                    title="No milestones yet"
                    description="Add milestones to track project delivery."
                  />
                )}
              </CardContent>
            </Card>
          ) : null}

          {tab === "funding" ? (
            <Card>
              <CardHeader>
                <CardTitle as="h2">Funding grants</CardTitle>
                <CardDescription>
                  Allocation and ledger balances. Transactions are immutable append-only
                  records.
                </CardDescription>
              </CardHeader>
              <CardContent>
                {fundingQuery.isLoading ? (
                  "Loading funding…"
                ) : fundingQuery.data?.results.length ? (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-[13px]">
                      <thead>
                        <tr className="border-b text-[11px] uppercase">
                          <th className="p-2">Agency</th>
                          <th className="p-2">Source</th>
                          <th className="p-2">Allocated</th>
                          <th className="p-2">Spent</th>
                          <th className="p-2">Remaining</th>
                          <th className="p-2">Status</th>
                        </tr>
                      </thead>
                      <tbody>
                        {fundingQuery.data.results.map((grant) => (
                          <tr key={grant.id} className="border-b">
                            <td className="p-2">{grant.funding_agency}</td>
                            <td className="p-2">{grant.source_type}</td>
                            <td className="p-2">
                              {grant.currency}{" "}
                              {(grant.allocated_amount_paise / 100).toLocaleString(
                                "en-IN"
                              )}
                            </td>
                            <td className="p-2">
                              {(grant.spent_paise / 100).toLocaleString("en-IN")}
                            </td>
                            <td className="p-2">
                              {(grant.remaining_allocated_paise / 100).toLocaleString(
                                "en-IN"
                              )}
                            </td>
                            <td className="p-2">
                              <Badge variant="outline">{grant.status}</Badge>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <EmptyState
                    title="No funding grants"
                    description="No research funding is linked to this project."
                  />
                )}
              </CardContent>
            </Card>
          ) : null}

          {tab === "documents" ? (
            <Card>
              <CardHeader>
                <CardTitle as="h2">Project documents</CardTitle>
                <CardDescription>
                  Document metadata and scan state. Uploads use the approved two-step file
                  flow.
                </CardDescription>
              </CardHeader>
              <CardContent>
                {documentsQuery.isLoading ? (
                  "Loading documents…"
                ) : documentsQuery.data?.results.length ? (
                  <div className="space-y-2">
                    {documentsQuery.data.results.map((doc) => (
                      <div
                        key={doc.id}
                        className="flex items-center justify-between gap-2 rounded border p-3"
                      >
                        <div>
                          <p className="text-[13px] font-medium">{doc.title}</p>
                          <p className="text-[11px] text-[var(--muted-foreground)]">
                            {doc.original_filename} · {(doc.size_bytes / 1024).toFixed(1)}{" "}
                            KB
                          </p>
                        </div>
                        <Badge
                          variant={doc.scan_status === "CLEAN" ? "success" : "warning"}
                        >
                          {doc.scan_status}
                        </Badge>
                      </div>
                    ))}
                  </div>
                ) : (
                  <EmptyState
                    title="No project documents"
                    description="No documents have been attached to this project."
                  />
                )}
              </CardContent>
            </Card>
          ) : null}

          {tab === "outputs" ? (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <Card>
                <CardHeader>
                  <CardTitle as="h2">Publications</CardTitle>
                </CardHeader>
                <CardContent>
                  {publicationsQuery.isLoading ? (
                    "Loading publications…"
                  ) : publicationsQuery.data?.results.length ? (
                    publicationsQuery.data.results.map((item) => (
                      <div key={item.id} className="border-b py-2">
                        <p className="text-[13px] font-medium">{item.title}</p>
                        <p className="text-[11px] text-[var(--muted-foreground)]">
                          {item.publication_type} · {item.publication_year} ·{" "}
                          {item.verification_status}
                        </p>
                      </div>
                    ))
                  ) : (
                    <EmptyState
                      title="No linked publications"
                      description="No publications are linked to this project."
                    />
                  )}
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle as="h2">Patents</CardTitle>
                </CardHeader>
                <CardContent>
                  {patentsQuery.isLoading ? (
                    "Loading patents…"
                  ) : patentsQuery.data?.results.length ? (
                    patentsQuery.data.results.map((item) => (
                      <div key={item.id} className="border-b py-2">
                        <p className="text-[13px] font-medium">{item.title}</p>
                        <p className="text-[11px] text-[var(--muted-foreground)]">
                          {item.jurisdiction} · {item.status} · {item.verification_status}
                        </p>
                      </div>
                    ))
                  ) : (
                    <EmptyState
                      title="No linked patents"
                      description="No patents are linked to this project."
                    />
                  )}
                </CardContent>
              </Card>
            </div>
          ) : null}

          {tab === "innovation" && project.project_type === "INNOVATION" ? (
            <div className="space-y-4">
              <Card>
                <CardHeader>
                  <CardTitle as="h2">Innovation profile</CardTitle>
                  <CardDescription>
                    Technology readiness and incubation metadata.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {innovationQuery.data ? (
                    <div className="grid grid-cols-2 gap-3 text-[13px]">
                      <p>
                        TRL level <strong>{innovationQuery.data.trl_level}</strong>
                      </p>
                      <p>
                        Incubation stage{" "}
                        <strong>{innovationQuery.data.incubation_stage}</strong>
                      </p>
                      <p className="col-span-2">
                        Target sector: {innovationQuery.data.target_sector || "—"}
                      </p>
                      <p className="col-span-2">
                        {innovationQuery.data.problem_statement}
                      </p>
                    </div>
                  ) : (
                    "Innovation profile unavailable."
                  )}
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle as="h2">Prototype records</CardTitle>
                </CardHeader>
                <CardContent>
                  {prototypesQuery.data?.results.length ? (
                    prototypesQuery.data.results.map((item) => (
                      <div key={item.id} className="border-b py-2">
                        <p className="text-[13px] font-medium">
                          {item.name} · {item.version_label}
                        </p>
                        <p className="text-[11px] text-[var(--muted-foreground)]">
                          {item.status} · {item.demonstration_date ?? "No demo date"}
                        </p>
                      </div>
                    ))
                  ) : (
                    <EmptyState
                      title="No prototypes recorded"
                      description="Prototype tracking is available for innovation projects."
                    />
                  )}
                </CardContent>
              </Card>
            </div>
          ) : null}

          {tab === "lab" ? (
            <Card>
              <CardHeader>
                <CardTitle as="h2">Lab resources (read-only)</CardTitle>
                <CardDescription>
                  LabOps booking and consumable usage links, gated by your existing LabOps
                  permissions.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                <div>
                  <h3 className="text-[13px] font-semibold">Bookings</h3>
                  {bookingsAllowed ? (
                    bookingsQuery.isLoading ? (
                      "Loading…"
                    ) : (
                      <pre className="mt-2 max-h-56 overflow-auto rounded bg-[var(--muted)] p-3 text-[11px]">
                        {JSON.stringify(bookingsQuery.data ?? [], null, 2)}
                      </pre>
                    )
                  ) : (
                    <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
                      Your role does not have LabOps booking or laboratory read access. No
                      request was made.
                    </p>
                  )}
                </div>
                <div>
                  <h3 className="text-[13px] font-semibold">Stock usage</h3>
                  {stockAllowed ? (
                    stockQuery.isLoading ? (
                      "Loading…"
                    ) : (
                      <pre className="mt-2 max-h-56 overflow-auto rounded bg-[var(--muted)] p-3 text-[11px]">
                        {JSON.stringify(stockQuery.data ?? [], null, 2)}
                      </pre>
                    )
                  ) : (
                    <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
                      Your role does not have LabOps inventory read access. No request was
                      made.
                    </p>
                  )}
                </div>
              </CardContent>
            </Card>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
