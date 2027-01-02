"use client";

import { useQuery } from "@tanstack/react-query";
import { Award, BookOpen, CalendarClock, FlaskConical, Package } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  PatentStatusBadge,
  VerificationStatusBadge,
  formatPublicationType,
  formatResearchOpsDate,
} from "@/components/researchops/ResearchOpsBadges";
import {
  canViewLabOpsBookings,
  canViewLabOpsInventory,
} from "@/components/researchops/ResearchOpsHelpers";
import { DataTable, DataTableColumn } from "@/components/shared/DataTable";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  listPatents,
  listProjectLabBookings,
  listProjectStockTransactions,
  listPublications,
} from "@/lib/api/researchops";
import type { Patent, Publication } from "@/lib/api/researchops";
import { useAuth } from "@/lib/auth/context";
import { BookingRecord, StockTransactionRecord } from "@/lib/types/labops";

export function ProjectOutputsTab({ projectId }: { projectId: string }) {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";

  const canPubs =
    can("researchops.projects.view") ||
    can("researchops.publications.manage") ||
    can("researchops.publications.verify");
  const canPatents =
    can("researchops.projects.view") ||
    can("researchops.patents.manage") ||
    can("researchops.patents.verify");

  const [pubsPage, setPubsPage] = useState(1);
  const [patentsPage, setPatentsPage] = useState(1);

  const pubsQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(
            tenantId,
            "researchops",
            "project",
            projectId,
            "publications"
          ),
          pubsPage,
        ]
      : ["idle"],
    queryFn: () =>
      listPublications({ research_project_id: projectId, page: pubsPage, page_size: 20 }),
    enabled: Boolean(tenantId && canPubs),
  });

  const patentsQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(tenantId, "researchops", "project", projectId, "patents"),
          patentsPage,
        ]
      : ["idle"],
    queryFn: () =>
      listPatents({ research_project_id: projectId, page: patentsPage, page_size: 20 }),
    enabled: Boolean(tenantId && canPatents),
  });

  const pubColumns: DataTableColumn<Publication>[] = [
    {
      id: "title",
      header: "Publication",
      cell: (row) => (
        <div>
          <p className="font-medium text-[var(--foreground)]">{row.title}</p>
          <p className="text-[11px] text-[var(--muted-foreground)]">
            {formatPublicationType(row.publication_type)} · {row.venue_name} (
            {row.publication_year})
          </p>
        </div>
      ),
    },
    {
      id: "doi",
      header: "DOI",
      cell: (row) => (
        <span className="font-mono text-[12px] text-[var(--muted-foreground)]">
          {row.doi || "—"}
        </span>
      ),
    },
    {
      id: "verification",
      header: "Verification",
      cell: (row) => <VerificationStatusBadge status={row.verification_status} />,
    },
  ];

  const patentColumns: DataTableColumn<Patent>[] = [
    {
      id: "patent",
      header: "Patent Title & App No.",
      cell: (row) => (
        <div>
          <p className="font-medium text-[var(--foreground)]">{row.title}</p>
          <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
            {row.jurisdiction} · {row.application_number}
          </p>
        </div>
      ),
    },
    {
      id: "stage",
      header: "Prosecution",
      cell: (row) => <PatentStatusBadge status={row.status} />,
    },
    {
      id: "verification",
      header: "Verification",
      cell: (row) => <VerificationStatusBadge status={row.verification_status} />,
    },
  ];

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader className="flex flex-wrap items-start justify-between gap-3 sm:flex-row">
          <div>
            <CardTitle as="h2">Linked Publications</CardTitle>
            <CardDescription>
              Publications attributed to this research project.
            </CardDescription>
          </div>
          {canPubs ? (
            <Link href="/researchops/publications">
              <Button variant="outline" size="sm">
                <BookOpen className="size-3.5" aria-hidden="true" />
                <span>Manage Publications</span>
              </Button>
            </Link>
          ) : null}
        </CardHeader>
        <CardContent>
          <DataTable
            columns={pubColumns}
            rows={pubsQuery.data?.results ?? []}
            getRowKey={(r) => r.id}
            isLoading={pubsQuery.isLoading}
            error={
              pubsQuery.isError
                ? {
                    message:
                      pubsQuery.error instanceof Error
                        ? pubsQuery.error.message
                        : "Unable to load linked publications.",
                    requestId:
                      pubsQuery.error instanceof LabOpsClientError
                        ? pubsQuery.error.requestId
                        : undefined,
                  }
                : null
            }
            onRetry={() => void pubsQuery.refetch()}
            emptyIcon={<BookOpen className="size-5" aria-hidden="true" />}
            emptyTitle="No linked publications"
            emptyDescription="Publications linking this project appear here automatically."
            pagination={
              pubsQuery.data
                ? {
                    page: pubsPage,
                    pageSize: 20,
                    totalCount:
                      pubsQuery.data.count ?? (pubsQuery.data.results ?? []).length,
                    onPageChange: setPubsPage,
                  }
                : undefined
            }
          />
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex flex-wrap items-start justify-between gap-3 sm:flex-row">
          <div>
            <CardTitle as="h2">Linked Patents</CardTitle>
            <CardDescription>
              Patent applications and grants linked to this research project.
            </CardDescription>
          </div>
          {canPatents ? (
            <Link href="/researchops/patents">
              <Button variant="outline" size="sm">
                <Award className="size-3.5" aria-hidden="true" />
                <span>Manage Patents</span>
              </Button>
            </Link>
          ) : null}
        </CardHeader>
        <CardContent>
          <DataTable
            columns={patentColumns}
            rows={patentsQuery.data?.results ?? []}
            getRowKey={(r) => r.id}
            isLoading={patentsQuery.isLoading}
            error={
              patentsQuery.isError
                ? {
                    message:
                      patentsQuery.error instanceof Error
                        ? patentsQuery.error.message
                        : "Unable to load linked patents.",
                    requestId:
                      patentsQuery.error instanceof LabOpsClientError
                        ? patentsQuery.error.requestId
                        : undefined,
                  }
                : null
            }
            onRetry={() => void patentsQuery.refetch()}
            emptyIcon={<Award className="size-5" aria-hidden="true" />}
            emptyTitle="No linked patents"
            emptyDescription="Institutional patent filings associated with this project appear here."
            pagination={
              patentsQuery.data
                ? {
                    page: patentsPage,
                    pageSize: 20,
                    totalCount:
                      patentsQuery.data.count ?? (patentsQuery.data.results ?? []).length,
                    onPageChange: setPatentsPage,
                  }
                : undefined
            }
          />
        </CardContent>
      </Card>
    </div>
  );
}

