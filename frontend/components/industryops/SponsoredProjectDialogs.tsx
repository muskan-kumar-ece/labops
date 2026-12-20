"use client";

import {
  InfiniteData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  FileCheck2,
  GitBranch,
  Link2,
  RefreshCw,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { FormEvent, useRef, useState } from "react";

import {
  canQueryCompanyOptionsSelector,
  canQueryFacultyProfileSelector,
  canQueryMouSelector,
  filterM66ScopedOrgUnits,
  formatFacultyProfileOptionLabel,
  formatMouOptionLabel,
  INCUBATION_STAGE_LABELS,
  RESEARCH_PROJECT_TYPE_LABELS,
  SPONSORED_PROJECT_STATUS_LABELS,
  toPaginatedSearchResult,
} from "@/components/industryops/M66Helpers";
import { formatOrgScopeLabel } from "@/components/industryops/MouBadges";
import { PaginatedSearchSelect } from "@/components/industryops/PaginatedSearchSelect";
import { SponsoredProjectStatusBadge } from "@/components/industryops/SponsoredProjectBadges";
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
  CompanyOptionRecord,
  confirmSponsoredProjectSowUpload,
  createIndustryOpsIdempotencyKey,
  createSponsoredProject,
  formatCompanyOptionLabel,
  formatSponsorableResearchProjectOptionLabel,
  getSponsoredProject,
  IncubationStage,
  IndustryOpsFormError,
  listCompanyOptions,
  listIndustryOpsCampuses,
  listIndustryOpsDepartments,
  listMous,
  listSponsorableResearchProjectOptions,
  MouAgreementRecord,
  PaginatedResult,
  ResearchProjectStatus,
  ResearchProjectType,
  requestSponsoredProjectSowUploadUrl,
  SponsorableResearchProjectOptionRecord,
  SponsoredProjectRecord,
  SponsoredProjectSowConfirmResponse,
  SponsoredProjectStatus,
  toIndustryOpsFormError,
  updateSponsoredProject,
  validateSponsoredProjectSowPdfFile,
} from "@/lib/api/industryops";
import { paiseToRupeesInput, rupeesInputToPaise } from "@/lib/api/labops";
import {
  FacultyProfileSummary,
  formatPaiseToCurrency,
  listFacultyProfiles,
} from "@/lib/api/researchops";
import type { AuthContextPayload } from "@/lib/auth/types";

type ProjectLinkMode = "existing" | "inline";

function extractFieldError(
  formError: IndustryOpsFormError | null,
  field: string
): string | undefined {
  return formError?.fieldErrors?.[field];
}

