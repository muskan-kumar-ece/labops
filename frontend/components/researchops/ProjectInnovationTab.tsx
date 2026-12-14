"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Edit3, Lightbulb, Plus } from "lucide-react";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  PrototypeStatusBadge,
  formatIncubationStage,
  formatResearchOpsDate,
} from "@/components/researchops/ResearchOpsBadges";
import { RESEARCHOPS_TEXTAREA_CLASS } from "@/components/researchops/ResearchOpsHelpers";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { ErrorState } from "@/components/shared/ErrorState";
import { FileUploader } from "@/components/shared/FileUploader";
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
  RESEARCHOPS_PROTOTYPE_PHOTO_ALLOWED_EXTENSIONS,
  createProjectPrototype,
  getFileDownloadUrl,
  getProjectInnovation,
  listProjectPrototypes,
  toResearchOpsFormError,
  updateProjectInnovation,
  updateProjectPrototype,
} from "@/lib/api/researchops";
import type {
  IncubationStageEnum,
  InnovationProject,
  PrototypeRecord,
  PrototypeStatusEnum,
  ResearchOpsFormError,
  ResearchProjectDetail,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const INCUBATION_STAGES: IncubationStageEnum[] = [
  "IDEATION",
  "PROTOTYPING",
  "INCUBATED",
  "COMMERCIALIZED",
];
const PROTOTYPE_STATUSES: PrototypeStatusEnum[] = ["IN_BUILD", "TESTED", "DEMONSTRATED"];

function InnovationEditForm({
  projectId,
  innovation,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  projectId: string;
  innovation: InnovationProject;
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  const [trlLevel, setTrlLevel] = useState(String(innovation.trl_level));
  const [incubationStage, setIncubationStage] = useState<IncubationStageEnum>(
    innovation.incubation_stage
  );
  const [targetSector, setTargetSector] = useState(innovation.target_sector);
  const [problemStatement, setProblemStatement] = useState(innovation.problem_statement);
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      updateProjectInnovation(projectId, {
        trl_level: Number(trlLevel),
        incubation_stage: incubationStage,
        target_sector: targetSector.trim(),
        problem_statement: problemStatement.trim(),
        expected_updated_at: innovation.updated_at,
      }),
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) =>
      setError(toResearchOpsFormError(err, "Unable to update innovation profile.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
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

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div>
          <label htmlFor="inn-edit-trl" className="mb-1 block text-[12px] font-medium">
            TRL Level (1–9)
          </label>
          <Select
            id="inn-edit-trl"
            value={trlLevel}
            onChange={(e) => setTrlLevel(e.target.value)}
          >
            {[1, 2, 3, 4, 5, 6, 7, 8, 9].map((lvl) => (
              <option key={lvl} value={String(lvl)}>
                TRL {lvl}
              </option>
            ))}
          </Select>
        </div>
        <div>
          <label htmlFor="inn-edit-stage" className="mb-1 block text-[12px] font-medium">
            Incubation stage
          </label>
          <Select
            id="inn-edit-stage"
            value={incubationStage}
            onChange={(e) => setIncubationStage(e.target.value as IncubationStageEnum)}
          >
            {INCUBATION_STAGES.map((st) => (
              <option key={st} value={st}>
                {formatIncubationStage(st)}
              </option>
            ))}
          </Select>
        </div>
        <div>
          <label htmlFor="inn-edit-sector" className="mb-1 block text-[12px] font-medium">
            Target sector
          </label>
          <Input
            id="inn-edit-sector"
            maxLength={100}
            value={targetSector}
            onChange={(e) => setTargetSector(e.target.value)}
          />
        </div>
      </div>

      <div>
        <label htmlFor="inn-edit-problem" className="mb-1 block text-[12px] font-medium">
          Problem statement
        </label>
        <textarea
          id="inn-edit-problem"
          className={RESEARCHOPS_TEXTAREA_CLASS}
          value={problemStatement}
          onChange={(e) => setProblemStatement(e.target.value)}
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
          Save Innovation Profile
        </Button>
      </div>
    </form>
  );
}

function PrototypeForm({
  projectId,
  editing,
  onClose,
  onSuccess,
  onRefreshStale,
}: {
  projectId: string;
  editing: PrototypeRecord | null;
  onClose: () => void;
  onSuccess: () => void;
  onRefreshStale: () => void;
}) {
  const isEdit = Boolean(editing);
  const [name, setName] = useState(editing?.name ?? "");
  const [versionLabel, setVersionLabel] = useState(editing?.version_label ?? "v1.0");
  const [description, setDescription] = useState(editing?.description ?? "");
  const [demonstrationDate, setDemonstrationDate] = useState(
    editing?.demonstration_date ?? ""
  );
  const [status, setStatus] = useState<PrototypeStatusEnum>(
    editing?.status ?? "IN_BUILD"
  );
  const [photoFileId, setPhotoFileId] = useState<string | null>(
    editing?.photo_file_id ?? null
  );
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      isEdit && editing
        ? updateProjectPrototype(projectId, editing.id, {
            name: name.trim(),
            version_label: versionLabel.trim() || "v1.0",
            description: description.trim(),
            demonstration_date: demonstrationDate || null,
            status,
            photo_file_id: photoFileId,
            expected_updated_at: editing.updated_at,
          })
        : createProjectPrototype(projectId, {
            name: name.trim(),
            version_label: versionLabel.trim() || "v1.0",
            description: description.trim(),
            demonstration_date: demonstrationDate || null,
            status,
            photo_file_id: photoFileId,
          }),
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) => setError(toResearchOpsFormError(err, "Unable to save prototype.")),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!name.trim()) {
      setError({ message: "Prototype name is required." });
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

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label htmlFor="proto-form-name" className="mb-1 block text-[12px] font-medium">
            Prototype name
          </label>
          <Input
            id="proto-form-name"
            required
            maxLength={160}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </div>
        <div>
          <label htmlFor="proto-form-ver" className="mb-1 block text-[12px] font-medium">
            Version label
          </label>
          <Input
            id="proto-form-ver"
            variant="monospace"
            maxLength={32}
            value={versionLabel}
            onChange={(e) => setVersionLabel(e.target.value)}
          />
        </div>
        <div>
          <label
            htmlFor="proto-form-status"
            className="mb-1 block text-[12px] font-medium"
          >
            Status
          </label>
          <Select
            id="proto-form-status"
            value={status}
            onChange={(e) => setStatus(e.target.value as PrototypeStatusEnum)}
          >
            {PROTOTYPE_STATUSES.map((st) => (
              <option key={st} value={st}>
                {st}
              </option>
            ))}
          </Select>
        </div>
        <div>
          <label htmlFor="proto-form-date" className="mb-1 block text-[12px] font-medium">
            Demonstration date (optional)
          </label>
          <Input
            id="proto-form-date"
            type="date"
            value={demonstrationDate}
            onChange={(e) => setDemonstrationDate(e.target.value)}
          />
        </div>
      </div>

      <div>
        <label htmlFor="proto-form-desc" className="mb-1 block text-[12px] font-medium">
          Build notes
        </label>
        <textarea
          id="proto-form-desc"
          className={RESEARCHOPS_TEXTAREA_CLASS}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
      </div>

      <FileUploader
        module="researchops"
        resourceType="prototype"
        resourceId={editing?.id ?? projectId}
        accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"
        allowedExtensions={[...RESEARCHOPS_PROTOTYPE_PHOTO_ALLOWED_EXTENSIONS]}
        label="Prototype photo (Optional PNG/JPG/WEBP)"
        helperText="Optional high-resolution prototype photo stored privately in S3."
        onUploaded={(rec) => setPhotoFileId(rec.id)}
      />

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
          {isEdit ? "Update Prototype" : "Create Prototype"}
        </Button>
      </div>
    </form>
  );
}

