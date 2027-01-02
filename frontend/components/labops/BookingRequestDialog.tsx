"use client";

import {
  InfiniteData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { AlertTriangle, CalendarCheck2, CheckCircle2, Lock } from "lucide-react";
import { FormEvent, useId, useMemo, useState } from "react";

import { formatLabopsTimestamp } from "@/components/labops/StatusBadges";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import {
  PaginatedResult,
  PaginatedSearchOption,
  PaginatedSearchSelect,
} from "@/components/shared/PaginatedSearchSelect";
import { SearchableSelect } from "@/components/shared/SearchableSelect";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { LabOpsClientError } from "@/lib/api/errors";
import {
  checkBookingAvailability,
  createSubmissionIdempotencyKey,
  getAsset,
  listBookableAssets,
  listLaboratories,
  listLinkableResearchProjects,
  requestBooking,
} from "@/lib/api/labops";
import { useAuth } from "@/lib/auth/context";
import {
  BookableAssetOptionRecord,
  BookingAvailabilityResponse,
  BookingRecord,
  BookingResourceType,
  LaboratoryRecord,
  LinkableResearchProjectRecord,
} from "@/lib/types/labops";
import { isValidUuid } from "@/lib/utils";

export interface BookingPrefillIssues {
  invalidResearchProjectId?: boolean;
  invalidLaboratoryId?: boolean;
  invalidAssetId?: boolean;
}

export interface BookingRequestDialogProps {
  open: boolean;
  onClose: () => void;
  onSuccess: (created: BookingRecord) => void;
  defaultResourceType?: BookingResourceType;
  defaultLaboratoryId?: string;
  defaultAssetId?: string;
  defaultResearchProjectId?: string;
  prefillIssues?: BookingPrefillIssues;
}

function toLocalInputValue(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function buildDefaultWindow(): { starts: string; ends: string } {
  const base = new Date();
  base.setDate(base.getDate() + 1);
  base.setHours(9, 0, 0, 0);
  const end = new Date(base.getTime() + 2 * 60 * 60 * 1000);
  return {
    starts: toLocalInputValue(base),
    ends: toLocalInputValue(end),
  };
}

export function BookingRequestDialog(props: BookingRequestDialogProps) {
  if (!props.open) {
    return null;
  }
  const key = [
    props.defaultResourceType ?? "AUTO",
    props.defaultLaboratoryId ?? "",
    props.defaultAssetId ?? "",
    props.defaultResearchProjectId ?? "",
    props.prefillIssues?.invalidResearchProjectId ? "1" : "0",
    props.prefillIssues?.invalidLaboratoryId ? "1" : "0",
    props.prefillIssues?.invalidAssetId ? "1" : "0",
  ].join("-");
  return <BookingRequestDialogContent key={key} {...props} />;
}

function BookingRequestDialogContent({
  open,
  onClose,
  onSuccess,
  defaultResourceType,
  defaultLaboratoryId = "",
  defaultAssetId = "",
  defaultResearchProjectId = "",
  prefillIssues,
}: BookingRequestDialogProps) {
  const { auth, can } = useAuth();
  const queryClient = useQueryClient();
  const tenantId = auth?.active_tenant?.id ?? "";
  const isOwnedOnly = auth?.membership?.scope_level === "OWNED_ONLY";
  const isMultiCampus =
    auth?.membership?.scope_level === "TENANT" ||
    (auth?.membership?.scoped_campus_ids?.length ?? 0) > 1;
  const canViewLaboratories = can("labops.laboratories.view");
  const canViewAssets = can("labops.assets.view");
  const formId = useId();
  const initialWindow = useMemo(() => buildDefaultWindow(), []);

  const propProjectInvalid = Boolean(
    prefillIssues?.invalidResearchProjectId ||
    (defaultResearchProjectId.trim() !== "" && !isValidUuid(defaultResearchProjectId))
  );
  const propLabInvalid = Boolean(
    prefillIssues?.invalidLaboratoryId ||
    (defaultLaboratoryId.trim() !== "" && !isValidUuid(defaultLaboratoryId))
  );
  const propAssetInvalid = Boolean(
    prefillIssues?.invalidAssetId ||
    (defaultAssetId.trim() !== "" && !isValidUuid(defaultAssetId))
  );

  const validDefaultProjectId = !propProjectInvalid
    ? defaultResearchProjectId.trim()
    : "";
  const validDefaultLabId = !propLabInvalid ? defaultLaboratoryId.trim() : "";
  const validDefaultAssetId = !propAssetInvalid ? defaultAssetId.trim() : "";

  const resolvedDefaultResourceType: BookingResourceType =
    defaultResourceType ??
    (validDefaultAssetId ? "ASSET" : canViewLaboratories ? "LABORATORY" : "ASSET");

  const [resourceType, setResourceType] = useState<BookingResourceType>(
    resolvedDefaultResourceType
  );
  const [laboratoryId, setLaboratoryId] = useState(validDefaultLabId);
  const [assetId, setAssetId] = useState(validDefaultAssetId);
  const [selectedAssetCampusId, setSelectedAssetCampusId] = useState<string | null>(null);
  const [researchProjectId, setResearchProjectId] = useState(validDefaultProjectId);
  const [userChangedProject, setUserChangedProject] = useState(false);
  const [projectPrefillAcknowledged, setProjectPrefillAcknowledged] =
    useState(!propProjectInvalid);
  const [targetPrefillDismissed, setTargetPrefillDismissed] = useState(false);
  const [startsLocal, setStartsLocal] = useState(initialWindow.starts);
  const [endsLocal, setEndsLocal] = useState(initialWindow.ends);
  const [purpose, setPurpose] = useState("");
  const [availability, setAvailability] = useState<BookingAvailabilityResponse | null>(
    null
  );
  const [formError, setFormError] = useState<string | null>(null);
  const [idemKey, setIdemKey] = useState(() => createSubmissionIdempotencyKey());

  const projectsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-linkable-projects")
      : ["idle", "booking-projects"],
    queryFn: () => listLinkableResearchProjects(),
    enabled: open && Boolean(tenantId),
  });

  const prefilledAssetQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "labops-prefilled-asset", validDefaultAssetId)
      : ["idle", "booking-prefilled-asset", validDefaultAssetId],
    queryFn: () => getAsset(validDefaultAssetId),
    enabled:
      open &&
      Boolean(tenantId) &&
      resourceType === "ASSET" &&
      Boolean(validDefaultAssetId) &&
      assetId === validDefaultAssetId &&
      canViewAssets &&
      !selectedAssetCampusId,
  });

  const projects = projectsQuery.data?.results ?? [];
  const hasProjectPrefillUuid = Boolean(validDefaultProjectId);
  const isPrefillProjectLoading =
    hasProjectPrefillUuid && !userChangedProject && projectsQuery.isLoading;
  const isPrefillProjectMatched =
    hasProjectPrefillUuid && projects.some((p) => p.id === validDefaultProjectId);
  const isStaleProjectPrefill =
    hasProjectPrefillUuid &&
    !userChangedProject &&
    projectsQuery.isSuccess &&
    !isPrefillProjectMatched;
  const isPrefillProjectError =
    hasProjectPrefillUuid && !userChangedProject && projectsQuery.isError;

  const effectiveResearchProjectId = userChangedProject
    ? researchProjectId
    : isStaleProjectPrefill
      ? ""
      : validDefaultProjectId;

  const isProjectPrefillBlocked =
    !userChangedProject &&
    ((propProjectInvalid && !projectPrefillAcknowledged) ||
      isStaleProjectPrefill ||
      isPrefillProjectError);

  const projectPrefillAlertMessage =
    propProjectInvalid && !userChangedProject && !projectPrefillAcknowledged
      ? "The deep-linked research project identifier is not a valid UUID and was not applied. Select an active research project or choose General Academic Use explicitly before booking."
      : isStaleProjectPrefill
        ? "The deep-linked research project is unavailable, non-linkable, or outside your institutional scope. Select an active research project or explicitly continue without linking a project."
        : null;

  const targetPrefillAlertMessage =
    !targetPrefillDismissed && (propLabInvalid || propAssetInvalid)
      ? propLabInvalid && propAssetInvalid
        ? "The deep-linked laboratory and asset identifiers are not valid UUIDs and were ignored. Please select a target manually."
        : propLabInvalid
          ? "The deep-linked laboratory identifier is not a valid UUID and was ignored. Please select a laboratory manually."
          : "The deep-linked equipment asset identifier is not a valid UUID and was ignored. Please select an equipment asset manually."
      : null;

  const resolvedPrefilledAssetOption: PaginatedSearchOption | null =
    validDefaultAssetId && assetId === validDefaultAssetId && prefilledAssetQuery.data
      ? {
          id: prefilledAssetQuery.data.id,
          label: `${prefilledAssetQuery.data.asset_code} — ${prefilledAssetQuery.data.name} (${prefilledAssetQuery.data.laboratory_code})`,
        }
      : null;

  const effectiveAssetCampusId =
    selectedAssetCampusId ??
    (validDefaultAssetId && assetId === validDefaultAssetId
      ? (prefilledAssetQuery.data?.campus_id ?? null)
      : null);

  function resolveCachedAssetCampusId(targetAssetId: string): string | null {
    if (!targetAssetId) {
      return null;
    }
    if (effectiveAssetCampusId) {
      return effectiveAssetCampusId;
    }
    if (!tenantId) {
      return null;
    }
    const cachedPages = queryClient.getQueriesData<
      InfiniteData<PaginatedResult<BookableAssetOptionRecord>>
    >({
      queryKey: tenantQueryKey(tenantId, "labops-booking-bookable-assets"),
    });
    for (const [, data] of cachedPages) {
      for (const page of data?.pages ?? []) {
        const hit = page.results.find((item) => item.id === targetAssetId);
        if (hit) {
          return hit.campus_id;
        }
      }
    }
    return null;
  }

  const availabilityMutation = useMutation({
    mutationFn: async () => {
      const startsIso = new Date(startsLocal).toISOString();
      const endsIso = new Date(endsLocal).toISOString();
      return checkBookingAvailability({
        resource_type: resourceType,
        laboratory_id: resourceType === "LABORATORY" ? laboratoryId : null,
        asset_id: resourceType === "ASSET" ? assetId : null,
        research_project_id: effectiveResearchProjectId || null,
        starts_at: startsIso,
        ends_at: endsIso,
      });
    },
    onSuccess: (res) => {
      setFormError(null);
      setAvailability(res);
    },
    onError: (err) => {
      setAvailability(null);
      setFormError(
        err instanceof LabOpsClientError
          ? err.message
          : "Unable to check availability for the selected time window."
      );
    },
  });

  const submitMutation = useMutation({
    mutationFn: async () => {
      const startsIso = new Date(startsLocal).toISOString();
      const endsIso = new Date(endsLocal).toISOString();
      return requestBooking(
        {
          resource_type: resourceType,
          laboratory_id: resourceType === "LABORATORY" ? laboratoryId : null,
          asset_id: resourceType === "ASSET" ? assetId : null,
          research_project_id: effectiveResearchProjectId || null,
          starts_at: startsIso,
          ends_at: endsIso,
          purpose: purpose.trim(),
        },
        { idempotencyKey: idemKey }
      );
    },
    onSuccess: (created) => {
      setIdemKey(createSubmissionIdempotencyKey());
      setFormError(null);
      onSuccess(created);
    },
    onError: (err) => {
      // Preserve idemKey so retries after transient network/5xx failures remain idempotent.
      setFormError(
        err instanceof LabOpsClientError
          ? err.message
          : "Unable to submit booking request."
      );
    },
  });

  const targetMissing = resourceType === "LABORATORY" ? !laboratoryId : !assetId;

  function validateWindow(): boolean {
    if (isPrefillProjectLoading || isProjectPrefillBlocked) {
      setFormError(
        "Resolve the deep-linked research project or continue explicitly with general academic use before booking."
      );
      return false;
    }
    if (targetMissing) {
      setFormError(
        resourceType === "LABORATORY"
          ? "Please select a laboratory."
          : "Please select an equipment asset."
      );
      return false;
    }
    const startMs = new Date(startsLocal).getTime();
    const endMs = new Date(endsLocal).getTime();
    if (Number.isNaN(startMs) || Number.isNaN(endMs) || endMs <= startMs) {
      setFormError("End time must be strictly after start time.");
      return false;
    }
    return true;
  }

  function handleCheckAvailability() {
    setFormError(null);
    if (!validateWindow()) {
      return;
    }
    availabilityMutation.mutate();
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setFormError(null);
    if (!validateWindow()) {
      return;
    }
    if (!purpose.trim()) {
      setFormError("Please enter a concise booking purpose.");
      return;
    }
    submitMutation.mutate();
  }

  function handleContinueWithoutProject() {
    setUserChangedProject(true);
    setResearchProjectId("");
    setProjectPrefillAcknowledged(true);
    setAvailability(null);
    setFormError(null);
    setIdemKey(createSubmissionIdempotencyKey());
    if (isOwnedOnly) {
      setAssetId("");
      setSelectedAssetCampusId(null);
    }
  }

  function handleProjectChange(nextProjId: string) {
    setUserChangedProject(true);
    setResearchProjectId(nextProjId);
    setProjectPrefillAcknowledged(true);
    setAvailability(null);
    setFormError(null);
    setIdemKey(createSubmissionIdempotencyKey());

    if (!nextProjId) {
      if (isOwnedOnly) {
        setAssetId("");
        setSelectedAssetCampusId(null);
      }
      return;
    }
    const nextProj = projects.find((p) => p.id === nextProjId) ?? null;
    const knownCampusId = resolveCachedAssetCampusId(assetId);
    if (
      assetId &&
      (!knownCampusId || !nextProj || nextProj.campus_id !== knownCampusId)
    ) {
      setAssetId("");
      setSelectedAssetCampusId(null);
    }
  }

  const assetEmptyMessage = effectiveResearchProjectId
    ? "No bookable equipment available on this project's campus within your scope."
    : isMultiCampus
      ? "No bookable equipment available across your permitted campuses."
      : "No bookable equipment available in your scope.";

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Request Resource Booking"
      description="Check live slot availability including parent laboratory lock rules before requesting approval."
      className="max-w-xl"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {formError ? (
          <div
            role="alert"
            className="rounded-[var(--radius-md)] border border-[var(--destructive)] bg-[var(--destructive-subtle)] px-3.5 py-2.5 text-[13px] font-medium text-[var(--destructive)]"
          >
            {formError}
          </div>
        ) : null}

        {targetPrefillAlertMessage ? (
          <div
            role="alert"
            className="rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-3.5 py-2.5 text-[12px] text-[var(--foreground)]"
          >
            <p className="font-medium">{targetPrefillAlertMessage}</p>
          </div>
        ) : null}

        {projectPrefillAlertMessage ? (
          <div
            role="alert"
            className="space-y-2 rounded-[var(--radius-md)] border border-[var(--destructive)] bg-[var(--destructive-subtle)] px-3.5 py-2.5 text-[12px] text-[var(--foreground)]"
          >
            <p className="font-medium text-[var(--destructive)]">
              {projectPrefillAlertMessage}
            </p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleContinueWithoutProject}
            >
              Continue without linked project
            </Button>
          </div>
        ) : null}

        <div>
          <label
            htmlFor={`${formId}-rtype`}
            className="mb-1.5 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Resource Type
          </label>
          <Select
            id={`${formId}-rtype`}
            value={resourceType}
            onChange={(e) => {
              setResourceType(e.target.value as BookingResourceType);
              setAvailability(null);
              setFormError(null);
              setIdemKey(createSubmissionIdempotencyKey());
            }}
          >
            <option value="LABORATORY">Laboratory Space</option>
            <option value="ASSET">Equipment Asset</option>
          </Select>
        </div>

        <SearchableSelect<LinkableResearchProjectRecord>
          id={`${formId}-project`}
          items={projects}
          value={effectiveResearchProjectId}
          onChange={handleProjectChange}
          enabled={open && Boolean(tenantId)}
          isLoading={projectsQuery.isLoading}
          isError={projectsQuery.isError}
          errorMessage={
            projectsQuery.error instanceof Error ? projectsQuery.error.message : null
          }
          onRetry={() => void projectsQuery.refetch()}
          label="Linked Research Project (Optional)"
          placeholderOption="None / General Academic Use"
          searchLabel="Search research projects"
          searchPlaceholder="Search by code, title, or type..."
          emptyMessage="No active linkable research projects available."
          emptySearchMessage="No matching research projects"
          errorTitle="Unable to load linkable research projects"
          getOptionId={(p) => p.id}
          getOptionLabel={(p) => `${p.project_code} — ${p.title}`}
          matchesSearch={(p, q) =>
            `${p.project_code} ${p.title} ${p.project_type} ${p.status}`
              .toLowerCase()
              .includes(q)
          }
        />

        {resourceType === "LABORATORY" ? (
          canViewLaboratories ? (
            <PaginatedSearchSelect<LaboratoryRecord>
              id={`${formId}-lab`}
              tenantId={tenantId}
              queryKeyScope="labops-booking-labs"
              enabled={open && Boolean(tenantId) && resourceType === "LABORATORY"}
              value={laboratoryId}
              onChange={(nextLabId) => {
                setLaboratoryId(nextLabId);
                setTargetPrefillDismissed(true);
                setAvailability(null);
                setFormError(null);
                setIdemKey(createSubmissionIdempotencyKey());
              }}
              label="Laboratory"
              placeholderOption="Select laboratory..."
              searchLabel="Search laboratories"
              searchPlaceholder="Search by lab code or name..."
              emptyMessage="No laboratories available in your scope."
              emptySearchMessage="No matching laboratories"
              errorTitle="Unable to load laboratories"
              fetchPage={({ search, page, pageSize }) =>
                listLaboratories({
                  search,
                  page,
                  page_size: pageSize,
                })
              }
              getOptionId={(lab) => lab.id}
              getOptionLabel={(lab) => `${lab.code} — ${lab.name}`}
            />
          ) : (
            <div
              role="status"
              className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 px-3.5 py-2.5 text-[12px] text-[var(--muted-foreground)]"
            >
              Browsing laboratories requires the{" "}
              <code className="font-mono text-[11px]">labops.laboratories.view</code>{" "}
              permission. Switch Resource Type to <strong>Equipment Asset</strong> to book
              project-authorized equipment.
            </div>
          )
        ) : (
          <PaginatedSearchSelect<BookableAssetOptionRecord>
            id={`${formId}-asset`}
            tenantId={tenantId}
            queryKeyScope="labops-booking-bookable-assets"
            queryKeyParams={[effectiveResearchProjectId || "none"]}
            enabled={
              open &&
              Boolean(tenantId) &&
              resourceType === "ASSET" &&
              !isPrefillProjectLoading &&
              !isProjectPrefillBlocked
            }
            value={assetId}
            preservedOption={resolvedPrefilledAssetOption}
            onChange={(nextAssetId) => {
              setAssetId(nextAssetId);
              setTargetPrefillDismissed(true);
              setAvailability(null);
              setFormError(null);
              setIdemKey(createSubmissionIdempotencyKey());
            }}
            onSelectItem={(item) =>
              setSelectedAssetCampusId(item ? item.campus_id : null)
            }
            label="Equipment Asset"
            placeholderOption="Select equipment..."
            searchLabel="Search bookable equipment"
            searchPlaceholder="Search by asset code, name, serial, or model..."
            emptyMessage={assetEmptyMessage}
            emptySearchMessage="No matching bookable equipment"
            errorTitle="Unable to load bookable equipment"
            fetchPage={({ search, page, pageSize }) =>
              listBookableAssets({
                search,
                page,
                page_size: pageSize,
                research_project_id: effectiveResearchProjectId || undefined,
              })
            }
            getOptionId={(asset) => asset.id}
            getOptionLabel={(asset) =>
              `${asset.asset_code} — ${asset.name} (${asset.laboratory_code})`
            }
          />
        )}

        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label
              htmlFor={`${formId}-starts`}
              className="mb-1.5 block text-[13px] font-medium text-[var(--foreground)]"
            >
              Start Time
            </label>
            <Input
              id={`${formId}-starts`}
              type="datetime-local"
              value={startsLocal}
              onChange={(e) => {
                setStartsLocal(e.target.value);
                setAvailability(null);
                setFormError(null);
                setIdemKey(createSubmissionIdempotencyKey());
              }}
              required
            />
          </div>
          <div>
            <label
              htmlFor={`${formId}-ends`}
              className="mb-1.5 block text-[13px] font-medium text-[var(--foreground)]"
            >
              End Time
            </label>
            <Input
              id={`${formId}-ends`}
              type="datetime-local"
              value={endsLocal}
              onChange={(e) => {
                setEndsLocal(e.target.value);
                setAvailability(null);
                setFormError(null);
                setIdemKey(createSubmissionIdempotencyKey());
              }}
              required
            />
          </div>
        </div>

        <div>
          <label
            htmlFor={`${formId}-purpose`}
            className="mb-1.5 block text-[13px] font-medium text-[var(--foreground)]"
          >
            Purpose / Session Objective
          </label>
          <Input
            id={`${formId}-purpose`}
            placeholder="e.g. RF S-parameter measurement batch #4"
            maxLength={255}
            value={purpose}
            onChange={(e) => {
              setPurpose(e.target.value);
              setFormError(null);
              setIdemKey(createSubmissionIdempotencyKey());
            }}
            required
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)] px-3.5 py-2.5">
          <div className="flex items-center gap-2 text-[12px] text-[var(--muted-foreground)]">
            <CalendarCheck2 className="size-4 shrink-0" aria-hidden="true" />
            <span>Preview slot availability &amp; parent lab lock status</span>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={handleCheckAvailability}
            disabled={
              availabilityMutation.isPending ||
              isPrefillProjectLoading ||
              isProjectPrefillBlocked
            }
          >
            {availabilityMutation.isPending ? "Checking..." : "Check Availability"}
          </Button>
        </div>

        {availability ? (
          <div
            role="status"
            className={`space-y-2 rounded-[var(--radius-md)] border p-3 text-[13px] ${
              availability.available
                ? "border-[var(--success)] bg-[var(--success-subtle)] text-[var(--foreground)]"
                : "border-[var(--warning)] bg-[var(--warning-subtle)] text-[var(--foreground)]"
            }`}
          >
            <div className="flex flex-wrap items-center gap-2 font-medium">
              {availability.available ? (
                <CheckCircle2
                  className="size-4 text-[var(--success)]"
                  aria-hidden="true"
                />
              ) : (
                <AlertTriangle
                  className="size-4 text-[var(--warning)]"
                  aria-hidden="true"
                />
              )}
              <span>
                {availability.available
                  ? "Slot available for approval"
                  : availability.reason || "Blocking overlap or lock detected"}
              </span>
              {availability.follow_lab_lock_active ? (
                <Badge variant="info" className="gap-1">
                  <Lock className="size-3" aria-hidden="true" />
                  <span>FOLLOW_LAB_LOCK</span>
                </Badge>
              ) : null}
            </div>

            {availability.conflicts.length > 0 ? (
              <ul className="space-y-1 text-[12px] text-[var(--muted-foreground)]">
                {availability.conflicts.map((c) => (
                  <li key={c.booking_id}>
                    • {c.conflict_source} ({c.status}):{" "}
                    <span className="tabular-nums">
                      {formatLabopsTimestamp(c.starts_at)} –{" "}
                      {formatLabopsTimestamp(c.ends_at)}
                    </span>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}

        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="submit"
            disabled={
              submitMutation.isPending ||
              isPrefillProjectLoading ||
              isProjectPrefillBlocked ||
              (availability !== null && !availability.resource_bookable)
            }
          >
            {submitMutation.isPending ? "Submitting..." : "Submit Booking Request"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
