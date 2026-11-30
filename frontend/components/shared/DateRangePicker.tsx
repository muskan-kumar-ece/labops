"use client";

import { Calendar, X } from "lucide-react";
import { useId } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export interface DateRangeValue {
  from: string;
  to: string;
}

export interface DateRangePickerProps {
  value: DateRangeValue;
  onChange: (next: DateRangeValue) => void;
  fromLabel?: string;
  toLabel?: string;
}

export function DateRangePicker({
  value,
  onChange,
  fromLabel = "From Date",
  toLabel = "To Date",
}: DateRangePickerProps) {
  const fromId = useId();
  const toId = useId();
  const invalidOrder = Boolean(value.from && value.to && value.from > value.to);

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex flex-wrap items-end gap-2">
        <div className="space-y-1">
          <label
            htmlFor={fromId}
            className="flex items-center gap-1 text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
          >
            <Calendar className="size-3" aria-hidden="true" />
            <span>{fromLabel}</span>
          </label>
          <Input
            id={fromId}
            type="date"
            value={value.from}
            onChange={(e) => onChange({ ...value, from: e.target.value })}
            className="w-40"
          />
        </div>
        <div className="space-y-1">
          <label
            htmlFor={toId}
            className="flex items-center gap-1 text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted-foreground)]"
          >
            <span>{toLabel}</span>
          </label>
          <Input
            id={toId}
            type="date"
            value={value.to}
            onChange={(e) => onChange({ ...value, to: e.target.value })}
            className="w-40"
          />
        </div>
        {value.from || value.to ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-label="Clear date range"
            onClick={() => onChange({ from: "", to: "" })}
          >
            <X className="size-3.5" aria-hidden="true" />
            <span>Clear</span>
          </Button>
        ) : null}
      </div>
      {invalidOrder ? (
        <p role="alert" className="text-[12px] text-[var(--destructive)]">
          Start date cannot be later than end date.
        </p>
      ) : null}
    </div>
  );
}
