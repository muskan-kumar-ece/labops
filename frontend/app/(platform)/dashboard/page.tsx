"use client";

import { useQuery } from "@tanstack/react-query";
import {
  Building2,
  FileSearch,
  KeyRound,
  MapPin,
  Network,
  ShieldCheck,
  Users,
} from "lucide-react";
import Link from "next/link";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { EmptyState } from "@/components/shared/EmptyState";
import { StatCard } from "@/components/shared/StatCard";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { apiFetch } from "@/lib/api/client";
import { PermissionGate, useAuth } from "@/lib/auth/context";
import { CampusRecord, DepartmentRecord, PaginatedResponse } from "@/lib/auth/types";

export default function WorkspaceDashboardPage() {
  const { auth } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";

  const campusesQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "campuses") : ["idle", "campuses"],
    queryFn: () => apiFetch<PaginatedResponse<CampusRecord>>("/organization/campuses/"),
    enabled: Boolean(tenantId && (!auth?.requires_mfa || auth?.mfa_verified)),
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "departments")
      : ["idle", "departments"],
    queryFn: () =>
      apiFetch<PaginatedResponse<DepartmentRecord>>("/organization/departments/"),
    enabled: Boolean(tenantId && (!auth?.requires_mfa || auth?.mfa_verified)),
  });

  if (!auth?.active_tenant) {
    return (
      <EmptyState
        title="No active institutional workspace"
        description="Your account is not bound to an active institutional tenant."
      />
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="text-[12px] font-medium uppercase tracking-[0.06em] text-[var(--muted-foreground)]">
            Institutional Governance Workspace
          </p>
          <h1 className="mt-1 text-[24px] font-semibold tracking-[-0.02em]">
            {auth.active_tenant.name}
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Signed in as {auth.user.full_name} · Scope{" "}
            <span className="font-mono font-medium text-[var(--foreground)]">
              {auth.membership?.scope_level ?? "N/A"}
            </span>
          </p>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {auth.roles.map((slug) => (
            <Badge key={slug} variant="outline" className="font-mono">
              {slug}
            </Badge>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Active Campuses"
          value={campusesQuery.data?.count ?? campusesQuery.data?.results.length ?? "—"}
          helperText="Scoped institutional campuses"
          isLoading={campusesQuery.isLoading}
        />
        <StatCard
          label="Departments"
          value={
            departmentsQuery.data?.count ?? departmentsQuery.data?.results.length ?? "—"
          }
          helperText="Within visible campuses"
          isLoading={departmentsQuery.isLoading}
        />
        <StatCard
          label="Effective Permissions"
          value={auth.permissions.length}
          helperText={`Policy version v${auth.membership?.permission_version ?? 1}`}
        />
        <StatCard
          label="Account MFA"
          value={
            auth.mfa_verified ? "Verified" : auth.user.mfa_enabled ? "Pending" : "Off"
          }
          helperText={auth.requires_mfa ? "Mandatory for role" : "Optional for role"}
        />
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
        <Card>
          <CardHeader>
            <Building2 className="size-4 text-[var(--primary)]" aria-hidden="true" />
            <CardTitle className="mt-2">Organization Structure</CardTitle>
            <CardDescription>
              Manage campuses, departments, and institutional profile metadata.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            <Link
              href="/organization/campuses"
              className="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] px-3 text-[12px] font-medium hover:bg-[var(--muted)]"
            >
              <MapPin className="size-3.5" aria-hidden="true" />
              <span>Campuses</span>
            </Link>
            <Link
              href="/organization/departments"
              className="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] px-3 text-[12px] font-medium hover:bg-[var(--muted)]"
            >
              <Network className="size-3.5" aria-hidden="true" />
              <span>Departments</span>
            </Link>
          </CardContent>
        </Card>

        <PermissionGate
          anyOf={["organization.users.invite", "organization.roles.manage"]}
        >
          <Card>
            <CardHeader>
              <Users className="size-4 text-[var(--primary)]" aria-hidden="true" />
              <CardTitle className="mt-2">Access & RBAC Governance</CardTitle>
              <CardDescription>
                Invite institutional staff, assign scopes, customize roles, and apply
                GRANT/DENY overrides.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-wrap gap-2">
              <Link
                href="/organization/members"
                className="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-md)] bg-[var(--primary)] px-3 text-[12px] font-medium text-[var(--primary-foreground)]"
              >
                <Users className="size-3.5" aria-hidden="true" />
                <span>Staff & Invites</span>
              </Link>
              <Link
                href="/organization/roles"
                className="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] px-3 text-[12px] font-medium hover:bg-[var(--muted)]"
              >
                <ShieldCheck className="size-3.5" aria-hidden="true" />
                <span>Roles</span>
              </Link>
            </CardContent>
          </Card>
        </PermissionGate>

        <Card>
          <CardHeader>
            <KeyRound className="size-4 text-[var(--primary)]" aria-hidden="true" />
            <CardTitle className="mt-2">Security & Compliance</CardTitle>
            <CardDescription>
              Inspect active device sessions or review immutable institutional audit logs.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            <Link
              href="/settings"
              className="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] px-3 text-[12px] font-medium hover:bg-[var(--muted)]"
            >
              <KeyRound className="size-3.5" aria-hidden="true" />
              <span>Active Sessions</span>
            </Link>
            <PermissionGate permission="organization.audit.view">
              <Link
                href="/organization/audit-logs"
                className="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] px-3 text-[12px] font-medium hover:bg-[var(--muted)]"
              >
                <FileSearch className="size-3.5" aria-hidden="true" />
                <span>Audit Logs</span>
              </Link>
            </PermissionGate>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
