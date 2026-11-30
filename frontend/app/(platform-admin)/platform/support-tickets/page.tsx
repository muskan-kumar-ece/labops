"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LifeBuoy, Wrench } from "lucide-react";
import { FormEvent, useState } from "react";

import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { PaginatedResponse } from "@/lib/auth/types";
import {
  SupportTicketPriority,
  SupportTicketRecord,
  SupportTicketStatus,
} from "@/lib/types/phase3";

function ticketStatusVariant(
  status: SupportTicketStatus
): "warning" | "info" | "success" | "neutral" {
  if (status === "OPEN" || status === "WAITING_TENANT") {
    return "warning";
  }
  if (status === "IN_PROGRESS") {
    return "info";
  }
  if (status === "RESOLVED") {
    return "success";
  }
  return "neutral";
}

export default function PlatformSupportTicketsPage() {
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState("");
  const [priorityFilter, setPriorityFilter] = useState("");
  const [selected, setSelected] = useState<SupportTicketRecord | null>(null);
  const [nextStatus, setNextStatus] = useState<SupportTicketStatus>("IN_PROGRESS");
  const [nextPriority, setNextPriority] = useState<SupportTicketPriority>("NORMAL");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const ticketsQuery = useQuery({
    queryKey: ["platform", "support-tickets", statusFilter, priorityFilter, page],
    queryFn: () => {
      const qs = new URLSearchParams({ page: String(page) });
      if (statusFilter) {
        qs.set("status", statusFilter);
      }
      if (priorityFilter) {
        qs.set("priority", priorityFilter);
      }
      return apiFetch<PaginatedResponse<SupportTicketRecord>>(
        `/platform/support-tickets/?${qs.toString()}`
      );
    },
  });

  const triageMutation = useMutation({
    mutationFn: () => {
      if (!selected) {
        throw new Error("No ticket selected.");
      }
      return apiFetch<SupportTicketRecord>(`/platform/support-tickets/${selected.id}/`, {
        method: "PATCH",
        body: {
          status: nextStatus,
          priority: nextPriority,
          reason: reason.trim(),
        },
      });
    },
    onSuccess: async (updated) => {
      setSelected(null);
      setReason("");
      setError(null);
      setNotice(`Ticket "${updated.subject}" updated to ${updated.status}.`);
      await queryClient.invalidateQueries({
        queryKey: ["platform", "support-tickets"],
      });
    },
    onError: (err) => {
      setError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to update support ticket."
      );
    },
  });

  const handleOpenTriage = (ticket: SupportTicketRecord) => {
    setSelected(ticket);
    setNextStatus(ticket.status);
    setNextPriority(ticket.priority);
    setReason("");
    setError(null);
  };

  const handleTriageSubmit = (event: FormEvent) => {
    event.preventDefault();
    triageMutation.mutate();
  };

  const columns: DataTableColumn<SupportTicketRecord>[] = [
    {
      id: "subject",
      header: "Ticket",
      cell: (row) => (
        <div>
          <p className="font-medium text-[var(--foreground)]">{row.subject}</p>
          <p className="max-w-md truncate text-[12px] text-[var(--muted-foreground)]">
            {row.description}
          </p>
        </div>
      ),
    },
    {
      id: "priority",
      header: "Priority",
      cell: (row) => (
        <Badge variant={row.priority === "URGENT" ? "destructive" : "outline"}>
          {row.priority}
        </Badge>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => (
        <Badge variant={ticketStatusVariant(row.status)}>{row.status}</Badge>
      ),
    },
    {
      id: "tenant",
      header: "Tenant ID",
      cell: (row) => (
        <span className="font-mono text-[11px] text-[var(--muted-foreground)]">
          {row.tenant_id}
        </span>
      ),
    },
    {
      id: "action",
      header: "Triage",
      align: "right",
      cell: (row) => (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => handleOpenTriage(row)}
        >
          <Wrench className="size-3.5" aria-hidden="true" />
          <span>Update</span>
        </Button>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em]">
            Control-Plane Support Ticket Triage
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Audited cross-tenant escalation queue (/api/v1/platform/support-tickets/,
            GOV-015 gated).
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Select
            aria-label="Filter ticket status"
            value={statusFilter}
            onChange={(e) => {
              setPage(1);
              setStatusFilter(e.target.value);
            }}
            className="w-44"
          >
            <option value="">All statuses</option>
            <option value="OPEN">OPEN</option>
            <option value="IN_PROGRESS">IN_PROGRESS</option>
            <option value="WAITING_TENANT">WAITING_TENANT</option>
            <option value="RESOLVED">RESOLVED</option>
            <option value="CLOSED">CLOSED</option>
          </Select>
          <Select
            aria-label="Filter ticket priority"
            value={priorityFilter}
            onChange={(e) => {
              setPage(1);
              setPriorityFilter(e.target.value);
            }}
            className="w-40"
          >
            <option value="">All priorities</option>
            <option value="LOW">LOW</option>
            <option value="NORMAL">NORMAL</option>
            <option value="HIGH">HIGH</option>
            <option value="URGENT">URGENT</option>
          </Select>
        </div>
      </div>

      {notice ? (
        <p role="status" className="text-[13px] text-[var(--success)]">
          {notice}
        </p>
      ) : null}

      <DataTable
        columns={columns}
        rows={ticketsQuery.data?.results ?? []}
        getRowKey={(row) => row.id}
        isLoading={ticketsQuery.isLoading}
        error={
          ticketsQuery.error
            ? {
                message:
                  ticketsQuery.error instanceof LabOpsClientError
                    ? ticketsQuery.error.message
                    : "Unable to load support tickets.",
                requestId:
                  ticketsQuery.error instanceof LabOpsClientError
                    ? ticketsQuery.error.requestId
                    : undefined,
              }
            : null
        }
        onRetry={() => void ticketsQuery.refetch()}
        emptyTitle="No support tickets in queue"
        emptyDescription="Cross-tenant support escalations will appear here for audited Platform Operations triage."
        emptyIcon={<LifeBuoy className="size-5" aria-hidden="true" />}
        pagination={
          ticketsQuery.data?.count !== undefined
            ? {
                page,
                pageSize: 25,
                totalCount: ticketsQuery.data.count,
                onPageChange: setPage,
              }
            : undefined
        }
      />

      <Dialog
        open={Boolean(selected)}
        onClose={() => setSelected(null)}
        title={selected ? `Triage Ticket: ${selected.subject}` : "Triage Support Ticket"}
        description="Every support escalation transition writes an immutable PlatformAuditLog record."
      >
        <form onSubmit={handleTriageSubmit} className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label htmlFor="tkt-status" className="block text-[12px] font-medium">
                Ticket Status
              </label>
              <Select
                id="tkt-status"
                value={nextStatus}
                onChange={(e) => setNextStatus(e.target.value as SupportTicketStatus)}
              >
                <option value="OPEN">OPEN</option>
                <option value="IN_PROGRESS">IN_PROGRESS</option>
                <option value="WAITING_TENANT">WAITING_TENANT</option>
                <option value="RESOLVED">RESOLVED</option>
                <option value="CLOSED">CLOSED</option>
              </Select>
            </div>
            <div className="space-y-1">
              <label htmlFor="tkt-priority" className="block text-[12px] font-medium">
                Priority
              </label>
              <Select
                id="tkt-priority"
                value={nextPriority}
                onChange={(e) => setNextPriority(e.target.value as SupportTicketPriority)}
              >
                <option value="LOW">LOW</option>
                <option value="NORMAL">NORMAL</option>
                <option value="HIGH">HIGH</option>
                <option value="URGENT">URGENT</option>
              </Select>
            </div>
          </div>

          <div className="space-y-1">
            <label htmlFor="tkt-reason" className="block text-[12px] font-medium">
              Mandatory Audit Reason
            </label>
            <Input
              id="tkt-reason"
              required
              minLength={3}
              placeholder="Summarize investigation findings or resolution notes"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </div>

          {error ? (
            <p role="alert" className="text-[12px] text-[var(--destructive)]">
              {error}
            </p>
          ) : null}

          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setSelected(null)}>
              Cancel
            </Button>
            <Button type="submit" isLoading={triageMutation.isPending}>
              Save Triage Update
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
