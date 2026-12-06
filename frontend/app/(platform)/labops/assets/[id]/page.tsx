"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  ArrowRightLeft,
  CalendarDays,
  ClipboardCheck,
  Download,
  Edit3,
  FileText,
  Printer,
  QrCode,
  RefreshCw,
  RotateCcw,
  ShieldOff,
  Trash2,
  Upload,
  UserCheck,
  Wrench,
} from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { FormEvent, useState } from "react";

import { AssetFormDialog } from "@/components/labops/AssetFormDialog";
import {
  AssetCustodianDialog,
  AssetDecommissionDialog,
  AssetQrRegenerateDialog,
  AssetReactivateDialog,
  AssetTransferDialog,
  AssetTransitionDialog,
} from "@/components/labops/AssetLifecycleDialogs";
import { QrStickerDialog } from "@/components/labops/QrLabelAndScanner";
import {
  AssetConditionBadge,
  AssetStatusBadge,
  formatLabopsTimestamp,
  formatPaiseCurrency,
} from "@/components/labops/StatusBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ConfirmDialog } from "@/components/shared/ConfirmDialog";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Tabs } from "@/components/ui/tabs";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  deleteDraftAsset,
  detachAssetDocument,
  getAsset,
  getAssetDocumentDownloadUrl,
  getAssetHistory,
  listAssetDocuments,
  uploadAndAttachAssetDocument,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import { AssetDocumentType } from "@/lib/types/labops";

