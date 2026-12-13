"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Search, Users } from "lucide-react";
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

type StudentProfile = components["schemas"]["StudentProfile"];
type StudentCreate = components["schemas"]["StudentProfileCreateRequest"];
type StudentList = components["schemas"]["PaginatedStudentProfileList"];

const statuses = ["ACTIVE", "GRADUATED", "WITHDRAWN", "ALUMNI"] as const;

export default function ResearchOpsStudentsPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [graduationYear, setGraduationYear] = useState("");
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState({
    campus_id: auth?.membership?.primary_campus_id ?? "",
    department_id: auth?.membership?.primary_department_id ?? "",
    roll_number: "",
    full_name: "",
    program: "",
    current_semester: "",
    graduation_year: "",
    status: "ACTIVE" as StudentCreate["status"],
  });
  const query = new URLSearchParams();
  if (search.trim()) query.set("search", search.trim());
  if (status) query.set("status", status);
  if (graduationYear) query.set("graduation_year", graduationYear);
  const suffix = query.size ? `?${query.toString()}` : "";

  const studentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "researchops",
          "students",
          search,
          status,
          graduationYear
        )
      : ["idle"],
    queryFn: () => apiFetch<StudentList>(`/researchops/student-profiles/${suffix}`),
    enabled: Boolean(tenantId && can("researchops.students.manage")),
  });
  const createStudent = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const payload: StudentCreate = {
      department_id: form.department_id,
      campus_id: form.campus_id || null,
      roll_number: form.roll_number.trim(),
      full_name: form.full_name.trim(),
      program: form.program.trim(),
      current_semester: form.current_semester ? Number(form.current_semester) : null,
      graduation_year: form.graduation_year ? Number(form.graduation_year) : null,
      status: form.status,
    };
    await apiFetch<StudentProfile>("/researchops/student-profiles/", {
      method: "POST",
      body: payload,
    });
    await queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "students"),
    });
    setShowCreate(false);
    setForm({
      campus_id: auth?.membership?.primary_campus_id ?? "",
      department_id: auth?.membership?.primary_department_id ?? "",
      roll_number: "",
      full_name: "",
      program: "",
      current_semester: "",
      graduation_year: "",
      status: "ACTIVE",
    });
  };

  if (!auth?.active_tenant)
    return (
      <EmptyState
        title="No active institutional workspace"
        description="Switch to an active institution to manage student records."
      />
    );
  if (!can("researchops.students.manage"))
    return (
      <EmptyState
        title="Student record access required"
        description="Your current role does not have permission to manage institution-managed student records."
      />
    );

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <Badge variant="researchops">ResearchOps</Badge>
          <h1 className="mt-2 text-[24px] font-semibold tracking-[-0.02em]">
            Student records
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Institution-managed participant records. No student login required in MVP.
          </p>
        </div>
        <Button onClick={() => setShowCreate((value) => !value)}>
          <Plus className="size-4" aria-hidden="true" /> Add student record
        </Button>
      </header>

      <div className="rounded-[var(--radius-lg)] border border-[var(--info)] bg-[var(--info-subtle)] p-3 text-[13px] text-[var(--foreground)]">
        Staff-managed participant record (ADR-003). Student email and phone are not
        collected or displayed. Student deletion is not available; retain history using
        lifecycle statuses.
      </div>

      {showCreate ? (
        <Card>
          <CardHeader>
            <CardTitle as="h2">Create student record</CardTitle>
            <CardDescription>
              Academic and operational details only. Contact fields are intentionally
              unavailable pending GOV-024 legal review.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form
              className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3"
              onSubmit={(event) => void createStudent(event)}
            >
              <label className="text-[12px] font-medium">
                Full name
                <Input
                  required
                  maxLength={180}
                  value={form.full_name}
                  onChange={(event) =>
                    setForm({ ...form, full_name: event.target.value })
                  }
                />
              </label>
              <label className="text-[12px] font-medium">
                Roll number
                <Input
                  required
                  maxLength={64}
                  value={form.roll_number}
                  onChange={(event) =>
                    setForm({ ...form, roll_number: event.target.value })
                  }
                />
              </label>
              <label className="text-[12px] font-medium">
                Program
                <Input
                  value={form.program}
                  onChange={(event) => setForm({ ...form, program: event.target.value })}
                />
              </label>
              <label className="text-[12px] font-medium">
                Campus UUID
                <Input
                  required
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
                    setForm({ ...form, department_id: event.target.value })
                  }
                />
              </label>
              <label className="text-[12px] font-medium">
                Current semester
                <Input
                  type="number"
                  min={1}
                  max={20}
                  value={form.current_semester}
                  onChange={(event) =>
                    setForm({ ...form, current_semester: event.target.value })
                  }
                />
              </label>
              <label className="text-[12px] font-medium">
                Graduation year
                <Input
                  type="number"
                  min={1950}
                  max={2100}
                  value={form.graduation_year}
                  onChange={(event) =>
                    setForm({ ...form, graduation_year: event.target.value })
                  }
                />
              </label>
              <label className="text-[12px] font-medium">
                Status
                <Select
                  value={form.status}
                  onChange={(event) =>
                    setForm({
                      ...form,
                      status: event.target.value as StudentCreate["status"],
                    })
                  }
                >
                  {statuses.map((value) => (
                    <option key={value} value={value}>
                      {value.replace("_", " ")}
                    </option>
                  ))}
                </Select>
              </label>
              <div className="flex items-end gap-2">
                <Button type="submit" isLoading={studentsQuery.isFetching}>
                  Save record
                </Button>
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
          <CardTitle as="h2">Student directory</CardTitle>
          <CardDescription>
            Search and filter scoped student participant records.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
            <label className="relative">
              <span className="sr-only">Search student records</span>
              <Search
                className="absolute left-3 top-3 size-4 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                className="pl-9"
                placeholder="Search name, roll number, program"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            </label>
            <label>
              <span className="sr-only">Filter by status</span>
              <Select value={status} onChange={(event) => setStatus(event.target.value)}>
                <option value="">All statuses</option>
                {statuses.map((value) => (
                  <option key={value} value={value}>
                    {value.replace("_", " ")}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              <span className="sr-only">Filter by graduation year</span>
              <Input
                type="number"
                min={1950}
                max={2100}
                placeholder="Graduation year"
                value={graduationYear}
                onChange={(event) => setGraduationYear(event.target.value)}
              />
            </label>
          </div>
          {studentsQuery.isError ? (
            <ErrorState
              message={
                studentsQuery.error instanceof Error
                  ? studentsQuery.error.message
                  : "Unable to load student records."
              }
              requestId={
                studentsQuery.error instanceof LabOpsClientError
                  ? studentsQuery.error.requestId
                  : undefined
              }
              onRetry={() => void studentsQuery.refetch()}
            />
          ) : null}
          {studentsQuery.isLoading ? (
            <div
              aria-busy="true"
              className="h-36 animate-pulse rounded border bg-[var(--muted)]"
            />
          ) : studentsQuery.data?.results.length ? (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-[13px]">
                <thead className="border-b text-[11px] uppercase text-[var(--muted-foreground)]">
                  <tr>
                    <th className="p-3">Student</th>
                    <th className="p-3">Roll number</th>
                    <th className="p-3">Program</th>
                    <th className="p-3">Graduation</th>
                    <th className="p-3">Status</th>
                    <th className="p-3">
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {studentsQuery.data.results.map((student) => (
                    <tr key={student.id} className="border-b last:border-0">
                      <td className="p-3 font-medium">{student.full_name}</td>
                      <td className="p-3 font-mono">{student.roll_number}</td>
                      <td className="p-3">{student.program || "—"}</td>
                      <td className="p-3">{student.graduation_year ?? "—"}</td>
                      <td className="p-3">
                        <Badge
                          variant={student.status === "ACTIVE" ? "success" : "outline"}
                        >
                          {student.status}
                        </Badge>
                      </td>
                      <td className="p-3 text-right">
                        <Link
                          className="text-[var(--primary)] underline underline-offset-4"
                          href={`/researchops/students/${student.id}`}
                        >
                          View record
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyState
              icon={<Users className="size-5" />}
              title="No student records found"
              description="Try changing your filters or add the first institution-managed student record."
            />
          )}
          <p className="mt-3 text-[11px] text-[var(--muted-foreground)]">
            {studentsQuery.data
              ? `${studentsQuery.data.count} records in this result set`
              : ""}
          </p>
        </CardContent>
      </Card>
    </div>
  );
}
