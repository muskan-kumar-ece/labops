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
| **4.2 Student Profiles** | Institution-managed student records (no MVP login, minimized PII) | `P0` | `student_profiles`, `departments` | Existing (`ADR-003`) |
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
- **Edit Rules:** Faculty members (`researchops.profiles.manage` at `OWNED_ONLY` or `department_head` / `research_coordinator`) update their profile; changes write structured diffs to `audit_logs`.

### 4.2 Student Profiles (`P0`)
- **No Student Login in MVP (`ADR-003`):** `student_profiles` are managed strictly by `faculty_member`, `research_coordinator`, `department_head`, `placement_officer`, or admins—never consuming licensed staff seats (`counts_toward_seat_limit` applies only to staff `memberships`).
- **Privacy Minimization (`DATA_PRIVACY.md`):** Stores only `roll_number` (unique per tenant), `full_name`, `campus_id`, `department_id`, `program`, `current_semester`, `graduation_year`, institutional `email`, optional `phone`, and `status` (`ACTIVE`, `GRADUATED`, `WITHDRAWN`, `ALUMNI`). Excludes national IDs, DOB, home address, or sensitive attributes.
- **Project History:** Student profile detail displays every `research_project_members` participation, assigned guide (`project_guides`), and `student_internships` record (`IndustryOps`).
- **Future Portal Compatibility:** Nullable `membership_id` allows attaching an optional future `Student` login account without migrating history.

### 4.3 Research Project Management (`P0`)
- **Unified Project Model (`ADR-008`):** `research_projects` supports three `project_type` values:
  1. `FACULTY_RESEARCH` — Faculty-led funded or departmental research.
  2. `STUDENT_PROJECT` — Capstone, mini-project, B.Tech/M.Tech/Ph.D. student projects.
  3. `INNOVATION` — Product ideation, incubation, and prototype ventures (automatically paired with `1:1` `innovation_projects` extension).
- **Registration & Quota:** Creating a non-draft project checks separate project quotas per `GOV-004` (`APPROVED` `2026-11-27`): faculty research projects (`FACULTY_RESEARCH`) consume `max_research_projects`, student projects (`STUDENT_PROJECT`) consume `max_student_projects`, and innovation projects (`INNOVATION`) may use a separate configurable quota *(exact tier limits and final `INNOVATION` quota treatment remain unresolved/`PENDING` in [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md))*.
- **Fields & Ownership:** `campus_id` + `department_id` (composite FK), unique `(tenant_id, project_code)`, `title`, `description`, `principal_investigator_id` (required for `FACULTY_RESEARCH`; optional or guide-backed for `STUDENT_PROJECT`), `created_by_membership_id`, `start_date`, `expected_end_date`, `actual_end_date`, `outcome_summary`, and `project_documents` (`file_records`).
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
  - `research_coordinator` / `research_director` / `department_head` transitions `verification_status`: `SUBMITTED → VERIFIED | REJECTED` (`POST /verify/`, recording `verified_by_membership_id` & `verified_at` and blocking creator/internal-author self-verification). Once `VERIFIED`, metadata and author edits are locked (`409`). `REJECTED` records may be edited via `PATCH` (without status bypass) and explicitly resubmitted via controlled `REJECTED → SUBMITTED` (`POST /resubmit/`), preserving original rejection and edit history in `audit_logs`.
- **Patents (`P0` / `P1`):**
  - Tracks `title`, `application_number`, `patent_number`, `jurisdiction`, `filing_date`, `grant_date`, `status` (`FILED`..`REJECTED`), `lead_inventor_membership_id`, `created_by_membership_id`, `verified_by_membership_id`, `verified_at`, `updated_at`, optional `research_project_id`, `document_file_id` (verified `.pdf`/`.docx` `RESEARCHOPS` upload), and `verification_status` (`SUBMITTED → VERIFIED | REJECTED` via `/verify/`, blocking creator and lead-inventor self-verification; `REJECTED → SUBMITTED` via `/resubmit/`).
  - Normalized `(jurisdiction, application_number)` is unique per tenant. Once `VERIFIED`, bibliographic/structural fields and `document_file_id` remain locked while audited prosecution updates (`status`, `patent_number`, `grant_date`) remain permitted without removing `VERIFIED` status. Multi-inventor join table `patent_inventors` is flagged as **`PSC-04` (`P1`)**.

