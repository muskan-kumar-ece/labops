"use client";

import { Building2 } from "lucide-react";
import Link from "next/link";

import { RelationshipsWorkspace } from "@/components/organization/RelationshipsWorkspace";
import { EmptyState } from "@/components/shared/EmptyState";
import { Badge } from "@/components/ui/badge";
import { useAuth } from "@/lib/auth/context";

export default function OrganizationRelationshipsPage() {
  const { auth, can } = useAuth();
  const canManageRelationships =
    can("organization.profile.manage") && auth?.membership?.scope_level === "TENANT";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-[24px] font-semibold tracking-[-0.02em]">
              Affiliated Institutions & Relationships
            </h1>
            <Badge variant="outline">ADR-007 Isolated</Badge>
          </div>
          <p className="mt-1 text-[14px] text-[var(--muted-foreground)]">
            Govern metadata-only university affiliations, affiliated colleges, and
            research consortia without cross-tenant data leakage.
          </p>
        </div>
        <Link
          href="/organization/profile"
          className="inline-flex h-9 items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[13px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
        >
          <Building2 className="size-4" aria-hidden="true" />
          <span>Back to Institution Profile</span>
        </Link>
      </div>

      {canManageRelationships ? (
        <RelationshipsWorkspace />
      ) : (
        <EmptyState
          title="Institution-wide scope required"
          description="Viewing and managing institutional relationships requires TENANT scope and organization.profile.manage permission."
        />
      )}
    </div>
  );
}
