"use client";

import { Building2, ShieldAlert } from "lucide-react";
import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { Select } from "@/components/ui/select";
import { useAuth } from "@/lib/auth/context";

export function WorkspaceSwitcher() {
  const { auth, switchTenant, isSwitching } = useAuth();
  if (!auth) {
    return null;
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      {auth.workspaces.length > 0 ? (
        <div className="flex items-center gap-2">
          <Building2
            className="hidden size-4 text-[var(--muted-foreground)] sm:block"
            aria-hidden="true"
          />
          <label htmlFor="workspace-select" className="sr-only">
            Active institutional workspace
          </label>
          <Select
            id="workspace-select"
            aria-label="Active institutional workspace"
            value={auth.active_tenant?.id ?? ""}
            disabled={isSwitching}
            onChange={(e) => {
              const target = e.target.value;
              if (target && target !== auth.active_tenant?.id) {
                void switchTenant(target);
              }
            }}
            className="h-9 min-w-[200px] max-w-[260px] text-[13px]"
          >
            {auth.workspaces.map((ws) => (
              <option key={ws.tenant_id} value={ws.tenant_id}>
                {ws.tenant_name}
                {ws.tenant_status !== "ACTIVE" ? ` (${ws.tenant_status})` : ""}
              </option>
            ))}
          </Select>
          {auth.active_tenant ? (
            <Badge
              variant={auth.active_tenant.status === "ACTIVE" ? "success" : "warning"}
              className="hidden md:inline-flex"
            >
              {auth.active_tenant.status}
            </Badge>
          ) : null}
        </div>
      ) : null}

      {auth.user.is_platform_admin ? (
        <Link
          href="/platform/tenants"
          className="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--warning)]/40 bg-[var(--warning-subtle)] px-2.5 text-[12px] font-medium text-[var(--foreground)] transition-colors hover:opacity-90"
        >
          <ShieldAlert className="size-3.5" aria-hidden="true" />
          <span>Control Plane</span>
        </Link>
      ) : null}
    </div>
  );
}
