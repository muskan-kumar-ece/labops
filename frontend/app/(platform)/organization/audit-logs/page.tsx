"use client";

import { useQuery } from "@tanstack/react-query";
import { FileSearch } from "lucide-react";
import { useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ServerPagination } from "@/components/shared/DataTable";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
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
import { PaginatedResponse, TenantAuditRecord } from "@/lib/auth/types";

export default function TenantAuditLogsPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const mfaSatisfied = !auth?.requires_mfa || auth?.mfa_verified;
  const canViewAudit = can("organization.audit.view");
  const [actionFilter, setActionFilter] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);

  const auditQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "audit-logs", actionFilter, page, pageSize)
      : ["idle", "audit-logs"],
    queryFn: () => {
      const qs = new URLSearchParams();
      qs.set("page", String(page));
      qs.set("page_size", String(pageSize));
      if (actionFilter.trim()) {
        qs.set("action", actionFilter.trim());
      }
      return apiFetch<PaginatedResponse<TenantAuditRecord>>(
        `/organization/audit-logs/?${qs.toString()}`
      );
    },
    enabled: Boolean(tenantId && canViewAudit && mfaSatisfied),
  });

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em]">
            Institutional Audit Trail
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Append-only governance and security event log isolated by tenant RLS.
          </p>
        </div>
        {canViewAudit ? (
          <div className="w-full sm:w-64">
            <Input
              aria-label="Filter audit actions"
              placeholder="Filter action (e.g. rbac.role)"
              value={actionFilter}
              onChange={(e) => {
                setPage(1);
                setActionFilter(e.target.value);
              }}
            />
          </div>
        ) : null}
      </div>

      <PermissionGate
        permission="organization.audit.view"
        fallback={
          <EmptyState
            title="Audit log access restricted"
            description="Your active role does not hold organization.audit.view permission."
            icon={<FileSearch className="size-5" aria-hidden="true" />}
          />
        }
      >
        {auditQuery.isLoading ? (
          <Skeleton className="h-56 w-full" />
        ) : auditQuery.error ? (
          <ErrorState
            message={
              auditQuery.error instanceof LabOpsClientError
                ? auditQuery.error.message
                : "Unable to load institutional audit logs."
            }
            requestId={
              auditQuery.error instanceof LabOpsClientError
                ? auditQuery.error.requestId
                : undefined
            }
            onRetry={() => void auditQuery.refetch()}
          />
        ) : (auditQuery.data?.results.length ?? 0) === 0 ? (
          <div className="space-y-3">
            <EmptyState
              title="No matching audit events"
              description="Immutable tenant audit records appear here when security or configuration events occur."
              icon={<FileSearch className="size-5" aria-hidden="true" />}
            />
            {auditQuery.data?.count !== undefined &&
            (page > 1 || auditQuery.data.count > 0) ? (
              <ServerPagination
                page={page}
                pageSize={pageSize}
                totalCount={auditQuery.data.count}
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
                  <TableHead>Timestamp</TableHead>
                  <TableHead>Action</TableHead>
                  <TableHead>Resource</TableHead>
                  <TableHead>Request ID</TableHead>
                  <TableHead>Summary</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {(auditQuery.data?.results ?? []).map((row) => (
                  <TableRow key={row.id}>
                    <TableCell className="tabular-nums text-[12px] text-[var(--muted-foreground)]">
                      {new Date(row.created_at).toLocaleString()}
                    </TableCell>
                    <TableCell>
                      <Badge variant="outline" className="font-mono">
                        {row.action}
                      </Badge>
                    </TableCell>
                    <TableCell className="font-mono text-[12px]">
                      {row.resource_type}
                    </TableCell>
                    <TableCell className="font-mono text-[11px] text-[var(--muted-foreground)]">
                      {row.request_id || "—"}
                    </TableCell>
                    <TableCell className="max-w-xs truncate font-mono text-[11px] text-[var(--muted-foreground)]">
                      {JSON.stringify(row.changes)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {auditQuery.data?.count !== undefined ? (
              <ServerPagination
                page={page}
                pageSize={pageSize}
                totalCount={auditQuery.data.count}
                onPageChange={setPage}
                onPageSizeChange={(nextSize) => {
                  setPageSize(nextSize);
                  setPage(1);
                }}
              />
            ) : null}
          </>
        )}
      </PermissionGate>
    </div>
  );
}
