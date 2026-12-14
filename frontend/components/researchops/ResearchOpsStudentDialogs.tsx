"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ErrorState } from "@/components/shared/ErrorState";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  createStudentProfile,
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
  toResearchOpsFormError,
} from "@/lib/api/researchops";
import type {
  ResearchOpsFormError,
  StudentProfile,
  StudentProfileStatusEnum,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const STUDENT_STATUSES: StudentProfileStatusEnum[] = [
  "ACTIVE",
  "GRADUATED",
  "WITHDRAWN",
  "ALUMNI",
];

function StudentCreateForm({
  onClose,
  onSuccess,
}: {
  onClose: () => void;
  onSuccess: (created: StudentProfile) => void;
}) {
  const { auth } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const membership = auth?.membership;

  const campusesQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "campuses", "all") : ["idle"],
    queryFn: listAllOrganizationCampuses,
    enabled: Boolean(tenantId),
  });
  const departmentsQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "org", "departments", "all") : ["idle"],
    queryFn: listAllOrganizationDepartments,
    enabled: Boolean(tenantId),
  });

  const campuses = campusesQuery.data ?? [];
  const departments = departmentsQuery.data ?? [];

  const [campusId, setCampusId] = useState(membership?.primary_campus_id ?? "");
  const [departmentId, setDepartmentId] = useState(
    membership?.primary_department_id ?? ""
  );
  const [rollNumber, setRollNumber] = useState("");
  const [fullName, setFullName] = useState("");
  const [program, setProgram] = useState("");
  const [currentSemester, setCurrentSemester] = useState("");
  const [graduationYear, setGraduationYear] = useState("");
  const [status, setStatus] = useState<StudentProfileStatusEnum>("ACTIVE");
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const visibleDepartments = campusId
    ? departments.filter((d) => d.campus_id === campusId)
    : departments;

  const mutation = useMutation({
    mutationFn: () =>
      createStudentProfile({
        campus_id: campusId || null,
        department_id: departmentId,
        roll_number: rollNumber.trim(),
        full_name: fullName.trim(),
        program: program.trim(),
        current_semester: currentSemester ? Number(currentSemester) : null,
        graduation_year: graduationYear ? Number(graduationYear) : null,
        status,
      }),
    onSuccess: (created) => {
      onSuccess(created);
      onClose();
    },
    onError: (err) =>
      setError(toResearchOpsFormError(err, "Unable to create student profile.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!departmentId) {
      setError({ message: "Select an institutional department." });
      return;
    }
    if (!rollNumber.trim() || !fullName.trim()) {
      setError({ message: "Roll number and full name are required." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      <div className="rounded-[var(--radius-md)] border border-[var(--info)] bg-[var(--info-subtle)] px-3 py-2 text-[12px] text-[var(--foreground)]">
        Privacy policy (ADR-003, GOV-024): Institution-managed student records exclude
        email, phone, and login credentials.
      </div>
      {error ? <ErrorState message={error.message} requestId={error.requestId} /> : null}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="stu-create-campus"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Campus
          </label>
          <Select
            id="stu-create-campus"
            value={campusId}
            onChange={(e) => {
              const nextCampus = e.target.value;
              setCampusId(nextCampus);
              if (
                departmentId &&
                nextCampus &&
                !departments.some(
                  (d) => d.id === departmentId && d.campus_id === nextCampus
                )
              ) {
                setDepartmentId("");
              }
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
            htmlFor="stu-create-dept"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Department
          </label>
          <Select
            id="stu-create-dept"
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
            htmlFor="stu-create-roll"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Roll number
          </label>
          <Input
            id="stu-create-roll"
            variant="monospace"
            required
            placeholder="e.g. 2026ECE042"
            value={rollNumber}
            onChange={(e) => setRollNumber(e.target.value)}
          />
        </div>

        <div>
          <label
            htmlFor="stu-create-name"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Full name
          </label>
          <Input
            id="stu-create-name"
            required
            placeholder="Student full name"
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
          />
        </div>

        <div>
          <label
            htmlFor="stu-create-program"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Academic program
          </label>
          <Input
            id="stu-create-program"
            placeholder="e.g. B.Tech ECE"
            value={program}
            onChange={(e) => setProgram(e.target.value)}
          />
        </div>

        <div>
          <label
            htmlFor="stu-create-status"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Enrollment status
          </label>
          <Select
            id="stu-create-status"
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

        <div>
          <label
            htmlFor="stu-create-sem"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Current semester
          </label>
          <Input
            id="stu-create-sem"
            type="number"
            min={1}
            max={20}
            value={currentSemester}
            onChange={(e) => setCurrentSemester(e.target.value)}
          />
        </div>

        <div>
          <label
            htmlFor="stu-create-grad"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Expected graduation year
          </label>
          <Input
            id="stu-create-grad"
            type="number"
            min={1950}
            max={2100}
            value={graduationYear}
            onChange={(e) => setGraduationYear(e.target.value)}
          />
        </div>
      </div>

      <div className="flex items-center justify-end gap-2 pt-2">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={mutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          Register Student
        </Button>
      </div>
    </form>
  );
}

export function ResearchOpsStudentCreateDialog({
  open,
  onClose,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  onSuccess: (created: StudentProfile) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Register Student Participant"
      description="Create an institution-managed non-login student record (ADR-003). Participation history cannot be deleted."
      className="max-w-xl"
    >
      {open ? <StudentCreateForm onClose={onClose} onSuccess={onSuccess} /> : null}
    </Dialog>
  );
}
