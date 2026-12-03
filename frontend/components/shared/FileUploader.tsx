"use client";

import {
  CheckCircle2,
  Download,
  FileUp,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { ChangeEvent, useId, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  DownloadUrlResponse,
  FileRecordItem,
  UploadUrlResponse,
} from "@/lib/types/phase3";

const EXT_TO_MIME: Record<string, string> = {
  ".pdf": "application/pdf",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".csv": "text/csv",
  ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  ".txt": "text/plain",
  ".json": "application/json",
  ".zip": "application/zip",
};

const BLOCKED_EXTENSIONS = new Set([
  ".svg",
  ".exe",
  ".dll",
  ".bat",
  ".cmd",
  ".ps1",
  ".sh",
  ".html",
  ".htm",
  ".js",
  ".mjs",
  ".php",
]);

export interface FileUploaderProps {
  module: "billing" | "labops" | "researchops" | "industryops" | "reports";
  resourceType: string;
  resourceId?: string | null;
  label?: string;
  helperText?: string;
  accept?: string;
  allowedExtensions?: string[];
  maxSizeBytes?: number;
  disabled?: boolean;
  onUploaded?: (record: FileRecordItem) => void;
}

export function FileUploader({
  module,
  resourceType,
  resourceId = null,
  label = "Upload Supporting Document",
  helperText = "PDF, PNG, or JPEG up to 10 MB (.svg, .exe, .html, .js rejected).",
  accept = ".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg",
  allowedExtensions = [".pdf", ".png", ".jpg", ".jpeg"],
  maxSizeBytes = 10 * 1024 * 1024,
  disabled = false,
  onUploaded,
}: FileUploaderProps) {
  const inputId = useId();
  const helperId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const [progress, setProgress] = useState<number>(0);
  const [phaseLabel, setPhaseLabel] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [uploadedRecord, setUploadedRecord] = useState<FileRecordItem | null>(null);

  const handleFileChange = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) {
      return;
    }
    setError(null);
    setUploadedRecord(null);

    const dotIdx = file.name.lastIndexOf(".");
    const ext = dotIdx >= 0 ? file.name.slice(dotIdx).toLowerCase() : "";
    if (!ext || BLOCKED_EXTENSIONS.has(ext) || !allowedExtensions.includes(ext)) {
      setError(
        `Unsupported or dangerous file type '${ext || "unknown"}'. Allowed: ${allowedExtensions.join(", ")}.`
      );
      return;
    }
    if (file.size <= 0 || file.size > maxSizeBytes) {
      setError(
        `File size must be between 1 byte and ${Math.round(maxSizeBytes / (1024 * 1024))} MB.`
      );
      return;
    }

    try {
      setProgress(20);
      setPhaseLabel("Requesting private upload slot...");
      const resolvedMime =
        file.type.trim() || EXT_TO_MIME[ext] || "application/octet-stream";
      const presigned = await apiFetch<UploadUrlResponse>("/documents/upload-url/", {
        method: "POST",
        body: {
          original_filename: file.name,
          mime_type: resolvedMime,
          size_bytes: file.size,
          module,
          resource_type: resourceType,
          resource_id: resourceId,
        },
      });

      setProgress(60);
      setPhaseLabel("Uploading encrypted object...");
      const putRes = await fetch(presigned.upload_url, {
        method: "PUT",
        headers: presigned.headers,
        body: file,
      });
      if (!putRes.ok) {
        throw new Error(`Object storage upload failed (${putRes.status}).`);
      }

      setProgress(88);
      setPhaseLabel("Verifying magic bytes & antivirus status...");
      const confirmed = await apiFetch<FileRecordItem>(
        `/documents/${presigned.file_record_id}/confirm/`,
        {
          method: "POST",
          body: {},
        }
      );
      setProgress(100);
      setPhaseLabel("Upload confirmed");
      setUploadedRecord(confirmed);
      onUploaded?.(confirmed);
    } catch (err) {
      setProgress(0);
      setPhaseLabel(null);
      if (err instanceof LabOpsClientError) {
        setError(`${err.message} (request_id: ${err.requestId})`);
      } else if (err instanceof Error) {
        setError(err.message);
      } else {
        setError("Document upload failed.");
      }
    }
  };

  const handleDownload = async () => {
    if (!uploadedRecord) {
      return;
    }
    try {
      const link = await apiFetch<DownloadUrlResponse>(
        `/documents/${uploadedRecord.id}/download-url/`
      );
      window.open(link.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setError(
        err instanceof LabOpsClientError
          ? err.message
          : "Unable to generate signed download URL."
      );
    }
  };

  return (
    <div className="space-y-2.5 rounded-[var(--radius-md)] border border-dashed border-[var(--border-strong)] bg-[var(--muted)]/35 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <label
            htmlFor={inputId}
            className="block text-[13px] font-medium text-[var(--foreground)]"
          >
            {label}
          </label>
          <p id={helperId} className="text-[12px] text-[var(--muted-foreground)]">
            {helperText}
          </p>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={disabled}
          onClick={() => inputRef.current?.click()}
        >
          <FileUp className="size-3.5" aria-hidden="true" />
          <span>Choose File</span>
        </Button>
        <input
          ref={inputRef}
          id={inputId}
          type="file"
          tabIndex={-1}
          accept={accept}
          aria-describedby={helperId}
          disabled={disabled}
          onChange={(e) => void handleFileChange(e)}
          className="sr-only"
        />
      </div>

      {progress > 0 && phaseLabel ? (
        <div className="space-y-1">
          <div className="flex items-center justify-between text-[11px] text-[var(--muted-foreground)]">
            <span>{phaseLabel}</span>
            <span className="tabular-nums">{progress}%</span>
          </div>
          <div
            role="progressbar"
            aria-label="Document upload progress"
            aria-valuenow={progress}
            aria-valuemin={0}
            aria-valuemax={100}
            className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--border)]"
          >
            <div
              className="h-full bg-[var(--primary)] transition-all duration-200"
              style={{ width: `${progress}%` }}
            />
          </div>
        </div>
      ) : null}

      {error ? (
        <p
          role="alert"
          className="flex items-center gap-1.5 text-[12px] text-[var(--destructive)]"
        >
          <XCircle className="size-3.5 shrink-0" aria-hidden="true" />
          <span>{error}</span>
        </p>
      ) : null}

      {uploadedRecord ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[12px]">
          <div className="flex flex-wrap items-center gap-2">
            <CheckCircle2 className="size-4 text-[var(--success)]" aria-hidden="true" />
            <span className="font-medium text-[var(--foreground)]">
              {uploadedRecord.original_filename}
            </span>
            {uploadedRecord.scan_status === "CLEAN" ? (
              <Badge variant="success">
                <ShieldCheck className="size-3" aria-hidden="true" />
                AV Clean
              </Badge>
            ) : uploadedRecord.scan_status === "SKIPPED" ? (
              <Badge variant="warning">
                <ShieldAlert className="size-3" aria-hidden="true" />
                AV Skipped (GOV-019)
              </Badge>
            ) : (
              <Badge variant="outline">{uploadedRecord.scan_status}</Badge>
            )}
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => void handleDownload()}
          >
            <Download className="size-3.5" aria-hidden="true" />
            <span>Preview</span>
          </Button>
        </div>
      ) : null}
    </div>
  );
}
