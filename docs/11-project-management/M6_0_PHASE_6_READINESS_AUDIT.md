# LabOps Phase 6 — M6.0 IndustryOps Readiness & Baseline Audit

- **Status:** Planning/readiness audit, governance reconciliation (`M6-PO-01`–`M6-PO-06`), and `M6.1` schema micro-decision closure complete; implementation not authorized
- **Phase:** `PHASE-6` — IndustryOps MVP (Module C)
- **Milestone:** `M6.0` — Baseline, dependency and decision-gate audit
- **Audit date:** 2026-12-14
- **Mainline baseline:** `3d3bec2a07514eee41dbe3af8ab72e44c2edaa40` (M5.8 closure merge)
- **Previous phase:** Phase 5 ResearchOps — M5.8 closure merged in PR #17
- **Scope:** Planning only. No application code, migrations, runtime settings, production resources or Phase-6 implementation are changed.

---

## 1. Phase-6 entry status

Phase 5 is formally closed for the approved engineering scope. The next roadmap phase is IndustryOps MVP.

**M6.0 result: READY TO PLAN; NOT YET READY TO IMPLEMENT.**

The repository contains an IndustryOps module shell and pre-seeded permission definitions, while the IndustryOps domain implementation has not started. All six Phase-6 Product Owner gates (`M6-PO-01` through `M6-PO-06`), all three pre-`M6.1` schema micro-decisions (`sponsorship_amount_paise > 0`, `LOWER(BTRIM(reference_number))` non-blank uniqueness, `TenantBaseModel` `changed_at`-only `mou_status_history`), and identified specification/architecture reconciliations (`D-02`, `D-03`, `D-04`, `D-06`, `M6.7`) are now resolved cleanly in documentation, while specialist governance gates (`GOV-003` numeric limits, `GOV-004` `INNOVATION` quota, `GOV-015` proposed permissions, `GOV-024` legal minor/contact review) remain explicitly preserved as open/fail-closed pending implementation authorization.

IndustryOps remains one module of the unified LabOps platform. It is not a separate product or an external partner portal. The approved MVP boundary excludes external company login under `ADR-009`; the future partner portal remains P2.

---

## 2. Current repository baseline

| Area | Verified mainline state | Phase-6 implication |
|---|---|---|
| Django app registration | `apps.industryops.apps.IndustryOpsConfig` is registered in `INSTALLED_APPS`; `apps/industryops/__init__.py` and `apps.py` are module-shell files. | Layer/module boundary exists; domain implementation is absent. |
| Domain models and migrations | No `backend/apps/industryops/models.py` or IndustryOps migration package/initial migration exists at the expected app paths. | The 13 P0 IndustryOps tables still require a reviewed schema/RLS migration set. |
| Services, selectors and API | No IndustryOps `services`, `selectors`, `views.py` or `urls.py` exists at the expected app paths. Root `config/urls.py` does not mount `/api/v1/industryops/`. | No IndustryOps API/workflow is currently implemented. |
| Frontend | No `frontend/app/(platform)/industryops/*` route exists. | IndustryOps UI remains unimplemented. |
| Tests | No `backend/tests/test_phase6_industryops_unit.py` exists. | Phase-6 unit, PG16/RLS, Beat, API, E2E and accessibility suites must be created. |
| Permissions and roles | `permissions.catalog` already defines the `industryops.*` permission family and role mappings for `industry_relations_officer` and `placement_officer`. | Reuse canonical seeded permissions; do not invent new global permission keys. |
| Notification category | The generic `industryops.` event prefix currently maps to `NotificationCategory.INDUSTRY_MOUS`. | Confirm category semantics and add event-specific copy/dedup behavior as part of implementation. |
| ResearchOps integration | `apps.researchops.services` publicly exports `create_research_project`; no `create_project_for_sponsorship` contract currently exists. The existing creation service accepts actor, scope and permission context and enforces ResearchOps quota rules. | A safe public sponsorship adapter/contract must be designed before sponsored-project implementation. IndustryOps must not import or mutate ResearchOps models directly. |
| Module boundaries | `.importlinter` places IndustryOps alongside LabOps and preserves ResearchOps independence; the module dependency spec permits IndustryOps to use the ResearchOps public services/selectors only. | Keep all cross-module writes behind the ResearchOps service interface. |

### Existing IndustryOps permission catalogue

The current permission catalogue already contains:

- `industryops.companies.view`
- `industryops.companies.manage`
- `industryops.mous.manage`
- `industryops.internships.manage`
- `industryops.sponsored_projects.manage`
- `industryops.visits.manage`
- `industryops.outcomes.manage`

The `industry_relations_officer` and `placement_officer` role definitions already reference the relevant permissions. This audit does not authorize additional permission keys; `GOV-015` specialist review remains open and proposed global permissions remain disabled.

---

## 3. Approved P0 scope to carry into Phase 6

