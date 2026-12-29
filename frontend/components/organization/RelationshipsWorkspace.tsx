"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowUpRight,
  Calendar,
  FilterX,
  Pencil,
  Plus,
  Search,
  ShieldCheck,
} from "lucide-react";
import Link from "next/link";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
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
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  createOrganizationRelationship,
  INSTITUTION_RELATIONSHIP_STATUS_LABELS,
  INSTITUTION_RELATIONSHIP_TYPE_LABELS,
  InstitutionRelationshipRecord,
  InstitutionRelationshipStatus,
  InstitutionRelationshipType,
  listOrganizationRelationships,
  updateOrganizationRelationship,
} from "@/lib/api/organization";
import { useAuth } from "@/lib/auth/context";

export function relationshipStatusVariant(
  status: InstitutionRelationshipStatus
): "success" | "warning" | "neutral" {
  if (status === "ACTIVE") {
    return "success";
  }
  if (status === "INACTIVE") {
    return "warning";
  }
  return "neutral";
}

function formatEffectiveWindow(rel: InstitutionRelationshipRecord): string {
  if (rel.effective_from && rel.effective_to) {
    return `${rel.effective_from} → ${rel.effective_to}`;
  }
  if (rel.effective_from) {
    return `From ${rel.effective_from}`;
  }
  if (rel.effective_to) {
    return `Until ${rel.effective_to}`;
  }
  return "Open-ended";
}

const RELATIONSHIP_TYPES: InstitutionRelationshipType[] = [
  "AFFILIATED_COLLEGE",
  "AFFILIATING_UNIVERSITY",
  "CONSTITUENT_INSTITUTE",
  "RESEARCH_CONSORTIUM",
];

const RELATIONSHIP_STATUSES: InstitutionRelationshipStatus[] = [
  "ACTIVE",
  "INACTIVE",
  "ENDED",
];

interface RelationshipFormState {
  relatedInstitutionName: string;
  relationshipType: InstitutionRelationshipType;
  effectiveFrom: string;
  effectiveTo: string;
  relatedTenantId: string;
  status: InstitutionRelationshipStatus;
  notes: string;
}

const EMPTY_CREATE_STATE: RelationshipFormState = {
  relatedInstitutionName: "",
  relationshipType: "AFFILIATED_COLLEGE",
  effectiveFrom: "",
  effectiveTo: "",
  relatedTenantId: "",
  status: "ACTIVE",
  notes: "",
};

