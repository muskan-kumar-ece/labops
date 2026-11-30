"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, Plus, Save } from "lucide-react";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ServerPagination } from "@/components/shared/DataTable";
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
import { PaginatedResponse, TenantProfileRecord } from "@/lib/auth/types";

interface RelationshipRecord {
  id: string;
  related_institution_name: string;
  relationship_type: string;
  effective_from: string | null;
  effective_to: string | null;
  status: string;
  notes: string;
}

export default function OrganizationProfilePage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const mfaSatisfied = !auth?.requires_mfa || auth?.mfa_verified;
  const canManage = can("organization.profile.manage");
  const queryClient = useQueryClient();

  const [relPage, setRelPage] = useState(1);
  const [relPageSize, setRelPageSize] = useState(25);

  const profileQuery = useQuery({
    queryKey: tenantId ? tenantQueryKey(tenantId, "profile") : ["idle", "profile"],
    queryFn: () => apiFetch<TenantProfileRecord>("/organization/profile/"),
    enabled: Boolean(tenantId && mfaSatisfied),
  });

  const relQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "relationships", relPage, relPageSize)
      : ["idle", "relationships"],
    queryFn: () =>
      apiFetch<PaginatedResponse<RelationshipRecord>>(
        `/organization/relationships/?page=${relPage}&page_size=${relPageSize}`
      ),
    enabled: Boolean(tenantId && canManage && mfaSatisfied),
  });

  const [draft, setDraft] = useState<
    Partial<{
      name: string;
      legal_name: string;
      registration_identifier: string;
      gstin: string;
      billing_email: string;
      address: string;
      state_code: string;
      timezone: string;
    }>
  >({});
  const formState = {
    name: draft.name ?? profileQuery.data?.name ?? "",
    legal_name: draft.legal_name ?? profileQuery.data?.legal_name ?? "",
    registration_identifier:
      draft.registration_identifier ?? profileQuery.data?.registration_identifier ?? "",
    gstin: draft.gstin ?? profileQuery.data?.gstin ?? "",
    billing_email: draft.billing_email ?? profileQuery.data?.billing_email ?? "",
    address: draft.address ?? profileQuery.data?.address ?? "",
    state_code: draft.state_code ?? profileQuery.data?.state_code ?? "",
    timezone: draft.timezone ?? profileQuery.data?.timezone ?? "Asia/Kolkata",
  };
  const setFormState = (updater: (prev: typeof formState) => typeof formState): void => {
    setDraft(updater(formState));
  };

  const [savedNotice, setSavedNotice] = useState(false);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const [relOpen, setRelOpen] = useState(false);
  const [relName, setRelName] = useState("");
  const [relType, setRelType] = useState("AFFILIATED_COLLEGE");
  const [relNotes, setRelNotes] = useState("");
  const [relModalError, setRelModalError] = useState<{
    message: string;
    requestId?: string;
  } | null>(null);

  const updateMutation = useMutation({
    mutationFn: () =>
      apiFetch<TenantProfileRecord>("/organization/profile/", {
        method: "PATCH",
        body: {
          ...formState,
          gstin: formState.gstin.trim() || null,
        },
      }),
    onSuccess: () => {
      setError(null);
      setDraft({});
      setSavedNotice(true);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "profile"),
      });
    },
    onError: (err) => {
      setSavedNotice(false);
      setError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to save profile changes." }
      );
    },
  });

  const addRelMutation = useMutation({
    mutationFn: () =>
      apiFetch<RelationshipRecord>("/organization/relationships/", {
        method: "POST",
        body: {
          related_institution_name: relName.trim(),
          relationship_type: relType,
          notes: relNotes.trim(),
        },
      }),
    onSuccess: () => {
      setRelModalError(null);
      setRelOpen(false);
      setRelPage(1);
      setRelName("");
      setRelNotes("");
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "relationships"),
      });
    },
    onError: (err) => {
      setRelModalError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to add relationship." }
      );
    },
  });

  function handleSave(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setSavedNotice(false);
    updateMutation.mutate();
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em]">
            Institution Profile & Affiliations
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Legal identity, billing contact, and university/consortium affiliations.
          </p>
        </div>
        {profileQuery.data ? (
          <Badge variant="outline" className="font-mono">
            {profileQuery.data.slug}
          </Badge>
        ) : null}
      </div>

      {error ? (
        <ErrorState
          title="Organization error"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      {savedNotice ? (
        <div className="rounded-[var(--radius-md)] border border-[var(--success)]/40 bg-[var(--success-subtle)] px-4 py-2.5 text-[13px] font-medium">
          Institutional profile updated cleanly.
        </div>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Building2 className="size-4 text-[var(--primary)]" aria-hidden="true" />
            <span>Institutional Details</span>
          </CardTitle>
          <CardDescription>
            Tenant slug, institution type, and status are governed exclusively via
            Platform Control Plane.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {profileQuery.isLoading ? (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
            </div>
          ) : profileQuery.error ? (
            <ErrorState
              title="Unable to load institutional profile"
              message={
                profileQuery.error instanceof LabOpsClientError
                  ? profileQuery.error.message
                  : "Could not load organization profile."
              }
              requestId={
                profileQuery.error instanceof LabOpsClientError
                  ? profileQuery.error.requestId
                  : undefined
              }
              onRetry={() => void profileQuery.refetch()}
            />
          ) : (
            <form onSubmit={handleSave} className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <div className="space-y-1.5">
                <label htmlFor="org-name" className="block text-[13px] font-medium">
                  Display Name
                </label>
                <Input
                  id="org-name"
                  required
                  disabled={!canManage}
                  value={formState.name}
                  onChange={(e) => setFormState((s) => ({ ...s, name: e.target.value }))}
                />
              </div>
              <div className="space-y-1.5">
                <label htmlFor="org-legal" className="block text-[13px] font-medium">
                  Legal Entity Name
                </label>
                <Input
                  id="org-legal"
                  required
                  disabled={!canManage}
                  value={formState.legal_name}
                  onChange={(e) =>
                    setFormState((s) => ({ ...s, legal_name: e.target.value }))
                  }
                />
              </div>
              <div className="space-y-1.5">
                <label htmlFor="org-billing" className="block text-[13px] font-medium">
                  Billing Email
                </label>
                <Input
                  id="org-billing"
                  type="email"
                  required
                  disabled={!canManage}
                  value={formState.billing_email}
                  onChange={(e) =>
                    setFormState((s) => ({ ...s, billing_email: e.target.value }))
                  }
                />
              </div>
              <div className="space-y-1.5">
                <label htmlFor="org-reg" className="block text-[13px] font-medium">
                  AICTE / UGC / Registration ID
                </label>
                <Input
                  id="org-reg"
                  disabled={!canManage}
                  value={formState.registration_identifier}
                  onChange={(e) =>
                    setFormState((s) => ({
                      ...s,
                      registration_identifier: e.target.value,
                    }))
                  }
                />
              </div>
              <div className="space-y-1.5">
                <label htmlFor="org-gstin" className="block text-[13px] font-medium">
                  GSTIN
                </label>
                <Input
                  id="org-gstin"
                  maxLength={15}
                  disabled={!canManage}
                  value={formState.gstin}
                  onChange={(e) => setFormState((s) => ({ ...s, gstin: e.target.value }))}
                />
              </div>
              <div className="space-y-1.5">
                <label htmlFor="org-tz" className="block text-[13px] font-medium">
                  Timezone
                </label>
                <Input
                  id="org-tz"
                  disabled={!canManage}
                  value={formState.timezone}
                  onChange={(e) =>
                    setFormState((s) => ({ ...s, timezone: e.target.value }))
                  }
                />
              </div>
              <div className="space-y-1.5 md:col-span-2">
                <label htmlFor="org-addr" className="block text-[13px] font-medium">
                  Registered Address
                </label>
                <Input
                  id="org-addr"
                  disabled={!canManage}
                  value={formState.address}
                  onChange={(e) =>
                    setFormState((s) => ({ ...s, address: e.target.value }))
                  }
                />
              </div>
              <PermissionGate permission="organization.profile.manage">
                <div className="md:col-span-2">
                  <Button type="submit" isLoading={updateMutation.isPending}>
                    <Save className="size-4" aria-hidden="true" />
                    <span>Save Institutional Profile</span>
                  </Button>
                </div>
              </PermissionGate>
            </form>
          )}
        </CardContent>
      </Card>

      <PermissionGate permission="organization.profile.manage">
        <Card>
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3">
            <div>
              <CardTitle>Institutional Affiliations (Metadata Only)</CardTitle>
              <CardDescription>
                Affiliated colleges and universities operate as strictly separate isolated
                tenants.
              </CardDescription>
            </div>
            <Button
              type="button"
              size="sm"
              onClick={() => {
                setRelModalError(null);
                setRelOpen(true);
              }}
            >
              <Plus className="size-4" aria-hidden="true" />
              <span>Add Relationship</span>
            </Button>
          </CardHeader>
          <CardContent>
            {relQuery.isLoading ? (
              <Skeleton className="h-24 w-full" />
            ) : relQuery.error ? (
              <ErrorState
                message={
                  relQuery.error instanceof LabOpsClientError
                    ? relQuery.error.message
                    : "Unable to load institutional relationships."
                }
                requestId={
                  relQuery.error instanceof LabOpsClientError
                    ? relQuery.error.requestId
                    : undefined
                }
                onRetry={() => void relQuery.refetch()}
              />
            ) : (relQuery.data?.results.length ?? 0) === 0 ? (
              <div className="space-y-3">
                <EmptyState
                  title="No affiliated institutions linked"
                  description="Record affiliating universities, constituent institutes, or research consortium partnerships here."
                />
                {relQuery.data?.count !== undefined &&
                (relPage > 1 || relQuery.data.count > 0) ? (
                  <ServerPagination
                    page={relPage}
                    pageSize={relPageSize}
                    totalCount={relQuery.data.count}
                    onPageChange={setRelPage}
                    onPageSizeChange={(nextSize) => {
                      setRelPageSize(nextSize);
                      setRelPage(1);
                    }}
                  />
                ) : null}
              </div>
            ) : (
              <div className="space-y-3">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Related Institution</TableHead>
                      <TableHead>Type</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Notes</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(relQuery.data?.results ?? []).map((rel) => (
                      <TableRow key={rel.id}>
                        <TableCell className="font-medium">
                          {rel.related_institution_name}
                        </TableCell>
                        <TableCell className="font-mono text-[12px]">
                          {rel.relationship_type}
                        </TableCell>
                        <TableCell>
                          <Badge variant="success">{rel.status}</Badge>
                        </TableCell>
                        <TableCell className="text-[var(--muted-foreground)]">
                          {rel.notes || "—"}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                {relQuery.data?.count !== undefined ? (
                  <ServerPagination
                    page={relPage}
                    pageSize={relPageSize}
                    totalCount={relQuery.data.count}
                    onPageChange={setRelPage}
                    onPageSizeChange={(nextSize) => {
                      setRelPageSize(nextSize);
                      setRelPage(1);
                    }}
                  />
                ) : null}
              </div>
            )}
          </CardContent>
        </Card>
      </PermissionGate>

      <Dialog
        open={relOpen}
        onClose={() => {
          setRelModalError(null);
          setRelOpen(false);
        }}
        title="Add Institutional Relationship"
        description="Creates metadata-only affiliation tracking without cross-tenant data access."
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setRelModalError(null);
            addRelMutation.mutate();
          }}
          className="space-y-4"
        >
          {relModalError ? (
            <ErrorState
              message={relModalError.message}
              requestId={relModalError.requestId}
            />
          ) : null}
          <div className="space-y-1.5">
            <label htmlFor="rel-name" className="block text-[13px] font-medium">
              Institution Name
            </label>
            <Input
              id="rel-name"
              required
              value={relName}
              onChange={(e) => setRelName(e.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="rel-type" className="block text-[13px] font-medium">
              Relationship Type
            </label>
            <Select
              id="rel-type"
              value={relType}
              onChange={(e) => setRelType(e.target.value)}
            >
              <option value="AFFILIATED_COLLEGE">Affiliated College</option>
              <option value="AFFILIATING_UNIVERSITY">Affiliating University</option>
              <option value="CONSTITUENT_INSTITUTE">Constituent Institute</option>
              <option value="RESEARCH_CONSORTIUM">Research Consortium</option>
            </Select>
          </div>
          <div className="space-y-1.5">
            <label htmlFor="rel-notes" className="block text-[13px] font-medium">
              Notes (Optional)
            </label>
            <Input
              id="rel-notes"
              value={relNotes}
              onChange={(e) => setRelNotes(e.target.value)}
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setRelOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" isLoading={addRelMutation.isPending}>
              Save Relationship
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
