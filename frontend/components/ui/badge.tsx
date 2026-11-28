import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center gap-1.5 rounded-[var(--radius-sm)] px-2 py-0.5 text-[12px] font-medium tracking-[0.01em]",
  {
    variants: {
      variant: {
        neutral: "bg-[var(--muted)] text-[var(--foreground)]",
        success: "bg-[var(--success-subtle)] text-[var(--success)]",
        warning: "bg-[var(--warning-subtle)] text-[var(--warning)]",
        destructive: "bg-[var(--destructive-subtle)] text-[var(--destructive)]",
        info: "bg-[var(--info-subtle)] text-[var(--info)]",
        outline: "border border-[var(--border)] bg-transparent text-[var(--foreground)]",
        labops: "bg-[var(--module-labops-subtle)] text-[var(--module-labops)]",
        researchops:
          "bg-[var(--module-researchops-subtle)] text-[var(--module-researchops)]",
        industryops:
          "bg-[var(--module-industryops-subtle)] text-[var(--module-industryops)]",
      },
    },
    defaultVariants: {
      variant: "neutral",
    },
  }
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>, VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ variant }), className)} {...props} />;
}