The current `INDUSTRYOPS_SPECIFICATION.md` defines 13 P0 tables and these capabilities:

1. **Companies, business contacts and interactions** — institutional partner directory, non-login contacts and engagement timeline.
2. **MoUs** — registration, signed documents, lifecycle, immutable status history and expiry alerts.
3. **Internships** — officer-managed opportunities, student-profile nominations/applications, selection, active internship tracking, certificate attachment and PPO conversion.
4. **Industry visits** — faculty/department-linked visits and participant counts.
5. **Sponsored projects** — create a linked ResearchOps project through a public service contract or link an existing tenant project; store sponsorship metadata and SOW documents.
6. **Expert sessions** — speaker, company, hosting department, schedule, attendee counts and completion status.
7. **Collaboration outcomes** — tenant-scoped links to companies, MoUs, sponsored projects, ResearchOps projects, publications and patents.
8. **IndustryOps dashboard** — the specification lists 11 display-card summaries backed by 9 canonical IndustryOps metrics.

P1/P2 boundaries remain unchanged:

- `PSC-06`: structured internship eligibility/skills and feedback — P1.
- `PSC-07`: student visit rosters, HOD approval and direct visit-document links — P1.
- `PSC-08`: sponsored-project terms summary and expert-session feedback/report fields — P1.
- External partner portal — P2 and excluded from MVP by `ADR-009`.

---

## 4. Mandatory privacy, security and architecture constraints

- No external company login, company self-service API or student portal in the MVP.
- `company_contacts` may contain corporate contact name, designation, email and phone; protect this business-contact PII through scoped access, safe audit/log handling and signed document access.
- Student internship/application records must reference the existing `student_profiles` records. Do not add student `email` or `phone` fields or expose them through APIs, search, logs, audit diffs, notifications or UI.
- `GOV-024` remains pending Legal review for student data minimization and under-18 consent. Do not onboard under-18 students into internship workflows until the legal gate is resolved.
- Protect unpublished MoU/SOW/certificate documents behind existing signed-download authorization patterns; no public object URLs.
- Enforce tenant isolation, `ScopeResolver`, department/tenant officer scope, composite tenant FKs and PostgreSQL FORCE RLS.
- Keep MoU status history immutable and enforce duplicate/unique constraints at the database boundary.
- Store all financial amounts as integer paise; never use floating-point currency.
- Sponsored-project creation/linking must be atomic and idempotent. Cross-module writes go through `researchops.services`; ResearchOps must never import IndustryOps.
- No direct ORM mutation of LabOps or ResearchOps tables from IndustryOps.
- `GOV-004` Innovation quota remains fail-closed; a sponsorship-created Innovation project cannot bypass ResearchOps quota checks.
- `GOV-015` remains pending specialist review; reuse already seeded IndustryOps permission codes and do not add proposed global permission keys.

---

## 5. Product-owner and governance decisions required before implementation

The following six Product Owner decisions (`M6-PO-01` through `M6-PO-06`) are now **APPROVED** as final Phase-6 planning and specification rules. These approvals finalize documentation/specification baselines only; none authorizes implementation before explicit Phase-6 execution sign-off, and external/numeric governance gates (`GOV-003` numeric tier caps/pricing, `GOV-004` non-`DRAFT` `INNOVATION` quota, `GOV-015` proposed RBAC views, `GOV-024` minor `<18` / student contact legal review) remain **`PENDING` / `PENDING SPECIALIST REVIEW`**.

### Approved Product Owner Decision — M6-PO-01 (MoU Expiry Policy)

- **Status:** `APPROVED — OPTION B` (Product Owner direction, 2026-12-14)
- **Decision:** Transition an `ACTIVE` MoU to `EXPIRING_SOON` when its `end_date` is within **60 calendar days (inclusive)**. The daily Celery Beat sweep emits deduplicated notifications at **60, 30 and 7 calendar days** before expiry, plus one **`EXPIRED`** notification after `end_date`.
- **Idempotency:** Each threshold alert is independently deduplicated; repeated daily sweeps must not duplicate alerts. The status transition and append-only `mou_status_history` entry occur once.
- **Consistency:** `AC-IND-02`, `INDUSTRYOPS_SPECIFICATION.md`, `BUSINESS_LOGIC_SPECIFICATION.md`, `EPICS_USER_STORIES.md`, roadmap and the 60-day dashboard horizon must use this same policy.
- **Rationale:** Gives institutions a longer renewal lead time while preserving 30-day and 7-day reminders.
- **Scope:** Documentation/product decision only. It does not implement or schedule a Beat task.

### Approved Product Owner Decision — M6-PO-02 (Internship Deadline Alerts)

