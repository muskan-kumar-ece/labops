"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { Info, RefreshCw, ShieldAlert } from "lucide-react";
import { FormEvent, useRef, useState } from "react";

import {
  canAccessSponsoredProjects,
  canQueryCompanyOptionsSelector,
  canQueryMouSelector,
  canQueryPatentSelector,
  canQueryPublicationSelector,
  canQueryResearchProjectSelector,
  filterM66ScopedOrgUnits,
  formatMouOptionLabel,
  formatOutcomeSponsoredProjectOptionLabel,
  formatPatentOptionLabel,
  formatPublicationOptionLabel,
  formatResearchProjectOptionLabel,
  OUTCOME_TYPE_LABELS,
  toPaginatedSearchResult,
} from "@/components/industryops/M66Helpers";
import {
  type PaginatedSearchOption,
  PaginatedSearchSelect,
} from "@/components/industryops/PaginatedSearchSelect";
import {
  getTenantTodayIso,
  resolveSafeTimeZone,
} from "@/components/industryops/VisitSessionTime";
import { tenantQueryKey } from "@/components/providers/QueryProvider";
import { ErrorState } from "@/components/shared/ErrorState";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  type CollaborationOutcomeCreateInput,
  type CollaborationOutcomeRecord,
  type CollaborationOutcomeType,
  type CollaborationOutcomeUpdateInput,
  type CompanyOptionRecord,
  createCollaborationOutcome,
  createIndustryOpsIdempotencyKey,
  formatCompanyOptionLabel,
  getCollaborationOutcome,
  type IndustryOpsFormError,
  listCompanyOptions,
  listIndustryOpsCampuses,
  listIndustryOpsDepartments,
  listMous,
  listSponsoredProjects,
  type MouAgreementRecord,
  type SponsoredProjectRecord,
  toIndustryOpsFormError,
  updateCollaborationOutcome,
} from "@/lib/api/industryops";
import {
  listPatents,
  listPublications,
  listResearchProjects,
  type Patent,
  type Publication,
  type ResearchProjectSummary,
} from "@/lib/api/researchops";
import type { AuthContextPayload } from "@/lib/auth/types";

interface OutcomeFormBodyProps {
  auth: AuthContextPayload | null;
  can: (perm: string) => boolean;
  canAny: (...perms: string[]) => boolean;
  outcome: CollaborationOutcomeRecord | null;
  onClose: () => void;
  onSaved: (saved: CollaborationOutcomeRecord, message: string) => void;
}

const OUTCOME_TYPES = Object.keys(OUTCOME_TYPE_LABELS) as CollaborationOutcomeType[];

