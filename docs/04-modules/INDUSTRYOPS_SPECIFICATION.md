# IndustryOps Module — Functional Specification

**Document Status:** Active (Wave 4 — Core Operational Modules)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 4.1C`, `Sec 5`, `Sec 6`, `Sec 10.5`)  
**Architecture & DB Contracts:** [SYSTEM_ARCHITECTURE.md](../01-architecture/SYSTEM_ARCHITECTURE.md) | [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) | [INTEGRATION_ARCHITECTURE.md](../01-architecture/INTEGRATION_ARCHITECTURE.md)  
**Security & Business Rules:** [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md) | [BUSINESS_LOGIC_SPECIFICATION.md](../06-business/BUSINESS_LOGIC_SPECIFICATION.md)

---

## 1. Purpose, Scope & Actor Model

**Module C — IndustryOps** centralizes institutional partnerships with companies: partner directories, contacts, interaction histories, MoUs, student internships, faculty industrial visits, industry-sponsored projects, expert sessions, and collaboration outcomes.

### MVP Actor Model (`ADR-009`)
- **Internal Institutional Officers Only in MVP:** `industry_relations_officer`, `placement_officer`, `institution_owner`, `institution_admin`, `university_admin`, `campus_admin`, and authorized `department_head` / `faculty_member` roles manage all company and opportunity records.
- **External Company Login Excluded from MVP:** Partner companies do **not** log into LabOps; `company_contacts` are business directory records. Schema readiness (`internship_opportunities.source_channel`) preserves a clean path for a future Partner Portal (`P2`).
- **Priority Legend:** `P0` (Launch Essential) | `P1` (Post-Launch Stabilization) | `P2` (Wave 4 Advanced IndustryOps) | `OUT OF SCOPE` (`Master PRD Sec 2.4` — full ATS/recruitment portal).

---

## 2. Functional Capabilities & MVP Scope Matrix

| Area | Feature | Priority | Authoritative Tables (`DATA_DICTIONARY.md`) | Schema Status |
|---|---|---|---|---|
| **5.1 Companies** | Company directory, industry sector, owner, status, contacts, interaction timeline, docs | `P0` | `companies`, `company_contacts`, `company_interactions`, `industry_documents`, `file_records` | Existing |
| **5.2 MoUs** | MoU registration, `D-02`/`D-07` scoped RBAC, validity dates, status history, expiry alerts, successor renewal lineage, PDF-only activation & signed PDFs | `P0` | `mou_agreements`, `mou_status_history`, `industry_documents` | Existing M6.1 + **Additive M6.3 Migration** (`predecessor_mou_id` + `chk_mou_dept_requires_campus`) |
| **5.3 Internships** | Officer-entered opportunities (`INTERNAL_OFFICER`), student applications, selection, internship tracking, completion cert, PPO conversion | `P0` | `internship_opportunities`, `internship_applications`, `student_internships`, `student_profiles` | Existing |
| **5.3 Internships** | Dedicated `eligibility_criteria` / `required_skills` & post-internship feedback fields | `P1` | `internship_opportunities` / `student_internships` extensions | **Proposed Schema Change (`PSC-06`)** |
| **5.4 Visits** | Visit planning, company/dept/lead faculty, participant count, summary, status | `P0` | `faculty_industry_visits` | Existing |
| **5.4 Visits** | Student participant roster, formal HOD approval, attendance list & visit document FKs | `P1` | `visit_participants` + `faculty_industry_visits` / `industry_documents` extensions | **Proposed Schema Change (`PSC-07`)** |
| **5.5 Sponsored Projects** | Corporate sponsorship linked via FK to `research_projects`, amount, MoU link, milestones & outcomes | `P0` | `sponsored_projects`, `research_projects`, `mou_agreements` | Existing (`ADR-010`) |
| **5.5 Sponsored Projects** | Structured `terms_summary` field (using `industry_documents` SOW in MVP) | `P1` | `sponsored_projects` / `expert_sessions` extensions | **Proposed Schema Change (`PSC-08`)** |
| **5.6 Expert Sessions** | Speaker, company, hosting dept, schedule, attendee headcount, completion status | `P0` | `expert_sessions` | Existing |
| **5.6 Expert Sessions** | Post-session feedback score/notes & session report attachment link | `P1` | `expert_sessions` extension | **Proposed Schema Change (`PSC-08`)** |
| **5.7 Outcomes** | Collaboration outcomes linked via composite FKs to `research_projects`, `publications`, `patents` | `P0` | `collaboration_outcomes` | Existing (`ADR-010`) |
| **5.8 Dashboard** | IndustryOps KPIs & engagement metrics | `P0` | Aggregations over IndustryOps tables | Existing |
| **Future Portal** | External company self-service portal & company scoring | `P2` | Future partner auth & scoring (`Master PRD Sec 18 Wave 4`) | Deferred |

---

## 3. Detailed Functional Specifications

### 5.1 Company Management (`P0`)
- **Company Registration & Quota (`M6-PO-04` Option A `APPROVED` `2026-12-14`):** Authorized officers (`industryops.companies.manage`) register `companies` (`name`, `industry_sector`, `website`, `city`, `address`, `status`: `PROSPECT` | `ACTIVE` | `INACTIVE`, `owner_membership_id`) subject to **tenant-scoped normalized name uniqueness (`LOWER(BTRIM(name))`)**. Both `PROSPECT` and `ACTIVE` companies count toward `max_companies`; `INACTIVE` companies do not count while historical MoUs, interactions, internships, visits, sessions, sponsorships, and outcomes remain preserved (`ON DELETE RESTRICT`). Creating a `PROSPECT`/`ACTIVE` company **and** reactivating an `INACTIVE` company (`INACTIVE → PROSPECT | ACTIVE`) enforce `subscription_entitlements` quota headroom inside `@transaction.atomic()` advisory-locked guards (`403 QUOTA_EXCEEDED`); `company_contacts` consume zero company quota, add-ons expand `limit_value` without tier upgrades, and numeric tier limits/add-on prices remain DB-driven & `PENDING` under `GOV-003`. Indirect `ScopeResolver` resolves via `owner_membership_id -> Membership` (`TENANT` sees all; `OWNED_ONLY` sees self-owned only; `CAMPUS`/`DEPARTMENT` filter by owner's `primary_campus_id`/`primary_department_id` and exclude unscoped `NULL`-owner rows fail-closed). Read-only `GET /api/v1/industryops/companies/quota/` and scoped `GET /api/v1/industryops/members/` supply directory quota status and internal owner candidates under `industryops.companies.view`.
- **Contacts (`company_contacts`):** Multiple non-login business points of contact (`full_name`, `designation`, `department`, `email`, `phone`, `is_primary`, `is_active`) enforced by partial unique `uq_company_contacts_primary` (`WHERE is_primary = true AND is_active = true`, updated cleanly via `SELECT ... FOR UPDATE` with service clearing `is_primary = false` on deactivation). Deactivate (`is_active = false`) or return `409 RESOURCE_IN_USE` when referenced by `company_interactions`; mask/omit raw corporate `email`/`phone` strings from `audit_logs.changes` & stdout logs.
- **Interaction History (`company_interactions`):** Chronological create-only activity log (`CALL`, `EMAIL`, `MEETING`, `CAMPUS_VISIT`, `FOLLOW_UP`) tied to `company_id`, optional active `contact_id`, `subject`, `notes`, `occurred_at`, and `logged_by_membership_id`.
- **Company Documents (`industry_documents` — `D-04` Implemented in `M6.2`):** Attaches NDAs, profiles, or proposals (`file_records`) via `documents` service (`industryops.sponsored_projects.manage` included in `MODULE_UPLOAD_PERMISSIONS[DocumentModule.INDUSTRYOPS]` and `authorize_industryops_document_access` registered in `IndustryOpsConfig.ready()` enforcing resource-specific write RBAC on upload, S3-prefix confirmation `/documents/{file_id}/confirm/`, and attachment: `company` -> `industryops.companies.manage`, `mou` -> `industryops.mous.manage`, `sponsored_project` -> `industryops.sponsored_projects.manage`, `internship` -> `industryops.internships.manage`, checking both FKs independently on dual attachment, rejecting unknown `resource_type` fail-closed `400`, enforcing tenant + parent scope, and issuing private 60–300s signed download URLs via `upload-url/`, `documents/`, and `download-url/`).

### 5.2 MoU Management (`P0` — Reconciled via `M6-PO-01` & `M6-PO-07` [`D-02`, `D-07`]; M6.3 Implemented Locally, PG16/E2E CI Pending)
- **Authorization (`D-02` — `M6-PO-07A`):**
  - **Metadata Read (`GET /mous/`, `/mous/{id}/`, `/mous/expiring/`, `/mous/{id}/history/`):** Permitted with **`industryops.mous.manage` OR `industryops.companies.view`** (`catalog.py` unchanged; `GOV-015` remains disabled `PENDING SPECIALIST REVIEW`).
  - **Signed Document Download (`signed_document_id`, `/mous/{id}/signed-document/download-url/`, `mou` `industry_documents`, & shared `/documents/{file_id}/download-url/`):** Restricted **exclusively to `industryops.mous.manage`** AND must pass tenant + `D-07` organizational scope checks. `industryops.companies.view` alone does **not** grant signed MoU PDF access (`403 PERMISSION_DENIED`).
  - **All MoU Write Operations (create, update, activate, terminate, renew, signed PDF upload/attach):** Restricted strictly to **`industryops.mous.manage`** + tenant + `D-07` organizational scope.
- **Organizational Scope (`D-07` — `M6-PO-07B` Strict Fail-Closed):**
  - `TENANT` users (`institution_owner`, `institution_admin`, `university_admin`, `industry_relations_officer` per effective permissions) may access institution-wide `(campus_id = NULL, department_id = NULL)`, campus, and department MoUs.
  - `CAMPUS` users may access **only** MoUs where `campus_id IN scope.campus_ids` (`NULL, NULL` institution-wide MoUs are never widened or visible).
  - `DEPARTMENT` users may access **only** MoUs where `department_id IN scope.department_ids` (`NULL`-scoped MoUs are never visible).
  - `OWNED_ONLY` users remain strictly fail-closed to self-owned records matching any assigned organizational scope and never see `NULL`-scoped institution-wide MoUs via fallback.
  - **Campus/Department Input Resolution & DB Guard:** When `department_id` is provided and `campus_id` is omitted, resolve `campus_id` automatically from that `Department` inside the active tenant. Reject inconsistent `(campus_id, department_id)` combinations (`400 VALIDATION_ERROR`), and enforce PostgreSQL `CHECK` constraint **`chk_mou_dept_requires_campus`** (`department_id IS NULL OR campus_id IS NOT NULL`) via additive M6.3 migration alongside `fk_mous_campus_department`.
- **Creation, Company Eligibility & PDF-Only Document Rules (`M6-PO-07E`):**
  - New MoUs (`industryops.mous.manage`) ALWAYS start in **`DRAFT`** (explicit non-`DRAFT` creation status rejected `400 VALIDATION_ERROR`) and link to a non-`INACTIVE` (`PROSPECT` or `ACTIVE`) tenant `companies` row — **reject creation (and renewal) against `INACTIVE` companies**.
  - Mandatory non-blank `reference_number` (`BTRIM(reference_number) <> ''` DB check `chk_mou_ref_nonblank`; trimmed on input; blank/whitespace-only rejected `400`) enforced unique per tenant via `uq_mou_tenant_ref_lower` on `(tenant_id, LOWER(BTRIM(reference_number)))` (case/whitespace collisions rejected `409 DUPLICATE_RESOURCE`; distinct tenants isolated; historical MoUs preserved), `title`, `scope_summary`, `start_date`, `end_date` (`>= start_date`), and `renewal_status` (`NOT_STARTED`, `IN_RENEWAL`, `RENEWED`, `DECLINED`).
  - **Signed Agreement PDF-Only Rule:** Signed agreements attached to `signed_document_id` MUST be **PDF-only** — validate BOTH `.pdf` extension AND `application/pdf` MIME type (plus server magic bytes & `upload_status = 'AVAILABLE'`, not `QUARANTINED`, tenant-owned `DocumentModule.INDUSTRYOPS`). Activating **`DRAFT → ACTIVE` requires a valid attached signed PDF** (`400`/`409` if missing/unconfirmed/non-PDF). Private 60–300s download URLs route exclusively via `authorize_industryops_document_access` enforcing `industryops.mous.manage` + `D-07` scope.
- **Renewal Semantics & Additive Schema Prerequisite (`M6-PO-07C`):**
  - Renewing an **`ACTIVE`**, **`EXPIRING_SOON`**, or **`EXPIRED`** MoU (when its partner company is not `INACTIVE`) MUST **create a new successor MoU** (default `DRAFT` per `Creation → DRAFT`, requiring its own valid signed PDF to activate) while atomically transitioning the predecessor MoU to **`RENEWED`** (`renewal_status = 'RENEWED'`) inside `@transaction.atomic()` (`SELECT FOR UPDATE`).
  - The successor receives its own unique normalized `reference_number` (`uq_mou_tenant_ref_lower`), independent validity dates (`start_date`/`end_date`), independent `signed_document_id`, independent `mou_status_history` & `industry_documents`, and an explicit link **`predecessor_mou_id`** (`fk_mous_predecessor` composite tenant FK `ON DELETE RESTRICT`, `chk_mou_no_self_predecessor`, partial unique index `uq_mou_predecessor` blocking concurrent double-renewals in PostgreSQL).
  - **Additive Migration (`0003_mou_predecessor_and_org_scope`):** Implemented in M6.3 (`backend/apps/industryops/migrations/0003_mou_predecessor_and_org_scope.py`), adding `predecessor_mou_id`, `fk_mous_predecessor`, `chk_mou_no_self_predecessor`, `uq_mou_predecessor`, and `chk_mou_dept_requires_campus` alongside table-owner `FORCE RLS` backfill of `campus_id` from `departments`, preserving M6.1 records, composite FKs, `FORCE RLS`, `uq_mou_tenant_ref_lower`, and immutable `mou_status_history` (PG16 runtime migration execution pending CI).
- **Lifecycle State Machine & `M6-PO-01` Expiry Boundaries (`M6-PO-07H`):**
  - Allowed transitions (`mou_status_history` appends an immutable row on every change using `MouStatusHistory(TenantBaseModel)` `changed_at`-only matching `ProjectStatusHistory`, zero `created_at`/`updated_at`, `changed_by_membership_id = NULL` for Beat automation, `AppendOnlyTenantManager` + `REVOKE UPDATE, DELETE, TRUNCATE` + `trg_mou_status_history_immutable`):
    - **Creation → `DRAFT`** (default)
    - **`DRAFT → ACTIVE`** (requires valid attached signed PDF)
    - **`DRAFT → TERMINATED`** (allowed)
    - **`ACTIVE → EXPIRING_SOON`** (automated daily Celery Beat transition)
    - **`ACTIVE → RENEWED`** (allowed strictly through successor MoU creation)
    - **`ACTIVE → TERMINATED`** (allowed)
    - **`ACTIVE → EXPIRED`** (Beat scheduler recovery only when past `end_date`)
    - **`EXPIRING_SOON → ACTIVE`** (allowed when an authorized extension updates `end_date > tenant_local_today + 60 days`)
    - **`EXPIRING_SOON → RENEWED`** (allowed strictly through successor MoU creation)
    - **`EXPIRING_SOON → TERMINATED`** (allowed)
    - **`EXPIRING_SOON → EXPIRED`** (automated daily Celery Beat transition)
    - **`EXPIRED → RENEWED`** (allowed strictly through successor MoU creation)
    - **All other transitions** (including manual `DRAFT -> EXPIRING_SOON`/`EXPIRED`/`RENEWED`, un-backed `RENEWED` without successor, transitions out of terminal `RENEWED`/`TERMINATED`, or `EXPIRED -> ACTIVE`) are **rejected (`409 INVALID_STATE_TRANSITION`)**.
  - **Expiry Thresholds (`M6-PO-01` Preserved, Using Tenant IANA `tenants.timezone`):** Let `days_left = (end_date - tenant_local_today).days` where `tenant_local_today` is evaluated strictly in `tenants.timezone` (never server timezone), skipping `end_date IS NULL`:
    - `days_left == 61` (`> 60`): **no** expiry transition or alert.
    - `days_left == 60` (and catch-up `0 <= days_left <= 60` from `ACTIVE`): transition `ACTIVE → EXPIRING_SOON` and emit **`60d`** alert.
    - `days_left == 30`: emit **`30d`** alert.
    - `days_left == 7`: emit **`7d`** alert.
    - `days_left == 0` (`end_date == tenant_local_today`): MoU remains **`EXPIRING_SOON`** with **no** `expired` alert.
    - `days_left < 0` (`tenant_local_today > end_date`): Beat transitions `EXPIRING_SOON → EXPIRED` (or `ACTIVE → EXPIRED` recovery) and emits **`expired`** alert.
- **Expiring Endpoint (`GET /api/v1/industryops/mous/expiring/?days=...` — `M6-PO-07G`):** Computes `tenant_local_today` using the tenant's configured `tenants.timezone` and returns in-scope (`D-07`), non-terminal active agreements (`status IN ('ACTIVE', 'EXPIRING_SOON')`, `end_date IS NOT NULL`) matching **`end_date <= tenant_local_today + days`**, ensuring overdue but not-yet-processed MoUs are surfaced cleanly alongside upcoming expirations.
- **Expiry Notifications, Recipients, Idempotency & Reliability (`M6-PO-07D`, `M6-PO-07F`, `M6-PO-07H`):**
  - Daily Beat sweep isolates processing per tenant (one tenant failure never aborts subsequent tenants), locks candidate MoUs (`SELECT FOR UPDATE`), and emits outbox event `industryops.mou.expiring` (rendered via dedicated `notifications` copy formatter, under existing `NotificationCategory.INDUSTRY_MOUS`) using exact key **`mou_exp:{mou_id}:{end_date.isoformat()}:{threshold}`** (`threshold` in `{'60d', '30d', '7d', 'expired'}`). Repeated sweeps inside the same cycle emit zero duplicates (`uq_outbox_tenant_idempotency` / `uq_notifications_dedup_key`); updating `end_date` permits fresh threshold delivery for the new cycle.
  - **Eligible Recipients:** `industry_relations_officer`, `institution_admin`, and matching `campus_admin` for campus-specific MoUs (`campus_id IS NOT NULL`), verifying active `User`, active `Membership`, effective `industryops.mous.manage`, and matching `D-07` organizational scope while excluding inactive, unauthorized, out-of-scope (`campus_admin` excluded from `(NULL, NULL)` MoUs), and explicit `DENY`-override recipients. Supports safe retries and empty-recipient recovery (lifecycle transition commits cleanly while zero-recipient sweeps do not permanently burn alert eligibility once an eligible recipient is added/reactivated).

```mermaid
stateDiagram-v2
    [*] --> DRAFT: Create (INACTIVE Co. Rejected)
    DRAFT --> ACTIVE: Activate (Valid Signed PDF Required)
    DRAFT --> TERMINATED: Terminate
    ACTIVE --> EXPIRING_SOON: Daily Beat (0 <= days_left <= 60)
    ACTIVE --> RENEWED: Renew (Create Successor MoU)
    ACTIVE --> TERMINATED: Terminate
    ACTIVE --> EXPIRED: Scheduler Recovery Only (days_left < 0)
    EXPIRING_SOON --> ACTIVE: Extension (end_date > today + 60d)
    EXPIRING_SOON --> RENEWED: Renew (Create Successor MoU)
    EXPIRING_SOON --> TERMINATED: Terminate
    EXPIRING_SOON --> EXPIRED: Daily Beat (days_left < 0)
    EXPIRED --> RENEWED: Renew (Create Successor MoU)
