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
  createFacultyProfile,
  listAllOrganizationCampuses,
  listAllOrganizationDepartments,
  listAllResearchOpsMembers,
  toResearchOpsFormError,
  updateFacultyProfile,
} from "@/lib/api/researchops";
import type {
  FacultyProfileAggregated,
  FacultyProfileSummary,
  ResearchOpsFormError,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

import {
  RESEARCHOPS_TEXTAREA_CLASS,
  canReadResearchOpsMembers,
  parseResearchAreasInput,
} from "./ResearchOpsHelpers";

function FacultyCreateForm({
  onClose,
  onSuccess,
}: {
  onClose: () => void;
  onSuccess: (created: FacultyProfileSummary) => void;
}) {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const membership = auth?.membership;
  const canApproveProjects = can("researchops.projects.approve");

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
  const candidatesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "members", "without-faculty")
      : ["idle"],
    queryFn: () => listAllResearchOpsMembers({ without_faculty_profile: true }),
    enabled: Boolean(tenantId && canReadResearchOpsMembers(can)),
  });

  const campuses = campusesQuery.data ?? [];
  const departments = departmentsQuery.data ?? [];
  const allCandidates = candidatesQuery.data ?? [];
  // Backend requires researchops.projects.approve to create colleague faculty profiles.
  const candidates = canApproveProjects
    ? allCandidates
    : allCandidates.filter((c) => c.id === membership?.id);

  const [memberId, setMemberId] = useState("");
  const [campusId, setCampusId] = useState(membership?.primary_campus_id ?? "");
  const [departmentId, setDepartmentId] = useState(
    membership?.primary_department_id ?? ""
  );
  const [designation, setDesignation] = useState("");
  const [highestQualification, setHighestQualification] = useState("");
  const [researchAreasRaw, setResearchAreasRaw] = useState("");
  const [orcidId, setOrcidId] = useState("");
  const [scopusId, setScopusId] = useState("");
  const [scholarUrl, setScholarUrl] = useState("");
  const [bio, setBio] = useState("");
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const visibleDepartments = campusId
    ? departments.filter((d) => d.campus_id === campusId)
    : departments;

  const mutation = useMutation({
    mutationFn: () =>
      createFacultyProfile({
        membership_id: memberId,
        campus_id: campusId || null,
        department_id: departmentId,
        designation: designation.trim(),
        highest_qualification: highestQualification.trim(),
        research_areas: parseResearchAreasInput(researchAreasRaw),
        orcid_id: orcidId.trim(),
        scopus_id: scopusId.trim(),
        google_scholar_url: scholarUrl.trim(),
        bio: bio.trim(),
      }),
    onSuccess: (created) => {
      onSuccess(created);
      onClose();
    },
    onError: (err) =>
      setError(toResearchOpsFormError(err, "Unable to create faculty profile.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!memberId) {
      setError({ message: "Select a scoped institutional staff member." });
      return;
    }
    if (!departmentId) {
      setError({ message: "Select a primary department." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? <ErrorState message={error.message} requestId={error.requestId} /> : null}
      {!canApproveProjects && candidatesQuery.isSuccess && candidates.length === 0 ? (
        <div
          role="status"
          className="rounded-[var(--radius-md)] border border-[var(--info)] bg-[var(--info-subtle)] px-3 py-2 text-[12px]"
        >
          Your membership is unavailable for new self-registration (you may already have a
          faculty profile). Creating colleague profiles requires{" "}
          <span className="font-mono">researchops.projects.approve</span> permission.
        </div>
      ) : null}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="sm:col-span-2">
          <label
            htmlFor="fac-create-member"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Institutional staff member
          </label>
          <Select
            id="fac-create-member"
            value={memberId}
            required
            onChange={(e) => {
              const selectedId = e.target.value;
              setMemberId(selectedId);
              const candidate = candidates.find((c) => c.id === selectedId);
              if (candidate?.primary_campus_id) {
                setCampusId(candidate.primary_campus_id);
              }
              if (candidate?.primary_department_id) {
                setDepartmentId(candidate.primary_department_id);
              }
            }}
          >
            <option value="">Select eligible member</option>
            {candidates.map((m) => (
              <option key={m.id} value={m.id}>
                {m.full_name}
                {m.employee_code ? ` (${m.employee_code})` : ""}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label
            htmlFor="fac-create-campus"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Campus
          </label>
          <Select
            id="fac-create-campus"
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
            htmlFor="fac-create-dept"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Department
          </label>
          <Select
            id="fac-create-dept"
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
            htmlFor="fac-create-designation"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Designation
          </label>
          <Input
            id="fac-create-designation"
            placeholder="e.g. Associate Professor"
            value={designation}
            onChange={(e) => setDesignation(e.target.value)}
          />
        </div>

        <div>
          <label
            htmlFor="fac-create-qual"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Highest qualification
          </label>
          <Input
            id="fac-create-qual"
            placeholder="e.g. Ph.D."
            value={highestQualification}
            onChange={(e) => setHighestQualification(e.target.value)}
          />
        </div>

        <div className="sm:col-span-2">
          <label
            htmlFor="fac-create-areas"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Research areas (comma-separated)
          </label>
          <Input
            id="fac-create-areas"
            placeholder="e.g. VLSI Design, Embedded Systems, Edge AI"
            value={researchAreasRaw}
            onChange={(e) => setResearchAreasRaw(e.target.value)}
          />
        </div>

        <div>
          <label
            htmlFor="fac-create-orcid"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            ORCID iD
          </label>
          <Input
            id="fac-create-orcid"
            variant="monospace"
            placeholder="0000-0002-1825-0097"
            value={orcidId}
            onChange={(e) => setOrcidId(e.target.value)}
          />
        </div>

        <div>
          <label
            htmlFor="fac-create-scopus"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Scopus Author ID
          </label>
          <Input
            id="fac-create-scopus"
            variant="monospace"
            value={scopusId}
            onChange={(e) => setScopusId(e.target.value)}
          />
        </div>

        <div className="sm:col-span-2">
          <label
            htmlFor="fac-create-scholar"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Google Scholar URL
          </label>
          <Input
            id="fac-create-scholar"
            type="url"
            placeholder="https://scholar.google.com/citations?user=..."
            value={scholarUrl}
            onChange={(e) => setScholarUrl(e.target.value)}
          />
        </div>

        <div className="sm:col-span-2">
          <label
            htmlFor="fac-create-bio"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Academic bio
          </label>
          <textarea
            id="fac-create-bio"
            className={RESEARCHOPS_TEXTAREA_CLASS}
            value={bio}
            onChange={(e) => setBio(e.target.value)}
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
        <Button
          type="submit"
          isLoading={mutation.isPending}
          disabled={
            !canApproveProjects && candidatesQuery.isSuccess && candidates.length === 0
          }
        >
          Create Faculty Profile
        </Button>
      </div>
    </form>
  );
}

export function ResearchOpsFacultyCreateDialog({
  open,
  onClose,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  onSuccess: (created: FacultyProfileSummary) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Add Faculty Profile"
      description="Link a 1:1 research profile to an active institutional member."
      className="max-w-xl"
    >
      {open ? <FacultyCreateForm onClose={onClose} onSuccess={onSuccess} /> : null}
    </Dialog>
  );
}

function FacultyEditForm({
  profile,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  profile: FacultyProfileAggregated;
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale?: () => void;
}) {
  const { auth } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";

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

  const [campusId, setCampusId] = useState(profile.campus_id ?? "");
  const [departmentId, setDepartmentId] = useState(profile.department_id);
  const [designation, setDesignation] = useState(profile.designation);
  const [highestQualification, setHighestQualification] = useState(
    profile.highest_qualification
  );
  const [researchAreasRaw, setResearchAreasRaw] = useState(
    profile.research_areas.join(", ")
  );
  const [orcidId, setOrcidId] = useState(profile.orcid_id);
  const [scopusId, setScopusId] = useState(profile.scopus_id);
  const [scholarUrl, setScholarUrl] = useState(profile.google_scholar_url);
  const [bio, setBio] = useState(profile.bio);
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const visibleDepartments = campusId
    ? departments.filter((d) => d.campus_id === campusId)
    : departments;

  const mutation = useMutation({
    mutationFn: () =>
      updateFacultyProfile(profile.id, {
        campus_id: campusId || null,
        department_id: departmentId,
        designation: designation.trim(),
        highest_qualification: highestQualification.trim(),
        research_areas: parseResearchAreasInput(researchAreasRaw),
        orcid_id: orcidId.trim(),
        scopus_id: scopusId.trim(),
        google_scholar_url: scholarUrl.trim(),
        bio: bio.trim(),
        expected_updated_at: profile.updated_at,
      }),
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) =>
      setError(toResearchOpsFormError(err, "Unable to update faculty profile.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!departmentId) {
      setError({ message: "Select a department." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          message={error.message}
          requestId={error.requestId}
          onRetry={
            error.status === 409 && onRefreshStale
              ? () => {
                  onRefreshStale();
                  onClose();
                }
              : undefined
          }
        />
      ) : null}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="fac-edit-campus"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Campus
          </label>
          <Select
            id="fac-edit-campus"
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
            htmlFor="fac-edit-dept"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Department
          </label>
          <Select
            id="fac-edit-dept"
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
            htmlFor="fac-edit-designation"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Designation
          </label>
          <Input
            id="fac-edit-designation"
            value={designation}
            onChange={(e) => setDesignation(e.target.value)}
          />
        </div>

        <div>
          <label
            htmlFor="fac-edit-qual"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Highest qualification
          </label>
          <Input
            id="fac-edit-qual"
            value={highestQualification}
            onChange={(e) => setHighestQualification(e.target.value)}
          />
        </div>

        <div className="sm:col-span-2">
          <label
            htmlFor="fac-edit-areas"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Research areas (comma-separated)
          </label>
          <Input
            id="fac-edit-areas"
            value={researchAreasRaw}
            onChange={(e) => setResearchAreasRaw(e.target.value)}
          />
        </div>

        <div>
          <label
            htmlFor="fac-edit-orcid"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            ORCID iD
          </label>
          <Input
            id="fac-edit-orcid"
            variant="monospace"
            value={orcidId}
            onChange={(e) => setOrcidId(e.target.value)}
          />
        </div>

        <div>
          <label
            htmlFor="fac-edit-scopus"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Scopus Author ID
          </label>
          <Input
            id="fac-edit-scopus"
            variant="monospace"
            value={scopusId}
            onChange={(e) => setScopusId(e.target.value)}
          />
        </div>

        <div className="sm:col-span-2">
          <label
            htmlFor="fac-edit-scholar"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Google Scholar URL
          </label>
          <Input
            id="fac-edit-scholar"
            type="url"
            value={scholarUrl}
            onChange={(e) => setScholarUrl(e.target.value)}
          />
        </div>

        <div className="sm:col-span-2">
          <label
            htmlFor="fac-edit-bio"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Bio
          </label>
          <textarea
            id="fac-edit-bio"
            className={RESEARCHOPS_TEXTAREA_CLASS}
            value={bio}
            onChange={(e) => setBio(e.target.value)}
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
          Save Profile
        </Button>
      </div>
    </form>
  );
}

export function ResearchOpsFacultyEditDialog({
  open,
  onClose,
  profile,
  onSuccess,
  onRefreshStale,
}: {
  open: boolean;
  onClose: () => void;
  profile: FacultyProfileAggregated | null;
  onSuccess: () => void;
  onRefreshStale?: () => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Edit Faculty Profile"
      description="Updates validate expected_updated_at to prevent silent concurrent overwrites."
      className="max-w-xl"
    >
      {open && profile ? (
        <FacultyEditForm
          key={`${profile.id}:${profile.updated_at}`}
          profile={profile}
          onClose={onClose}
          onSuccess={onSuccess}
          onRefreshStale={onRefreshStale}
        />
      ) : null}
    </Dialog>
  );
}
