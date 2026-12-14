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
- **Company Registration:** Authorized officers (`industryops.companies.manage`) create `companies` within `max_companies` plan quota (`name`, `industry_sector`, `website`, `city`, `address`, `status`: `PROSPECT` | `ACTIVE` | `INACTIVE`, `owner_membership_id`).
- **Contacts (`company_contacts`):** Multiple business points of contact (`full_name`, `designation`, `department`, `email`, `phone`, `is_primary`, `is_active`). At most one contact may be marked primary per company (or UI highlights primary contact).
- **Interaction History (`company_interactions`):** Chronological activity log (`CALL`, `EMAIL`, `MEETING`, `CAMPUS_VISIT`, `FOLLOW_UP`) tied to `company_id`, optional `contact_id`, `subject`, `notes`, `occurred_at`, and `logged_by_membership_id`.
- **Company Documents (`industry_documents`):** Attaches NDAs, profiles, or proposals (`file_records`).

### 5.2 MoU Management (`P0`)
- **Registration (`industryops.mous.manage`):** Creates `mou_agreements` linked to `company_id`, optional `campus_id`/`department_id`, unique `(tenant_id, reference_number)`, `title`, `scope_summary`, `start_date`, `end_date` (`>= start_date`), `renewal_status` (`NOT_STARTED`, `IN_RENEWAL`, `RENEWED`, `DECLINED`), and optional `signed_document_id` (`file_records`).
- **Lifecycle Statuses & History (`mou_status_history`):**
  - `DRAFT → ACTIVE` (requires `signed_document_id` recommended or officer confirmation)
  - `ACTIVE → EXPIRING_SOON` (automated daily Celery Beat transition when `end_date` is within 60 calendar days, inclusive)
  - `EXPIRING_SOON → EXPIRED` (automated when `end_date < CURRENT_DATE`) | `RENEWED` (linked/replaced by successor MoU) | `TERMINATED`
  - `ACTIVE → TERMINATED`
  - Emit deduplicated `industryops.mou.expiring` notifications at 60, 30 and 7 calendar days before `end_date`, plus one `EXPIRED` notification after expiry. The 60-day status transition and each notification threshold are independently idempotent; a daily sweep must not duplicate a threshold alert.
  - Every transition writes an immutable `mou_status_history` row (`changed_by_membership_id = NULL` for Beat automation) and emits the corresponding status alert.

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
- **Applications (`P0`):** Officers nominate/record `student_profiles` into `internship_applications` (`UNIQUE (tenant_id, opportunity_id, student_profile_id)`), advancing `status`: `APPLIED → SHORTLISTED → SELECTED | REJECTED | WITHDRAWN`.
- **Deadline Alerts (`P0`):** Celery Beat emits `industryops.internship.deadline_approaching` before `application_deadline` for `OPEN` opportunities.
- **Active Internship Tracking (`P0`):** Selecting a candidate converts/creates a `student_internships` record (`student_profile_id`, `company_id`, optional `opportunity_id` & `application_id`, optional `faculty_mentor_membership_id`, `role_title`, `start_date`, `end_date`, `status`: `OFFERED` → `IN_PROGRESS` → `COMPLETED` | `DROPPED`, `converted_to_full_time` boolean, and `certificate_file_id`).
- **Structured Eligibility & Feedback (`P1` — `PSC-06`):** Dedicated `eligibility_criteria` / `required_skills` on `internship_opportunities` and `feedback_summary` on `student_internships`.

### 5.4 Industry Visits (`P0` / `P1`)
- **MVP (`P0`):** `industryops.visits.manage` logs `faculty_industry_visits` (`company_id`, `department_id`, `lead_faculty_membership_id`, `visit_date`, `purpose`, `participant_count`, `summary`, `status`: `PLANNED` → `COMPLETED` | `CANCELLED`). Supporting reports attach via `company_id` in `industry_documents` in MVP.
- **Enhanced Roster, Approval & Direct Docs (`P1` — `PSC-07`):** Adding `visit_participants`, visit approval fields, and `industry_documents.visit_id` FK.

