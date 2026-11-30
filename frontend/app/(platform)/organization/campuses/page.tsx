"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Edit3, MapPin, Plus, Trash2 } from "lucide-react";
import { FormEvent, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ServerPagination } from "@/components/shared/DataTable";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { PermissionGate, useAuth } from "@/lib/auth/context";
import { CampusRecord, PaginatedResponse } from "@/lib/auth/types";

export default function CampusesPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const mfaSatisfied = !auth?.requires_mfa || auth?.mfa_verified;
  const canManage = can("organization.campuses.manage");
  const queryClient = useQueryClient();

  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const campusesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "campuses", page, pageSize)
      : ["idle", "campuses"],
    queryFn: () =>
      apiFetch<PaginatedResponse<CampusRecord>>(
        `/organization/campuses/?page=${page}&page_size=${pageSize}`
      ),
    enabled: Boolean(tenantId && mfaSatisfied),
  });

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<CampusRecord | null>(null);
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const [address, setAddress] = useState("");
  const [modalError, setModalError] = useState<string | null>(null);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  function openCreate() {
    setEditing(null);
    setName("");
    setCode("");
    setAddress("");
    setModalError(null);
    setError(null);
    setModalOpen(true);
  }

  function openEdit(c: CampusRecord) {
    setEditing(c);
    setName(c.name);
    setCode(c.code);
    setAddress(c.address);
    setModalError(null);
    setError(null);
    setModalOpen(true);
  }

  const saveMutation = useMutation({
    mutationFn: () => {
      if (editing) {
        return apiFetch<CampusRecord>(`/organization/campuses/${editing.id}/`, {
          method: "PATCH",
          body: { name: name.trim(), code: code.trim(), address: address.trim() },
        });
      }
      return apiFetch<CampusRecord>("/organization/campuses/", {
        method: "POST",
        body: { name: name.trim(), code: code.trim(), address: address.trim() },
      });
    },
    onSuccess: () => {
      setModalOpen(false);
      setModalError(null);
      setError(null);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "campuses"),
      });
    },
    onError: (err) => {
      const msg =
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to save campus.";
      setModalError(msg);
      setError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to save campus." }
      );
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) =>
      apiFetch(`/organization/campuses/${id}/`, { method: "DELETE" }),
    onSuccess: () => {
      setError(null);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "campuses"),
      });
    },
    onError: (err) => {
      setError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to delete campus." }
      );
    },
  });

  function handleSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    saveMutation.mutate();
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.02em]">
            Institutional Campuses
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Physical campuses used for RBAC scope boundaries and departmental layout.
          </p>
        </div>
        <PermissionGate permission="organization.campuses.manage">
          <Button type="button" onClick={openCreate}>
            <Plus className="size-4" aria-hidden="true" />
            <span>Add Campus</span>
          </Button>
        </PermissionGate>
      </div>

      {error ? (
        <ErrorState
          title="Campus error"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      {campusesQuery.isLoading ? (
        <Skeleton className="h-44 w-full" />
      ) : campusesQuery.error ? (
        <ErrorState
          title="Unable to load campuses"
          message={
            campusesQuery.error instanceof LabOpsClientError
              ? campusesQuery.error.message
              : "Could not retrieve institutional campuses."
          }
          requestId={
            campusesQuery.error instanceof LabOpsClientError
              ? campusesQuery.error.requestId
              : undefined
          }
          onRetry={() => void campusesQuery.refetch()}
        />
      ) : (campusesQuery.data?.results.length ?? 0) === 0 ? (
        <div className="space-y-3">
          <EmptyState
            title="No campuses visible"
            description="Campuses scoped to your institution will appear here."
            icon={<MapPin className="size-5" aria-hidden="true" />}
          />
          {page > 1 && campusesQuery.data?.count !== undefined ? (
            <ServerPagination
              page={page}
              pageSize={pageSize}
              totalCount={campusesQuery.data.count}
              onPageChange={setPage}
              onPageSizeChange={(nextSize) => {
                setPageSize(nextSize);
                setPage(1);
              }}
            />
          ) : null}
        </div>
      ) : (
        <>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Campus Name</TableHead>
                <TableHead>Code</TableHead>
                <TableHead>Address</TableHead>
                <TableHead>Status</TableHead>
                {canManage ? <TableHead className="text-right">Actions</TableHead> : null}
              </TableRow>
            </TableHeader>
            <TableBody>
              {(campusesQuery.data?.results ?? []).map((campus) => (
                <TableRow key={campus.id}>
                  <TableCell className="font-medium">
                    <div className="flex items-center gap-2">
                      <span>{campus.name}</span>
                      {campus.is_default ? <Badge variant="info">Default</Badge> : null}
                    </div>
                  </TableCell>
                  <TableCell className="font-mono text-[12px]">{campus.code}</TableCell>
                  <TableCell className="text-[var(--muted-foreground)]">
                    {campus.address || "—"}
                  </TableCell>
                  <TableCell>
                    <Badge variant={campus.status === "ACTIVE" ? "success" : "outline"}>
                      {campus.status}
                    </Badge>
                  </TableCell>
                  {canManage ? (
                    <TableCell className="text-right">
                      <div className="inline-flex items-center gap-1">
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={() => openEdit(campus)}
                        >
                          <Edit3 className="size-3.5" aria-hidden="true" />
                          <span>Edit</span>
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          disabled={campus.is_default || deleteMutation.isPending}
                          onClick={() => deleteMutation.mutate(campus.id)}
                        >
                          <Trash2 className="size-3.5" aria-hidden="true" />
                          <span>Delete</span>
                        </Button>
                      </div>
                    </TableCell>
                  ) : null}
                </TableRow>
              ))}
            </TableBody>
          </Table>
          {campusesQuery.data?.count !== undefined ? (
            <ServerPagination
              page={page}
              pageSize={pageSize}
              totalCount={campusesQuery.data.count}
              onPageChange={setPage}
              onPageSizeChange={(nextSize) => {
                setPageSize(nextSize);
                setPage(1);
              }}
            />
          ) : null}
        </>
      )}

      <Dialog
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title={editing ? "Update Campus" : "Register New Campus"}
      >
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label htmlFor="campus-name" className="block text-[13px] font-medium">
              Campus Name
            </label>
            <Input
              id="campus-name"
              required
              placeholder="North Engineering Campus"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="campus-code" className="block text-[13px] font-medium">
              Unique Campus Code
            </label>
            <Input
              id="campus-code"
              required
              maxLength={32}
              placeholder="NORTH"
              value={code}
              onChange={(e) => setCode(e.target.value.toUpperCase())}
              className="font-mono uppercase"
            />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="campus-addr" className="block text-[13px] font-medium">
              Address
            </label>
            <Input
              id="campus-addr"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
            />
          </div>
          {modalError ? (
            <p role="alert" className="text-[12px] text-[var(--destructive)]">
              {modalError}
            </p>
          ) : null}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setModalOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" isLoading={saveMutation.isPending}>
              {editing ? "Save Changes" : "Create Campus"}
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
