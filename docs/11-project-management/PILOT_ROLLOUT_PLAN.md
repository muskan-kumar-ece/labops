# LabOps — Pilot Rollout Plan (Indian Colleges & Universities)

**Document Status:** Active (Wave 7 — Implementation Readiness & Project Management)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 17 Phase 7`, `Sec 20`, `Sec 21`, `Sec 25`)  
**Companion Contracts:** [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md) | [LABOPS_SPECIFICATION.md](../04-modules/LABOPS_SPECIFICATION.md) | [ANALYTICS_REPORTING_SPECIFICATION.md](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md) | [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md) | [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md)

> **Commercial & Legal Scope Guard:** Pilot terms, subscription pricing, tax/GST invoicing details, and DPDP data-processing agreements remain subject to formal **`REQUIRES PRODUCT OWNER APPROVAL`** and **`REQUIRES LEGAL REVIEW`**. This plan does **not** establish binding commercial contracts or SLA guarantees prior to legal and leadership sign-off. Also, data migration uses **only** the MVP CSV/XLSX Equipment & Asset bulk import specified in `ADR-012`; unbuilt/P1 bulk importers (e.g., student CSV import) are not assumed available at pilot launch.

---

## 1. Pilot Institution Selection Criteria

Aligned with `Master PRD Sec 3.1, 21.2, 21.5`, target **>=2 credible Indian colleges or universities** (`Engineering colleges`, `Polytechnic institutions`, `Science colleges`, or `Private/Deemed/Multi-campus universities`) satisfying all 7 readiness checks:

| Selection Criterion | Minimum Pilot Requirement | Verification Source |
|---|---|---|
| **1. Institution Profile** | Independently governed college (or centrally governed multi-campus university testing Workflow E) across India | Discovery call & legal entity verification |
| **2. Leadership & Budget Owner** | Written pilot commitment (EOI) from Principal / Director / Registrar / Vice Chancellor AND identified annual budget decision-maker (`Master PRD Sec 17, 21.5`) | Signed non-binding Pilot Charter + Legal Notice/DPA (`REQUIRES LEGAL REVIEW`) |
| **3. Department Participation** | Minimum 2 active STEM/Engineering departments nominating dedicated departmental coordinators / HODs | Pilot roster sign-off |
| **4. Laboratory Readiness (LabOps)** | Active physical laboratories with existing asset spreadsheets ready to clean + printable QR sticker capacity + maintenance/calibration workflows | Sample equipment CSV/XLSX preview |
| **5. Research & Industry Participation** | Real ongoing faculty/student/innovation projects (`ResearchOps`) AND active corporate partner / MoU / internship records (`IndustryOps`) so all 3 modules see real usage | Nominated Pilot Coordinator confirmation |
| **6. Data Availability & Privacy Consent** | Cleaned spreadsheet of pilot laboratory assets + institutional authorization acknowledging DPDP Fiduciary responsibilities (`<18` minor onboarding & student contact collection remain strictly blocked until `GOV-024` Legal review closes per `M6-PO-06` Option A) | Data inventory + Legal review |
| **7. Minimum Pilot Readiness Gates** | Staging deployment passed all 6 Go/No-Go gates (`ACCEPTANCE_CRITERIA.md §8`: `AC-*` suite, `labops_app` RLS tests, baseline load, DR restore drill, support readiness, formal sign-off) | Pre-pilot internal sign-off |

### Pilot Success Targets (`Master PRD Sec 20`)
- **`>= 80%`** of agreed pilot equipment assets successfully imported and tagged with LabOps QR identifiers.
- **`>= 70%`** of designated pilot staff users activate their invited accounts cleanly (including MFA for Owners/Admins).
- **At least 1 real workflow completed in each of the 3 modules** (`LabOps`, `ResearchOps`, `IndustryOps`) per pilot institution, plus at least 1 connected cross-module linkage (`Workflow A–E`).
- Institutional leadership confirms operational value and repeatability.
- **Zero** unresolved critical tenant-isolation, data-corruption, or security vulnerabilities.

---

## 2. Pilot Tenant Provisioning & Onboarding Sequence

1. **Tenant Provisioning (`Platform Control Plane`):** MFA-verified `platform_super_admin` executes `POST /api/v1/platform/tenants/` creating the isolated `Tenant`, auto-provisioning `"Main Campus"` (`is_default = true`; additional campuses added only for multi-campus universities), seeding the 15 default roles, attaching the configurable **`PILOT` subscription** (enabling `LabOps`, `ResearchOps`, and `IndustryOps` unconditionally via `includes_all_modules = true`), and issuing the Owner invitation (`72h` token).
2. **Owner First Login & Mandatory MFA:** `Institution Owner` accepts `/accept-invite`, enrolls TOTP authenticator + saves backup codes (`/mfa`), configures institutional profile metadata (`organization/profile`), and accepts legal/DPDP privacy terms (`REQUIRES LEGAL REVIEW`).
3. **Campus & Department Setup:** Single-campus colleges retain `"Main Campus"` cleanly (`ADR-006`); universities define multiple `Campuses` and campus-bound `Departments`.
4. **Laboratory Registry:** `Institution Admin` or `Department Head` creates `laboratory_types`, `laboratories`, and assigns `incharge_membership_id` (`lab_manager`).
5. **Staff Invitations & Role Assignments (`ADR-003`):** Invite core pilot staff (`lab_manager`, `lab_technician`, `inventory_manager`, `department_head`, `faculty_member`, `research_coordinator`, `industry_relations_officer`, `placement_officer`, `auditor`) within configured pilot `max_staff_users` cap. Assign campus/department scopes (`ScopeResolver`) and custom overrides if needed. *(Note: Students do **not** receive login invitations in MVP; `student_profiles` consume zero staff seats.)*
6. **Subscription & Commercial Transition Prep:** Seed unconfirmed pilot quota limits cleanly in `subscription_entitlements`; clarify pilot end date (`expires_at`) and annual conversion workflow (manual invoice + UTR bank transfer) without hardcoding commercial quotes or promising unapproved terms.

---

## 3. Data Migration Plan (Strictly Scoped to MVP Capabilities)

> **Scope Enforcement:** Only **Equipment & Asset Bulk CSV/Excel Import** (`POST /api/v1/labops/assets/imports/`, `ADR-012`) exists in `P0`. Bulk CSV import for `student_profiles` is **`P1` (`RESEARCHOPS_SPECIFICATION §4.2`)**—unless promoted separately, pilot student/faculty/company/project starter sets are entered via structured UI forms / API workflows by nominated pilot coordinators.

| Migration Stage | Exact Procedure & Safety Controls | Verification Checkpoint |
|---|---|---|
| **1. Data Inventory** | Collect existing institution Excel/CSV equipment registers for participating pilot labs; confirm count fits pilot `max_assets`. | Pilot Asset Inventory signed |
| **2. Standardized Template** | Export official LabOps `.csv`/`.xlsx` equipment import template containing canonical column headers (`asset_code`, `name`, `laboratory_code`, `category_code`, `manufacturer`, `model_number`, `serial_number`, `purchase_date`, `purchase_cost_paise` / INR conversion documented cleanly, `condition`, `operational_status`). | Template distributed to Lab Managers |
| **3. Mapping & Cleaning** | Map college room names → LabOps `laboratory_code`s and equipment types → `asset_categories`; clean missing codes, normalize dates (`YYYY-MM-DD`), strip unsafe spreadsheet formulas (`=`, `+`, `-`, `@`). | Zero unmapped lab/category codes |
| **4. Duplicate Detection** | Pre-check uniqueness of `(tenant_id, asset_code)` and physical `serial_number` flags before upload; verify active vs retired (`DECOMMISSIONED`/`DISPOSED`) treatment. | Duplicate conflicts resolved with HOD/Lab In-charge |
| **5. Dry-Run Preview** | `lab_manager` uploads `.xlsx`/`.csv` (max `20 MB` / bounded rows) via `/labops/assets/import/` (`Idempotency-Key`). Async Celery `imports_exports` parser returns `PREVIEW_READY` with valid count + downloadable sanitized error CSV without committing assets. | Valid rows `>= 80%` of agreed pilot inventory |
| **6. Validation & Remediation** | Lab Managers inspect error CSV, fix bad rows in spreadsheet, and re-run dry-run preview cleanly until `0` blocking row errors remain. | Error CSV zeroed / signed off |
| **7. Final Import & QR Tagging** | Manager authorizes `POST /api/v1/labops/assets/imports/{id}/confirm/`; server commits assets atomically, writes `asset_status_history`, and generates 128-bit+ `qr_identifier`s; print/apply physical QR stickers (`GET /assets/{id}/qr/`). | `>= 80%` pilot assets live in `assets` |
| **8. Post-Import Reconciliation** | Compare imported asset count, laboratory distribution, and total `purchase_cost_paise` against institution's source ledger; run sample mobile QR scan verification across 10+ assets. | Signed Migration Reconciliation Log |

---

## 4. Role-Based Training Plan

| Stakeholder Group | Core Training Curriculum (Hands-On in Pilot Sandbox / Staging First) | Target Outcome |
|---|---|---|
| **Institution Owner / Principal / Director** | Mandatory TOTP MFA setup, Unified Institutional Dashboard KPIs, `ScopeResolver` governance, custom roles/`DENY` overrides, `organization/exports`, DPDP notice/billing review. | Confident executive oversight & governance control |
| **Institution / Campus Admin** | Multi-campus/dept setup, staff invitation workflow (`max_staff_users`), membership suspension/revocation, `audit_logs` inspection. | Independent user & org lifecycle administration |
| **Lab Managers & Technicians** | Lab creation, `.xlsx` asset bulk import dry-run/commit, QR label printing + `/q/{qr}` mobile fault reporting, repair worklog & `maintenance_records` closure, calibration certs, `SELECT ... FOR UPDATE` stock receipts/issues & adjustments, `btree_gist` booking approvals. | Operational shift from paper/Excel to live LabOps |
| **Faculty & Research Coordinators** | `faculty_profiles`, creating non-login `student_profiles` (`0` staff seats), creating unified projects (`FACULTY_RESEARCH`, `STUDENT_PROJECT`, `INNOVATION`), assigning guides/teams, tracking milestones, logging funding ledgers, verifying publications/patents, requesting LabOps equipment bookings. | End-to-end research & capstone supervision |
| **Industry / Placement Officers** | Registering `companies` & non-login contacts, logging interactions, uploading MoU PDFs + reading expiry alerts, creating officer-managed internship pipelines & PPO tracking, logging visits/sessions, launching `sponsored_projects` linked to ResearchOps & outcomes. | Unified corporate engagement & sponsorship workflow |

---

## 5. Pilot Execution, UAT, Defect Triage & Support Workflow

- **Controlled Rollout Cadence:**
  1. *Controlled Launch:* Open workspace to trained pilot admins/lab champions first; execute physical QR sticker tagging on imported labs before general faculty onboarding.
  2. *Guided UAT:* Each role executes real-world scenarios matching `ACCEPTANCE_CRITERIA.md` (`AC-PLT-*`, `AC-LAB-*`, `AC-RES-*`, `AC-IND-*`, `AC-XMOD-A`–`E`) using live institutional workflows (e.g., logging 1 real fault ticket, 1 lab booking, 1 student/research project with milestones, 1 partner MoU/internship).
  3. *Feedback Collection & Defect Triage:* Capture friction logs, UX confusion, and feature requests weekly; classify defects cleanly under `SEV-1`–`SEV-4` (`BACKUP_DISASTER_RECOVERY.md §9`):
     - `SEV-1` / `SEV-2` (auth, isolation, corruption, broken critical workflow): Immediate triage & patch release per `RELEASE_MANAGEMENT.md`.
     - Cosmetic / minor usability friction: Batched patch release during pilot stabilization.
     - New feature requests (e.g., `PSC-01`–`PSC-09`, `FOLLOW_LAB_LOCK` feedback, student CSV import): Route cleanly to **`P1` post-pilot backlog** via Change Control—never destabilizing core P0 pilot scope mid-flight.
- **Support & Monitoring:** Pilot users submit issues through in-app **`support_tickets`** (`/platform/support-tickets/` for support triage) or designated pilot contact channel; SRE monitors scrubbed Sentry alerts, Celery outbox queue latency, `/health/ready/`, and non-PII error rates daily.

---

## 6. Success Measurement (Grounded in Canonical Analytics Metrics)

Pilot progress is tracked strictly using metrics already defined in [ANALYTICS_REPORTING_SPECIFICATION.md §4](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md) plus `Master PRD Sec 20` operational indicators:

| Dimension | Canonical Measurement Basis (`ANALYTICS_REPORTING_SPECIFICATION §4` / `PRD Sec 20`) |
|---|---|
| **Adoption & Activation** | `Licensed Staff Users` (`memberships` `ACTIVE`) ÷ invited pilot staff (`>= 70%` target); `Active Departments`; `Student Participant Records` |
| **LabOps Traction** | `Total Assets` vs agreed asset inventory (`>= 80%` imported); `Open Maintenance Requests` + `Avg Maintenance Resolution Time`; `Current Active Bookings`; `Calibration` records logged |
| **ResearchOps Traction** | `Total Non-Draft Projects` (`FACULTY_RESEARCH`, `STUDENT_PROJECT`, `INNOVATION`); `Faculty Participation`; `Student Project Participation`; `Verified Publications` / `Patents` / `Prototypes` |
| **IndustryOps Traction** | `Active Industry Partners`; `Active MoUs`; `Open Internship Opportunities` & `Active & Completed Internships + PPOs`; `Sponsored Projects` |
| **Unified Value (Core Differentiator)** | `Industry-Sponsored Research Projects` (`sponsored_projects` w/ `research_project_id`), `Research Projects Using Labs`, `Research Lab Utilization Hours` |
| **Security & Reliability** | Open `SEV-1`/`SEV-2` isolation/security defects (`0` allowed), outbox `DEAD_LETTER` count (`0`), backup drill status (`Passed`) |

---

## 7. Pilot Exit Decision Gate (`Go` / `Conditional Go` / `No-Go`) & Product Feedback Loop

At pilot conclusion, Product Owner, Engineering Lead, and Institutional Sponsor review evidence jointly:

| Exit Decision | Criteria | Next Action |
|---|---|---|
| **GO (Full Conversion & Broad Launch)** | `>= 80%` pilot assets imported, `>= 70%` staff active, all 3 modules actively used (`>= 1` workflow each), 0 critical isolation/security defects, staging DR/load baselines green, all Legal/CA/Infra gates signed. | Issue formal annual GST invoice (upon PO/CA lock), verify UTR settlement to move `PILOT → ACTIVE`, and transition into commercial institutional onboarding (`Master PRD Sec 25`). |
| **CONDITIONAL GO** | Core 3-module workflows & isolation pass cleanly (`0` critical defects), but minor non-blocking UX/workflow polish or partial asset cleanup remains queued. | Document bounded remediation timeline + assign owners; convert/proceed only for resolved scope with explicit PO sign-off. |
| **NO-GO (Hold Broad Launch)** | Any unresolved cross-tenant isolation/security flaw, data loss/corruption bug, unworkable `FOLLOW_LAB_LOCK` / booking blocker, <80% asset migration feasibility, or failed backup restore drill. | Halt commercial expansion immediately, execute `Change Control`, remediate blockers in staging, and re-run verification before commercial launch. |

### Incorporating Pilot Feedback into the Roadmap
Pilot insights feed structured Change Control (`SPRINT_PLAN.md §5`): verified `P0` friction feeds Wave 1 Stabilization patches; validated `FOLLOW_LAB_LOCK` UX data informs final `ADR-011` sign-off; and recurring customer requests prioritize approved candidates among **`PSC-01`–`PSC-09`** and Waves 2–5 roadmap increments.