- **Decision ID:** `M6-PO-02`
- **Title:** Internship Deadline Alerts
- **Decision status:** `APPROVED`
- **Selected option:** `Option A`
- **Approval authority:** Product Owner
- **Approval basis:** Explicit approval in the project conversation
- **Decision scope:** IndustryOps internship deadline notifications
- **Implementation status:** Not implemented / pending scheduled implementation
- **Migration requirement:** No migration expected, subject to implementation verification
- **Dependencies:** Existing Celery Beat, notification outbox, tenant timezone (`tenants.timezone`), role permissions, and notification deduplication infrastructure (`uq_outbox_tenant_idempotency` and `uq_notifications_dedup_key`).
- **Decision:** Run a daily Celery Beat internship application-deadline alert sweep inside active `tenant_context()`, calculating `tenant_local_today` in the **tenant's configured IANA timezone** (`tenants.timezone` — never assuming UTC or server-local timezone), and emit `industryops.internship.deadline_approaching` when `status = 'OPEN'`, `application_deadline IS NOT NULL`, and `application_deadline - 3 days <= tenant_local_today <= application_deadline` (inclusive of both boundaries, so a deadline occurring today still triggers an alert if not previously sent). Opportunities with `CLOSED`, `FILLED`, or `CANCELLED` status, `application_deadline IS NULL`, or past deadlines (`tenant_local_today > application_deadline`) produce no alert and undergo **no automatic opportunity closure**.
- **Deduplication & Deadline Edits:** Send **one alert per opportunity and deadline value** using exact key `int_dl:{opportunity_id}:{application_deadline}:3d` (length `<= 160` chars, compatible with `uq_outbox_tenant_idempotency` and `notifications.dedup_key` per-recipient suffixing under `uq_notifications_dedup_key`). Repeated daily Beat sweeps produce zero duplicates; changing `application_deadline` permits a new alert for the new deadline value.
- **Recipients, Channels, Priority, Scope & Privacy:** Deliver via `In-App` and `Email` at `Normal` priority to active `placement_officer` and `industry_relations_officer` memberships respecting tenant isolation, department/role recipient scope, `industryops.internships.manage` permission checks (**no new permissions**), `NotificationCategory.INDUSTRY_MOUS` preferences (**no new `INTERNSHIPS` category**), and existing retry/dead-letter delivery pipeline, with **zero student PII** (`GOV-024`, `PO-M57-03`).
- **Consistency:** Reconciled across `GOVERNANCE_DECISION_REGISTER.md`, `INDUSTRYOPS_SPECIFICATION.md §5.3`, `BUSINESS_LOGIC_SPECIFICATION.md §2.15`, `NOTIFICATION_SPECIFICATION.md §3.4/§4`, `ACCEPTANCE_CRITERIA.md AC-IND-03` + `M6-PO-02 Verification Matrix`, `EPICS_USER_STORIES.md US-IND-03/US-NTF-02`, `IMPLEMENTATION_ROADMAP.md`, and `TESTING_STRATEGY.md`.

### Approved Product Owner Decision — M6-PO-03 (IndustryOps Dashboard Acceptance)