export function ProjectLabResourcesTab({
  projectId,
  projectStatus,
}: {
  projectId: string;
  projectStatus?: string;
}) {
  const { auth, can } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";

  const allowBookings = canViewLabOpsBookings(can);
  const canRequestBooking =
    can("labops.bookings.request") &&
    (!projectStatus ||
      projectStatus === "APPROVED" ||
      projectStatus === "IN_PROGRESS" ||
      projectStatus === "ON_HOLD");
  const allowInventory = canViewLabOpsInventory(can);
  const [bookingsPage, setBookingsPage] = useState(1);
  const [stockPage, setStockPage] = useState(1);

  const bookingsQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(tenantId, "labops", "bookings", "project", projectId),
          bookingsPage,
        ]
      : ["idle"],
    queryFn: () =>
      listProjectLabBookings(projectId, { page: bookingsPage, page_size: 20 }),
    enabled: Boolean(tenantId && allowBookings),
  });

  const stockQuery = useQuery({
    queryKey: tenantId
      ? [
          ...tenantQueryKey(
            tenantId,
            "labops",
            "stock-transactions",
            "project",
            projectId
          ),
          stockPage,
        ]
      : ["idle"],
    queryFn: () =>
      listProjectStockTransactions(projectId, { page: stockPage, page_size: 20 }),
    enabled: Boolean(tenantId && allowInventory),
  });

  const bookingColumns: DataTableColumn<BookingRecord>[] = [
    {
      id: "booking",
      header: "Booking & Resource",
      cell: (row) => (
        <div>
          <Link
            href={`/labops/bookings/${row.id}`}
            className="font-mono text-[12px] font-medium text-[var(--primary)] underline-offset-2 hover:underline"
          >
            {row.asset_code || row.laboratory_code || row.id.slice(0, 8)}
          </Link>
          <p className="text-[12px] text-[var(--foreground)]">
            {row.laboratory_name || row.asset_name || row.resource_type}
          </p>
        </div>
      ),
    },
    {
      id: "purpose",
      header: "Purpose",
      cell: (row) => (
        <span className="text-[12px] text-[var(--muted-foreground)]">{row.purpose}</span>
      ),
    },
    {
      id: "window",
      header: "Schedule Window",
      cell: (row) => (
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {formatResearchOpsDate(row.starts_at)} → {formatResearchOpsDate(row.ends_at)}
        </span>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (row) => <Badge variant="labops">{row.status}</Badge>,
    },
  ];

  const stockColumns: DataTableColumn<StockTransactionRecord>[] = [
    {
      id: "item",
      header: "Consumable Item",
      cell: (row) => (
        <div>
          <p className="font-medium text-[var(--foreground)]">{row.consumable_name}</p>
          <p className="font-mono text-[11px] text-[var(--muted-foreground)]">
            {row.consumable_sku} · {row.location_code}
          </p>
        </div>
      ),
    },
    {
      id: "tx",
      header: "Movement",
      cell: (row) => (
        <Badge variant="outline">
          {row.transaction_type} ({row.delta_quantity})
        </Badge>
      ),
    },
    {
      id: "ref",
      header: "Reference",
      cell: (row) => (
        <span className="font-mono text-[12px] text-[var(--muted-foreground)]">
          {row.reference_note || row.performed_by_name || "—"}
        </span>
      ),
    },
    {
      id: "when",
      header: "Recorded",
      cell: (row) => (
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {formatResearchOpsDate(row.created_at)}
        </span>
      ),
    },
  ];

  if (!allowBookings && !allowInventory) {
    return (
      <Card>
        <CardHeader>
          <CardTitle as="h2">Linked LabOps Resources</CardTitle>
          <CardDescription>
            Read-only LabOps resource cross-references require LabOps booking or inventory
            view permissions.
          </CardDescription>
        </CardHeader>
      </Card>
    );
  }

  return (
    <div className="space-y-6">
      {allowBookings ? (
        <Card>
          <CardHeader className="flex flex-wrap items-start justify-between gap-3 sm:flex-row">
            <div>
              <CardTitle as="h2">Linked Lab &amp; Equipment Bookings</CardTitle>
              <CardDescription>
                Read-only LabOps reservations referencing this ResearchProject.
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {canRequestBooking ? (
                <Link
                  href={`/labops/bookings?new=1&resource_type=ASSET&research_project_id=${projectId}`}
                >
                  <Button variant="primary" size="sm">
                    <CalendarClock className="size-3.5" aria-hidden="true" />
                    <span>Request Asset Booking</span>
                  </Button>
                </Link>
              ) : null}
              <Link href="/labops/bookings">
                <Button variant="outline" size="sm">
                  <CalendarClock className="size-3.5" aria-hidden="true" />
                  <span>Open Lab Bookings</span>
                </Button>
              </Link>
            </div>
          </CardHeader>
          <CardContent>
            <DataTable
              columns={bookingColumns}
              rows={bookingsQuery.data?.results ?? []}
              getRowKey={(r) => r.id}
              isLoading={bookingsQuery.isLoading}
              error={
                bookingsQuery.isError
                  ? {
                      message:
                        bookingsQuery.error instanceof Error
                          ? bookingsQuery.error.message
                          : "Unable to load linked LabOps bookings.",
                      requestId:
                        bookingsQuery.error instanceof LabOpsClientError
                          ? bookingsQuery.error.requestId
                          : undefined,
                    }
                  : null
              }
              onRetry={() => void bookingsQuery.refetch()}
              emptyIcon={<FlaskConical className="size-5" aria-hidden="true" />}
              emptyTitle="No linked lab bookings"
              emptyDescription="Equipment and laboratory bookings linked to this project appear here."
              pagination={
                bookingsQuery.data
                  ? {
                      page: bookingsPage,
                      pageSize: 20,
                      totalCount:
                        bookingsQuery.data.count ??
                        (bookingsQuery.data.results ?? []).length,
                      onPageChange: setBookingsPage,
                    }
                  : undefined
              }
            />
          </CardContent>
        </Card>
      ) : null}

      {allowInventory ? (
        <Card>
          <CardHeader className="flex flex-wrap items-start justify-between gap-3 sm:flex-row">
            <div>
              <CardTitle as="h2">Linked Consumable Stock Issues</CardTitle>
              <CardDescription>
                Read-only LabOps stock transactions issued to this ResearchProject.
              </CardDescription>
            </div>
            <Link href="/labops/inventory">
              <Button variant="outline" size="sm">
                <Package className="size-3.5" aria-hidden="true" />
                <span>Open Lab Inventory</span>
              </Button>
            </Link>
          </CardHeader>
          <CardContent>
            <DataTable
              columns={stockColumns}
              rows={stockQuery.data?.results ?? []}
              getRowKey={(r) => r.id}
              isLoading={stockQuery.isLoading}
              error={
                stockQuery.isError
                  ? {
                      message:
                        stockQuery.error instanceof Error
                          ? stockQuery.error.message
                          : "Unable to load linked consumable stock issues.",
                      requestId:
                        stockQuery.error instanceof LabOpsClientError
                          ? stockQuery.error.requestId
                          : undefined,
                    }
                  : null
              }
              onRetry={() => void stockQuery.refetch()}
              emptyIcon={<Package className="size-5" aria-hidden="true" />}
              emptyTitle="No linked consumable issues"
              emptyDescription="Laboratory consumable issues tagged to this project appear here."
              pagination={
                stockQuery.data
                  ? {
                      page: stockPage,
                      pageSize: 20,
                      totalCount:
                        stockQuery.data.count ?? (stockQuery.data.results ?? []).length,
                      onPageChange: setStockPage,
                    }
                  : undefined
              }
            />
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
