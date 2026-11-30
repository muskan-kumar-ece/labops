"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Edit3, Plus, ShieldCheck, Trash2 } from "lucide-react";
import { FormEvent, useMemo, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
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
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { PermissionGate, useAuth } from "@/lib/auth/context";
import { PermissionCatalogItem, RoleRecord, ScopeLevel } from "@/lib/auth/types";

export default function RolesAndPermissionsPage() {
  const { auth, can, canAny } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const mfaSatisfied = !auth?.requires_mfa || auth?.mfa_verified;
  const canManageRoles = can("organization.roles.manage");
  const canViewRoles = canAny("organization.roles.manage", "organization.users.invite");
  const queryClient = useQueryClient();

  const rolesQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "roles") : ["idle", "roles"],
    queryFn: () =>
      apiFetch<{ results: RoleRecord[] }>("/organization/roles/?page_size=100"),
    enabled: Boolean(tenantId && canViewRoles && mfaSatisfied),
  });

  const permissionsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "perm-catalog")
      : ["idle", "perm-catalog"],
    queryFn: () =>
      apiFetch<{ results: PermissionCatalogItem[] }>(
        "/organization/permissions/?page_size=100"
      ),
    enabled: Boolean(tenantId && canViewRoles && mfaSatisfied),
  });

  const groupedPermissions = useMemo(() => {
    const groups = new Map<string, PermissionCatalogItem[]>();
    for (const p of permissionsQuery.data?.results ?? []) {
      const list = groups.get(p.module_namespace) ?? [];
      list.push(p);
      groups.set(p.module_namespace, list);
    }
    return Array.from(groups.entries());
  }, [permissionsQuery.data?.results]);

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<RoleRecord | null>(null);
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [description, setDescription] = useState("");
  const [defaultScope, setDefaultScope] = useState<ScopeLevel>("DEPARTMENT");
  const [selectedCodes, setSelectedCodes] = useState<string[]>([]);
  const [modalError, setModalError] = useState<string | null>(null);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  function openCreate() {
    setEditing(null);
    setName("");
    setSlug("");
    setDescription("");
    setDefaultScope("DEPARTMENT");
    setSelectedCodes([]);
    setModalError(null);
    setError(null);
    setModalOpen(true);
  }

  function openEdit(r: RoleRecord) {
    setEditing(r);
    setName(r.name);
    setSlug(r.slug);
    setDescription(r.description);
    setDefaultScope(r.default_scope);
    setSelectedCodes(r.permission_codes);
    setModalError(null);
    setError(null);
    setModalOpen(true);
  }

  const saveMutation = useMutation({
    mutationFn: () => {
      if (editing) {
        return apiFetch<RoleRecord>(`/organization/roles/${editing.id}/`, {
          method: "PATCH",
          body: {
            name: name.trim(),
            description: description.trim(),
            default_scope: defaultScope,
            permission_codes: selectedCodes,
          },
        });
      }
      return apiFetch<RoleRecord>("/organization/roles/", {
        method: "POST",
        body: {
          name: name.trim(),
          slug: slug.trim().toLowerCase(),
          description: description.trim(),
          default_scope: defaultScope,
          permission_codes: selectedCodes,
        },
      });
    },
    onSuccess: () => {
      setModalOpen(false);
      setModalError(null);
      setError(null);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "roles"),
      });
    },
    onError: (err) => {
      setModalError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to save role."
      );
      setError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to save role." }
      );
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) =>
      apiFetch(`/organization/roles/${id}/`, { method: "DELETE" }),
    onSuccess: () => {
      setError(null);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "roles"),
      });
    },
    onError: (err) => {
      setError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to delete role." }
      );
    },
  });

  function togglePerm(code: string) {
    setSelectedCodes((prev) =>
      prev.includes(code) ? prev.filter((c) => c !== code) : [...prev, code]
    );
  }

  function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    saveMutation.mutate();
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em]">
            Roles & RBAC Matrix
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            15 institutional templates plus custom roles. Platform-level permissions are
            strictly excluded.
          </p>
        </div>

        <PermissionGate permission="organization.roles.manage">
          <Button type="button" onClick={openCreate}>
            <Plus className="size-4" aria-hidden="true" />
            <span>Create Custom Role</span>
          </Button>
        </PermissionGate>
      </div>

      {error ? (
        <ErrorState
          title="RBAC policy error"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <PermissionGate
        anyOf={["organization.roles.manage", "organization.users.invite"]}
        fallback={
          <EmptyState
            title="Role catalog access restricted"
            description="Viewing or managing institutional roles requires role administration or invitation permission."
            icon={<ShieldCheck className="size-5" aria-hidden="true" />}
          />
        }
      >
        {rolesQuery.isLoading ? (
          <Skeleton className="h-56 w-full" />
        ) : rolesQuery.error ? (
          <ErrorState
            title="Unable to load institutional roles"
            message={
              rolesQuery.error instanceof LabOpsClientError
                ? rolesQuery.error.message
                : "Could not retrieve RBAC roles."
            }
            requestId={
              rolesQuery.error instanceof LabOpsClientError
                ? rolesQuery.error.requestId
                : undefined
            }
            onRetry={() => void rolesQuery.refetch()}
          />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Role</TableHead>
                <TableHead>Type</TableHead>
                <TableHead>Default Scope</TableHead>
                <TableHead>Capabilities</TableHead>
                <TableHead>Members</TableHead>
                {canManageRoles ? (
                  <TableHead className="text-right">Actions</TableHead>
                ) : null}
              </TableRow>
            </TableHeader>
            <TableBody>
              {(rolesQuery.data?.results ?? []).map((role) => (
                <TableRow key={role.id}>
                  <TableCell>
                    <p className="font-medium">{role.name}</p>
                    <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
                      {role.slug}
                    </p>
                  </TableCell>
                  <TableCell>
                    <Badge variant={role.is_system_role ? "outline" : "info"}>
                      {role.is_system_role ? "Predefined" : "Custom"}
                    </Badge>
                  </TableCell>
                  <TableCell>
                    <Badge variant="outline">{role.default_scope}</Badge>
                  </TableCell>
                  <TableCell className="tabular-nums font-medium">
                    {role.permission_codes.length}
                  </TableCell>
                  <TableCell className="tabular-nums text-[var(--muted-foreground)]">
                    {role.member_count}
                  </TableCell>
                  {canManageRoles ? (
                    <TableCell className="text-right">
                      <div className="inline-flex items-center gap-1">
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={() => openEdit(role)}
                        >
                          <Edit3 className="size-3.5" aria-hidden="true" />
                          <span>Configure</span>
                        </Button>
                        {!role.is_system_role ? (
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            disabled={role.member_count > 0 || deleteMutation.isPending}
                            onClick={() => deleteMutation.mutate(role.id)}
                          >
                            <Trash2 className="size-3.5" aria-hidden="true" />
                            <span>Delete</span>
                          </Button>
                        ) : null}
                      </div>
                    </TableCell>
                  ) : null}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </PermissionGate>

      <Dialog
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title={editing ? `Configure Role · ${editing.name}` : "Create Custom Role"}
        className="max-w-2xl"
      >
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <label htmlFor="role-name" className="block text-[13px] font-medium">
                Role Display Name
              </label>
              <Input
                id="role-name"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </div>
            {!editing ? (
              <div className="space-y-1.5">
                <label htmlFor="role-slug" className="block text-[13px] font-medium">
                  Role Slug
                </label>
                <Input
                  id="role-slug"
                  required
                  placeholder="safety_officer"
                  value={slug}
                  onChange={(e) => setSlug(e.target.value.toLowerCase())}
                  className="font-mono lowercase"
                />
              </div>
            ) : (
              <div className="space-y-1.5">
                <label htmlFor="role-scope" className="block text-[13px] font-medium">
                  Default Scope
                </label>
                <Select
                  id="role-scope"
                  value={defaultScope}
                  onChange={(e) => setDefaultScope(e.target.value as ScopeLevel)}
                >
                  <option value="TENANT">TENANT</option>
                  <option value="CAMPUS">CAMPUS</option>
                  <option value="DEPARTMENT">DEPARTMENT</option>
                  <option value="OWNED_ONLY">OWNED_ONLY</option>
                </Select>
              </div>
            )}
          </div>

          {!editing ? (
            <div className="space-y-1.5">
              <label htmlFor="role-scope-new" className="block text-[13px] font-medium">
                Default Scope
              </label>
              <Select
                id="role-scope-new"
                value={defaultScope}
                onChange={(e) => setDefaultScope(e.target.value as ScopeLevel)}
              >
                <option value="TENANT">TENANT</option>
                <option value="CAMPUS">CAMPUS</option>
                <option value="DEPARTMENT">DEPARTMENT</option>
                <option value="OWNED_ONLY">OWNED_ONLY</option>
              </Select>
            </div>
          ) : null}

          <div className="space-y-1.5">
            <label htmlFor="role-desc" className="block text-[13px] font-medium">
              Description
            </label>
            <Input
              id="role-desc"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>

          <div className="space-y-3 rounded-[var(--radius-md)] border border-[var(--border)] p-3">
            <div className="flex items-center gap-2 text-[13px] font-semibold">
              <ShieldCheck className="size-4 text-[var(--primary)]" aria-hidden="true" />
              <span>Assignable Institutional Permissions ({selectedCodes.length})</span>
            </div>
            <div className="max-h-64 space-y-3 overflow-y-auto pr-1">
              {groupedPermissions.map(([namespace, items]) => (
                <div key={namespace} className="space-y-1.5">
                  <p className="font-mono text-[11px] font-semibold uppercase tracking-wider text-[var(--muted-foreground)]">
                    {namespace}
                  </p>
                  <div className="grid grid-cols-1 gap-1 sm:grid-cols-2">
                    {items.map((perm) => (
                      <label
                        key={perm.id}
                        className="flex cursor-pointer items-start gap-2 rounded px-1.5 py-1 text-[12px] hover:bg-[var(--muted)]/50"
                      >
                        <input
                          type="checkbox"
                          className="mt-0.5"
                          checked={selectedCodes.includes(perm.code)}
                          onChange={() => togglePerm(perm.code)}
                        />
                        <span>
                          <span className="block font-mono font-medium">{perm.code}</span>
                          <span className="text-[11px] text-[var(--muted-foreground)]">
                            {perm.description}
                          </span>
                        </span>
                      </label>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>

          {modalError ? (
            <p role="alert" className="text-[12px] text-[var(--destructive)]">
              {modalError}
            </p>
          ) : null}

          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setModalOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" isLoading={saveMutation.isPending}>
              {editing ? "Update Role Policy" : "Create Role"}
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
