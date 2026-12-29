"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Calendar, Lock, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { FormEvent, useState } from "react";

import { relationshipStatusVariant } from "@/components/organization/RelationshipsWorkspace";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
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
  getOrganizationRelationship,
  INSTITUTION_RELATIONSHIP_STATUS_LABELS,
  INSTITUTION_RELATIONSHIP_TYPE_LABELS,
  InstitutionRelationshipStatus,
  InstitutionRelationshipType,
  updateOrganizationRelationship,
} from "@/lib/api/organization";
import { useAuth } from "@/lib/auth/context";

const TYPES: InstitutionRelationshipType[] = [
  "AFFILIATED_COLLEGE",
  "AFFILIATING_UNIVERSITY",
  "CONSTITUENT_INSTITUTE",
  "RESEARCH_CONSORTIUM",
];

const STATUSES: InstitutionRelationshipStatus[] = ["ACTIVE", "INACTIVE", "ENDED"];

export default function OrganizationRelationshipDetailPage() {
  const params = useParams<{ id: string }>();
  const relationshipId = typeof params?.id === "string" ? params.id : "";
  const { auth, can } = useAuth();
  const queryClient = useQueryClient();
  const tenantId = auth?.active_tenant?.id ?? "";
  const mfaSatisfied = !auth?.requires_mfa || auth?.mfa_verified;
  const canManageRelationships =
    can("organization.profile.manage") && auth?.membership?.scope_level === "TENANT";

  const detailQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "org", "relationships", "detail", relationshipId)
      : ["idle", "org", "relationship", relationshipId],
    queryFn: () => getOrganizationRelationship(relationshipId),
    enabled: Boolean(
      tenantId && relationshipId && canManageRelationships && mfaSatisfied
    ),
  });

  const rel = detailQuery.data;
  const isEnded = rel?.status === "ENDED";

  const [draft, setDraft] = useState<
    Partial<{
      name: string;
      relType: InstitutionRelationshipType;
      status: InstitutionRelationshipStatus;
      effectiveFrom: string;
      effectiveTo: string;
      notes: string;
    }>
  >({});
  const formState = {
    name: draft.name ?? rel?.related_institution_name ?? "",
    relType: draft.relType ?? rel?.relationship_type ?? "AFFILIATED_COLLEGE",
    status: draft.status ?? rel?.status ?? "ACTIVE",
    effectiveFrom:
      draft.effectiveFrom !== undefined
        ? draft.effectiveFrom
        : (rel?.effective_from ?? ""),
    effectiveTo:
      draft.effectiveTo !== undefined ? draft.effectiveTo : (rel?.effective_to ?? ""),
    notes: draft.notes ?? rel?.notes ?? "",
  };
  const [clientError, setClientError] = useState<string | null>(null);
  const [saveNotice, setSaveNotice] = useState<string | null>(null);

  const updateMutation = useMutation({
    mutationFn: () =>
      updateOrganizationRelationship(relationshipId, {
        related_institution_name: formState.name.trim(),
        relationship_type: formState.relType,
        status: formState.status,
        effective_from: formState.effectiveFrom || null,
        effective_to: formState.effectiveTo || null,
        notes: formState.notes.trim(),
      }),
    onSuccess: async (updated) => {
      setClientError(null);
      setDraft({});
      setSaveNotice(
        `Relationship updated (${INSTITUTION_RELATIONSHIP_STATUS_LABELS[updated.status]}).`
      );
      if (tenantId) {
        await queryClient.invalidateQueries({
          queryKey: tenantQueryKey(tenantId, "org", "relationships"),
        });
      }
    },
  });

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    setSaveNotice(null);
    setClientError(null);
    if (isEnded) {
      return;
    }
    if (!formState.name.trim()) {
      setClientError("Related institution name is required.");
      return;
    }
    if (
      formState.effectiveFrom &&
      formState.effectiveTo &&
      formState.effectiveTo < formState.effectiveFrom
    ) {
      setClientError("Effective end date cannot be earlier than start date.");
      return;
    }
    updateMutation.mutate();
  };

  if (!canManageRelationships) {
    return (
      <div className="space-y-4">
        <h1 className="text-[24px] font-semibold tracking-[-0.02em]">
          Institutional Relationship Detail
        </h1>
        <EmptyState
          title="Institution-wide scope required"
          description="Inspecting or updating institutional relationships requires TENANT scope and organization.profile.manage permission."
        />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <nav aria-label="Breadcrumb" className="text-[13px] text-[var(--muted-foreground)]">
        <ol className="flex items-center gap-2">
          <li>
            <Link
              href="/organization/relationships"
              className="inline-flex items-center gap-1 hover:text-[var(--foreground)]"
            >
              <ArrowLeft className="size-3.5" aria-hidden="true" />
              <span>Affiliated Institutions</span>
            </Link>
          </li>
          <li aria-hidden="true">/</li>
          <li className="font-medium text-[var(--foreground)]" aria-current="page">
            {rel?.related_institution_name ?? "Relationship Record"}
          </li>
        </ol>
      </nav>

      {detailQuery.isLoading ? (
        <Card>
          <CardContent className="space-y-3 p-6">
            <Skeleton className="h-7 w-72" />
            <Skeleton className="h-24 w-full" />
          </CardContent>
        </Card>
      ) : detailQuery.isError ? (
        <ErrorState
          message={
            detailQuery.error instanceof LabOpsClientError
              ? detailQuery.error.message
              : "Failed to load relationship record."
          }
          requestId={
            detailQuery.error instanceof LabOpsClientError
              ? detailQuery.error.requestId
              : undefined
          }
          onRetry={() => void detailQuery.refetch()}
        />
      ) : rel ? (
        <>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-[24px] font-semibold tracking-[-0.02em]">
                  {rel.related_institution_name}
                </h1>
                <Badge variant={relationshipStatusVariant(rel.status)}>
                  {INSTITUTION_RELATIONSHIP_STATUS_LABELS[rel.status] ?? rel.status}
                </Badge>
                <Badge variant="outline">
                  {INSTITUTION_RELATIONSHIP_TYPE_LABELS[rel.relationship_type] ??
                    rel.relationship_type}
                </Badge>
              </div>
              <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
                Created{" "}
                <span className="tabular-nums">{rel.created_at.slice(0, 10)}</span> ·{" "}
                {rel.related_tenant_id
                  ? "Partner LabOps Tenant Linked (Metadata Only)"
                  : "External Institution (No Tenant Link)"}
              </p>
            </div>
          </div>

          <div
            role="note"
            className="flex items-start gap-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--muted)]/50 px-4 py-3 text-[13px] text-[var(--muted-foreground)]"
          >
            <ShieldCheck
              className="mt-0.5 size-4 shrink-0 text-[var(--primary)]"
              aria-hidden="true"
            />
            <p>
              <span className="font-semibold text-[var(--foreground)]">
                ADR-007 Cross-Tenant Isolation Enforced:
              </span>{" "}
              This relationship carries zero cross-tenant RLS visibility, user session
              sharing, equipment access, research linking, or dashboard aggregation.
            </p>
          </div>

          {isEnded ? (
            <div
              role="status"
              className="flex items-center gap-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-4 py-3 text-[13px] font-medium text-[var(--foreground)]"
            >
              <Lock className="size-4 shrink-0" aria-hidden="true" />
              <span>
                Terminal State: Ended relationships are immutable and cannot be reopened
                or edited.
              </span>
            </div>
          ) : null}

          <Card>
            <CardHeader>
              <CardTitle as="h2">Governance Metadata & Lifecycle</CardTitle>
              <CardDescription>
                Update institutional metadata, active charter dates, notes, or lifecycle
                state (`ACTIVE`, `INACTIVE`, or permanent `ENDED`).
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form onSubmit={handleSubmit} className="space-y-4">
                {saveNotice ? (
                  <div
                    role="status"
                    className="rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-4 py-2.5 text-[13px] text-[var(--success)]"
                  >
                    {saveNotice}
                  </div>
                ) : null}

                {clientError || updateMutation.isError ? (
                  <ErrorState
                    message={
                      clientError ??
                      (updateMutation.error instanceof LabOpsClientError
                        ? updateMutation.error.message
                        : "Failed to save relationship changes.")
                    }
                    requestId={
                      !clientError && updateMutation.error instanceof LabOpsClientError
                        ? updateMutation.error.requestId
                        : undefined
                    }
                  />
                ) : null}

                <div className="grid gap-4 md:grid-cols-2">
                  <div className="space-y-1">
                    <label
                      htmlFor="rel-detail-name"
                      className="text-[13px] font-medium text-[var(--foreground)]"
                    >
                      Related Institution Name *
                    </label>
                    <Input
                      id="rel-detail-name"
                      value={formState.name}
                      onChange={(e) =>
                        setDraft((prev) => ({ ...prev, name: e.target.value }))
                      }
                      disabled={isEnded}
                      required
                      maxLength={255}
                    />
                  </div>
                  <div className="space-y-1">
                    <label
                      htmlFor="rel-detail-type"
                      className="text-[13px] font-medium text-[var(--foreground)]"
                    >
                      Relationship Type *
                    </label>
                    <Select
                      id="rel-detail-type"
                      value={formState.relType}
                      onChange={(e) =>
                        setDraft((prev) => ({
                          ...prev,
                          relType: e.target.value as InstitutionRelationshipType,
                        }))
                      }
                      disabled={isEnded}
                    >
                      {TYPES.map((tp) => (
                        <option key={tp} value={tp}>
                          {INSTITUTION_RELATIONSHIP_TYPE_LABELS[tp]}
                        </option>
                      ))}
                    </Select>
                  </div>
                  <div className="space-y-1">
                    <label
                      htmlFor="rel-detail-status"
                      className="text-[13px] font-medium text-[var(--foreground)]"
                    >
                      Lifecycle Status *
                    </label>
                    <Select
                      id="rel-detail-status"
                      value={formState.status}
                      onChange={(e) =>
                        setDraft((prev) => ({
                          ...prev,
                          status: e.target.value as InstitutionRelationshipStatus,
                        }))
                      }
                      disabled={isEnded}
                    >
                      {STATUSES.map((st) => (
                        <option key={st} value={st}>
                          {INSTITUTION_RELATIONSHIP_STATUS_LABELS[st]}
                        </option>
                      ))}
                    </Select>
                  </div>
                  <div className="space-y-1">
                    <span className="block text-[13px] font-medium text-[var(--foreground)]">
                      Partner Tenant Reference
                    </span>
                    <div className="flex h-10 items-center rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 px-3 font-mono text-[12px] text-[var(--muted-foreground)]">
                      {rel.related_tenant_id ?? "External / Unlinked Institution"}
                    </div>
                  </div>
                  <div className="space-y-1">
                    <label
                      htmlFor="rel-detail-from"
                      className="flex items-center gap-1.5 text-[13px] font-medium text-[var(--foreground)]"
                    >
                      <Calendar className="size-3.5" aria-hidden="true" />
                      <span>Effective From</span>
                    </label>
                    <Input
                      id="rel-detail-from"
                      type="date"
                      value={formState.effectiveFrom}
                      onChange={(e) =>
                        setDraft((prev) => ({ ...prev, effectiveFrom: e.target.value }))
                      }
                      disabled={isEnded}
                    />
                  </div>
                  <div className="space-y-1">
                    <label
                      htmlFor="rel-detail-to"
                      className="flex items-center gap-1.5 text-[13px] font-medium text-[var(--foreground)]"
                    >
                      <Calendar className="size-3.5" aria-hidden="true" />
                      <span>Effective To</span>
                    </label>
                    <Input
                      id="rel-detail-to"
                      type="date"
                      value={formState.effectiveTo}
                      onChange={(e) =>
                        setDraft((prev) => ({ ...prev, effectiveTo: e.target.value }))
                      }
                      disabled={isEnded}
                    />
                  </div>
                </div>

                <div className="space-y-1">
                  <label
                    htmlFor="rel-detail-notes"
                    className="text-[13px] font-medium text-[var(--foreground)]"
                  >
                    Governance Notes
                  </label>
                  <textarea
                    id="rel-detail-notes"
                    rows={4}
                    value={formState.notes}
                    onChange={(e) =>
                      setDraft((prev) => ({ ...prev, notes: e.target.value }))
                    }
                    disabled={isEnded}
                    className="w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[14px] text-[var(--foreground)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)] disabled:cursor-not-allowed disabled:opacity-50"
                  />
                </div>

                <div className="flex justify-end gap-2">
                  <Link
                    href="/organization/relationships"
                    className="inline-flex h-10 items-center rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-4 text-[14px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
                  >
                    Return to List
                  </Link>
                  {!isEnded ? (
                    <Button type="submit" isLoading={updateMutation.isPending}>
                      Save Changes
                    </Button>
                  ) : null}
                </div>
              </form>
            </CardContent>
          </Card>
        </>
      ) : null}
    </div>
  );
}
