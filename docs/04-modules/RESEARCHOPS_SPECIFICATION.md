# ResearchOps Module — Functional Specification

**Document Status:** Active (Wave 4 — Core Operational Modules)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 4.1B`, `Sec 6`, `Sec 10.4`)  
**Architecture & DB Contracts:** [SYSTEM_ARCHITECTURE.md](../01-architecture/SYSTEM_ARCHITECTURE.md) | [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) | [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md)  
**Security & Business Rules:** [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md) | [BUSINESS_LOGIC_SPECIFICATION.md](../06-business/BUSINESS_LOGIC_SPECIFICATION.md)

---

## 1. Purpose, Scope & Priority Legend

**Module B — ResearchOps** manages faculty research profiles, student and faculty projects, innovation/prototyping, guide allocation, milestones, research grants/expenditures, publications, and patents inside the unified LabOps platform.

- **`P0` (Launch Essential)** | **`P1` (Post-Launch Wave 1)** | **`P2` (Post-Launch Wave 3 Advanced ResearchOps)** | **`OUT OF SCOPE` (`Master PRD Sec 2.4` — statutory patent filing portal, external bibliographic indexing replacement, general ERP/payroll accounting)**

---

## 2. Functional Capabilities & MVP Scope Matrix

| Area | Feature | Priority | Authoritative Tables (`DATA_DICTIONARY.md`) | Schema Status |
|---|---|---|---|---|
| **4.1 Faculty Profiles** | Profile details, dept, research areas, ORCID/Scopus, linked pubs/projects | `P0` | `faculty_profiles`, `departments`, `memberships` | Existing |
| **4.1 Faculty Profiles** | Profile edit audit trail | `P0` | `audit_logs` | Existing |
| **4.2 Student Profiles** | Institution-managed student records (no MVP login, minimized PII; API rejects `email`/`phone` until `GOV-024`) | `P0` | `student_profiles`, `departments` | Existing (`ADR-003`) |
| **4.2 Student Profiles** | CSV/Excel bulk import for student directory | `P1` | `import_jobs` (`import_type = 'STUDENTS'`) | Existing |
| **4.3–4.4 Projects & Teams** | Unified projects (`FACULTY_RESEARCH`, `STUDENT_PROJECT`, `INNOVATION`), guides, teams, docs, history | `P0` | `research_projects`, `research_project_members`, `project_guides`, `project_documents`, `project_status_history` | Existing (`ADR-008`) |
| **4.5 Milestones** | Create milestones, deadlines, completion tracking, overdue alerts | `P0` | `research_milestones` | Existing |
| **4.5 Milestones** | Formal milestone submission & reviewer approval workflow | `P1` | `research_milestones` extension | **Proposed Schema Change (`PSC-03`)** |
| **4.6 Research Funding** | Grant/budget allocation, sanction refs, disbursement & expenditure ledger, remaining balance | `P0` | `research_funding`, `funding_transactions` | Existing |
| **4.6 Research Funding** | Multi-stage grant proposal/application tracking before sanction | `P2` | Future `grant_applications` (`Master PRD Sec 18 Wave 3`) | Deferred (`P2`) |
| **4.7 Pubs & Patents** | Publication metadata, ordered authors, verification workflow; patent records & documents | `P0` | `publications`, `publication_authors`, `patents`, `file_records` | Existing |
| **4.7 Pubs & Patents** | Multi-inventor relational table on `patents` | `P1` | `patent_inventors` | **Proposed Schema Change (`PSC-04`)** |
| **4.8 Innovation** | `innovation_projects` TRL/incubation extension, `prototype_records` versions & demos | `P0` | `innovation_projects`, `prototype_records` | Existing |
| **4.8 Innovation** | Structured prototype testing logs & prototype-level multi-attachments | `P1` | `prototype_test_logs` / `project_documents.prototype_id` | **Proposed Schema Change (`PSC-05`)** |
| **4.9 Dashboard** | ResearchOps KPIs & project outcomes | `P0` | Aggregations over ResearchOps tables | Existing |

---

## 3. Detailed Functional Specifications

### 4.1 Faculty Profiles (`P0`)
- Linked `1:1` per tenant to an active `memberships` record (`faculty_profiles.membership_id`, unique per tenant).
- Captures `campus_id`, `department_id`, `designation`, `highest_qualification`, `research_areas` (keyword list), `orcid_id`, `scopus_id`, `google_scholar_url`, and `bio`.
- Profile view dynamically aggregates active/completed `research_projects` (as PI, Co-PI, or Guide), verified `publications` (via `publication_authors`), and `patents`.
- **Edit Rules:** Faculty members (`researchops.profiles.manage` — self-only in service layer when lacking oversight `researchops.projects.approve`) or `department_head` / `research_coordinator` / admins (within their `ScopeResolver` ceiling) update profiles; `OWNED_ONLY` profile creates/updates enforce `scope.campus_ids` / `scope.department_ids` (`ScopeResolver`); changes write structured diffs to `audit_logs`.

### 4.2 Student Profiles (`P0`)
- **No Student Login in MVP (`ADR-003`):** `student_profiles` are managed strictly by `faculty_member`, `research_coordinator`, `department_head`, `placement_officer`, or admins—never consuming licensed staff seats (`counts_toward_seat_limit` applies only to staff `memberships`), and `OWNED_ONLY` profile placement validates `scope.campus_ids` / `scope.department_ids`.
- **Privacy Minimization, Selector Exception & API Contact Ban (`DATA_PRIVACY.md` & `PO-M57-03` / Gate #1 / `M6-PO-06` Option A):** Table stores `roll_number` (unique per tenant, case-insensitive) and `full_name` (**explicitly recognized as minimized student personal data**), `campus_id`, `department_id`, `program`, `current_semester`, `graduation_year`, legacy nullable DB `email`/`phone` columns, and `status` (`ACTIVE`, `GRADUATED`, `WITHDRAWN`, `ALUMNI`). Excludes national IDs, DOB, home address, or sensitive attributes. **Strict Contact Collection Ban (`PO-M57-03` + Gate #1 + `M6-PO-06`):** ResearchOps `POST`/`PATCH /api/v1/researchops/student-profiles/` API serializers **strictly reject `email` and `phone` inputs (`400 VALIDATION_ERROR`)** and store zero contact fields while **`GOV-024` remains `PENDING SPECIALIST REVIEW`** (and **under-18 `<18` internship onboarding remains blocked**). All other IndustryOps APIs (`student_profile_id` UUID only), `?search=` (contact fields never searched), project-member/author summaries, dashboards, server logs (`mask_emails=True`), notifications (`industryops.internship.completed` omits `student_name`/`roll_number`), exports, `audit_logs` diffs (`create_student_profile`/`update_student_profile` omit contact fields), and external/company views **MUST NEVER** expose `email`, `phone`, or unauthorized student-identifying data. **No Deletion (`PO-M57-04`):** Detail routes support `GET`/`PATCH` only (no `DELETE`; preserve student records and participation history).
- **Project History & Phase-6 Selector Boundary:** Student profile detail displays every scoped `research_project_members` participation (and assigned project guides). Under **`M6-PO-06` Option A** (`2026-12-14`), `researchops.selectors` exposes a narrowly scoped, read-only student candidate selector solely for authorized IndustryOps internal officer lookups (`GET /api/v1/industryops/students/` gated strictly by `industryops.internships.manage` — excluding `WITHDRAWN` students from new nominations, failing closed for `OWNED_ONLY`, zero external/company access, returning strictly the `9` documented minimal academic fields `{id, roll_number, full_name, campus_id, department_id, program, current_semester, graduation_year, status}` inside `ScopeResolver` without adding fields or altering `researchops.students.manage`), while ResearchOps continues to own `student_profiles` writes and never imports `industryops`.
- **Future Portal Compatibility:** Nullable `membership_id` allows attaching an optional future `Student` login account without migrating history.

### 4.3 Research Project Management (`P0`)
- **Unified Project Model (`ADR-008`):** `research_projects` supports three `project_type` values:
  1. `FACULTY_RESEARCH` — Faculty-led funded or departmental research.
  2. `STUDENT_PROJECT` — Capstone, mini-project, B.Tech/M.Tech/Ph.D. student projects.
  3. `INNOVATION` — Product ideation, incubation, and prototype ventures (automatically paired with `1:1` `innovation_projects` extension).
- **Registration, Sponsorship Contract & Quota:** Creating a non-draft project checks separate project quotas per **`GOV-004` (`2026-11-27` separation + `2026-12-29` `G4-Q1`/`G4-Q2`/`G4-Q3`/`G4-Q6`/`G4-Q7` `APPROVED` — implemented in `P7.2 Stage 1 + Stage 2` on `feat/phase7-p7.2-sponsored-iot-workflow`, pending PG16 CI verification & controlled `G4-Q7` backfill gate; `P7.4` Workflow C full acceptance remains separate)**: faculty research projects (`FACULTY_RESEARCH`) consume `max_research_projects`, student projects (`STUDENT_PROJECT`) consume `max_student_projects`, and innovation projects (`INNOVATION`) consume dedicated **`max_innovation_projects`** (`G4-Q1` — never falling back to faculty or student limits). Across all three types, `NON_QUOTA_CONSUMING_PROJECT_STATUSES = {DRAFT, CANCELLED, REJECTED}` applies uniformly so `COMPLETED` projects continue consuming quota (`G4-Q2`), `DRAFT`-only restrictions on `INNOVATION` are lifted across `DRAFT → PROPOSED → UNDER_REVIEW → APPROVED → IN_PROGRESS → ON_HOLD → COMPLETED` (+ cancel/reject, `G4-Q3`), existing RBAC/approval rules & non-login zero-seat `student_profiles` remain unchanged (`G4-Q6`), and active subscriptions must receive `max_innovation_projects` via provisioning or controlled auditable backfill before enabling fail-closed enforcement (missing entitlements are never treated as unlimited, `G4-Q7`). **Exact commercial tier limits (`G4-Q4`) and add-on pricing (`G4-Q5`) remain `PENDING`**, and **`main` (`623510fc`) retains the pre-`P7.2` `403 GovernanceBlockerError` guard until `P7.2` merges after PG16 CI verification**. Under **Phase-6 `M6-PO-05` Option A (`2026-12-14`) & `M6-PO-10-A1`/`C1-B`/`C2-B`/`B2-C1` (`2026-12-18`) *(Implemented in `M6.6 Stage 2A`, `PR #25`)*,** the bounded internal adapter `apps.researchops.services.create_project_for_sponsorship(...)` (`M6-PO-10-A1`: callable via `industryops.sponsored_projects.manage` without granting general `researchops.projects.create` or `/researchops/*` UI/API access, enforcing caller `ScopeResolver` `(campus_id, department_id)`, `OWNED_ONLY` denial, `initial_status IN ('DRAFT', 'PROPOSED')` only, and `GOV-004` with zero `trusted_internal` bypass; supports all 3 `ADR-008` types — `FACULTY_RESEARCH` [mandatory `principal_investigator_id`, `max_research_projects` when `PROPOSED`], `INNOVATION` [`innovation` TRL payload; **`P7.2 Stage 2` unlocks inline `DRAFT` + `PROPOSED` against `max_innovation_projects` on feature branch (`{DRAFT, PROPOSED}` boundary & PG16/backfill gates preserved)**], and `STUDENT_PROJECT` [optional PI, `max_student_projects` when `PROPOSED`]; requires active `department_id`, unique `project_code`, mandatory `title`, optional `campus_id`/`description`/`start_date`/`expected_end_date`; follows lock order `Idempotency Advisory Lock -> ResearchProject -> Quota [if inline PROPOSED] -> Company/MoU -> SponsoredProject`; returns `ResearchProjectSummary`; rolls back atomically on failure; retains `researchops.projects.approve` and `researchops.funding.manage` authority with zero auto-activation; cancelling sponsorship never deletes/cancels linked `ResearchProject`), while `researchops.selectors.list_sponsorable_research_projects_queryset(...)` (`C2-B` — implemented in `M6.6 Stage 2A`, `PR #25`) supplies paginated existing link candidates within exact `(campus_id, department_id)` scope (`DRAFT`..`ON_HOLD`, plus `COMPLETED` strictly for direct historical `COMPLETED` sponsorship backfill; `CANCELLED`/`REJECTED` excluded).
- **Fields & Ownership:** `campus_id` + `department_id` (composite FK), unique `(tenant_id, project_code)`, `title`, `description`, `principal_investigator_id` (required for `FACULTY_RESEARCH`; optional or guide-backed for `STUDENT_PROJECT`), `created_by_membership_id`, `start_date`, `expected_end_date`, `actual_end_date`, `outcome_summary`, and `project_documents` (`file_records`).
- **Peer Ownership & `COMPLETED` Project Lock Rules (Gate #4):** Peer callers lacking `researchops.projects.approve` and not the project creator/PI cannot reassign `principal_investigator_id` or mutate peer projects (`403`). Once `COMPLETED`, structural fields (`title`, `description`, `principal_investigator_id`, `start_date`, `expected_end_date`) are immutable (`409 INVALID_STATE_TRANSITION`), while **explicitly authorized and audited `outcome_summary` edits** (`researchops.projects.approve` or project creator/PI within `ScopeResolver` ceiling, enforcing `expected_updated_at`) remain permitted.
- **Lifecycle Statuses & Transitions:**
  - `DRAFT → PROPOSED | IN_PROGRESS` *(PI/Admin direct start)*
  - `PROPOSED → UNDER_REVIEW | APPROVED | REJECTED`
  - `UNDER_REVIEW → APPROVED | REJECTED | DRAFT` *(returned for edits)*
  - `APPROVED → IN_PROGRESS`
  - `IN_PROGRESS ↔ ON_HOLD → COMPLETED | CANCELLED`
  - Every status change writes an immutable `project_status_history` entry and emits `researchops.project.*` to `outbox_events`.

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> PROPOSED: Submit for Department Review
    DRAFT --> IN_PROGRESS: Direct Start (Authorized PI/Coordinator)
    PROPOSED --> UNDER_REVIEW: Coordinator / HOD Picks Up
    UNDER_REVIEW --> DRAFT: Returned for Revision
    UNDER_REVIEW --> REJECTED
    UNDER_REVIEW --> APPROVED: Approved + Guide Assigned
    PROPOSED --> APPROVED: Fast-Track Approval
    APPROVED --> IN_PROGRESS: Work Started
    IN_PROGRESS --> ON_HOLD: Paused
    ON_HOLD --> IN_PROGRESS: Resumed
    IN_PROGRESS --> COMPLETED: Deliverables & Outcome Recorded
    IN_PROGRESS --> CANCELLED
```

### 4.4 Team and Guide Management (`P0`)
- **Faculty Guide Allocation (`project_guides`):** `department_head` or `research_coordinator` assigns `PRIMARY_GUIDE` and optional `CO_GUIDE` (`memberships`), recording `assigned_by_membership_id` and `assigned_at`. Reassigning a primary guide marks the prior guide `is_active = false` (preserving history) and assigns the new guide.
- **Team Membership (`research_project_members`):** Mixes staff (`membership_id`) and students (`student_profile_id`) cleanly via PostgreSQL `CHECK (num_nonnulls(membership_id, student_profile_id) = 1)`, assigning `member_role` (`PI`, `CO_PI`, `STUDENT_LEAD`, `TEAM_MEMBER`, `MENTOR`). Removing a member sets `is_active = false` (preserving participation history unless removing a draft typo).

### 4.5 Milestone Management (`P0` / `P1`)
- **MVP (`P0`):** `research_milestones` tracks `title`, `description`, `due_date`, `sort_order`, `completed_at`, and `status` (`PENDING`, `IN_PROGRESS`, `COMPLETED`, `OVERDUE`, `CANCELLED`).
- **Delayed Milestone Alerts (`P0`):** Daily Celery Beat job checks `status IN ('PENDING', 'IN_PROGRESS')`:
  - Sends `researchops.milestone.approaching` (e.g., 7 days prior to `due_date`).
  - Transitions `due_date < CURRENT_DATE` → `OVERDUE` and emits `researchops.milestone.overdue` to PI, Guides, and Department Research Coordinator.
- **Formal Milestone Review/Approval (`P1` — `PSC-03`):** Adding `SUBMITTED_FOR_REVIEW` state, `reviewed_by_membership_id`, `reviewed_at`, and `review_notes` to `research_milestones` is flagged as `PSC-03`.

### 4.6 Research Funding (`P0` vs. Deferred Scope)
- **MVP Scope (`P0` — Institutional Recordkeeping):**
  - Register grants/budgets in `research_funding` (`funding_agency`, `source_type`: `INTERNAL_INSTITUTION` | `GOVERNMENT_GRANT` | `INDUSTRY_SPONSORSHIP` | `OTHER_EXTERNAL`, `sanction_reference`, `sanctioned_date`, `allocated_amount_paise`, `currency`, `status`).
  - Record immutable financial movements in `funding_transactions` (`DISBURSEMENT`, `EXPENDITURE`, `REFUND` in `BIGINT` paise with `budget_head`, `transaction_date`, `voucher_reference`).
  - **Calculated Remaining Budget:**
    - `Disbursed Total = SUM(amount_paise WHERE transaction_type = 'DISBURSEMENT') - SUM(REFUND)`
    - `Spent Total = SUM(amount_paise WHERE transaction_type = 'EXPENDITURE')`
    - `Remaining Allocated Budget = allocated_amount_paise - Spent Total` *(and Cash-in-Hand = `Disbursed Total - Spent Total`)*.
  - Validation warns (or blocks when strict budget enforcement enabled) if `EXPENDITURE` exceeds `allocated_amount_paise`.
- **Deferred / `OUT OF SCOPE`:** Accounting GL posting, TDS/GST vendor payouts, payroll/fellowship disbursement, and university finance ERP synchronization (`Master PRD Sec 2.4`, `Sec 18 Wave 3`).

### 4.7 Publications and Patents (`P0` / `P1`)
- **Institutional Recordkeeping Disclaimer:** Tracks institutional academic outputs for governance and accreditation prep; does **not** replace Scopus/Web of Science/Google Scholar indexing or official Indian Patent Office / WIPO e-filing (`Master PRD Sec 4.1B`).
- **Publications (`P0`):**
  - Faculty/authorized staff submit `publications` (`title`, `publication_type`, `venue_name`, `indexing`, `doi`, `publication_year` `1900..2100`, `published_date`, optional `research_project_id`, `created_by_membership_id`, `verified_by_membership_id`, `verified_at`, `updated_at`) with ordered `publication_authors` (`author_order >= 1`, strictly one of `membership_id` or `student_profile_id` or `external_author_name`, unique internal co-authors, at most one `is_corresponding = true`).
  - Non-empty normalized `doi` values are unique per tenant (case-insensitive). Student co-authors are eligible when `student_profiles.status IN ('ACTIVE', 'GRADUATED', 'ALUMNI')` (`WITHDRAWN` blocked).
  - `research_coordinator` / `research_director` / `department_head` transitions `verification_status`: `SUBMITTED → VERIFIED | REJECTED` (`POST /verify/`, recording `verified_by_membership_id` & `verified_at` and blocking creator/internal-author self-verification). Once `VERIFIED`, metadata and author edits are locked (`409`). `REJECTED` records may be edited via `PATCH` (without status bypass) and explicitly resubmitted via controlled `REJECTED → SUBMITTED` (`POST /resubmit/`), preserving original rejection and edit history in `audit_logs`. *(Under `M6-PO-10-E2-A`, only `VERIFIED` publications may be linked on M6.6 `collaboration_outcomes`.)*
- **Patents (`P0` / `P1`):**
  - Tracks `title`, `application_number`, `patent_number`, `jurisdiction`, `filing_date`, `grant_date`, `status` (`FILED`..`REJECTED`), `lead_inventor_membership_id`, `created_by_membership_id`, `verified_by_membership_id`, `verified_at`, `updated_at`, optional `research_project_id`, `document_file_id` (verified `.pdf`/`.docx` `RESEARCHOPS` upload), and `verification_status` (`SUBMITTED → VERIFIED | REJECTED` via `/verify/`, blocking creator and lead-inventor self-verification; `REJECTED → SUBMITTED` via `/resubmit/`). *(Under `M6-PO-10-E2-A`, only `VERIFIED` patents may be linked on M6.6 `collaboration_outcomes`.)*
  - Normalized `(jurisdiction, application_number)` is unique per tenant. Once `VERIFIED`, bibliographic/structural fields and `document_file_id` remain locked while audited prosecution updates (`status`, `patent_number`, `grant_date`) remain permitted without removing `VERIFIED` status. Multi-inventor join table `patent_inventors` is flagged as **`PSC-04` (`P1`)**.

### 4.8 Innovation and Prototyping (`P0` / `P1`)
- **`innovation_projects` (`P0`):** Extends `research_projects` (`project_type = 'INNOVATION'`) 1:1 with `problem_statement`, `trl_level` (`1`–`9`), `incubation_stage` (`IDEATION`, `PROTOTYPING`, `INCUBATED`, `COMMERCIALIZED`), `target_sector`, and `updated_at` (`GOV-004` `G4-Q3` approves full non-`DRAFT` `INNOVATION` progression under `max_innovation_projects` once `P7.4` implementation lands; merged runtime holds `DRAFT`-only fail-closed until implemented).
- **`prototype_records` (`P0`):** Permitted **only under `INNOVATION` projects (`project_type = 'INNOVATION'`)**; registers iterative builds (`name`, `version_label`, `description`, `demonstration_date`, `status`: `IN_BUILD` | `TESTED` | `DEMONSTRATED`, `photo_file_id` image upload, `updated_at`). Structured test-run logs and prototype-specific multi-documents are flagged as **`PSC-05` (`P1`)** (using `project_documents` on parent `research_project_id` in MVP).
- **Lab Integration (`P0`):** Innovation & research teams book laboratories/assets via `bookings.research_project_id` and consume lab stock via `stock_transactions.research_project_id` (`ADR-010`) once project status reaches `APPROVED` / `IN_PROGRESS` / `ON_HOLD` (unlocked for `INNOVATION` upon `P7.4` implementation of `GOV-004` `G4-Q3`).

### 4.9 ResearchOps Dashboard Metrics (`P0`)

Scoped by `tenant_id` + `ScopeResolver` (`campus_ids` / `department_ids` / `OWNED_ONLY`) and gated on **BOTH `analytics.dashboard.view` AND `researchops.projects.view`** (Gate #3; `GOV-015` remains disabled). *(Governance Compliance `PO-M57-01` & `PO-M57-02`: All `11` canonical KPI definitions reside in [ANALYTICS_REPORTING_SPECIFICATION.md §4.3](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md#L85-L101) (`AC-RES-07`). The `13` module-level dashboard cards below represent a presentation-only split of those `11` metrics — including `Project Completion Rate (%)`, `Faculty Participation`, and `Student Project Participation` surfaced inside portfolio/type card helpers — without inventing new formulas. Under `PO-M57-02`, ResearchOps dashboard counts ONLY ResearchOps-owned completed-project outcomes and verified outputs; `industryops.collaboration_outcomes` MUST NOT be imported or queried.)*

| Dashboard Card (`13` UI Cards) | Canonical Presentation & Formula (`ANALYTICS §4.3` Alignment) | Source Table(s) |
|---|---|---|
| **Total Non-Draft Projects** | `COUNT(*)` excluding `DRAFT`, `CANCELLED`, and `REJECTED` (`NON_QUOTA_CONSUMING_PROJECT_STATUSES`) | `research_projects` |
| **Active Projects** | `COUNT(*)` where `status IN ('APPROVED', 'IN_PROGRESS', 'ON_HOLD')` | `research_projects` |
| **Completed Projects & Completion Rate (%)** | `COUNT(*)` where `status = 'COMPLETED'`; rate = `COMPLETED / COUNT(IN_PROGRESS, ON_HOLD, COMPLETED) * 100` (`0.00%` if 0) | `research_projects` |
| **Faculty Research Projects** | Non-draft `COUNT(*)` where `project_type = 'FACULTY_RESEARCH'` *(with `Faculty Participation` active distinct count)* | `research_projects`, `research_project_members`, `project_guides` |
| **Student Projects** | Non-draft `COUNT(*)` where `project_type = 'STUDENT_PROJECT'` *(with `Student Participation` active distinct count)* | `research_projects`, `research_project_members` |
| **Innovation Projects** | Non-draft `COUNT(*)` where `project_type = 'INNOVATION'` | `research_projects` |
| **Overdue Milestones & Open Queue** | `COUNT(*)` where `status = 'OVERDUE'` on non-draft/non-cancelled/non-rejected projects *(surfacing open `PENDING`/`IN_PROGRESS` count on active projects as queue helper)* | `research_milestones` |
| **Delayed Projects** | `COUNT(DISTINCT rp.id)` across active projects (`APPROVED`, `IN_PROGRESS`, `ON_HOLD`) where `rp.expected_end_date < CURRENT_DATE` OR exists `research_milestones.status = 'OVERDUE'` | `research_projects`, `research_milestones` |
| **Publications (Verified / Pending)** | `COUNT(*)` grouped by `verification_status` (primary KPI = `VERIFIED`, surfaces `SUBMITTED` pending count) | `publications` |
| **Patents (Verified Filed / Granted)** | `COUNT(*)` where `verification_status = 'VERIFIED'` grouped by prosecution `status` (`FILED`..`GRANTED`) + `SUBMITTED` pending count | `patents` |
| **Research Funding (Sanctioned / Spent INR)** | Integer paise `SUM(allocated_amount_paise)` across sanctioned/active/exhausted/closed `research_funding` (`status <> 'PROPOSED'`, filtered by `currency`, `INR` default); `SUM(amount_paise)` where `transaction_type = 'EXPENDITURE'`; `utilization_% = spent / allocated * 100` | `research_funding`, `funding_transactions` |
| **Prototype Development** | `COUNT(*)` on `prototype_records` grouped by `status` (`IN_BUILD`, `TESTED`, `DEMONSTRATED`) | `prototype_records` |
| **Completed Project Outcomes** | `COUNT(*)` of ResearchOps `COMPLETED` projects with non-empty trimmed `outcome_summary` *(ResearchOps-owned only per `PO-M57-02`; `collaboration_outcomes` deferred to Phase 7/8)* | `research_projects` |

---

## 4. Proposed Schema Changes Identified During ResearchOps Audit

| ID | Feature | Priority | Proposed Schema Change |
|---|---|---|---|
| `PSC-03` | Milestone review & formal approval sign-off | `P1` | Add `SUBMITTED_FOR_REVIEW` to `research_milestones.status` check constraint plus `reviewed_by_membership_id`, `reviewed_at`, `review_notes`. |
| `PSC-04` | Multiple co-inventors per patent | `P1` | Add `patent_inventors` join table (`tenant_id`, `patent_id`, `membership_id`, `student_profile_id`, `external_name`, `inventor_order`) mirroring `publication_authors`. |
| `PSC-05` | Dedicated prototype test logs & multi-file prototype attachments | `P1` | Add `prototype_test_logs` table and optional nullable `prototype_id` FK on `project_documents`. |
