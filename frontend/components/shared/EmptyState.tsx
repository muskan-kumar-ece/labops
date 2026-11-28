import { ReactNode } from "react";
import { Inbox } from "lucide-react";

import { Button } from "@/components/ui/button";

export interface EmptyStateProps {
  title: string;
  description: string;
  actionLabel?: string;
  onAction?: () => void;
  icon?: ReactNode;
}

export function EmptyState({
  title,
  description,
  actionLabel,
  onAction,
  icon,
}: EmptyStateProps) {
  return (
    <div className="flex flex-col items-center justify-center rounded-[var(--radius-lg)] border border-dashed border-[var(--border)] bg-[var(--card)] px-6 py-10 text-center">
      <div className="mb-3 flex size-10 items-center justify-center rounded-full bg-[var(--muted)] text-[var(--muted-foreground)]">
        {icon ?? <Inbox className="size-5" aria-hidden="true" />}
      </div>
      <h3 className="text-[15px] font-semibold text-[var(--foreground)]">{title}</h3>
      <p className="mt-1 max-w-[46ch] text-[13px] leading-[18px] text-[var(--muted-foreground)]">
        {description}
      </p>
      {actionLabel && onAction ? (
        <Button onClick={onAction} variant="primary" size="sm" className="mt-4">
          {actionLabel}
        </Button>
      ) : null}
    </div>
  );
}
