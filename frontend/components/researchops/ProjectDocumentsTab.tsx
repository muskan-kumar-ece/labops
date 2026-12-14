"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, FileText, Trash2, Upload } from "lucide-react";
import { ChangeEvent, FormEvent, useRef, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { formatResearchOpsDate } from "@/components/researchops/ResearchOpsBadges";
import { ConfirmDialog } from "@/components/shared/ConfirmDialog";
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
  attachProjectDocument,
  getProjectDocumentDownloadUrl,
  listProjectDocuments,
  listProjectMilestones,
  toResearchOpsFormError,
  unlinkProjectDocument,
  uploadProjectDocumentFile,
} from "@/lib/api/researchops";
import type {
  ProjectDocument,
  ProjectDocumentTypeEnum,
  ResearchOpsFormError,
  ResearchProjectDetail,
} from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";

const DOC_TYPES: ProjectDocumentTypeEnum[] = [
  "PROPOSAL",
  "REPORT",
  "ETHICS",
  "DELIVERABLE",
  "OTHER",
];

function UploadAttachForm({
  projectId,
  onClose,
  onSuccess,
}: {
  projectId: string;
  onClose: () => void;
  onSuccess: () => void;
}) {
  const { auth } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const milestonesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "project", projectId, "milestones", "all")
      : ["idle"],
    queryFn: () => listProjectMilestones(projectId, { page_size: 100 }),
    enabled: Boolean(tenantId),
  });

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploadedRecordId, setUploadedRecordId] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [documentType, setDocumentType] =
    useState<ProjectDocumentTypeEnum>("DELIVERABLE");
  const [milestoneId, setMilestoneId] = useState("");
  const [error, setError] = useState<ResearchOpsFormError | null>(null);

  const mutation = useMutation({
    mutationFn: async () => {
      if (!selectedFile) {
        throw new Error("Select a document file to upload.");
      }
      const cleanTitle = title.trim();
      if (!cleanTitle) {
        throw new Error("Document title is required.");
      }
      if (cleanTitle.length > 160) {
        throw new Error("Document title must not exceed 160 characters.");
      }
      let recordId = uploadedRecordId;
      if (!recordId) {
        const record = await uploadProjectDocumentFile({
          projectId,
          file: selectedFile,
          milestoneId: milestoneId || null,
        });
        recordId = record.id;
        setUploadedRecordId(record.id);
      }
      return attachProjectDocument(projectId, {
        file_record_id: recordId,
        milestone_id: milestoneId || null,
        document_type: documentType,
        title: cleanTitle,
      });
    },
    onSuccess: () => {
      onSuccess();
      onClose();
    },
    onError: (err) =>
      setError(toResearchOpsFormError(err, "Unable to upload and attach document.")),
  });

  function handleFileChange(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0] ?? null;
    setSelectedFile(file);
    setUploadedRecordId(null);
    if (file && !title.trim()) {
      setTitle(file.name.slice(0, 160));
    }
    setError(null);
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    mutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? <ErrorState message={error.message} requestId={error.requestId} /> : null}

      <div>
        <label htmlFor="doc-upload-file" className="mb-1 block text-[12px] font-medium">
          Document file (PDF, DOCX, XLSX, CSV, ZIP, PNG, JPG, WEBP)
        </label>
        <input
          ref={fileInputRef}
          id="doc-upload-file"
          type="file"
          accept=".pdf,.docx,.xlsx,.csv,.zip,.png,.jpg,.jpeg,.webp"
          onChange={handleFileChange}
          className="block w-full text-[13px] text-[var(--foreground)] file:mr-3 file:rounded-[var(--radius-sm)] file:border file:border-[var(--border)] file:bg-[var(--muted)] file:px-3 file:py-1.5 file:text-[12px] file:font-medium"
        />
      </div>

      <div>
        <label htmlFor="doc-upload-title" className="mb-1 block text-[12px] font-medium">
          Document title (max 160 chars)
        </label>
        <Input
          id="doc-upload-title"
          required
          maxLength={160}
          placeholder="e.g. Institutional Ethics Approval Certificate"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label htmlFor="doc-upload-type" className="mb-1 block text-[12px] font-medium">
            Document type
          </label>
          <Select
            id="doc-upload-type"
            value={documentType}
            onChange={(e) => setDocumentType(e.target.value as ProjectDocumentTypeEnum)}
          >
            {DOC_TYPES.map((dt) => (
              <option key={dt} value={dt}>
                {dt}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label
            htmlFor="doc-upload-milestone"
            className="mb-1 block text-[12px] font-medium"
          >
            Linked milestone (optional)
          </label>
          <Select
            id="doc-upload-milestone"
            value={milestoneId}
            onChange={(e) => {
              setMilestoneId(e.target.value);
              setUploadedRecordId(null);
            }}
          >
            <option value="">Project-level document</option>
            {(milestonesQuery.data?.results ?? []).map((ms) => (
              <option key={ms.id} value={ms.id}>
                {ms.title}
              </option>
            ))}
          </Select>
        </div>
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
          Upload &amp; Attach
        </Button>
      </div>
    </form>
  );
}

export function ProjectDocumentsTab({
  project,
  onMutated,
}: {
  project: ResearchProjectDetail;
  onMutated: () => void;
}) {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();

  const isLockedTerminal =
    project.status === "CANCELLED" || project.status === "REJECTED";
  const canUploadAttach =
    (can("researchops.projects.create") || can("researchops.projects.update")) &&
    !isLockedTerminal;
  const canUnlink =
    (can("researchops.projects.create") ||
      can("researchops.projects.update") ||
      can("researchops.projects.approve")) &&
    !isLockedTerminal;

  const [typeFilter, setTypeFilter] = useState<"" | ProjectDocumentTypeEnum>("");
  const [page, setPage] = useState(1);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [docToUnlink, setDocToUnlink] = useState<ProjectDocument | null>(null);
  const [actionError, setActionError] = useState<ResearchOpsFormError | null>(null);

  const docsQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(tenantId, "researchops", "project", project.id, "documents"),
          typeFilter,
          page,
        ]
      : ["idle"],
    queryFn: () =>
      listProjectDocuments(project.id, {
        document_type: typeFilter || undefined,
        page,
        page_size: 20,
      }),
    enabled: Boolean(tenantId),
  });

  async function handleDownload(doc: ProjectDocument) {
    setActionError(null);
    try {
      const link = await getProjectDocumentDownloadUrl(project.id, doc.id);
      window.open(link.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setActionError(toResearchOpsFormError(err, "Unable to generate download URL."));
    }
  }

  const columns: DataTableColumn<ProjectDocument>[] = [
    {
      id: "doc",
      header: "Document",
      cell: (row) => (
        <div>
          <p className="font-medium text-[var(--foreground)]">{row.title}</p>
          <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
            {row.original_filename} · {(row.size_bytes / 1024).toFixed(1)} KB
          </p>
        </div>
      ),
    },
    {
      id: "type",
      header: "Classification",
      cell: (row) => (
        <div className="flex flex-wrap gap-1.5">
          <Badge variant="outline">{row.document_type}</Badge>
          {row.milestone_title ? (
            <Badge variant="info">Milestone: {row.milestone_title}</Badge>
          ) : null}
        </div>
      ),
    },
    {
      id: "security",
      header: "Scan Status",
      cell: (row) => (
        <Badge variant={row.scan_status === "CLEAN" ? "success" : "warning"}>
          {row.scan_status}
        </Badge>
      ),
    },
    {
      id: "date",
      header: "Attached",
      cell: (row) => (
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {formatResearchOpsDate(row.created_at)}
        </span>
      ),
    },
    {
      id: "actions",
      header: "Actions",
      align: "right",
      cell: (row) => (
        <div className="flex justify-end gap-1">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => void handleDownload(row)}
          >
            <Download className="size-3.5" aria-hidden="true" />
            <span>Download</span>
          </Button>
          {canUnlink ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => {
                setActionError(null);
                setDocToUnlink(row);
              }}
            >
              <Trash2 className="size-3.5" aria-hidden="true" />
              <span>Unlink</span>
            </Button>
          ) : null}
        </div>
      ),
    },
  ];

  return (
    <Card>
      <CardHeader className="flex flex-wrap items-start justify-between gap-3 sm:flex-row">
        <div>
          <CardTitle as="h2">Project Documents &amp; Deliverables</CardTitle>
          <CardDescription>
            Two-step verified institutional S3 uploads with short-lived presigned
            downloads.
          </CardDescription>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Select
            aria-label="Filter documents by classification"
            value={typeFilter}
            onChange={(e) => {
              setTypeFilter(e.target.value as "" | ProjectDocumentTypeEnum);
              setPage(1);
            }}
            className="w-44"
          >
            <option value="">All document types</option>
            {DOC_TYPES.map((dt) => (
              <option key={dt} value={dt}>
                {dt}
              </option>
            ))}
          </Select>

          {canUploadAttach ? (
            <Button size="sm" onClick={() => setUploadOpen(true)}>
              <Upload className="size-3.5" aria-hidden="true" />
              <span>Upload Document</span>
            </Button>
          ) : null}
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        {actionError ? (
          <ErrorState message={actionError.message} requestId={actionError.requestId} />
        ) : null}

        <DataTable
          columns={columns}
          rows={docsQuery.data?.results ?? []}
          getRowKey={(r) => r.id}
          isLoading={docsQuery.isLoading}
          error={
            docsQuery.isError
              ? {
                  message:
                    docsQuery.error instanceof Error
                      ? docsQuery.error.message
                      : "Unable to load project documents.",
                  requestId:
                    docsQuery.error instanceof LabOpsClientError
                      ? docsQuery.error.requestId
                      : undefined,
                }
              : null
          }
          onRetry={() => void docsQuery.refetch()}
          emptyIcon={<FileText className="size-5" aria-hidden="true" />}
          emptyTitle="No attached documents"
          emptyDescription="Upload proposals, ethics clearances, reports, or deliverables to attach them to this project."
          pagination={
            docsQuery.data
              ? {
                  page,
                  pageSize: 20,
                  totalCount:
                    docsQuery.data.count ?? (docsQuery.data.results ?? []).length,
                  onPageChange: setPage,
                }
              : undefined
          }
        />
      </CardContent>

      <Dialog
        open={uploadOpen}
        onClose={() => setUploadOpen(false)}
        title="Upload & Attach Project Document"
        description="Files are verified by magic-byte and AV checks before attaching to the research project."
      >
        {uploadOpen ? (
          <UploadAttachForm
            projectId={project.id}
            onClose={() => setUploadOpen(false)}
            onSuccess={() => {
              void queryClient.invalidateQueries({
                queryKey: tenantQueryKey(
                  tenantId,
                  "researchops",
                  "project",
                  project.id,
                  "documents"
                ),
              });
              onMutated();
            }}
          />
        ) : null}
      </Dialog>

      <ConfirmDialog
        open={Boolean(docToUnlink)}
        onClose={() => setDocToUnlink(null)}
        title="Unlink Document Association"
        description={`Unlink "${docToUnlink?.title ?? "document"}" from this project? The underlying audit-preserved FileRecord will remain stored safely.`}
        confirmLabel="Unlink Document"
        confirmVariant="destructive"
        onConfirm={async () => {
          if (!docToUnlink) return;
          try {
            await unlinkProjectDocument(project.id, docToUnlink.id);
            setDocToUnlink(null);
            void queryClient.invalidateQueries({
              queryKey: tenantQueryKey(
                tenantId,
                "researchops",
                "project",
                project.id,
                "documents"
              ),
            });
            onMutated();
          } catch (err) {
            setActionError(toResearchOpsFormError(err, "Unable to unlink document."));
            setDocToUnlink(null);
          }
        }}
      />
    </Card>
  );
}
