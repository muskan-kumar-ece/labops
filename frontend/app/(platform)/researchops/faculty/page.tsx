"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { GraduationCap, Plus, Search } from "lucide-react";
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

type Faculty = components["schemas"]["FacultyProfileSummary"];
type FacultyCreate = components["schemas"]["FacultyProfileCreateRequest"];
type FacultyList = components["schemas"]["PaginatedFacultyProfileSummaryList"];
type MemberList = components["schemas"]["PaginatedResearchOpsMemberCandidateList"];

export default function ResearchOpsFacultyPage() {
  const { auth, can, canAny } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [showCreate, setShowCreate] = useState(false);
  const [memberId, setMemberId] = useState("");
  const [form, setForm] = useState({
    department_id: "",
    designation: "",
    highest_qualification: "",
    research_areas: "",
    orcid_id: "",
    scopus_id: "",
    google_scholar_url: "",
    bio: "",
  });
  const query = new URLSearchParams();
  if (search.trim()) query.set("search", search.trim());
  const suffix = query.size ? `?${query.toString()}` : "";

  const facultyQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "faculty", search)
      : ["idle"],
    queryFn: () => apiFetch<FacultyList>(`/researchops/faculty-profiles/${suffix}`),
    enabled: Boolean(
      tenantId && canAny("researchops.projects.view", "researchops.profiles.manage")
    ),
  });
  const membersQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "faculty-candidates")
      : ["idle"],
    queryFn: () =>
      apiFetch<MemberList>(
        "/researchops/members/?without_faculty_profile=true&page_size=100"
      ),
    enabled: Boolean(tenantId && showCreate && can("researchops.profiles.manage")),
  });

  const createFaculty = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const payload: FacultyCreate = {
      membership_id: memberId,
      department_id: form.department_id,
      designation: form.designation,
      highest_qualification: form.highest_qualification,
      research_areas: form.research_areas
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean),
      orcid_id: form.orcid_id,
      scopus_id: form.scopus_id,
      google_scholar_url: form.google_scholar_url,
      bio: form.bio,
    };
    await apiFetch<Faculty>("/researchops/faculty-profiles/", {
      method: "POST",
      body: payload,
    });
    await queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "faculty"),
    });
    setShowCreate(false);
    setMemberId("");
    setForm({
      department_id: "",
      designation: "",
      highest_qualification: "",
      research_areas: "",
      orcid_id: "",
      scopus_id: "",
      google_scholar_url: "",
      bio: "",
    });
  };

  if (!auth?.active_tenant)
    return (
      <EmptyState
        title="No active institutional workspace"
        description="Switch to an active institution to view faculty profiles."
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
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <Badge variant="researchops">ResearchOps</Badge>
          <h1 className="mt-2 text-[24px] font-semibold tracking-[-0.02em]">
            Faculty directory
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Research expertise, academic identifiers and institutional project
            participation.
          </p>
        </div>
        {can("researchops.profiles.manage") ? (
          <Button onClick={() => setShowCreate((value) => !value)}>
            <Plus className="size-4" aria-hidden="true" /> Add faculty profile
          </Button>
        ) : null}
      </header>
      {showCreate ? (
        <Card>
          <CardHeader>
            <CardTitle as="h2">Create faculty profile</CardTitle>
            <CardDescription>
              Link a faculty profile to an active institutional staff membership.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form
              className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3"
              onSubmit={(event) => void createFaculty(event)}
            >
              <label className="text-[12px] font-medium sm:col-span-2">
                Staff member
                <Select
                  required
                  value={memberId}
                  onChange={(event) => {
                    const selected = membersQuery.data?.results.find(
                      (item) => item.id === event.target.value
                    );
                    setMemberId(event.target.value);
                    setForm({
                      ...form,
                      department_id: selected?.primary_department_id ?? "",
                    });
                  }}
                >
                  <option value="">Select eligible staff member</option>
                  {(membersQuery.data?.results ?? []).map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.full_name} · {item.employee_code}
                    </option>
                  ))}
                </Select>
              </label>
              <label className="text-[12px] font-medium">
                Department UUID
                <Input
                  required
                  readOnly
                  value={form.department_id}
                  placeholder="Selected staff member primary department"
                />
              </label>
              <label className="text-[12px] font-medium">
                Designation
                <Input
                  value={form.designation}
                  onChange={(event) =>
                    setForm({ ...form, designation: event.target.value })
                  }
                />
              </label>
              <label className="text-[12px] font-medium">
                Highest qualification
                <Input
                  value={form.highest_qualification}
                  onChange={(event) =>
                    setForm({ ...form, highest_qualification: event.target.value })
                  }
                />
              </label>
              <label className="text-[12px] font-medium">
                Research areas (comma separated)
                <Input
                  value={form.research_areas}
                  onChange={(event) =>
                    setForm({ ...form, research_areas: event.target.value })
                  }
                />
              </label>
              <label className="text-[12px] font-medium">
                ORCID iD
                <Input
                  value={form.orcid_id}
                  onChange={(event) => setForm({ ...form, orcid_id: event.target.value })}
                />
              </label>
              <label className="text-[12px] font-medium">
                Scopus ID
                <Input
                  value={form.scopus_id}
                  onChange={(event) =>
                    setForm({ ...form, scopus_id: event.target.value })
                  }
                />
              </label>
              <label className="text-[12px] font-medium">
                Google Scholar URL
                <Input
                  type="url"
                  value={form.google_scholar_url}
                  onChange={(event) =>
                    setForm({ ...form, google_scholar_url: event.target.value })
                  }
                />
              </label>
              <label className="text-[12px] font-medium sm:col-span-2">
                Bio
                <Input
                  value={form.bio}
                  onChange={(event) => setForm({ ...form, bio: event.target.value })}
                />
              </label>
              <div className="flex items-end gap-2">
                <Button type="submit">Save profile</Button>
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
          <CardTitle as="h2">Faculty profiles</CardTitle>
          <CardDescription>
            Scoped faculty profiles and research identifiers.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <label className="relative mb-4 block">
            <span className="sr-only">Search faculty</span>
            <Search
              className="absolute left-3 top-3 size-4 text-[var(--muted-foreground)]"
              aria-hidden="true"
            />
            <Input
              className="pl-9"
              placeholder="Search name, employee code, ORCID or Scopus"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
          </label>
          {facultyQuery.isError ? (
            <ErrorState
              message={
                facultyQuery.error instanceof Error
                  ? facultyQuery.error.message
                  : "Unable to load faculty profiles."
              }
              requestId={
                facultyQuery.error instanceof LabOpsClientError
                  ? facultyQuery.error.requestId
                  : undefined
              }
              onRetry={() => void facultyQuery.refetch()}
            />
          ) : null}
          {facultyQuery.isLoading ? (
            <div
              aria-busy="true"
              className="h-36 animate-pulse rounded border bg-[var(--muted)]"
            />
          ) : facultyQuery.data?.results.length ? (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-[13px]">
                <thead className="border-b text-[11px] uppercase text-[var(--muted-foreground)]">
                  <tr>
                    <th className="p-3">Faculty member</th>
                    <th className="p-3">Designation</th>
                    <th className="p-3">Qualification</th>
                    <th className="p-3">Research areas</th>
                    <th className="p-3">Identifiers</th>
                    <th className="p-3">
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {facultyQuery.data.results.map((faculty) => (
                    <tr key={faculty.id} className="border-b last:border-0">
                      <td className="p-3">
                        <p className="font-medium">{faculty.full_name}</p>
                        <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
                          {faculty.employee_code}
                        </p>
                      </td>
                      <td className="p-3">{faculty.designation || "—"}</td>
                      <td className="p-3">{faculty.highest_qualification || "—"}</td>
                      <td className="p-3">{faculty.research_areas.join(", ") || "—"}</td>
                      <td className="p-3">
                        {faculty.orcid_id || faculty.scopus_id ? (
                          <Badge variant="outline">Linked</Badge>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="p-3 text-right">
                        <Link
                          className="text-[var(--primary)] underline underline-offset-4"
                          href={`/researchops/faculty/${faculty.id}`}
                        >
                          View profile
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyState
              icon={<GraduationCap className="size-5" />}
              title="No faculty profiles found"
              description="Try another search or create a profile for an eligible staff member."
            />
          )}
          <p className="mt-3 text-[11px] text-[var(--muted-foreground)]">
            {facultyQuery.data
              ? `${facultyQuery.data.count} faculty profiles in this result set`
              : ""}
          </p>
        </CardContent>
      </Card>
    </div>
  );
}