function SponsoredProjectCreateFormBody({
  auth,
  canAny,
  onCreated,
  onClose,
}: {
  auth: AuthContextPayload | null;
  canAny: (...perms: string[]) => boolean;
  onCreated: (created: SponsoredProjectRecord) => void;
  onClose: () => void;
}) {
  const tenantId = auth?.active_tenant?.id ?? "";
  const membership = auth?.membership ?? null;
  const tenantTz = resolveSafeTimeZone(auth?.active_tenant?.timezone);
  const tenantToday = getTenantTodayIso(tenantTz);

  const canPickCompanies = canQueryCompanyOptionsSelector(canAny);
  const canPickMous = canQueryMouSelector(canAny);
  const canPickFaculty = canQueryFacultyProfileSelector(canAny);

  const queryClient = useQueryClient();
  const [idempotencyKey, setIdempotencyKey] = useState<string>(() =>
    createIndustryOpsIdempotencyKey()
  );
  const [title, setTitle] = useState("");
  const [status, setStatus] =
    useState<Exclude<SponsoredProjectStatus, "CANCELLED">>("PROPOSED");
  const [companyId, setCompanyId] = useState("");
  const [campusId, setCampusId] = useState("");
  const [departmentId, setDepartmentId] = useState("");
  const [mouId, setMouId] = useState("");
  const [amountInr, setAmountInr] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");

  const [linkMode, setLinkMode] = useState<ProjectLinkMode>("existing");
  const [existingProjectId, setExistingProjectId] = useState("");
  const [selectedExistingProject, setSelectedExistingProject] =
    useState<SponsorableResearchProjectOptionRecord | null>(null);
  const [loadedExistingProjects, setLoadedExistingProjects] = useState<
    Record<string, SponsorableResearchProjectOptionRecord>
  >({});

  const [inlineCode, setInlineCode] = useState("");
  const [inlineTitle, setInlineTitle] = useState("");
  const [inlineType, setInlineType] = useState<ResearchProjectType>("FACULTY_RESEARCH");
  const [inlineStatus, setInlineStatus] =
    useState<Extract<ResearchProjectStatus, "DRAFT" | "PROPOSED">>("DRAFT");
  const [inlineDeptId, setInlineDeptId] = useState("");
  const [inlinePiId, setInlinePiId] = useState("");
  const [inlineDescription, setInlineDescription] = useState("");
  const [inlineStartDate, setInlineStartDate] = useState("");
  const [inlineExpectedEndDate, setInlineExpectedEndDate] = useState("");
  const [trlLevel, setTrlLevel] = useState("3");
  const [incubationStage, setIncubationStage] = useState<IncubationStage>("IDEATION");
  const [targetSector, setTargetSector] = useState("");
  const [problemStatement, setProblemStatement] = useState("");

  const [formError, setFormError] = useState<IndustryOpsFormError | null>(null);

  const campusesQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-spon-create-campuses")
      : ["idle", "industryops-spon-create-campuses"],
    queryFn: listIndustryOpsCampuses,
    enabled: Boolean(tenantId),
  });

  const departmentsQuery = useQuery({
    queryKey: tenantId
      ? tenantQueryKey(tenantId, "industryops-spon-create-departments")
      : ["idle", "industryops-spon-create-departments"],
    queryFn: listIndustryOpsDepartments,
    enabled: Boolean(tenantId),
  });

  const scopedOrgs = filterM66ScopedOrgUnits(
    campusesQuery.data ?? [],
    departmentsQuery.data ?? [],
    membership
  );

  const effectiveCampusId = campusId || scopedOrgs.defaultCampusId;
  const effectiveDepartmentId =
    departmentId || (scopedOrgs.isDepartmentScope ? scopedOrgs.defaultDepartmentId : "");
  const effectiveInlineDeptId = inlineDeptId || effectiveDepartmentId;
  const inlineDeptObj = scopedOrgs.departments.find(
    (d) => d.id === effectiveInlineDeptId
  );
  const rpSelectorScope = `sp-rp-options-${effectiveCampusId || "any"}-${effectiveDepartmentId || "any"}-${status}`;

  function findLoadedExistingProject(
    targetId: string
  ): SponsorableResearchProjectOptionRecord | null {
    if (!targetId) {
      return null;
    }
    if (selectedExistingProject && selectedExistingProject.id === targetId) {
      return selectedExistingProject;
    }
    const indexed = loadedExistingProjects[targetId];
    if (indexed) {
      return indexed;
    }
    const cachedQueries = queryClient.getQueriesData<
      InfiniteData<PaginatedResult<SponsorableResearchProjectOptionRecord>>
    >({
      queryKey: tenantId
        ? tenantQueryKey(tenantId, rpSelectorScope)
        : ["idle", rpSelectorScope],
    });
    for (const [, data] of cachedQueries) {
      for (const page of data?.pages ?? []) {
        const matched = page.results.find((item) => item.id === targetId);
        if (matched) {
          return matched;
        }
      }
    }
    return null;
  }

  const visibleCampuses = scopedOrgs.campuses;
  const visibleDepartments = effectiveCampusId
    ? scopedOrgs.departments.filter((d) => d.campus_id === effectiveCampusId)
    : scopedOrgs.departments;

  const createMutation = useMutation({
    mutationFn: async () => {
      const cleanTitle = title.trim();
      if (!cleanTitle) {
        throw new Error("Sponsored project title is required.");
      }
      if (!companyId.trim()) {
        throw new Error("Select a non-INACTIVE partner company.");
      }
      const amountPaise = rupeesInputToPaise(amountInr);
      if (amountPaise <= 0) {
        throw new Error("Sponsorship amount must be greater than ₹0.00.");
      }
      if (startDate && endDate && endDate < startDate) {
        throw new Error("End date cannot precede start date.");
      }
      if (status === "COMPLETED") {
        if (!endDate) {
          throw new Error(
            "Direct historical COMPLETED sponsorship creation requires an end date."
          );
        }
        if (endDate > tenantToday) {
          throw new Error(
            `Historical COMPLETED end date cannot exceed institution today (${tenantToday} in ${tenantTz}).`
          );
        }
      }

      let resolvedCampusId: string | undefined = effectiveCampusId || undefined;
      let resolvedDepartmentId: string | undefined = effectiveDepartmentId || undefined;

      if (linkMode === "existing") {
        const cleanExistingId = existingProjectId.trim();
        if (!cleanExistingId) {
          throw new Error(
            "Select an eligible ResearchProject or switch to Create New Research Project."
          );
        }
        const matchedProject = findLoadedExistingProject(cleanExistingId);
        if (matchedProject) {
          if (resolvedCampusId && resolvedCampusId !== matchedProject.campus_id) {
            throw new Error(
              "Selected sponsorship campus must match the linked ResearchProject campus."
            );
          }
          if (
            resolvedDepartmentId &&
            resolvedDepartmentId !== matchedProject.department_id
          ) {
            throw new Error(
              "Selected sponsorship department must match the linked ResearchProject department."
            );
          }
          if (resolvedCampusId || resolvedDepartmentId) {
            resolvedCampusId = resolvedCampusId ?? matchedProject.campus_id;
            resolvedDepartmentId = resolvedDepartmentId ?? matchedProject.department_id;
          }
        }
        return createSponsoredProject(
          {
            company_id: companyId.trim(),
            mou_id: mouId.trim() || null,
            ...(resolvedCampusId !== undefined ? { campus_id: resolvedCampusId } : {}),
            ...(resolvedDepartmentId !== undefined
              ? { department_id: resolvedDepartmentId }
              : {}),
            title: cleanTitle,
            sponsorship_amount_paise: amountPaise,
            start_date: startDate || null,
            end_date: endDate || null,
            status,
            research_project_id: cleanExistingId,
            create_research_project: null,
          },
          { idempotencyKey }
        );
      }

      const cleanCode = inlineCode.trim();
      const cleanInlineTitle = inlineTitle.trim();
      if (!cleanCode) {
        throw new Error("Inline ResearchProject code is required.");
      }
      if (!cleanInlineTitle) {
        throw new Error("Inline ResearchProject title is required.");
      }
      if (!effectiveInlineDeptId) {
        throw new Error("Select a hosting Department for the inline ResearchProject.");
      }
      if (inlineType === "FACULTY_RESEARCH" && !inlinePiId.trim()) {
        throw new Error(
          "Principal Investigator is required for inline FACULTY_RESEARCH projects."
        );
      }

      const inlineEffectiveCampusId =
        inlineDeptObj?.campus_id || resolvedCampusId || null;
      if (resolvedDepartmentId && resolvedDepartmentId !== effectiveInlineDeptId) {
        throw new Error(
          "Sponsorship department must match the inline ResearchProject department."
        );
      }
      const enforcedInlineStatus: ResearchProjectStatus =
        inlineType === "INNOVATION" ? "DRAFT" : inlineStatus;

      let innovationPayload: {
        problem_statement: string;
        trl_level: number;
        incubation_stage: IncubationStage;
        target_sector: string;
      } | null = null;
      if (inlineType === "INNOVATION") {
        const parsedTrl = Number(trlLevel);
        if (!Number.isInteger(parsedTrl) || parsedTrl < 1 || parsedTrl > 9) {
          throw new Error("Innovation TRL level must be an integer between 1 and 9.");
        }
        innovationPayload = {
          problem_statement: problemStatement.trim(),
          trl_level: parsedTrl,
          incubation_stage: incubationStage,
          target_sector: targetSector.trim(),
        };
      }

      return createSponsoredProject(
        {
          company_id: companyId.trim(),
          mou_id: mouId.trim() || null,
          campus_id: inlineEffectiveCampusId,
          department_id: effectiveInlineDeptId,
          title: cleanTitle,
          sponsorship_amount_paise: amountPaise,
          start_date: startDate || null,
          end_date: endDate || null,
          status,
          research_project_id: null,
          create_research_project: {
            department_id: effectiveInlineDeptId,
            campus_id: inlineEffectiveCampusId,
            project_code: cleanCode,
            title: cleanInlineTitle,
            description: inlineDescription.trim(),
            project_type: inlineType,
            principal_investigator_id: inlinePiId.trim() || null,
            initial_status: enforcedInlineStatus,
            start_date: inlineStartDate || null,
            expected_end_date: inlineExpectedEndDate || null,
            innovation: innovationPayload,
          },
        },
        { idempotencyKey }
      );
    },
    onSuccess: (created) => {
      onCreated(created);
    },
    onError: (err) => {
      const parsed = toIndustryOpsFormError(err, "Unable to create sponsored project.");
      if (parsed.status && parsed.status >= 400 && parsed.status < 500) {
        setIdempotencyKey(createIndustryOpsIdempotencyKey());
      }
      setFormError(parsed);
    },
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setFormError(null);
    createMutation.mutate();
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {formError ? (
        <ErrorState
          title={
            formError.code === "IDEMPOTENCY_KEY_MISMATCH"
              ? "Idempotency key conflict — reset key before submitting new values"
              : "Could not create sponsored project"
          }
          message={formError.message}
          requestId={formError.requestId}
        />
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/60 px-3 py-2 text-[12px]">
        <div className="min-w-0">
          <span className="font-medium text-[var(--foreground)]">
            Request Idempotency-Key:
          </span>{" "}
          <code className="break-all font-mono text-[11px] text-[var(--muted-foreground)]">
            {idempotencyKey}
          </code>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => {
            setIdempotencyKey(createIndustryOpsIdempotencyKey());
            setFormError(null);
          }}
        >
          <RefreshCw className="size-3.5" aria-hidden="true" />
          <span>New Key</span>
        </Button>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="space-y-1 sm:col-span-2">
          <label
            htmlFor="sp-create-title"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Sponsorship Title
          </label>
          <Input
            id="sp-create-title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            maxLength={220}
            placeholder="e.g., Autonomous Edge Sensing Grant 2026"
            required
          />
          {extractFieldError(formError, "title") ? (
            <p className="text-[11px] text-[var(--destructive)]">
              {extractFieldError(formError, "title")}
            </p>
          ) : null}
        </div>

        <div className="sm:col-span-2">
          {canPickCompanies ? (
            <PaginatedSearchSelect<CompanyOptionRecord>
              id="sp-create-company"
              tenantId={tenantId}
              queryKeyScope="sp-create-companies"
              enabled={Boolean(tenantId)}
              value={companyId}
              onChange={(next) => {
                setCompanyId(next);
                setMouId("");
              }}
              required
              label="Partner Company (PROSPECT or ACTIVE)"
              placeholderOption="Select partner company..."
              searchLabel="Search partner companies"
              searchPlaceholder="Search active partners by name, sector, or city..."
              emptyMessage="No eligible non-INACTIVE partner companies found."
              emptySearchMessage="No matching partner companies found"
              errorTitle="Unable to load partner companies"
              fetchPage={({ search, page, pageSize }) =>
                listCompanyOptions({ search, page, page_size: pageSize })
              }
              getOptionId={(c) => c.id}
              getOptionLabel={formatCompanyOptionLabel}
            />
          ) : (
            <div className="space-y-1">
              <label
                htmlFor="sp-create-company-uuid"
                className="block text-[12px] font-medium text-[var(--foreground)]"
              >
                Partner Company UUID
              </label>
              <Input
                id="sp-create-company-uuid"
                value={companyId}
                onChange={(e) => setCompanyId(e.target.value)}
                placeholder="Paste non-INACTIVE Company UUID"
                required
              />
              <p className="text-[11px] text-[var(--muted-foreground)]">
                Directory selector requires <code>industryops.companies.view</code>,{" "}
                <code>industryops.companies.manage</code>, or{" "}
                <code>industryops.visits.manage</code>.
              </p>
            </div>
          )}
        </div>

        <div className="space-y-1">
          <label
            htmlFor="sp-create-status"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Initial Sponsorship Status
          </label>
          <Select
            id="sp-create-status"
            value={status}
            onChange={(e) =>
              setStatus(e.target.value as Exclude<SponsoredProjectStatus, "CANCELLED">)
            }
          >
            <option value="PROPOSED">Proposed (Default)</option>
            <option value="ACTIVE">Active (Signed & Ongoing)</option>
            <option value="COMPLETED">Completed (Historical Backfill)</option>
          </Select>
          {status === "COMPLETED" ? (
            <p className="text-[11px] text-[var(--warning)]">
              Historical backfill requires End Date &lt;= today ({tenantToday}).
            </p>
          ) : null}
        </div>

        <div className="space-y-1">
          <label
            htmlFor="sp-create-amount-inr"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Committed Amount (INR, Tax-Exclusive)
          </label>
          <Input
            id="sp-create-amount-inr"
            type="text"
            inputMode="decimal"
            value={amountInr}
            onChange={(e) => setAmountInr(e.target.value)}
            placeholder="e.g., 500000.00"
            required
          />
          <p className="text-[11px] text-[var(--muted-foreground)]">
            Must be strictly positive (&gt; ₹0.00; stored in integer paise).
          </p>
        </div>

        <div className="space-y-1">
          <label
            htmlFor="sp-create-campus"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Campus Scope
          </label>
          <Select
            id="sp-create-campus"
            value={effectiveCampusId}
            onChange={(e) => {
              const nextCampus = e.target.value;
              setCampusId(nextCampus);
              setDepartmentId("");
              if (linkMode === "existing") {
                setExistingProjectId("");
                setSelectedExistingProject(null);
              }
            }}
            disabled={scopedOrgs.isDepartmentScope}
          >
            {scopedOrgs.isTenantScope ? (
              <option value="">All / Match Linked Project Campus</option>
            ) : (
              <option value="">Select campus...</option>
            )}
            {visibleCampuses.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} ({c.code})
              </option>
            ))}
          </Select>
        </div>

        <div className="space-y-1">
          <label
            htmlFor="sp-create-department"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Department Scope
          </label>
          <Select
            id="sp-create-department"
            value={effectiveDepartmentId}
            onChange={(e) => {
              const nextDept = e.target.value;
              setDepartmentId(nextDept);
              const dept = scopedOrgs.departments.find((d) => d.id === nextDept);
              if (dept && !effectiveCampusId) {
                setCampusId(dept.campus_id);
              }
              if (nextDept) {
                setInlineDeptId(nextDept);
              }
              if (linkMode === "existing") {
                setExistingProjectId("");
                setSelectedExistingProject(null);
              }
            }}
            disabled={scopedOrgs.isDepartmentScope}
          >
            <option value="">
              {scopedOrgs.isDepartmentScope
                ? "Assigned department"
                : "Select / Match Linked Project Department"}
            </option>
            {visibleDepartments.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name} ({d.code})
              </option>
            ))}
          </Select>
        </div>

        <div className="space-y-1">
          <label
            htmlFor="sp-create-start-date"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Start Date (Optional)
          </label>
          <Input
            id="sp-create-start-date"
            type="date"
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
          />
        </div>

        <div className="space-y-1">
          <label
            htmlFor="sp-create-end-date"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            End Date {status === "COMPLETED" ? "(Required for Backfill)" : "(Optional)"}
          </label>
          <Input
            id="sp-create-end-date"
            type="date"
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
            required={status === "COMPLETED"}
          />
        </div>

        <div className="sm:col-span-2">
          {canPickMous ? (
            <PaginatedSearchSelect<MouAgreementRecord>
              id="sp-create-mou"
              tenantId={tenantId}
              queryKeyScope={`sp-create-mous-${companyId || "all"}`}
              enabled={Boolean(tenantId && companyId)}
              value={mouId}
              onChange={setMouId}
              label="Governing MoU Agreement (Optional)"
              placeholderOption={
                companyId
                  ? "No linked MoU (standalone sponsorship)..."
                  : "Select partner company first..."
              }
              searchLabel="Search partner MoUs"
              searchPlaceholder="Search MoU reference or title..."
              emptyMessage="No MoUs found for the selected partner company."
              emptySearchMessage="No matching MoUs found"
              errorTitle="Unable to load partner MoUs"
              fetchPage={({ search, page, pageSize }) =>
                listMous({
                  company_id: companyId || undefined,
                  search,
                  page,
                  page_size: pageSize,
                })
              }
              getOptionId={(m) => m.id}
              getOptionLabel={formatMouOptionLabel}
            />
          ) : (
            <div className="space-y-1">
              <label
                htmlFor="sp-create-mou-uuid"
                className="block text-[12px] font-medium text-[var(--foreground)]"
              >
                Governing MoU UUID (Optional)
              </label>
              <Input
                id="sp-create-mou-uuid"
                value={mouId}
                onChange={(e) => setMouId(e.target.value)}
                placeholder="Optional enclosing MoU UUID"
              />
            </div>
          )}
        </div>
      </div>

      {/* XOR ResearchProject Link vs Inline Bounded Creation */}
      <div className="space-y-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--muted)]/40 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <p className="text-[13px] font-semibold text-[var(--foreground)]">
              Linked ResearchOps Execution Project (1:1 Required)
            </p>
            <p className="text-[11px] text-[var(--muted-foreground)]">
              Link an existing unsponsored ResearchProject in exact scope OR create a new
              DRAFT/PROPOSED project atomically.
            </p>
          </div>
          <div className="flex gap-2">
            <Button
              type="button"
              size="sm"
              variant={linkMode === "existing" ? "primary" : "outline"}
              onClick={() => {
                setLinkMode("existing");
                setFormError(null);
              }}
            >
              <Link2 className="size-3.5" aria-hidden="true" />
              <span>Link Existing</span>
            </Button>
            <Button
              type="button"
              size="sm"
              variant={linkMode === "inline" ? "primary" : "outline"}
              onClick={() => {
                setLinkMode("inline");
                setFormError(null);
              }}
            >
              <GitBranch className="size-3.5" aria-hidden="true" />
              <span>Create Inline Project</span>
            </Button>
          </div>
        </div>

        {linkMode === "existing" ? (
          <div className="space-y-2">
            <PaginatedSearchSelect<SponsorableResearchProjectOptionRecord>
              id="sp-create-rp-existing"
              tenantId={tenantId}
              queryKeyScope={rpSelectorScope}
              enabled={Boolean(tenantId)}
              value={existingProjectId}
              onChange={(nextId) => {
                setExistingProjectId(nextId);
                setSelectedExistingProject(
                  nextId ? findLoadedExistingProject(nextId) : null
                );
              }}
              required
              label="Eligible Existing Research Project"
              placeholderOption="Select unsponsored ResearchProject..."
              searchLabel="Search sponsorable research projects"
              searchPlaceholder="Search by project code or title..."
              emptyMessage={
                status === "COMPLETED"
                  ? "No eligible unsponsored projects found in scope (COMPLETED projects eligible for backfill)."
                  : "No eligible unsponsored projects found (DRAFT..ON_HOLD; COMPLETED allowed only on historical backfill)."
              }
              emptySearchMessage="No matching sponsorable projects found"
              errorTitle="Unable to load sponsorable research projects"
              fetchPage={async ({ search, page, pageSize }) => {
                const res = await listSponsorableResearchProjectOptions({
                  campus_id: effectiveCampusId || undefined,
                  department_id: effectiveDepartmentId || undefined,
                  target_status: status,
                  search,
                  page,
                  page_size: pageSize,
                });
                if (res.results.length > 0) {
                  setLoadedExistingProjects((prev) => {
                    let changed = false;
                    const next = { ...prev };
                    for (const item of res.results) {
                      if (next[item.id] !== item) {
                        next[item.id] = item;
                        changed = true;
                      }
                    }
                    return changed ? next : prev;
                  });
                }
                const found = res.results.find((r) => r.id === existingProjectId);
                if (found) {
                  setSelectedExistingProject(found);
                }
                return res;
              }}
              getOptionId={(rp) => rp.id}
              getOptionLabel={formatSponsorableResearchProjectOptionLabel}
            />
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label
                htmlFor="sp-create-rp-code"
                className="block text-[12px] font-medium text-[var(--foreground)]"
              >
                New Project Code
              </label>
              <Input
                id="sp-create-rp-code"
                value={inlineCode}
                onChange={(e) => setInlineCode(e.target.value)}
                maxLength={48}
                placeholder="e.g., SPON-IOT-2026-01"
                required
              />
            </div>

            <div className="space-y-1">
              <label
                htmlFor="sp-create-rp-department"
                className="block text-[12px] font-medium text-[var(--foreground)]"
              >
                Project Department
              </label>
              <Select
                id="sp-create-rp-department"
                value={effectiveInlineDeptId}
                onChange={(e) => {
                  const nextDept = e.target.value;
                  setInlineDeptId(nextDept);
                  const dept = scopedOrgs.departments.find((d) => d.id === nextDept);
                  if (dept) {
                    setCampusId(dept.campus_id);
                    setDepartmentId(dept.id);
                  }
                }}
                disabled={scopedOrgs.isDepartmentScope}
                required
              >
                <option value="">Select hosting department...</option>
                {visibleDepartments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} ({d.code})
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1 sm:col-span-2">
              <label
                htmlFor="sp-create-rp-title"
                className="block text-[12px] font-medium text-[var(--foreground)]"
              >
                Research Project Title
              </label>
              <Input
                id="sp-create-rp-title"
                value={inlineTitle}
                onChange={(e) => setInlineTitle(e.target.value)}
                maxLength={255}
                placeholder="Internal ResearchOps project title"
                required
              />
            </div>

            <div className="space-y-1">
              <label
                htmlFor="sp-create-rp-type"
                className="block text-[12px] font-medium text-[var(--foreground)]"
              >
                Project Type
              </label>
              <Select
                id="sp-create-rp-type"
                value={inlineType}
                onChange={(e) => {
                  const nextType = e.target.value as ResearchProjectType;
                  setInlineType(nextType);
                  if (nextType === "INNOVATION") {
                    setInlineStatus("DRAFT");
                  }
                }}
              >
                {(Object.keys(RESEARCH_PROJECT_TYPE_LABELS) as ResearchProjectType[]).map(
                  (t) => (
                    <option key={t} value={t}>
                      {RESEARCH_PROJECT_TYPE_LABELS[t]}
                    </option>
                  )
                )}
              </Select>
            </div>

            <div className="space-y-1">
              <label
                htmlFor="sp-create-rp-status"
                className="block text-[12px] font-medium text-[var(--foreground)]"
              >
                Inline Initial Status
              </label>
              <Select
                id="sp-create-rp-status"
                value={inlineType === "INNOVATION" ? "DRAFT" : inlineStatus}
                onChange={(e) =>
                  setInlineStatus(
                    e.target.value as Extract<ResearchProjectStatus, "DRAFT" | "PROPOSED">
                  )
                }
                disabled={inlineType === "INNOVATION"}
              >
                <option value="DRAFT">DRAFT (No project quota consumed)</option>
                <option value="PROPOSED">
                  PROPOSED (Enforces GOV-004 project quota)
                </option>
              </Select>
              {inlineType === "INNOVATION" ? (
                <p className="text-[11px] text-[var(--warning)]">
                  INNOVATION projects start strictly in DRAFT while GOV-004 quota policy
                  remains pending.
                </p>
              ) : null}
            </div>

            <div className="sm:col-span-2">
              {canPickFaculty ? (
                <PaginatedSearchSelect<FacultyProfileSummary>
                  id="sp-create-rp-pi"
                  tenantId={tenantId}
                  queryKeyScope={`sp-create-faculty-${effectiveInlineDeptId || "all"}`}
                  enabled={Boolean(tenantId)}
                  value={inlinePiId}
                  onChange={setInlinePiId}
                  required={inlineType === "FACULTY_RESEARCH"}
                  label={`Principal Investigator ${inlineType === "FACULTY_RESEARCH" ? "(Required)" : "(Optional)"}`}
                  placeholderOption="Select faculty profile..."
                  searchLabel="Search faculty profiles"
                  searchPlaceholder="Search faculty name or employee code..."
                  emptyMessage="No active faculty profiles found in scope."
                  emptySearchMessage="No matching faculty profiles found"
                  errorTitle="Unable to load faculty profiles"
                  fetchPage={({ search, page, pageSize }) =>
                    listFacultyProfiles({
                      department_id: effectiveInlineDeptId || undefined,
                      search,
                      page,
                      page_size: pageSize,
                    }).then(toPaginatedSearchResult)
                  }
                  getOptionId={(f) => f.membership_id}
                  getOptionLabel={formatFacultyProfileOptionLabel}
                />
              ) : (
                <div className="space-y-1">
                  <label
                    htmlFor="sp-create-rp-pi-uuid"
                    className="block text-[12px] font-medium text-[var(--foreground)]"
                  >
                    Principal Investigator Membership UUID{" "}
                    {inlineType === "FACULTY_RESEARCH" ? "(Required)" : "(Optional)"}
                  </label>
                  <Input
                    id="sp-create-rp-pi-uuid"
                    value={inlinePiId}
                    onChange={(e) => setInlinePiId(e.target.value)}
                    placeholder="Principal Investigator Membership UUID"
                    required={inlineType === "FACULTY_RESEARCH"}
                  />
                  <p className="text-[11px] text-[var(--muted-foreground)]">
                    Faculty picker requires <code>researchops.projects.view</code> or{" "}
                    <code>researchops.profiles.manage</code>.
                  </p>
                </div>
              )}
            </div>

            <div className="space-y-1">
              <label
                htmlFor="sp-create-rp-start"
                className="block text-[12px] font-medium text-[var(--foreground)]"
              >
                Project Start Date (Optional)
              </label>
              <Input
                id="sp-create-rp-start"
                type="date"
                value={inlineStartDate}
                onChange={(e) => setInlineStartDate(e.target.value)}
              />
            </div>

            <div className="space-y-1">
              <label
                htmlFor="sp-create-rp-end"
                className="block text-[12px] font-medium text-[var(--foreground)]"
              >
                Expected End Date (Optional)
              </label>
              <Input
                id="sp-create-rp-end"
                type="date"
                value={inlineExpectedEndDate}
                onChange={(e) => setInlineExpectedEndDate(e.target.value)}
              />
            </div>

            <div className="space-y-1 sm:col-span-2">
              <label
                htmlFor="sp-create-rp-description"
                className="block text-[12px] font-medium text-[var(--foreground)]"
              >
                Project Summary (Optional)
              </label>
              <textarea
                id="sp-create-rp-description"
                rows={2}
                value={inlineDescription}
                onChange={(e) => setInlineDescription(e.target.value)}
                className="w-full rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--card)] px-3 py-2 text-[14px] text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                placeholder="Technical scope and deliverables executed inside ResearchOps"
              />
            </div>

            {inlineType === "INNOVATION" ? (
              <div className="grid grid-cols-1 gap-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--card)] p-3 sm:col-span-2 sm:grid-cols-2">
                <div className="flex items-center gap-1.5 text-[12px] font-semibold text-[var(--foreground)] sm:col-span-2">
                  <Sparkles
                    className="size-3.5 text-[var(--primary)]"
                    aria-hidden="true"
                  />
                  <span>Innovation Metadata (Required for INNOVATION Projects)</span>
                </div>
                <div className="space-y-1">
                  <label
                    htmlFor="sp-create-rp-trl"
                    className="block text-[12px] font-medium text-[var(--foreground)]"
                  >
                    TRL Level (1–9)
                  </label>
                  <Input
                    id="sp-create-rp-trl"
                    type="number"
                    min={1}
                    max={9}
                    value={trlLevel}
                    onChange={(e) => setTrlLevel(e.target.value)}
                    required
                  />
                </div>
                <div className="space-y-1">
                  <label
                    htmlFor="sp-create-rp-stage"
                    className="block text-[12px] font-medium text-[var(--foreground)]"
                  >
                    Incubation Stage
                  </label>
                  <Select
                    id="sp-create-rp-stage"
                    value={incubationStage}
                    onChange={(e) =>
                      setIncubationStage(e.target.value as IncubationStage)
                    }
                  >
                    {(Object.keys(INCUBATION_STAGE_LABELS) as IncubationStage[]).map(
                      (st) => (
                        <option key={st} value={st}>
                          {INCUBATION_STAGE_LABELS[st]}
                        </option>
                      )
                    )}
                  </Select>
                </div>
                <div className="space-y-1 sm:col-span-2">
                  <label
                    htmlFor="sp-create-rp-sector"
                    className="block text-[12px] font-medium text-[var(--foreground)]"
                  >
                    Target Sector
                  </label>
                  <Input
                    id="sp-create-rp-sector"
                    value={targetSector}
                    onChange={(e) => setTargetSector(e.target.value)}
                    maxLength={120}
                    placeholder="e.g., Industrial IoT / CleanTech"
                  />
                </div>
                <div className="space-y-1 sm:col-span-2">
                  <label
                    htmlFor="sp-create-rp-problem"
                    className="block text-[12px] font-medium text-[var(--foreground)]"
                  >
                    Problem Statement
                  </label>
                  <textarea
                    id="sp-create-rp-problem"
                    rows={2}
                    value={problemStatement}
                    onChange={(e) => setProblemStatement(e.target.value)}
                    className="w-full rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--card)] px-3 py-2 text-[14px] text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                    placeholder="Core technical challenge addressed by this venture"
                  />
                </div>
              </div>
            ) : null}
          </div>
        )}
      </div>

      <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] pt-4">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={createMutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" isLoading={createMutation.isPending}>
          Create Sponsored Project
        </Button>
      </div>
    </form>
  );
}

