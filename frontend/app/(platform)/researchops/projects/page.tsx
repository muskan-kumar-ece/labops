"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderKanban, Plus, Search } from "lucide-react";
import Link from "next/link";
import { FormEvent, useState } from "react";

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
import { Select } from "@/components/ui/select";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { useAuth } from "@/lib/auth/context";
import type { components } from "@/lib/api/generated/v1";

type Project = components["schemas"]["ResearchProjectSummary"];
type ProjectCreate = components["schemas"]["ResearchProjectCreateRequest"];
type ProjectList = components["schemas"]["PaginatedResearchProjectSummaryList"];
type MemberList = components["schemas"]["PaginatedResearchOpsMemberCandidateList"];
type ProjectType = ProjectCreate["project_type"];

const types: { value: ProjectType | ""; label: string }[] = [
  { value: "", label: "All projects" },
  { value: "FACULTY_RESEARCH", label: "Faculty research" },
  { value: "STUDENT_PROJECT", label: "Student projects" },
  { value: "INNOVATION", label: "Innovation" },
];
const statuses = [
  "DRAFT",
  "PROPOSED",
  "UNDER_REVIEW",
  "APPROVED",
  "IN_PROGRESS",
  "ON_HOLD",
  "COMPLETED",
  "CANCELLED",
  "REJECTED",
] as const;

function typeLabel(value: ProjectType): string {
  return value === "FACULTY_RESEARCH"
    ? "Faculty research"
    : value === "STUDENT_PROJECT"
      ? "Student project"
      : "Innovation";
}