- **Status:** `APPROVED — OPTION A` (Product Owner direction, 2026-12-14)
- **Decision:** Include **`AC-IND-06`** in **Phase-6 exit criteria under `M6.7`**, aligned with `GOV-037` (Phase-4 `M4.7`) and Phase-5 `M5.7` (`AC-RES-07`):
  - **Phase 6 (`M6.7`) delivers:** `GET /api/v1/industryops/dashboard/`, the `/industryops` operational dashboard UI, `9` canonical metrics (`ANALYTICS_REPORTING_SPECIFICATION.md §4.4`) backing `11` presentation cards (`INDUSTRYOPS_SPECIFICATION.md §5.8`, where metric #1 splits into `Total Companies` + `Active Industry Partners`, and metric #2 splits into `Active MoUs` + `Upcoming MoU Expirations (Next 60d)`), live bounded PostgreSQL aggregations (`<= 15` SQL queries), tenant/campus/department `ScopeResolver` + PostgreSQL `FORCE RLS` isolation, existing-permission RBAC, zero student or corporate contact PII exposure, and UI loading, empty, populated, and recoverable error states.
  - **Phase 8 retains:** Unified institutional dashboard (`/api/v1/analytics/dashboard/`), cross-module analytics (`§4.1`), time-series `/analytics/trends/`, `Recharts` visualizations, Redis analytics caching + outbox invalidation, and asynchronous CSV/XLSX/PDF exports.
- **RBAC Catalog Audit & `M6.7` Composite Authorization (`GOV-015` Preserved Disabled):**
  - Inspecting `backend/apps/permissions/catalog.py` shows `analytics.dashboard.view` is granted to LabOps-only roles **`lab_manager`**, **`lab_technician`**, and **`inventory_manager`** alongside **`institution_owner`**, **`institution_admin`**, **`university_admin`**, **`campus_admin`**, **`department_head`**, **`faculty_member`**, **`research_coordinator`**, **`research_director`**, **`industry_relations_officer`**, **`placement_officer`**, **`auditor`**, and **`read_only_user`** (`student_portal_user` is inactive with `()`).
  - Requiring **`analytics.dashboard.view` AND at least one of the `7` seeded canonical `industryops.*` permissions** (`industryops.companies.view`, `.companies.manage`, `.mous.manage`, `.internships.manage`, `.sponsored_projects.manage`, `.visits.manage`, `.outcomes.manage`) retains access for all 12 legitimate institutional/departmental/officer/auditor roles and custom single-perm IndustryOps roles without assuming `companies.view` alone, while cleanly returning `403` to LabOps-only roles (`lab_manager`, `lab_technician`, `inventory_manager`) and keeping `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False` (`GOV-015`).
- **`M6.7` ScopeResolver & Formula Prerequisites (Explicit Pre-Implementation Assumptions):** `M6.7` services (`apps/industryops/services/access.py` & `dashboard.py`) MUST implement explicit indirect FK/subquery `ScopeResolver` semantics (`visits`/`sessions` via `department__campus_id`; `student_internships`/`applications` via `student_profile.(campus_id, department_id)`; `sponsored_projects` via linked `research_project`), lock unambiguous pre-`M6.7` handling for nullable/unlinked rows (`companies` has no `campus_id`/`department_id` column, while `mou_agreements`/`internship_opportunities`/`sponsored_projects`/`collaboration_outcomes` allow `NULL` location/project FKs — default fail-safe excludes unscoped `NULL`-location rows under `CAMPUS`/`DEPARTMENT` and scopes `OWNED_ONLY` to actor/owner FKs), standardize global `?campus_id=&department_id=&date_from=&date_to=&industry_sector=` applicability, handle zero-denominator `Selection %` (`0.00`), and enforce integer-paise sums within `<= 15` SQL queries.
- **Consistency:** Reconciled across `IMPLEMENTATION_ROADMAP.md`, `EPICS_USER_STORIES.md`, `ANALYTICS_REPORTING_SPECIFICATION.md`, `API_SPECIFICATION.md`, `UI_UX_SPECIFICATION.md`, `INDUSTRYOPS_SPECIFICATION.md`, `ACCEPTANCE_CRITERIA.md`, `BUSINESS_LOGIC_SPECIFICATION.md`, `SPRINT_PLAN.md`, `PRODUCTION_READINESS_CHECKLIST.md`, `GOVERNANCE_DECISION_REGISTER.md`, and `DOCUMENTATION_INDEX.md`.
- **Scope:** Documentation/product decision only. It does not authorize Phase-6 implementation or alter permissions, models, or code.

### Approved Product Owner Decision — M6-PO-04 (Company Quota)

- **Status:** `APPROVED — OPTION A` (Product Owner direction, 2026-12-14)
- **Decision:**
  - `PROSPECT` and `ACTIVE` companies count toward `max_companies`; `INACTIVE` companies do not count while preserving historical MoUs, interactions, internships, visits, sessions, sponsorships, and outcomes (`ON DELETE RESTRICT`).
  - Both company creation (`PROSPECT`/`ACTIVE`) and reactivation (`INACTIVE → PROSPECT | ACTIVE`) enforce quota headroom via transaction-locked `subscription_entitlements` (`403 QUOTA_EXCEEDED` on breach).
  - Enforce tenant-scoped normalized company name uniqueness (`uq_companies_tenant_name_lower` on `(tenant_id, LOWER(BTRIM(name)))`).
  - `company_contacts` consume zero company quota; independent capacity add-ons increase `subscription_entitlements.limit_value` without requiring a tier upgrade.
  - Numeric tier quotas (`Starter`, `Growth`, `Professional`, `Enterprise`) and add-on pricing remain **`PENDING` under `GOV-003`** (never invent or hardcode numbers).
- **Scope:** Documentation/product decision only; numeric caps stay DB-driven via `subscription_entitlements`.

### Approved Product Owner Decision — M6-PO-05 (Sponsored Project Architecture)

- **Status:** `APPROVED — OPTION A` (Product Owner direction, 2026-12-14)
- **Decision:** Support XOR of (1) linking an existing authorized `ResearchProject` (`uq_sponsored_research_project` 1:1 partial unique index) OR (2) creating a new unapproved `ResearchProject` (`DRAFT` or `PROPOSED` initial status only) via a dedicated public service contract `researchops.services.create_project_for_sponsorship(...)`:
  - **Bounded Ownership:** `industryops` owns commercial sponsorship terms (`sponsored_projects.sponsorship_amount_paise` in `BIGINT > 0` tax-exclusive monetary integer paise per `GOV-006`; zero and negative values are invalid, zero is never treated as in-kind, and in-kind-only sponsorships remain deferred pending a separate non-cash contribution model) while `researchops` owns academic execution, retains project approval authority (`researchops.projects.approve`), and retains funding allocation authority (`researchops.funding.manage`).
  - **Input, Creation Restrictions & Rollback:** Accepts `department_id`, `project_code`, `title` (required), `project_type` (`FACULTY_RESEARCH` requiring `principal_investigator_id`, or `INNOVATION` requiring `innovation` TRL/stage payload; `STUDENT_PROJECT` eligibility clarified pre-`M6.6`), optional `campus_id`/`description`/`start_date`/`expected_end_date`, and `initial_status` (`DRAFT` or `PROPOSED`; **`INNOVATION` restricted strictly to `DRAFT` while `GOV-004` fails closed** because `PROPOSED` consumes quota and triggers `GovernanceBlockerError`). No automatic `APPROVED`/`IN_PROGRESS` activation; zero approval or funding permission bypass; zero direct cross-module ORM writes or circular imports; adheres to global lock order (`ResearchProject -> Quota -> SponsoredProject`) and returns `ResearchProjectSummary`. Single `@transaction.atomic()` rolls back `sponsored_projects` if linked `ResearchProject` creation fails (`403 QUOTA_EXCEEDED`, `409 DUPLICATE_RESOURCE`, `GOVERNANCE_POLICY_PENDING`, `400`/`403`).
  - **Authorization Prerequisite (Confirmed Catalog Gap):** Seeded `industry_relations_officer` holds `industryops.sponsored_projects.manage` + `researchops.projects.view` without `researchops.projects.create`; pre-`M6.6` must confirm whether inline creation requires `researchops.projects.create` or uses a strictly bounded internal delegation adapter.
  - **Cancellation:** Transitioning `sponsored_projects.status` to `CANCELLED` never deletes or cancels the linked `ResearchProject`.
- **Scope:** Future M6.6 implementation contract only; do not implement `create_project_for_sponsorship(...)` now.

### Approved Product Owner Decision — M6-PO-06 (Student Legal & Privacy Boundaries)

- **Status:** `APPROVED — OPTION A` (Product Owner direction, 2026-12-14)
- **Decision:** Safely gated `P0` officer-managed internship workflows preserving `GOV-024` **`PENDING SPECIALIST REVIEW`** (`M6-PO-06` does **not** close `GOV-024`):
  - **Explicit Recognition & Narrow Selector Exception (`GET /api/v1/industryops/students/`):** Explicitly recognizes **`roll_number` and `full_name` as minimized student personal data** permitted **solely** on the read-only `GET /api/v1/industryops/students/` selector (`researchops.selectors`, gated by `industryops.internships.manage` — held by `placement_officer`, `industry_relations_officer`, and `TENANT`/`CAMPUS` admins in `catalog.py`; `department_head` and `faculty_member` lack `.internships.manage`; `OWNED_ONLY` denied fail closed; `WITHDRAWN` blocked from nomination; purpose-limited strictly to internal officer selection; zero external/company access), returning **only** the `9` documented necessary fields (`id`, `roll_number`, `full_name`, `campus_id`, `department_id`, `program`, `current_semester`, `graduation_year`, `status`) without expanding the allowlist unless documented by necessity.
  - **Prohibited Student Exposure & Legal Gate:** Zero student `email`, `phone` (rejected `400`), `DOB`, `Aadhaar`, or home address; zero student-identifying personal data across **all other** IndustryOps APIs (`student_profile_id` UUID only), external/company-facing payloads (`ADR-009`), notifications (`industryops.internship.completed` omits `student_name`/`roll_number`), `/industryops/dashboard/`, exports, `audit_logs` diffs (`student_profile_id` UUID only), or logs; **under-18 (`<18`) internship onboarding remains strictly blocked** until `GOV-024` Legal clearance.
- **Scope:** Documentation/product decision only; preserves existing RBAC catalog and `GOV-024` Specialist Review gate intact.

### Reconciled Architecture & Schema Prerequisites (`D-02`, `D-03`, `D-04`, `D-06`)

1. **`D-02` Permission Matrix Alignment (`GOV-015` Preserved Disabled):** `catalog.py` seeds only `industryops.companies.view` plus 6 `.manage` codes (no separate module `.view` codes). Both `placement_officer` and `industry_relations_officer` hold `industryops.internships.manage` (`GET /students/`), while `department_head`, `faculty_member`, `research_coordinator`, `auditor`, and `read_only_user` lack it, and `industry_relations_officer` lacks `researchops.projects.create` (`M6-PO-05`). `AUTHENTICATION_AUTHORIZATION.md §30` & `API_SPECIFICATION.md §6` accurately record seeded catalog permissions vs read-access alignment prerequisites without changing seeded role definitions or enabling `GOV-015`. *(Post-M6.2 Reconciliation Note, `2026-12-16`: For M6.3 MoUs, Product Owner decision `M6-PO-07` subsequently approved `D-02` [`companies.view` OR `.mous.manage` for metadata read; `.mous.manage` ONLY for signed PDF downloads and all writes] and `D-07` [strict fail-closed org scope + additive M6.3 DB constraint `chk_mou_dept_requires_campus`], documented in `GOVERNANCE_DECISION_REGISTER.md` while keeping `catalog.py` & `GOV-015` unchanged.)*
2. **`D-04` Document Authorization:** Document adding `industryops.sponsored_projects.manage` to `MODULE_UPLOAD_PERMISSIONS[DocumentModule.INDUSTRYOPS]` and registering `authorize_industryops_document_access` (tenant + `ScopeResolver` + parent verification + private 60–300s signed download URLs; do not implement code yet).
3. **`D-06` Schema Hardening (`M6.1` Pre-Migration Contract):** Add `created_at` (on `company_interactions`, `internship_applications`, `expert_sessions`), `updated_at` (on `company_contacts`, `internship_opportunities`, `internship_applications`, `student_internships`, `faculty_industry_visits`, `expert_sessions`, `collaboration_outcomes`), `chk_sponsored_projects_dates`, `chk_sponsored_projects_amount_pos` (`sponsorship_amount_paise > 0`), `uq_company_contacts_primary` (`WHERE is_primary = true AND is_active = true` + clear `is_primary=false` on deactivation), `company_contacts.company_id ON DELETE RESTRICT`, `uq_companies_tenant_name_lower` (`LOWER(BTRIM(name))`), `uq_mou_tenant_ref_lower` (`(tenant_id, LOWER(BTRIM(reference_number)))`) + `chk_mou_ref_nonblank` (`BTRIM(reference_number) <> ''`), `chk_mou_dates`, `chk_intern_opp_openings_pos`/`stipend_nonneg`, `chk_student_internships_dates`, `chk_industry_documents_target`, and `MouStatusHistory(TenantBaseModel)` (`changed_at`-only matching `ProjectStatusHistory`).

### Closed M6.1 Schema Micro-Decisions (2026-12-14)

All three pre-`M6.1` schema micro-decisions identified during the M6.0 readiness/correction audit are now finalized and reconciled across canonical specifications:

1. **Decision 1 — Sponsorship Amount (`sponsorship_amount_paise > 0`):**
   - **Rule:** `sponsored_projects.sponsorship_amount_paise` MUST be a strictly positive integer monetary commitment in paise (`BIGINT > 0`, enforced by PostgreSQL `chk_sponsored_projects_amount_pos CHECK (sponsorship_amount_paise > 0)` and strict serializer/service integer validation rejecting `<= 0`, booleans, floats, decimals, and strings with `400 VALIDATION_ERROR`; `default` omitted rather than `0`).
   - **Rationale & Constraints:** Prevents ambiguous `0`-rupee corporate commitments and keeps `sponsored_projects` strictly monetary. `0` is **never** interpreted as an in-kind sponsorship; in-kind-only contributions are deferred until a separate non-cash contribution model is designed and approved. Preserves `GOV-006` integer-paise representation and tax-exclusive pricing principles.
2. **Decision 2 — Normalized MoU Reference Uniqueness (`LOWER(BTRIM(reference_number))`):**
   - **Rule:** Adopt tenant-scoped functional uniqueness `uq_mou_tenant_ref_lower` on `(tenant_id, LOWER(BTRIM(reference_number)))` in place of raw exact-string reference uniqueness, paired with mandatory non-blank enforcement `chk_mou_ref_nonblank CHECK (BTRIM(reference_number) <> '')` because `reference_number` is mandatory (`NOT NULL`, required on `POST /api/v1/industryops/mous/`).
   - **Rationale & API Behavior:** Serializers/services trim leading and trailing whitespace on `reference_number`, reject empty or whitespace-only inputs (`400 VALIDATION_ERROR`), reject lengths `> 80`, and enforce uniqueness within the same tenant (`409 DUPLICATE_RESOURCE` when case or whitespace variants collide, pre-checked cleanly excluding `self.pk` on `PATCH` and backed atomically by `uq_mou_tenant_ref_lower`). Tenant-scoping allows different tenants to reuse identical references cleanly, and historical MoUs across renewals/terminal states stay preserved (`ON DELETE RESTRICT`).
3. **Decision 3 — `mou_status_history` Model (`TenantBaseModel` + `changed_at`-Only):**
   - **Code Verification Against Existing Repository:** Inspected `backend/apps/core/models.py` (`TenantBaseModel` at L174–L212 defines `id = UUID7Field(primary_key=True)` and `tenant_id` with zero `created_at`/`updated_at`, whereas `TenantCreatedModel` at L214–L222 adds `created_at` automatically and `TenantScopedModel` at L225–L233 adds both `created_at` and `updated_at`), `backend/apps/researchops/models.py` (`ProjectStatusHistory(TenantBaseModel)` at L777–L845 defines `changed_at = models.DateTimeField(default=timezone.now)` with `AppendOnlyTenantManager` from `apps.audit.models`, `_check_append_only_save`, `_raise_append_only_delete`, status `CheckConstraint`s, ordering `("-changed_at", "id")`, and zero `created_at`/`updated_at`), and `backend/apps/researchops/migrations/0004_researchops_m51_fks_rls_and_triggers.py` (`_strict_append_only_ops` at L329–L346).
   - **Rule & Implications:** `MouStatusHistory` inherits directly from **`TenantBaseModel`** (avoiding `TenantCreatedModel` so no redundant `created_at` column is introduced alongside `changed_at`, and zero `updated_at` column exists). M6.1 must attach `AppendOnlyTenantManager` + `save()`/`delete()` guards in ORM, `tier3_rls_runsql("mou_status_history", for_actions=("SELECT", "INSERT"))` (`FORCE ROW LEVEL SECURITY`), `REVOKE UPDATE, DELETE ON mou_status_history FROM labops_app`, `trg_mou_status_history_immutable` calling existing `prevent_immutable_mutation()`, status CHECK constraints (`from_status` nullable/valid `MouStatus`, `to_status` valid `MouStatus`), and `ON DELETE RESTRICT` tenant/composite FKs (`tenant_id -> tenants(id)`, `(tenant_id, mou_id) -> mou_agreements(tenant_id, id)`, `(tenant_id, changed_by_membership_id) -> memberships(tenant_id, id)`).

---

## 6. Reconciled Phase-6 implementation sequence (`M6.1`–`M6.8` blueprint; awaiting authorization)

The following `M6.1`–`M6.8` blueprint is planning-only and remains unimplemented until separate Phase-6 authorization:

1. **M6.1 — Schema, tenant isolation and domain foundation:** 13 P0 tables incorporating `D-06` and all three closed `M6.1` schema decisions (`updated_at`/`created_at`, `chk_sponsored_projects_amount_pos` `> 0`, `chk_sponsored_projects_dates`, `uq_company_contacts_primary`, `uq_companies_tenant_name_lower`, `uq_mou_tenant_ref_lower` on `(tenant_id, LOWER(BTRIM(reference_number)))` + `chk_mou_ref_nonblank`), UUIDv7 keys, composite tenant FKs, `SELECT`/`INSERT` `FORCE RLS` + `REVOKE UPDATE, DELETE` + `trg_mou_status_history_immutable` (`prevent_immutable_mutation()`) on `MouStatusHistory(TenantBaseModel)` (`changed_at`-only matching `ProjectStatusHistory`), and `MAX_COMPANIES` quota guard hook.
2. **M6.2 — Company portfolio:** company quota (`M6-PO-04` Option A: `PROSPECT`/`ACTIVE` create & `INACTIVE` reactivation), contacts (soft-deactivation/`409` on referenced contacts, B2B contact audit diff masking), interactions, `D-04` document upload permission & IndustryOps authorizer, and `/industryops/companies` UI (`AC-IND-01`).
3. **M6.3 — MoU lifecycle:** *(Reconciled via `M6-PO-07`, `2026-12-16`)* `D-02` metadata vs `.mous.manage`-only signed-PDF download (`authorize_industryops_document_access` & `/documents/`), `D-07` strict fail-closed org scope + dept->campus auto-resolution, additive migration (`predecessor_mou_id` successor renewal + `chk_mou_dept_requires_campus`), `DRAFT`/PDF-only activation rejecting `INACTIVE` companies, 12-transition state machine + immutable history, `tenants.timezone` `/mous/expiring/` overdue inclusion, daily 60d `EXPIRING_SOON` & `EXPIRED` sweep with `mou_exp:{mou_id}:{end_date.isoformat()}:{threshold}`, dedicated formatter, scoped `.mous.manage` recipients, per-tenant isolation & empty-recipient recovery (`M6-PO-01` & `M6-PO-07`; `AC-IND-02`).
4. **M6.4 — Internship workflow:** officer-created opportunities (`INTERNAL_OFFICER`), narrow read-only `GET /api/v1/industryops/students/` selector (`D-03` + `M6-PO-06`: `9` academic fields w/ `roll_number`/`full_name` personal data allowed solely here, `OWNED_ONLY` denied, `WITHDRAWN` blocked), daily Beat internship deadline alerts evaluated in each tenant's configured IANA timezone (`tenants.timezone`, inclusive `application_deadline - 3 days <= tenant_local_today <= application_deadline`, exact key `int_dl:{opportunity_id}:{application_deadline}:3d`, `In-App`/`Email`, `Normal` priority, department/role scope, preferences & retry/dead-letter pipeline, without auto-close per `M6-PO-02` Option A), duplicate-safe nominations, selection, active internships, private S3 certificates, PPO conversion, `<18` block, and zero student-identifying data outside the selector (`AC-IND-03`). *(Post-M6.3 Addendum `2026-12-16` — `M6-PO-08-A`–`D` `APPROVED` in `GOVERNANCE_DECISION_REGISTER.md §8.C`, keeping M6.4 NOT started: `M6-PO-08-A` keeps student nomination & onboarding blocked fail-closed without `DOB`/checkbox verification until legally approved adult-eligibility verification establishes under `GOV-024`; `M6-PO-08-B` restricts all M6.4 endpoints & PDF-only completion certificates strictly to `industryops.internships.manage` ONLY excluding `companies.view` & faculty mentors; `M6-PO-08-C` locks `TENANT`/`CAMPUS`/`DEPARTMENT`/`OWNED_ONLY`=`403` scope & Beat null/non-null `department_id` recipient rules; and `M6-PO-08-D` enforces explicit post-selection `OFFERED` creation [reconciling M6.1 `IN_PROGRESS` DB default via deferred migration], hard `openings_count` -> `FILLED`, `INACTIVE` company block, and `converted_to_full_time` PPO distinct from M6.6 outcomes.)*
5. **M6.5 — Visits and expert sessions:** department-scoped (`department__campus_id`) visit/session records, `OWNED_ONLY` / self-led `faculty_member` scoping, and aggregate counts (`AC-IND-04`). *(Post-M6.4 Governance Addendum `2026-12-17` — `M6-PO-09-A`–`H` + 4 explicit lifecycle rulings `APPROVED` in `GOVERNANCE_DECISION_REGISTER.md §8.C`, keeping M6.5 NOT started: `.visits.manage` / `.companies.manage` / `.companies.view` RBAC, faculty self-ownership + cross-scope `/companies/options/` active partner linking, `GOV-010` zero visit/session doc misuse, standalone active `Membership` eligibility + scoped `/members/`, `PLANNED`/`SCHEDULED` non-past date vs direct `COMPLETED` historical backfill, controlled audited `expected_updated_at` `COMPLETED` corrections, valid `0` counts, TZ-aware `session_date` + `tenants.timezone` filters, `P1` notification deferral, & zero `PSC-07`/`PSC-08`/student PII.)*
6. **M6.6 — Sponsored projects and outcomes:** `researchops.services.create_project_for_sponsorship(...)` (`M6-PO-05` Option A: `DRAFT`/`PROPOSED`, fail-closed `GOV-004`), atomic create-or-link (`uq_sponsored_research_project`), mandatory `Idempotency-Key`, integer-paise commitments, independent sponsorship cancellation, and tenant-safe outcome links (`AC-IND-05`).
7. **M6.7 — IndustryOps operational dashboard and workspace:** `9` canonical metrics (`§4.4`) / `11` presentation cards (`§5.8`), live bounded PG16 queries (`<= 15`), `ScopeResolver` isolation across direct and indirect entities, composite `analytics.dashboard.view AND ANY(industryops.*)` RBAC (`GOV-015` disabled), zero student/contact PII, and loading/empty/populated/error UI states (`AC-IND-06` per `M6-PO-03`).
8. **M6.8 — Acceptance, hardening and Phase-6 closure:** `AC-IND-01`–`AC-IND-06` full suite, PostgreSQL 16/FORCE RLS, `freezegun` Beat, `>= 85%` coverage, Playwright/Axe (`0` critical/serious), security/privacy regression, OpenAPI/TS sync, and closure audit report.

Phase 7 cross-module workflows and Phase 8 unified analytics remain separate.

---

## 7. M6.0 verdict and next gate

**M6.0 planning, governance reconciliation & schema micro-decision closure: COMPLETE (`M6-PO-01` through `M6-PO-06` approved; `D-02`/`D-03`/`D-04`/`D-06`/`M6.7` prerequisites documented; all three `M6.1` schema micro-decisions closed). Phase-6 implementation: READY FOR AUTHORIZATION (NOT YET STARTED).**

Preserved open governance & specialist gates (remaining `PENDING` / `PENDING SPECIALIST REVIEW` — do not bypass):
1. `GOV-003` numeric `max_companies` / tier caps & add-on INR pricing (keep DB-driven via `subscription_entitlements`).
2. `GOV-004` final `INNOVATION` quota rule (non-`DRAFT` `INNOVATION` remains fail-closed).
3. `GOV-015` proposed RBAC `.view` permissions (`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`).
4. `GOV-024` Indian Legal Counsel minor (`<18`) & future student contact review (`M6-PO-06` blocks `<18` onboarding & student contacts cleanly until closed).

No application code, migrations, permissions, production resources, Phase-7/8 features, or `c:/workflow/procamp` WIP state are altered. Proceed only upon explicit Product Owner authorization for PR #18 commit/push/merge and subsequent `M6.1`–`M6.8` implementation.
