"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, FileUp, ShieldCheck } from "lucide-react";
import { ChangeEvent, FormEvent, useRef, useState } from "react";

import { formatBytes, formatDateTimeShort } from "@/components/industryops/CompanyBadges";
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
import {
  CompanyDocumentRecord,
  createIndustryOpsIdempotencyKey,
  getCompanyDocumentDownloadUrl,
  listCompanyDocuments,
  toIndustryOpsFormError,
  uploadAndAttachCompanyDocument,
  validateIndustryOpsDocumentFile,
} from "@/lib/api/industryops";

function AttachCompanyDocumentDialog({
  open,
  onClose,
  companyId,
  onAttached,
}: {
  open: boolean;
  onClose: () => void;
  companyId: string;
  onAttached: (doc: CompanyDocumentRecord) => void;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [title, setTitle] = useState("");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [phaseLabel, setPhaseLabel] = useState<string | null>(null);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );
  const [idempotencyKey, setIdempotencyKey] = useState(() =>
    createIndustryOpsIdempotencyKey()
  );

  const mutation = useMutation({
    mutationFn: () => {
      if (!selectedFile) {
        throw new Error("Please select a document file to upload.");
      }
      return uploadAndAttachCompanyDocument({
        companyId,
        file: selectedFile,
        title: title.trim(),
        idempotencyKey,
        onPhaseChange: setPhaseLabel,
      });
    },
    onSuccess: (attached) => {
      setPhaseLabel(null);
      setTitle("");
      setSelectedFile(null);
      setError(null);
      setIdempotencyKey(createIndustryOpsIdempotencyKey());
      onAttached(attached);
      onClose();
    },
    onError: (err) => {
      setPhaseLabel(null);
      setError(toIndustryOpsFormError(err, "Document upload failed."));
    },
  });

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    setError(null);
    const file = event.target.files?.[0] ?? null;
    if (!file) {
      setSelectedFile(null);
      return;
    }
    const validation = validateIndustryOpsDocumentFile(file);
    if ("error" in validation) {
      setSelectedFile(null);
      setError({ message: validation.error });
      return;
    }
    setSelectedFile(file);
    if (!title.trim()) {
      const base = file.name.replace(/\.[^.]+$/, "").slice(0, 160);
      setTitle(base);
    }
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (!title.trim()) {
      setError({ message: "Document title is required." });
      return;
    }
    if (title.trim().length > 160) {
      setError({ message: "Document title must not exceed 160 characters." });
      return;
    }
    if (!selectedFile) {
      setError({ message: "Select a valid file before uploading." });
      return;
    }
    mutation.mutate();
  }

  return (
    <Dialog
      open={open}
      onClose={() => {
        if (!mutation.isPending) {
          onClose();
        }
      }}
      title="Upload & Attach Partner Document"
      description="Files are uploaded privately via presigned S3 storage, virus scanned, and attached with D-04 access enforcement."
      className="max-w-lg"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error ? (
          <ErrorState
            title="Document upload error"
            message={error.message}
            requestId={error.requestId}
          />
        ) : null}

        <div>
          <label
            htmlFor="company-doc-title"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Document Title <span className="text-[var(--destructive)]">*</span>
          </label>
          <Input
            id="company-doc-title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="e.g., Corporate Profile & NDA 2026"
            maxLength={160}
            required
          />
        </div>

        <div>
          <label
            htmlFor="company-doc-file"
            className="mb-1 block text-[12px] font-medium text-[var(--foreground)]"
          >
            Select File <span className="text-[var(--destructive)]">*</span>
          </label>
          <input
            ref={inputRef}
            id="company-doc-file"
            type="file"
            accept=".pdf,.docx,.xlsx,.png,.jpg,.jpeg,.webp,.csv,.txt"
            onChange={handleFileChange}
            className="block w-full cursor-pointer rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[13px] text-[var(--foreground)] file:mr-3 file:rounded-[var(--radius-sm)] file:border-0 file:bg-[var(--muted)] file:px-3 file:py-1 file:text-[12px] file:font-medium"
          />
          <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
            Allowed: PDF, DOCX, XLSX, PNG, JPG, WEBP, CSV, TXT (max 25 MB; .svg and
            executables blocked).
          </p>
        </div>

        {phaseLabel ? (
          <p className="text-[12px] font-medium text-[var(--primary)]">{phaseLabel}</p>
        ) : null}

        <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] pt-4">
          <Button variant="outline" onClick={onClose} disabled={mutation.isPending}>
            Cancel
          </Button>
          <Button type="submit" isLoading={mutation.isPending}>
            Upload & Attach
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function CompanyDocumentsTab({
  tenantId,
  companyId,
  canManageDocs,
  onCompanyStatsChanged,
}: {
  tenantId: string;
  companyId: string;
  canManageDocs: boolean;
  onCompanyStatsChanged: () => void;
}) {
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<{
    message: string;
    requestId?: string;
  } | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const docsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-company-docs", companyId, page, pageSize)
      : ["idle", "industryops-company-docs"],
    queryFn: () => listCompanyDocuments(companyId, { page, page_size: pageSize }),
    enabled: Boolean(tenantId && companyId),
  });

  async function handleDownload(doc: CompanyDocumentRecord) {
    setDownloadError(null);
    setDownloadingId(doc.id);
    try {
      const signed = await getCompanyDocumentDownloadUrl(companyId, doc.id);
      window.open(signed.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setDownloadError(
        toIndustryOpsFormError(err, "Unable to authorize private document download.")
      );
    } finally {
      setDownloadingId(null);
    }
  }

  const columns: DataTableColumn<CompanyDocumentRecord>[] = [
    {
      id: "title",
      header: "Document Title",
      cell: (row) => (
        <div>
          <p className="font-medium text-[var(--foreground)]">{row.title}</p>
          <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
            {row.original_filename || row.file_record_id}
          </p>
        </div>
      ),
    },
    {
      id: "status",
      header: "Security Scan",
      cell: (row) => (
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge variant={row.scan_status === "CLEAN" ? "success" : "warning"}>
            <ShieldCheck className="mr-1 size-3" aria-hidden="true" />
            {row.scan_status || "PENDING"}
          </Badge>
          <span className="font-mono text-[11px] text-[var(--muted-foreground)]">
            {formatBytes(row.size_bytes)}
          </span>
        </div>
      ),
    },
    {
      id: "uploader",
      header: "Uploaded By",
      cell: (row) => (
        <div>
          <p className="text-[13px] text-[var(--foreground)]">
            {row.uploaded_by_name || "Institutional Officer"}
          </p>
          <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
            {formatDateTimeShort(row.created_at)}
          </p>
        </div>
      ),
    },
    {
      id: "action",
      header: "Private Download",
      align: "right",
      cell: (row) => (
        <Button
          size="sm"
          variant="outline"
          disabled={downloadingId === row.id}
          onClick={() => void handleDownload(row)}
        >
          <Download className="size-3.5" aria-hidden="true" />
          <span>{downloadingId === row.id ? "Signing..." : "Download"}</span>
        </Button>
      ),
    },
  ];

  const docsError = docsQuery.error
    ? toIndustryOpsFormError(docsQuery.error, "Unable to load company documents.")
    : null;

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle as="h2">Private Partner Documents</CardTitle>
          <CardDescription>
            Authorized corporate briefs, registration letters, and attachments stored in
            private object storage (signed 60–300s download URLs).
          </CardDescription>
        </div>
        {canManageDocs ? (
          <Button onClick={() => setUploadOpen(true)}>
            <FileUp className="size-4" aria-hidden="true" />
            <span>Upload Document</span>
          </Button>
        ) : null}
      </CardHeader>

      <CardContent className="space-y-4">
        {notice ? (
          <div className="rounded-[var(--radius-md)] border border-[var(--success)] bg-[var(--success-subtle)] px-3 py-2 text-[13px] text-[var(--foreground)]">
            {notice}
          </div>
        ) : null}

        {downloadError ? (
          <ErrorState
            title="Download blocked"
            message={downloadError.message}
            requestId={downloadError.requestId}
          />
        ) : null}

        <DataTable
          columns={columns}
          rows={docsQuery.data?.results ?? []}
          getRowKey={(row) => row.id}
          isLoading={docsQuery.isLoading}
          error={docsError}
          onRetry={() => void docsQuery.refetch()}
          emptyTitle="No private documents attached"
          emptyDescription="Upload partner NDA briefs, accreditation decks, or authorization letters for scoped institutional reference."
          pagination={{
            page,
            pageSize,
            totalCount: docsQuery.data?.count ?? 0,
            onPageChange: setPage,
            onPageSizeChange: (next) => {
              setPageSize(next);
              setPage(1);
            },
          }}
        />
      </CardContent>

      <AttachCompanyDocumentDialog
        open={uploadOpen}
        onClose={() => setUploadOpen(false)}
        companyId={companyId}
        onAttached={(doc) => {
          setNotice(`Attached "${doc.title}" to partner documents.`);
          void queryClient.invalidateQueries({
            queryKey: tenantQueryKey(tenantId, "industryops-company-docs", companyId),
          });
          onCompanyStatsChanged();
        }}
      />
    </Card>
  );
}