export function ProjectInnovationTab({
  project,
  onMutated,
}: {
  project: ResearchProjectDetail;
  onMutated: () => void;
}) {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();

  const isInnovation = project.project_type === "INNOVATION";
  const isTerminal = project.status === "CANCELLED" || project.status === "REJECTED";
  const canManage =
    (can("researchops.innovation.manage") || can("researchops.projects.update")) &&
    !isTerminal;

  const [editInnovationOpen, setEditInnovationOpen] = useState(false);
  const [protoModalOpen, setProtoModalOpen] = useState(false);
  const [editingProto, setEditingProto] = useState<PrototypeRecord | null>(null);
  const [downloadError, setDownloadError] = useState<ResearchOpsFormError | null>(null);
  const [protoPage, setProtoPage] = useState(1);

  const innovationQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "project", project.id, "innovation")
      : ["idle"],
    queryFn: () => getProjectInnovation(project.id),
    enabled: Boolean(tenantId && isInnovation),
  });

  const prototypesQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(tenantId, "researchops", "project", project.id, "prototypes"),
          protoPage,
        ]
      : ["idle"],
    queryFn: () => listProjectPrototypes(project.id, { page: protoPage, page_size: 20 }),
    enabled: Boolean(tenantId && isInnovation),
  });

  if (!isInnovation) {
    return (
      <Card>
        <CardHeader>
          <CardTitle as="h2">Innovation &amp; Prototypes</CardTitle>
          <CardDescription>
            Per PO-M56-01, prototype tracking and TRL progression apply exclusively to
            INNOVATION category projects.
          </CardDescription>
        </CardHeader>
      </Card>
    );
  }

  const innovation = innovationQuery.data ?? project.innovation_profile;

  async function handlePreviewPhoto(fileId: string) {
    setDownloadError(null);
    try {
      const link = await getFileDownloadUrl(fileId);
      window.open(link.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setDownloadError(toResearchOpsFormError(err, "Unable to fetch prototype photo."));
    }
  }

  const columns: DataTableColumn<PrototypeRecord>[] = [
    {
      id: "proto",
      header: "Prototype Iteration",
      cell: (row) => (
        <div>
          <p className="font-medium text-[var(--foreground)]">
            {row.name}{" "}
            <span className="font-mono text-[11px] text-[var(--muted-foreground)]">
              ({row.version_label})
            </span>
          </p>
          {row.description ? (
            <p className="line-clamp-2 text-[12px] text-[var(--muted-foreground)]">
              {row.description}
            </p>
          ) : null}
        </div>
      ),
    },
    {
      id: "status",
      header: "Stage",
      cell: (row) => <PrototypeStatusBadge status={row.status} />,
    },
    {
      id: "demo",
      header: "Demonstrated",
      cell: (row) => (
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {formatResearchOpsDate(row.demonstration_date)}
        </span>
      ),
    },
    {
      id: "actions",
      header: "",
      align: "right",
      cell: (row) => (
        <div className="flex justify-end gap-1">
          {row.photo_file_id ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => void handlePreviewPhoto(row.photo_file_id!)}
            >
              <Download className="size-3.5" aria-hidden="true" />
              <span>Photo</span>
            </Button>
          ) : null}
          {canManage ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => {
                setEditingProto(row);
                setProtoModalOpen(true);
              }}
            >
              <Edit3 className="size-3.5" aria-hidden="true" />
              <span>Edit</span>
            </Button>
          ) : null}
        </div>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader className="flex flex-wrap items-start justify-between gap-3 sm:flex-row">
          <div>
            <CardTitle as="h2">TRL &amp; Incubation Stage</CardTitle>
            <CardDescription>
              Technology Readiness Level (TRL 1–9) and commercialization trajectory.
            </CardDescription>
          </div>
          {canManage && innovation ? (
            <Button
              variant="outline"
              size="sm"
              onClick={() => setEditInnovationOpen(true)}
            >
              <Edit3 className="size-3.5" aria-hidden="true" />
              <span>Edit TRL / Incubation</span>
            </Button>
          ) : null}
        </CardHeader>

        <CardContent className="space-y-4 text-[13px]">
          {innovationQuery.isError ? (
            <ErrorState
              message={
                innovationQuery.error instanceof Error
                  ? innovationQuery.error.message
                  : "Unable to load innovation details."
              }
              requestId={
                innovationQuery.error instanceof LabOpsClientError
                  ? innovationQuery.error.requestId
                  : undefined
              }
              onRetry={() => void innovationQuery.refetch()}
            />
          ) : null}

          {innovation ? (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                <div>
                  <p className="text-[11px] uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                    TRL Level
                  </p>
                  <p className="mt-1 text-[16px] font-semibold">
                    TRL {innovation.trl_level}
                  </p>
                </div>
                <div>
                  <p className="text-[11px] uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                    Incubation Stage
                  </p>
                  <div className="mt-1">
                    <Badge variant="researchops">
                      {formatIncubationStage(innovation.incubation_stage)}
                    </Badge>
                  </div>
                </div>
                <div>
                  <p className="text-[11px] uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                    Target Sector
                  </p>
                  <p className="mt-1">{innovation.target_sector || "—"}</p>
                </div>
              </div>
              <div>
                <p className="mb-1 text-[11px] uppercase tracking-[0.04em] text-[var(--muted-foreground)]">
                  Problem Statement
                </p>
                <p className="whitespace-pre-wrap">
                  {innovation.problem_statement || "No problem statement entered."}
                </p>
              </div>
            </>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex flex-wrap items-start justify-between gap-3 sm:flex-row">
          <div>
            <CardTitle as="h2">Prototype Builds</CardTitle>
            <CardDescription>
              Iterative builds, testing checkpoints, and demonstration media.
            </CardDescription>
          </div>
          {canManage ? (
            <Button
              size="sm"
              onClick={() => {
                setEditingProto(null);
                setProtoModalOpen(true);
              }}
            >
              <Plus className="size-3.5" aria-hidden="true" />
              <span>Add Prototype</span>
            </Button>
          ) : null}
        </CardHeader>
        <CardContent className="space-y-4">
          {downloadError ? (
            <ErrorState
              message={downloadError.message}
              requestId={downloadError.requestId}
            />
          ) : null}

          <DataTable
            columns={columns}
            rows={prototypesQuery.data?.results ?? []}
            getRowKey={(r) => r.id}
            isLoading={prototypesQuery.isLoading}
            error={
              prototypesQuery.isError
                ? {
                    message:
                      prototypesQuery.error instanceof Error
                        ? prototypesQuery.error.message
                        : "Unable to load prototypes.",
                    requestId:
                      prototypesQuery.error instanceof LabOpsClientError
                        ? prototypesQuery.error.requestId
                        : undefined,
                  }
                : null
            }
            onRetry={() => void prototypesQuery.refetch()}
            emptyIcon={<Lightbulb className="size-5" aria-hidden="true" />}
            emptyTitle="No prototype builds logged"
            emptyDescription="Record prototype versions, test outcomes, and demonstration photos."
            pagination={
              prototypesQuery.data
                ? {
                    page: protoPage,
                    pageSize: 20,
                    totalCount:
                      prototypesQuery.data.count ??
                      (prototypesQuery.data.results ?? []).length,
                    onPageChange: setProtoPage,
                  }
                : undefined
            }
          />
        </CardContent>
      </Card>

      <Dialog
        open={editInnovationOpen}
        onClose={() => setEditInnovationOpen(false)}
        title="Update TRL & Incubation Stage"
        description="Track technology readiness progression under expected_updated_at protection."
        className="max-w-lg"
      >
        {editInnovationOpen && innovation ? (
          <InnovationEditForm
            key={`${innovation.id}:${innovation.updated_at}`}
            projectId={project.id}
            innovation={innovation}
            onClose={() => setEditInnovationOpen(false)}
            onRefreshStale={() => void innovationQuery.refetch()}
            onSuccess={() => {
              void queryClient.invalidateQueries({
                queryKey: tenantQueryKey(
                  tenantId,
                  "researchops",
                  "project",
                  project.id,
                  "innovation"
                ),
              });
              onMutated();
            }}
          />
        ) : null}
      </Dialog>

      <Dialog
        open={protoModalOpen}
        onClose={() => {
          setProtoModalOpen(false);
          setEditingProto(null);
        }}
        title={editingProto ? "Edit Prototype Build" : "Add Prototype Build"}
        description="Maintain versioned prototypes for this INNOVATION project."
        className="max-w-lg"
      >
        {protoModalOpen ? (
          <PrototypeForm
            key={
              editingProto ? `${editingProto.id}:${editingProto.updated_at}` : "create"
            }
            projectId={project.id}
            editing={editingProto}
            onClose={() => {
              setProtoModalOpen(false);
              setEditingProto(null);
            }}
            onRefreshStale={() => void prototypesQuery.refetch()}
            onSuccess={() => {
              void queryClient.invalidateQueries({
                queryKey: tenantQueryKey(
                  tenantId,
                  "researchops",
                  "project",
                  project.id,
                  "prototypes"
                ),
              });
              onMutated();
            }}
          />
        ) : null}
      </Dialog>
    </div>
  );
}
