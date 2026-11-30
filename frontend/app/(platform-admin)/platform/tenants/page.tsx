"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, KeyRound, Plus, Settings2 } from "lucide-react";
import Link from "next/link";
import { FormEvent, useState } from "react";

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
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { PaginatedResponse, PlatformTenantRecord, TenantStatus } from "@/lib/auth/types";

interface TenantDetailPayload {
  tenant: PlatformTenantRecord;
  metrics: { campus_count: number; member_count: number };
  members: Array<{
    membership_id: string;
    user_id: string;
    email: string;
    full_name: string;
    mfa_enabled: boolean;
    status: string;
  }>;
}

export default function PlatformTenantsPage() {
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [statusFilter, setStatusFilter] = useState("");
  const [search, setSearch] = useState("");
  const [modalError, setModalError] = useState<string | null>(null);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );
  const [notice, setNotice] = useState<string | null>(null);

  const tenantsQuery = useQuery({
    queryKey: ["platform", "tenants", statusFilter, search, page, pageSize],
    queryFn: () => {
      const qs = new URLSearchParams({
        page: String(page),
        page_size: String(pageSize),
      });
      if (statusFilter) {
        qs.set("status", statusFilter);
      }
      if (search.trim()) {
        qs.set("search", search.trim());
      }
      return apiFetch<PaginatedResponse<PlatformTenantRecord>>(
        `/platform/tenants/?${qs.toString()}`
      );
    },
  });

  // Onboard modal state
  const [onboardOpen, setOnboardOpen] = useState(false);
  const [form, setForm] = useState({
    name: "",
    slug: "",
    institution_type: "ENGINEERING_COLLEGE",
    legal_name: "",
    billing_email: "",
    owner_full_name: "",
    owner_email: "",
    status: "PILOT",
    reason: "",
  });

  // Governance modal state
  const [selectedTenantId, setSelectedTenantId] = useState<string | null>(null);
  const [nextStatus, setNextStatus] = useState<TenantStatus>("ACTIVE");
  const [statusReason, setStatusReason] = useState("");
  const [mfaResetReason, setMfaResetReason] = useState("");

  const detailQuery = useQuery({
    queryKey: ["platform", "tenant-detail", selectedTenantId ?? "none"],
    queryFn: () =>
      apiFetch<TenantDetailPayload>(`/platform/tenants/${selectedTenantId}/`),
    enabled: Boolean(selectedTenantId),
  });

  const onboardMutation = useMutation({
    mutationFn: () =>
      apiFetch<{
        tenant: PlatformTenantRecord;
        owner_invitation: { email: string; accept_path?: string };
      }>("/platform/tenants/", {
        method: "POST",
        body: form,
      }),
    onSuccess: (created) => {
      setOnboardOpen(false);
      setModalError(null);
      setNotice(
        created.owner_invitation.accept_path
          ? `Provisioned ${created.tenant.name} (${created.tenant.slug}). Owner invite path: ${created.owner_invitation.accept_path}`
          : `Provisioned ${created.tenant.name} (${created.tenant.slug}). Invitation email queued for ${created.owner_invitation.email}.`
      );
      setError(null);
      setForm({
        name: "",
        slug: "",
        institution_type: "ENGINEERING_COLLEGE",
        legal_name: "",
        billing_email: "",
        owner_full_name: "",
        owner_email: "",
        status: "PILOT",
        reason: "",
      });
      void queryClient.invalidateQueries({ queryKey: ["platform", "tenants"] });
    },
    onError: (err) => {
      setModalError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to onboard institutional tenant."
      );
      setError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to onboard institutional tenant." }
      );
    },
  });

  const updateStatusMutation = useMutation({
    mutationFn: () => {
      if (!selectedTenantId) {
        throw new Error("No tenant selected.");
      }
      return apiFetch<PlatformTenantRecord>(`/platform/tenants/${selectedTenantId}/`, {
        method: "PATCH",
        body: { status: nextStatus, reason: statusReason.trim() },
      });
    },
    onSuccess: (updated) => {
      setStatusReason("");
      setModalError(null);
      setNotice(`Tenant ${updated.name} transitioned to ${updated.status}.`);
      setError(null);
      void queryClient.invalidateQueries({ queryKey: ["platform", "tenants"] });
      void queryClient.invalidateQueries({
        queryKey: ["platform", "tenant-detail", selectedTenantId],
      });
    },
    onError: (err) => {
      setModalError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to update tenant lifecycle status."
      );
      setError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to update tenant lifecycle status." }
      );
    },
  });

  const resetMfaMutation = useMutation({
    mutationFn: (userId: string) =>
      apiFetch(`/platform/users/${userId}/reset-mfa/`, {
        method: "POST",
        body: {
          reason: mfaResetReason.trim() || "Verified owner emergency MFA reset",
          target_tenant_id: selectedTenantId,
        },
      }),
    onSuccess: () => {
      setMfaResetReason("");
      setModalError(null);
      setNotice("Platform MFA reset completed and user sessions revoked.");
      void queryClient.invalidateQueries({
        queryKey: ["platform", "tenant-detail", selectedTenantId],
      });
    },
    onError: (err) => {
      setModalError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to reset MFA."
      );
      setError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to reset MFA." }
      );
    },
  });

  function handleOnboard(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    onboardMutation.mutate();
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em]">
            Institutional Tenants Control Plane
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Provision institutions, govern tenant lifecycle state, and execute audited MFA
            resets.
          </p>
        </div>
        <Button
          type="button"
          onClick={() => {
            setModalError(null);
            setError(null);
            setOnboardOpen(true);
          }}
        >
          <Plus className="size-4" aria-hidden="true" />
          <span>Onboard Institution</span>
        </Button>
      </div>

      {notice ? (
        <div className="rounded-[var(--radius-md)] border border-[var(--success)]/40 bg-[var(--success-subtle)] px-4 py-3 text-[13px]">
          {notice}
        </div>
      ) : null}

      {error ? (
        <ErrorState
          title="Platform control-plane error"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div className="flex flex-wrap gap-3">
        <Input
          aria-label="Search institution tenants"
          placeholder="Search name, slug, or legal entity..."
          value={search}
          onChange={(e) => {
            setPage(1);
            setSearch(e.target.value);
          }}
          className="w-full sm:w-72"
        />
        <Select
          aria-label="Filter by tenant status"
          value={statusFilter}
          onChange={(e) => {
            setPage(1);
            setStatusFilter(e.target.value);
          }}
          className="w-full sm:w-52"
        >
          <option value="">All Statuses</option>
          <option value="PENDING_ACTIVATION">PENDING_ACTIVATION</option>
          <option value="PILOT">PILOT</option>
          <option value="ACTIVE">ACTIVE</option>
          <option value="GRACE_PERIOD">GRACE_PERIOD</option>
          <option value="EXPIRED_RESTRICTED">EXPIRED_RESTRICTED</option>
          <option value="SUSPENDED">SUSPENDED</option>
          <option value="TERMINATED">TERMINATED</option>
        </Select>
      </div>

      {tenantsQuery.isLoading ? (
        <Skeleton className="h-56 w-full" />
      ) : tenantsQuery.error ? (
        <ErrorState
          title="Unable to load institutional tenants"
          message={
            tenantsQuery.error instanceof LabOpsClientError
              ? tenantsQuery.error.message
              : "Could not retrieve tenant roster."
          }
          requestId={
            tenantsQuery.error instanceof LabOpsClientError
              ? tenantsQuery.error.requestId
              : undefined
          }
          onRetry={() => void tenantsQuery.refetch()}
        />
      ) : (tenantsQuery.data?.results.length ?? 0) === 0 ? (
        <div className="space-y-3">
          <EmptyState
            title="No institutional tenants match filter"
            description="Onboard a new college or university tenant cleanly from here."
            icon={<Building2 className="size-5" aria-hidden="true" />}
          />
          {page > 1 && tenantsQuery.data?.count !== undefined ? (
            <ServerPagination
              page={page}
              pageSize={pageSize}
              totalCount={tenantsQuery.data.count}
              onPageChange={setPage}
              onPageSizeChange={(nextSize) => {
                setPageSize(nextSize);
                setPage(1);
              }}
            />
          ) : null}
        </div>
      ) : (
        <>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Institution</TableHead>
                <TableHead>Type</TableHead>
                <TableHead>Billing Email</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Governance</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(tenantsQuery.data?.results ?? []).map((t) => (
                <TableRow key={t.id}>
                  <TableCell>
                    <p className="font-medium">{t.name}</p>
                    <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
                      {t.slug}
                    </p>
                  </TableCell>
                  <TableCell className="font-mono text-[11px]">
                    {t.institution_type}
                  </TableCell>
                  <TableCell className="text-[var(--muted-foreground)]">
                    {t.billing_email}
                  </TableCell>
                  <TableCell>
                    <Badge
                      variant={
                        t.status === "ACTIVE"
                          ? "success"
                          : t.status === "SUSPENDED" || t.status === "TERMINATED"
                            ? "destructive"
                            : "warning"
                      }
                    >
                      {t.status}
                    </Badge>
                  </TableCell>
                  <TableCell className="text-right">
                    <div className="flex justify-end gap-2">
                      <Link
                        href={`/platform/tenants/${t.id}`}
                        className="inline-flex h-9 items-center rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[13px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
                      >
                        Commercial &amp; Billing
                      </Link>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => {
                          setSelectedTenantId(t.id);
                          setNextStatus(t.status);
                          setStatusReason("");
                          setModalError(null);
                          setError(null);
                        }}
                      >
                        <Settings2 className="size-3.5" aria-hidden="true" />
                        <span>Manage</span>
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          {tenantsQuery.data?.count !== undefined ? (
            <ServerPagination
              page={page}
              pageSize={pageSize}
              totalCount={tenantsQuery.data.count}
              onPageChange={setPage}
              onPageSizeChange={(nextSize) => {
                setPageSize(nextSize);
                setPage(1);
              }}
            />
          ) : null}
        </>
      )}

      {/* Onboard Dialog */}
      <Dialog
        open={onboardOpen}
        onClose={() => setOnboardOpen(false)}
        title="Onboard Institutional Tenant"
        description="Provisions Main Campus, 15 predefined + 1 portal roles, and an Institution Owner invite."
        className="max-w-2xl"
      >
        <form onSubmit={handleOnboard} className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <label htmlFor="t-name" className="block text-[13px] font-medium">
                Institution Name
              </label>
              <Input
                id="t-name"
                required
                value={form.name}
                onChange={(e) => setForm((s) => ({ ...s, name: e.target.value }))}
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="t-slug" className="block text-[13px] font-medium">
                Unique Slug
              </label>
              <Input
                id="t-slug"
                required
                placeholder="iit-alpha"
                value={form.slug}
                onChange={(e) =>
                  setForm((s) => ({ ...s, slug: e.target.value.toLowerCase() }))
                }
                className="font-mono lowercase"
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="t-type" className="block text-[13px] font-medium">
                Institution Type
              </label>
              <Select
                id="t-type"
                value={form.institution_type}
                onChange={(e) =>
                  setForm((s) => ({ ...s, institution_type: e.target.value }))
                }
              >
                <option value="ENGINEERING_COLLEGE">Engineering College</option>
                <option value="POLYTECHNIC">Polytechnic</option>
                <option value="SCIENCE_COLLEGE">Science College</option>
                <option value="PRIVATE_UNIVERSITY">Private University</option>
                <option value="DEEMED_UNIVERSITY">Deemed University</option>
                <option value="MULTI_CAMPUS_UNIVERSITY">Multi-Campus University</option>
                <option value="RESEARCH_INSTITUTE">Research Institute</option>
                <option value="OTHER">Other</option>
              </Select>
            </div>
            <div className="space-y-1.5">
              <label htmlFor="t-status" className="block text-[13px] font-medium">
                Initial Status
              </label>
              <Select
                id="t-status"
                value={form.status}
                onChange={(e) => setForm((s) => ({ ...s, status: e.target.value }))}
              >
                <option value="PILOT">PILOT</option>
                <option value="PENDING_ACTIVATION">PENDING_ACTIVATION</option>
                <option value="ACTIVE">ACTIVE</option>
              </Select>
            </div>
            <div className="space-y-1.5">
              <label htmlFor="t-legal" className="block text-[13px] font-medium">
                Legal Entity Name
              </label>
              <Input
                id="t-legal"
                required
                value={form.legal_name}
                onChange={(e) => setForm((s) => ({ ...s, legal_name: e.target.value }))}
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="t-bill" className="block text-[13px] font-medium">
                Billing Email
              </label>
              <Input
                id="t-bill"
                type="email"
                required
                value={form.billing_email}
                onChange={(e) =>
                  setForm((s) => ({ ...s, billing_email: e.target.value }))
                }
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="t-owner-name" className="block text-[13px] font-medium">
                Initial Owner Name
              </label>
              <Input
                id="t-owner-name"
                required
                value={form.owner_full_name}
                onChange={(e) =>
                  setForm((s) => ({ ...s, owner_full_name: e.target.value }))
                }
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="t-owner-email" className="block text-[13px] font-medium">
                Initial Owner Email
              </label>
              <Input
                id="t-owner-email"
                type="email"
                required
                value={form.owner_email}
                onChange={(e) => setForm((s) => ({ ...s, owner_email: e.target.value }))}
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <label htmlFor="t-reason" className="block text-[13px] font-medium">
              Mandatory Audit Reason
            </label>
            <Input
              id="t-reason"
              required
              minLength={3}
              placeholder="Signed MOU / Pilot approval reference"
              value={form.reason}
              onChange={(e) => setForm((s) => ({ ...s, reason: e.target.value }))}
            />
          </div>

          {modalError ? (
            <p role="alert" className="text-[12px] text-[var(--destructive)]">
              {modalError}
            </p>
          ) : null}

          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setOnboardOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" isLoading={onboardMutation.isPending}>
              Provision Tenant
            </Button>
          </div>
        </form>
      </Dialog>

      {/* Tenant Governance Dialog */}
      <Dialog
        open={Boolean(selectedTenantId)}
        onClose={() => {
          setSelectedTenantId(null);
          setModalError(null);
        }}
        title={detailQuery.data?.tenant.name ?? "Manage Tenant"}
        className="max-w-2xl"
      >
        {modalError ? (
          <p role="alert" className="mb-3 text-[12px] text-[var(--destructive)]">
            {modalError}
          </p>
        ) : null}
        {detailQuery.isLoading ? (
          <Skeleton className="h-40 w-full" />
        ) : detailQuery.data ? (
          <div className="space-y-6">
            <div className="grid grid-cols-2 gap-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/40 p-3 text-[13px]">
              <div>
                <p className="text-[11px] text-[var(--muted-foreground)]">Campuses</p>
                <p className="tabular-nums text-[18px] font-semibold">
                  {detailQuery.data.metrics.campus_count}
                </p>
              </div>
              <div>
                <p className="text-[11px] text-[var(--muted-foreground)]">
                  Provisioned Members
                </p>
                <p className="tabular-nums text-[18px] font-semibold">
                  {detailQuery.data.metrics.member_count}
                </p>
              </div>
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                updateStatusMutation.mutate();
              }}
              className="space-y-3 rounded-[var(--radius-md)] border border-[var(--border)] p-4"
            >
              <p className="text-[13px] font-semibold">
                Lifecycle Transition (Revokes Sessions on Suspend/Terminate)
              </p>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <Select
                  aria-label="Target tenant status"
                  value={nextStatus}
                  onChange={(e) => setNextStatus(e.target.value as TenantStatus)}
                >
                  <option value="PENDING_ACTIVATION">PENDING_ACTIVATION</option>
                  <option value="PILOT">PILOT</option>
                  <option value="ACTIVE">ACTIVE</option>
                  <option value="GRACE_PERIOD">GRACE_PERIOD</option>
                  <option value="EXPIRED_RESTRICTED">EXPIRED_RESTRICTED</option>
                  <option value="SUSPENDED">SUSPENDED</option>
                  <option value="TERMINATED">TERMINATED</option>
                </Select>
                <Input
                  required
                  minLength={3}
                  placeholder="Mandatory audit reason"
                  value={statusReason}
                  onChange={(e) => setStatusReason(e.target.value)}
                />
              </div>
              <Button type="submit" size="sm" isLoading={updateStatusMutation.isPending}>
                Apply Status Transition
              </Button>
            </form>

            <div className="space-y-2">
              <p className="text-[13px] font-semibold">
                Audited Member MFA Reset (Control Plane)
              </p>
              <Input
                placeholder="MFA reset audit reason (e.g. Lost hardware key ticket #104)"
                value={mfaResetReason}
                onChange={(e) => setMfaResetReason(e.target.value)}
              />
              <div className="space-y-1.5 pt-1">
                {detailQuery.data.members.map((m) => (
                  <div
                    key={m.membership_id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] px-3 py-2 text-[12px]"
                  >
                    <div>
                      <p className="font-medium">{m.full_name}</p>
                      <p className="text-[var(--muted-foreground)]">{m.email}</p>
                    </div>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={!m.mfa_enabled || resetMfaMutation.isPending}
                      onClick={() => resetMfaMutation.mutate(m.user_id)}
                    >
                      <KeyRound className="size-3.5" aria-hidden="true" />
                      <span>{m.mfa_enabled ? "Reset MFA" : "MFA Inactive"}</span>
                    </Button>
                  </div>
                ))}
              </div>
            </div>
          </div>
        ) : null}
      </Dialog>
    </div>
  );
}
