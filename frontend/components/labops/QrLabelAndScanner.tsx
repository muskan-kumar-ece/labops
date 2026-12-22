"use client";

import { Camera, CameraOff, Printer, QrCode, Search } from "lucide-react";
import { FormEvent, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { AssetRecord } from "@/lib/types/labops";

export function QrStickerDialog({
  open,
  onClose,
  asset,
}: {
  open: boolean;
  onClose: () => void;
  asset: AssetRecord;
}) {
  const safeSvgDataUri =
    asset.qr_svg && asset.qr_svg.trim().startsWith("<svg")
      ? `data:image/svg+xml;utf8,${encodeURIComponent(asset.qr_svg)}`
      : null;

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Printable Asset QR Sticker"
      description="Affix to the equipment chassis for mobile verification and maintenance triage."
      className="max-w-md"
    >
      <div className="space-y-4">
        <div
          id="labops-printable-qr-card"
          className="flex flex-col items-center rounded-[var(--radius-lg)] border border-[var(--border-strong)] bg-white p-5 text-slate-900"
        >
          <p className="font-mono text-[12px] font-semibold tracking-wider text-slate-600">
            {asset.asset_code}
          </p>
          <p className="mt-0.5 text-center text-[15px] font-semibold">{asset.name}</p>
          <p className="text-[12px] text-slate-600">
            {asset.laboratory_code} — {asset.laboratory_name}
          </p>
          <div className="my-4 rounded border border-slate-200 bg-white p-3">
            {safeSvgDataUri ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={safeSvgDataUri}
                alt={`QR sticker for ${asset.asset_code}`}
                className="size-44 object-contain"
              />
            ) : (
              <div className="flex size-44 flex-col items-center justify-center gap-2 text-slate-500">
                <QrCode className="size-12" aria-hidden="true" />
                <span className="text-[11px]">QR SVG unavailable</span>
              </div>
            )}
          </div>
          <code className="break-all rounded bg-slate-100 px-2 py-1 font-mono text-[11px] text-slate-700">
            {asset.qr_identifier}
          </code>
        </div>

        <div className="flex items-center justify-end gap-2 print:hidden">
          <Button type="button" variant="outline" onClick={onClose}>
            Close
          </Button>
          <Button type="button" onClick={() => window.print()}>
            <Printer className="size-4" aria-hidden="true" />
            <span>Print Label</span>
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

export interface QrScannerWidgetProps {
  onResolveCode: (code: string) => void;
  isResolving?: boolean;
  initialCode?: string;
}

export function QrScannerWidget({
  onResolveCode,
  isResolving = false,
  initialCode = "",
}: QrScannerWidgetProps) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const stopControlsRef = useRef<{ stop: () => void } | null>(null);
  const isMountedRef = useRef(true);
  const scanCancelledRef = useRef(false);

  const [manualCode, setManualCode] = useState(initialCode);
  const [cameraActive, setCameraActive] = useState(false);
  const [cameraStatus, setCameraStatus] = useState<string>(
    "Start your device camera or type an opaque QR token / asset code below."
  );

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      scanCancelledRef.current = true;
      try {
        stopControlsRef.current?.stop();
      } catch {
        // Ignore teardown errors if stream already stopped.
      }
      stopControlsRef.current = null;
    };
  }, []);

  function stopCamera() {
    scanCancelledRef.current = true;
    try {
      stopControlsRef.current?.stop();
    } catch {
      // Ignore cleanup errors.
    }
    stopControlsRef.current = null;
    setCameraActive(false);
    setCameraStatus("Camera paused. Use Start Camera or manual entry below.");
  }

  async function startCamera() {
    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices ||
      typeof navigator.mediaDevices.getUserMedia !== "function"
    ) {
      setCameraStatus(
        "Camera streaming is unavailable in this browser context. Use manual lookup below."
      );
      setCameraActive(false);
      return;
    }

    scanCancelledRef.current = false;
    setCameraStatus("Initializing cross-browser camera QR decoder...");
    setCameraActive(true);
    try {
      const zxing = await import("@zxing/browser");
      if (!isMountedRef.current || scanCancelledRef.current || !videoRef.current) {
        if (isMountedRef.current) {
          setCameraActive(false);
        }
        return;
      }
      const reader = new zxing.BrowserQRCodeReader();
      const controls = await reader.decodeFromVideoDevice(
        undefined,
        videoRef.current,
        (result) => {
          if (!isMountedRef.current || scanCancelledRef.current) {
            return;
          }
          const decoded = result?.getText()?.trim();
          if (decoded) {
            setManualCode(decoded);
            onResolveCode(decoded);
            try {
              controls.stop();
            } catch {
              // Ignore stop errors.
            }
            stopControlsRef.current = null;
            setCameraActive(false);
            setCameraStatus(`Scanned code: ${decoded}`);
          }
        }
      );
      if (!isMountedRef.current || scanCancelledRef.current) {
        try {
          controls.stop();
        } catch {
          // Ignore teardown errors if cancelled during async init.
        }
        if (isMountedRef.current) {
          setCameraActive(false);
        }
        return;
      }
      stopControlsRef.current = controls;
      setCameraStatus("Point camera directly at an equipment QR sticker.");
    } catch {
      if (!isMountedRef.current || scanCancelledRef.current) {
        return;
      }
      setCameraActive(false);
      setCameraStatus(
        "Camera permission denied or no camera device detected. Manual lookup remains ready below."
      );
    }
  }

  function handleManualSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const cleaned = manualCode.trim();
    if (!cleaned) {
      return;
    }
    onResolveCode(cleaned);
  }

  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <div className="space-y-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-5 shadow-[var(--shadow-sm)]">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-[15px] font-semibold text-[var(--foreground)]">
              Live Camera Scanner
            </h2>
            <p className="text-[12px] text-[var(--muted-foreground)]">
              Works across Chromium, Firefox, and Safari using local WebRTC decoding.
            </p>
          </div>
          {cameraActive ? (
            <Button
              type="button"
              variant="outline"
              onClick={stopCamera}
              className="min-h-11"
            >
              <CameraOff className="size-4" aria-hidden="true" />
              <span>Stop Camera</span>
            </Button>
          ) : (
            <Button type="button" onClick={() => void startCamera()} className="min-h-11">
              <Camera className="size-4" aria-hidden="true" />
              <span>Start Camera</span>
            </Button>
          )}
        </div>

        <div className="relative flex aspect-video items-center justify-center overflow-hidden rounded-[var(--radius-md)] border border-[var(--border)] bg-slate-950">
          <video
            ref={videoRef}
            muted
            playsInline
            aria-label="Live QR camera preview"
            className={cameraActive ? "size-full object-cover" : "hidden"}
          />
          {!cameraActive ? (
            <div className="flex flex-col items-center gap-2 px-4 text-center text-slate-300">
              <QrCode className="size-10 text-teal-400" aria-hidden="true" />
              <p className="text-[13px]">Camera preview standby</p>
            </div>
          ) : null}
        </div>
        <p
          role="status"
          aria-live="polite"
          className="text-[12px] text-[var(--muted-foreground)]"
        >
          {cameraStatus}
        </p>
      </div>

      <form
        onSubmit={handleManualSubmit}
        className="flex flex-col justify-between space-y-4 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--card)] p-5 shadow-[var(--shadow-sm)]"
      >
        <div className="space-y-3">
          <div>
            <h2 className="text-[15px] font-semibold text-[var(--foreground)]">
              Manual QR Token or Asset Code Lookup
            </h2>
            <p className="text-[12px] text-[var(--muted-foreground)]">
              Enter or paste a printed <code className="font-mono">/q/LABOPS-QR-...</code>{" "}
              scan URL, the QR identifier (
              <code className="font-mono">LABOPS-QR-...</code>), or the asset code (
              <code className="font-mono">AST-001</code>).
            </p>
          </div>
          <div className="space-y-1.5">
            <label
              htmlFor="manual-qr-code-input"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              QR Identifier, Scan URL, or Asset Code
            </label>
            <Input
              id="manual-qr-code-input"
              variant="monospace"
              required
              placeholder="/q/LABOPS-QR-... or AST-SPEC-001"
              value={manualCode}
              onChange={(e) => setManualCode(e.target.value)}
            />
          </div>
        </div>
        <Button type="submit" isLoading={isResolving} className="min-h-11 w-full">
          <Search className="size-4" aria-hidden="true" />
          <span>Resolve Asset</span>
        </Button>
      </form>
    </div>
  );
}
