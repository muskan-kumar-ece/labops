"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Edit3, Network, Plus, Trash2 } from "lucide-react";
import { FormEvent, useMemo, useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ServerPagination } from "@/components/shared/DataTable";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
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
import { CampusRecord, DepartmentRecord, PaginatedResponse } from "@/lib/auth/types";

export default function DepartmentsPage() {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const mfaSatisfied = !auth?.requires_mfa || auth?.mfa_verified;
  const canManage = can("organization.departments.manage");
  const queryClient = useQueryClient();

  const [filterCampusId, setFilterCampusId] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const campusesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "campuses", "dropdown")
      : ["idle", "campuses"],
    queryFn: () =>
      apiFetch<PaginatedResponse<CampusRecord>>("/organization/campuses/?page_size=100"),
    enabled: Boolean(tenantId && mfaSatisfied),
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "departments", filterCampusId || "all", page, pageSize)
      : ["idle", "departments"],
    queryFn: () => {
      const qs = new URLSearchParams({
        page: String(page),
        page_size: String(pageSize),
      });
      if (filterCampusId) {
        qs.set("campus_id", filterCampusId);
      }
      return apiFetch<PaginatedResponse<DepartmentRecord>>(
        `/organization/departments/?${qs.toString()}`
      );
    },
    enabled: Boolean(tenantId && mfaSatisfied),
  });

  const campusById = useMemo(() => {
    const map = new Map<string, CampusRecord>();
    for (const c of campusesQuery.data?.results ?? []) {
      map.set(c.id, c);
    }
    return map;
  }, [campusesQuery.data?.results]);

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<DepartmentRecord | null>(null);
  const [campusId, setCampusId] = useState("");
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const [modalError, setModalError] = useState<string | null>(null);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(
    null
  );

  function openCreate() {
    setEditing(null);
    setCampusId(campusesQuery.data?.results[0]?.id ?? "");
    setName("");
    setCode("");
    setModalError(null);
    setError(null);
    setModalOpen(true);
  }

  function openEdit(d: DepartmentRecord) {
    setEditing(d);
    setCampusId(d.campus_id);
    setName(d.name);
    setCode(d.code);
    setModalError(null);
    setError(null);
    setModalOpen(true);
  }

  const saveMutation = useMutation({
    mutationFn: () => {
      if (editing) {
        return apiFetch<DepartmentRecord>(`/organization/departments/${editing.id}/`, {
          method: "PATCH",
          body: { name: name.trim(), code: code.trim() },
        });
      }
      return apiFetch<DepartmentRecord>("/organization/departments/", {
        method: "POST",
        body: { campus_id: campusId, name: name.trim(), code: code.trim() },
      });
    },
    onSuccess: () => {
      setModalOpen(false);
      setModalError(null);
      setError(null);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "departments"),
      });
    },
    onError: (err) => {
      setModalError(
        err instanceof LabOpsClientError
          ? `${err.message} (request_id: ${err.requestId})`
          : "Unable to save department."
      );
      setError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to save department." }
      );
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) =>
      apiFetch(`/organization/departments/${id}/`, { method: "DELETE" }),
    onSuccess: () => {
      setError(null);
      void queryClient.invalidateQueries({
        queryKey: tenantQueryKey(tenantId, "departments"),
      });
    },
    onError: (err) => {
      setError(
        err instanceof LabOpsClientError
          ? { message: err.message, requestId: err.requestId }
          : { message: "Unable to delete department." }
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
            Academic & Operational Departments
          </h1>
          <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
            Campus-bound departments enforcing composite tenant isolation.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Select
            aria-label="Filter departments by campus"
            value={filterCampusId}
            onChange={(e) => {
              setPage(1);
              setFilterCampusId(e.target.value);
            }}
            className="h-9 w-52 text-[13px]"
          >
            <option value="">All Visible Campuses</option>
            {(campusesQuery.data?.results ?? []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>

          <PermissionGate permission="organization.departments.manage">
            <Button type="button" onClick={openCreate}>
              <Plus className="size-4" aria-hidden="true" />
              <span>Add Department</span>
            </Button>
          </PermissionGate>
        </div>
      </div>

      {error ? (
        <ErrorState
          title="Department error"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      {departmentsQuery.isLoading ? (
        <Skeleton className="h-44 w-full" />
      ) : departmentsQuery.error ? (
        <ErrorState
          title="Unable to load departments"
          message={
            departmentsQuery.error instanceof LabOpsClientError
              ? departmentsQuery.error.message
              : "Could not retrieve institutional departments."
          }
          requestId={
            departmentsQuery.error instanceof LabOpsClientError
              ? departmentsQuery.error.requestId
              : undefined
          }
          onRetry={() => void departmentsQuery.refetch()}
        />
      ) : (departmentsQuery.data?.results.length ?? 0) === 0 ? (
        <div className="space-y-3">
          <EmptyState
            title="No departments found"
            description="Register a department under one of your active institutional campuses."
            icon={<Network className="size-5" aria-hidden="true" />}
          />
          {page > 1 && departmentsQuery.data?.count !== undefined ? (
            <ServerPagination
              page={page}
              pageSize={pageSize}
              totalCount={departmentsQuery.data.count}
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
                <TableHead>Department Name</TableHead>
                <TableHead>Code</TableHead>
                <TableHead>Campus</TableHead>
                <TableHead>Status</TableHead>
                {canManage ? <TableHead className="text-right">Actions</TableHead> : null}
              </TableRow>
            </TableHeader>
            <TableBody>
              {(departmentsQuery.data?.results ?? []).map((dept) => {
                const campus = campusById.get(dept.campus_id);
                return (
                  <TableRow key={dept.id}>
                    <TableCell className="font-medium">{dept.name}</TableCell>
                    <TableCell className="font-mono text-[12px]">{dept.code}</TableCell>
                    <TableCell className="text-[var(--muted-foreground)]">
                      {campus ? `${campus.name} (${campus.code})` : dept.campus_id}
                    </TableCell>
                    <TableCell>
                      <Badge variant={dept.status === "ACTIVE" ? "success" : "outline"}>
                        {dept.status}
                      </Badge>
                    </TableCell>
                    {canManage ? (
                      <TableCell className="text-right">
                        <div className="inline-flex items-center gap-1">
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={() => openEdit(dept)}
                          >
                            <Edit3 className="size-3.5" aria-hidden="true" />
                            <span>Edit</span>
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            disabled={deleteMutation.isPending}
                            onClick={() => deleteMutation.mutate(dept.id)}
                          >
                            <Trash2 className="size-3.5" aria-hidden="true" />
                            <span>Delete</span>
                          </Button>
                        </div>
                      </TableCell>
                    ) : null}
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
          {departmentsQuery.data?.count !== undefined ? (
            <ServerPagination
              page={page}
              pageSize={pageSize}
              totalCount={departmentsQuery.data.count}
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
        title={editing ? "Update Department" : "Create Department"}
      >
        <form onSubmit={handleSubmit} className="space-y-4">
          {!editing ? (
            <div className="space-y-1.5">
              <label htmlFor="dept-campus" className="block text-[13px] font-medium">
                Parent Campus
              </label>
              <Select
                id="dept-campus"
                required
                value={campusId}
                onChange={(e) => setCampusId(e.target.value)}
              >
                {(campusesQuery.data?.results ?? []).map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} ({c.code})
                  </option>
                ))}
              </Select>
            </div>
          ) : null}

          <div className="space-y-1.5">
            <label htmlFor="dept-name" className="block text-[13px] font-medium">
              Department Name
            </label>
            <Input
              id="dept-name"
              required
              placeholder="Computer Science & Engineering"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="dept-code" className="block text-[13px] font-medium">
              Department Code
            </label>
            <Input
              id="dept-code"
              required
              maxLength={32}
              placeholder="CSE"
              value={code}
              onChange={(e) => setCode(e.target.value.toUpperCase())}
              className="font-mono uppercase"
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
              {editing ? "Save Changes" : "Create Department"}
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
