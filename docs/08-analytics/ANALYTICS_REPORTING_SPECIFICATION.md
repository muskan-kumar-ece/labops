# LabOps — Analytics & Reporting Specification

**Document Status:** Active (Wave 5 — Analytics & Reporting Architecture)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 15`)  
**Module KPI Baselines:** [LABOPS_SPECIFICATION.md](../04-modules/LABOPS_SPECIFICATION.md) | [RESEARCHOPS_SPECIFICATION.md](../04-modules/RESEARCHOPS_SPECIFICATION.md) | [INDUSTRYOPS_SPECIFICATION.md](../04-modules/INDUSTRYOPS_SPECIFICATION.md)  
**API & Data Contracts:** [API_SPECIFICATION.md](../05-api/API_SPECIFICATION.md) | [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) | [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md)

---

## 1. Analytics Principles

1. **Tenant Isolation:** Every analytical query executes inside `tenant_context(request.tenant_id)` via `labops_app` with PostgreSQL `FORCE ROW LEVEL SECURITY` active (`MULTI_TENANCY_SPECIFICATION.md`). Zero cross-tenant comparisons or benchmarks exist in MVP (`ADR-007`).
2. **Permission-Aware Scoping:** Beyond `analytics.dashboard.view` and `analytics.reports.export`, `ScopeResolver` intersects every aggregation with the caller's `scope_level` (`TENANT`, `CAMPUS`, `DEPARTMENT`, or `OWNED_ONLY`).
3. **Single Source of Metric Truth:** Every KPI shown on the Unified Dashboard (`GET /api/v1/analytics/dashboard/`) and module dashboards (`GET /api/v1/{module}/dashboard/`) shares the exact definitions below—no divergent formulas across screens.
4. **Operational Accuracy Without Premature Warehousing:** MVP executes live indexed PostgreSQL aggregations paired with short-TTL tenant-prefixed Redis caching rather than deploying a separate analytics warehouse.

---

## 2. Unified Institutional Dashboard (`GET /api/v1/analytics/dashboard/`)

Displays executive cross-module visibility inside one workspace (`P0`):

| Dashboard Card / Widget | Authoritative Source / Module | Permission & Scope |
|---|---|---|
| **Institutional Overview** | Active `campuses`, active `departments`, active licensed staff `memberships`, `student_profiles` count | `analytics.dashboard.view` (scoped) |
| **Subscription & Quota Status** | `subscriptions` (`status`, `expires_at`, grace days) + live usage vs. `subscription_entitlements` | Visible to `billing.subscription.view` (`Owner` / `Inst Admin` / `Auditor`) |
| **LabOps Summary** | Total/active/maintenance assets, open tickets, overdue calibrations, low-stock consumables, utilization % | `analytics.dashboard.view` + scoped labs/assets |
| **ResearchOps Summary** | Active/completed projects by `project_type`, overdue milestones, verified publications & patents, funding utilization | `analytics.dashboard.view` *(plus `researchops.projects.view` on module dashboard per Gate #3)* |
| **IndustryOps Summary** | Active partners, active/expiring MoUs (60d), active internships & PPO conversions, sponsored projects, outcomes | `analytics.dashboard.view` + scoped companies/dept links |
| **Cross-Module Outcomes** | Industry-sponsored research projects, research projects utilizing labs, lab hours consumed by research, outcomes linked to research/IP | `analytics.dashboard.view` |
| **Recent Activities & Alerts** | Top 10 recent `audit_logs` summaries + unread critical alerts (`notifications`) | `organization.audit.view` (audit feed) / caller inbox |
| **Trends (Time-Series Charts)** | Monthly bookings, maintenance spend, project completions, and MoU/internship trends rendered via `Recharts` | `analytics.dashboard.view` |

---

## 3. Module Analytics & API Endpoints

- **Unified Analytics:** `GET /api/v1/analytics/dashboard/` and `GET /api/v1/analytics/trends/` (supports `?campus_id=&department_id=&date_from=&date_to=`).
- **Module Dashboards:**
  - `GET /api/v1/labops/dashboard/` (**Phased Delivery per `GOV-037` `APPROVED` `2026-12-01`:** **Phase 4** delivers the `11` basic scoped operational summary cards defined in `LABOPS_SPECIFICATION.md §3.8` for `AC-LAB-10` without historical trends, Recharts visualizations, or Redis caching; **Phase 8** delivers the full `12` LabOps analytics KPIs in `§4.2` — adding `Avg Maintenance Resolution Time (Hrs)` and `Booking Cancellation Rate (%)` within the `38`-metric platform dictionary (`6 + 12 + 11 + 9`) — plus trends, Recharts visualizations, and Redis analytics caching)
  - `GET /api/v1/researchops/dashboard/` (**`PO-M57-01`, `PO-M57-02` & Gate #3 Aligned:** Phase 5 M5.7 enforces composite RBAC requiring **both `analytics.dashboard.view` AND `researchops.projects.view`** so general analytics access alone never exposes ResearchOps data while preserving `GOV-015` disabled, and delivers live PostgreSQL scoped aggregations returning all `11` canonical `§4.3` ResearchOps metrics cleanly supporting the `13` UI presentation cards in `RESEARCHOPS_SPECIFICATION.md §4.9` without formula drift or `industryops.collaboration_outcomes` access; Redis analytics cache + trend charts remain deferred to Phase 8 per roadmap)
  - `GET /api/v1/industryops/dashboard/` (returns canonical §4.4 IndustryOps metrics plus split module card counts in `INDUSTRYOPS_SPECIFICATION.md §5.8`)

---

## 4. Complete Metric Dictionary (38 Authoritative Metrics)

> **Terminology Distinction (`Dashboard Cards` vs. `Module Metric Summaries` vs. `Metric Definitions`):**
> - **Dashboard Cards (`UI_UX_SPECIFICATION.md §4`, §2 above):** Visual UI stat cards and operational queue counters displayed in screens (e.g., `11` LabOps cards, `13` ResearchOps cards, `11` IndustryOps cards, and `8` Unified dashboard widgets). Cards may split sub-dimensions (`Student` vs `Faculty` projects) or surface operational queues (`Pending Booking Approvals`) without changing underlying metric definitions.
> - **Module-Level Metric Summaries (`LABOPS §3.8`, `RESEARCHOPS §4.9`, `INDUSTRYOPS §5.8`):** Module-context calculation lists backing each module screen's cards.
> - **Analytics Metric Definitions (This Section — `38` Canonical Metrics):** The **authoritative single source of mathematical formula truth** (`6` Unified + `12` LabOps + `11` ResearchOps + `9` IndustryOps = `38` metrics) governing API computations, reporting exports, and automated KPI verification tests (Phase 4 `AC-LAB-10` covers the `11` basic LabOps operational summary cards in `LABOPS_SPECIFICATION.md §3.8`; Phase 8 reconciles all `12` `§4.2` LabOps KPIs, `AC-RES-07` `11` ResearchOps KPIs, `AC-IND-06` `9` IndustryOps KPIs, and the `6` `§4.1` Unified metrics — noting `ACCEPTANCE_CRITERIA.md` currently lacks a standalone criterion ID for `§4.1` beyond `AC-XMOD-A`/`E`).

*Note on Types: `Count` = integer cardinality; `Sum` = total currency (paise → formatted `₹`) or quantity; `Ratio / %` = numerator/denominator percentage; `Average` = mean duration.*

### 4.1 Unified & Institutional Metrics (6 Metrics)

| Metric Name | Business Meaning | Calculation Formula (Num / Denom) | Source Tables | Filters & Time Window | Agg | Owning Module | Permission | Known Limitations |
|---|---|---|---|---|---|---|---|---|
| **Active Departments** | Count of active departments in scope | `COUNT(id)` where `status = 'ACTIVE'` | `departments` | `campus_id`; Point-in-time | Count | `organizations` | `analytics.dashboard.view` | Dept must belong to 1 campus |
| **Licensed Staff Users** | Active operator seats counted toward plan | `COUNT(id)` where `status = 'ACTIVE' AND counts_toward_seat_limit = true` | `memberships` | Tenant/campus; Point-in-time | Count | `organizations` | `analytics.dashboard.view` | Excludes `student_profiles` |
| **Student Participant Records** | Enrolled institution-managed students | `COUNT(id)` where `status = 'ACTIVE'` | `student_profiles` | `campus_id`, `department_id`; Point-in-time | Count | `researchops` | `analytics.dashboard.view` | Not login users in MVP |
| **Industry-Sponsored Research Projects** | Active/completed sponsored R&D projects | `COUNT(sp.id)` where `sp.research_project_id IS NOT NULL AND sp.status IN ('ACTIVE','COMPLETED')` | `sponsored_projects`, `research_projects` | `department_id`, `date_from/to` | Count | Cross-Module (`industryops`) | `analytics.dashboard.view` | Requires explicit FK link |
| **Research Projects Using Labs** | Research projects with >=1 approved/completed booking | `COUNT(DISTINCT b.research_project_id)` where `b.research_project_id IS NOT NULL AND b.status IN ('APPROVED','CHECKED_IN','COMPLETED')` | `bookings`, `research_projects` | `campus_id`, `department_id`, date window | Count | Cross-Module (`labops`) | `analytics.dashboard.view` | Counts booked usage only |
| **Research Lab Utilization Hours** | Total reserved lab/asset hours linked to research | `SUM(EXTRACT(EPOCH FROM (LEAST(b.ends_at, pe) - GREATEST(b.starts_at, ps))) / 3600.0)` where `b.research_project_id IS NOT NULL AND b.status IN ('APPROVED','CHECKED_IN','COMPLETED')` | `bookings` | Date window `[ps, pe]`, `campus_id`, `department_id` | Sum | Cross-Module (`labops`) | `analytics.dashboard.view` | Planned reservation hours, not physical sensor telemetry |

### 4.2 LabOps Metrics (12 Authoritative Metrics — Full Phase-8 Analytics Reconciliation; Basic Summary in Phase 4 per `GOV-037`)

> **Phase-4 vs. Phase-8 Split (`GOV-037`):** Phase 4 delivers `GET /api/v1/labops/dashboard/` covering the `11` basic operational summary cards in `LABOPS_SPECIFICATION.md §3.8` (`AC-LAB-10`). Full analytical reconciliation across all **`12` LabOps KPIs** below — within the **`38`-metric platform analytics dictionary** (`6` Unified + `12` LabOps + `11` ResearchOps + `9` IndustryOps, adding `Avg Maintenance Resolution Time (Hrs)` and `Booking Cancellation Rate (%)` while omitting `§3.8`'s operational queue counter `Pending Booking Approvals`) — plus time-series trends, Recharts charts, and Redis caching + outbox invalidation lands in **Phase 8**.

| Metric Name | Business Meaning | Formula (Numerator / Denominator) | Source Tables | Filters / Window | Agg | Permission | Known Limitations |
|---|---|---|---|---|---|---|---|
| **Total Assets** | Non-retired equipment count | `COUNT(*)` where `operational_status IN ('ACTIVE','UNDER_MAINTENANCE','INACTIVE')` | `assets` | `campus_id`, `department_id`, `laboratory_id` | Count | `analytics.dashboard.view` | Excludes `DECOMMISSIONED`/`DISPOSED` unless toggled |
| **Active Assets** | Operational equipment available | `COUNT(*)` where `operational_status = 'ACTIVE'` | `assets` | Scope; Point-in-time | Count | `analytics.dashboard.view` | — |
| **Assets Under Maintenance** | Equipment currently out for repair | `COUNT(*)` where `operational_status = 'UNDER_MAINTENANCE'` | `assets` | Scope; Point-in-time | Count | `analytics.dashboard.view` | — |
| **Open Maintenance Requests** | Unresolved maintenance queue | `COUNT(*)` where `status IN ('OPEN','IN_REVIEW','ASSIGNED','IN_PROGRESS','WAITING_PARTS')` | `maintenance_tickets` | Scope, `priority`; Point-in-time | Count | `analytics.dashboard.view` | — |
| **Avg Maintenance Resolution Time (Hrs)** | Mean hours from report to resolution | `AVG(EXTRACT(EPOCH FROM (resolved_at - reported_at)) / 3600.0)` where `status IN ('RESOLVED','CLOSED') AND resolved_at IS NOT NULL` | `maintenance_tickets` | `resolved_at` in date window | Average | `analytics.dashboard.view` | Sensitive to tickets left unclosed |
| **Overdue Calibration Count** | Non-retired assets past calibration due date | `COUNT(*)` where `cr.is_latest = true AND cr.next_due_date < CURRENT_DATE AND a.operational_status NOT IN ('DECOMMISSIONED','DISPOSED')` | `calibration_records`, `assets` | Scope; Point-in-time | Count | `analytics.dashboard.view` | Requires initial calibration baseline |
| **Upcoming Calibration (30d)** | Calibrations due within next 30 days | `COUNT(*)` where `cr.is_latest = true AND cr.next_due_date BETWEEN CURRENT_DATE AND (CURRENT_DATE + 30)` | `calibration_records`, `assets` | Scope; Rolling 30d | Count | `analytics.dashboard.view` | — |
| **Low-Stock Consumables** | Items at or below minimum threshold | `COUNT(DISTINCT c.id)` where `COALESCE(SUM(ib.current_quantity), 0) <= c.minimum_threshold AND c.is_active = true` | `consumables`, `inventory_balances` | Scoped locations; Point-in-time | Count | `analytics.dashboard.view` | Summed across active scoped stores |
| **Current Active Bookings** | Live reservations in progress now | `COUNT(*)` where `status IN ('APPROVED','CHECKED_IN') AND starts_at <= now() AND ends_at >= now()` | `bookings` | Scope; Point-in-time | Count | `analytics.dashboard.view` | — |
| **Asset / Lab Utilization (%)** | Percentage of bookable hours reserved | `Num:` Sum booked seconds in window (`status IN ('APPROVED','CHECKED_IN','COMPLETED')`) / `Denom:` `bookable_hours_in_window * COUNT(bookable assets or labs) * 3600` (`* 100`) | `bookings`, `assets`, `laboratories` | Date window, `resource_type`, scope | Ratio (%) | `analytics.dashboard.view` | Assumes standard daily lab open hours (configurable default e.g. 8h/day) |
| **Booking Cancellation Rate (%)** | Share of decided bookings cancelled | `Num:` `COUNT(*) WHERE status = 'CANCELLED'` / `Denom:` `COUNT(*) WHERE status IN ('APPROVED','CHECKED_IN','COMPLETED','CANCELLED')` (`* 100`) | `bookings` | `starts_at` in window | Ratio (%) | `analytics.dashboard.view` | `0%` if denominator is 0 |
| **Maintenance & Consumable Spend (₹)** | Period repair spend (plus optional purchase spend) | `SUM(repair_cost_paise)` across `maintenance_records` (separate KPI for `SUM(purchase_records.total_cost_paise)`) | `maintenance_records`, `purchase_records` | `performed_at` / `purchase_date` in window | Sum | `analytics.dashboard.view` | Stored in integer paise |

### 4.3 ResearchOps Metrics (11 Authoritative Metrics — Backing `RESEARCHOPS_SPECIFICATION.md §4.9` 13 Display Cards via `PO-M57-01`)

> **Phase-5 M5.7 Boundary (`PO-M57-01`, `PO-M57-02` & Gate #3):** `GET /api/v1/researchops/dashboard/` enforces **both `analytics.dashboard.view` AND `researchops.projects.view`** (preserving `GOV-015` disabled) and computes all `11` canonical metrics below from live PostgreSQL queries inside `tenant_context` + `ScopeResolver` (`<= 15` queries; optional `?date_from`/`?date_to` defaults to cumulative academic portfolio when omitted). Project-type splits (`Faculty Research`, `Student Projects`, `Innovation Projects`) and pending milestone queue counters split UI card presentation ONLY without changing formulas. **`Prototypes & Project Outcomes` MUST read strictly from ResearchOps `prototype_records` and `research_projects` (`COMPLETED` + non-empty `outcome_summary`) — zero `industryops.collaboration_outcomes` queries (`PO-M57-02`).**

| Metric Name | Business Meaning | Formula (Numerator / Denominator) | Source Tables | Filters / Window | Agg | Permission | Known Limitations |
|---|---|---|---|---|---|---|---|
| **Total Non-Draft Projects** | Active/historical project portfolio | `COUNT(*)` where `status NOT IN ('DRAFT','CANCELLED','REJECTED')` | `research_projects` | `campus_id`, `department_id`, `project_type` *(Point-in-time / full portfolio)* | Count | `analytics.dashboard.view` + `researchops.projects.view` | Filterable by `project_type`; equals sum of non-draft type counts |
| **Active Projects** | Ongoing approved/running projects | `COUNT(*)` where `status IN ('APPROVED','IN_PROGRESS','ON_HOLD')` | `research_projects` | Scope; Point-in-time | Count | `analytics.dashboard.view` + `researchops.projects.view` | — |
| **Project Completion Rate (%)** | Completed vs. concluded/active portfolio | `Num:` `COUNT(*) WHERE status = 'COMPLETED'` / `Denom:` `COUNT(*) WHERE status IN ('IN_PROGRESS','ON_HOLD','COMPLETED')` (`* 100`, 2dp `ROUND_HALF_UP`) | `research_projects` | Optional date window on `COALESCE(actual_end_date, expected_end_date, created_at::date)`, `project_type` | Ratio (%) | `analytics.dashboard.view` + `researchops.projects.view` | `0.00%` if denominator = 0; multi-year grants skew short windows |
| **Faculty / Student / Innovation Counts** | Portfolio split by `project_type` | `COUNT(*)` grouped by `project_type` (`FACULTY_RESEARCH`, `STUDENT_PROJECT`, `INNOVATION`) where `status NOT IN ('DRAFT','CANCELLED','REJECTED')` | `research_projects` | Non-draft scope (`PO-M57-01` backs 3 project-type UI cards) | Count | `analytics.dashboard.view` + `researchops.projects.view` | Always sums cleanly to `Total Non-Draft Projects` |
| **Overdue Milestones & Delayed Projects** | Deliverables past due date | Milestones: `COUNT(*) WHERE status = 'OVERDUE'` on non-draft/non-cancelled/non-rejected projects; Delayed Projects: `COUNT(DISTINCT rp.id)` active (`APPROVED`/`IN_PROGRESS`/`ON_HOLD`) w/ overdue milestone (`status = 'OVERDUE'`) OR `expected_end_date < CURRENT_DATE` | `research_milestones`, `research_projects` | Scope; Point-in-time | Count | `analytics.dashboard.view` + `researchops.projects.view` | Relies on daily Beat sweep *(UI card also surfaces active-project `PENDING`/`IN_PROGRESS` queue)* |
| **Faculty Participation** | Distinct faculty engaged in projects | `COUNT(DISTINCT m.id)` across union of active `research_project_members` (`membership_id IS NOT NULL`, `is_active = true`) UNION active `project_guides` (`guide_membership_id`, `is_active = true`) on `APPROVED`/`IN_PROGRESS`/`ON_HOLD`/`COMPLETED` projects | `research_project_members`, `project_guides` | Optional date window (project active overlap `[date_from, date_to]`), `campus_id`, `department_id`, `project_type` | Count | `analytics.dashboard.view` + `researchops.projects.view` | Distinct union avoids double-counting dual member+guide actors |
| **Student Project Participation** | Distinct students on active/completed projects | `COUNT(DISTINCT student_profile_id)` (`is_active = true`) on `APPROVED`/`IN_PROGRESS`/`ON_HOLD`/`COMPLETED` `research_projects` | `research_project_members` | Scope, `project_type` | Count | `analytics.dashboard.view` + `researchops.projects.view` | Counts unique `student_profile_id`; zero student PII returned |
| **Sanctioned Funding & Spend (₹)** | Total grant allocation vs. expenditure | Allocated: `SUM(allocated_amount_paise)` (`status IN ('SANCTIONED','ACTIVE','EXHAUSTED','CLOSED')`, excluding `PROPOSED`); Disbursed: `SUM(DISBURSEMENT) - SUM(REFUND)`; Spent: `SUM(EXPENDITURE)`; Utilization % = `Spent / Allocated * 100` (`0.00` when allocated = 0) | `research_funding`, `funding_transactions` | `COALESCE(sanctioned_date, created_at::date)` for grants & `transaction_date` for ledger rows in window across scoped non-`PROPOSED` grants; `currency` (`INR` default) | Sum / Ratio (%) | `analytics.dashboard.view` + `researchops.projects.view` | Integer paise arithmetic; `0.00%` if allocated = 0; multi-year grants may skew short windows |
| **Verified Publications** | Verified academic outputs | `COUNT(*)` where `verification_status = 'VERIFIED'` (also surfaces `SUBMITTED` backlog count) | `publications` | Scoped outputs; optional date window (`published_date` / `publication_year`); standalone included unless `project_type` filtered | Count | `analytics.dashboard.view` + `researchops.projects.view` | Institutional recordkeeping only |
| **Verified Patents (Filed / Granted)** | Verified institutional IP filings | `COUNT(*)` where `verification_status = 'VERIFIED'` grouped by prosecution `status` (`FILED`..`GRANTED`) + `SUBMITTED` backlog count | `patents` | Scoped patents; optional date window on `filing_date`; standalone included unless `project_type` filtered | Count | `analytics.dashboard.view` + `researchops.projects.view` | Institutional recordkeeping only |
| **Prototypes & Project Outcomes** | Prototypes by build stage & completed outcomes | `COUNT(*)` on `prototype_records` grouped by `status` (`IN_BUILD`, `TESTED`, `DEMONSTRATED`); `COUNT(*)` `COMPLETED` projects w/ `NULLIF(BTRIM(outcome_summary), '') IS NOT NULL` | `prototype_records`, `research_projects` | Scope, optional date window (`COALESCE(demonstration_date, created_at::date)` / `COALESCE(actual_end_date, expected_end_date, created_at::date)`), `project_type` | Count | `analytics.dashboard.view` + `researchops.projects.view` | **ResearchOps-only per `PO-M57-02`** (no `industryops` joins) |

### 4.4 IndustryOps Metrics (9 Authoritative Metrics — Backing `INDUSTRYOPS_SPECIFICATION.md §5.8` Dashboard Cards)

| Metric Name | Business Meaning | Formula (Numerator / Denominator) | Source Tables | Filters / Window | Agg | Permission | Known Limitations |
|---|---|---|---|---|---|---|---|
| **Active Industry Partners** | Companies with active engagement | `COUNT(*)` where `status = 'ACTIVE'` (plus `Total` incl. `PROSPECT`) | `companies` | `industry_sector` | Count | `analytics.dashboard.view` | — |
| **Active MoUs & Expiring (60d)** | Valid agreements & renewal pipeline | Active: `status IN ('ACTIVE','EXPIRING_SOON')`; Expiring: `end_date BETWEEN CURRENT_DATE AND CURRENT_DATE + 60` | `mou_agreements` | `campus_id`, `department_id` | Count | `analytics.dashboard.view` | — |
| **Open Internship Opportunities** | Officer-logged active openings | `COUNT(*)` where `status = 'OPEN'` (plus total `openings_count`) | `internship_opportunities` | `department_id` | Count | `analytics.dashboard.view` | — |
| **Internship Applications & Selection Rate (%)** | Student nominations vs. selections | Applications: `COUNT(*)` by `status`; Selection % = `COUNT(SELECTED) / COUNT(all except WITHDRAWN) * 100` | `internship_applications` | Date window, `department_id` | Count / Ratio (%) | `analytics.dashboard.view` | — |
| **Active & Completed Internships + PPOs** | Student placements & full-time conversions | Active: `status = 'IN_PROGRESS'`; Completed: `status = 'COMPLETED'`; PPOs: `COUNT(*) WHERE converted_to_full_time = true` | `student_internships` | Date window, `department_id` | Count | `analytics.dashboard.view` | — |
| **Sponsored Projects & Funding (₹)** | Corporate R&D projects & value | `COUNT(*)` where `status IN ('PROPOSED','ACTIVE','COMPLETED')` and `SUM(sponsorship_amount_paise)` | `sponsored_projects` | Date window, `company_id` | Count / Sum | `analytics.dashboard.view` | — |
| **Industry Visits** | Planned & completed faculty visits | `COUNT(*)` grouped by `status` + `SUM(participant_count)` | `faculty_industry_visits` | `visit_date` in window, `department_id` | Count / Sum | `analytics.dashboard.view` | — |
| **Expert Sessions & Attendees** | Industry guest talks & reach | `COUNT(*)` grouped by `status` + `SUM(attendee_count)` | `expert_sessions` | `session_date` in window, `department_id` | Count / Sum | `analytics.dashboard.view` | — |
| **Collaboration Outcomes** | Recorded tangible partnership outputs | `COUNT(*)` grouped by `outcome_type` | `collaboration_outcomes` | `achieved_date` in window | Count | `analytics.dashboard.view` | — |

---

## 5. Standard Reports & Exports (`P0` / Future)

- **Standard Parameterized Reports (`P0`):**
  1. **Institutional Executive Summary (`PDF` / `CSV`)** — Cross-module KPIs across campuses/departments.
  2. **LabOps Asset, Calibration & Maintenance Report (`CSV` / `XLSX` / `PDF`)** — Asset register, repair costs, due calibrations, low-stock items, booking utilization.
  3. **ResearchOps Portfolio & Output Report (`CSV` / `PDF`)** — Faculty/student/innovation projects, funding utilization, verified publications & patents.
  4. **IndustryOps Partnership & Internship Report (`CSV` / `PDF`)** — Active MoUs, sponsored projects, student internships/PPOs, outcomes.
- **Permissions & Audit:** Requires `analytics.reports.export` (or `organization.exports.manage` for full archival exports); every export creates an audited `data_exports` record (`organization.export.requested` + `audit_logs`) and honors `ScopeResolver` (a Dept Head export contains only their departments).
- **Spreadsheet Safety:** CSV exports neutralize Excel formula injection (`=`, `+`, `-`, `@`, `\t`, `\r` prefixed with `'`).
- **Scheduled Recurring Reports (`P2` / Future Scope):** Automated weekly/monthly emailed PDF digests are deferred to post-MVP (`Wave 5` Intelligence).

