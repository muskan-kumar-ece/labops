"use client";

import { Loader2, RefreshCw, Search, X } from "lucide-react";
import { ChangeEvent, KeyboardEvent, useMemo, useState } from "react";

import type { PaginatedSearchOption } from "@/components/shared/PaginatedSearchSelect";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";

export interface SearchableSelectProps<T> {
  id: string;
  items: readonly T[];
  value: string;
  onChange: (nextValue: string) => void;
  onSelectItem?: (item: T | null) => void;
  enabled?: boolean;
  required?: boolean;
  isLoading?: boolean;
  isError?: boolean;
  errorMessage?: string | null;
  errorTitle?: string;
  onRetry?: () => void;
  label: string;
  placeholderOption: string;
  searchLabel: string;
  searchPlaceholder: string;
  emptyMessage: string;
  emptySearchMessage: string;
  getOptionId: (item: T) => string;
  getOptionLabel: (item: T) => string;
  matchesSearch?: (item: T, normalizedQuery: string) => boolean;
  preservedOption?: PaginatedSearchOption | null;
}

export function SearchableSelect<T>({
  id,
  items,
  value,
  onChange,
  onSelectItem,
  enabled = true,
  required = false,
  isLoading = false,
  isError = false,
  errorMessage = null,
  errorTitle = "Unable to load options",
  onRetry,
  label,
  placeholderOption,
  searchLabel,
  searchPlaceholder,
  emptyMessage,
  emptySearchMessage,
  getOptionId,
  getOptionLabel,
  matchesSearch,
  preservedOption = null,
}: SearchableSelectProps<T>) {
  const [searchInput, setSearchInput] = useState("");
  const [selectedSnapshot, setSelectedSnapshot] = useState<PaginatedSearchOption | null>(
    null
  );

  const normalizedQuery = searchInput.trim().toLowerCase();

  const { options, itemsById, matchedCount } = useMemo(() => {
    const map = new Map<string, T>();
    const filtered: PaginatedSearchOption[] = [];
    const seenIds = new Set<string>();

    for (const item of items) {
      const optId = getOptionId(item);
      const optLabel = getOptionLabel(item);
      map.set(optId, item);
      const matches = !normalizedQuery
        ? true
        : matchesSearch
          ? matchesSearch(item, normalizedQuery)
          : optLabel.toLowerCase().includes(normalizedQuery);
      if (matches && !seenIds.has(optId)) {
        seenIds.add(optId);
        filtered.push({ id: optId, label: optLabel });
      }
    }

    const activeSnapshot =
      selectedSnapshot && selectedSnapshot.id === value ? selectedSnapshot : null;
    const fallbacks: PaginatedSearchOption[] = [];
    const currentItem = value ? map.get(value) : undefined;
    const currentOption: PaginatedSearchOption | null = currentItem
      ? { id: getOptionId(currentItem), label: getOptionLabel(currentItem) }
      : null;

    for (const candidate of [preservedOption, currentOption, activeSnapshot]) {
      if (candidate && candidate.id && !seenIds.has(candidate.id)) {
        seenIds.add(candidate.id);
        fallbacks.push(candidate);
      }
    }

    return {
      options: [...fallbacks, ...filtered],
      itemsById: map,
      matchedCount: filtered.length,
    };
  }, [
    items,
    normalizedQuery,
    value,
    getOptionId,
    getOptionLabel,
    matchesSearch,
    preservedOption,
    selectedSnapshot,
  ]);

  function clearSearch() {
    setSearchInput("");
  }

  function handleSearchKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Enter") {
      e.preventDefault();
    }
  }

  function handleSelectChange(e: ChangeEvent<HTMLSelectElement>) {
    const nextValue = e.target.value;
    if (!nextValue) {
      setSelectedSnapshot(null);
      onSelectItem?.(null);
      onChange("");
      return;
    }
    const item = itemsById.get(nextValue) ?? null;
    const chosen = options.find((opt) => opt.id === nextValue) ?? null;
    if (chosen) {
      setSelectedSnapshot(chosen);
    }
    onSelectItem?.(item);
    onChange(nextValue);
  }

  const searchId = `${id}-search`;
  const statusId = `${id}-status`;

  return (
    <div className="space-y-1.5">
      <label
        htmlFor={id}
        className="block text-[12px] font-medium text-[var(--foreground)]"
      >
        {label}
      </label>

      <div className="space-y-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/40 p-2.5">
        <div className="flex items-center gap-1.5">
          <div className="relative flex-1">
            <Search
              className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-[var(--muted-foreground)]"
              aria-hidden="true"
            />
            <Input
              id={searchId}
              type="search"
              aria-label={searchLabel}
              placeholder={searchPlaceholder}
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              onKeyDown={handleSearchKeyDown}
              disabled={!enabled}
              className="h-9 pl-8 pr-3 text-[13px]"
            />
          </div>
          {searchInput ? (
            <button
              type="button"
              aria-label={`Clear ${searchLabel.toLowerCase()}`}
              onClick={clearSearch}
              disabled={!enabled}
              className="inline-flex size-9 shrink-0 items-center justify-center rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)] disabled:pointer-events-none disabled:opacity-50"
            >
              <X className="size-4" aria-hidden="true" />
            </button>
          ) : null}
        </div>

        <Select
          id={id}
          value={value}
          onChange={handleSelectChange}
          required={required}
          disabled={!enabled}
          aria-describedby={statusId}
        >
          <option value="">{placeholderOption}</option>
          {options.map((opt) => (
            <option key={opt.id} value={opt.id}>
              {opt.label}
            </option>
          ))}
        </Select>

        <div id={statusId} className="space-y-1.5 text-[11px]">
          {isError ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-[var(--destructive)] bg-[var(--destructive-subtle)] px-2.5 py-1.5 text-[var(--foreground)]"
            >
              <span className="min-w-0 flex-1 text-[var(--destructive)]">
                {errorTitle}
                {errorMessage ? `: ${errorMessage}` : ""}
              </span>
              {onRetry ? (
                <Button type="button" variant="outline" size="sm" onClick={onRetry}>
                  <RefreshCw className="size-3" aria-hidden="true" />
                  <span>Retry</span>
                </Button>
              ) : null}
            </div>
          ) : null}

          <div className="flex flex-wrap items-center justify-between gap-2 text-[var(--muted-foreground)]">
            <div className="flex items-center gap-1.5">
              {isLoading ? (
                <>
                  <Loader2 className="size-3 animate-spin" aria-hidden="true" />
                  <span>Loading options...</span>
                </>
              ) : !isError && matchedCount === 0 ? (
                <div className="flex flex-wrap items-center gap-2">
                  <span>
                    {searchInput.trim()
                      ? `${emptySearchMessage} ("${searchInput.trim()}")`
                      : emptyMessage}
                  </span>
                  {searchInput.trim() ? (
                    <button
                      type="button"
                      onClick={clearSearch}
                      className="inline-flex min-h-7 items-center rounded-[var(--radius-sm)] px-1.5 font-medium text-[var(--primary)] underline underline-offset-2 hover:opacity-90"
                    >
                      Clear search
                    </button>
                  ) : null}
                </div>
              ) : !isError || items.length > 0 ? (
                <span>
                  Showing {matchedCount} of {items.length}
                  {searchInput.trim() ? ` matching "${searchInput.trim()}"` : ""}
                </span>
              ) : null}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
