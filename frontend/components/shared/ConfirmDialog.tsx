"use client";

import { FormEvent, ReactNode, useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";

export interface ConfirmDialogProps {
  open: boolean;
  onClose: () => void;
  title: string;
  description: string;
  confirmLabel?: string;
  cancelLabel?: string;
  confirmVariant?: "primary" | "destructive";
  isPending?: boolean;
  requireReason?: boolean;
  reasonLabel?: string;
  reasonPlaceholder?: string;
  children?: ReactNode;
  onConfirm: (reason: string) => Promise<void> | void;
}

export function ConfirmDialog({
  open,
  onClose,
  title,
  description,
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  confirmVariant = "primary",
  isPending = false,
  requireReason = false,
  reasonLabel = "Audit Reason (min 3 characters)",
  reasonPlaceholder = "Document the administrative justification",
  children,
  onConfirm,
}: ConfirmDialogProps) {
  const [reason, setReason] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = reason.trim();
    if (requireReason && trimmed.length < 3) {
      setValidationError("An audit reason of at least 3 characters is required.");
      return;
    }
    setValidationError(null);
    try {
      await onConfirm(trimmed);
      setReason("");
    } catch {
      // Caller mutation handlers report request failures via inline/page banners.
    }
  };

  const handleClose = () => {
    setReason("");
    setValidationError(null);
    onClose();
  };

  return (
    <Dialog open={open} onClose={handleClose} title={title} description={description}>
      <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
        {children}
        {requireReason ? (
          <div className="space-y-1.5">
            <label
              htmlFor="confirm-dialog-reason"
              className="block text-[13px] font-medium text-[var(--foreground)]"
            >
              {reasonLabel}
            </label>
            <Input
              id="confirm-dialog-reason"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder={reasonPlaceholder}
              required
              minLength={3}
            />
          </div>
        ) : null}
        {validationError ? (
          <p role="alert" className="text-[12px] text-[var(--destructive)]">
            {validationError}
          </p>
        ) : null}
        <div className="flex items-center justify-end gap-2 pt-2">
          <Button
            type="button"
            variant="outline"
            onClick={handleClose}
            disabled={isPending}
          >
            {cancelLabel}
          </Button>
          <Button type="submit" variant={confirmVariant} isLoading={isPending}>
            {confirmLabel}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
