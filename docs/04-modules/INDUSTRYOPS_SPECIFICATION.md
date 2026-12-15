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
| **5.2 MoUs** | MoU registration, validity dates, status history, expiry alerts, renewal tracking, signed PDFs | `P0` | `mou_agreements`, `mou_status_history`, `industry_documents` | Existing |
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

### 5.2 MoU Management (`P0`)
- **Registration (`industryops.mous.manage`):** Creates `mou_agreements` linked to `company_id`, optional `campus_id`/`department_id`, mandatory non-blank `reference_number` (`BTRIM(reference_number) <> ''` DB check `chk_mou_ref_nonblank`; trimmed on input; blank/whitespace-only rejected `400 VALIDATION_ERROR`) enforced unique per tenant via `uq_mou_tenant_ref_lower` on `(tenant_id, LOWER(BTRIM(reference_number)))` (preventing case/whitespace duplicates within a tenant while allowing identical references across separate tenants and preserving historical MoUs), `title`, `scope_summary`, `start_date`, `end_date` (`>= start_date`), `renewal_status` (`NOT_STARTED`, `IN_RENEWAL`, `RENEWED`, `DECLINED`), and optional `signed_document_id` (`file_records`).
- **Lifecycle Statuses & History (`mou_status_history`):**
  - `DRAFT → ACTIVE` (requires `signed_document_id` recommended or officer confirmation)
  - `ACTIVE → EXPIRING_SOON` (automated daily Celery Beat transition when `end_date` is within 60 calendar days, inclusive)
  - `EXPIRING_SOON → EXPIRED` (automated when `end_date < CURRENT_DATE`) | `RENEWED` (linked/replaced by successor MoU) | `TERMINATED`
  - `ACTIVE → TERMINATED`
  - Emit deduplicated `industryops.mou.expiring` notifications at 60, 30 and 7 calendar days before `end_date`, plus one `EXPIRED` notification after expiry. The 60-day status transition and each notification threshold are independently idempotent; a daily sweep must not duplicate a threshold alert.
  - Every transition writes an immutable `mou_status_history` row (`MouStatusHistory(TenantBaseModel)` matching `ProjectStatusHistory`: `changed_at`-only without redundant `created_at`/`updated_at`, `changed_by_membership_id = NULL` for Beat automation, `AppendOnlyTenantManager` + `save`/`delete` guards, Tier-3 `SELECT`/`INSERT` `FORCE RLS`, `REVOKE UPDATE, DELETE, TRUNCATE`, `trg_mou_status_history_immutable` calling `prevent_immutable_mutation()`, and tenant composite FKs `ON DELETE RESTRICT`) and emits the corresponding status alert. *(Schema, composite FKs, `FORCE RLS`, immutable trigger, and `MAX_COMPANIES` counter registration hook are implemented in `M6.1`; service/API/Beat workflows follow in `M6.2`–`M6.8`.)*

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> ACTIVE: Signed & Activated
    ACTIVE --> EXPIRING_SOON: Within Renewal Window (Celery Beat)
    ACTIVE --> TERMINATED: Early Termination
    EXPIRING_SOON --> RENEWED: Renewed / New Agreement
    EXPIRING_SOON --> EXPIRED: Past end_date
    EXPIRING_SOON --> TERMINATED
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
| **Upcoming MoU Expirations (Next 60d)** | `COUNT(*)` where `status IN ('ACTIVE', 'EXPIRING_SOON') AND end_date BETWEEN CURRENT_DATE AND (CURRENT_DATE + INTERVAL '60 days')` | `mou_agreements` |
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
