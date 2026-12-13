"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, GraduationCap } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  ProjectStatusBadge,
  ProjectTypeBadge,
  StudentStatusBadge,
} from "@/components/researchops/ResearchOpsBadges";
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
import { Skeleton } from "@/components/ui/skeleton";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  getStudentProfile,
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
  toResearchOpsFormError,
  updateStudentProfile,
} from "@/lib/api/researchops";
import type {
  ResearchOpsFormError,
  StudentProfileDetail,
  StudentProfileStatusEnum,
  StudentProfileUpdateRequest,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const STUDENT_STATUSES: StudentProfileStatusEnum[] = [
  "ACTIVE",
  "GRADUATED",
  "WITHDRAWN",
  "ALUMNI",
];

function StudentAcademicForm({
  student,
  campuses,
  departments,
  onSave,
  saving,
  saveError,
  saveNotice,
  onRefreshStale,
}: {
  student: StudentProfileDetail;
  campuses: { id: string; name: string; code: string }[];
  departments: { id: string; campus_id: string; name: string; code: string }[];
  onSave: (payload: StudentProfileUpdateRequest) => Promise<void>;
  saving: boolean;
  saveError: ResearchOpsFormError | null;
  saveNotice: string | null;
  onRefreshStale: () => void;
}) {
  const [campusId, setCampusId] = useState(student.campus_id);
  const [departmentId, setDepartmentId] = useState(student.department_id);
  const [fullName, setFullName] = useState(student.full_name);
  const [rollNumber, setRollNumber] = useState(student.roll_number);
  const [program, setProgram] = useState(student.program);
  const [currentSemester, setCurrentSemester] = useState(
    student.current_semester?.toString() ?? ""
  );
  const [graduationYear, setGraduationYear] = useState(
    student.graduation_year?.toString() ?? ""
  );
  const [status, setStatus] = useState<StudentProfileStatusEnum>(student.status);

  const visibleDepartments = campusId
    ? departments.filter((d) => d.campus_id === campusId)
    : departments;

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    void onSave({
      campus_id: campusId || null,
      department_id: departmentId,
      full_name: fullName.trim(),
      roll_number: rollNumber.trim(),
      program: program.trim(),
      current_semester: currentSemester ? Number(currentSemester) : null,
      graduation_year: graduationYear ? Number(graduationYear) : null,
      status,
      expected_updated_at: student.updated_at,
    });
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle as="h2">Academic record</CardTitle>
        <CardDescription>
          Update the institution-managed student profile. Historical project participation
          is retained without contact PII.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={handleSubmit} className="space-y-4">
          {saveError ? (
            <ErrorState
              message={saveError.message}
              requestId={saveError.requestId}
              onRetry={saveError.status === 409 ? onRefreshStale : undefined}
            />
          ) : null}

          {saveNotice ? (
            <p
              role="status"
              className="rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-3 py-2 text-[12px] text-[var(--foreground)]"
            >
              {saveNotice}
            </p>
          ) : null}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <label
                htmlFor="stu-edit-campus"
                className="mb-1 block text-[12px] font-medium"
              >
                Campus
              </label>
              <Select
                id="stu-edit-campus"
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
                }}
              >
                <option value="">Select campus</option>
                {campuses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} ({c.code})
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="stu-edit-dept"
                className="mb-1 block text-[12px] font-medium"
              >
                Department
              </label>
              <Select
                id="stu-edit-dept"
                value={departmentId}
                required
                onChange={(e) => setDepartmentId(e.target.value)}
              >
                <option value="">Select department</option>
                {visibleDepartments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} ({d.code})
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label
                htmlFor="stu-edit-name"
                className="mb-1 block text-[12px] font-medium"
              >
                Full name
              </label>
              <Input
                id="stu-edit-name"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
              />
            </div>

            <div>
              <label
                htmlFor="stu-edit-roll"
                className="mb-1 block text-[12px] font-medium"
              >
                Roll number
              </label>
              <Input
                id="stu-edit-roll"
                variant="monospace"
                required
                value={rollNumber}
                onChange={(e) => setRollNumber(e.target.value)}
              />
            </div>

            <div>
              <label
                htmlFor="stu-edit-program"
                className="mb-1 block text-[12px] font-medium"
              >
                Program
              </label>
              <Input
                id="stu-edit-program"
                value={program}
                onChange={(e) => setProgram(e.target.value)}
              />
            </div>

            <div>
              <label
                htmlFor="stu-edit-sem"
                className="mb-1 block text-[12px] font-medium"
              >
                Current semester
              </label>
              <Input
                id="stu-edit-sem"
                type="number"
                min={1}
                max={20}
                value={currentSemester}
                onChange={(e) => setCurrentSemester(e.target.value)}
              />
            </div>

            <div>
              <label
                htmlFor="stu-edit-grad"
                className="mb-1 block text-[12px] font-medium"
              >
                Graduation year
              </label>
              <Input
                id="stu-edit-grad"
                type="number"
                min={1950}
                max={2100}
                value={graduationYear}
                onChange={(e) => setGraduationYear(e.target.value)}
              />
            </div>

            <div>
              <label
                htmlFor="stu-edit-status"
                className="mb-1 block text-[12px] font-medium"
              >
                Status
              </label>
              <Select
                id="stu-edit-status"
                value={status}
                onChange={(e) => setStatus(e.target.value as StudentProfileStatusEnum)}
              >
                {STUDENT_STATUSES.map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </Select>
            </div>
          </div>

          <div className="flex justify-end">
            <Button type="submit" isLoading={saving}>
              Save changes
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

export default function ResearchOpsStudentDetailPage() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();
  const allowed = can("researchops.students.manage");

  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<ResearchOpsFormError | null>(null);
  const [saveNotice, setSaveNotice] = useState<string | null>(null);

  const detailQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "student", id)
      : ["idle"],
    queryFn: () => getStudentProfile(id),
    enabled: Boolean(tenantId && id && allowed),
  });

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

  const student = detailQuery.data;

  const save = async (payload: StudentProfileUpdateRequest) => {
    if (!student) return;
    setSaving(true);
    setSaveError(null);
    setSaveNotice(null);
    try {
      await updateStudentProfile(id, payload);
      await queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "researchops", "student", id),
      });
      await queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "researchops", "students"),
      });
      setSaveNotice("Student academic record saved.");
    } catch (error) {
      setSaveError(toResearchOpsFormError(error, "Unable to update student profile."));
    } finally {
      setSaving(false);
    }
  };

  if (!auth?.active_tenant) {
    return (
      <EmptyState
        title="No active institutional workspace"
        description="Switch to an active institution to view this student record."
      />
    );
  }
  if (!allowed) {
    return (
      <EmptyState
        title="Student record access required"
        description="Your role requires researchops.students.manage to view student records."
      />
    );
  }

  return (
    <div className="space-y-5">
      <Link
        href="/researchops/students"
        className="inline-flex items-center gap-2 text-[13px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
      >
        <ArrowLeft className="size-4" aria-hidden="true" />
        <span>Student directory</span>
      </Link>

      {detailQuery.isError ? (
        <ErrorState
          message={
            detailQuery.error instanceof Error
              ? detailQuery.error.message
              : "Unable to load student record."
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
        <div aria-busy="true" className="space-y-4">
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-60 w-full" />
        </div>
      ) : student ? (
        <>
          <header className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <Badge variant="researchops">Student participant</Badge>
              <h1 className="mt-2 text-[24px] font-semibold">{student.full_name}</h1>
              <p className="mt-1 font-mono text-[12px] text-[var(--muted-foreground)]">
                {student.roll_number}
              </p>
            </div>
            <StudentStatusBadge status={student.status} />
          </header>

          <div className="rounded-[var(--radius-lg)] border border-[var(--info)] bg-[var(--info-subtle)] p-3 text-[13px]">
            No student login required in MVP · Staff-managed participant record (ADR-003,
            GOV-024). Email and phone details are intentionally not collected or
            displayed.
          </div>

          <StudentAcademicForm
            key={`${student.id}:${student.updated_at}`}
            student={student}
            campuses={campusesQuery.data ?? []}
            departments={departmentsQuery.data ?? []}
            onSave={save}
            saving={saving}
            saveError={saveError}
            saveNotice={saveNotice}
            onRefreshStale={() => {
              setSaveError(null);
              void detailQuery.refetch();
            }}
          />

          <Card>
            <CardHeader>
              <CardTitle as="h2">Research project participation</CardTitle>
              <CardDescription>
                Scoped participation history associated with this student.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {student.project_participations.length ? (
                <div className="space-y-2">
                  {student.project_participations.map((item) => (
                    <Link
                      key={item.project_id}
                      href={`/researchops/projects/${item.project_id}`}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] p-3 transition-colors hover:bg-[var(--muted)]/40"
                    >
                      <div>
                        <p className="text-[13px] font-medium">{item.title}</p>
                        <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
                          {item.project_code} · {item.member_role}
                          {item.primary_guide_name
                            ? ` · Guide: ${item.primary_guide_name}`
                            : ""}
                        </p>
                      </div>
                      <div className="flex flex-wrap gap-2">
                        <ProjectTypeBadge type={item.project_type} />
                        <ProjectStatusBadge status={item.project_status} />
                        {!item.is_active ? (
                          <Badge variant="outline">Inactive Member</Badge>
                        ) : null}
                      </div>
                    </Link>
                  ))}
                </div>
              ) : (
                <EmptyState
                  icon={<GraduationCap className="size-5" aria-hidden="true" />}
                  title="No project participation"
                  description="No scoped ResearchOps project participation is currently linked to this record."
                />
              )}
            </CardContent>
          </Card>
        </>
      ) : null}
    </div>
  );
}