```

### 5.3 Internship Management (`P0` / `P1`)
- **Opportunity Creation (`P0`):** `placement_officer` or `industry_relations_officer` (`industryops.internships.manage`) logs `internship_opportunities` (`company_id`, optional `mou_id`, optional `department_id`, `title`, `description` *(containing eligibility & required skills in `P0`)*, `openings_count`, `stipend_paise`, `application_deadline`, `source_channel = 'INTERNAL_OFFICER'`, `status`: `OPEN` | `CLOSED` | `FILLED` | `CANCELLED`).
- **Applications & Privacy Boundary (`P0` — `M6-PO-06` Option A `APPROVED` `2026-12-14`):** Officers nominate/record `student_profiles` into `internship_applications` (`UNIQUE (tenant_id, opportunity_id, student_profile_id)`), advancing `status`: `APPLIED → SHORTLISTED → SELECTED | REJECTED | WITHDRAWN`, strictly subject to the two-tier privacy separation (`DATA_PRIVACY.md §2`):
  - **Narrowly Scoped Student Selector (`GET /api/v1/industryops/students/`):** Explicitly recognizes `full_name` and `roll_number` as minimized student personal data permitted **solely** on this read-only endpoint (`industryops.internships.manage` via `researchops.selectors`; accessible in seeded `catalog.py` to `placement_officer`, `industry_relations_officer`, and `TENANT`/`CAMPUS` admins — `department_head` and `faculty_member` lack `.internships.manage`), purpose-limited to internal internship selection, strictly scoped by `tenant_id` + `campus_id`/`department_id` (`ScopeResolver`; `OWNED_ONLY` denied fail-closed; default `ACTIVE` cohort, `WITHDRAWN` blocked from nomination), zero external/company access (`ADR-009`), returning **only** the `9` minimum necessary fields (`id`, `roll_number`, `full_name`, `campus_id`, `department_id`, `program`, `current_semester`, `graduation_year`, `status` — no field added without documented necessity).
  - **Prohibited Exposure & Unresolved Legal Gate (`GOV-024`):** Student `email`, `phone` (rejected `400`), `DOB`, `Aadhaar`, and home address are prohibited unconditionally; **all other** IndustryOps APIs (`/internships/`, `/internship-applications/`, `/student-internships/`, etc.) reference strictly `student_profile_id` (UUID) only; zero student-identifying personal data may appear in company-facing payloads (`ADR-009`), notifications (`industryops.internship.completed` omits `student_name`/`roll_number`), `/industryops/dashboard/` metrics, exports, `audit_logs` diffs, or stdout logs; and **under-18 (`<18`) minor onboarding remains blocked** pending **`GOV-024` (`PENDING SPECIALIST REVIEW` — NOT resolved)**.
- **Deadline Alerts (`P0` — `M6-PO-02` Option A, `APPROVED`):** Daily Celery Beat sweep inside `tenant_context()` calculates `tenant_local_today` in the **tenant's configured IANA timezone** (`tenants.timezone` — never assuming UTC or server-local timezone) and emits `industryops.internship.deadline_approaching` when `status = 'OPEN'`, `application_deadline IS NOT NULL`, and **`application_deadline - 3 days <= tenant_local_today <= application_deadline` (inclusive of both boundaries, including deadlines occurring today)**, using exact deduplication key `int_dl:{opportunity_id}:{application_deadline}:3d` (compatible with `uq_outbox_tenant_idempotency` and `uq_notifications_dedup_key` per-recipient suffixing). Repeated Beat runs produce no duplicates, and updating `application_deadline` permits a new alert for the new deadline value. `CLOSED`, `FILLED`, and `CANCELLED` opportunities, `NULL`-deadline records, and past deadlines produce no alert **with no automatic opportunity closure**. Notifications dispatch via `In-App` and `Email` at `Normal` priority to active `placement_officer` and `industry_relations_officer` memberships enforcing tenant isolation, department/role recipient scope, `industryops.internships.manage` permission checks (**no new permissions**), notification preferences under `NotificationCategory.INDUSTRY_MOUS` (**no new `INTERNSHIPS` category**), and the existing outbox retry and dead-letter delivery pipeline, with **zero student PII** (`GOV-024`, `PO-M57-03`, `M6-PO-06`).
- **Active Internship Tracking (`P0`):** Selecting a candidate converts/creates a `student_internships` record (`student_profile_id`, `company_id`, optional `opportunity_id` & `application_id`, optional `faculty_mentor_membership_id`, `role_title`, `start_date`, `end_date >= start_date`, `status`: `OFFERED` → `IN_PROGRESS` → `COMPLETED` | `DROPPED`, `converted_to_full_time` boolean, and `certificate_file_id` accessed solely via private 60–300s signed URLs).
- **Structured Eligibility & Feedback (`P1` — `PSC-06`):** Dedicated `eligibility_criteria` / `required_skills` on `internship_opportunities` and `feedback_summary` on `student_internships`.

### 5.4 Industry Visits (`P0` / `P1`)
- **MVP (`P0`):** `industryops.visits.manage` logs `faculty_industry_visits` (`company_id`, `department_id`, `lead_faculty_membership_id`, `visit_date`, `purpose`, `participant_count`, `summary`, `status`: `PLANNED` → `COMPLETED` | `CANCELLED`). Supporting reports attach via `company_id` in `industry_documents` in MVP.
- **Enhanced Roster, Approval & Direct Docs (`P1` — `PSC-07`):** Adding `visit_participants`, visit approval fields, and `industry_documents.visit_id` FK.

### 5.5 Industry-Sponsored Projects (`P0` / `P1` — `M6-PO-05` Option A `APPROVED` `2026-12-14`)
- **Cross-Module Creation & Linking (`P0`, `ADR-010`, `M6-PO-05`):**
  1. Officer (`industryops.sponsored_projects.manage`) creates `sponsored_projects` linked to `company_id`, optional `mou_id`, `title`, `sponsorship_amount_paise` (`BIGINT > 0` strictly positive tax-exclusive monetary commitment in integer paise per `GOV-006` and `DATA_DICTIONARY.md §6.10`; zero and negative values are invalid `400 VALIDATION_ERROR`, zero is never interpreted as in-kind, and in-kind-only sponsorships remain deferred until a separate non-cash contribution model is designed and approved), `start_date`, `end_date` (`end_date IS NULL OR start_date IS NULL OR end_date >= start_date`), supplying **exclusively one** (`XOR`) of:
     - **Link Existing Authorized Tenant Research Project:** Link a scoped, non-terminal `research_project_id` (`uq_sponsored_research_project` partial unique index prevents two sponsorships claiming the same project; exact non-terminal statuses `DRAFT`..`ON_HOLD` vs `ACTIVE_RESEARCH_PROJECT_STATUSES` finalized pre-`M6.6`), OR
     - **Create New Unapproved Linked Research Project (`researchops.services.create_project_for_sponsorship(...)`):** Inside the same `@transaction.atomic()` block (preserving ResearchOps lock ordering `ResearchProject -> Quota -> SponsoredProject`), IndustryOps invokes the public ResearchOps contract supplying `department_id`, `project_code`, `title` (required — defaults or explicit), `project_type` (`FACULTY_RESEARCH` requiring `principal_investigator_id`, or `INNOVATION` requiring `innovation` TRL/stage payload; `STUDENT_PROJECT` clarified pre-`M6.6`), optional `campus_id`/`description`/`start_date`/`expected_end_date`, and initial status restricted strictly to **`DRAFT` or `PROPOSED`** (**note:** `INNOVATION` projects MUST use `DRAFT` while `GOV-004` fails closed, because `PROPOSED` consumes quota and triggers `GovernanceBlockerError`). ResearchOps enforces validation, case-insensitive uniqueness, `GOV-004` quota checks, retains approval (`researchops.projects.approve`) and grant funding allocation (`researchops.funding.manage`) authority, returns `ResearchProjectSummary`, and performs zero automatic activation (`IN_PROGRESS`) or permission bypass. *(Pre-`M6.6` contract resolution required: confirm whether inline creation requires caller to hold `researchops.projects.create` — lacking on seeded `industry_relations_officer` in `catalog.py` — or uses a strictly bounded internal delegation adapter gated on `industryops.sponsored_projects.manage` + `ScopeResolver`.)* If `create_project_for_sponsorship(...)` fails (`403 QUOTA_EXCEEDED`, `409 DUPLICATE_RESOURCE`, `GOVERNANCE_POLICY_PENDING`, `400`/`403`), the entire sponsorship creation transaction rolls back atomically.
  2. Sponsorship agreement/SOW PDFs attach via `industry_documents.sponsored_project_id` (requiring `industryops.sponsored_projects.manage` in `DocumentModule.INDUSTRYOPS` + `authorize_industryops_document_access` per `D-04`; `terms_summary` column in `PSC-08`, **Proposed `P1`**).
  3. **Milestone, Grant & Lab Execution:** Executed exclusively inside `ResearchOps` (`research_projects`, `research_project_members`, `project_guides`, `research_milestones`, `research_funding`) and `LabOps` (`bookings.research_project_id`, `stock_transactions.research_project_id`) with zero reverse ResearchOps->IndustryOps imports or direct ORM cross-writes.
  4. **Lifecycle (`sponsored_projects.status`):** `PROPOSED → ACTIVE → COMPLETED | CANCELLED`. Cancelling a `sponsored_projects` record (`CANCELLED`) **must NOT automatically delete or cancel its linked `ResearchProject`**. Creation emits `industryops.sponsored_project.created` to `outbox_events`.

### 5.6 Expert Sessions (`P0` / `P1`)
- **MVP (`P0`):** Coordinator or Industry Officer (`industryops.visits.manage` or `industryops.companies.manage`) logs `expert_sessions` (`company_id`, `department_id`, `speaker_name`, `speaker_designation`, `topic`, `session_date`, `attendee_count`, `status`: `SCHEDULED` → `COMPLETED` | `CANCELLED`, `coordinator_membership_id`).
- **Feedback & Report File (`P1` — `PSC-08`):** Structured feedback and direct session report attachment FK.

### 5.7 Collaboration Outcomes (`P0`)
- Captures institutional impact in `collaboration_outcomes`:
  - Required `company_id`, `outcome_type` (`PROTOTYPE_DELIVERED`, `JOINT_PATENT`, `JOINT_PUBLICATION`, `CONSULTANCY`, `LAB_SETUP`, `PLACEMENT_CONVERSION`, `OTHER`), `title`, `description`, `achieved_date`.
  - Optional tenant-scoped cross-module FKs: `sponsored_project_id`, `mou_id`, `research_project_id`, `publication_id`, `patent_id` (`ADR-010`).
  - Also aggregates `student_internships.converted_to_full_time = true` for placement conversion reporting.
  - Emits `industryops.outcome.recorded` into `outbox_events` to refresh analytics KPIs.

### 5.8 IndustryOps Dashboard Metrics (`P0`)

Filtered by `tenant_id`, caller `ScopeResolver`, and optional `?campus_id=&department_id=&date_from=&date_to=&industry_sector=`. *(Phase-6 `M6.7` / `M6-PO-03` Option A Contract: Delivered in **Phase 6** (`AC-IND-06`) via `GET /api/v1/industryops/dashboard/` and `/industryops` over live bounded PostgreSQL aggregations `<= 15` SQL queries with zero student or corporate contact PII and explicit loading/empty/populated/recoverable-error UI states, while Unified dashboard, cross-module metrics, `/analytics/trends/`, Recharts visualizations, Redis caching, and exports remain in **Phase 8**. Gated strictly on **composite RBAC** requiring `analytics.dashboard.view` **AND** at least one of the `7` seeded canonical `industryops.*` permissions — preserving all 12 authorized institutional/officer/admin/HOD/faculty/coordinator/auditor/read-only roles and custom single-perm IndustryOps roles, blocking LabOps-only roles `lab_manager`/`lab_technician`/`inventory_manager` `403`, and preserving `GOV-015` disabled without adding new permissions. `ScopeResolver` uses explicit indirect FK/subquery traversal: `visits`/`sessions` via `department__campus_id`; `student_internships`/`applications` via `student_profile.(campus_id, department_id)`; `sponsored_projects` via linked `research_project`; and pre-`M6.7` locked rules for nullable-location `mou_agreements`/`internship_opportunities`/`collaboration_outcomes` & no-location `companies` under `CAMPUS`/`DEPARTMENT`/`OWNED_ONLY`, plus exact global filter semantics for `date_from`/`date_to`/`industry_sector`. This table lists `11` presentation cards reconciling cleanly to the `9` canonical metrics in [ANALYTICS_REPORTING_SPECIFICATION.md §4.4](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md#L103-L117) (`Total Companies` + `Active Industry Partners` map to metric #1; `Active MoUs` + `Upcoming MoU Expirations` map to metric #2; safe `0.00%` zero-denominator Selection %, integer-paise sums).)*

| Dashboard Metric | Exact Calculation Definition | Source Table(s) |
|---|---|---|
| **Total Companies** | `COUNT(*)` where `status IN ('PROSPECT', 'ACTIVE', 'INACTIVE')` | `companies` |
| **Active Industry Partners** | `COUNT(*)` where `status = 'ACTIVE'` | `companies` |
| **Active MoUs** | `COUNT(*)` where `status IN ('ACTIVE', 'EXPIRING_SOON')` | `mou_agreements` |
| **Upcoming MoU Expirations (Next 60d)** | `COUNT(*)` where `status IN ('ACTIVE', 'EXPIRING_SOON') AND end_date BETWEEN tenant_local_today AND (tenant_local_today + INTERVAL '60 days')` *(evaluated in `tenants.timezone`; operational `/mous/expiring/` endpoint uses `end_date <= tenant_local_today + days` to include overdue un-transitioned rows)* | `mou_agreements` |
| **Open Internship Opportunities** | `COUNT(*)` where `status = 'OPEN'` + `SUM(openings_count)` | `internship_opportunities` |
| **Internship Applications** | `COUNT(*)` grouped by `status` (`APPLIED`, `SHORTLISTED`, `SELECTED`, `REJECTED`, `WITHDRAWN`) + Selection % (`0.00` when denominator `= 0`) | `internship_applications` |
| **Active Internships** | `COUNT(*)` where `status = 'IN_PROGRESS'` (plus `COMPLETED` & `converted_to_full_time` count) | `student_internships` |
| **Industry Visits** | `COUNT(*)` grouped by `status` (`PLANNED`, `COMPLETED`) within period | `faculty_industry_visits` |
| **Sponsored Projects** | `COUNT(*)` where `status IN ('PROPOSED', 'ACTIVE', 'COMPLETED')` + `SUM(sponsorship_amount_paise)` | `sponsored_projects` |
| **Expert Sessions** | `COUNT(*)` grouped by `status` (`SCHEDULED`, `COMPLETED`) + `SUM(attendee_count)` | `expert_sessions` |
| **Collaboration Outcomes** | `COUNT(*)` grouped by `outcome_type` within period | `collaboration_outcomes` |

---

## 4. Proposed Schema Changes Identified During IndustryOps Audit

| ID | Feature | Priority | Proposed Schema Change |
|---|---|---|---|
| `PSC-06` | Structured internship eligibility, skills & feedback | `P1` | Add `eligibility_criteria` (`TEXT`), `required_skills` (`JSONB`) to `internship_opportunities`, and `feedback_summary` (`TEXT`) to `student_internships`. |
| `PSC-07` | Student roster, approval & docs on industry visits | `P1` | Add `visit_participants` table (`visit_id`, `student_profile_id`, `attended`), `approved_by_membership_id` on `faculty_industry_visits`, and nullable `visit_id` FK on `industry_documents`. |
| `PSC-08` | Sponsorship conditions & expert session reports/feedback | `P1` | Add `terms_summary` to `sponsored_projects` and `feedback_summary` + `report_file_id` to `expert_sessions`. |
