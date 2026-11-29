"use client";

import { useQuery } from "@tanstack/react-query";
import { FileSearch } from "lucide-react";
import { useState } from "react";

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
import { PaginatedResponse, PlatformAuditRecord } from "@/lib/auth/types";

export default function PlatformAuditLogsPage() {
  const [action, setAction] = useState("");

  const query = useQuery({
    queryKey: ["platform", "audit-logs", action],
    queryFn: () =>
      apiFetch<PaginatedResponse<PlatformAuditRecord>>(
        action.trim()
          ? `/platform/audit-logs/?action=${encodeURIComponent(action.trim())}`
          : "/platform/audit-logs/"
      ),
  });

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em]">
            Platform Control-Plane Audit Log
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Append-only log of onboarding, suspension, and emergency MFA reset actions.
          </p>
        </div>
        <Input
          aria-label="Filter platform actions"
          placeholder="Filter action (e.g. platform.tenant)"
          value={action}
          onChange={(e) => setAction(e.target.value)}
          className="w-full sm:w-64"
        />
      </div>

      {query.isLoading ? (
        <Skeleton className="h-56 w-full" />
      ) : query.error ? (
        <ErrorState
          message={
            query.error instanceof LabOpsClientError
              ? query.error.message
              : "Unable to load platform audit logs."
          }
          requestId={
            query.error instanceof LabOpsClientError ? query.error.requestId : undefined
          }
          onRetry={() => void query.refetch()}
        />
      ) : (query.data?.results.length ?? 0) === 0 ? (
        <EmptyState
          title="No platform audit entries recorded"
          description="Control-plane operations automatically record an immutable entry with mandatory justification."
          icon={<FileSearch className="size-5" aria-hidden="true" />}
        />
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Timestamp</TableHead>
              <TableHead>Action</TableHead>
              <TableHead>Reason</TableHead>
              <TableHead>Target Tenant</TableHead>
              <TableHead>Request ID</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {(query.data?.results ?? []).map((row) => (
              <TableRow key={row.id}>
                <TableCell className="tabular-nums text-[12px] text-[var(--muted-foreground)]">
                  {new Date(row.created_at).toLocaleString()}
                </TableCell>
                <TableCell>
                  <Badge variant="warning" className="font-mono">
                    {row.action}
                  </Badge>
                </TableCell>
                <TableCell className="max-w-sm text-[13px]">{row.reason}</TableCell>
                <TableCell className="font-mono text-[11px] text-[var(--muted-foreground)]">
                  {row.target_tenant_id ?? "—"}
                </TableCell>
                <TableCell className="font-mono text-[11px] text-[var(--muted-foreground)]">
                  {row.request_id || "—"}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </div>
  );
}
