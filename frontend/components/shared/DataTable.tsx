"use client";

import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight } from "lucide-react";
import { ReactNode } from "react";

import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { cn } from "@/lib/utils";

export interface ServerPaginationProps {
  page: number;
  pageSize: number;
  totalCount: number;
  onPageChange: (nextPage: number) => void;
  pageSizeOptions?: number[];
  onPageSizeChange?: (nextPageSize: number) => void;
}

export function ServerPagination({
  page,
  pageSize,
  totalCount,
  onPageChange,
  pageSizeOptions = [25, 50, 100],
  onPageSizeChange,
}: ServerPaginationProps) {
  const totalPages = Math.max(1, Math.ceil(totalCount / Math.max(1, pageSize)));
  const startRow = totalCount === 0 ? 0 : (page - 1) * pageSize + 1;
  const endRow = Math.min(totalCount, page * pageSize);

  return (
    <div
      className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] px-4 py-2.5 text-[12px] text-[var(--muted-foreground)]"
      role="navigation"
      aria-label="Pagination"
    >
      <p className="tabular-nums">
        Showing <span className="font-medium text-[var(--foreground)]">{startRow}</span>–
        <span className="font-medium text-[var(--foreground)]">{endRow}</span> of{" "}
        <span className="font-medium text-[var(--foreground)]">{totalCount}</span> records
      </p>
      <div className="flex flex-wrap items-center gap-2">
        {onPageSizeChange ? (
          <label className="inline-flex items-center gap-1.5">
            <span>Rows</span>
            <select
              aria-label="Rows per page"
              value={pageSize}
              onChange={(e) => onPageSizeChange(Number(e.target.value))}
              className="h-8 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--card)] px-1.5 text-[12px] text-[var(--foreground)]"
            >
              {pageSizeOptions.map((opt) => (
                <option key={opt} value={opt}>
                  {opt}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        <span className="tabular-nums">
          Page {page} of {totalPages}
        </span>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={page <= 1}
          onClick={() => onPageChange(Math.max(1, page - 1))}
          aria-label="Previous page"
        >
          <ChevronLeft className="size-3.5" aria-hidden="true" />
          <span>Previous</span>
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={page >= totalPages}
          onClick={() => onPageChange(Math.min(totalPages, page + 1))}
          aria-label="Next page"
        >
          <span>Next</span>
          <ChevronRight className="size-3.5" aria-hidden="true" />
        </Button>
      </div>
    </div>
  );
}

export interface DataTableColumn<T> {
  id: string;
  header: string;
  cell: (row: T) => ReactNode;
  align?: "left" | "right";
  sortKey?: string;
  className?: string;
}

export interface DataTableProps<T> {
  columns: DataTableColumn<T>[];
  rows: T[];
  getRowKey: (row: T) => string;
  isLoading?: boolean;
  error?: { message: string; requestId?: string } | null;
  onRetry?: () => void;
  emptyTitle?: string;
  emptyDescription?: string;
  emptyIcon?: ReactNode;
  sortBy?: string;
  sortDirection?: "asc" | "desc";
  onSortChange?: (columnKey: string) => void;
  pagination?: ServerPaginationProps;
}

export function DataTable<T>({
  columns,
  rows,
  getRowKey,
  isLoading = false,
  error = null,
  onRetry,
  emptyTitle = "No records found",
  emptyDescription = "No entries match your active filters yet.",
  emptyIcon,
  sortBy,
  sortDirection = "desc",
  onSortChange,
  pagination,
}: DataTableProps<T>) {
  if (isLoading) {
    return (
      <div
        role="status"
        className="space-y-2"
        aria-busy="true"
        aria-label="Loading table data"
      >
        <Skeleton className="h-11 w-full" />
        <Skeleton className="h-14 w-full" />
        <Skeleton className="h-14 w-full" />
      </div>
    );
  }

  if (error) {
    return (
      <ErrorState message={error.message} requestId={error.requestId} onRetry={onRetry} />
    );
  }

  if (rows.length === 0) {
    return (
      <div className="space-y-3">
        <EmptyState title={emptyTitle} description={emptyDescription} icon={emptyIcon} />
        {pagination && (pagination.page > 1 || pagination.totalCount > 0) ? (
          <ServerPagination {...pagination} />
        ) : null}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <Table>
        <TableHeader>
          <TableRow>
            {columns.map((col) => {
              const isSorted = Boolean(col.sortKey && sortBy === col.sortKey);
              return (
                <TableHead
                  key={col.id}
                  className={cn(col.align === "right" ? "text-right" : "", col.className)}
                >
                  {col.sortKey && onSortChange ? (
                    <button
                      type="button"
                      onClick={() => onSortChange(col.sortKey!)}
                      className={cn(
                        "inline-flex items-center gap-1 text-left font-semibold uppercase tracking-[0.04em] hover:text-[var(--foreground)]",
                        col.align === "right" ? "ml-auto" : ""
                      )}
                    >
                      <span>{col.header}</span>
                      {isSorted ? (
                        sortDirection === "asc" ? (
                          <ArrowUp className="size-3" aria-hidden="true" />
                        ) : (
                          <ArrowDown className="size-3" aria-hidden="true" />
                        )
                      ) : null}
                    </button>
                  ) : (
                    col.header
                  )}
                </TableHead>
              );
            })}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <TableRow key={getRowKey(row)}>
              {columns.map((col) => (
                <TableCell
                  key={col.id}
                  className={cn(
                    col.align === "right" ? "text-right tabular-nums" : "",
                    col.className
                  )}
                >
                  {col.cell(row)}
                </TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {pagination ? <ServerPagination {...pagination} /> : null}
    </div>
  );
}
