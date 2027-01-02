"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { Loader2, RefreshCw, Search, X } from "lucide-react";
import { ChangeEvent, KeyboardEvent, useEffect, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";

export const DEFAULT_SELECTOR_PAGE_SIZE = 50;
export const DEFAULT_SELECTOR_DEBOUNCE_MS = 250;

export interface PaginatedResult<T> {
  count?: number;
  next?: string | null;
  previous?: string | null;
  results: T[];
}

export interface PaginatedSearchOption {
  id: string;
  label: string;
}

export interface PaginatedSearchSelectProps<T> {
  id: string;
  tenantId: string;
  queryKeyScope: string;
  queryKeyParams?: readonly (
    string | number | boolean | Record<string, unknown> | undefined
  )[];
  enabled?: boolean;
  value: string;
  onChange: (nextValue: string) => void;
  onSelectItem?: (item: T | null) => void;
  required?: boolean;
  label: string;
  placeholderOption: string;
  searchLabel: string;
  searchPlaceholder: string;
  emptyMessage: string;
  emptySearchMessage: string;
  errorTitle: string;
  pageSize?: number;
  debounceMs?: number;
  fetchPage: (params: {
    search?: string;
    page: number;
    pageSize: number;
  }) => Promise<PaginatedResult<T>>;
  getOptionId: (item: T) => string;
  getOptionLabel: (item: T) => string;
  preservedOption?: PaginatedSearchOption | null;
  extraFallbackOption?: PaginatedSearchOption | null;
}

function formatSelectorErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof LabOpsClientError && error.message) {
    return error.message;
  }
  if (error instanceof Error && error.message) {
    return error.message;
  }
  return fallback;
}

function resolveNextPageParam<T>(
  lastPage: PaginatedResult<T>,
  allPages: PaginatedResult<T>[]
): number | undefined {
  if (!lastPage.next) {
    return undefined;
  }
  try {
    const parsedUrl = new URL(lastPage.next, "http://localhost");
    const rawPage = parsedUrl.searchParams.get("page");
    const parsedPage = rawPage ? Number(rawPage) : NaN;
    if (Number.isInteger(parsedPage) && parsedPage > allPages.length) {
      return parsedPage;
    }
  } catch {
    // Fall back to sequential page numbering when mock next URLs are non-standard.
  }
  return allPages.length + 1;
}

