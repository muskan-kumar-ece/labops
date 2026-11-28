import { AlertTriangle } from "lucide-react";

import { Button } from "@/components/ui/button";

export interface ErrorStateProps {
  title?: string;
  message: string;
  requestId?: string;
  onRetry?: () => void;
}

export function ErrorState({
  title = "Unable to complete request",
  message,
  requestId,
  onRetry,
}: ErrorStateProps) {
  return (
    <div
      role="alert"
      className="rounded-[var(--radius-lg)] border border-[var(--destructive)] bg-[var(--destructive-subtle)] p-4 text-[var(--foreground)]"
    >
      <div className="flex items-start gap-3">
        <AlertTriangle
          className="mt-0.5 size-4 shrink-0 text-[var(--destructive)]"
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1">
          <h3 className="text-[14px] font-semibold text-[var(--destructive)]">{title}</h3>
          <p className="mt-1 text-[13px] leading-[18px] text-[var(--foreground)]">
            {message}
          </p>
          {requestId ? (
            <p className="mt-2 font-mono text-[12px] text-[var(--muted-foreground)]">
              request_id: {requestId}
            </p>
          ) : null}
          {onRetry ? (
            <Button onClick={onRetry} variant="outline" size="sm" className="mt-3">
              Retry
            </Button>
          ) : null}
        </div>
      </div>
    </div>
  );
}
