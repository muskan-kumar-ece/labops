"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, Edit3, Plus } from "lucide-react";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  MilestoneStatusBadge,
  formatResearchOpsDate,
} from "@/components/researchops/ResearchOpsBadges";
import { RESEARCHOPS_TEXTAREA_CLASS } from "@/components/researchops/ResearchOpsHelpers";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { ErrorState } from "@/components/shared/ErrorState";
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
  createProjectMilestone,
  listProjectMilestones,
  toResearchOpsFormError,
  updateProjectMilestone,
} from "@/lib/api/researchops";
import type {
  ResearchMilestone,
  ResearchMilestoneStatusEnum,
  ResearchOpsFormError,
  ResearchProjectDetail,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const ALL_MILESTONE_STATUSES: ResearchMilestoneStatusEnum[] = [
  "PENDING",
  "IN_PROGRESS",
  "COMPLETED",
  "OVERDUE",
  "CANCELLED",
];

function MilestoneForm({
  projectId,
  editing,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  projectId: string;
  editing: ResearchMilestone | null;
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  const isEdit = Boolean(editing);
  const [title, setTitle] = useState(editing?.title ?? "");
  const [description, setDescription] = useState(editing?.description ?? "");
  const [dueDate, setDueDate] = useState(editing?.due_date ?? "");
  const [sortOrder, setSortOrder] = useState(String(editing?.sort_order ?? 0));
  const [status, setStatus] = useState<ResearchMilestoneStatusEnum>(
    editing?.status ?? "PENDING"
  );
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      isEdit && editing
        ? updateProjectMilestone(projectId, editing.id, {
            title: title.trim(),
            description: description.trim(),
            due_date: dueDate,
            sort_order: Number(sortOrder) || 0,
            status,
            expected_updated_at: editing.updated_at,
          })
        : createProjectMilestone(projectId, {
            title: title.trim(),
            description: description.trim(),
            due_date: dueDate,
            sort_order: Number(sortOrder) || 0,
            status: status === "IN_PROGRESS" ? "IN_PROGRESS" : "PENDING",
          }),
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) => setError(toResearchOpsFormError(err, "Unable to save milestone.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!title.trim() || !dueDate) {
      setError({ message: "Milestone title and due date are required." });
      return;
    }
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          message={error.message}
          requestId={error.requestId}
          onRetry={
            error.status === 409
              ? () => {
                  onRefreshStale();
                  onClose();
                }
              : undefined
          }
        />
      ) : null}

      <div>
        <label htmlFor="ms-form-title" className="mb-1 block text-[12px] font-medium">
          Title
        </label>
        <Input
          id="ms-form-title"
          required
          maxLength={180}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div>
          <label htmlFor="ms-form-due" className="mb-1 block text-[12px] font-medium">
            Due date
          </label>
          <Input
            id="ms-form-due"
            type="date"
            required
            value={dueDate}
            onChange={(e) => setDueDate(e.target.value)}
          />
        </div>
        <div>
          <label htmlFor="ms-form-order" className="mb-1 block text-[12px] font-medium">
            Sort order
          </label>
          <Input
            id="ms-form-order"
            type="number"
            min={0}
            value={sortOrder}
            onChange={(e) => setSortOrder(e.target.value)}
          />
        </div>
        <div>
          <label htmlFor="ms-form-status" className="mb-1 block text-[12px] font-medium">
            Status
          </label>
          <Select
            id="ms-form-status"
            value={status}
            onChange={(e) => setStatus(e.target.value as ResearchMilestoneStatusEnum)}
          >
            {(isEdit
              ? ALL_MILESTONE_STATUSES
              : (["PENDING", "IN_PROGRESS"] as const)
            ).map((st) => (
              <option key={st} value={st}>
                {st}
              </option>
            ))}
          </Select>
        </div>
      </div>

      <div>
        <label htmlFor="ms-form-desc" className="mb-1 block text-[12px] font-medium">
          Deliverable notes
        </label>
        <textarea
          id="ms-form-desc"
          className={RESEARCHOPS_TEXTAREA_CLASS}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
      </div>

      <div className="flex justify-end gap-2 pt-2">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={mutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" isLoading={mutation.isPending}>
          {isEdit ? "Update Milestone" : "Create Milestone"}
        </Button>
      </div>
    </form>
  );
}