---

## 6. Analytics Architecture & Performance (`P0`)

- **Aggregation Engine (MVP):** Live parameterized PostgreSQL queries (Django ORM `Count`, `Sum`, `Avg`, `Coalesce`, `Case/When`) executing inside `tenant_context(request.tenant_id)` over tenant-first composite indexes (`(tenant_id, campus_id, department_id, status)`).
- **No Separate Data Warehouse in MVP:** Operational volume per institution (hundreds–thousands of assets/projects) runs cleanly in `< 100ms` on indexed PostgreSQL without ETL/CDC complexity.
- **Caching & Invalidation:**
  - Dashboard JSON cached briefly in Redis (e.g., `60–300s` TTL) under `labops:v1:t:{tenant_id}:analytics:{endpoint}:{scope_hash}:{filter_hash}`.
  - Outbox consumers (`INTEGRATION_ARCHITECTURE.md`) invalidate tenant analytics keys (`SCAN` / key-version counter bump `analytics_version`) upon relevant mutations so users see fresh KPIs within seconds.
- **Large Report Offloading:** Multi-table exports run asynchronously on Celery `imports_exports` workers → written to private S3 (`tenants/{tenant_id}/reports/...`) → delivered via short-lived signed download URLs (`data_exports`).
- **Future Scaling Path:** Read replicas for `analytics` selectors and PostgreSQL materialized summary views if institutional tenant counts grow significantly post-MVP.