export function SponsoredProjectCreateDialog({
  open,
  auth,
  canAny,
  onClose,
  onCreated,
}: {
  open: boolean;
  auth: AuthContextPayload | null;
  canAny: (...perms: string[]) => boolean;
  onClose: () => void;
  onCreated: (created: SponsoredProjectRecord) => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Create Sponsored Project"
      description="Initiate a hybrid org-scoped corporate sponsorship linked 1:1 to a ResearchProject with mandatory Idempotency-Key."
      className="max-w-2xl"
    >
      {open ? (
        <SponsoredProjectCreateFormBody
          auth={auth}
          canAny={canAny}
          onClose={onClose}
          onCreated={onCreated}
        />
      ) : null}
    </Dialog>
  );
}

function SponsoredProjectEditFormBody({
  tenantId,
  project,
  canPickMous,
  onSaved,
  onClose,
}: {
  tenantId: string;
  project: SponsoredProjectRecord;
  canPickMous: boolean;
  onSaved: (updated: SponsoredProjectRecord, message: string) => void;
  onClose: () => void;
}) {
  const [activeProject, setActiveProject] = useState<SponsoredProjectRecord>(project);
  const [title, setTitle] = useState(project.title);
  const [mouId, setMouId] = useState(project.mou_id ?? "");
  const [startDate, setStartDate] = useState(project.start_date ?? "");
  const [endDate, setEndDate] = useState(project.end_date ?? "");
  const [status, setStatus] = useState<SponsoredProjectStatus>(project.status);
  const [amountInr, setAmountInr] = useState(() =>
    paiseToRupeesInput(project.sponsorship_amount_paise)
  );
  const [amendmentReason, setAmendmentReason] = useState("");
  const [formError, setFormError] = useState<IndustryOpsFormError | null>(null);
  const [reloading, setReloading] = useState(false);

  const isActiveState = activeProject.status === "ACTIVE";
  const parsedAmountPaise = (() => {
    try {
      return rupeesInputToPaise(amountInr);
    } catch {
      return -1;
    }
  })();
  const amountChanged = parsedAmountPaise !== activeProject.sponsorship_amount_paise;

  const allowedTransitions: SponsoredProjectStatus[] =
    activeProject.status === "PROPOSED"
      ? ["PROPOSED", "ACTIVE", "CANCELLED"]
      : activeProject.status === "ACTIVE"
        ? ["ACTIVE", "COMPLETED", "CANCELLED"]
        : [activeProject.status];

  const mutation = useMutation({
    mutationFn: async () => {
      const cleanTitle = title.trim();
      if (!cleanTitle) {
        throw new Error("Sponsored project title cannot be blank.");
      }
      const nextPaise = rupeesInputToPaise(amountInr);
      if (nextPaise <= 0) {
        throw new Error("Sponsorship amount must be greater than ₹0.00.");
      }
      if (startDate && endDate && endDate < startDate) {
        throw new Error("End date cannot precede start date.");
      }
      if (isActiveState && nextPaise !== activeProject.sponsorship_amount_paise) {
        if (!amendmentReason.trim()) {
          throw new Error(
            "An audited amendment reason is required to amend an ACTIVE sponsorship amount."
          );
        }
      }

      const payload: Parameters<typeof updateSponsoredProject>[1] = {
        title: cleanTitle,
        mou_id: mouId.trim() || null,
        start_date: startDate || null,
        end_date: endDate || null,
        status,
        expected_updated_at: activeProject.updated_at,
      };
      if (nextPaise !== activeProject.sponsorship_amount_paise) {
        payload.sponsorship_amount_paise = nextPaise;
        if (amendmentReason.trim()) {
          payload.amendment_reason = amendmentReason.trim();
        }
      }

      return updateSponsoredProject(activeProject.id, payload);
    },
    onSuccess: (updated) => {
      const msg =
        updated.status !== activeProject.status
          ? `Sponsored project transitioned to ${updated.status}.`
          : updated.sponsorship_amount_paise !== activeProject.sponsorship_amount_paise
            ? `Updated and audited sponsorship commitment (${formatPaiseToCurrency(updated.sponsorship_amount_paise)}).`
            : "Saved sponsored project changes.";
      onSaved(updated, msg);
    },
    onError: (err) => {
      setFormError(toIndustryOpsFormError(err, "Unable to update sponsored project."));
    },
  });

  async function handleReloadLatest() {
    setReloading(true);
    setFormError(null);
    try {
      const latest = await getSponsoredProject(activeProject.id);
      setActiveProject(latest);
      setTitle(latest.title);
      setMouId(latest.mou_id ?? "");
      setStartDate(latest.start_date ?? "");
      setEndDate(latest.end_date ?? "");
      setStatus(latest.status);
      setAmountInr(paiseToRupeesInput(latest.sponsorship_amount_paise));
      setAmendmentReason("");
    } catch (err) {
      setFormError(
        toIndustryOpsFormError(err, "Unable to reload latest sponsored project.")
      );
    } finally {
      setReloading(false);
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setFormError(null);
    mutation.mutate();
  }

  const isConflict = formError?.code === "CONFLICT";
  const preservedMouOption = activeProject.mou_id
    ? {
        id: activeProject.mou_id,
        label: `${activeProject.mou_reference_number ?? activeProject.mou_id} — ${
          activeProject.mou_title ?? "Linked MoU"
        } (${activeProject.mou_status ?? "Historical"})`,
      }
    : null;

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {formError ? (
        <div className="space-y-2">
          <ErrorState
            title={
              isConflict
                ? "Stale update detected (409 Conflict)"
                : "Could not save sponsored project"
            }
            message={formError.message}
            requestId={formError.requestId}
          />
          {isConflict ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleReloadLatest}
              isLoading={reloading}
            >
              <RefreshCw className="size-3.5" aria-hidden="true" />
              <span>Reload Latest Record</span>
            </Button>
          ) : null}
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/60 p-3 text-[12px] sm:grid-cols-2">
        <div>
          <p className="text-[var(--muted-foreground)]">Partner Company</p>
          <p className="font-semibold text-[var(--foreground)]">
            {activeProject.company_name ?? activeProject.company_id}
          </p>
        </div>
        <div>
          <p className="text-[var(--muted-foreground)]">Organizational Scope</p>
          <p className="font-semibold text-[var(--foreground)]">
            {formatOrgScopeLabel(
              activeProject.campus_name,
              activeProject.department_name
            )}
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="space-y-1 sm:col-span-2">
          <label
            htmlFor="sp-edit-title"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Sponsorship Title
          </label>
          <Input
            id="sp-edit-title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            maxLength={220}
            required
          />
        </div>

        <div className="space-y-1">
          <label
            htmlFor="sp-edit-status"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Lifecycle Status
          </label>
          <Select
            id="sp-edit-status"
            value={status}
            onChange={(e) => setStatus(e.target.value as SponsoredProjectStatus)}
          >
            {allowedTransitions.map((st) => (
              <option key={st} value={st}>
                {SPONSORED_PROJECT_STATUS_LABELS[st]}
              </option>
            ))}
          </Select>
          {status === "CANCELLED" ? (
            <p className="text-[11px] text-[var(--warning)]">
              CANCELLED is terminal and immutable. The linked ResearchProject remains
              intact and will NOT be cancelled or deleted.
            </p>
          ) : null}
        </div>

        <div className="space-y-1">
          <label
            htmlFor="sp-edit-amount-inr"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Financial Commitment (INR)
          </label>
          <Input
            id="sp-edit-amount-inr"
            type="text"
            inputMode="decimal"
            value={amountInr}
            onChange={(e) => setAmountInr(e.target.value)}
            required
          />
          <p className="text-[11px] text-[var(--muted-foreground)]">
            Current: {formatPaiseToCurrency(activeProject.sponsorship_amount_paise)}
          </p>
        </div>

        {isActiveState && amountChanged ? (
          <div className="space-y-1.5 rounded-[var(--radius-md)] border border-[var(--warning)] bg-[var(--warning-subtle)] p-3 sm:col-span-2">
            <div className="flex items-center gap-2 text-[12px] font-semibold text-[var(--foreground)]">
              <ShieldAlert
                className="size-4 shrink-0 text-[var(--warning)]"
                aria-hidden="true"
              />
              <span>Audited ACTIVE Financial Amendment Required</span>
            </div>
            <label
              htmlFor="sp-edit-amendment-reason"
              className="block text-[12px] font-medium text-[var(--foreground)]"
            >
              Amendment Reason
            </label>
            <Input
              id="sp-edit-amendment-reason"
              value={amendmentReason}
              onChange={(e) => setAmendmentReason(e.target.value)}
              maxLength={500}
              placeholder="Explain why the ACTIVE sponsorship amount is being amended"
              required
            />
          </div>
        ) : null}

        <div className="space-y-1">
          <label
            htmlFor="sp-edit-start-date"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            Start Date
          </label>
          <Input
            id="sp-edit-start-date"
            type="date"
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
          />
        </div>

        <div className="space-y-1">
          <label
            htmlFor="sp-edit-end-date"
            className="block text-[12px] font-medium text-[var(--foreground)]"
          >
            End Date
          </label>
          <Input
            id="sp-edit-end-date"
            type="date"
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
          />
        </div>

        <div className="sm:col-span-2">
          {canPickMous ? (
            <PaginatedSearchSelect<MouAgreementRecord>
              id="sp-edit-mou"
              tenantId={tenantId}
              queryKeyScope={`sp-edit-mous-${activeProject.company_id}`}
              enabled={Boolean(tenantId)}
              value={mouId}
              onChange={setMouId}
              label="Governing MoU Agreement (Optional)"
              placeholderOption="No linked MoU..."
              searchLabel="Search partner MoUs"
              searchPlaceholder="Search MoU reference or title..."
              emptyMessage="No MoUs found for this partner company."
              emptySearchMessage="No matching MoUs found"
              errorTitle="Unable to load MoUs"
              fetchPage={({ search, page, pageSize }) =>
                listMous({
                  company_id: activeProject.company_id,
                  search,
                  page,
                  page_size: pageSize,
                })
              }
              getOptionId={(m) => m.id}
              getOptionLabel={formatMouOptionLabel}
              preservedOption={preservedMouOption}
            />
          ) : (
            <div className="space-y-1">
              <label
                htmlFor="sp-edit-mou-uuid"
                className="block text-[12px] font-medium text-[var(--foreground)]"
              >
                Governing MoU UUID (Optional)
              </label>
              <Input
                id="sp-edit-mou-uuid"
                value={mouId}
                onChange={(e) => setMouId(e.target.value)}
                placeholder="Optional enclosing MoU UUID"
              />
            </div>
          )}
        </div>
      </div>

      <div className="flex items-center justify-between gap-2 border-t border-[var(--border)] pt-4">
        <div className="flex items-center gap-2 text-[12px] text-[var(--muted-foreground)]">
          <span>Status:</span>
          <SponsoredProjectStatusBadge status={activeProject.status} />
        </div>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            onClick={onClose}
            disabled={mutation.isPending}
          >
            Cancel
          </Button>
          <Button type="submit" isLoading={mutation.isPending}>
            Save Changes
          </Button>
        </div>
      </div>
    </form>
  );
}