export function ProjectMilestonesTab({
  project,
  onMutated,
}: {
  project: ResearchProjectDetail;
  onMutated: () => void;
}) {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();

  const isTerminal =
    project.status === "COMPLETED" ||
    project.status === "CANCELLED" ||
    project.status === "REJECTED";
  const canCreate = can("researchops.projects.create") && !isTerminal;
  const canUpdate = can("researchops.projects.update") && !isTerminal;

  const [statusFilter, setStatusFilter] = useState<"" | ResearchMilestoneStatusEnum>("");
  const [overdueOnly, setOverdueOnly] = useState(false);
  const [page, setPage] = useState(1);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<ResearchMilestone | null>(null);

  const milestonesQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(tenantId, "researchops", "project", project.id, "milestones"),
          statusFilter,
          overdueOnly,
          page,
        ]
      : ["idle"],
    queryFn: () =>
      listProjectMilestones(project.id, {
        status: statusFilter || undefined,
        overdue_only: overdueOnly || undefined,
        page,
        page_size: 20,
      }),
    enabled: Boolean(tenantId),
  });

  const pageData = milestonesQuery.data;
  const rows = pageData?.results ?? [];

  const columns: DataTableColumn<ResearchMilestone>[] = [
    {
      id: "title",
      header: "Milestone Deliverable",
      cell: (row) => (
        <div>
          <p className="font-medium text-[var(--foreground)]">{row.title}</p>
          {row.description ? (
            <p className="line-clamp-2 text-[12px] text-[var(--muted-foreground)]">
              {row.description}
            </p>
          ) : null}
        </div>
      ),
    },
    {
      id: "due",
      header: "Due Date",
      cell: (row) => (
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {formatResearchOpsDate(row.due_date)}
        </span>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => <MilestoneStatusBadge status={row.status} />,
    },
    {
      id: "completed",
      header: "Completed At",
      cell: (row) => (
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {formatResearchOpsDate(row.completed_at)}
        </span>
      ),
    },
    {
      id: "actions",
      header: "",
      align: "right",
      cell: (row) =>
        canUpdate && row.status !== "COMPLETED" && row.status !== "CANCELLED" ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => {
              setEditing(row);
              setModalOpen(true);
            }}
          >
            <Edit3 className="size-3.5" aria-hidden="true" />
            <span>Edit / Status</span>
          </Button>
        ) : null,
    },
  ];

  return (
    <Card>
      <CardHeader className="flex flex-wrap items-start justify-between gap-3 sm:flex-row">
        <div>
          <CardTitle as="h2">Milestones &amp; Deadlines</CardTitle>
          <CardDescription>
            Deliverable deadlines, automated overdue flags, and completion records.
          </CardDescription>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Select
            aria-label="Filter milestones by status"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value as "" | ResearchMilestoneStatusEnum);
              setPage(1);
            }}
            className="w-40"
          >
            <option value="">All statuses</option>
            {ALL_MILESTONE_STATUSES.map((st) => (
              <option key={st} value={st}>
                {st}
              </option>
            ))}
          </Select>

          <label className="flex items-center gap-1.5 text-[12px] text-[var(--muted-foreground)]">
            <input
              type="checkbox"
              checked={overdueOnly}
              onChange={(e) => {
                setOverdueOnly(e.target.checked);
                setPage(1);
              }}
            />
            <span>Overdue only</span>
          </label>

          {canCreate ? (
            <Button
              size="sm"
              onClick={() => {
                setEditing(null);
                setModalOpen(true);
              }}
            >
              <Plus className="size-3.5" aria-hidden="true" />
              <span>Add Milestone</span>
            </Button>
          ) : null}
        </div>
      </CardHeader>

      <CardContent>
        <DataTable
          columns={columns}
          rows={rows}
          getRowKey={(r) => r.id}
          isLoading={milestonesQuery.isLoading}
          error={
            milestonesQuery.isError
              ? {
                  message:
                    milestonesQuery.error instanceof Error
                      ? milestonesQuery.error.message
                      : "Unable to load milestones.",
                  requestId:
                    milestonesQuery.error instanceof LabOpsClientError
                      ? milestonesQuery.error.requestId
                      : undefined,
                }
              : null
          }
          onRetry={() => void milestonesQuery.refetch()}
          emptyIcon={<CalendarDays className="size-5" aria-hidden="true" />}
          emptyTitle="No milestones added"
          emptyDescription="Add deliverables and due dates to monitor project progress."
          pagination={
            pageData
              ? {
                  page,
                  pageSize: 20,
                  totalCount: pageData.count ?? rows.length,
                  onPageChange: setPage,
                }
              : undefined
          }
        />
      </CardContent>

      <Dialog
        open={modalOpen}
        onClose={() => {
          setModalOpen(false);
          setEditing(null);
        }}
        title={editing ? "Update Milestone" : "Create Milestone"}
        description="Track deliverable deadlines and lifecycle state transitions."
      >
        {modalOpen ? (
          <MilestoneForm
            key={editing ? `${editing.id}:${editing.updated_at}` : "create"}
            projectId={project.id}
            editing={editing}
            onClose={() => {
              setModalOpen(false);
              setEditing(null);
            }}
            onRefreshStale={() => void milestonesQuery.refetch()}
            onSuccess={() => {
              void queryClient.invalidateQueries({
                queryKey: tenantQueryKey(
                  tenantId,
                  "researchops",
                  "project",
                  project.id,
                  "milestones"
                ),
              });
              onMutated();
            }}
          />
        ) : null}
      </Dialog>
    </Card>
  );
}