### 4.8 Innovation and Prototyping (`P0` / `P1`)
- **`innovation_projects` (`P0`):** Extends `research_projects` (`project_type = 'INNOVATION'`) 1:1 with `problem_statement`, `trl_level` (`1`–`9`), `incubation_stage` (`IDEATION`, `PROTOTYPING`, `INCUBATED`, `COMMERCIALIZED`), `target_sector`, and `updated_at` (preserving `GOV-004` restrictions on non-`DRAFT` `INNOVATION` projects).
- **`prototype_records` (`P0`):** Permitted **only under `INNOVATION` projects (`project_type = 'INNOVATION'`, preserving `GOV-004` restrictions)**; registers iterative builds (`name`, `version_label`, `description`, `demonstration_date`, `status`: `IN_BUILD` | `TESTED` | `DEMONSTRATED`, `photo_file_id` image upload, `updated_at`). Structured test-run logs and prototype-specific multi-documents are flagged as **`PSC-05` (`P1`)** (using `project_documents` on parent `research_project_id` in MVP).
- **Lab Integration (`P0`):** Innovation & research teams book laboratories/assets via `bookings.research_project_id` and consume lab stock via `stock_transactions.research_project_id` (`ADR-010`).

### 4.9 ResearchOps Dashboard Metrics (`P0`)

Scoped by `tenant_id` + `ScopeResolver` (`campus_ids` / `department_ids` / `OWNED_ONLY`). *(Terminology Note: This table enumerates `13` ResearchOps **module-level dashboard card summaries** splitting project-type cards for module UI views; canonical mathematical KPI definitions reside in the `38`-metric dictionary at [ANALYTICS_REPORTING_SPECIFICATION.md §4.3](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md#L78-L92) containing `11` ResearchOps dictionary metrics.)*

| Dashboard Metric | Exact Calculation Definition | Source Table(s) |
|---|---|---|
| **Total Research Projects** | `COUNT(*)` excluding `DRAFT` / `CANCELLED` / `REJECTED` *(or filterable by all statuses)* | `research_projects` |
| **Active Projects** | `COUNT(*)` where `status IN ('APPROVED', 'IN_PROGRESS', 'ON_HOLD')` | `research_projects` |
| **Completed Projects** | `COUNT(*)` where `status = 'COMPLETED'` | `research_projects` |
| **Student Projects** | `COUNT(*)` where `project_type = 'STUDENT_PROJECT'` (within active/completed scope) | `research_projects` |
| **Faculty Research Projects** | `COUNT(*)` where `project_type = 'FACULTY_RESEARCH'` | `research_projects` |
| **Innovation Projects** | `COUNT(*)` where `project_type = 'INNOVATION'` | `research_projects` |
| **Pending Milestones** | `COUNT(*)` where `status IN ('PENDING', 'IN_PROGRESS')` on active projects | `research_milestones` |
| **Delayed / Overdue Projects** | `COUNT(DISTINCT rp.id)` where `rp.status = 'IN_PROGRESS'` AND (`rp.expected_end_date < CURRENT_DATE` OR exists `research_milestones.status = 'OVERDUE'`) | `research_projects`, `research_milestones` |
| **Publications (Verified / Total)** | `COUNT(*)` grouped by `verification_status` (default dashboard KPI highlights `VERIFIED`, shows `SUBMITTED` pending count) | `publications` |
| **Patents (Filed / Granted)** | `COUNT(*)` where `verification_status = 'VERIFIED'` grouped by `status` (`FILED`, `PUBLISHED`, `GRANTED`) | `patents` |
| **Research Funding (Sanctioned / Spent)** | `SUM(allocated_amount_paise)` across active/sanctioned `research_funding`; `SUM(amount_paise)` where `transaction_type = 'EXPENDITURE'` | `research_funding`, `funding_transactions` |
| **Prototype Development** | `COUNT(*)` on `prototype_records` grouped by `status` (`IN_BUILD`, `TESTED`, `DEMONSTRATED`) | `prototype_records` |
| **Project Outcomes** | `COUNT(*)` of completed projects with non-empty `outcome_summary` + linked `collaboration_outcomes` / `publications` / `patents` | `research_projects`, `collaboration_outcomes` |

---

## 4. Proposed Schema Changes Identified During ResearchOps Audit

| ID | Feature | Priority | Proposed Schema Change |
|---|---|---|---|
| `PSC-03` | Milestone review & formal approval sign-off | `P1` | Add `SUBMITTED_FOR_REVIEW` to `research_milestones.status` check constraint plus `reviewed_by_membership_id`, `reviewed_at`, `review_notes`. |
| `PSC-04` | Multiple co-inventors per patent | `P1` | Add `patent_inventors` join table (`tenant_id`, `patent_id`, `membership_id`, `student_profile_id`, `external_name`, `inventor_order`) mirroring `publication_authors`. |
| `PSC-05` | Dedicated prototype test logs & multi-file prototype attachments | `P1` | Add `prototype_test_logs` table and optional nullable `prototype_id` FK on `project_documents`. |