export default function ResearchOpsProjectsPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();
  const [projectType, setProjectType] = useState<ProjectType | "">("");
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState({
    project_type: "FACULTY_RESEARCH" as ProjectType,
    campus_id: auth?.membership?.primary_campus_id ?? "",
    department_id: auth?.membership?.primary_department_id ?? "",
    principal_investigator_id: "",
    project_code: "",
    title: "",
    description: "",
    expected_end_date: "",
  });
  const params = new URLSearchParams();
  if (projectType) params.set("project_type", projectType);
  if (status) params.set("status", status);
  if (search.trim()) params.set("search", search.trim());
  const suffix = params.size ? `?${params.toString()}` : "";

  const projectsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "projects", projectType, status, search)
      : ["idle"],
    queryFn: () => apiFetch<ProjectList>(`/researchops/projects/${suffix}`),
    enabled: Boolean(tenantId && can("researchops.projects.view")),
  });
  const membersQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "researchops",
          "project-members",
          form.campus_id,
          form.department_id
        )
      : ["idle"],
    queryFn: () => {
      const query = new URLSearchParams();
      query.set("page_size", "100");
      if (form.campus_id) query.set("campus_id", form.campus_id);
      if (form.department_id) query.set("department_id", form.department_id);
      return apiFetch<MemberList>(`/researchops/members/?${query.toString()}`);
    },
    enabled: Boolean(tenantId && showCreate && can("researchops.projects.create")),
  });
  const createProject = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const payload: ProjectCreate = {
      project_type: form.project_type,
      department_id: form.department_id,
      campus_id: form.campus_id || null,
      project_code: form.project_code.trim(),
      title: form.title.trim(),
      description: form.description.trim(),
      principal_investigator_id: form.principal_investigator_id || null,
      expected_end_date: form.expected_end_date || null,
      status: "DRAFT",
      remarks: "",
    };
    await apiFetch<Project>("/researchops/projects/", { method: "POST", body: payload });
    await queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "projects"),
    });
    setShowCreate(false);
    setForm({
      project_type: "FACULTY_RESEARCH",
      campus_id: auth?.membership?.primary_campus_id ?? "",
      department_id: auth?.membership?.primary_department_id ?? "",
      principal_investigator_id: "",
      project_code: "",
      title: "",
      description: "",
      expected_end_date: "",
    });
  };

  if (!auth?.active_tenant)
    return (
      <EmptyState
        title="No active institutional workspace"
        description="Switch to an active institution to view research projects."
      />
    );
  if (!can("researchops.projects.view"))
    return (
      <EmptyState
        title="Project access required"
        description="Your role does not have permission to view ResearchOps projects."
      />
    );

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <Badge variant="researchops">ResearchOps</Badge>
          <h1 className="mt-2 text-[24px] font-semibold tracking-[-0.02em]">
            Research projects
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            One portfolio for faculty research, student projects and innovation.
          </p>
        </div>
        {can("researchops.projects.create") ? (
          <Button onClick={() => setShowCreate((value) => !value)}>
            <Plus className="size-4" aria-hidden="true" /> Create project
          </Button>
        ) : null}
      </header>

      {showCreate ? (
        <Card>
          <CardHeader>
            <CardTitle as="h2">Create research project</CardTitle>
            <CardDescription>
              New projects start in DRAFT. Governance quota checks are enforced by the API
              when projects move out of draft.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form
              className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3"
              onSubmit={(event) => void createProject(event)}
            >
              <label className="text-[12px] font-medium">
                Project type
                <Select
                  value={form.project_type}
                  onChange={(event) =>
                    setForm({
                      ...form,
                      project_type: event.target.value as ProjectType,
                      principal_investigator_id: "",
                    })
                  }
                >
                  <option value="FACULTY_RESEARCH">Faculty research</option>
                  <option value="STUDENT_PROJECT">Student project</option>
                  <option value="INNOVATION">Innovation</option>
                </Select>
              </label>
              <label className="text-[12px] font-medium">
                Project code
                <Input
                  required
                  maxLength={64}
                  value={form.project_code}
                  onChange={(event) =>
                    setForm({ ...form, project_code: event.target.value })
                  }
                />
              </label>
              <label className="text-[12px] font-medium">
                Project title
                <Input
                  required
                  maxLength={255}
                  value={form.title}
                  onChange={(event) => setForm({ ...form, title: event.target.value })}
                />
              </label>
              <label className="text-[12px] font-medium">
                Campus UUID
                <Input
                  value={form.campus_id}
                  onChange={(event) =>
                    setForm({ ...form, campus_id: event.target.value })
                  }
                />
              </label>
              <label className="text-[12px] font-medium">
                Department UUID
                <Input
                  required
                  value={form.department_id}
                  onChange={(event) =>
                    setForm({
                      ...form,
                      department_id: event.target.value,
                      principal_investigator_id: "",
                    })
                  }
                />
              </label>
              <label className="text-[12px] font-medium">
                Principal investigator
                {form.project_type === "FACULTY_RESEARCH" ? " *" : ""}
                <Select
                  required={form.project_type === "FACULTY_RESEARCH"}
                  value={form.principal_investigator_id}
                  onChange={(event) => {
                    const selected = membersQuery.data?.results.find(
                      (item) => item.id === event.target.value
                    );
                    setForm({
                      ...form,
                      principal_investigator_id: event.target.value,
                      department_id:
                        selected?.primary_department_id ?? form.department_id,
                      campus_id: selected?.primary_campus_id ?? form.campus_id,
                    });
                  }}
                >
                  <option value="">Select staff member</option>
                  {(membersQuery.data?.results ?? []).map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.full_name} · {item.employee_code}
                    </option>
                  ))}
                </Select>
              </label>
              <label className="text-[12px] font-medium">
                Expected end date
                <Input
                  type="date"
                  value={form.expected_end_date}
                  onChange={(event) =>
                    setForm({ ...form, expected_end_date: event.target.value })
                  }
                />
              </label>
              <label className="text-[12px] font-medium sm:col-span-2">
                Description
                <Input
                  value={form.description}
                  onChange={(event) =>
                    setForm({ ...form, description: event.target.value })
                  }
                />
              </label>
              {form.project_type === "INNOVATION" ? (
                <p className="sm:col-span-2 text-[12px] text-[var(--warning)]">
                  Innovation projects may be created as DRAFT only. Non-DRAFT transitions
                  remain blocked until GOV-004 quota governance is resolved.
                </p>
              ) : null}
              <div className="flex items-end gap-2">
                <Button type="submit">Save draft</Button>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setShowCreate(false)}
                >
                  Cancel
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle as="h2">Project explorer</CardTitle>
          <CardDescription>
            Search and filter scoped project records. Open a project to access its unified
            workspace.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
            <label className="relative">
              <span className="sr-only">Search projects</span>
              <Search
                className="absolute left-3 top-3 size-4 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                className="pl-9"
                placeholder="Search project code or title"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            </label>
            <label>
              <span className="sr-only">Filter project type</span>
              <Select
                value={projectType}
                onChange={(event) =>
                  setProjectType(event.target.value as ProjectType | "")
                }
              >
                {types.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              <span className="sr-only">Filter project status</span>
              <Select value={status} onChange={(event) => setStatus(event.target.value)}>
                <option value="">All statuses</option>
                {statuses.map((item) => (
                  <option key={item} value={item}>
                    {item.replace("_", " ")}
                  </option>
                ))}
              </Select>
            </label>
          </div>
          {projectsQuery.isError ? (
            <ErrorState
              message={
                projectsQuery.error instanceof Error
                  ? projectsQuery.error.message
                  : "Unable to load research projects."
              }
              requestId={
                projectsQuery.error instanceof LabOpsClientError
                  ? projectsQuery.error.requestId
                  : undefined
              }
              onRetry={() => void projectsQuery.refetch()}
            />
          ) : null}
          {projectsQuery.isLoading ? (
            <div
              aria-busy="true"
              className="h-36 animate-pulse rounded border bg-[var(--muted)]"
            />
          ) : projectsQuery.data?.results.length ? (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-[13px]">
                <thead className="border-b text-[11px] uppercase text-[var(--muted-foreground)]">
                  <tr>
                    <th className="p-3">Project</th>
                    <th className="p-3">Type</th>
                    <th className="p-3">Principal investigator</th>
                    <th className="p-3">Status</th>
                    <th className="p-3">Team</th>
                    <th className="p-3">
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {projectsQuery.data.results.map((project) => (
                    <tr key={project.id} className="border-b last:border-0">
                      <td className="p-3">
                        <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
                          {project.project_code}
                        </p>
                        <p className="mt-0.5 font-medium">{project.title}</p>
                      </td>
                      <td className="p-3">
                        <Badge variant="researchops">
                          {typeLabel(project.project_type)}
                        </Badge>
                      </td>
                      <td className="p-3">
                        {project.principal_investigator_name ?? "—"}
                      </td>
                      <td className="p-3">
                        <Badge
                          variant={
                            project.status === "COMPLETED"
                              ? "success"
                              : project.status === "ON_HOLD"
                                ? "warning"
                                : "outline"
                          }
                        >
                          {project.status.replace("_", " ")}
                        </Badge>
                      </td>
                      <td className="p-3">
                        {project.active_members_count} members ·{" "}
                        {project.active_guides_count} guides
                      </td>
                      <td className="p-3 text-right">
                        <Link
                          className="text-[var(--primary)] underline underline-offset-4"
                          href={`/researchops/projects/${project.id}`}
                        >
                          Open workspace
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyState
              icon={<FolderKanban className="size-5" />}
              title="No research projects found"
              description="Change the filters or create a draft project to get started."
            />
          )}
          <p className="mt-3 text-[11px] text-[var(--muted-foreground)]">
            {projectsQuery.data
              ? `${projectsQuery.data.count} projects in this result set`
              : ""}
          </p>
        </CardContent>
      </Card>
    </div>
  );
}