function OutcomeFormBody({
  auth,
  can,
  canAny,
  outcome,
  onClose,
  onSaved,
}: OutcomeFormBodyProps) {
  const isEdit = Boolean(outcome);
  const tenantId = auth?.active_tenant?.id ?? "";
  const membership = auth?.membership ?? null;
  const scopeLevel = membership?.scope_level ?? null;
  const maxDate = getTenantTodayIso(resolveSafeTimeZone(auth?.active_tenant?.timezone));

  const canPickCompanies = canQueryCompanyOptionsSelector(canAny);
  const canPickMous = canQueryMouSelector(canAny);
  const canPickSponsoredProjects = canAccessSponsoredProjects(can, scopeLevel);
  const canPickResearchProjects = canQueryResearchProjectSelector(can);
  const canPickPublications = canQueryPublicationSelector(canAny);
  const canPickPatents = canQueryPatentSelector(canAny);

  const campusesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-outcome-modal-campuses")
      : ["idle", "industryops-outcome-modal-campuses"],
    queryFn: listIndustryOpsCampuses,
    enabled: Boolean(tenantId),
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-outcome-modal-departments")
      : ["idle", "industryops-outcome-modal-departments"],
    queryFn: listIndustryOpsDepartments,
    enabled: Boolean(tenantId),
  });

  const scopedOrg = filterM66ScopedOrgUnits(
    campusesQuery.data ?? [],
    departmentsQuery.data ?? [],
    membership
  );

  const initialCampusId = outcome?.campus_id ?? scopedOrg.defaultCampusId;
  const initialDepartmentId = outcome?.department_id ?? scopedOrg.defaultDepartmentId;

  const [companyId, setCompanyId] = useState(outcome?.company_id ?? "");
  const [campusId, setCampusId] = useState(initialCampusId);
  const [departmentId, setDepartmentId] = useState(initialDepartmentId);
  const [outcomeType, setOutcomeType] = useState<CollaborationOutcomeType>(
    outcome?.outcome_type ?? "PROTOTYPE_DELIVERED"
  );
  const [title, setTitle] = useState(outcome?.title ?? "");
  const [description, setDescription] = useState(outcome?.description ?? "");
  const [achievedDate, setAchievedDate] = useState(outcome?.achieved_date ?? maxDate);

  const [sponsoredProjectId, setSponsoredProjectId] = useState(
    outcome?.sponsored_project_id ?? ""
  );
  const [mouId, setMouId] = useState(outcome?.mou_id ?? "");
  const [researchProjectId, setResearchProjectId] = useState(
    outcome?.research_project_id ?? ""
  );
  const [publicationId, setPublicationId] = useState(outcome?.publication_id ?? "");
  const [patentId, setPatentId] = useState(outcome?.patent_id ?? "");

  const [expectedUpdatedAt, setExpectedUpdatedAt] = useState(outcome?.updated_at ?? "");
  const [idempotencyKey, setIdempotencyKey] = useState(() =>
    createIndustryOpsIdempotencyKey()
  );
  const idempotencyKeyRef = useRef(idempotencyKey);
  const [error, setError] = useState<IndustryOpsFormError | null>(null);
  const [conflictDetected, setConflictDetected] = useState(false);

  const reloadMutation = useMutation({
    mutationFn: () => {
      if (!outcome) {
        throw new Error("No outcome loaded.");
      }
      return getCollaborationOutcome(outcome.id);
    },
    onSuccess: (latest) => {
      setCompanyId(latest.company_id);
      setCampusId(latest.campus_id ?? "");
      setDepartmentId(latest.department_id ?? "");
      setOutcomeType(latest.outcome_type);
      setTitle(latest.title);
      setDescription(latest.description);
      setAchievedDate(latest.achieved_date);
      setSponsoredProjectId(latest.sponsored_project_id ?? "");
      setMouId(latest.mou_id ?? "");
      setResearchProjectId(latest.research_project_id ?? "");
      setPublicationId(latest.publication_id ?? "");
      setPatentId(latest.patent_id ?? "");
      setExpectedUpdatedAt(latest.updated_at);
      setConflictDetected(false);
      setError(null);
    },
    onError: (err) => {
      setError(
        toIndustryOpsFormError(err, "Unable to reload the latest collaboration outcome.")
      );
    },
  });

  const effectiveCampusId =
    campusId || (!scopedOrg.isTenantScope ? scopedOrg.defaultCampusId : "");
  const effectiveDepartmentId =
    departmentId || (scopedOrg.isDepartmentScope ? scopedOrg.defaultDepartmentId : "");

  const hasLinkedArtifact = Boolean(
    sponsoredProjectId || mouId || researchProjectId || publicationId || patentId
  );
  const hasExplicitOrgScope = Boolean(effectiveCampusId || effectiveDepartmentId);

  const saveMutation = useMutation({
    mutationFn: async () => {
      if (isEdit && outcome) {
        const omitUnchangedUnscopedOrg =
          scopedOrg.isTenantScope &&
          !hasExplicitOrgScope &&
          hasLinkedArtifact &&
          outcome.campus_id === null &&
          outcome.department_id === null;
        const body: CollaborationOutcomeUpdateInput = {
          company_id: companyId,
          ...(omitUnchangedUnscopedOrg
            ? {}
            : {
                campus_id: effectiveCampusId || null,
                department_id: effectiveDepartmentId || null,
              }),
          sponsored_project_id: sponsoredProjectId || null,
          mou_id: mouId || null,
          research_project_id: researchProjectId || null,
          publication_id: publicationId || null,
          patent_id: patentId || null,
          outcome_type: outcomeType,
          title: title.trim(),
          description: description.trim(),
          achieved_date: achievedDate,
          expected_updated_at: expectedUpdatedAt,
        };
        return updateCollaborationOutcome(outcome.id, body);
      }

      // Omit campus_id/department_id when a TENANT user links a scoped record without
      // picking an org scope so the backend inherits from the linked target instead of
      // treating explicit null keys as institution-wide unscoped placement.
      const omitOrgForLinkInheritance =
        scopedOrg.isTenantScope && !hasExplicitOrgScope && hasLinkedArtifact;

      const body: CollaborationOutcomeCreateInput = {
        company_id: companyId,
        ...(omitOrgForLinkInheritance
          ? {}
          : {
              campus_id: effectiveCampusId || null,
              department_id: effectiveDepartmentId || null,
            }),
        sponsored_project_id: sponsoredProjectId || null,
        mou_id: mouId || null,
        research_project_id: researchProjectId || null,
        publication_id: publicationId || null,
        patent_id: patentId || null,
        outcome_type: outcomeType,
        title: title.trim(),
        description: description.trim(),
        achieved_date: achievedDate,
      };
      return createCollaborationOutcome(body, {
        idempotencyKey: idempotencyKeyRef.current,
      });
    },
    onMutate: () => {
      setError(null);
      setConflictDetected(false);
    },
    onSuccess: (saved) => {
      onSaved(
        saved,
        isEdit
          ? `Collaboration outcome "${saved.title}" updated.`
          : `Collaboration outcome "${saved.title}" recorded.`
      );
    },
    onError: (err) => {
      const parsed = toIndustryOpsFormError(
        err,
        isEdit
          ? "Unable to update collaboration outcome."
          : "Unable to create collaboration outcome."
      );
      setError(parsed);
      if (isEdit && (parsed.status === 409 || parsed.code === "CONFLICT")) {
        setConflictDetected(true);
      } else if (
        !isEdit &&
        parsed.status &&
        parsed.status >= 400 &&
        parsed.status < 500
      ) {
        const fresh = createIndustryOpsIdempotencyKey();
        idempotencyKeyRef.current = fresh;
        setIdempotencyKey(fresh);
      }
    },
  });

  const visibleDepartments = effectiveCampusId
    ? scopedOrg.departments.filter((d) => d.campus_id === effectiveCampusId)
    : [];

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!companyId.trim()) {
      setError({ message: "Select a partner company.", fieldErrors: {} });
      return;
    }
    if (!title.trim()) {
      setError({ message: "Outcome title is required.", fieldErrors: {} });
      return;
    }
    if (!achievedDate) {
      setError({ message: "Achieved date is required.", fieldErrors: {} });
      return;
    }
    saveMutation.mutate();
  }

  const preservedCompany: PaginatedSearchOption | null = outcome
    ? {
        id: outcome.company_id,
        label: outcome.company_name || outcome.company_id,
      }
    : null;

  const preservedMou: PaginatedSearchOption | null = outcome?.mou_id
    ? {
        id: outcome.mou_id,
        label: formatMouOptionLabel({
          reference_number: outcome.mou_reference_number || outcome.mou_id,
          title: outcome.mou_title || "Linked MoU",
          status: outcome.mou_status || "ACTIVE",
        }),
      }
    : null;

  const preservedSponsoredProject: PaginatedSearchOption | null =
    outcome?.sponsored_project
      ? {
          id: outcome.sponsored_project.id,
          label: formatOutcomeSponsoredProjectOptionLabel({
            title: outcome.sponsored_project.title,
            status: outcome.sponsored_project.status,
            company_name: outcome.company_name,
          }),
        }
      : null;

  const preservedResearchProject: PaginatedSearchOption | null = outcome?.research_project
    ? {
        id: outcome.research_project.id,
        label: formatResearchProjectOptionLabel({
          project_code: outcome.research_project.project_code,
          title: outcome.research_project.title,
          project_type: outcome.research_project.project_type,
          status: outcome.research_project.status,
        }),
      }
    : null;

  const preservedPublication: PaginatedSearchOption | null = outcome?.publication
    ? {
        id: outcome.publication.id,
        label: formatPublicationOptionLabel({
          title: outcome.publication.title,
          publication_type: outcome.publication.publication_type,
          publication_year: outcome.publication.publication_year,
          doi: outcome.publication.doi,
        }),
      }
    : null;

  const preservedPatent: PaginatedSearchOption | null = outcome?.patent
    ? {
        id: outcome.patent.id,
        label: formatPatentOptionLabel({
          title: outcome.patent.title,
          application_number: outcome.patent.application_number,
          patent_number: outcome.patent.patent_number,
          jurisdiction: outcome.patent.jurisdiction,
        }),
      }
    : null;

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title={isEdit ? "Update failed" : "Creation failed"}
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      {conflictDetected ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-3 py-2 text-[12px] text-[var(--foreground)]">
          <span>
            Another user modified this outcome while you were editing. Reload the latest
            record to refresh <code>expected_updated_at</code> before saving.
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => reloadMutation.mutate()}
            isLoading={reloadMutation.isPending}
          >
            <RefreshCw className="size-3.5" aria-hidden="true" />
            <span>Reload Latest Outcome</span>
          </Button>
        </div>
      ) : null}

      {outcomeType === "PLACEMENT_CONVERSION" ? (
        <div className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] px-3 py-2.5 text-[12px] text-[var(--foreground)]">
          <ShieldAlert
            className="mt-0.5 size-4 shrink-0 text-[var(--warning)]"
            aria-hidden="true"
          />
          <p>
            <strong>Aggregate Outcomes Only (GOV-024):</strong> Placement Conversion
            entries log aggregate institutional counts and descriptions only. Never enter
            student names, roll numbers, emails, phone numbers, or individual PII.
          </p>
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div className="sm:col-span-2">
          {canPickCompanies ? (
            <PaginatedSearchSelect<CompanyOptionRecord>
              id="outcome-company"
              tenantId={tenantId}
              queryKeyScope="outcome-company"
              enabled={canPickCompanies}
              value={companyId}
              onChange={(next) => {
                setCompanyId(next);
              }}
              required
              label="Partner Company"
              placeholderOption="Select partner company..."
              searchLabel="Search partner companies"
              searchPlaceholder="Type company name..."
              emptyMessage="No active partner companies available."
              emptySearchMessage="No matching companies."
              errorTitle="Unable to load partner companies"
              preservedOption={preservedCompany}
              fetchPage={(params) =>
                listCompanyOptions({
                  search: params.search,
                  page: params.page,
                  page_size: params.pageSize,
                })
              }
              getOptionId={(c) => c.id}
              getOptionLabel={formatCompanyOptionLabel}
            />
          ) : (
            <div className="space-y-1">
              <label
                htmlFor="outcome-company-uuid"
                className="block text-[13px] font-medium text-[var(--foreground)]"
              >
                Partner Company ID *
              </label>
              <Input
                id="outcome-company-uuid"
                required
                placeholder="Company UUID"
                value={companyId}
                onChange={(e) => setCompanyId(e.target.value)}
              />
              {error?.fieldErrors?.company_id ? (
                <p className="text-[12px] text-[var(--destructive)]">
                  {error.fieldErrors.company_id}
                </p>
              ) : null}
            </div>
          )}
        </div>

        <div className="space-y-1">
          <label
            htmlFor="outcome-type"
            className="block text-[13px] font-medium text-[var(--foreground)]"
          >
            Outcome Type *
          </label>
          <Select
            id="outcome-type"
            value={outcomeType}
            onChange={(e) => setOutcomeType(e.target.value as CollaborationOutcomeType)}
          >
            {OUTCOME_TYPES.map((typeCode) => (
              <option key={typeCode} value={typeCode}>
                {OUTCOME_TYPE_LABELS[typeCode]}
              </option>
            ))}
          </Select>
          {error?.fieldErrors?.outcome_type ? (
            <p className="text-[12px] text-[var(--destructive)]">
              {error.fieldErrors.outcome_type}
            </p>
          ) : null}
        </div>

        <div className="space-y-1">
          <label
            htmlFor="outcome-achieved-date"
            className="block text-[13px] font-medium text-[var(--foreground)]"
          >
            Achieved Date *
          </label>
          <Input
            id="outcome-achieved-date"
            type="date"
            required
            max={maxDate}
            value={achievedDate}
            onChange={(e) => setAchievedDate(e.target.value)}
          />
          {error?.fieldErrors?.achieved_date ? (
            <p className="text-[12px] text-[var(--destructive)]">
              {error.fieldErrors.achieved_date}
            </p>
          ) : null}
        </div>

        <div className="space-y-1 sm:col-span-2">
          <label
            htmlFor="outcome-title"
            className="block text-[13px] font-medium text-[var(--foreground)]"
          >
            Outcome Title *
          </label>
          <Input
            id="outcome-title"
            required
            maxLength={255}
            placeholder="e.g. Joint Robotics Calibration Bench Delivered"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
          {error?.fieldErrors?.title ? (
            <p className="text-[12px] text-[var(--destructive)]">
              {error.fieldErrors.title}
            </p>
          ) : null}
        </div>

        <div className="space-y-1 sm:col-span-2">
          <label
            htmlFor="outcome-description"
            className="block text-[13px] font-medium text-[var(--foreground)]"
          >
            Outcome Summary (Non-Financial, Zero Student PII)
          </label>
          <textarea
            id="outcome-description"
            rows={3}
            maxLength={4000}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Describe tangible deliverables, institutional impact, or aggregate conversion counts without entering individual student identities or sponsorship financials."
            className="w-full rounded-[var(--radius-md)] border border-[var(--input)] bg-[var(--background)] px-3 py-2 text-[14px] text-[var(--foreground)] placeholder:text-[var(--muted-foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
          />
          {error?.fieldErrors?.description ? (
            <p className="text-[12px] text-[var(--destructive)]">
              {error.fieldErrors.description}
            </p>
          ) : null}
        </div>

        <div className="space-y-1">
          <label
            htmlFor="outcome-campus"
            className="block text-[13px] font-medium text-[var(--foreground)]"
          >
            Campus Scope {scopedOrg.isTenantScope ? "(Optional for Tenant-wide)" : "*"}
          </label>
          <Select
            id="outcome-campus"
            value={effectiveCampusId}
            disabled={
              scopedOrg.isDepartmentScope ||
              (scopedOrg.isCampusScope && scopedOrg.campuses.length <= 1)
            }
            onChange={(e) => {
              setCampusId(e.target.value);
              setDepartmentId("");
            }}
          >
            {scopedOrg.isTenantScope ? (
              <option value="">
                {hasLinkedArtifact
                  ? "Inherit from Linked Record (or Select Campus)"
                  : "Institution-wide (Tenant Unscoped)"}
              </option>
            ) : null}
            {scopedOrg.campuses.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
          {error?.fieldErrors?.campus_id ? (
            <p className="text-[12px] text-[var(--destructive)]">
              {error.fieldErrors.campus_id}
            </p>
          ) : null}
        </div>

        <div className="space-y-1">
          <label
            htmlFor="outcome-department"
            className="block text-[13px] font-medium text-[var(--foreground)]"
          >
            Department Scope {scopedOrg.isDepartmentScope ? "*" : "(Optional)"}
          </label>
          <Select
            id="outcome-department"
            value={effectiveDepartmentId}
            disabled={!effectiveCampusId || scopedOrg.isDepartmentScope}
            onChange={(e) => setDepartmentId(e.target.value)}
          >
            {!scopedOrg.isDepartmentScope ? (
              <option value="">Campus-wide (All Departments)</option>
            ) : null}
            {visibleDepartments.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name} ({d.code})
              </option>
            ))}
          </Select>
          {error?.fieldErrors?.department_id ? (
            <p className="text-[12px] text-[var(--destructive)]">
              {error.fieldErrors.department_id}
            </p>
          ) : null}
        </div>
      </div>

      <div className="space-y-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 p-4">
        <div className="flex items-start gap-2 text-[12px] text-[var(--muted-foreground)]">
          <Info
            className="mt-0.5 size-4 shrink-0 text-[var(--primary)]"
            aria-hidden="true"
          />
          <span>
            Optional linked records must match this outcome&apos;s organizational scope
            under <code>M6-PO-10-B2-C1</code> (Publications and Patents must be{" "}
            <code>VERIFIED</code>). Financial figures remain excluded.
          </span>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {canPickSponsoredProjects ? (
            <PaginatedSearchSelect<SponsoredProjectRecord>
              id="outcome-sponsored-project"
              tenantId={tenantId}
              queryKeyScope={`outcome-sponsored-project-${effectiveCampusId || "all"}-${effectiveDepartmentId || "all"}`}
              enabled={canPickSponsoredProjects}
              value={sponsoredProjectId}
              onChange={setSponsoredProjectId}
              label="Linked Sponsored Project (Non-Financial)"
              placeholderOption="None (Optional)"
              searchLabel="Search sponsored projects"
              searchPlaceholder="Type sponsorship title..."
              emptyMessage="No scoped sponsored projects found."
              emptySearchMessage="No matching sponsored projects."
              errorTitle="Unable to load sponsored projects"
              preservedOption={preservedSponsoredProject}
              fetchPage={(params) =>
                listSponsoredProjects({
                  campus_id: effectiveCampusId || undefined,
                  department_id: effectiveDepartmentId || undefined,
                  search: params.search,
                  page: params.page,
                  page_size: params.pageSize,
                })
              }
              getOptionId={(sp) => sp.id}
              getOptionLabel={formatOutcomeSponsoredProjectOptionLabel}
            />
          ) : outcome?.sponsored_project ? (
            <div className="space-y-1 text-[12px]">
              <span className="font-medium text-[var(--foreground)]">
                Linked Sponsored Project
              </span>
              <div className="flex items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5">
                <span className="truncate">
                  {sponsoredProjectId ? outcome.sponsored_project.title : "Cleared"}
                </span>
                {sponsoredProjectId ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    onClick={() => setSponsoredProjectId("")}
                  >
                    Clear
                  </Button>
                ) : null}
              </div>
            </div>
          ) : null}

          {canPickMous ? (
            <PaginatedSearchSelect<MouAgreementRecord>
              id="outcome-mou"
              tenantId={tenantId}
              queryKeyScope={`outcome-mou-${effectiveCampusId || "all"}-${effectiveDepartmentId || "all"}`}
              enabled={canPickMous}
              value={mouId}
              onChange={setMouId}
              label="Linked MoU Agreement"
              placeholderOption="None (Optional)"
              searchLabel="Search MoUs"
              searchPlaceholder="Type MoU reference or title..."
              emptyMessage="No matching MoUs."
              emptySearchMessage="No matching MoUs."
              errorTitle="Unable to load MoUs"
              preservedOption={preservedMou}
              fetchPage={(params) =>
                listMous({
                  campus_id: effectiveCampusId || undefined,
                  department_id: effectiveDepartmentId || undefined,
                  search: params.search,
                  page: params.page,
                  page_size: params.pageSize,
                })
              }
              getOptionId={(m) => m.id}
              getOptionLabel={formatMouOptionLabel}
            />
          ) : null}

          {canPickResearchProjects ? (
            <PaginatedSearchSelect<ResearchProjectSummary>
              id="outcome-research-project"
              tenantId={tenantId}
              queryKeyScope={`outcome-research-project-${effectiveCampusId || "all"}-${effectiveDepartmentId || "all"}`}
              enabled={canPickResearchProjects}
              value={researchProjectId}
              onChange={setResearchProjectId}
              label="Linked Research Project"
              placeholderOption="None (Optional)"
              searchLabel="Search research projects"
              searchPlaceholder="Type project code or title..."
              emptyMessage="No matching research projects."
              emptySearchMessage="No matching research projects."
              errorTitle="Unable to load research projects"
              preservedOption={preservedResearchProject}
              fetchPage={(params) =>
                listResearchProjects({
                  campus_id: effectiveCampusId || undefined,
                  department_id: effectiveDepartmentId || undefined,
                  search: params.search,
                  page: params.page,
                  page_size: params.pageSize,
                }).then(toPaginatedSearchResult)
              }
              getOptionId={(rp) => rp.id}
              getOptionLabel={formatResearchProjectOptionLabel}
            />
          ) : null}

          {canPickPublications ? (
            <PaginatedSearchSelect<Publication>
              id="outcome-publication"
              tenantId={tenantId}
              queryKeyScope={`outcome-publication-${effectiveCampusId || "all"}-${effectiveDepartmentId || "all"}`}
              enabled={canPickPublications}
              value={publicationId}
              onChange={setPublicationId}
              label="Linked Verified Publication"
              placeholderOption="None (Optional)"
              searchLabel="Search VERIFIED publications"
              searchPlaceholder="Type title, DOI, or venue..."
              emptyMessage="No VERIFIED publications available."
              emptySearchMessage="No matching VERIFIED publications."
              errorTitle="Unable to load VERIFIED publications"
              preservedOption={preservedPublication}
              fetchPage={(params) =>
                listPublications({
                  verification_status: "VERIFIED",
                  campus_id: effectiveCampusId || undefined,
                  department_id: effectiveDepartmentId || undefined,
                  search: params.search,
                  page: params.page,
                  page_size: params.pageSize,
                }).then(toPaginatedSearchResult)
              }
              getOptionId={(pub) => pub.id}
              getOptionLabel={formatPublicationOptionLabel}
            />
          ) : null}

          {canPickPatents ? (
            <PaginatedSearchSelect<Patent>
              id="outcome-patent"
              tenantId={tenantId}
              queryKeyScope={`outcome-patent-${effectiveCampusId || "all"}-${effectiveDepartmentId || "all"}`}
              enabled={canPickPatents}
              value={patentId}
              onChange={setPatentId}
              label="Linked Verified Patent"
              placeholderOption="None (Optional)"
              searchLabel="Search VERIFIED patents"
              searchPlaceholder="Type title, application #, or patent #..."
              emptyMessage="No VERIFIED patents available."
              emptySearchMessage="No matching VERIFIED patents."
              errorTitle="Unable to load VERIFIED patents"
              preservedOption={preservedPatent}
              fetchPage={(params) =>
                listPatents({
                  verification_status: "VERIFIED",
                  campus_id: effectiveCampusId || undefined,
                  department_id: effectiveDepartmentId || undefined,
                  search: params.search,
                  page: params.page,
                  page_size: params.pageSize,
                }).then(toPaginatedSearchResult)
              }
              getOptionId={(pat) => pat.id}
              getOptionLabel={formatPatentOptionLabel}
            />
          ) : null}
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border)] pt-3">
        {!isEdit ? (
          <span className="font-mono text-[11px] text-[var(--muted-foreground)]">
            Idempotency-Key: {idempotencyKey}
          </span>
        ) : (
          <span className="font-mono text-[11px] text-[var(--muted-foreground)]">
            Lock Token: {expectedUpdatedAt}
          </span>
        )}
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            onClick={onClose}
            disabled={saveMutation.isPending}
          >
            Cancel
          </Button>
          <Button type="submit" isLoading={saveMutation.isPending}>
            {isEdit ? "Save Outcome Changes" : "Record Collaboration Outcome"}
          </Button>
        </div>
      </div>
    </form>
  );
}

export function OutcomeFormDialog({
  open,
  auth,
  can,
  canAny,
  outcome,
  onClose,
  onSaved,
}: {
  open: boolean;
  auth: AuthContextPayload | null;
  can: (perm: string) => boolean;
  canAny: (...perms: string[]) => boolean;
  outcome: CollaborationOutcomeRecord | null;
  onClose: () => void;
  onSaved: (saved: CollaborationOutcomeRecord, message: string) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={outcome ? `Edit Outcome: ${outcome.title}` : "Record Collaboration Outcome"}
      description="Non-financial, log-only outcome entry scoped to Campus, Department, or Tenant without document attachments or student PII."
      className="max-w-2xl"
    >
      {open ? (
        <OutcomeFormBody
          key={outcome?.id ?? "new-outcome"}
          auth={auth}
          can={can}
          canAny={canAny}
          outcome={outcome}
          onClose={onClose}
          onSaved={onSaved}
        />
      ) : null}
    </Dialog>
  );
}