export function RelationshipsWorkspace({ embedded = false }: { embedded?: boolean }) {
  const { auth, can } = useAuth();
  const queryClient = useQueryClient();
  const tenantId = auth?.active_tenant?.id ?? "";
  const mfaSatisfied = !auth?.requires_mfa || auth?.mfa_verified;
  const canManageRelationships =
    can("organization.profile.manage") && auth?.membership?.scope_level === "TENANT";

  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(embedded ? 10 : 25);
  const [searchInput, setSearchInput] = useState("");
  const [statusFilter, setStatusFilter] = useState<InstitutionRelationshipStatus | "">(
    ""
  );
  const [typeFilter, setTypeFilter] = useState<InstitutionRelationshipType | "">("");

  const [createOpen, setCreateOpen] = useState(false);
  const [createState, setCreateState] =
    useState<RelationshipFormState>(EMPTY_CREATE_STATE);
  const [createClientError, setCreateClientError] = useState<string | null>(null);

  const [editTarget, setEditTarget] = useState<InstitutionRelationshipRecord | null>(
    null
  );
  const [editState, setEditState] = useState<RelationshipFormState>(EMPTY_CREATE_STATE);
  const [editClientError, setEditClientError] = useState<string | null>(null);
  const [actionBanner, setActionBanner] = useState<string | null>(null);

  const cleanSearch = searchInput.trim();
  const hasFilters = Boolean(cleanSearch || statusFilter || typeFilter);

  const relationshipsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          "org",
          "relationships",
          page,
          pageSize,
          statusFilter,
          typeFilter,
          cleanSearch
        )
      : ["idle", "org", "relationships"],
    queryFn: () =>
      listOrganizationRelationships({
        page,
        page_size: pageSize,
        status: statusFilter,
        relationship_type: typeFilter,
        search: cleanSearch,
      }),
    enabled: Boolean(tenantId && canManageRelationships && mfaSatisfied),
  });

  const invalidateRelationships = async () => {
    if (!tenantId) {
      return;
    }
    await queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "org", "relationships"),
    });
  };

  const createMutation = useMutation({
    mutationFn: async () =>
      createOrganizationRelationship({
        related_institution_name: createState.relatedInstitutionName.trim(),
        relationship_type: createState.relationshipType,
        effective_from: createState.effectiveFrom || null,
        effective_to: createState.effectiveTo || null,
        ...(createState.relatedTenantId.trim()
          ? { related_tenant_id: createState.relatedTenantId.trim() }
          : {}),
        notes: createState.notes.trim(),
      }),
    onSuccess: async (created) => {
      setCreateOpen(false);
      setCreateState(EMPTY_CREATE_STATE);
      setCreateClientError(null);
      setActionBanner(
        `Registered institutional relationship with "${created.related_institution_name}".`
      );
      await invalidateRelationships();
    },
  });

  const editMutation = useMutation({
    mutationFn: async () => {
      if (!editTarget) {
        throw new Error("No target relationship selected.");
      }
      return updateOrganizationRelationship(editTarget.id, {
        related_institution_name: editState.relatedInstitutionName.trim(),
        relationship_type: editState.relationshipType,
        effective_from: editState.effectiveFrom || null,
        effective_to: editState.effectiveTo || null,
        status: editState.status,
        notes: editState.notes.trim(),
      });
    },
    onSuccess: async (updated) => {
      setEditTarget(null);
      setEditClientError(null);
      setActionBanner(
        `Updated "${updated.related_institution_name}" (${INSTITUTION_RELATIONSHIP_STATUS_LABELS[updated.status]}).`
      );
      await invalidateRelationships();
    },
  });

  const openEditModal = (rel: InstitutionRelationshipRecord) => {
    setEditTarget(rel);
    setEditClientError(null);
    editMutation.reset();
    setEditState({
      relatedInstitutionName: rel.related_institution_name,
      relationshipType: rel.relationship_type,
      effectiveFrom: rel.effective_from ?? "",
      effectiveTo: rel.effective_to ?? "",
      relatedTenantId: rel.related_tenant_id ?? "",
      status: rel.status,
      notes: rel.notes ?? "",
    });
  };

  const handleCreateSubmit = (event: FormEvent) => {
    event.preventDefault();
    setCreateClientError(null);
    if (!createState.relatedInstitutionName.trim()) {
      setCreateClientError("Related institution name is required.");
      return;
    }
    if (
      createState.effectiveFrom &&
      createState.effectiveTo &&
      createState.effectiveTo < createState.effectiveFrom
    ) {
      setCreateClientError("Effective end date cannot be earlier than start date.");
      return;
    }
    createMutation.mutate();
  };

  const handleEditSubmit = (event: FormEvent) => {
    event.preventDefault();
    setEditClientError(null);
    if (!editState.relatedInstitutionName.trim()) {
      setEditClientError("Related institution name is required.");
      return;
    }
    if (
      editState.effectiveFrom &&
      editState.effectiveTo &&
      editState.effectiveTo < editState.effectiveFrom
    ) {
      setEditClientError("Effective end date cannot be earlier than start date.");
      return;
    }
    editMutation.mutate();
  };

  if (!canManageRelationships) {
    return null;
  }

  const columns: DataTableColumn<InstitutionRelationshipRecord>[] = [
    {
      id: "institution",
      header: "Partner / Affiliated Institution",
      cell: (row) => (
        <div className="space-y-1">
          <Link
            href={`/organization/relationships/${row.id}`}
            className="inline-flex items-center gap-1 font-medium text-[var(--primary)] hover:underline"
          >
            <span>{row.related_institution_name}</span>
            <ArrowUpRight className="size-3.5" aria-hidden="true" />
          </Link>
          <p className="text-[12px] text-[var(--muted-foreground)]">
            {row.related_tenant_id
              ? "Partner Tenant Linked (Metadata Only)"
              : "External Unlinked Institution"}
          </p>
        </div>
      ),
    },
    {
      id: "type",
      header: "Relationship Type",
      cell: (row) => (
        <Badge variant="outline">
          {INSTITUTION_RELATIONSHIP_TYPE_LABELS[row.relationship_type] ??
            row.relationship_type}
        </Badge>
      ),
    },
    {
      id: "effective_window",
      header: "Effective Window",
      cell: (row) => (
        <span className="inline-flex items-center gap-1.5 tabular-nums text-[12px] text-[var(--muted-foreground)]">
          <Calendar className="size-3.5 shrink-0" aria-hidden="true" />
          <span>{formatEffectiveWindow(row)}</span>
        </span>
      ),
    },
    {
      id: "status",
      header: "Lifecycle Status",
      cell: (row) => (
        <Badge variant={relationshipStatusVariant(row.status)}>
          {INSTITUTION_RELATIONSHIP_STATUS_LABELS[row.status] ?? row.status}
        </Badge>
      ),
    },
    {
      id: "notes",
      header: "Governance Notes",
      cell: (row) => (
        <span className="line-clamp-2 max-w-[260px] text-[12px] text-[var(--muted-foreground)]">
          {row.notes || "—"}
        </span>
      ),
    },
    {
      id: "actions",
      header: "Actions",
      cell: (row) => (
        <div className="flex items-center gap-2">
          <Link
            href={`/organization/relationships/${row.id}`}
            className="inline-flex h-8 items-center rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-2.5 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
          >
            Inspect
          </Link>
          {row.status !== "ENDED" ? (
            <Button
              size="sm"
              variant="outline"
              aria-label={`Edit lifecycle for ${row.related_institution_name}`}
              onClick={() => openEditModal(row)}
            >
              <Pencil className="size-3.5" aria-hidden="true" />
              <span>Edit</span>
            </Button>
          ) : (
            <span className="text-[12px] text-[var(--muted-foreground)]">Locked</span>
          )}
        </div>
      ),
    },
  ];

  const rows = relationshipsQuery.data?.results ?? [];
  const totalCount = relationshipsQuery.data?.count ?? 0;

  return (
    <div className="space-y-4">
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
            Strict Tenant Isolation (ADR-007):
          </span>{" "}
          Institutional relationships record governance affiliations only. Affiliated
          colleges remain separate tenants with zero cross-tenant user access, RLS
          visibility, asset bookings, or analytics sharing.
        </p>
      </div>

      {actionBanner ? (
        <div
          role="status"
          className="flex items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-4 py-2.5 text-[13px] text-[var(--success)]"
        >
          <span>{actionBanner}</span>
          <Button size="sm" variant="ghost" onClick={() => setActionBanner(null)}>
            Dismiss
          </Button>
        </div>
      ) : null}

      <Card>
        <CardHeader className="flex-row flex-wrap items-center justify-between gap-3">
          <div>
            <CardTitle as="h2">Affiliated & Partner Institutions</CardTitle>
            <CardDescription>
              Metadata-only university affiliations, constituent institutes, and research
              consortia (`institution_relationships`).
            </CardDescription>
          </div>
          <div className="flex items-center gap-2">
            {embedded ? (
              <Link
                href="/organization/relationships"
                className="inline-flex h-9 items-center gap-1 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[13px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
              >
                <span>Open Full Console</span>
                <ArrowUpRight className="size-3.5" aria-hidden="true" />
              </Link>
            ) : null}
            <Button
              size="sm"
              onClick={() => {
                setCreateClientError(null);
                createMutation.reset();
                setCreateOpen(true);
              }}
            >
              <Plus className="size-4" aria-hidden="true" />
              <span>Add Relationship</span>
            </Button>
          </div>
        </CardHeader>

        <CardContent className="space-y-4">
          {!embedded ? (
            <div className="grid gap-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/30 p-3 md:grid-cols-4">
              <div className="space-y-1 md:col-span-2">
                <label
                  htmlFor="rel-search-input"
                  className="text-[12px] font-medium text-[var(--foreground)]"
                >
                  Search Institution Name
                </label>
                <div className="relative">
                  <Search
                    className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--muted-foreground)]"
                    aria-hidden="true"
                  />
                  <Input
                    id="rel-search-input"
                    type="search"
                    value={searchInput}
                    onChange={(e) => {
                      setSearchInput(e.target.value);
                      setPage(1);
                    }}
                    placeholder="Filter by affiliated college or university..."
                    className="pl-9"
                  />
                </div>
              </div>
              <div className="space-y-1">
                <label
                  htmlFor="rel-filter-status"
                  className="text-[12px] font-medium text-[var(--foreground)]"
                >
                  Status
                </label>
                <Select
                  id="rel-filter-status"
                  value={statusFilter}
                  onChange={(e) => {
                    setStatusFilter(e.target.value as InstitutionRelationshipStatus | "");
                    setPage(1);
                  }}
                >
                  <option value="">All Statuses</option>
                  {RELATIONSHIP_STATUSES.map((st) => (
                    <option key={st} value={st}>
                      {INSTITUTION_RELATIONSHIP_STATUS_LABELS[st]}
                    </option>
                  ))}
                </Select>
              </div>
              <div className="space-y-1">
                <label
                  htmlFor="rel-filter-type"
                  className="text-[12px] font-medium text-[var(--foreground)]"
                >
                  Relationship Type
                </label>
                <div className="flex items-center gap-2">
                  <Select
                    id="rel-filter-type"
                    value={typeFilter}
                    onChange={(e) => {
                      setTypeFilter(e.target.value as InstitutionRelationshipType | "");
                      setPage(1);
                    }}
                  >
                    <option value="">All Types</option>
                    {RELATIONSHIP_TYPES.map((tp) => (
                      <option key={tp} value={tp}>
                        {INSTITUTION_RELATIONSHIP_TYPE_LABELS[tp]}
                      </option>
                    ))}
                  </Select>
                  {hasFilters ? (
                    <Button
                      size="icon"
                      variant="outline"
                      aria-label="Clear relationship filters"
                      onClick={() => {
                        setSearchInput("");
                        setStatusFilter("");
                        setTypeFilter("");
                        setPage(1);
                      }}
                    >
                      <FilterX className="size-4" aria-hidden="true" />
                    </Button>
                  ) : null}
                </div>
              </div>
            </div>
          ) : null}

          <DataTable
            columns={columns}
            rows={rows}
            getRowKey={(r) => r.id}
            isLoading={relationshipsQuery.isLoading}
            error={
              relationshipsQuery.isError
                ? {
                    message:
                      relationshipsQuery.error instanceof LabOpsClientError
                        ? relationshipsQuery.error.message
                        : "Failed to load institution relationships.",
                    requestId:
                      relationshipsQuery.error instanceof LabOpsClientError
                        ? relationshipsQuery.error.requestId
                        : undefined,
                  }
                : null
            }
            onRetry={() => void relationshipsQuery.refetch()}
            emptyTitle={
              hasFilters
                ? "No relationships match your filters"
                : "No institutional relationships recorded"
            }
            emptyDescription={
              hasFilters
                ? "Adjust search or lifecycle filters to inspect existing institutional records."
                : "Register affiliating universities, affiliated colleges, or consortia for administrative governance."
            }
            pagination={{
              page,
              pageSize,
              totalCount,
              onPageChange: setPage,
              onPageSizeChange: (next) => {
                setPageSize(next);
                setPage(1);
              },
            }}
          />
        </CardContent>
      </Card>

      {/* Create Relationship Dialog */}
      <Dialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="Register Institutional Relationship"
        description="Creates an ADR-007 metadata-only governance entry with zero cross-tenant access."
      >
        <form onSubmit={handleCreateSubmit} className="space-y-3">
          {createClientError || createMutation.isError ? (
            <ErrorState
              message={
                createClientError ??
                (createMutation.error instanceof LabOpsClientError
                  ? createMutation.error.message
                  : "Failed to register relationship.")
              }
              requestId={
                !createClientError && createMutation.error instanceof LabOpsClientError
                  ? createMutation.error.requestId
                  : undefined
              }
            />
          ) : null}

          <div className="space-y-1">
            <label
              htmlFor="rel-create-name"
              className="text-[13px] font-medium text-[var(--foreground)]"
            >
              Related Institution Name *
            </label>
            <Input
              id="rel-create-name"
              value={createState.relatedInstitutionName}
              onChange={(e) =>
                setCreateState((prev) => ({
                  ...prev,
                  relatedInstitutionName: e.target.value,
                }))
              }
              placeholder="e.g., Government Engineering College"
              required
              maxLength={255}
            />
          </div>

          <div className="space-y-1">
            <label
              htmlFor="rel-create-type"
              className="text-[13px] font-medium text-[var(--foreground)]"
            >
              Relationship Type *
            </label>
            <Select
              id="rel-create-type"
              value={createState.relationshipType}
              onChange={(e) =>
                setCreateState((prev) => ({
                  ...prev,
                  relationshipType: e.target.value as InstitutionRelationshipType,
                }))
              }
            >
              {RELATIONSHIP_TYPES.map((tp) => (
                <option key={tp} value={tp}>
                  {INSTITUTION_RELATIONSHIP_TYPE_LABELS[tp]}
                </option>
              ))}
            </Select>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label
                htmlFor="rel-create-from"
                className="text-[13px] font-medium text-[var(--foreground)]"
              >
                Effective From
              </label>
              <Input
                id="rel-create-from"
                type="date"
                value={createState.effectiveFrom}
                onChange={(e) =>
                  setCreateState((prev) => ({ ...prev, effectiveFrom: e.target.value }))
                }
              />
            </div>
            <div className="space-y-1">
              <label
                htmlFor="rel-create-to"
                className="text-[13px] font-medium text-[var(--foreground)]"
              >
                Effective To
              </label>
              <Input
                id="rel-create-to"
                type="date"
                value={createState.effectiveTo}
                onChange={(e) =>
                  setCreateState((prev) => ({ ...prev, effectiveTo: e.target.value }))
                }
              />
            </div>
          </div>

          <div className="space-y-1">
            <label
              htmlFor="rel-create-tenant-id"
              className="text-[13px] font-medium text-[var(--foreground)]"
            >
              Partner LabOps Tenant UUID (Optional)
            </label>
            <Input
              id="rel-create-tenant-id"
              variant="monospace"
              value={createState.relatedTenantId}
              onChange={(e) =>
                setCreateState((prev) => ({ ...prev, relatedTenantId: e.target.value }))
              }
              placeholder="Leave blank for external non-LabOps institution"
            />
            <p className="text-[11px] text-[var(--muted-foreground)]">
              Only permitted if your account holds an active eligible membership on that
              tenant. Linking creates zero shared data access.
            </p>
          </div>

          <div className="space-y-1">
            <label
              htmlFor="rel-create-notes"
              className="text-[13px] font-medium text-[var(--foreground)]"
            >
              Governance Notes
            </label>
            <textarea
              id="rel-create-notes"
              rows={3}
              value={createState.notes}
              onChange={(e) =>
                setCreateState((prev) => ({ ...prev, notes: e.target.value }))
              }
              placeholder="Affiliation charter reference or consortium scope..."
              className="w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[14px] text-[var(--foreground)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
            />
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setCreateOpen(false)}
              disabled={createMutation.isPending}
            >
              Cancel
            </Button>
            <Button type="submit" isLoading={createMutation.isPending}>
              Create Relationship
            </Button>
          </div>
        </form>
      </Dialog>

      {/* Edit Lifecycle & Metadata Dialog */}
      <Dialog
        open={Boolean(editTarget)}
        onClose={() => setEditTarget(null)}
        title="Edit Institutional Relationship"
        description={
          editTarget
            ? `Manage metadata, effective window, and lifecycle state for ${editTarget.related_institution_name}.`
            : undefined
        }
      >
        <form onSubmit={handleEditSubmit} className="space-y-3">
          {editClientError || editMutation.isError ? (
            <ErrorState
              message={
                editClientError ??
                (editMutation.error instanceof LabOpsClientError
                  ? editMutation.error.message
                  : "Failed to update relationship.")
              }
              requestId={
                !editClientError && editMutation.error instanceof LabOpsClientError
                  ? editMutation.error.requestId
                  : undefined
              }
            />
          ) : null}

          <div className="space-y-1">
            <label
              htmlFor="rel-edit-name"
              className="text-[13px] font-medium text-[var(--foreground)]"
            >
              Related Institution Name *
            </label>
            <Input
              id="rel-edit-name"
              value={editState.relatedInstitutionName}
              onChange={(e) =>
                setEditState((prev) => ({
                  ...prev,
                  relatedInstitutionName: e.target.value,
                }))
              }
              required
              maxLength={255}
            />
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label
                htmlFor="rel-edit-type"
                className="text-[13px] font-medium text-[var(--foreground)]"
              >
                Relationship Type *
              </label>
              <Select
                id="rel-edit-type"
                value={editState.relationshipType}
                onChange={(e) =>
                  setEditState((prev) => ({
                    ...prev,
                    relationshipType: e.target.value as InstitutionRelationshipType,
                  }))
                }
              >
                {RELATIONSHIP_TYPES.map((tp) => (
                  <option key={tp} value={tp}>
                    {INSTITUTION_RELATIONSHIP_TYPE_LABELS[tp]}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1">
              <label
                htmlFor="rel-edit-status"
                className="text-[13px] font-medium text-[var(--foreground)]"
              >
                Lifecycle Status *
              </label>
              <Select
                id="rel-edit-status"
                value={editState.status}
                onChange={(e) =>
                  setEditState((prev) => ({
                    ...prev,
                    status: e.target.value as InstitutionRelationshipStatus,
                  }))
                }
              >
                {RELATIONSHIP_STATUSES.map((st) => (
                  <option key={st} value={st}>
                    {INSTITUTION_RELATIONSHIP_STATUS_LABELS[st]}
                  </option>
                ))}
              </Select>
            </div>
          </div>

          {editState.status === "ENDED" ? (
            <div
              role="note"
              className="rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-3 py-2 text-[12px] text-[var(--warning)]"
            >
              Setting status to Ended is permanent and locks this relationship from
              further modifications.
            </div>
          ) : null}

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label
                htmlFor="rel-edit-from"
                className="text-[13px] font-medium text-[var(--foreground)]"
              >
                Effective From
              </label>
              <Input
                id="rel-edit-from"
                type="date"
                value={editState.effectiveFrom}
                onChange={(e) =>
                  setEditState((prev) => ({ ...prev, effectiveFrom: e.target.value }))
                }
              />
            </div>
            <div className="space-y-1">
              <label
                htmlFor="rel-edit-to"
                className="text-[13px] font-medium text-[var(--foreground)]"
              >
                Effective To
              </label>
              <Input
                id="rel-edit-to"
                type="date"
                value={editState.effectiveTo}
                onChange={(e) =>
                  setEditState((prev) => ({ ...prev, effectiveTo: e.target.value }))
                }
              />
            </div>
          </div>

          <div className="space-y-1">
            <label
              htmlFor="rel-edit-notes"
              className="text-[13px] font-medium text-[var(--foreground)]"
            >
              Governance Notes
            </label>
            <textarea
              id="rel-edit-notes"
              rows={3}
              value={editState.notes}
              onChange={(e) =>
                setEditState((prev) => ({ ...prev, notes: e.target.value }))
              }
              className="w-full rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[14px] text-[var(--foreground)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
            />
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setEditTarget(null)}
              disabled={editMutation.isPending}
            >
              Cancel
            </Button>
            <Button type="submit" isLoading={editMutation.isPending}>
              Save Relationship Changes
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
