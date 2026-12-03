"use client";

import { useMutation } from "@tanstack/react-query";
import { ArrowRight, QrCode, Wrench } from "lucide-react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";

import { AssetConditionBadge, AssetStatusBadge } from "@/components/labops/StatusBadges";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { LabOpsClientError } from "@/lib/api/errors";
import { resolveAssetQr } from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import { AssetRecord } from "@/lib/types/labops";

const DynamicQrScanner = dynamic(
  () =>
    import("@/components/labops/QrLabelAndScanner").then((mod) => mod.QrScannerWidget),
  {
    ssr: false,
    loading: () => (
      <div className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-6 text-[13px] text-[var(--muted-foreground)]">
        Loading cross-browser camera scanner...
      </div>
    ),
  }
);

function AssetQrScanContent() {
  const { can } = useAuth();
  const searchParams = useSearchParams();
  const initialCode = searchParams.get("code") ?? searchParams.get("qr") ?? "";
  const autoResolvedRef = useRef<string | null>(null);

  const [resolvedAsset, setResolvedAsset] = useState<AssetRecord | null>(null);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  const resolveMutation = useMutation({
    mutationFn: (code: string) => resolveAssetQr(code),
    onSuccess: (asset) => {
      setError(null);
      setResolvedAsset(asset);
    },
    onError: (err) => {
      setResolvedAsset(null);
      if (err instanceof LabOpsClientError) {
        setError({ message: err.message, requestId: err.requestId });
      } else {
        setError({ message: "Unable to resolve scanned code." });
      }
    },
  });

  useEffect(() => {
    const trimmed = initialCode.trim();
    if (trimmed && autoResolvedRef.current !== trimmed) {
      autoResolvedRef.current = trimmed;
      resolveMutation.mutate(trimmed);
    }
  }, [initialCode, resolveMutation]);

  return (
    <div className="space-y-6">
      <div>
        <Badge variant="labops">Asset Identification &amp; QR</Badge>
        <h1 className="mt-2 text-[22px] font-semibold tracking-[-0.02em] text-[var(--foreground)]">
          QR Sticker Verification &amp; Scanner
        </h1>
        <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
          Scan an equipment QR sticker with any modern browser camera or enter the QR
          identifier / asset code manually. Access remains constrained by tenant and
          department scope.
        </p>
      </div>

      <DynamicQrScanner
        key={initialCode || "qr-scanner"}
        initialCode={initialCode}
        isResolving={resolveMutation.isPending}
        onResolveCode={(code) => resolveMutation.mutate(code)}
      />

      {error ? (
        <ErrorState
          title="Asset lookup failed"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      {resolvedAsset ? (
        <Card>
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <QrCode
                  className="size-4 text-[var(--module-labops)]"
                  aria-hidden="true"
                />
                <span className="font-mono text-[13px] font-semibold">
                  {resolvedAsset.asset_code}
                </span>
                <AssetStatusBadge status={resolvedAsset.operational_status} />
                <AssetConditionBadge condition={resolvedAsset.condition} />
              </div>
              <CardTitle className="mt-1 text-[18px]">{resolvedAsset.name}</CardTitle>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {can("labops.maintenance.create") &&
              !["DECOMMISSIONED", "DISPOSED"].includes(
                resolvedAsset.operational_status
              ) ? (
                <Link
                  href={`/labops/maintenance?asset_id=${resolvedAsset.id}&new=1`}
                  className="inline-flex h-10 items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-4 text-[14px] font-medium text-[var(--foreground)] hover:bg-[var(--muted)]"
                >
                  <Wrench className="size-4" aria-hidden="true" />
                  <span>Report Maintenance</span>
                </Link>
              ) : null}
              <Link
                href={`/labops/assets/${resolvedAsset.id}`}
                className="inline-flex h-10 items-center gap-2 rounded-[var(--radius-md)] bg-[var(--primary)] px-4 text-[14px] font-medium text-[var(--primary-foreground)] hover:opacity-90"
              >
                <span>Open Asset Workbench</span>
                <ArrowRight className="size-4" aria-hidden="true" />
              </Link>
            </div>
          </CardHeader>
          <CardContent className="grid gap-3 text-[13px] sm:grid-cols-3">
            <div>
              <p className="text-[var(--muted-foreground)]">Laboratory</p>
              <Link
                href={`/labops/laboratories/${resolvedAsset.laboratory_id}`}
                className="font-medium text-[var(--primary)] hover:underline"
              >
                {resolvedAsset.laboratory_code} — {resolvedAsset.laboratory_name}
              </Link>
            </div>
            <div>
              <p className="text-[var(--muted-foreground)]">Category</p>
              <p className="font-medium">{resolvedAsset.category_name || "—"}</p>
            </div>
            <div>
              <p className="text-[var(--muted-foreground)]">Booking Availability</p>
              <Badge
                variant={resolvedAsset.effective_is_bookable ? "success" : "neutral"}
              >
                {resolvedAsset.effective_is_bookable ? "Available" : "Locked / Retired"}
              </Badge>
            </div>
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}

export default function AssetQrScanPage() {
  return (
    <Suspense
      fallback={
        <div className="p-6 text-[13px] text-[var(--muted-foreground)]">
          Loading QR scanner workspace...
        </div>
      }
    >
      <AssetQrScanContent />
    </Suspense>
  );
}