export function SponsoredProjectEditDialog({
  open,
  tenantId,
  project,
  canPickMous,
  onClose,
  onSaved,
}: {
  open: boolean;
  tenantId: string;
  project: SponsoredProjectRecord | null;
  canPickMous: boolean;
  onClose: () => void;
  onSaved: (updated: SponsoredProjectRecord, message: string) => void;
}) {
  return (
    <Dialog
      open={open && Boolean(project)}
      onClose={onClose}
      title={project ? `Update Sponsorship: ${project.title}` : "Update Sponsorship"}
      description="Transition status, update timeline/MoU, or perform an audited ACTIVE financial amendment with expected_updated_at protection."
      className="max-w-xl"
    >
      {open && project ? (
        <SponsoredProjectEditFormBody
          tenantId={tenantId}
          project={project}
          canPickMous={canPickMous}
          onClose={onClose}
          onSaved={onSaved}
        />
      ) : null}
    </Dialog>
  );
}

function SponsoredProjectSowUploadFormBody({
  project,
  onUploaded,
  onClose,
}: {
  project: SponsoredProjectRecord;
  onUploaded: (confirmed: SponsoredProjectSowConfirmResponse) => void;
  onClose: () => void;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const uploadKeyRef = useRef<string>(createIndustryOpsIdempotencyKey());
  const confirmKeyRef = useRef<string>(createIndustryOpsIdempotencyKey());
  const [file, setFile] = useState<File | null>(null);
  const [docTitle, setDocTitle] = useState("Signed Statement of Work (SOW)");
  const [phaseLabel, setPhaseLabel] = useState<string | null>(null);
  const [error, setError] = useState<IndustryOpsFormError | null>(null);

  const uploadMutation = useMutation({
    mutationFn: async (selectedFile: File) => {
      const checked = validateSponsoredProjectSowPdfFile(selectedFile);
      if ("error" in checked) {
        throw new Error(checked.error);
      }
      try {
        setPhaseLabel("Requesting isolated SOW upload slot...");
        const presign = await requestSponsoredProjectSowUploadUrl(
          project.id,
          {
            original_filename: selectedFile.name,
            mime_type: checked.mimeType,
            size_bytes: selectedFile.size,
          },
          { idempotencyKey: uploadKeyRef.current }
        );

        setPhaseLabel("Uploading SOW PDF to private S3 storage...");
        const putRes = await fetch(presign.upload_url, {
          method: "PUT",
          headers: presign.headers,
          body: selectedFile,
        });
        if (!putRes.ok) {
          throw new Error(`Object storage upload failed (${putRes.status}).`);
        }

        setPhaseLabel("Verifying PDF structure and antivirus scan...");
        const cleanTitle = docTitle.trim();
        return await confirmSponsoredProjectSowUpload(
          project.id,
          {
            file_record_id: presign.file_record_id,
            title: cleanTitle ? cleanTitle : null,
          },
          { idempotencyKey: confirmKeyRef.current }
        );
      } finally {
        setPhaseLabel(null);
      }
    },
    onSuccess: (confirmed) => {
      onUploaded(confirmed);
    },
    onError: (err) => {
      uploadKeyRef.current = createIndustryOpsIdempotencyKey();
      confirmKeyRef.current = createIndustryOpsIdempotencyKey();
      setError(toIndustryOpsFormError(err, "SOW PDF upload failed."));
    },
  });

  function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    setError(null);
    const picked = e.target.files?.[0] ?? null;
    if (!picked) {
      setFile(null);
      return;
    }
    const validation = validateSponsoredProjectSowPdfFile(picked);
    if ("error" in validation) {
      setFile(null);
      setError({ message: validation.error });
      return;
    }
    uploadKeyRef.current = createIndustryOpsIdempotencyKey();
    confirmKeyRef.current = createIndustryOpsIdempotencyKey();
    setFile(picked);
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!file) {
      setError({ message: "Select a PDF file (.pdf) first." });
      return;
    }
    uploadMutation.mutate(file);
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error ? (
        <ErrorState
          title="SOW PDF validation or upload failed"
          message={error.message}
          requestId={error.requestId}
        />
      ) : null}

      <div className="rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--muted)]/50 p-3 text-[12px] text-[var(--muted-foreground)]">
        Uploads strictly to the isolated SOW pipeline (<code>/sow/upload-url/</code> and{" "}
        <code>/sow/confirm/</code>). Enforces <code>.pdf</code> +{" "}
        <code>application/pdf</code> (&lt;= 25 MB), full PDF structural validation, and
        antivirus screening.
      </div>

      <div className="space-y-1">
        <label
          htmlFor="sow-upload-title"
          className="block text-[12px] font-medium text-[var(--foreground)]"
        >
          SOW Document Label (Optional)
        </label>
        <Input
          id="sow-upload-title"
          value={docTitle}
          onChange={(e) => setDocTitle(e.target.value)}
          maxLength={220}
          placeholder="Signed Statement of Work (SOW)"
        />
      </div>

      <div className="space-y-1">
        <label
          htmlFor="sow-upload-file"
          className="block text-[12px] font-medium text-[var(--foreground)]"
        >
          Select Statement of Work PDF (.pdf)
        </label>
        <input
          ref={inputRef}
          id="sow-upload-file"
          type="file"
          accept=".pdf,application/pdf"
          onChange={handleFileChange}
          className="block w-full cursor-pointer rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--card)] px-3 py-2 text-[13px] text-[var(--foreground)] file:mr-3 file:rounded-[var(--radius-sm)] file:border-0 file:bg-[var(--primary-subtle)] file:px-3 file:py-1 file:text-[12px] file:font-medium file:text-[var(--primary)]"
        />
        {file ? (
          <p className="inline-flex items-center gap-1.5 text-[12px] text-[var(--success)]">
            <FileCheck2 className="size-3.5" aria-hidden="true" />
            <span>
              Ready: {file.name} ({Math.max(1, Math.round(file.size / 1024))} KB)
            </span>
          </p>
        ) : null}
      </div>

      {phaseLabel ? (
        <p className="text-[12px] font-medium text-[var(--primary)]">{phaseLabel}</p>
      ) : null}

      <div className="flex items-center justify-end gap-2 border-t border-[var(--border)] pt-4">
        <Button
          type="button"
          variant="outline"
          onClick={onClose}
          disabled={uploadMutation.isPending}
        >
          Cancel
        </Button>
        <Button type="submit" isLoading={uploadMutation.isPending}>
          Upload & Confirm SOW PDF
        </Button>
      </div>
    </form>
  );
}

export function SponsoredProjectSowDialog({
  open,
  project,
  onClose,
  onUploaded,
}: {
  open: boolean;
  project: SponsoredProjectRecord | null;
  onClose: () => void;
  onUploaded: (confirmed: SponsoredProjectSowConfirmResponse) => void;
}) {
  return (
    <Dialog
      open={open && Boolean(project)}
      onClose={onClose}
      title="Upload Statement of Work (PDF Only)"
      description="SOW PDFs are isolated from company documents and accessible solely to industryops.sponsored_projects.manage."
      className="max-w-lg"
    >
      {open && project ? (
        <SponsoredProjectSowUploadFormBody
          project={project}
          onClose={onClose}
          onUploaded={onUploaded}
        />
      ) : null}
    </Dialog>
  );
}
