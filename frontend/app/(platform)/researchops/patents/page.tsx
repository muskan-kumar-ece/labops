"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FileCheck2, Search } from "lucide-react";
import { useState } from "react";

import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { EmptyState } from "@/components/shared/EmptyState";
import { ErrorState } from "@/components/shared/ErrorState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { apiFetch } from "@/lib/api/client";
import { LabOpsClientError } from "@/lib/api/errors";
import { useAuth } from "@/lib/auth/context";
import type { components } from "@/lib/api/generated/v1";

type Patent = components["schemas"]["Patent"];
type PatentList = components["schemas"]["PaginatedPatentList"];
type VerifyPayload = components["schemas"]["PatentVerifyRequest"];

export default function ResearchOpsPatentsPage() {
  const { auth, can, canAny } = useAuth();
  const tenantId = auth?.active_tenant?.id ?? "";
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [verificationStatus, setVerificationStatus] = useState("SUBMITTED");
  const [remarks, setRemarks] = useState<Record<string, string>>({});
  const params = new URLSearchParams();
  if (search.trim()) params.set("search", search.trim());
  if (verificationStatus) params.set("verification_status", verificationStatus);
  const suffix = params.size ? `?${params.toString()}` : "";
  const query = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "researchops", "patents", search, verificationStatus)
      : ["idle"],
    queryFn: () => apiFetch<PatentList>(`/researchops/patents/${suffix}`),
    enabled: Boolean(
      tenantId &&
      canAny(
        "researchops.projects.view",
        "researchops.patents.manage",
        "researchops.patents.verify"
      )
    ),
  });

  const verify = async (patent: Patent, decision: VerifyPayload["decision"]) => {
    const payload: VerifyPayload = {
      decision,
      remarks: (remarks[patent.id] ?? "").trim(),
      expected_updated_at: patent.updated_at,
    };
    await apiFetch<Patent>(`/researchops/patents/${patent.id}/verify/`, {
      method: "POST",
      body: payload,
    });
    await queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "patents"),
    });
  };
  const resubmit = async (patent: Patent) => {
    await apiFetch<Patent>(`/researchops/patents/${patent.id}/resubmit/`, {
      method: "POST",
      body: {
        remarks: (remarks[patent.id] ?? "").trim(),
        expected_updated_at: patent.updated_at,
      },
    });
    await queryClient.invalidateQueries({
      queryKey: tenantQueryKey(tenantId, "researchops", "patents"),
    });
  };

  if (!auth?.active_tenant)
    return (
      <EmptyState
        title="No active institutional workspace"
        description="Switch to an active institution to view patents."
      />
    );
  if (
    !canAny(
      "researchops.projects.view",
      "researchops.patents.manage",
      "researchops.patents.verify"
    )
  )
    return (
      <EmptyState
        title="Patent access required"
        description="Your role cannot view the ResearchOps patent registry."
      />
    );

  return (
    <div className="space-y-5">
      <header>
        <Badge variant="researchops">ResearchOps</Badge>
        <h1 className="mt-2 text-[24px] font-semibold">Patents</h1>
        <p className="mt-1 text-[13px] text-[var(--muted-foreground)]">
          Institutional IP filing records and independent verification queue.
        </p>
      </header>
      <Card>
        <CardHeader>
          <CardTitle as="h2">Patent registry</CardTitle>
          <CardDescription>
            Verification and prosecution status are separate. Self-verification is
            blocked.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="relative">
              <span className="sr-only">Search patents</span>
              <Search
                className="absolute left-3 top-3 size-4 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <Input
                className="pl-9"
                placeholder="Search title or application number"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            </label>
            <label>
              <span className="sr-only">Filter verification status</span>
              <Select
                value={verificationStatus}
                onChange={(event) => setVerificationStatus(event.target.value)}
              >
                <option value="">All verification statuses</option>
                <option value="SUBMITTED">Submitted</option>
                <option value="VERIFIED">Verified</option>
                <option value="REJECTED">Rejected</option>
              </Select>
            </label>
          </div>
          {query.isError ? (
            <ErrorState
              message={
                query.error instanceof Error
                  ? query.error.message
                  : "Unable to load patents."
              }
              requestId={
                query.error instanceof LabOpsClientError
                  ? query.error.requestId
                  : undefined
              }
              onRetry={() => void query.refetch()}
            />
          ) : null}
          {query.isLoading ? (
            <div
              aria-busy="true"
              className="h-36 animate-pulse rounded border bg-[var(--muted)]"
            />
          ) : query.data?.results.length ? (
            <div className="space-y-3">
              {query.data.results.map((item) => (
                <article
                  key={item.id}
                  className="rounded border border-[var(--border)] p-3"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <h2 className="text-[14px] font-semibold">{item.title}</h2>
                      <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
                        {item.jurisdiction} · {item.application_number} · Filed{" "}
                        {item.filing_date}
                      </p>
                      <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
                        Lead inventor: {item.lead_inventor_name || "Not assigned"} ·
                        Prosecution: {item.status}
                      </p>
                    </div>
                    <Badge
                      variant={
                        item.verification_status === "VERIFIED"
                          ? "success"
                          : item.verification_status === "REJECTED"
                            ? "destructive"
                            : "warning"
                      }
                    >
                      {item.verification_status}
                    </Badge>
                  </div>
                  {item.verification_status === "SUBMITTED" &&
                  can("researchops.patents.verify") &&
                  item.created_by_membership_id !== auth.membership?.id &&
                  item.lead_inventor_membership_id !== auth.membership?.id ? (
                    <div className="mt-3 flex flex-wrap gap-2">
                      <Input
                        className="min-w-48 flex-1"
                        aria-label={`Review remarks for ${item.title}`}
                        placeholder="Review remarks (required for rejection)"
                        value={remarks[item.id] ?? ""}
                        onChange={(event) =>
                          setRemarks({ ...remarks, [item.id]: event.target.value })
                        }
                      />
                      <Button size="sm" onClick={() => void verify(item, "VERIFIED")}>
                        Verify
                      </Button>
                      <Button
                        size="sm"
                        variant="destructive"
                        disabled={!remarks[item.id]?.trim()}
                        onClick={() => void verify(item, "REJECTED")}
                      >
                        Reject
                      </Button>
                    </div>
                  ) : item.verification_status === "SUBMITTED" &&
                    (item.created_by_membership_id === auth.membership?.id ||
                      item.lead_inventor_membership_id === auth.membership?.id) ? (
                    <p className="mt-2 text-[11px] text-[var(--muted-foreground)]">
                      Creator or lead inventor cannot verify this patent.
                    </p>
                  ) : null}
                  {item.verification_status === "REJECTED" &&
                  can("researchops.patents.manage") ? (
                    <div className="mt-3 flex gap-2">
                      <Input
                        aria-label={`Resubmission remarks for ${item.title}`}
                        placeholder="Resubmission remarks"
                        value={remarks[item.id] ?? ""}
                        onChange={(event) =>
                          setRemarks({ ...remarks, [item.id]: event.target.value })
                        }
                      />
                      <Button
                        size="sm"
                        disabled={!remarks[item.id]?.trim()}
                        onClick={() => void resubmit(item)}
                      >
                        Resubmit
                      </Button>
                    </div>
                  ) : null}
                </article>
              ))}
            </div>
          ) : (
            <EmptyState
              icon={<FileCheck2 className="size-5" />}
              title="No patents found"
              description="No patent records match the selected filters."
            />
          )}
          <p className="mt-3 text-[11px] text-[var(--muted-foreground)]">
            {query.data ? `${query.data.count} records in this result set` : ""}
          </p>
        </CardContent>
      </Card>
    </div>
  );
}
