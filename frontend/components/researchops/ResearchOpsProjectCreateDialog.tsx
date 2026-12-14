"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { FormEvent, useState } from "react";

import { ErrorState } from "@/components/shared/ErrorState";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  createResearchProject,
  createSubmissionIdempotencyKey,
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
  listAllResearchOpsMembers,
  toResearchOpsFormError,
} from "@/lib/api/researchops";
import type {
  IncubationStageEnum,
  ResearchOpsFormError,
  ResearchProjectSummary,
  ResearchProjectTypeEnum,
} from "@/lib/api/researchops";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { useAuth } from "@/lib/auth/context";

import {
  RESEARCHOPS_TEXTAREA_CLASS,
  canReadResearchOpsMembers,
} from "./ResearchOpsHelpers";

const PROJECT_TYPES: { value: ResearchProjectTypeEnum; label: string }[] = [
  { value: "FACULTY_RESEARCH", label: "Faculty Research" },
  { value: "STUDENT_PROJECT", label: "Student Project" },
  { value: "INNOVATION", label: "Innovation" },
];

const INITIAL_STATUSES: {
  value: "DRAFT" | "PROPOSED" | "IN_PROGRESS";
  label: string;
}[] = [
  { value: "DRAFT", label: "DRAFT (Recommended before formal review)" },
  { value: "PROPOSED", label: "PROPOSED (Consumes quota upon submission)" },
  { value: "IN_PROGRESS", label: "IN_PROGRESS (PI/Admin direct start)" },
];

const INCUBATION_STAGES: IncubationStageEnum[] = [
  "IDEATION",
  "PROTOTYPING",
  "INCUBATED",
  "COMMERCIALIZED",
];

export interface ResearchOpsProjectCreateDialogProps {
  open: boolean;
  onClose: () => void;
  defaultProjectType?: ResearchProjectTypeEnum;
  onSuccess: (created: ResearchProjectSummary) => void;
}

