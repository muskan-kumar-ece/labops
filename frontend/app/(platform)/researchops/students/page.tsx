"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FilterX, GraduationCap, Plus, Search } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { StudentStatusBadge } from "@/components/researchops/ResearchOpsBadges";
import { ResearchOpsStudentCreateDialog } from "@/components/researchops/ResearchOpsStudentDialogs";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { EmptyState } from "@/components/shared/EmptyState";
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
import { LabOpsClientError } from "@/lib/api/errors";
import {
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
  listStudentProfiles,
} from "@/lib/api/researchops";
import type { StudentProfile, StudentProfileStatusEnum } from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const STUDENT_STATUSES: StudentProfileStatusEnum[] = [
  "ACTIVE",
  "GRADUATED",
  "WITHDRAWN",
  "ALUMNI",
];

export default function ResearchOpsStudentsPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();
  const allowed = can("researchops.students.manage");

  const [campusId, setCampusId] = useState("");
  const [departmentId, setDepartmentId] = useState("");
  const [statusFilter, setStatusFilter] = useState<"" | StudentProfileStatusEnum>("");
  const [graduationYear, setGraduationYear] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [createOpen, setCreateOpen] = useState(false);

  const campusesQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "campuses", "all") : ["idle"],
    queryFn: listAllOrganizationCampuses,
    enabled: Boolean(tenantId && allowed),
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "departments", "all") : ["idle"],
    queryFn: listAllOrganizationDepartments,
    enabled: Boolean(tenantId && allowed),
  });

  const parsedYear = graduationYear ? Number(graduationYear) : undefined;
  const validYear =
    parsedYear !== undefined &&
    Number.isInteger(parsedYear) &&
    parsedYear >= 1950 &&
    parsedYear <= 2100
      ? parsedYear
      : undefined;

  const studentsQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(tenantId, "researchops", "students"),
          campusId,
          departmentId,
          statusFilter,
          validYear ?? "",
          search.trim(),
          page,
        ]
      : ["idle"],
    queryFn: () =>
      listStudentProfiles({
        campus_id: campusId || undefined,
        department_id: departmentId || undefined,
        status: statusFilter || undefined,
        graduation_year: validYear,
        search: search.trim() || undefined,
        page,
        page_size: 20,
      }),
    enabled: Boolean(tenantId && allowed),
  });

  if (!auth?.active_tenant) {
    return (
      <EmptyState
        title="No active institutional workspace"
        description="Switch to an active tenant to view institution-managed student records."
      />
    );
  }

  if (!allowed) {
    return (
      <EmptyState
        title="Student record management restricted"
        description="Your role requires researchops.students.manage to view or manage student participants."
      />
    );
  }

  const campuses = campusesQuery.data ?? [];
  const departments = departmentsQuery.data ?? [];
  const deptMap = new Map(departments.map((d) => [d.id, d.name]));
  const visibleDepartments = campusId
    ? departments.filter((d) => d.campus_id === campusId)
    : departments;

  const pageData = studentsQuery.data;
  const rows = pageData?.results ?? [];
  const hasFilters = Boolean(
    campusId || departmentId || statusFilter || graduationYear || search.trim()
  );

  const columns: DataTableColumn<StudentProfile>[] = [
    {
      id: "student",
      header: "Student Participant",
      cell: (row) => (
        <div>
          <Link
            href={`/researchops/students/${row.id}`}
            className="font-medium text-[var(--foreground)] underline-offset-2 hover:text-[var(--primary)] hover:underline"
          >
            {row.full_name}
          </Link>
          <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
            {row.roll_number}
          </p>
        </div>
      ),
    },
    {
      id: "program",
      header: "Program & Department",
      cell: (row) => (
        <div className="text-[12px]">
          <p className="text-[var(--foreground)]">{row.program || "—"}</p>
          <p className="text-[var(--muted-foreground)]">
            {deptMap.get(row.department_id) ?? row.department_id.slice(0, 8)}
          </p>
        </div>
      ),
    },
    {
      id: "academic",
      header: "Semester / Grad Year",
      cell: (row) => (
        <span className="tabular-nums text-[12px] text-[var(--muted-foreground)]">
          {row.current_semester ? `Sem ${row.current_semester}` : "—"}
          {row.graduation_year ? ` · ${row.graduation_year}` : ""}
        </span>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => <StudentStatusBadge status={row.status} />,
    },
  ];

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Badge variant="researchops">ADR-003 · Non-Login Participants</Badge>
          <h1 className="mt-2 text-[24px] font-semibold leading-8 tracking-[-0.02em]">
            Institution-Managed Student Directory
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Track academic participants in research projects without provisioning login
            seats or storing contact PII.
          </p>
        </div>

        <Button onClick={() => setCreateOpen(true)}>
          <Plus className="size-4" aria-hidden="true" />
          <span>Register Student</span>
        </Button>
      </header>

      <div className="rounded-[var(--radius-lg)] border border-[var(--info)] bg-[var(--info-subtle)] px-4 py-3 text-[13px] text-[var(--foreground)]">
        Governance &amp; Privacy Guard (PO-M57-03 / Gate #1 / GOV-024): Student email
        addresses, phone numbers, and user logins are excluded across forms, tables, and
        audit trails. Historical participation records are retained permanently.
      </div>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle as="h2" className="text-[14px]">
            Filter Student Records
          </CardTitle>
          <CardDescription>
            Filter by campus, department, enrollment status, graduation cohort, roll
            number, or name.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <div>
              <label
                htmlFor="stu-filter-campus"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Campus
              </label>
              <Select
                id="stu-filter-campus"
                value={campusId}
                onChange={(e) => {
                  const next = e.target.value;
                  setCampusId(next);
                  if (
                    departmentId &&
                    next &&
                    !departments.some(
                      (d) => d.id === departmentId && d.campus_id === next
                    )
                  ) {
                    setDepartmentId("");
                  }
                  setPage(1);
                }}
              >
                <option value="">All accessible campuses</option>
                {campuses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} ({c.code})
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="stu-filter-dept"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Department
              </label>
              <Select
                id="stu-filter-dept"
                value={departmentId}
                onChange={(e) => {
                  setDepartmentId(e.target.value);
                  setPage(1);
                }}
              >
                <option value="">All accessible departments</option>
                {visibleDepartments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} ({d.code})
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="stu-filter-status"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Status
              </label>
              <Select
                id="stu-filter-status"
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value as "" | StudentProfileStatusEnum);
                  setPage(1);
                }}
              >
                <option value="">All statuses</option>
                {STUDENT_STATUSES.map((st) => (
                  <option key={st} value={st}>
                    {st}
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="stu-filter-grad"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Graduation Year
              </label>
              <Input
                id="stu-filter-grad"
                type="number"
                min={1950}
                max={2100}
                placeholder="e.g. 2027"
                value={graduationYear}
                onChange={(e) => {
                  setGraduationYear(e.target.value);
                  setPage(1);
                }}
              />
            </div>

            <div>
              <label
                htmlFor="stu-filter-search"
                className="mb-1 block text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
              >
                Search
              </label>
              <div className="relative">
                <Search
                  className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                  aria-hidden="true"
                />
                <Input
                  id="stu-filter-search"
                  className="pl-9"
                  placeholder="Roll no., name, program"
                  value={search}
                  onChange={(e) => {
                    setSearch(e.target.value);
                    setPage(1);
                  }}
                />
              </div>
            </div>
          </div>

          {hasFilters ? (
            <div className="mt-3 flex justify-end">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  setCampusId("");
                  setDepartmentId("");
                  setStatusFilter("");
                  setGraduationYear("");
                  setSearch("");
                  setPage(1);
                }}
              >
                <FilterX className="size-3.5" aria-hidden="true" />
                <span>Reset filters</span>
              </Button>
            </div>
          ) : null}
        </CardContent>
      </Card>

      <DataTable
        columns={columns}
        rows={rows}
        getRowKey={(r) => r.id}
        isLoading={studentsQuery.isLoading}
        error={
          studentsQuery.isError
            ? {
                message:
                  studentsQuery.error instanceof Error
                    ? studentsQuery.error.message
                    : "Unable to load student directory.",
                requestId:
                  studentsQuery.error instanceof LabOpsClientError
                    ? studentsQuery.error.requestId
                    : undefined,
              }
            : null
        }
        onRetry={() => void studentsQuery.refetch()}
        emptyIcon={<GraduationCap className="size-5" aria-hidden="true" />}
        emptyTitle="No student profiles found"
        emptyDescription="Register a non-login student participant or adjust active academic filters."
        pagination={
          pageData
            ? {
                page,
                pageSize: 20,
                totalCount: pageData.count ?? rows.length,
                onPageChange: setPage,
              }
            : undefined
        }
      />

      <ResearchOpsStudentCreateDialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onSuccess={() => {
          void queryClient.invalidateQueries({
            queryKey: tenantQueryKey(tenantId, "researchops", "students"),
          });
        }}
      />
    </div>
  );
}