### 5.5 Industry-Sponsored Projects (`P0` / `P1`)
- **Cross-Module Creation (`P0`, `ADR-010`):**
  1. Officer (`industryops.sponsored_projects.manage`) creates `sponsored_projects` linked to `company_id`, optional `mou_id`, `title`, `sponsorship_amount_paise`, `start_date`, `end_date`, and chooses either:
     - **Create New Linked Research Project** (invoking `researchops.services.create_project_for_sponsorship(...)` inside the same `@transaction.atomic()` block, assigning department & PI), OR
     - **Link Existing Tenant Research Project** (`research_project_id` composite FK, unique partial index preventing two sponsorships claiming the same project).
  2. Sponsorship agreement/SOW PDFs attach via `industry_documents.sponsored_project_id` (`terms_summary` column in `PSC-08`, **Proposed `P1`**).
  3. **Milestone, Grant & Lab Execution:** Executed inside `ResearchOps` (`research_projects`, `research_project_members`, `project_guides`, `research_milestones`, `research_funding`) and `LabOps` (`bookings.research_project_id`, `stock_transactions.research_project_id`).
  4. **Lifecycle (`sponsored_projects.status`):** `PROPOSED → ACTIVE → COMPLETED | CANCELLED`. Emits `industryops.sponsored_project.created` to `outbox_events`.

### 5.6 Expert Sessions (`P0` / `P1`)
- **MVP (`P0`):** Coordinator or Industry Officer (`industryops.visits.manage` or `industryops.companies.manage` / `industryops.outcomes.manage`) logs `expert_sessions` (`company_id`, `department_id`, `speaker_name`, `speaker_designation`, `topic`, `session_date`, `attendee_count`, `status`: `SCHEDULED` → `COMPLETED` | `CANCELLED`, `coordinator_membership_id`).
- **Feedback & Report File (`P1` — `PSC-08`):** Structured feedback and direct session report attachment FK.

### 5.7 Collaboration Outcomes (`P0`)
- Captures institutional impact in `collaboration_outcomes`:
  - Required `company_id`, `outcome_type` (`PROTOTYPE_DELIVERED`, `JOINT_PATENT`, `JOINT_PUBLICATION`, `CONSULTANCY`, `LAB_SETUP`, `PLACEMENT_CONVERSION`, `OTHER`), `title`, `description`, `achieved_date`.
  - Optional tenant-scoped cross-module FKs: `sponsored_project_id`, `mou_id`, `research_project_id`, `publication_id`, `patent_id` (`ADR-010`).
  - Also aggregates `student_internships.converted_to_full_time = true` for placement conversion reporting.
  - Emits `industryops.outcome.recorded` into `outbox_events` to refresh analytics KPIs.

### 5.8 IndustryOps Dashboard Metrics (`P0`)

Filtered by `tenant_id`, caller `ScopeResolver` (where department-scoped views filter department-linked visits/sessions/internships/projects while tenant-wide officers see complete partner portfolio), and date range. *(Terminology Note: This table lists `11` IndustryOps **module-level dashboard card summaries** splitting `Total Companies` vs `Active Partners` and `Active MoUs` vs `Upcoming Expirations`; canonical mathematical KPI formulas reside in the `38`-metric dictionary at [ANALYTICS_REPORTING_SPECIFICATION.md §4.4](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md#L94-L106) containing `9` IndustryOps dictionary metrics.)*

| Dashboard Metric | Exact Calculation Definition | Source Table(s) |
|---|---|---|
| **Total Companies** | `COUNT(*)` where `status IN ('PROSPECT', 'ACTIVE', 'INACTIVE')` | `companies` |
| **Active Industry Partners** | `COUNT(*)` where `status = 'ACTIVE'` | `companies` |
| **Active MoUs** | `COUNT(*)` where `status IN ('ACTIVE', 'EXPIRING_SOON')` | `mou_agreements` |
| **Upcoming MoU Expirations (Next 60d)** | `COUNT(*)` where `status IN ('ACTIVE', 'EXPIRING_SOON') AND end_date BETWEEN CURRENT_DATE AND (CURRENT_DATE + INTERVAL '60 days')` | `mou_agreements` |
| **Open Internship Opportunities** | `COUNT(*)` where `status = 'OPEN'` | `internship_opportunities` |
| **Internship Applications** | `COUNT(*)` grouped by `status` (`APPLIED`, `SHORTLISTED`, `SELECTED`) | `internship_applications` |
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