function ProjectCreateForm({
  onClose,
  defaultProjectType,
  onSuccess,
}: {
  onClose: () => void;
  defaultProjectType?: ResearchProjectTypeEnum;
  onSuccess: (created: ResearchProjectSummary) => void;
}) {
  const { auth, can } = useAuth();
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
  const membersQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "members", "all")
      : ["idle"],
    queryFn: () => listAllResearchOpsMembers(),
    enabled: Boolean(tenantId && canReadResearchOpsMembers(can)),
  });

  const campuses = campusesQuery.data ?? [];
  const departments = departmentsQuery.data ?? [];
  const members = membersQuery.data ?? [];

  const [projectType, setProjectType] = useState<ResearchProjectTypeEnum>(
    defaultProjectType ?? "FACULTY_RESEARCH"
  );
  const [campusId, setCampusId] = useState(membership?.primary_campus_id ?? "");
  const [departmentId, setDepartmentId] = useState(
    membership?.primary_department_id ?? ""
  );
  const [projectCode, setProjectCode] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [piMembershipId, setPiMembershipId] = useState(membership?.id ?? "");
  const [startDate, setStartDate] = useState("");
  const [expectedEndDate, setExpectedEndDate] = useState("");
  const [status, setStatus] = useState<"DRAFT" | "PROPOSED" | "IN_PROGRESS">("DRAFT");
  const [remarks, setRemarks] = useState("");
  const [problemStatement, setProblemStatement] = useState("");
  const [trlLevel, setTrlLevel] = useState("1");
  const [incubationStage, setIncubationStage] = useState<IncubationStageEnum>("IDEATION");
  const [targetSector, setTargetSector] = useState("");
  const [idempotencyKey, setIdempotencyKey] = useState(() =>
    createSubmissionIdempotencyKey()
  );
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const visibleDepartments = campusId
    ? departments.filter((d) => d.campus_id === campusId)
    : departments;

  const rotateKey = () => {
    setIdempotencyKey(createSubmissionIdempotencyKey());
  };

  const mutation = useMutation({
    mutationFn: () =>
      createResearchProject(
        {
          project_type: projectType,
          campus_id: campusId || null,
          department_id: departmentId,
          project_code: projectCode.trim(),
          title: title.trim(),
          description: description.trim(),
          principal_investigator_id: piMembershipId || null,
          start_date: startDate || null,
          expected_end_date: expectedEndDate || null,
          status,
          remarks: remarks.trim(),
          innovation:
            projectType === "INNOVATION"
              ? {
                  problem_statement: problemStatement.trim(),
                  trl_level: Number(trlLevel) || 1,
                  incubation_stage: incubationStage,
                  target_sector: targetSector.trim(),
                }
              : null,
        },
        { idempotencyKey }
      ),
    onSuccess: (created) => {
      onSuccess(created);
      onClose();
    },
    onError: (err) => setError(toResearchOpsFormError(err, "Unable to create project.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!departmentId) {
      setError({ message: "Select an institutional department for this project." });
      return;
    }
    if (!projectCode.trim() || !title.trim()) {
      setError({ message: "Project code and title are required." });
      return;
    }
    if (projectType === "FACULTY_RESEARCH" && !piMembershipId) {
      setError({
        message: "FACULTY_RESEARCH projects require a Principal Investigator.",
      });
      return;
    }
    if (startDate && expectedEndDate && startDate > expectedEndDate) {
      setError({ message: "Expected end date cannot be earlier than start date." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? <ErrorState message={error.message} requestId={error.requestId} /> : null}

      {projectType === "INNOVATION" && status !== "DRAFT" ? (
        <div className="rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-3 py-2 text-[12px] text-[var(--foreground)]">
          Governance Notice (GOV-004): Non-draft Innovation project quota is fail-closed
          until Product Owner approval. Create as <strong>DRAFT</strong> unless explicitly
          enabled on your tenant plan.
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="proj-create-type"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Project type
          </label>
          <Select
            id="proj-create-type"
            value={projectType}
            onChange={(e) => {
              setProjectType(e.target.value as ResearchProjectTypeEnum);
              rotateKey();
            }}
          >
            {PROJECT_TYPES.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label
            htmlFor="proj-create-status"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Initial status
          </label>
          <Select
            id="proj-create-status"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value as "DRAFT" | "PROPOSED" | "IN_PROGRESS");
              rotateKey();
            }}
          >
            {INITIAL_STATUSES.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label
            htmlFor="proj-create-campus"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Campus
          </label>
          <Select
            id="proj-create-campus"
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
              rotateKey();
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
            htmlFor="proj-create-dept"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Department
          </label>
          <Select
            id="proj-create-dept"
            value={departmentId}
            required
            onChange={(e) => {
              setDepartmentId(e.target.value);
              rotateKey();
            }}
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
            htmlFor="proj-create-code"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Project code
          </label>
          <Input
            id="proj-create-code"
            variant="monospace"
            required
            maxLength={64}
            placeholder="e.g. RES-2026-001"
            value={projectCode}
            onChange={(e) => {
              setProjectCode(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label
            htmlFor="proj-create-pi"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Principal investigator{" "}
            {projectType === "FACULTY_RESEARCH" ? "(Required)" : "(Optional)"}
          </label>
          <Select
            id="proj-create-pi"
            value={piMembershipId}
            required={projectType === "FACULTY_RESEARCH"}
            onChange={(e) => {
              setPiMembershipId(e.target.value);
              rotateKey();
            }}
          >
            <option value="">Unassigned</option>
            {members.map((m) => (
              <option key={m.id} value={m.id}>
                {m.full_name}
                {m.employee_code ? ` (${m.employee_code})` : ""}
              </option>
            ))}
          </Select>
        </div>

        <div className="sm:col-span-2">
          <label
            htmlFor="proj-create-title"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Project title
          </label>
          <Input
            id="proj-create-title"
            required
            maxLength={255}
            placeholder="Enter research project title"
            value={title}
            onChange={(e) => {
              setTitle(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label
            htmlFor="proj-create-start"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Start date
          </label>
          <Input
            id="proj-create-start"
            type="date"
            value={startDate}
            onChange={(e) => {
              setStartDate(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div>
          <label
            htmlFor="proj-create-end"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Expected end date
          </label>
          <Input
            id="proj-create-end"
            type="date"
            value={expectedEndDate}
            onChange={(e) => {
              setExpectedEndDate(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div className="sm:col-span-2">
          <label
            htmlFor="proj-create-desc"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Description
          </label>
          <textarea
            id="proj-create-desc"
            className={RESEARCHOPS_TEXTAREA_CLASS}
            placeholder="Objectives, methodology, or scope summary"
            value={description}
            onChange={(e) => {
              setDescription(e.target.value);
              rotateKey();
            }}
          />
        </div>

        <div className="sm:col-span-2">
          <label
            htmlFor="proj-create-remarks"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Initial workflow remarks (optional)
          </label>
          <Input
            id="proj-create-remarks"
            value={remarks}
            onChange={(e) => {
              setRemarks(e.target.value);
              rotateKey();
            }}
          />
        </div>
      </div>

      {projectType === "INNOVATION" ? (
        <div className="space-y-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/35 p-3">
          <p className="text-[12px] font-semibold text-[var(--foreground)]">
            Innovation Incubation &amp; TRL Profile
          </p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div>
              <label
                htmlFor="proj-create-trl"
                className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
              >
                TRL Level (1–9)
              </label>
              <Select
                id="proj-create-trl"
                value={trlLevel}
                onChange={(e) => {
                  setTrlLevel(e.target.value);
                  rotateKey();
                }}
              >
                {[1, 2, 3, 4, 5, 6, 7, 8, 9].map((lvl) => (
                  <option key={lvl} value={String(lvl)}>
                    TRL {lvl}
                  </option>
                ))}
              </Select>
            </div>
            <div>
              <label
                htmlFor="proj-create-stage"
                className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
              >
                Incubation stage
              </label>
              <Select
                id="proj-create-stage"
                value={incubationStage}
                onChange={(e) => {
                  setIncubationStage(e.target.value as IncubationStageEnum);
                  rotateKey();
                }}
              >
                {INCUBATION_STAGES.map((st) => (
                  <option key={st} value={st}>
                    {st}
                  </option>
                ))}
              </Select>
            </div>
            <div>
              <label
                htmlFor="proj-create-sector"
                className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
              >
                Target sector
              </label>
              <Input
                id="proj-create-sector"
                maxLength={100}
                placeholder="e.g. MedTech / Clean Energy"
                value={targetSector}
                onChange={(e) => {
                  setTargetSector(e.target.value);
                  rotateKey();
                }}
              />
            </div>
            <div className="sm:col-span-3">
              <label
                htmlFor="proj-create-problem"
                className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
              >
                Problem statement
              </label>
              <textarea
                id="proj-create-problem"
                className={RESEARCHOPS_TEXTAREA_CLASS}
                placeholder="Describe the engineering or societal problem addressed"
                value={problemStatement}
                onChange={(e) => {
                  setProblemStatement(e.target.value);
                  rotateKey();
                }}
              />
            </div>
          </div>
        </div>
      ) : null}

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
          Create Project
        </Button>
      </div>
    </form>
  );
}

export function ResearchOpsProjectCreateDialog({
  open,
  onClose,
  defaultProjectType,
  onSuccess,
}: ResearchOpsProjectCreateDialogProps) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="New Research Project"
      description="Create a Faculty Research, Student Project, or Innovation record scoped to your institution."
      className="max-w-2xl"
    >
      {open ? (
        <ProjectCreateForm
          key={defaultProjectType ?? "default"}
          onClose={onClose}
          defaultProjectType={defaultProjectType}
          onSuccess={onSuccess}
        />
      ) : null}
    </Dialog>
  );
}
