# LabOps Phase 5 — M5.7 ResearchOps Core Management & Workspace Plan

- **Document status:** Implemented & merged; M5.8 Phase-5 acceptance audit `PASS` (2026-12-14)
- **Milestone:** `M5.7` — ResearchOps Core Management & Workspace (`AC-RES-01`, `AC-RES-02`, `AC-RES-07`)
- **Phase:** `PHASE-5` — ResearchOps MVP
- **Verified Baseline:** `main` at M5.7 frontend merge `cc790e9e6d5590afd194fe500b21d8924f2c4591`; backend PR #15 merge `0c3649ad0da0c00a58dad93ffb349360ce8acd0a`; post-merge CI Runs #194 and #253 both `4/4` green
- **Review & Reconciliation Date:** 2026-12-14
- **Authorization Boundary:** M5.7 backend and frontend implementation were separately authorized and merged in PRs #15 and #16. M5.8 records engineering closure only; Phase 6 IndustryOps and production deployment remain separately gated.

---

## 1. Objective & Architectural Positioning

M5.7 completes the ResearchOps P0 institutional surface by:

1. Exposing the already-implemented M5.2 domain services for **faculty profiles**, **institution-managed non-login student profiles**, **scoped candidate member selection** (`GET /api/v1/researchops/members/`, Gate #2), and **unified research projects** (`FACULTY_RESEARCH`, `STUDENT_PROJECT`, `INNOVATION`) through secured, paginated, OpenAPI-documented DRF endpoints under `/api/v1/researchops/`.
2. Enforcing PO-approved security & privacy remediations across existing M5.2/serializer layers: HTTP serializer-level rejection of student `email`/`phone` until `GOV-024` completes (Gate #1), `faculty_member` self-only profile enforcement and `OWNED_ONLY` campus/department checks (`services/profiles.py`), and peer-project PI hijack + `COMPLETED` structural immutability preserving authorized audited `outcome_summary` edits (`services/projects.py`, Gate #4).
3. Implementing the scoped **`GET /api/v1/researchops/dashboard/`** endpoint requiring **both** `analytics.dashboard.view` **AND** `researchops.projects.view` (Gate #3), reconciling all **`11` canonical `ANALYTICS_REPORTING_SPECIFICATION.md §4.3` KPIs** (`AC-RES-07`) with the **`13` module card summaries** (`RESEARCHOPS_SPECIFICATION.md §4.9`) via presentation-only splitting (`PO-M57-01`) and zero cross-module `industryops` queries (`PO-M57-02`).
4. Delivering the responsive, role-aware **Next.js App Router ResearchOps workspace** integrating existing M5.3–M5.6 team, guide, milestone, document, funding, publication, patent, innovation/prototype, and read-only LabOps booking/stock-usage links (`PO-M57-05`).
5. Synchronizing `backend/schema/openapi-v1.yaml` and `frontend/lib/api/generated/v1.ts` cleanly and verifying everything with unit, real PostgreSQL 16 (`FORCE RLS` / `labops_app`), Vitest, and Playwright desktop/mobile + Axe suites.

This milestone is **not** a student portal, external bibliographic indexer, patent e-filing integration, accounting ERP, IndustryOps collaboration module, or Phase-8 trend/Redis analytics engine.

---

## 2. Verified Repository Baseline & Reconciled Gap Matrix

*(Audited directly against `backend/apps/researchops/`, `backend/apps/labops/`, `backend/apps/permissions/`, `backend/apps/notifications/`, and `frontend/` on 2026-12-12.)*

### 2.1 Existing Implementation to Reuse (Zero Duplication)

| Area | Verified Repository Assets | Constraints & Findings Discovered During Audit |
|---|---|---|
| **Database Schema & Migrations (`0001`–`0006`)** | All `15` ResearchOps P0 tables (`FacultyProfile`, `StudentProfile`, `ResearchProject`, `ResearchProjectMember`, `ProjectGuide`, `ResearchMilestone`, `ProjectStatusHistory`, `ResearchFunding`, `FundingTransaction`, `Publication`, `PublicationAuthor`, `Patent`, `InnovationProject`, `PrototypeRecord`, `ProjectDocument`), `20` composite B-tree indexes (`idx_*`), Tier-3 `FORCE RLS`, composite FKs, `trg_project_status_history_immutable` / `trg_funding_transactions_immutable`, and functional case-insensitive unique indexes (`uq_students_tenant_roll_lower`, `uq_projects_tenant_code_lower`, `uq_publications_tenant_doi_lower`, `uq_patents_tenant_jur_app_num`, `uq_pub_authors_corresponding`). | **No database migration required for M5.7.** Preserve `0001`–`0006` immutable (`makemigrations --check --dry-run` clean). |
| **Profiles Service (`apps/researchops/services/profiles.py`)** | `create_faculty_profile`, `update_faculty_profile`, `get_faculty_profile` (`FacultyProfileAggregatedSummary` w/ scoped project/pub/patent counts), `list_faculty_profiles`, `create_student_profile`, `update_student_profile`, `get_student_profile`, `list_student_profiles`. | **3 verified gaps / defects (remediated in M5.7 per Gates #1 & #4):** **(1) Security defects:** `faculty_member` has `default_scope=ScopeLevel.DEPARTMENT` in `catalog.py:342`, allowing colleague profile edits unless constrained self-only, and `ScopeResolver.allows_location()` (`evaluator.py:225`) skips campus/dept checks under `OWNED_ONLY`; **(2) Privacy contract (`PO-M57-03` + Gate #1):** `POST`/`PATCH /student-profiles/` serializers MUST reject `email`/`phone` (`400`) and store zero contact fields until `GOV-024`, AND `update_student_profile` (`L1132-1164`, which currently writes raw `_record_diff()` contact values) MUST add `[REDACTED]` `AuditLog` scrubbing for defense-in-depth; **(3) API parity:** `list_*` helpers need unpaginated `QuerySet`s + batch enrichment (`full_name`, `employee_code`, scoped project participations on `get_student_profile`). |
| **Projects Service (`apps/researchops/services/projects.py`)** | `create_research_project` (`GOV-004` quota checks, `InnovationProject` auto-create, `ProjectStatusHistory`, `OutboxService.publish("researchops.project.created")`, direct `IN_PROGRESS` PI/approve guard), `update_research_project`, `get_research_project`, `list_research_projects`, `list_project_status_history`, `transition_research_project_status` (`ALLOWED_PROJECT_STATUS_TRANSITIONS`, `REVIEW_REQUIRED_PROJECT_TARGET_STATUSES`, outbox `researchops.project.status_changed`). | **4 verified gaps / defects (remediated in M5.7 per Gate #4):** **(1) Security defects:** `update_research_project` (`L510-613`) lets same-department peers reassign `principal_investigator_id` (enabling single-`PATCH` self-PI hijack + `IN_PROGRESS` start) and edit structural fields on `COMPLETED` projects; **(2)** `list_research_projects` lacks `guide_id` and `principal_investigator_id` filters + `QuerySet`/O(1) enrichment helper; **(3)** `PATCH /projects/{id}/` needs single atomic metadata + optional lifecycle transition inside one `transaction.atomic()` & single `expected_updated_at` check; **(4)** M5.2 underscore audit actions stay stable unless globally updated. |
| **Sub-Resource APIs (`apps/researchops/views.py`, `urls.py`)** | M5.3–M5.6 implemented `22` routes covering `/projects/{id}/{members,guides,milestones,documents,funding,innovation,prototypes}/`, `/funding/{id}/transactions/`, `/publications/*`, `/patents/*`. Notifications already route milestone alerts to `/researchops/projects/{id}?tab=milestones`. `teams.py:146` and `publications.py:1093` already load `.only("id","roll_number","full_name","program")` on students cleanly. | Missing parent/profile/member/dashboard routes: `/faculty-profiles/*`, `/student-profiles/*`, `/members/`, `/projects/`, `/projects/{id}/`, `/dashboard/`. OpenAPI `SPECTACULAR_SETTINGS` missing `StudentProfileStatusEnum`, `ResearchProjectTypeEnum`, `ResearchProjectStatusEnum`. |
| **RBAC & Module Boundaries (`catalog.py`, `.importlinter`, `org_views.py`, `labops/views.py`)** | `researchops.*` canonical permissions already seeded (`GOV-015` disabled). `.importlinter` enforces `apps.researchops` never imports `apps.labops`, `apps.industryops`, `apps.analytics`, `apps.notifications`, `apps.reports`, `apps.integrations`. `labops/views.py` already exposes `GET /api/v1/labops/bookings/?research_project_id=` & `GET /api/v1/labops/stock-transactions/?research_project_id=`. `require_tenant_permissions` (`evaluator.py:323`) evaluates `any(...)` per call. | **2 resolved UI/permission boundaries (Gates #2 & #3):** **(1)** `GET /api/v1/organization/memberships/` requires admin perms (`org_views.py:1022`) lacking on HODs/Coordinators/Faculty -> Gate #2 approves dedicated scoped **`GET /api/v1/researchops/members/`**; **(2)** `GET /api/v1/researchops/dashboard/` composes BOTH `analytics.dashboard.view` AND `researchops.projects.view` (blocking `lab_technician`/`inventory_manager`/`placement_officer`), and workspace Lab links gate on caller perms for **zero `403` network requests**. |
| **Frontend Workspace (`frontend/`)** | App Router shell (`AppShell.tsx`), `AuthProvider` (`can`/`canAny`), `QueryProvider` (`tenantQueryKey`), `LabOpsDashboardPage` reference pattern, `DataTable`, `DateRangePicker`, `ErrorState` (single `role="alert"` + `request_id`), `EmptyState`, `StatCard`, `ConfirmDialog`, `FileUploader`. Note `package.json` has **no `recharts` dependency** in Phase 5. | `/researchops/*` workspace routes do not exist yet; `AppShell.tsx` has no ResearchOps nav items; `frontend/lib/api/generated/v1.ts` lacks parent/profile/dashboard types. |

---

## 3. Non-Negotiable Product Owner Governance & Architecture Rules

| Governance / Decision | Mandatory Rule in M5.7 |
|---|---|
| **`PO-M57-01` (Dashboard KPI Mapping)** | Preserve all **11 canonical `AC-RES-07` metric definitions** (`ANALYTICS_REPORTING_SPECIFICATION.md §4.3`). Map the **13 module dashboard cards** (`RESEARCHOPS_SPECIFICATION.md §4.9`) strictly through presentation-only splitting (`Faculty`/`Student`/`Innovation` portfolio counts + `Active` / `Completed` / `Completion Rate %` + `Overdue Milestones` / `Delayed Projects` / `Outcomes`), never inventing new metrics or altering formulas. |
| **`PO-M57-02` (IndustryOps Boundary)** | ResearchOps dashboard and APIs query **ResearchOps-owned** completed projects (`status = COMPLETED` + non-empty `outcome_summary`) and verified outputs (`publications`, `patents`, `prototype_records`) ONLY. **Never** query or import `industryops.collaboration_outcomes` or `student_internships`. Cross-module outcome attribution remains deferred to Phase 7/8. |
| **`PO-M57-03` + Gate #1 (Student Contact Privacy & Collection Ban)** | **`StudentProfileCreateSerializer` and `StudentProfileUpdateSerializer` strictly reject `email` and `phone` inputs (`400 VALIDATION_ERROR`) — zero collection or storage via API until `GOV-024` legal review completes** (keeping nullable DB columns empty without migration). `student_profiles.email` and `phone` **MUST NEVER** appear in GET/POST/PATCH HTTP responses, project-member summaries, publication author payloads, dashboard payloads, `?search=` filters, `AuditLog.changes` (add `[REDACTED]` diff scrubbing in `update_student_profile`), server logs, notifications, or frontend UI. Keep academic/operational fields (`roll_number`, `full_name`, `program`, `current_semester`, `graduation_year`, `status`, `campus_id`, `department_id`) and scoped participation history. Does **not** waive `GOV-024` or its outstanding `<18` minor Legal review — under-18 student onboarding remains blocked prior to pilot legal clearance. |
| **`PO-M57-04` (Student HTTP Methods)** | Student profiles support collection **`GET`, `POST`** and detail **`GET`, `PATCH`** ONLY. **`DELETE` and `PUT` are unimplemented (`405 Method Not Allowed`).** Preserve all student records and historical participation permanently (using `status = WITHDRAWN` / `GRADUATED` / `ALUMNI` lifecycle states). |
| **`PO-M57-05` (LabOps Workspace Links)** | ResearchOps project workspace (`/researchops/projects/[id]`) may display read-only LabOps booking/consumable usage **strictly via existing LabOps HTTP read contracts** (`GET /api/v1/labops/bookings/?research_project_id=` and `GET /api/v1/labops/stock-transactions/?research_project_id=`) gated on the caller's existing LabOps read permissions. **Zero** imports of `apps.labops` models/services inside `apps.researchops` (`.importlinter` enforced). |
| **`GOV-003` / `GOV-004`** | Preserve `FACULTY_RESEARCH -> max_research_projects` and `STUDENT_PROJECT -> max_student_projects` on non-`DRAFT` creation/transitions; **keep `INNOVATION` non-`DRAFT` fail-closed (`403 GOVERNANCE_POLICY_PENDING`)**. Never invent numeric tier limits or add-on prices. |
| **`GOV-015`** | Keep `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`; use canonical seeded permissions only; zero `.view`/support proposed permissions in code or OpenAPI. |
| **`GOV-036` / `GOV-037`** | Preserve foundational `ResearchProject` contracts (`selectors.py`) and leave Phase-8 time-series trends, unified analytics, Recharts libraries, recurring digests, CSV/PDF reports, and Redis analytics caching outside M5.7. |

---

## 4. Detailed Backend Engineering & API Specification

All views inherit from `TenantBoundAPIView`, enforce `SubscriptionActiveWriteRequired` (allowing `GRACE_PERIOD` / `EXPIRED_RESTRICTED` `GET` reads and blocking writes with `403 SUBSCRIPTION_EXPIRED`), `LabOpsCookieJWTAuthentication` + mandatory TOTP MFA gate (`TenantWorkspaceMemberRequired`), `require_tenant_permissions(...)`, `ScopeResolver`, `LabOpsPagination` (`page_size = 25`, `max = 100`), `_assert_supported_query_params` (`400 VALIDATION_ERROR` on unknown params), and `_reject_unexpected_fields` (`400 VALIDATION_ERROR` on unknown/spoofed JSON keys such as `tenant_id`, `id`, `membership_id` override on StudentProfile, etc.). Empty `PATCH` payloads (`{}`) are rejected at HTTP serializer layer (`400 VALIDATION_ERROR`) while preserving service-level unchanged-field idempotency.

**Collection `POST` Pre-Idempotency Scope & Role Enforcement:** On top-level `POST` endpoints (`/faculty-profiles/`, `/student-profiles/`, `/projects/`), views MUST run lightweight tenant existence (`404`), `require_active_department`, `assert_campus_department_scope` (`403`), `OWNED_ONLY` caller campus/department matching (`403`), and `faculty_member` self-only verification (`403`) **before** invoking `_run_optional_idempotent_post()` so unauthorized callers never hit `422 IDEMPOTENCY_KEY_MISMATCH` replay oracles. Similarly, `StudentProfileCreateSerializer` and `StudentProfileUpdateSerializer` MUST explicitly reject `email` and `phone` keys (`400 VALIDATION_ERROR` citing `GOV-024` / `PO-M57-03`).

Cross-tenant UUIDs ALWAYS return **`404 RESOURCE_NOT_FOUND`**; same-tenant out-of-scope records return **`403 PERMISSION_DENIED`**; stale `expected_updated_at` returns **`409 CONFLICT`**; unsupported HTTP methods (`PUT`, `DELETE`) return **`405 METHOD_NOT_ALLOWED`**.

### 4.1 M5.7-A — Faculty Profiles (`/api/v1/researchops/faculty-profiles/`)

1. **Mandatory M5.2 Service Hardening Fix (`services/profiles.py`):**
   - Because `faculty_member` carries `default_scope = ScopeLevel.DEPARTMENT` (`catalog.py:342`), existing `assert_campus_department_scope` & `scope.allows_object` alone would permit Faculty A to create/overwrite Faculty B's profile in the same department.
   - Add explicit helper `_assert_faculty_profile_actor_authorized(...)` called in BOTH `create_faculty_profile()` and `update_faculty_profile()`:
     - When `trusted_internal=True`: bypasses actor self-check.
     - Otherwise, require **`actor_membership_id == target_membership_id`** OR caller holds **`"researchops.projects.approve"`** (the canonical oversight permission held by `institution_owner`, `institution_admin`, `university_admin`, `campus_admin`, `department_head`, `research_coordinator`, `research_director` — and NOT held by `faculty_member`)!
     - **Verified `OWNED_ONLY` Location Bypass Fix (`profiles.py:323, 526, 862, 1115`, Gate #4 Approved):** Because `ScopeResolver.allows_location()` (`evaluator.py:225`) skips `campus_id`/`department_id` verification under `ScopeLevel.OWNED_ONLY` whenever `owner_membership_id == caller.id`, `create_faculty_profile`, `update_faculty_profile`, `create_student_profile`, and `update_student_profile` MUST explicitly verify `campus_id`/`department_id` against `scope.campus_ids` / `scope.department_ids` (`evaluator.py:155-176`, which falls back cleanly to `[primary_campus_id]`/`[primary_department_id]` when explicit `scoped_*_ids` is empty) whenever `scope.scope_level == ScopeLevel.OWNED_ONLY` (`403 PERMISSION_DENIED` on foreign or empty campus/department create or move; reconcile existing `test_phase5_m52_unit.py:939`).
     - Re-verify existing M5.2 unit tests (`test_phase5_m52_unit.py:567`) and add positive/negative PG16 API tests verifying Faculty A receives `403` attempting `POST` or `PATCH` on Faculty B's profile in the same department, while Faculty A succeeds on their own profile and Coordinator/HOD/Admin succeeds within their `ScopeResolver` ceiling!
2. **Endpoints & Contracts:**
   - **`GET /api/v1/researchops/faculty-profiles/`** (`read=("researchops.projects.view", "researchops.profiles.manage")`):
     - Query allowlist: `campus_id`, `department_id`, `search` (matches `user__full_name`, `employee_code`, `designation`, `highest_qualification`, `orcid_id`, `scopus_id`), `page`, `page_size`.
     - Service: `list_faculty_profiles_queryset` + `enrich_faculty_profiles` (O(1) batch `Membership.select_related("user")` lookup -> zero N+1).
     - Response item fields (`FacultyProfileSummarySerializer`): `id`, `membership_id`, `full_name`, `employee_code`, `campus_id`, `department_id`, `designation`, `highest_qualification`, `research_areas`, `orcid_id`, `scopus_id`, `google_scholar_url`, `bio`, `created_at`, `updated_at`.
   - **`POST /api/v1/researchops/faculty-profiles/`** (`write=("researchops.profiles.manage",)`, optional `Idempotency-Key` via `_run_required`/`_run_optional_idempotent_post`):
     - Pre-idempotency validation: verify permission + active membership + self-only rule (`target_membership_id == actor` or `.approve`) + department/campus scope (`403` before `422` replay oracle, matching M5.5/M5.6!).
     - Body (`FacultyProfileCreateSerializer`): `{ "membership_id", "department_id", "campus_id"?, "designation"?, "highest_qualification"?, "research_areas"?, "orcid_id"?, "scopus_id"?, "google_scholar_url"?, "bio"? }`.
     - Responses: `201 Created` (`FacultyProfileSummarySerializer`), `400 VALIDATION_ERROR` (bad ORCID/Scopus/Scholar URL/campus-dept mismatch), `403` (missing perm, non-self `faculty_member`, out-of-scope, write-restricted subscription), `404` (missing membership/dept), `409 DUPLICATE_RESOURCE` (1:1 profile already exists).
   - **`GET /api/v1/researchops/faculty-profiles/{profile_id}/`** (`read=("researchops.projects.view", "researchops.profiles.manage")`):
     - Returns `FacultyProfileAggregatedSerializer` backed by `get_faculty_profile()`: all `FacultyProfileSummarySerializer` fields PLUS scoped (`filter_projects_by_scope`, `filter_publications_by_scope`, `filter_patents_by_scope`) `projects` brief list (`id`, `project_code`, `title`, `project_type`, `status`, `roles`) and counts: `active_projects_count`, `completed_projects_count`, `verified_publications_count`, `submitted_publications_count`, `verified_patents_count`, `granted_patents_count`. *(Never leaks cross-dept/out-of-scope projects or outputs.)*
   - **`PATCH /api/v1/researchops/faculty-profiles/{profile_id}/`** (`write=("researchops.profiles.manage",)`):
     - Body (`FacultyProfileUpdateSerializer`): any subset of `{ "department_id", "campus_id", "designation", "highest_qualification", "research_areas", "orcid_id", "scopus_id", "google_scholar_url", "bio", "expected_updated_at" }`. Rejects immutable `membership_id`/`tenant_id` (`400`). Returns `200 OK` (`FacultyProfileSummarySerializer`) or `409 CONFLICT` on stale `expected_updated_at`. `PUT` and `DELETE` -> `405`.

### 4.2 M5.7-B — Institution-Managed Student Profiles (`/api/v1/researchops/student-profiles/`)

1. **Mandatory M5.2 Privacy, API Contact Rejection & Audit Log Remediation (`services/profiles.py`, `PO-M57-03` + Gate #1 Approved):**
   - **API Serializer Contact Ban (`Gate #1`):** `StudentProfileCreateSerializer` and `StudentProfileUpdateSerializer` MUST **strictly reject `email` and `phone` inputs (`400 VALIDATION_ERROR`: `"Student email and phone collection is disabled until GOV-024 legal review completes."`)** — zero collection or persistence via ResearchOps APIs until `GOV-024` completes. Keep `student_profiles.email` / `phone` DB columns nullable/empty (`""`) without adding migrations, and ensure API views never forward `email` or `phone` to `create_student_profile` / `update_student_profile`.
   - **AuditLog & Error Redaction (Defense-in-Depth Fix):** Implement `[REDACTED]` contact scrubbing in `update_student_profile()` (`profiles.py:1132-1164`, which currently records raw `_record_diff()` diffs) so any internal call changing `email` or `phone` writes `{"from": "[REDACTED]" if old_val else "", "to": "[REDACTED]" if new_val else ""}` rather than raw values, and ensure serializer/exception error messages NEVER echo raw contact strings into HTTP responses, notifications, or server logs.
   - **Response Allowlist (`PO-M57-03`):** `StudentProfileSerializer` (used for `GET` list, `GET` detail, `POST` `201`, and `PATCH` `200`) MUST expose strictly:
     - `id`, `campus_id`, `department_id`, `membership_id` *(always `null` in MVP — `ADR-003`)*, `roll_number`, `full_name`, `program`, `current_semester`, `graduation_year`, `status`, `created_at`, `updated_at`.
     - `StudentProfileDetailSerializer` (returned by `GET /student-profiles/{id}/`) additionally includes `project_participations`: list of scoped `ResearchProjectMember` participations (`project_id`, `project_code`, `title`, `project_type`, `project_status`, `member_role`, `joined_at`, `is_active`, `primary_guide_name`), filtered strictly through `filter_projects_by_scope()`! Zero `email`, zero `phone`, zero `student_internships` (`IndustryOps`), zero `User` or `Membership` creation!
   - **Write Serializers (`StudentProfileCreateSerializer` / `StudentProfileUpdateSerializer`):** `POST` body allowlist: `{ "department_id", "campus_id"?, "roll_number", "full_name", "program"?, "current_semester"?, "graduation_year"?, "status"? }`; `PATCH` body allowlist: `{ "campus_id"?, "department_id"?, "roll_number"?, "full_name"?, "program"?, "current_semester"?, "graduation_year"?, "status"?, "expected_updated_at"? }`. Unknown fields and `email`/`phone` return `400 VALIDATION_ERROR` cleanly (`0` partial DB writes).
   - **HTTP Method Lock (`PO-M57-04`):** Collection supports `GET`/`POST`; detail supports `GET`/`PATCH`; `PUT` and `DELETE` are unimplemented (`405 Method Not Allowed`).
2. **Endpoints & Contracts:**
   - **`GET /api/v1/researchops/student-profiles/`** (`read=("researchops.students.manage",)`):
     - Query allowlist: `campus_id`, `department_id`, `graduation_year` (strict int bounded `1950..2100` -> `400 VALIDATION_ERROR` out of range), `status` (`StudentProfileStatus`), `search` *(strictly searches `roll_number`, `full_name`, `program` ONLY — never `email` or `phone`, preventing blind PII enumeration!)*, `page`, `page_size`.
     - Scoped via `_filter_students_by_scope()` (`TENANT`, `CAMPUS`, `DEPARTMENT`, and `OWNED_ONLY` via owned-project active participation!). Note `placement_officer` (`TENANT` scope, `researchops.students.manage`) can access student profiles without holding `researchops.projects.view`.
   - **`POST /api/v1/researchops/student-profiles/`** (`write=("researchops.students.manage",)`, optional `Idempotency-Key` after scope/permission/OWNED_ONLY pre-check):
     - Enforces `max_staff_users` unchanged (`0` users created, `membership_id=None`), unique case-insensitive `roll_number` (`409 DUPLICATE_RESOURCE`), active department/campus consistency (`400`/`404`/`403`), and zero `email`/`phone` collection (`400`).
   - **`GET /api/v1/researchops/student-profiles/{student_profile_id}/`** (`read=("researchops.students.manage",)`):
     - Enforces `_assert_student_in_scope()`. Returns `StudentProfileDetailSerializer` (`0` contact PII).
   - **`PATCH /api/v1/researchops/student-profiles/{student_profile_id}/`** (`write=("researchops.students.manage",)`):
     - Rejects `email`/`phone` (`400`), supports `expected_updated_at` (`409 CONFLICT`), immutable `tenant_id`/`membership_id` rejection (`400`), `OWNED_ONLY` campus/department placement enforcement (`403`), case-insensitive `roll_number` conflict (`409 DUPLICATE_RESOURCE`), and transition to `WITHDRAWN`/`GRADUATED`/`ALUMNI` preserving history.

### 4.3 M5.7-C — Unified Research Projects (`/api/v1/researchops/projects/`)

1. **`GET /api/v1/researchops/projects/`** (`read=("researchops.projects.view",)`):
   - Query allowlist: `project_type` (`ResearchProjectType`), `status` (`ResearchProjectStatus`), `campus_id`, `department_id`, `guide_id` *(active `ProjectGuide.guide_membership_id == guide_id`)*, `principal_investigator_id`, `search` (`project_code`, `title`), `page`, `page_size`.
   - Service: new `list_research_projects_queryset` + `enrich_research_projects` (batch fetches PI names, primary guide name, and active member/milestone counts in O(1) SQL queries) with `filter_projects_by_scope()` (`OWNED_ONLY` sees PI, creator, active member, OR active guide projects!).
2. **`POST /api/v1/researchops/projects/`** (`write=("researchops.projects.create",)`, optional `Idempotency-Key` checked after scope/dept validation):
   - Body (`ResearchProjectCreateSerializer`): `{ "project_type", "department_id", "campus_id"?, "project_code", "title", "description"?, "principal_investigator_id"?, "start_date"?, "expected_end_date"?, "status"?: "DRAFT"|"PROPOSED"|"IN_PROGRESS", "remarks"?, "innovation"?: { "problem_statement"?, "trl_level"?, "incubation_stage"?, "target_sector"? } }`.
   - Rules preserved via `create_research_project()`:
     - `FACULTY_RESEARCH` requires `principal_investigator_id` (`400`).
     - `INNOVATION` rejects `innovation` field if project is not `INNOVATION` (`400`); auto-creates 1:1 `InnovationProject` for `INNOVATION` (`DRAFT` allowed cleanly; `PROPOSED`/`IN_PROGRESS` raises `GovernanceBlockerError` `403 GOVERNANCE_POLICY_PENDING` per `GOV-004`).
     - Non-`DRAFT` `FACULTY_RESEARCH` enforces `max_research_projects`; non-`DRAFT` `STUDENT_PROJECT` enforces `max_student_projects` (`403 QUOTA_EXCEEDED` / fails closed if unconfigured).
     - `status == "IN_PROGRESS"` requires `researchops.projects.approve` OR (`actor == pi_id` with `pi_id is not None`) -> `403 PERMISSION_DENIED`.
     - Case-insensitive `project_code` uniqueness (`uq_projects_tenant_code_lower` -> `409 DUPLICATE_RESOURCE`).
3. **`GET /api/v1/researchops/projects/{project_id}/`** (`read=("researchops.projects.view",)`):
   - Enforces `get_project_for_scope()`. Returns full project metadata + `principal_investigator_name`, `created_by_name`, `primary_guide_name`, optional `innovation_profile` (null for non-`INNOVATION`), `status_history` (ordered ascending `changed_at`, each entry including `changed_by_name`), and read-only summary counts (`active_members_count`, `active_guides_count`, `milestones_count`, `funding_grants_count`, `documents_count`).
4. **`PATCH /api/v1/researchops/projects/{project_id}/`** (`write=("researchops.projects.update", "researchops.projects.approve")`):
   - Body (`ResearchProjectUpdateSerializer`): `{ "title"?, "description"?, "principal_investigator_id"?, "start_date"?, "expected_end_date"?, "outcome_summary"?, "status"?, "remarks"?, "actual_end_date"?, "expected_updated_at"? }`.
   - **Mandatory M5.2 Peer-Project PI Hijack & `COMPLETED` Mutation Hardening (`projects.py:510-613`, Gate #4 Approved):** Because `faculty_member` has `default_scope = ScopeLevel.DEPARTMENT` + `researchops.projects.update` without `.approve`, `update_research_project()` currently lets any department faculty colleague reassign `principal_investigator_id` to themselves on a peer's `DRAFT` project and subsequently satisfy `_assert_direct_start_authorized()` (`DRAFT -> IN_PROGRESS`), and lets any dept user mutate structural fields on `COMPLETED` projects. M5.7 remediation MUST:
     1. Restrict reassigning `principal_investigator_id` and editing peer-owned `DRAFT`/`PROPOSED`/`IN_PROGRESS`/`ON_HOLD` project metadata strictly to callers holding `researchops.projects.approve` or existing project ownership (`created_by_membership_id == actor` or pre-patch `principal_investigator_id == actor` -> `403 PERMISSION_DENIED` for unauthorized peers), and evaluate `_assert_direct_start_authorized` using pre-patch ownership / `researchops.projects.approve` so single-`PATCH` self-PI hijack + direct `IN_PROGRESS` transition is impossible (`403`).
     2. Lock `COMPLETED` projects strictly against structural mutations (`title`, `description`, `principal_investigator_id`, `start_date`, `expected_end_date` -> `409 INVALID_STATE_TRANSITION`), while **explicitly preserving authorized, audited `outcome_summary` edits on `COMPLETED` projects** (requiring `researchops.projects.approve` or project owner `created_by_membership_id`/`principal_investigator_id` within `ScopeResolver` ceiling, enforcing `expected_updated_at` -> `409 CONFLICT`, and logging structured `AuditService` changes).
   - **Atomic Combined Metadata + Lifecycle Handler (`patch_research_project_with_transition`):**
     - Validates serializer fields strictly: `actual_end_date` or non-empty `remarks` supplied without `status` fails with `400 VALIDATION_ERROR`; passing `status == project.status` (self-transition) fails with `409 INVALID_STATE_TRANSITION`.
     - Validates pre-lock permissions (`status` in `{UNDER_REVIEW, APPROVED, REJECTED}` strictly requires `researchops.projects.approve` — `403` before acquiring DB row locks).
     - Inside one `@transaction.atomic()`: acquires single `SELECT ... FOR UPDATE` on `ResearchProject`, asserts `expected_updated_at` (`409 CONFLICT`) once, rejects edits on `CANCELLED`/`REJECTED` (`409 INVALID_STATE_TRANSITION`), blocks structural edits when `status == COMPLETED` (`409`, permitting authorized `outcome_summary` edits only), evaluates peer-edit & direct-start authorization cleanly against pre-update ownership, applies validated metadata updates, then transitions `status` via `ALLOWED_PROJECT_STATUS_TRANSITIONS` (`GOV-004` quota guard on `DRAFT -> non-DRAFT`, appending `ProjectStatusHistory`, `AuditService`, `OutboxService.publish("researchops.project.status_changed")`).
   - **Existing Project/Team Outbox Notification Formatters (`apps/notifications/services.py`):** M5.7 must also wire `_format_event_copy()` branches for the 4 existing ResearchOps outbox events (`researchops.project.created`, `researchops.project.status_changed`, `researchops.project.assigned`, `researchops.project.guide_assigned`) routing `action_url` directly to `/researchops/projects/{project_id}` instead of falling through to generic `LabOps Alert`.
   - `PUT` and `DELETE` -> `405 Method Not Allowed`.
5. **Scoped Candidate Member Picker (`GET /api/v1/researchops/members/` — Gate #2 Approved):**
   - Because `GET /api/v1/organization/memberships/` requires admin-only `organization.users.invite | organization.roles.manage` (`org_views.py:1022`), M5.7 implements dedicated scoped read endpoint **`GET /api/v1/researchops/members/`** (mirroring LabOps `GET /api/v1/labops/maintenance/technicians/` pattern).
   - **Permissions:** `TenantBoundAPIView` + `require_tenant_permissions(read=("researchops.profiles.manage", "researchops.projects.create", "researchops.projects.update", "researchops.projects.approve"))` (zero admin-perm dependency; `lab_technician`, `inventory_manager`, `lab_manager`, `placement_officer`, `auditor`, `read_only_user`, `industry_relations_officer` receive `403 PERMISSION_DENIED`).
   - **Tenant, Role & Object-Level Scoping (`ScopeResolver`):** Queries active `Membership` + active `User` rows inside `tenant_context` (`FORCE RLS`), constrained by `ScopeResolver` ceiling (`TENANT` -> all tenant active staff memberships; `CAMPUS` -> `primary_campus_id IN scoped_campus_ids`; `DEPARTMENT` -> `primary_department_id IN scoped_department_ids`; `OWNED_ONLY` -> caller's own `Membership` record only!). Optional `?campus_id=` / `?department_id=` filters intersect cleanly with caller scope (returning empty `200` on out-of-scope IDs to prevent org enumeration).
   - **Query Allowlist & Minimum Response Shape:** Supports `campus_id`, `department_id`, `search` (`user__full_name` and `employee_code` only — never `email`/`phone`), `without_faculty_profile` (`true`/`false`), `eligible_guide_only` (`true`/`false`, filtering active memberships with a valid tenant `FacultyProfile`), `page`, `page_size` (`LabOpsPagination`, ordered `user__full_name, id`; unknown params -> `400`). Each item returns strictly **`{ "id", "full_name", "employee_code", "primary_campus_id", "primary_department_id", "has_faculty_profile" }`** (zero email, phone, roles, MFA status, or platform metadata).

---

## 5. Dashboard Specification (`M5.7-D`) & `11`-to-`13` Card Traceability (`PO-M57-01`, `PO-M57-02`)

- **Endpoint:** `GET /api/v1/researchops/dashboard/`
- **Permission (Gate #3 Approved — Composite `AND` Requirement):** Requires **BOTH** **`analytics.dashboard.view`** **AND** **`researchops.projects.view`** (implemented cleanly via `[SubscriptionActiveWriteRequired(), require_tenant_permissions(read=("analytics.dashboard.view",))(), require_tenant_permissions(read=("researchops.projects.view",))()]`). General analytics access alone (`analytics.dashboard.view` without `researchops.projects.view`) MUST NOT expose ResearchOps dashboard information (`403 PERMISSION_DENIED` for `lab_technician`, `inventory_manager`, `placement_officer`, or custom roles missing either permission). Preserves `GOV-015` (`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`).
**Query Parameters (Strict Allowlist — unknown params return `400 VALIDATION_ERROR`):**
- `campus_id` (UUID, optional)
- `department_id` (UUID, optional)
- `project_type` (`FACULTY_RESEARCH | STUDENT_PROJECT | INNOVATION`, optional)
- `date_from`, `date_to` (`YYYY-MM-DD`, optional; if both omitted, defaults to cumulative academic portfolio; if `date_from` only -> resolves `[date_from, today]`; if `date_to` only without `date_from` -> `400 VALIDATION_ERROR`; when resolved, `date_from <= date_to` and `span_days <= 3650`, UTC inclusive calendar day bounds matching `labops/services/dashboard.py:141-163`)
- `currency` (`3`-letter ASCII currency code, optional, normalized `.strip().upper()`, defaults to `"INR"` per `ANALYTICS §4.3`; non-3-char ASCII returns `400 VALIDATION_ERROR`)

**Scoping, Child-Table Filtering & Enumeration Safety:**
- All tables scoped by `ScopeResolver` (`TENANT`, `CAMPUS`, `DEPARTMENT`, `OWNED_ONLY` via `filter_projects_by_scope`, `filter_publications_by_scope`, `filter_patents_by_scope`).
- Because `research_milestones`, `research_project_members`, `project_guides`, `research_funding`, `funding_transactions`, and `prototype_records` carry NO `campus_id`/`department_id` columns, their queries MUST filter strictly via `research_project_id__in=scoped_projects` (matching `campus_id`, `department_id`, `ScopeResolver`, and optional `project_type`).
- `today` date reference uses UTC `now_dt.date()` consistently (matching `labops/services/dashboard.py:411`).
- Passing a valid UUID for a `campus_id`/`department_id` belonging to another tenant or outside caller's scope MUST return **`200 OK` with zeroed metrics**, never `403`/`404` (preventing UUID enumeration).
- **`PO-M57-02` Enforcement:** Zero imports or queries on `industryops.collaboration_outcomes` or any `apps.industryops` table.

**Top-Level JSON Response Structure (`200 OK`):**
```json
{
  "as_of_date": "2026-12-12",
  "filters": {
    "campus_id": null, "department_id": null, "project_type": null,
    "date_from": null, "date_to": null, "currency": "INR", "scope_level": "TENANT"
  },
  "metrics": {
    "total_non_draft_projects": 0,
    "active_projects_count": 0,
    "completed_projects_count": 0,
    "project_completion_rate_percent": "0.00",
    "projects_by_type": { "faculty_research": 0, "student_project": 0, "innovation": 0 },
    "overdue_milestones_count": 0,
    "open_pending_milestones_count": 0,
    "delayed_projects_count": 0,
    "faculty_participation_count": 0,
    "student_participation_count": 0,
    "funding": {
      "currency": "INR",
      "allocated_amount_paise": 0,
      "disbursed_paise": 0,
      "spent_paise": 0,
      "remaining_allocated_paise": 0,
      "cash_in_hand_paise": 0,
      "utilization_percent": "0.00"
    },
    "publications": { "verified_count": 0, "submitted_pending_count": 0 },
    "patents": {
      "verified_total_count": 0,
      "verified_by_status": { "FILED": 0, "PUBLISHED": 0, "EXAMINATION": 0, "GRANTED": 0, "ABANDONED": 0, "REJECTED": 0 },
      "submitted_pending_count": 0
    },
    "prototypes": { "total": 0, "in_build": 0, "tested": 0, "demonstrated": 0 },
    "completed_project_outcomes_count": 0
  }
}
```
*(All integer monetary totals use `*_paise` integer keys; decimal percentages format as 2dp `Decimal` strings via `ROUND_HALF_UP`, matching `LabOpsDashboardMetrics`.)*

### Authoritative `11` Canonical Metrics (`ANALYTICS §4.3`) <-> `13` Card Mapping (`RESEARCHOPS §4.9`)

| # | Canonical `ANALYTICS §4.3` Metric | Exact Calculation Definition & Scope | JSON Field(s) in `metrics` | Mapped UI Card(s) in `RESEARCHOPS §4.9` (Presentation Split Only) |
|---:|---|---|---|---|
| **1** | **Total Non-Draft Projects** | `COUNT(*)` on scoped `research_projects` where `status NOT IN ('DRAFT','CANCELLED','REJECTED')` *(plus `project_type` if filtered)* | `total_non_draft_projects` | **Card 1:** Total Non-Draft Projects |
| **2** | **Active Projects** | `COUNT(*)` on scoped `research_projects` where `status IN ('APPROVED','IN_PROGRESS','ON_HOLD')` | `active_projects_count` | **Card 2:** Active Projects *(Approved / In Progress / On Hold)* |
| **3** | **Project Completion Rate (%)** | `Num`: `COUNT(*) WHERE status = 'COMPLETED'` / `Denom`: `COUNT(*) WHERE status IN ('IN_PROGRESS','ON_HOLD','COMPLETED')` `* 100` (`ROUND_HALF_UP` 2dp; `0.00` if denom = `0`). Optional date window filters `COALESCE(actual_end_date, expected_end_date, created_at::date)` in `[date_from, date_to]`. | `completed_projects_count`, `project_completion_rate_percent` | **Card 3:** Completed Projects *(shows `completed_projects_count` + `project_completion_rate_percent%` subtitle)* |
| **4** | **Faculty / Student / Innovation Counts** | `COUNT(*)` on scoped non-draft `research_projects` (`status NOT IN ('DRAFT','CANCELLED','REJECTED')`) grouped by `project_type` (`sum == total_non_draft_projects`) | `projects_by_type: { faculty_research, student_project, innovation }` | **Card 4:** Faculty Research Projects · **Card 5:** Student Projects · **Card 6:** Innovation Projects |
| **5** | **Overdue Milestones & Delayed Projects** | `overdue_milestones_count`: `COUNT(*)` of `research_milestones` (`research_project_id__in=non_draft_scoped`) where `status = 'OVERDUE'`; `open_pending_milestones_count`: `status IN ('PENDING','IN_PROGRESS')` on `APPROVED`/`IN_PROGRESS`/`ON_HOLD` projects; `delayed_projects_count`: `COUNT(DISTINCT rp.id)` where `rp.status IN ('APPROVED','IN_PROGRESS','ON_HOLD')` AND (`rp.expected_end_date < now_dt.date()` [UTC] OR exists `research_milestones` with `status = 'OVERDUE'`) | `overdue_milestones_count`, `open_pending_milestones_count`, `delayed_projects_count` | **Card 7:** Milestones Overdue & Open Queue *(highlights `overdue_milestones_count` + pending/in-progress count)* · **Card 8:** Delayed Projects |
| **6** | **Faculty Participation** | Distinct count (`len(union_set)`) of `Membership` IDs across active `research_project_members` (`membership_id IS NOT NULL`, `is_active=True`) **UNION** active `project_guides` (`guide_membership_id`, `is_active=True`) on scoped `APPROVED`/`IN_PROGRESS`/`ON_HOLD`/`COMPLETED` projects *(when date window supplied: project overlaps `[date_from, date_to]` via `COALESCE(start_date, created_at::date) <= date_to` and `COALESCE(actual_end_date, expected_end_date, date_to) >= date_from`)* | `faculty_participation_count` | Surfaced inside **Card 4** subtitle (*Active Faculty Participating*) + Portfolio Summary Strip |
| **7** | **Student Project Participation** | Distinct `student_profile_id` count across active `research_project_members` (`student_profile_id IS NOT NULL`, `is_active=True`) on scoped `APPROVED`/`IN_PROGRESS`/`ON_HOLD`/`COMPLETED` projects | `student_participation_count` | Surfaced inside **Card 5** subtitle (*Active Students Participating*) + Portfolio Summary Strip |
| **8** | **Sanctioned Funding & Spend (₹)** | On scoped non-cancelled/non-rejected/non-draft projects matching `currency`: `allocated_amount_paise = SUM(allocated_amount_paise)` across `status IN ('SANCTIONED','ACTIVE','EXHAUSTED','CLOSED')` (`PROPOSED` excluded); `disbursed_paise = SUM(DISBURSEMENT) - SUM(REFUND)`; `spent_paise = SUM(EXPENDITURE)`; `remaining_allocated_paise = allocated_amount_paise - spent_paise`; `cash_in_hand_paise = disbursed_paise - spent_paise`; `utilization_percent = 0.00` if `allocated_amount_paise <= 0` else `(spent_paise / allocated_amount_paise * 100)` (`ROUND_HALF_UP` 2dp). When date window supplied: grants filter `COALESCE(sanctioned_date, created_at::date)` in window (`research_funding.created_at` fallback) while ledger sums filter `FundingTransaction.transaction_date` in window across all scoped `currency`-matching non-`PROPOSED` grants (`ANALYTICS §4.3` notes multi-year grants may skew short windows). | `funding: { currency, allocated_amount_paise, disbursed_paise, spent_paise, remaining_allocated_paise, cash_in_hand_paise, utilization_percent }` | **Card 9:** Research Funding *(Sanctioned vs. Spent + CSS utilization bar)* |
| **9** | **Verified Publications** | Scoped `publications` (`filter_publications_by_scope`; filtered to matching `research_project_id__in` ONLY when `?project_type=` is explicitly supplied, otherwise includes standalone publications): `verified_count` (`VERIFIED`), `submitted_pending_count` (`SUBMITTED`). Optional date window filters `published_date` in `[date_from, date_to]` (or `publication_year` between `date_from.year`..`date_to.year` when `published_date IS NULL`). | `publications: { verified_count, submitted_pending_count }` | **Card 10:** Publications *(highlights `verified_count` + `submitted_pending_count` pending queue)* |
| **10** | **Verified Patents (Filed / Granted)** | Scoped `patents` (`filter_patents_by_scope`; filtered by `project_type` only when `?project_type=` supplied): `verified_total_count` (`verification_status = 'VERIFIED'`), `verified_by_status` keyed by exact uppercase `PatentStatus` enum (`FILED`, `PUBLISHED`, `EXAMINATION`, `GRANTED`, `ABANDONED`, `REJECTED`), `submitted_pending_count`. Optional date window filters `filing_date` in `[date_from, date_to]`. | `patents: { verified_total_count, verified_by_status, submitted_pending_count }` | **Card 11:** Patents *(highlights Verified `GRANTED` & `verified_total_count` + pending count)* |
| **11** | **Prototypes & Project Outcomes** | Scoped `prototype_records` (`research_project_id__in=scoped_projects`; `prototypes: { total, in_build, tested, demonstrated }`; optional date window filters `COALESCE(demonstration_date, created_at::date)` in `[date_from, date_to]`) **AND** `completed_project_outcomes_count`: `COUNT(*)` of scoped `COMPLETED` `research_projects` with non-empty trimmed `outcome_summary` (optional date window filters `COALESCE(actual_end_date, expected_end_date, created_at::date)` in `[date_from, date_to]`; **strictly ResearchOps-only per `PO-M57-02`**). | `prototypes: { total, in_build, tested, demonstrated }`, `completed_project_outcomes_count` | **Card 12:** Prototypes by Stage · **Card 13:** Completed Project Outcomes *(ResearchOps-only note)* |

**Query Budget:** Entire `get_researchops_dashboard_summary()` MUST execute in **`<= 15` SQL queries** (target **`<= 10` queries**, verified with `django-assert-num-queries` in unit + PG16 CI).

---

## 6. Frontend Architecture & Workspace UX Specification (`M5.7-E`)

### 6.1 Navigation & Implemented Route Matrix (`UI_UX §4.2` & `FRONTEND_ARCHITECTURE §2` Reconciled)

1. **`AppShell.tsx` Permission-Gated Navigation (Strict canonical perms; zero `403` links):**
   - `ResearchOps Dashboard` (`/researchops`): *(Note: LabOps dashboard lives at `/labops/dashboard`, whereas ResearchOps keeps `/researchops` per `UI_UX_SPECIFICATION §4.2` & `FRONTEND_ARCHITECTURE §2`.)* Visible **ONLY when `can("analytics.dashboard.view") && can("researchops.projects.view")`** (exact match to Gate #3 backend composite RBAC requirement — prevents `lab_technician`, `inventory_manager`, `placement_officer`, or custom single-permission roles from seeing dead `403` dashboard links).
   - `Research Projects` (`/researchops/projects`): `can("researchops.projects.view")`
   - `Faculty Profiles` (`/researchops/faculty`): `canAny("researchops.projects.view", "researchops.profiles.manage")`
   - `Student Profiles` (`/researchops/students`): `can("researchops.students.manage")`
   - `Publications Queue` (`/researchops/publications`): `canAny("researchops.projects.view", "researchops.publications.manage", "researchops.publications.verify")`
   - `Patents Queue` (`/researchops/patents`): `canAny("researchops.projects.view", "researchops.patents.manage", "researchops.patents.verify")`
2. **Routes Delivered in M5.7:**
   - **`/researchops`**: Scoped Dashboard (Campus / Dept / Project Type / Date Range / Currency filter bar + `13` KPI cards mapped cleanly to `11` canonical metrics + overdue milestone alert banner + lightweight accessible funding utilization bar + deep links to `/researchops/projects`, `/researchops/publications?verification_status=SUBMITTED`, `/researchops/patents?verification_status=SUBMITTED`). **No `Recharts` dependency in Phase 5** (deferred to Phase 8 per `GOV-037`).
   - **`/researchops/faculty` & `/researchops/faculty/[id]`**: Searchable, paginated faculty directory + create/edit modal (self-edit vs admin oversight per `researchops.projects.approve`; candidate selector backed by `GET /api/v1/researchops/members/?without_faculty_profile=true` when creating on behalf of scoped colleagues) + detail profile showing ORCID/Scopus/Scholar links and scoped projects/publications/patents summaries.
   - **`/researchops/students` & `/researchops/students/[id]`**: Institution-managed student participant directory & detail view showing **"No student login required in MVP · Staff-managed participant record (ADR-003)"** notice, zero `email`/`phone` input fields or display (`PO-M57-03` + Gate #1), status filter (`ACTIVE`/`GRADUATED`/`WITHDRAWN`/`ALUMNI`), graduation year filter, zero Delete buttons (`PO-M57-04`), and detail page showing scoped ResearchOps project participations.
   - **`/researchops/projects`**: Unified Project Explorer with instant tabs (`All`, `Faculty Research`, `Student Projects`, `Innovation`) synced to `?project_type=`, status/campus/dept/guide/search filters (`GET /api/v1/researchops/members/` for PI/staff member selectors without requiring `/organization/memberships/`), Create Project dialog (enforcing PI requirement for `FACULTY_RESEARCH` and displaying explicit `GOV-004` note that non-`DRAFT` `INNOVATION` projects are blocked pending PO quota resolution).
   - **`/researchops/projects/[id]`**: Unified Project Workspace reading `?tab=` *(so M5.4 milestone notification links `/researchops/projects/{id}?tab=milestones` open directly on the Milestones tab!)* and composing existing M5.3–M5.6 APIs cleanly across tabs:
     - `Overview & Lifecycle` (edit metadata, atomic status transition dialog respecting role gates `.approve` / PI direct-start, immutable `ProjectStatusHistory` timeline)
     - `Team & Guides` (`research_project_members` staff XOR student, `project_guides` `PRIMARY_GUIDE`/`CO_GUIDE` with FacultyProfile eligibility note)
     - `Milestones` (`PENDING`/`IN_PROGRESS`/`OVERDUE`/`COMPLETED`/`CANCELLED`, overdue badge, `expected_updated_at`)
     - `Funding Ledger` (grants summary + integer-paise INR formatting + append-only `DISBURSEMENT`/`EXPENDITURE`/`REFUND` form generating client UUID `Idempotency-Key` per attempt + zero edit/delete actions)
     - `Documents` (`FileUploader` presign -> attach -> download URL, quarantine warnings, unlink without delete)
     - `Publications & Patents` (project-linked list + link to `/researchops/publications` / `/patents`)
     - `Innovation & Prototypes` (**tab/queries enabled ONLY when `project_type === "INNOVATION"`**, managing `TRL 1–9`, `incubation_stage`, and `PrototypeRecord` versions + image photos)
     - `Lab Resources (Read-Only)` (**`PO-M57-05`:** fires `GET /api/v1/labops/bookings/?research_project_id={id}` ONLY if `canAny("labops.bookings.request","labops.bookings.approve","labops.laboratories.view","labops.assets.view")` and `GET /api/v1/labops/stock-transactions/?research_project_id={id}` ONLY if `can("labops.inventory.view")`! If caller such as `research_coordinator`/`research_director` lacks `labops.inventory.view`, renders an informative permission note with zero `403` requests).
   - **`/researchops/publications` & `/researchops/patents`**: Scoped registry & verification queue (`SUBMITTED -> VERIFIED | REJECTED` with non-blank rejection remarks and explicit server/client self-verification guard), `PO-M56-03` `VERIFIED` patent prosecution update dialog, and `PO-M56-03b` `REJECTED -> SUBMITTED` resubmit flow.
   - **Stand-alone `/researchops/funding`, `/researchops/milestones`, `/researchops/prototypes` Routes (`FRONTEND_ARCHITECTURE §2`):** Explicitly documented as project-scoped workspace tabs (`/researchops/projects/[id]?tab=funding|milestones|innovation`) in P0 rather than separate orphan routes without backend collection APIs.

### 6.2 Client State, Caching, Error & Accessibility Discipline

- Use `tenantQueryKey(tenantId, ...)` on every TanStack Query hook and invalidate on writes & tenant switch.
- Pass `expected_updated_at` cleanly on every `PATCH`; surface `409 CONFLICT` with refresh/reload action.
- Generate fresh `Idempotency-Key` per user submit intent on funding transactions and preserve on retry of the identical payload.
- Honor `auth.subscription.is_write_restricted` (disable write CTAs while showing `GRACE_PERIOD`/`EXPIRED` banner).
- Render loading skeletons, `EmptyState`, single `role="alert"` inline date validation (`DateRangePicker`), and `ErrorState` (showing `request_id` + Retry).
- WCAG 2.2 AA compliance verified via `@axe-core/playwright` on desktop (`1280x720`) and mobile (`390x844`).

---

## 7. Security, Concurrency & Lock-Ordering Guarantees

1. **Global Lock Acquisition Order (Deadlock-Free):**
   - Level 1: Optional `pg_advisory_xact_lock` via `execute_idempotent_operation()` (only AFTER tenant/scope/permission pre-checks!).
   - Level 2: `Membership` row lock (`create_faculty_profile` 1:1 creation serialization).
   - Level 3: `ResearchProject` row lock (`get_project_for_scope(..., lock_for_update=True)`).
   - Level 4: Child / Extension / Quota rows (`SubscriptionEntitlement` quota check on transition, `StudentProfile` update, `InnovationProject`, `ProjectStatusHistory` append, `AuditService`, `OutboxService`).
2. **Pre-Validation Scope Checks:** On all `POST`/`PATCH` routes, check tenant existence (`404`) and `ScopeResolver` (`403`) BEFORE idempotency replay lookup (`422`) or serializer body leakage.
3. **Zero Student PII Vectors (`PO-M57-03`):** Enforced across serializers, selectors, `AuditLog` redaction, outbox/notification formatters, search fields, exception messages, and Playwright network body assertions. *(Note on `apps/core/logging.py`: current `SENSITIVE_KEY_TOKENS` scrubs secrets/tokens and masks emails only when `mask_emails=True`, with **no phone regex or `phone` key token** — M5.7 must explicitly add `phone`/`mobile`/email scrubbing guards or ensure student contact values never enter log records/error messages.)*
4. **Module Isolation & CI Quality Gates:** `.importlinter` 5/5 contracts green; `ruff`, `mypy --strict`, `bandit`, `makemigrations --check`, `spectacular --validate --fail-on-warn`, `openapi-typescript` zero drift, Prettier, ESLint, `tsc --noEmit`, Vitest, Next production build, Gitleaks, and real PG16 `>= 85%` branch coverage gate (`GOV-014`) maintained strictly.

---

## 8. Comprehensive Risk Register & Test Plan

### 8.1 Risk & Mitigation Register

| Domain | Severity | Mitigation |
|---|---|---|
| `faculty_member` (`DEPARTMENT` scope) editing colleague `FacultyProfile` or hijacking peer project PI / mutating `COMPLETED` structural fields (`Gate #4`) | **HIGH** | Enforce self-only check (`target == actor` or `researchops.projects.approve`) in `profiles.py`, block peer `principal_investigator_id`/peer `DRAFT` edits & single-`PATCH` self-PI hijack in `projects.py`, lock `COMPLETED` structural fields (`409`), and preserve audited owner/approver `outcome_summary` updates (`expected_updated_at`). |
| `OWNED_ONLY` scope bypassing campus/dept placement in `profiles.py` (`Gate #4`) | **HIGH** | Enforce `scope.campus_ids` / `scope.department_ids` (`evaluator.py:155-176`) inside `profiles.py` when `scope_level == OWNED_ONLY` (`403` on foreign/unscoped campus/dept create or move). |
| Student `email`/`phone` collection, storage, or leakage before `GOV-024` (`PO-M57-03` + `Gate #1`) | **HIGH** | Reject `email`/`phone` explicitly on `StudentProfileCreateSerializer` & `StudentProfileUpdateSerializer` (`400 VALIDATION_ERROR`); exclude from responses/search/notifications/UI; implement `[REDACTED]` `AuditLog` scrubbing in `update_student_profile`; harden `logging.py`/exceptions against phone/email strings. |
| Dashboard RBAC or non-admin member picker causing unauthorized data access or `403` UI noise (`Gates #2 & #3`) | **HIGH** | Require **both** `analytics.dashboard.view` AND `researchops.projects.view` on backend `/dashboard/` + `AppShell`; serve candidate member pickers from scoped `GET /api/v1/researchops/members/` (minimum fields only); gate workspace Lab links on caller LabOps perms (`0` `403`s). |
| Combined metadata + status `PATCH /projects/{id}/` causing `409 CONFLICT` or partial commit | **MEDIUM** | Single atomic wrapper `patch_research_project_with_transition` validating `expected_updated_at` once under `FOR UPDATE`. |
| Dashboard KPI N+1 queries or standalone pub/patents lost under `?project_type=None` | **MEDIUM** | Single-pass conditional aggregations (`<= 15` queries asserted via `django-assert-num-queries`); apply `project_type` filter to outputs only when parameter is supplied. |

### 8.2 Verification Matrix (Backend, PG16, Frontend, Playwright)

- **Backend Offline Unit + Serializer/View Tests (`test_phase5_m57_unit.py`):** Query param allowlists (`400`), unknown JSON fields (`400`), student `email`/`phone` rejection on `POST`/`PATCH` (`400`) & zero persistence (`Gate #1`), `GET /api/v1/researchops/members/` permission/scope/`OWNED_ONLY`/min-field/zero-email-phone tests (`Gate #2`), dashboard composite `analytics.dashboard.view` AND `researchops.projects.view` unit matrix (`Gate #3`), peer PI hijack `403` + `COMPLETED` structural block `409` + authorized `COMPLETED` `outcome_summary` edit `200` + `OWNED_ONLY` profile campus/dept `403` (`Gate #4`), `StrictIntegerPaiseField` KPI assertions, `DELETE` `405` on student/faculty/project routes, `AuditLog` contact redaction, `GOV-004` `INNOVATION` fail-closed (`403`), `PO-M57-02` zero `industryops` queries, `11`-metric & `13`-card formula tests, OpenAPI enum registration & TS schema sync check, plus `0` migration changes (`makemigrations --check`).
- **PostgreSQL 16 Real DB Integration (`test_phase5_m57_postgres.py` under `labops_app` `NOBYPASSRLS` + `FORCE RLS`):** Full 15-role RBAC matrix (`401`/`403`/`200`/`201`) incl. denying `lab_technician`/`inventory_manager`/`placement_officer` & single-perm custom roles on `/dashboard/` (`Gate #3`), `/members/` scope (`TENANT`/`CAMPUS`/`DEPARTMENT`/`OWNED_ONLY` self-only, non-admin HOD/Coordinator `200`, `0` email/phone leak, `Gate #2`), cross-tenant `404` non-disclosure, scope isolation across profile/project/dashboard queries (`200` zeros on spoofed foreign UUIDs), `<= 15` dashboard SQL query-count assertion, concurrent faculty/student/project creation (`ThreadPoolExecutor`/`Barrier`), `GRACE_PERIOD`/`EXPIRED_RESTRICTED` read-allowed/write-`403`, and populated M5.1–M5.7 `labops` selector regression.
- **Frontend Unit & Build (`frontend/tests/phase5-m57-researchops.test.tsx`):** `AppShell` nav gating across all roles (verifying `placement_officer` sees Student Profiles **without** ResearchOps Dashboard link per `Gate #3`, `lab_technician`/`inventory_manager` see zero ResearchOps links, `research_coordinator` uses `/researchops/members/` cleanly and fires zero `403` stock queries on project workspace Lab Resources tab), KPI card mapping + zero-data + invalid-date single-alert + `ErrorState` retry rendering, student zero contact UI inputs & omission + "No student login required in MVP" notice, `COMPLETED` project structural lock vs `outcome_summary` edit dialog, grace-mode read-only button locks, Prettier/ESLint/`tsc --noEmit`/`next build`.
- **Full-Stack Playwright E2E + Accessibility (`frontend/e2e/phase5-m57-researchops.spec.ts`):** End-to-end flows on live Django + PG16 + Redis for `institution_owner`, `research_coordinator`, `faculty_member`, `department_head` across desktop (`1280x720`) & mobile (`390x844`): `/researchops/members/` dropdown flow, create/edit own faculty profile vs `403` colleague edit check, create/update student profile (verifying zero `email`/`phone` UI fields & zero contact PII in network/DOM), create & approve `FACULTY_RESEARCH`/`STUDENT_PROJECT` + `DRAFT` `INNOVATION`, verify `COMPLETED` `outcome_summary` update, verify dashboard KPI cards & filters, attach team/guide/milestone/funding/doc + verify publication & patent, confirm ZERO console/page errors, ZERO `401`/`403` network requests during normal journeys, and `@axe-core/playwright` zero critical/serious WCAG violations (`--repeat-each=3 --retries=0`).

---

## 9. Approved PO Confirmation Gates (`#1–#4`) & Two-PR Delivery Sequence

### Product Owner Approved Confirmation Gates (`2026-12-12` — Resolved Before Coding)

1. **Gate #1 — Student Contact Information (`PO-M57-03` — `APPROVED`):**
   - **Reject** student `email` and `phone` inputs strictly at API serializer level (`400 VALIDATION_ERROR` on `POST`/`PATCH /api/v1/researchops/student-profiles/`).
   - **Do not** collect or store `email` or `phone` via ResearchOps endpoints until **`GOV-024`** Legal review completes *(preserving existing nullable DB columns empty without schema migration)*.
   - Keep `email`/`phone` excluded from API responses, `?search=` filters, server logs, `AuditLog` events (adding `[REDACTED]` service-level defense-in-depth in `profiles.py`), notifications, and frontend interfaces.
2. **Gate #2 — Scoped ResearchOps Candidate Member Picker (`APPROVED`):**
   - Add dedicated **`GET /api/v1/researchops/members/`** requiring `researchops.profiles.manage | researchops.projects.create | researchops.projects.update | researchops.projects.approve` — zero dependency on admin-only `organization.users.invite`/`organization.roles.manage`.
   - Enforce active tenant (`FORCE RLS`), active `Membership`, active `User`, role RBAC, and `ScopeResolver` ceiling (`TENANT`/`CAMPUS`/`DEPARTMENT`/`OWNED_ONLY` self-only), returning minimum fields `{ id, full_name, employee_code, primary_campus_id, primary_department_id, has_faculty_profile }` ONLY.
3. **Gate #3 — ResearchOps Dashboard RBAC (`APPROVED`):**
   - Require **BOTH** `analytics.dashboard.view` **AND** `researchops.projects.view` on `GET /api/v1/researchops/dashboard/` (composed via DRF permission instances in `get_permissions()`) AND mirror identically in `AppShell` navigation (`can("analytics.dashboard.view") && can("researchops.projects.view")`).
   - General analytics access alone must never expose ResearchOps information (`403 PERMISSION_DENIED`). Preserves **`GOV-015`** (`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`; zero proposed permissions added).
4. **Gate #4 — Peer Project, `COMPLETED` & `OWNED_ONLY` Hardening (`APPROVED`):**
   - Block unauthorized peer-project `principal_investigator_id` reassignment & peer `DRAFT`/`PROPOSED`/`IN_PROGRESS`/`ON_HOLD` edits in `update_research_project` (`403`) including single-`PATCH` self-PI hijack before `DRAFT -> IN_PROGRESS`.
   - Lock `COMPLETED` structural fields (`title`, `description`, `principal_investigator_id`, `start_date`, `expected_end_date` -> `409 INVALID_STATE_TRANSITION`), while **preserving authorized, audited `outcome_summary` edits on `COMPLETED` projects** (owner or `.approve`, `expected_updated_at`, structured `AuditLog`).
   - Enforce `scope.campus_ids` / `scope.department_ids` (`ScopeResolver`) on `OWNED_ONLY` profile creation/updates in `profiles.py` (`403`).

### Delivery Sequence & M5.8 Closure Status

1. **Stage 1 — Implementation Readiness & PO Approvals Complete (`DONE` `2026-12-12`):** Confirmation Gates `#1–#4` approved and synchronized across specs; ready for explicit M5.7 Backend PR coding authorization *(keeping unresolved commercial/legal/specialist `GOV-*` registers separate: `GOV-003`, `GOV-004` innovation blocker, `GOV-015` disabled, `GOV-024` legal review)*.
2. **Stage 2 — Backend PR #15 (`feat/researchops-m5.7-api-dashboard`) — DONE:** merged as `0c3649ad0da0c00a58dad93ffb349360ce8acd0a`; exact-head and post-merge CI passed, post-merge Run #194 (`49124921369`) green `4/4`. *(Zero migrations added.)*
3. **Stage 3 — Frontend PR #16 (`feat/researchops-m5.7-workspace`) — DONE:** merged as `cc790e9e6d5590afd194fe500b21d8924f2c4591`; exact-head and post-merge CI passed, post-merge Run #253 (`49205355655`) green `4/4`.
4. **Stage 4 — Phase-5 Formal Closure (`M5.8`) — AUDIT PASS:** Full `AC-RES-01`–`07` audit and owner direction recorded in [`M5_8_PHASE_5_FORMAL_CLOSURE_REPORT.md`](./M5_8_PHASE_5_FORMAL_CLOSURE_REPORT.md). Formal documentation closure becomes effective on this PR's merge; Phase 6 IndustryOps and production deployment remain separately gated.

---

## 10. Formal Acceptance Criteria Traceability (`AC-RES-01`, `AC-RES-02`, `AC-RES-07`)

M5.7 satisfies completion ONLY when:
- **`AC-RES-01`:** Faculty & non-login student profile REST APIs, `GET /api/v1/researchops/members/` scoped candidate picker (`Gate #2`), `1:1` constraint, `faculty_member` self-only & `OWNED_ONLY` campus/dept enforcement (`Gate #4`), `max_staff_users` zero consumption, **`email`/`phone` serializer rejection (`400`) & complete exclusion across responses/search/logs/audit/notifications/UI (`PO-M57-03` + `Gate #1`)**, `PO-M57-04` no-`DELETE`, and PG16 RLS/scope tests all pass.
- **`AC-RES-02`:** Unified 3-type project CRUD/lifecycle APIs, peer PI hijack & `COMPLETED` structural immutability preserving authorized audited `outcome_summary` edits (`Gate #4`), `GOV-004` quota separation & fail-closed `INNOVATION` block, `ProjectStatusHistory` immutability, atomic metadata + transition `PATCH`, case-insensitive code uniqueness, and UI project explorer/workspace journeys pass.
- **`AC-RES-07`:** `GET /api/v1/researchops/dashboard/` requires **both** `analytics.dashboard.view` **AND** `researchops.projects.view` (`Gate #3`, preserving `GOV-015` disabled), matches all `11` canonical `ANALYTICS_REPORTING_SPECIFICATION.md §4.3` formulas across `ScopeResolver` levels, renders all `13` `RESEARCHOPS_SPECIFICATION.md §4.9` presentation cards cleanly (`PO-M57-01`), executes `0` `industryops` queries (`PO-M57-02`), stays `<= 15` SQL queries, and enforces `PO-M57-05` zero-`403` LabOps read links in the workspace UI.


## 11. M5.8 Formal Closure Evidence

The full criterion-by-criterion evidence ledger, merged commit SHAs, exact-head and post-merge CI runs, residual governance gates, and Phase-6 boundary are recorded in [M5_8_PHASE_5_FORMAL_CLOSURE_REPORT.md](./M5_8_PHASE_5_FORMAL_CLOSURE_REPORT.md). M5.7 backend and frontend are merged on `main`; the M5.8 documentation PR is the final Phase-5 closure record.
