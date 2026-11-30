"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, ShieldAlert, Sliders, UserPlus, Users, XCircle } from "lucide-react";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ServerPagination } from "@/components/shared/DataTable";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs } from "@/components/ui/tabs";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { PermissionGate, useAuth } from "@/lib/auth/context";
import {
  CampusRecord,
  DepartmentRecord,
  InvitationRecord,
  MemberRecord,
  MembershipStatus,
  OverrideEffect,
  PaginatedResponse,
  PermissionCatalogItem,
  RoleRecord,
  ScopeLevel,
} from "@/lib/auth/types";

export default function MembersAndInvitationsPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const mfaSatisfied = !auth?.requires_mfa || auth?.mfa_verified;
  const canInvite = can("organization.users.invite");
  const canManageRoles = can("organization.roles.manage");
  const canViewMembers = canInvite || canManageRoles;
  const queryClient = useQueryClient();

  const [tab, setTab] = useState<"members" | "invitations">("members");
  const [membersPage, setMembersPage] = useState(1);
  const [membersPageSize, setMembersPageSize] = useState(25);
  const [invitesPage, setInvitesPage] = useState(1);
  const [invitesPageSize, setInvitesPageSize] = useState(25);
  const [modalError, setModalError] = useState<string | null>(null);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );
  const [notice, setNotice] = useState<string | null>(null);

  const membersQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "members", membersPage, membersPageSize)
      : ["idle", "members"],
    queryFn: () =>
      apiFetch<PaginatedResponse<MemberRecord>>(
        `/organization/memberships/?page=${membersPage}&page_size=${membersPageSize}`
      ),
    enabled: Boolean(tenantId && canViewMembers && mfaSatisfied),
  });

  const invitesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "invitations", invitesPage, invitesPageSize)
      : ["idle", "invites"],
    queryFn: () =>
      apiFetch<PaginatedResponse<InvitationRecord>>(
        `/organization/invitations/?page=${invitesPage}&page_size=${invitesPageSize}`
      ),
    enabled: Boolean(tenantId && canInvite && mfaSatisfied),
  });

  const rolesQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "roles", "all") : ["idle", "roles"],
    queryFn: () =>
      apiFetch<{ results: RoleRecord[] }>("/organization/roles/?page_size=100"),
    enabled: Boolean(tenantId && canViewMembers && mfaSatisfied),
  });

  const permissionsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "perm-catalog", "all")
      : ["idle", "perm-catalog"],
    queryFn: () =>
      apiFetch<{ results: PermissionCatalogItem[] }>(
        "/organization/permissions/?page_size=100"
      ),
    enabled: Boolean(tenantId && canManageRoles && mfaSatisfied),
  });

  const campusesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "campuses", "dropdown")
      : ["idle", "campuses"],
    queryFn: () =>
      apiFetch<PaginatedResponse<CampusRecord>>("/organization/campuses/?page_size=100"),
    enabled: Boolean(tenantId && canViewMembers && mfaSatisfied),
  });

  const deptsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "departments", "dropdown")
      : ["idle", "depts"],
    queryFn: () =>
      apiFetch<PaginatedResponse<DepartmentRecord>>(
        "/organization/departments/?page_size=100"
      ),
    enabled: Boolean(tenantId && canViewMembers && mfaSatisfied),
  });

  // Invite modal state
  const [inviteOpen, setInviteOpen] = useState(false);
  const [invEmail, setInvEmail] = useState("");
  const [invName, setInvName] = useState("");
  const [invRoleIds, setInvRoleIds] = useState<string[]>([]);
  const [invCampusId, setInvCampusId] = useState("");
  const [invDeptId, setInvDeptId] = useState("");

  // Edit membership modal state
  const [editingMember, setEditingMember] = useState<MemberRecord | null>(null);
  const [editStatus, setEditStatus] = useState<MembershipStatus>("ACTIVE");
  const [editScope, setEditScope] = useState<ScopeLevel>("DEPARTMENT");
  const [editRoleIds, setEditRoleIds] = useState<string[]>([]);

  // Overrides modal state
  const [overrideMember, setOverrideMember] = useState<MemberRecord | null>(null);
  const [ovList, setOvList] = useState<
    Array<{ permission_code: string; effect: OverrideEffect; reason: string }>
  >([]);
  const [ovPerm, setOvPerm] = useState("");
  const [ovEffect, setOvEffect] = useState<OverrideEffect>("DENY");
  const [ovReason, setOvReason] = useState("");

  const inviteMutation = useMutation({
    mutationFn: () =>
      apiFetch<InvitationRecord>("/organization/invitations/", {
        method: "POST",
        body: {
          email: invEmail.trim(),
          full_name: invName.trim(),
          intended_role_ids: invRoleIds,
          primary_campus_id: invCampusId || null,
          primary_department_id: invDeptId || null,
        },
      }),
    onSuccess: (created) => {
      setInviteOpen(false);
      setModalError(null);
      setInvEmail("");
      setInvName("");
      setInvRoleIds([]);
      setNotice(
        created.accept_path
          ? `Invitation created for ${created.email}. Onboarding path: ${created.accept_path}`
          : `Invitation sent to ${created.email}.`
      );
      setError(null);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "invitations"),
      });
    },
    onError: (err) => {
      setModalError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to create invitation."
      );
      setError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to create invitation." }
      );
    },
  });

  const revokeInviteMutation = useMutation({
    mutationFn: (id: string) =>
      apiFetch(`/organization/invitations/${id}/`, { method: "DELETE" }),
    onSuccess: () => {
      setError(null);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "invitations"),
      });
    },
    onError: (err) => {
      setError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to revoke invitation." }
      );
    },
  });

  const updateMemberMutation = useMutation({
    mutationFn: () => {
      if (!editingMember) {
        throw new Error("No membership selected.");
      }
      return apiFetch<MemberRecord>(`/organization/memberships/${editingMember.id}/`, {
        method: "PATCH",
        body: {
          status: editStatus,
          scope_level: editScope,
          role_ids: editRoleIds,
        },
      });
    },
    onSuccess: () => {
      setEditingMember(null);
      setModalError(null);
      setError(null);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "members"),
      });
    },
    onError: (err) => {
      setModalError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to update membership."
      );
      setError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to update membership." }
      );
    },
  });

  const saveOverridesMutation = useMutation({
    mutationFn: () => {
      if (!overrideMember) {
        throw new Error("No membership selected.");
      }
      return apiFetch<MemberRecord>(
        `/organization/memberships/${overrideMember.id}/overrides/`,
        {
          method: "PUT",
          body: { overrides: ovList },
        }
      );
    },
    onSuccess: () => {
      setOverrideMember(null);
      setModalError(null);
      setError(null);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "members"),
      });
    },
    onError: (err) => {
      setModalError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to save permission overrides."
      );
      setError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to save permission overrides." }
      );
    },
  });

  const resetMfaMutation = useMutation({
    mutationFn: (memberId: string) =>
      apiFetch(`/organization/memberships/${memberId}/reset-mfa/`, {
        method: "POST",
        body: {},
      }),
    onSuccess: () => {
      setNotice("Member TOTP secret cleared and active sessions revoked.");
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "members"),
      });
    },
    onError: (err) => {
      setError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to reset member MFA." }
      );
    },
  });

  function toggleRoleSelection(
    roleId: string,
    list: string[],
    setList: (v: string[]) => void
  ) {
    setList(
      list.includes(roleId) ? list.filter((id) => id !== roleId) : [...list, roleId]
    );
  }

  function handleInviteSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (invRoleIds.length === 0) {
      setModalError("Select at least one intended staff role.");
      setError({ message: "Select at least one intended staff role." });
      return;
    }
    setModalError(null);
    inviteMutation.mutate();
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em]">
            Staff Directory & Invitations
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Invite staff members with 72-hour hashed tokens and manage RBAC scopes and
            overrides.
          </p>
        </div>

        <PermissionGate permission="organization.users.invite">
          <Button
            type="button"
            onClick={() => {
              setModalError(null);
              setError(null);
              setInviteOpen(true);
            }}
          >
            <UserPlus className="size-4" aria-hidden="true" />
            <span>Invite Staff Member</span>
          </Button>
        </PermissionGate>
      </div>

      {notice ? (
        <div className="rounded-[var(--radius-md)] border border-[var(--success)]/40 bg-[var(--success-subtle)] px-4 py-3 text-[13px]">
          {notice}
        </div>
      ) : null}

      {error ? (
        <ErrorState
          title="Staff governance error"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <PermissionGate
        anyOf={["organization.users.invite", "organization.roles.manage"]}
        fallback={
          <EmptyState
            title="Staff governance access restricted"
            description="Viewing or managing institutional staff requires invitation or role management permissions."
            icon={<Users className="size-5" aria-hidden="true" />}
          />
        }
      >
        <Tabs
          tabs={[
            {
              id: "members",
              label: "Active & Historical Members",
              count: membersQuery.data?.count ?? membersQuery.data?.results.length,
            },
            ...(canInvite
              ? [
                  {
                    id: "invitations",
                    label: "Invitations",
                    count: invitesQuery.data?.count ?? invitesQuery.data?.results.length,
                  },
                ]
              : []),
          ]}
          activeTab={tab}
          onChange={(next) => setTab(next as "members" | "invitations")}
        />

        {tab === "members" ? (
          membersQuery.isLoading ? (
            <Skeleton className="h-48 w-full" />
          ) : membersQuery.error ? (
            <ErrorState
              title="Unable to load institutional members"
              message={
                membersQuery.error instanceof LabOpsClientError
                  ? membersQuery.error.message
                  : "Could not retrieve staff memberships."
              }
              requestId={
                membersQuery.error instanceof LabOpsClientError
                  ? membersQuery.error.requestId
                  : undefined
              }
              onRetry={() => void membersQuery.refetch()}
            />
          ) : (membersQuery.data?.results.length ?? 0) === 0 ? (
            <div className="space-y-3">
              <EmptyState
                title="No memberships in current scope"
                description="Invited staff appear here once they activate their membership."
                icon={<Users className="size-5" aria-hidden="true" />}
              />
              {membersPage > 1 && membersQuery.data?.count !== undefined ? (
                <ServerPagination
                  page={membersPage}
                  pageSize={membersPageSize}
                  totalCount={membersQuery.data.count}
                  onPageChange={setMembersPage}
                  onPageSizeChange={(nextSize) => {
                    setMembersPageSize(nextSize);
                    setMembersPage(1);
                  }}
                />
              ) : null}
            </div>
          ) : (
            <>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Staff Member</TableHead>
                    <TableHead>Roles</TableHead>
                    <TableHead>Scope</TableHead>
                    <TableHead>MFA</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead className="text-right">Actions</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(membersQuery.data?.results ?? []).map((m) => (
                    <TableRow key={m.id}>
                      <TableCell>
                        <p className="font-medium">{m.full_name}</p>
                        <p className="text-[12px] text-[var(--muted-foreground)]">
                          {m.email}
                        </p>
                      </TableCell>
                      <TableCell>
                        <div className="flex flex-wrap gap-1">
                          {m.roles.map((r) => (
                            <Badge key={r.id} variant="outline" className="font-mono">
                              {r.slug}
                            </Badge>
                          ))}
                          {m.overrides.length > 0 ? (
                            <Badge variant="warning">
                              {m.overrides.length} override(s)
                            </Badge>
                          ) : null}
                        </div>
                      </TableCell>
                      <TableCell>
                        <Badge variant="info">{m.scope_level}</Badge>
                      </TableCell>
                      <TableCell>
                        <Badge variant={m.mfa_enabled ? "success" : "outline"}>
                          {m.mfa_enabled ? "Enabled" : "Off"}
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <Badge
                          variant={m.status === "ACTIVE" ? "success" : "destructive"}
                        >
                          {m.status}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-right">
                        <div className="inline-flex flex-wrap justify-end gap-1">
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => {
                              setEditingMember(m);
                              setEditStatus(m.status);
                              setEditScope(m.scope_level);
                              setEditRoleIds(m.roles.map((r) => r.id));
                              setError(null);
                            }}
                          >
                            <Sliders className="size-3.5" aria-hidden="true" />
                            <span>Access</span>
                          </Button>
                          <PermissionGate permission="organization.roles.manage">
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() => {
                                setOverrideMember(m);
                                setOvList(
                                  m.overrides.map((o) => ({
                                    permission_code: o.permission_code,
                                    effect: o.effect,
                                    reason: o.reason,
                                  }))
                                );
                                setOvPerm(permissionsQuery.data?.results[0]?.code ?? "");
                                setModalError(null);
                                setError(null);
                              }}
                            >
                              <ShieldAlert className="size-3.5" aria-hidden="true" />
                              <span>Overrides</span>
                            </Button>
                          </PermissionGate>
                          {canInvite && m.mfa_enabled ? (
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              disabled={resetMfaMutation.isPending}
                              onClick={() => resetMfaMutation.mutate(m.id)}
                            >
                              <KeyRound className="size-3.5" aria-hidden="true" />
                              <span>Reset MFA</span>
                            </Button>
                          ) : null}
                        </div>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              {membersQuery.data?.count !== undefined ? (
                <ServerPagination
                  page={membersPage}
                  pageSize={membersPageSize}
                  totalCount={membersQuery.data.count}
                  onPageChange={setMembersPage}
                  onPageSizeChange={(nextSize) => {
                    setMembersPageSize(nextSize);
                    setMembersPage(1);
                  }}
                />
              ) : null}
            </>
          )
        ) : invitesQuery.isLoading ? (
          <Skeleton className="h-44 w-full" />
        ) : invitesQuery.error ? (
          <ErrorState
            title="Unable to load invitations"
            message={
              invitesQuery.error instanceof LabOpsClientError
                ? invitesQuery.error.message
                : "Could not retrieve pending invitations."
            }
            requestId={
              invitesQuery.error instanceof LabOpsClientError
                ? invitesQuery.error.requestId
                : undefined
            }
            onRetry={() => void invitesQuery.refetch()}
          />
        ) : (invitesQuery.data?.results.length ?? 0) === 0 ? (
          <div className="space-y-3">
            <EmptyState
              title="No invitations issued yet"
              description="Invite institutional staff members cleanly with single-use 72-hour onboarding tokens."
            />
            {invitesPage > 1 && invitesQuery.data?.count !== undefined ? (
              <ServerPagination
                page={invitesPage}
                pageSize={invitesPageSize}
                totalCount={invitesQuery.data.count}
                onPageChange={setInvitesPage}
                onPageSizeChange={(nextSize) => {
                  setInvitesPageSize(nextSize);
                  setInvitesPage(1);
                }}
              />
            ) : null}
          </div>
        ) : (
          <>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Invitee</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Expires</TableHead>
                  <TableHead className="text-right">Action</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(invitesQuery.data?.results ?? []).map((inv) => (
                  <TableRow key={inv.id}>
                    <TableCell>
                      <p className="font-medium">{inv.full_name || inv.email}</p>
                      <p className="text-[12px] text-[var(--muted-foreground)]">
                        {inv.email}
                      </p>
                    </TableCell>
                    <TableCell>
                      <Badge variant={inv.status === "PENDING" ? "warning" : "outline"}>
                        {inv.status}
                      </Badge>
                    </TableCell>
                    <TableCell className="tabular-nums text-[12px] text-[var(--muted-foreground)]">
                      {new Date(inv.expires_at).toLocaleString()}
                    </TableCell>
                    <TableCell className="text-right">
                      {inv.status === "PENDING" ? (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={() => revokeInviteMutation.mutate(inv.id)}
                        >
                          <XCircle className="size-3.5" aria-hidden="true" />
                          <span>Revoke</span>
                        </Button>
                      ) : null}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {invitesQuery.data?.count !== undefined ? (
              <ServerPagination
                page={invitesPage}
                pageSize={invitesPageSize}
                totalCount={invitesQuery.data.count}
                onPageChange={setInvitesPage}
                onPageSizeChange={(nextSize) => {
                  setInvitesPageSize(nextSize);
                  setInvitesPage(1);
                }}
              />
            ) : null}
          </>
        )}
      </PermissionGate>

      {/* Invite Staff Dialog */}
      <Dialog
        open={inviteOpen}
        onClose={() => setInviteOpen(false)}
        title="Invite Staff Member"
        description="Issues a hashed single-use 72-hour invitation token."
      >
        <form onSubmit={handleInviteSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label htmlFor="inv-email" className="block text-[13px] font-medium">
              Email Address
            </label>
            <Input
              id="inv-email"
              type="email"
              required
              value={invEmail}
              onChange={(e) => setInvEmail(e.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="inv-name" className="block text-[13px] font-medium">
              Full Name
            </label>
            <Input
              id="inv-name"
              required
              value={invName}
              onChange={(e) => setInvName(e.target.value)}
            />
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <label htmlFor="inv-campus" className="block text-[13px] font-medium">
                Primary Campus
              </label>
              <Select
                id="inv-campus"
                value={invCampusId}
                onChange={(e) => setInvCampusId(e.target.value)}
              >
                <option value="">Any / Tenant-Wide</option>
                {(campusesQuery.data?.results ?? []).map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </Select>
            </div>
            <div className="space-y-1.5">
              <label htmlFor="inv-dept" className="block text-[13px] font-medium">
                Primary Department
              </label>
              <Select
                id="inv-dept"
                value={invDeptId}
                onChange={(e) => setInvDeptId(e.target.value)}
              >
                <option value="">None</option>
                {(deptsQuery.data?.results ?? []).map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </Select>
            </div>
          </div>

          <fieldset className="space-y-2">
            <legend className="text-[13px] font-medium">Assign Roles</legend>
            <div className="grid max-h-44 grid-cols-1 gap-1.5 overflow-y-auto rounded-[var(--radius-md)] border border-[var(--border)] p-2.5">
              {(rolesQuery.data?.results ?? []).map((r) => (
                <label
                  key={r.id}
                  className="flex cursor-pointer items-center gap-2 text-[13px]"
                >
                  <input
                    type="checkbox"
                    checked={invRoleIds.includes(r.id)}
                    onChange={() => toggleRoleSelection(r.id, invRoleIds, setInvRoleIds)}
                  />
                  <span className="font-medium">{r.name}</span>
                  <span className="font-mono text-[11px] text-[var(--muted-foreground)]">
                    ({r.default_scope})
                  </span>
                </label>
              ))}
            </div>
          </fieldset>

          {modalError ? (
            <p role="alert" className="text-[12px] text-[var(--destructive)]">
              {modalError}
            </p>
          ) : null}

          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setInviteOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" isLoading={inviteMutation.isPending}>
              Send Invitation
            </Button>
          </div>
        </form>
      </Dialog>

      {/* Membership Access Dialog */}
      <Dialog
        open={Boolean(editingMember)}
        onClose={() => setEditingMember(null)}
        title={`Edit Access · ${editingMember?.full_name ?? ""}`}
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            updateMemberMutation.mutate();
          }}
          className="space-y-4"
        >
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <label htmlFor="m-status" className="block text-[13px] font-medium">
                Status
              </label>
              <Select
                id="m-status"
                value={editStatus}
                onChange={(e) => setEditStatus(e.target.value as MembershipStatus)}
              >
                <option value="ACTIVE">ACTIVE</option>
                <option value="SUSPENDED">SUSPENDED</option>
                <option value="REVOKED">REVOKED</option>
              </Select>
            </div>
            <div className="space-y-1.5">
              <label htmlFor="m-scope" className="block text-[13px] font-medium">
                Scope Ceiling
              </label>
              <Select
                id="m-scope"
                value={editScope}
                onChange={(e) => setEditScope(e.target.value as ScopeLevel)}
              >
                <option value="TENANT">TENANT</option>
                <option value="CAMPUS">CAMPUS</option>
                <option value="DEPARTMENT">DEPARTMENT</option>
                <option value="OWNED_ONLY">OWNED_ONLY</option>
              </Select>
            </div>
          </div>

          <fieldset className="space-y-2">
            <legend className="text-[13px] font-medium">Assigned Roles</legend>
            <div className="grid max-h-44 grid-cols-1 gap-1.5 overflow-y-auto rounded-[var(--radius-md)] border border-[var(--border)] p-2.5">
              {(rolesQuery.data?.results ?? []).map((r) => (
                <label
                  key={r.id}
                  className="flex cursor-pointer items-center gap-2 text-[13px]"
                >
                  <input
                    type="checkbox"
                    checked={editRoleIds.includes(r.id)}
                    onChange={() =>
                      toggleRoleSelection(r.id, editRoleIds, setEditRoleIds)
                    }
                  />
                  <span>{r.name}</span>
                </label>
              ))}
            </div>
          </fieldset>

          {modalError ? (
            <p role="alert" className="text-[12px] text-[var(--destructive)]">
              {modalError}
            </p>
          ) : null}

          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setEditingMember(null)}
            >
              Cancel
            </Button>
            <Button type="submit" isLoading={updateMemberMutation.isPending}>
              Save Access Policy
            </Button>
          </div>
        </form>
      </Dialog>

      {/* GRANT/DENY Overrides Dialog */}
      <Dialog
        open={Boolean(overrideMember)}
        onClose={() => setOverrideMember(null)}
        title={`Permission Overrides · ${overrideMember?.full_name ?? ""}`}
        description="DENY always overrides GRANT and role-inherited permissions."
      >
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <Select
              aria-label="Permission code"
              value={ovPerm}
              onChange={(e) => setOvPerm(e.target.value)}
              className="sm:col-span-2"
            >
              {(permissionsQuery.data?.results ?? []).map((p) => (
                <option key={p.id} value={p.code}>
                  {p.code}
                </option>
              ))}
            </Select>
            <Select
              aria-label="Override effect"
              value={ovEffect}
              onChange={(e) => setOvEffect(e.target.value as OverrideEffect)}
            >
              <option value="DENY">DENY</option>
              <option value="GRANT">GRANT</option>
            </Select>
          </div>
          <div className="flex gap-2">
            <Input
              placeholder="Audit reason (optional)"
              value={ovReason}
              onChange={(e) => setOvReason(e.target.value)}
            />
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                if (!ovPerm) {
                  return;
                }
                setOvList((prev) => [
                  ...prev.filter((item) => item.permission_code !== ovPerm),
                  { permission_code: ovPerm, effect: ovEffect, reason: ovReason.trim() },
                ]);
                setOvReason("");
              }}
            >
              Add
            </Button>
          </div>

          <div className="max-h-40 space-y-1.5 overflow-y-auto">
            {ovList.map((item) => (
              <div
                key={item.permission_code}
                className="flex items-center justify-between rounded-[var(--radius-md)] border border-[var(--border)] px-3 py-1.5 text-[12px]"
              >
                <div className="flex items-center gap-2">
                  <Badge variant={item.effect === "DENY" ? "destructive" : "success"}>
                    {item.effect}
                  </Badge>
                  <span className="font-mono">{item.permission_code}</span>
                </div>
                <button
                  type="button"
                  onClick={() =>
                    setOvList((prev) =>
                      prev.filter((x) => x.permission_code !== item.permission_code)
                    )
                  }
                  className="text-[var(--destructive)] hover:underline"
                >
                  Remove
                </button>
              </div>
            ))}
          </div>

          {modalError ? (
            <p role="alert" className="text-[12px] text-[var(--destructive)]">
              {modalError}
            </p>
          ) : null}

          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setOverrideMember(null)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              isLoading={saveOverridesMutation.isPending}
              onClick={() => saveOverridesMutation.mutate()}
            >
              Apply Overrides
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