export default function AssetDetailWorkbenchPage() {
  const params = useParams<{ id: string }>();
  const assetId = params.id;
  const router = useRouter();
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();

  const canUpdate = can("labops.assets.update");
  const canDecommission = can("labops.assets.decommission");
  const canDelete = can("labops.assets.delete");

  const [activeTab, setActiveTab] = useState<"history" | "documents">("history");
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<{
    message: string;
    requestId?: string;
  } | null>(null);

  const [editOpen, setEditOpen] = useState(false);
  const [transitionOpen, setTransitionOpen] = useState(false);
  const [decommissionOpen, setDecommissionOpen] = useState(false);
  const [reactivateOpen, setReactivateOpen] = useState(false);
  const [transferOpen, setTransferOpen] = useState(false);
  const [custodianOpen, setCustodianOpen] = useState(false);
  const [qrPrintOpen, setQrPrintOpen] = useState(false);
  const [qrRegenOpen, setQrRegenOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);

  // Asset document upload form
  const [docTitle, setDocTitle] = useState("");
  const [docType, setDocType] = useState<AssetDocumentType>("MANUAL");
  const [docFile, setDocFile] = useState<File | null>(null);

  const assetQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-asset-detail", assetId)
      : ["idle", "labops-asset-detail"],
    queryFn: () => getAsset(assetId),
    enabled: Boolean(tenantId && assetId),
  });

  const historyQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-asset-history", assetId)
      : ["idle", "labops-asset-history"],
    queryFn: () => getAssetHistory(assetId),
    enabled: Boolean(tenantId && assetId),
  });

  const docsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-asset-docs", assetId)
      : ["idle", "labops-asset-docs"],
    queryFn: () => listAssetDocuments(assetId),
    enabled: Boolean(tenantId && assetId),
  });

  function refreshAll(msg?: string) {
    if (msg) {
      setNotice(msg);
    }
    setActionError(null);
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-asset-detail", assetId),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-asset-history", assetId),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-asset-docs", assetId),
    });
    void queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "labops-assets"),
    });
  }

  const deleteMutation = useMutation({
    mutationFn: () => deleteDraftAsset(assetId, assetQuery.data?.updated_at ?? ""),
    onSuccess: () => {
      setDeleteOpen(false);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "labops-assets"),
      });
      router.push("/labops/assets");
    },
    onError: (err) => {
      setDeleteOpen(false);
      setActionError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to delete draft asset." }
      );
    },
  });

  const attachDocMutation = useMutation({
    mutationFn: async () => {
      if (!docFile) {
        throw new Error("Please select a document file.");
      }
      const resolvedMime = docFile.type.trim() || "application/pdf";
      return uploadAndAttachAssetDocument({
        assetId,
        file: docFile,
        mimeType: resolvedMime,
        documentType: docType,
        title: docTitle.trim() || docFile.name,
      });
    },
    onSuccess: () => {
      setDocTitle("");
      setDocFile(null);
      refreshAll("Supporting document uploaded and linked to asset.");
    },
    onError: (err) => {
      setActionError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : {
              message: err instanceof Error ? err.message : "Failed to upload document.",
            }
      );
    },
  });

  const detachDocMutation = useMutation({
    mutationFn: (documentId: string) => detachAssetDocument(assetId, documentId),
    onSuccess: () => refreshAll("Document detached from asset."),
    onError: (err) => {
      setActionError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to detach document." }
      );
    },
  });

  async function handleDownloadDocument(documentId: string) {
    try {
      const res = await getAssetDocumentDownloadUrl(assetId, documentId);
      window.open(res.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      setActionError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to issue scoped document download link." }
      );
    }
  }

  if (assetQuery.error) {
    const err = assetQuery.error;
    return (
      <div className="space-y-4">
        <Link
          href="/labops/assets"
          className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
        >
          <ArrowLeft className="size-4" aria-hidden="true" />
          <span>Back to Assets</span>
        </Link>
        <ErrorState
          title="Unable to load equipment asset"
          message={err instanceof LabOpsClientError ? err.message : "Asset unavailable."}
          requestId={err instanceof LabOpsClientError ? err.requestId : undefined}
          onRetry={() => void assetQuery.refetch()}
        />
      </div>
    );
  }

  const asset = assetQuery.data;
  const isDisposed = asset?.operational_status === "DISPOSED";
  const isDecommissioned = asset?.operational_status === "DECOMMISSIONED";
  const isRetired = isDisposed || isDecommissioned;
  const history = historyQuery.data;
  const documents = docsQuery.data?.results ?? [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Link
            href="/labops/assets"
            className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[var(--primary)] hover:underline"
          >
            <ArrowLeft className="size-4" aria-hidden="true" />
            <span>Equipment &amp; Assets</span>
          </Link>
          <div className="mt-2 flex flex-wrap items-center gap-2.5">
            <h1 className="text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
              {asset ? `${asset.asset_code} — ${asset.name}` : "Loading asset..."}
            </h1>
            {asset ? <AssetStatusBadge status={asset.operational_status} /> : null}
            {asset ? <AssetConditionBadge condition={asset.condition} /> : null}
          </div>
          {asset ? (
            <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
              <Link
                href={`/labops/laboratories/${asset.laboratory_id}`}
                className="font-medium text-[var(--primary)] hover:underline"
              >
                {asset.laboratory_code} — {asset.laboratory_name}
              </Link>{" "}
              · {asset.category_name}
            </p>
          ) : null}
        </div>

        {asset ? (
          <div className="flex flex-wrap items-center gap-2">
            {!isRetired &&
            asset.effective_is_bookable &&
            can("labops.bookings.request") ? (
              <Link
                href={`/labops/bookings?new=1&resource_type=ASSET&asset_id=${asset.id}`}
                className="inline-flex h-9 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[13px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
              >
                <CalendarDays className="size-4" aria-hidden="true" />
                <span>Book Equipment</span>
              </Link>
            ) : null}
            {!isRetired && can("labops.maintenance.create") ? (
              <Link
                href={`/labops/maintenance?asset_id=${asset.id}&new=1`}
                className="inline-flex h-9 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[13px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
              >
                <Wrench className="size-4" aria-hidden="true" />
                <span>Report Maintenance</span>
              </Link>
            ) : null}
            {can("labops.assets.view") || can("labops.calibration.manage") ? (
              <Link
                href={`/labops/calibration?asset_id=${asset.id}`}
                className="inline-flex h-9 items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-3 text-[13px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
              >
                <ClipboardCheck className="size-4" aria-hidden="true" />
                <span>Calibration</span>
              </Link>
            ) : null}
            <Button type="button" variant="outline" onClick={() => setQrPrintOpen(true)}>
              <Printer className="size-4" aria-hidden="true" />
              <span>QR Sticker</span>
            </Button>
            {canUpdate && !isDisposed ? (
              <>
                <Button type="button" variant="outline" onClick={() => setEditOpen(true)}>
                  <Edit3 className="size-4" aria-hidden="true" />
                  <span>Edit</span>
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setQrRegenOpen(true)}
                >
                  <QrCode className="size-4" aria-hidden="true" />
                  <span>Rotate QR</span>
                </Button>
              </>
            ) : null}
            {canUpdate && !isRetired ? (
              <>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setTransitionOpen(true)}
                >
                  <RefreshCw className="size-4" aria-hidden="true" />
                  <span>Status</span>
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setTransferOpen(true)}
                >
                  <ArrowRightLeft className="size-4" aria-hidden="true" />
                  <span>Transfer</span>
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setCustodianOpen(true)}
                >
                  <UserCheck className="size-4" aria-hidden="true" />
                  <span>{asset.active_assignment ? "Unassign" : "Assign"}</span>
                </Button>
              </>
            ) : null}
            {canDecommission && !isDisposed ? (
              <Button
                type="button"
                variant="outline"
                onClick={() => setDecommissionOpen(true)}
              >
                <ShieldOff className="size-4" aria-hidden="true" />
                <span>{isDecommissioned ? "Dispose" : "Decommission / Dispose"}</span>
              </Button>
            ) : null}
            {canDecommission && isDecommissioned ? (
              <Button type="button" onClick={() => setReactivateOpen(true)}>
                <RotateCcw className="size-4" aria-hidden="true" />
                <span>Reactivate</span>
              </Button>
            ) : null}
            {canDelete ? (
              <Button
                type="button"
                variant="destructive"
                onClick={() => setDeleteOpen(true)}
              >
                <Trash2 className="size-4" aria-hidden="true" />
                <span>Delete Draft</span>
              </Button>
            ) : null}
          </div>
        ) : null}
      </div>

      {notice ? (
        <div
          role="status"
          className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--success-subtle)] px-4 py-3 text-[13px] font-medium text-[var(--success)]"
        >
          {notice}
        </div>
      ) : null}

      {actionError ? (
        <ErrorState
          title="Asset operation blocked"
          message={actionError.message}
          requestId={actionError.requestId}
        />
      ) : null}

      {asset ? (
        <Card>
          <CardHeader>
            <CardTitle className="text-[15px]">
              Equipment Specifications &amp; Provenance
            </CardTitle>
          </CardHeader>
          <CardContent className="grid gap-4 text-[13px] sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <p className="text-[var(--muted-foreground)]">Manufacturer / Model</p>
              <p className="mt-0.5 font-medium">
                {[asset.manufacturer, asset.model_number].filter(Boolean).join(" ") ||
                  "—"}
              </p>
            </div>
            <div>
              <p className="text-[var(--muted-foreground)]">Serial Number</p>
              <p className="mt-0.5 font-mono">{asset.serial_number || "—"}</p>
            </div>
            <div>
              <p className="text-[var(--muted-foreground)]">Supplier</p>
              <p className="mt-0.5 font-medium">{asset.supplier_name || "—"}</p>
            </div>
            <div>
              <p className="text-[var(--muted-foreground)]">Purchase Cost</p>
              <p className="mt-0.5 font-medium tabular-nums">
                {formatPaiseCurrency(asset.purchase_cost_paise)}
              </p>
            </div>
            <div>
              <p className="text-[var(--muted-foreground)]">Opaque QR Identifier</p>
              <code className="mt-0.5 block break-all font-mono text-[12px]">
                {asset.qr_identifier}
              </code>
            </div>
            <div>
              <p className="text-[var(--muted-foreground)]">Effective Bookability</p>
              <Badge
                variant={asset.effective_is_bookable ? "success" : "neutral"}
                className="mt-1"
              >
                {asset.effective_is_bookable
                  ? "Bookable"
                  : asset.booking_mode === "FOLLOW_LAB_LOCK"
                    ? "Locked / Follows Lab"
                    : "Unavailable"}
              </Badge>
            </div>
            <div>
              <p className="text-[var(--muted-foreground)]">Active Custodian</p>
              <p className="mt-0.5 font-mono text-[12px]">
                {asset.active_assignment
                  ? asset.active_assignment.assignee_membership_id
                  : "Unassigned"}
              </p>
            </div>
            <div>
              <p className="text-[var(--muted-foreground)]">Last Updated</p>
              <p className="mt-0.5 font-medium">
                {formatLabopsTimestamp(asset.updated_at)}
              </p>
            </div>
            {asset.specifications ? (
              <div className="sm:col-span-2 lg:col-span-4">
                <p className="text-[var(--muted-foreground)]">Specifications</p>
                <p className="mt-0.5 whitespace-pre-wrap">{asset.specifications}</p>
              </div>
            ) : null}
          </CardContent>
        </Card>
      ) : null}

      <Tabs
        tabs={[
          {
            id: "history",
            label: "Lifecycle & Transfer History",
            count:
              (history?.status_history.length ?? 0) +
              (history?.transfers.length ?? 0) +
              (history?.assignments.length ?? 0),
          },
          { id: "documents", label: "Scoped Documents", count: documents.length },
        ]}
        activeTab={activeTab}
        onChange={(id) => setActiveTab(id as "history" | "documents")}
      />

      {activeTab === "history" ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle className="text-[15px]">
                Status &amp; Condition Transitions
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              {history?.status_history.length ? (
                history.status_history.map((h) => (
                  <div
                    key={h.id}
                    className="rounded-[var(--radius-md)] border border-[var(--border)] p-3 text-[13px]"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-medium">
                        {h.from_status ?? "INIT"} &rarr; {h.to_status}
                      </span>
                      <span className="text-[12px] text-[var(--muted-foreground)]">
                        {formatLabopsTimestamp(h.changed_at)}
                      </span>
                    </div>
                    {h.from_condition || h.to_condition ? (
                      <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
                        Condition: {h.from_condition ?? "—"} &rarr;{" "}
                        {h.to_condition ?? "—"}
                      </p>
                    ) : null}
                    <p className="mt-1 text-[var(--foreground)]">{h.reason}</p>
                  </div>
                ))
              ) : (
                <p className="text-[13px] text-[var(--muted-foreground)]">
                  No status or condition transitions yet. Unused drafts remain eligible
                  for deletion.
                </p>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="text-[15px]">Transfers &amp; Custodian Log</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              {history?.transfers.map((tr) => (
                <div
                  key={tr.id}
                  className="rounded-[var(--radius-md)] border border-[var(--border)] p-3 text-[13px]"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-medium">Atomic Laboratory Transfer</span>
                    <span className="text-[12px] text-[var(--muted-foreground)]">
                      {formatLabopsTimestamp(tr.transferred_at)}
                    </span>
                  </div>
                  <p className="mt-1 font-mono text-[11px] text-[var(--muted-foreground)]">
                    {tr.from_laboratory_id} &rarr; {tr.to_laboratory_id}
                  </p>
                  <p className="mt-1">{tr.reason}</p>
                </div>
              ))}
              {history?.assignments.map((asgn) => (
                <div
                  key={asgn.id}
                  className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/30 p-3 text-[13px]"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-medium">Custodian Assignment</span>
                    <Badge variant={asgn.unassigned_at ? "neutral" : "success"}>
                      {asgn.unassigned_at ? "Closed" : "Active"}
                    </Badge>
                  </div>
                  <p className="mt-1 font-mono text-[11px] text-[var(--muted-foreground)]">
                    Member: {asgn.assignee_membership_id}
                  </p>
                  {asgn.notes ? <p className="mt-1">{asgn.notes}</p> : null}
                </div>
              ))}
              {!history?.transfers.length && !history?.assignments.length ? (
                <p className="text-[13px] text-[var(--muted-foreground)]">
                  No laboratory transfers or custodian assignments recorded.
                </p>
              ) : null}
            </CardContent>
          </Card>
        </div>
      ) : (
        <div className="space-y-4">
          {canUpdate && !isDisposed ? (
            <Card>
              <CardHeader>
                <CardTitle className="text-[15px]">
                  Attach Scoped Equipment Document
                </CardTitle>
              </CardHeader>
              <CardContent>
                <form
                  onSubmit={(e: FormEvent) => {
                    e.preventDefault();
                    attachDocMutation.mutate();
                  }}
                  className="grid gap-3 sm:grid-cols-4"
                >
                  <Input
                    aria-label="Document title"
                    required
                    placeholder="User Manual PDF"
                    value={docTitle}
                    onChange={(e) => setDocTitle(e.target.value)}
                  />
                  <Select
                    aria-label="Document classification"
                    value={docType}
                    onChange={(e) => setDocType(e.target.value as AssetDocumentType)}
                  >
                    <option value="MANUAL">Manual</option>
                    <option value="INVOICE">Invoice</option>
                    <option value="WARRANTY">Warranty</option>
                    <option value="DATASHEET">Datasheet</option>
                    <option value="PHOTO">Photo</option>
                    <option value="OTHER">Other</option>
                  </Select>
                  <Input
                    aria-label="Select file to upload"
                    type="file"
                    required
                    accept=".pdf,.png,.jpg,.jpeg,.webp,.docx,.xlsx"
                    onChange={(e) => setDocFile(e.target.files?.[0] ?? null)}
                  />
                  <Button
                    type="submit"
                    isLoading={attachDocMutation.isPending}
                    className="min-h-10"
                  >
                    <Upload className="size-4" aria-hidden="true" />
                    <span>Upload &amp; Attach</span>
                  </Button>
                </form>
              </CardContent>
            </Card>
          ) : null}

          <Card>
            <CardHeader>
              <CardTitle className="text-[15px]">Linked Files</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2.5">
              {documents.length ? (
                documents.map((d) => (
                  <div
                    key={d.id}
                    className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--border)] p-3"
                  >
                    <div className="flex items-start gap-2.5">
                      <FileText
                        className="mt-0.5 size-4 text-[var(--primary)]"
                        aria-hidden="true"
                      />
                      <div>
                        <p className="text-[14px] font-medium">{d.title}</p>
                        <p className="text-[12px] text-[var(--muted-foreground)]">
                          {d.document_type} · {d.original_filename} · {d.size_bytes} bytes
                          · {d.upload_status}
                        </p>
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => void handleDownloadDocument(d.id)}
                      >
                        <Download className="size-3.5" aria-hidden="true" />
                        <span>Download</span>
                      </Button>
                      {canUpdate && !isDisposed ? (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          aria-label={`Detach ${d.title}`}
                          onClick={() => detachDocMutation.mutate(d.id)}
                        >
                          <Trash2
                            className="size-3.5 text-[var(--destructive)]"
                            aria-hidden="true"
                          />
                        </Button>
                      ) : null}
                    </div>
                  </div>
                ))
              ) : (
                <p className="text-[13px] text-[var(--muted-foreground)]">
                  No documents linked to this equipment yet.
                </p>
              )}
            </CardContent>
          </Card>
        </div>
      )}

      {editOpen && asset ? (
        <AssetFormDialog
          key={asset.updated_at}
          open={editOpen}
          onClose={() => setEditOpen(false)}
          editing={asset}
          onRefreshStale={() => {
            setEditOpen(false);
            void assetQuery.refetch();
          }}
          onSuccess={(_, impacted) => {
            setEditOpen(false);
            refreshAll(
              impacted && impacted > 0
                ? `Asset updated. ${impacted} upcoming booking(s) flagged.`
                : "Asset updated."
            );
          }}
        />
      ) : null}

      {transitionOpen && asset ? (
        <AssetTransitionDialog
          open={transitionOpen}
          onClose={() => setTransitionOpen(false)}
          asset={asset}
          onRefreshStale={() => {
            setTransitionOpen(false);
            void assetQuery.refetch();
          }}
          onCompleted={(msg) => {
            setTransitionOpen(false);
            refreshAll(msg);
          }}
        />
      ) : null}

      {decommissionOpen && asset ? (
        <AssetDecommissionDialog
          open={decommissionOpen}
          onClose={() => setDecommissionOpen(false)}
          asset={asset}
          onRefreshStale={() => {
            setDecommissionOpen(false);
            void assetQuery.refetch();
          }}
          onCompleted={(msg) => {
            setDecommissionOpen(false);
            refreshAll(msg);
          }}
        />
      ) : null}

      {reactivateOpen && asset ? (
        <AssetReactivateDialog
          open={reactivateOpen}
          onClose={() => setReactivateOpen(false)}
          asset={asset}
          onRefreshStale={() => {
            setReactivateOpen(false);
            void assetQuery.refetch();
          }}
          onCompleted={(msg) => {
            setReactivateOpen(false);
            refreshAll(msg);
          }}
        />
      ) : null}

      {transferOpen && asset ? (
        <AssetTransferDialog
          open={transferOpen}
          onClose={() => setTransferOpen(false)}
          asset={asset}
          onRefreshStale={() => {
            setTransferOpen(false);
            void assetQuery.refetch();
          }}
          onCompleted={(msg) => {
            setTransferOpen(false);
            refreshAll(msg);
          }}
        />
      ) : null}

      {custodianOpen && asset ? (
        <AssetCustodianDialog
          open={custodianOpen}
          onClose={() => setCustodianOpen(false)}
          asset={asset}
          onRefreshStale={() => {
            setCustodianOpen(false);
            void assetQuery.refetch();
          }}
          onCompleted={(msg) => {
            setCustodianOpen(false);
            refreshAll(msg);
          }}
        />
      ) : null}

      {qrPrintOpen && asset ? (
        <QrStickerDialog
          open={qrPrintOpen}
          onClose={() => setQrPrintOpen(false)}
          asset={asset}
        />
      ) : null}

      {qrRegenOpen && asset ? (
        <AssetQrRegenerateDialog
          open={qrRegenOpen}
          onClose={() => setQrRegenOpen(false)}
          asset={asset}
          onRefreshStale={() => {
            setQrRegenOpen(false);
            void assetQuery.refetch();
          }}
          onCompleted={(msg) => {
            setQrRegenOpen(false);
            refreshAll(msg);
          }}
        />
      ) : null}

      <ConfirmDialog
        open={deleteOpen}
        onClose={() => setDeleteOpen(false)}
        title="Delete Draft Asset"
        description="Draft hard-deletion succeeds ONLY if zero operational history (status transitions, transfers, custodians, maintenance, calibration, purchases, or bookings) exists."
        confirmLabel="Permanently Delete Draft"
        confirmVariant="destructive"
        isPending={deleteMutation.isPending}
        onConfirm={() => {
          deleteMutation.mutate();
        }}
      />
    </div>
  );
}
