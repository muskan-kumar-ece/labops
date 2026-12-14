"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, UserCheck, UserMinus, Users } from "lucide-react";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { formatResearchOpsDate } from "@/components/researchops/ResearchOpsBadges";
import {
  canManageResearchProjectTeam,
  canReadResearchOpsMembers,
} from "@/components/researchops/ResearchOpsHelpers";
import { ConfirmDialog } from "@/components/shared/ConfirmDialog";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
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
import { Dialog } from "@/components/ui/dialog";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  addProjectMember,
  assignProjectGuide,
  deactivateProjectGuide,
  deactivateProjectMember,
  listAllResearchOpsMembers,
  listAllStudentProfiles,
  listProjectGuides,
  listProjectMembers,
  toResearchOpsFormError,
} from "@/lib/api/researchops";
import type {
  GuideRoleEnum,
  ProjectGuide,
  ProjectMember,
  ProjectMemberRoleEnum,
  ResearchOpsFormError,
  ResearchProjectDetail,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const MEMBER_ROLES: ProjectMemberRoleEnum[] = [
  "TEAM_MEMBER",
  "STUDENT_LEAD",
  "CO_PI",
  "PI",
  "MENTOR",
];

function AddMemberForm({
  project,
  onClose,
  onSuccess,
}: {
  project: ResearchProjectDetail;
  onClose: () => void;
  onSuccess: () => void;
}) {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const canMembers = canReadResearchOpsMembers(can);
  const canStudents = can("researchops.students.manage");

  const staffQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "members", "all")
      : ["idle"],
    queryFn: () => listAllResearchOpsMembers(),
    enabled: Boolean(tenantId && canMembers),
  });
  const studentQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "students", "active-picker")
      : ["idle"],
    queryFn: () => listAllStudentProfiles({ status: "ACTIVE" }),
    enabled: Boolean(tenantId && canStudents),
  });

  const [participantKind, setParticipantKind] = useState<"STAFF" | "STUDENT">(
    canStudents && project.project_type === "STUDENT_PROJECT" ? "STUDENT" : "STAFF"
  );
  const [membershipId, setMembershipId] = useState("");
  const [studentProfileId, setStudentProfileId] = useState("");
  const [memberRole, setMemberRole] = useState<ProjectMemberRoleEnum>("TEAM_MEMBER");
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      addProjectMember(project.id, {
        ...(participantKind === "STAFF"
          ? { membership_id: membershipId, student_profile_id: null }
          : { membership_id: null, student_profile_id: studentProfileId }),
        member_role: memberRole,
      }),
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) => setError(toResearchOpsFormError(err, "Unable to add team member.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (participantKind === "STAFF" && !membershipId) {
      setError({ message: "Select a scoped institutional staff member." });
      return;
    }
    if (participantKind === "STUDENT" && !studentProfileId) {
      setError({ message: "Select an institution-managed student profile." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? <ErrorState message={error.message} requestId={error.requestId} /> : null}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label htmlFor="member-add-kind" className="mb-1 block text-[12px] font-medium">
            Participant type
          </label>
          <Select
            id="member-add-kind"
            value={participantKind}
            onChange={(e) => {
              setParticipantKind(e.target.value as "STAFF" | "STUDENT");
              setMembershipId("");
              setStudentProfileId("");
            }}
          >
            <option value="STAFF" disabled={!canMembers}>
              Institutional Staff Member
            </option>
            <option value="STUDENT" disabled={!canStudents}>
              Institution-Managed Student
            </option>
          </Select>
        </div>

        <div>
          <label htmlFor="member-add-role" className="mb-1 block text-[12px] font-medium">
            Project role
          </label>
          <Select
            id="member-add-role"
            value={memberRole}
            onChange={(e) => setMemberRole(e.target.value as ProjectMemberRoleEnum)}
          >
            {MEMBER_ROLES.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </Select>
        </div>
      </div>

      {participantKind === "STAFF" ? (
        <div>
          <label
            htmlFor="member-add-staff"
            className="mb-1 block text-[12px] font-medium"
          >
            Select staff member
          </label>
          <Select
            id="member-add-staff"
            value={membershipId}
            required
            onChange={(e) => setMembershipId(e.target.value)}
          >
            <option value="">Choose institutional member</option>
            {(staffQuery.data ?? []).map((m) => (
              <option key={m.id} value={m.id}>
                {m.full_name}
                {m.employee_code ? ` (${m.employee_code})` : ""}
              </option>
            ))}
          </Select>
        </div>
      ) : (
        <div>
          <label
            htmlFor="member-add-student"
            className="mb-1 block text-[12px] font-medium"
          >
            Select student participant
          </label>
          {!canStudents ? (
            <p className="text-[12px] text-[var(--muted-foreground)]">
              Adding students requires researchops.students.manage permission.
            </p>
          ) : (
            <Select
              id="member-add-student"
              value={studentProfileId}
              required
              onChange={(e) => setStudentProfileId(e.target.value)}
            >
              <option value="">Choose student participant</option>
              {(studentQuery.data ?? []).map((s) => (
                <option key={s.id} value={s.id}>
                  {s.full_name} ({s.roll_number})
                </option>
              ))}
            </Select>
          )}
        </div>
      )}

      <div className="flex justify-end gap-2 pt-2">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={mutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          Add to Team
        </Button>
      </div>
    </form>
  );
}

function AssignGuideForm({
  project,
  onClose,
  onSuccess,
}: {
  project: ResearchProjectDetail;
  onClose: () => void;
  onSuccess: () => void;
}) {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const canMembers = canReadResearchOpsMembers(can);

  const eligibleGuidesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "members", "eligible-guides")
      : ["idle"],
    queryFn: () => listAllResearchOpsMembers({ eligible_guide_only: true }),
    enabled: Boolean(tenantId && canMembers),
  });

  const [guideMembershipId, setGuideMembershipId] = useState("");
  const [guideRole, setGuideRole] = useState<GuideRoleEnum>("PRIMARY_GUIDE");
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      assignProjectGuide(project.id, {
        guide_membership_id: guideMembershipId,
        guide_role: guideRole,
      }),
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) => setError(toResearchOpsFormError(err, "Unable to assign guide.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!guideMembershipId) {
      setError({ message: "Select an eligible faculty guide." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? <ErrorState message={error.message} requestId={error.requestId} /> : null}
      <p className="text-[12px] text-[var(--muted-foreground)]">
        Reassigning PRIMARY_GUIDE atomically deactivates the prior active primary guide
        while retaining complete assignment history. Only faculty members with an eligible
        FacultyProfile appear below.
      </p>

      <div>
        <label
          htmlFor="guide-assign-member"
          className="mb-1 block text-[12px] font-medium"
        >
          Eligible Faculty Guide
        </label>
        <Select
          id="guide-assign-member"
          value={guideMembershipId}
          required
          onChange={(e) => setGuideMembershipId(e.target.value)}
        >
          <option value="">Choose faculty member</option>
          {(eligibleGuidesQuery.data ?? []).map((m) => (
            <option key={m.id} value={m.id}>
              {m.full_name}
              {m.employee_code ? ` (${m.employee_code})` : ""}
            </option>
          ))}
        </Select>
      </div>

      <div>
        <label htmlFor="guide-assign-role" className="mb-1 block text-[12px] font-medium">
          Guide Role
        </label>
        <Select
          id="guide-assign-role"
          value={guideRole}
          onChange={(e) => setGuideRole(e.target.value as GuideRoleEnum)}
        >
          <option value="PRIMARY_GUIDE">PRIMARY_GUIDE</option>
          <option value="CO_GUIDE">CO_GUIDE</option>
        </Select>
      </div>

      <div className="flex justify-end gap-2 pt-2">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={mutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          Assign Guide
        </Button>
      </div>
    </form>
  );
}

export function ProjectTeamAndGuidesTab({
  project,
  onMutated,
}: {
  project: ResearchProjectDetail;
  onMutated: () => void;
}) {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();

  const isTerminal =
    project.status === "COMPLETED" ||
    project.status === "CANCELLED" ||
    project.status === "REJECTED";
  const canManageTeam = canManageResearchProjectTeam(can) && !isTerminal;
  const canAssignGuides = can("researchops.projects.approve") && !isTerminal;

  const [includeInactiveMembers, setIncludeInactiveMembers] = useState(false);
  const [includeInactiveGuides, setIncludeInactiveGuides] = useState(false);
  const [membersPage, setMembersPage] = useState(1);
  const [guidesPage, setGuidesPage] = useState(1);
  const [addMemberOpen, setAddMemberOpen] = useState(false);
  const [assignGuideOpen, setAssignGuideOpen] = useState(false);
  const [memberToDeactivate, setMemberToDeactivate] = useState<ProjectMember | null>(
    null
  );
  const [guideToDeactivate, setGuideToDeactivate] = useState<ProjectGuide | null>(null);
  const [actionError, setActionError] = useState<ResearchOpsFormError | null>(null);

  const membersQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(tenantId, "researchops", "project", project.id, "members"),
          includeInactiveMembers,
          membersPage,
        ]
      : ["idle"],
    queryFn: () =>
      listProjectMembers(project.id, {
        include_inactive: includeInactiveMembers,
        page: membersPage,
        page_size: 20,
      }),
    enabled: Boolean(tenantId),
  });

  const guidesQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(tenantId, "researchops", "project", project.id, "guides"),
          includeInactiveGuides,
          guidesPage,
        ]
      : ["idle"],
    queryFn: () =>
      listProjectGuides(project.id, {
        include_inactive: includeInactiveGuides,
        page: guidesPage,
        page_size: 20,
      }),
    enabled: Boolean(tenantId),
  });

  const refreshTeam = () => {
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "project", project.id, "members"),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "project", project.id, "guides"),
    });
    onMutated();
  };

  const memberColumns: DataTableColumn<ProjectMember>[] = [
    {
      id: "participant",
      header: "Participant",
      cell: (row) => (
        <div>
          <p className="font-medium text-[var(--foreground)]">{row.display_name}</p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            {row.participant_type}
            {row.roll_number ? ` · ${row.roll_number}` : ""}
            {row.designation ? ` · ${row.designation}` : ""}
          </p>
        </div>
      ),
    },
    {
      id: "role",
      header: "Role",
      cell: (row) => <Badge variant="outline">{row.member_role}</Badge>,
    },
    {
      id: "joined",
      header: "Joined",
      cell: (row) => (
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {formatResearchOpsDate(row.joined_at)}
        </span>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => (
        <Badge variant={row.is_active ? "success" : "neutral"}>
          {row.is_active ? "Active" : "Inactive"}
        </Badge>
      ),
    },
    {
      id: "actions",
      header: "",
      align: "right",
      cell: (row) =>
        canManageTeam && row.is_active ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => {
              setActionError(null);
              setMemberToDeactivate(row);
            }}
          >
            <UserMinus className="size-3.5" aria-hidden="true" />
            <span>Deactivate</span>
          </Button>
        ) : null,
    },
  ];

  const guideColumns: DataTableColumn<ProjectGuide>[] = [
    {
      id: "guide",
      header: "Faculty Guide",
      cell: (row) => (
        <div>
          <p className="font-medium text-[var(--foreground)]">{row.guide_name}</p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            {row.guide_designation || "Faculty member"} · Assigned by{" "}
            {row.assigned_by_name}
          </p>
        </div>
      ),
    },
    {
      id: "role",
      header: "Role",
      cell: (row) => <Badge variant="researchops">{row.guide_role}</Badge>,
    },
    {
      id: "assigned_at",
      header: "Assigned",
      cell: (row) => (
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {formatResearchOpsDate(row.assigned_at)}
        </span>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => (
        <Badge variant={row.is_active ? "success" : "neutral"}>
          {row.is_active ? "Active" : "Historical"}
        </Badge>
      ),
    },
    {
      id: "actions",
      header: "",
      align: "right",
      cell: (row) =>
        canAssignGuides && row.is_active ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => {
              setActionError(null);
              setGuideToDeactivate(row);
            }}
          >
            <UserMinus className="size-3.5" aria-hidden="true" />
            <span>Deactivate</span>
          </Button>
        ) : null,
    },
  ];

  return (
    <div className="space-y-6">
      {actionError ? (
        <ErrorState message={actionError.message} requestId={actionError.requestId} />
      ) : null}

      <Card>
        <CardHeader className="flex flex-wrap items-start justify-between gap-3 sm:flex-row">
          <div>
            <CardTitle as="h2">Team Members (Staff XOR Student)</CardTitle>
            <CardDescription>
              Deactivating a member preserves historical participation without deletion.
            </CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-2 text-[12px] text-[var(--muted-foreground)]">
              <input
                type="checkbox"
                checked={includeInactiveMembers}
                onChange={(e) => {
                  setIncludeInactiveMembers(e.target.checked);
                  setMembersPage(1);
                }}
              />
              <span>Show inactive history</span>
            </label>
            {canManageTeam ? (
              <Button size="sm" onClick={() => setAddMemberOpen(true)}>
                <Plus className="size-3.5" aria-hidden="true" />
                <span>Add Member</span>
              </Button>
            ) : null}
          </div>
        </CardHeader>
        <CardContent>
          <DataTable
            columns={memberColumns}
            rows={membersQuery.data?.results ?? []}
            getRowKey={(r) => r.id}
            isLoading={membersQuery.isLoading}
            error={
              membersQuery.isError
                ? {
                    message:
                      membersQuery.error instanceof Error
                        ? membersQuery.error.message
                        : "Unable to load project team members.",
                    requestId:
                      membersQuery.error instanceof LabOpsClientError
                        ? membersQuery.error.requestId
                        : undefined,
                  }
                : null
            }
            onRetry={() => void membersQuery.refetch()}
            emptyIcon={<Users className="size-5" aria-hidden="true" />}
            emptyTitle="No project members"
            emptyDescription="Add staff investigators or institution-managed student participants to this project team."
            pagination={
              membersQuery.data
                ? {
                    page: membersPage,
                    pageSize: 20,
                    totalCount:
                      membersQuery.data.count ?? (membersQuery.data.results ?? []).length,
                    onPageChange: setMembersPage,
                  }
                : undefined
            }
          />
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex flex-wrap items-start justify-between gap-3 sm:flex-row">
          <div>
            <CardTitle as="h2">Faculty Guides</CardTitle>
            <CardDescription>
              One active PRIMARY_GUIDE plus CO_GUIDE supervisors with audit history.
            </CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-2 text-[12px] text-[var(--muted-foreground)]">
              <input
                type="checkbox"
                checked={includeInactiveGuides}
                onChange={(e) => {
                  setIncludeInactiveGuides(e.target.checked);
                  setGuidesPage(1);
                }}
              />
              <span>Show historical guides</span>
            </label>
            {canAssignGuides ? (
              <Button size="sm" onClick={() => setAssignGuideOpen(true)}>
                <UserCheck className="size-3.5" aria-hidden="true" />
                <span>Assign Guide</span>
              </Button>
            ) : null}
          </div>
        </CardHeader>
        <CardContent>
          <DataTable
            columns={guideColumns}
            rows={guidesQuery.data?.results ?? []}
            getRowKey={(r) => r.id}
            isLoading={guidesQuery.isLoading}
            error={
              guidesQuery.isError
                ? {
                    message:
                      guidesQuery.error instanceof Error
                        ? guidesQuery.error.message
                        : "Unable to load project guides.",
                    requestId:
                      guidesQuery.error instanceof LabOpsClientError
                        ? guidesQuery.error.requestId
                        : undefined,
                  }
                : null
            }
            onRetry={() => void guidesQuery.refetch()}
            emptyIcon={<UserCheck className="size-5" aria-hidden="true" />}
            emptyTitle="No faculty guides assigned"
            emptyDescription="Eligible faculty supervisors assigned by department heads appear here."
            pagination={
              guidesQuery.data
                ? {
                    page: guidesPage,
                    pageSize: 20,
                    totalCount:
                      guidesQuery.data.count ?? (guidesQuery.data.results ?? []).length,
                    onPageChange: setGuidesPage,
                  }
                : undefined
            }
          />
        </CardContent>
      </Card>

      <Dialog
        open={addMemberOpen}
        onClose={() => setAddMemberOpen(false)}
        title="Add Project Team Participant"
        description="Assign an active staff member XOR student participant with role accountability."
      >
        {addMemberOpen ? (
          <AddMemberForm
            project={project}
            onClose={() => setAddMemberOpen(false)}
            onSuccess={refreshTeam}
          />
        ) : null}
      </Dialog>

      <Dialog
        open={assignGuideOpen}
        onClose={() => setAssignGuideOpen(false)}
        title="Assign Faculty Guide"
        description="Select an eligible faculty member to serve as PRIMARY_GUIDE or CO_GUIDE."
      >
        {assignGuideOpen ? (
          <AssignGuideForm
            project={project}
            onClose={() => setAssignGuideOpen(false)}
            onSuccess={refreshTeam}
          />
        ) : null}
      </Dialog>

      <ConfirmDialog
        open={Boolean(memberToDeactivate)}
        onClose={() => setMemberToDeactivate(null)}
        title="Deactivate Team Member"
        description={`Mark ${memberToDeactivate?.display_name ?? "participant"} as inactive on this project? Historical participation remains preserved.`}
        confirmLabel="Deactivate Member"
        confirmVariant="destructive"
        onConfirm={async () => {
          if (!memberToDeactivate) return;
          try {
            await deactivateProjectMember(project.id, memberToDeactivate.id);
            setMemberToDeactivate(null);
            refreshTeam();
          } catch (err) {
            setActionError(
              toResearchOpsFormError(err, "Unable to deactivate project member.")
            );
            setMemberToDeactivate(null);
          }
        }}
      />

      <ConfirmDialog
        open={Boolean(guideToDeactivate)}
        onClose={() => setGuideToDeactivate(null)}
        title="Deactivate Guide Assignment"
        description={`End ${guideToDeactivate?.guide_name ?? "guide"}'s active supervision assignment? Historical records remain intact.`}
        confirmLabel="Deactivate Guide"
        confirmVariant="destructive"
        onConfirm={async () => {
          if (!guideToDeactivate) return;
          try {
            await deactivateProjectGuide(project.id, guideToDeactivate.id);
            setGuideToDeactivate(null);
            refreshTeam();
          } catch (err) {
            setActionError(
              toResearchOpsFormError(err, "Unable to deactivate guide assignment.")
            );
            setGuideToDeactivate(null);
          }
        }}
      />
    </div>
  );
}