export function PaginatedSearchSelect<T>({
  id,
  tenantId,
  queryKeyScope,
  queryKeyParams = [],
  enabled = true,
  value,
  onChange,
  onSelectItem,
  required = false,
  label,
  placeholderOption,
  searchLabel,
  searchPlaceholder,
  emptyMessage,
  emptySearchMessage,
  errorTitle,
  pageSize = DEFAULT_SELECTOR_PAGE_SIZE,
  debounceMs = DEFAULT_SELECTOR_DEBOUNCE_MS,
  fetchPage,
  getOptionId,
  getOptionLabel,
  preservedOption = null,
  extraFallbackOption = null,
}: PaginatedSearchSelectProps<T>) {
  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [selectedSnapshot, setSelectedSnapshot] = useState<PaginatedSearchOption | null>(
    null
  );

  useEffect(() => {
    const trimmed = searchInput.trim();
    if (trimmed === debouncedSearch) {
      return;
    }
    const timer = setTimeout(() => {
      setDebouncedSearch(trimmed);
    }, debounceMs);
    return () => clearTimeout(timer);
  }, [searchInput, debouncedSearch, debounceMs]);

  const isDebouncing = searchInput.trim() !== debouncedSearch;

  const query = useInfiniteQuery({
    queryKey: tenantId
      ? tenantQueryKey(
          tenantId,
          queryKeyScope,
          "paginated-selector",
          debouncedSearch,
          pageSize,
          ...queryKeyParams
        )
      : [
          "idle",
          queryKeyScope,
          "paginated-selector",
          debouncedSearch,
          pageSize,
          ...queryKeyParams,
        ],
    initialPageParam: 1,
    queryFn: ({ pageParam }) =>
      fetchPage({
        search: debouncedSearch || undefined,
        page: pageParam,
        pageSize,
      }),
    getNextPageParam: resolveNextPageParam,
    enabled: Boolean(tenantId && enabled),
  });

  const apiOptions: PaginatedSearchOption[] = [];
  const itemsById = new Map<string, T>();
  const seenIds = new Set<string>();
  for (const pageResult of query.data?.pages ?? []) {
    for (const item of pageResult.results) {
      const optId = getOptionId(item);
      if (!seenIds.has(optId)) {
        seenIds.add(optId);
        itemsById.set(optId, item);
        apiOptions.push({
          id: optId,
          label: getOptionLabel(item),
        });
      }
    }
  }

  const activeSnapshot =
    selectedSnapshot && selectedSnapshot.id === value ? selectedSnapshot : null;
  const fallbackOptions: PaginatedSearchOption[] = [];
  for (const candidate of [preservedOption, activeSnapshot, extraFallbackOption]) {
    if (candidate && candidate.id && !seenIds.has(candidate.id)) {
      seenIds.add(candidate.id);
      fallbackOptions.push(candidate);
    }
  }

  const options = [...fallbackOptions, ...apiOptions];
  const totalCount = query.data?.pages[0]?.count ?? apiOptions.length;
  const loadedCount = apiOptions.length;
  const remainingCount = Math.max(0, totalCount - loadedCount);

  function clearSearch() {
    setSearchInput("");
    setDebouncedSearch("");
  }

  function handleSearchKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Enter") {
      e.preventDefault();
      setDebouncedSearch(searchInput.trim());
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
    const chosen = options.find((opt) => opt.id === nextValue) ?? null;
    if (chosen) {
      setSelectedSnapshot(chosen);
    }
    onSelectItem?.(itemsById.get(nextValue) ?? null);
    onChange(nextValue);
  }

  function handleRetry() {
    if (query.isFetchNextPageError && loadedCount > 0) {
      void query.fetchNextPage();
      return;
    }
    void query.refetch();
  }

  const statusId = `${id}-status`;
  const searchId = `${id}-search`;
  const errorMessage = query.isError
    ? formatSelectorErrorMessage(query.error, errorTitle)
    : null;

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
          {errorMessage ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-[var(--destructive)] bg-[var(--destructive-subtle)] px-2.5 py-1.5 text-[var(--foreground)]"
            >
              <span className="min-w-0 flex-1 text-[var(--destructive)]">
                {errorTitle}: {errorMessage}
              </span>
              <Button type="button" variant="outline" size="sm" onClick={handleRetry}>
                <RefreshCw className="size-3" aria-hidden="true" />
                <span>Retry</span>
              </Button>
            </div>
          ) : null}

          <div className="flex flex-wrap items-center justify-between gap-2 text-[var(--muted-foreground)]">
            <div className="flex items-center gap-1.5">
              {query.isLoading || query.isFetchingNextPage || isDebouncing ? (
                <>
                  <Loader2 className="size-3 animate-spin" aria-hidden="true" />
                  <span>
                    {query.isFetchingNextPage
                      ? "Loading more..."
                      : debouncedSearch || isDebouncing
                        ? "Searching..."
                        : "Loading options..."}
                  </span>
                </>
              ) : !query.isError && loadedCount === 0 ? (
                <div className="flex flex-wrap items-center gap-2">
                  <span>
                    {debouncedSearch
                      ? `${emptySearchMessage} ("${debouncedSearch}")`
                      : emptyMessage}
                  </span>
                  {debouncedSearch ? (
                    <button
                      type="button"
                      onClick={clearSearch}
                      className="inline-flex min-h-7 items-center rounded-[var(--radius-sm)] px-1.5 font-medium text-[var(--primary)] underline underline-offset-2 hover:opacity-90"
                    >
                      Clear search
                    </button>
                  ) : null}
                </div>
              ) : !query.isError || loadedCount > 0 ? (
                <span>
                  Showing {loadedCount} of {totalCount}
                  {debouncedSearch ? ` matching "${debouncedSearch}"` : ""}
                  {query.hasNextPage
                    ? ` — more available (${remainingCount} remaining)`
                    : ""}
                </span>
              ) : null}
            </div>

            {query.hasNextPage ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                isLoading={query.isFetchingNextPage}
                onClick={() => void query.fetchNextPage()}
                className="h-7 px-2.5 text-[11px]"
              >
                <span>{query.isFetchingNextPage ? "Loading more" : "Load more"}</span>
              </Button>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}
