# LabOps — Illustrative Sprint Plan

**Document Status:** Active (Wave 7 — Implementation Readiness & Project Management)  
**Primary Backlog:** [EPICS_USER_STORIES.md](./EPICS_USER_STORIES.md) | **Roadmap:** [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md)  
**Pilot Target Context:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 17`, `Sec 23`)

> **Important Planning Assumptions Disclaimer:** This sprint plan is purely an **illustrative dependency exercise** using hypothetical staffing and velocity assumptions. It does **not** assume any engineering team has been hired, any budget is approved, or any calendar commitment exists. Every sprint length, story-point estimate, and duration below is an unapproved **`PROPOSED`** planning assumption—not a delivery promise.

---

## 1. Hypothetical Team, Cadence & Velocity Assumptions (`PROPOSED` Assumptions Only)

To illustrate sequencing without sacrificing mandatory RLS, concurrency, security, or pilot testing:

- **Proposed Sprint Length:** **`2 weeks` per sprint** (`10` working days).
- **Hypothetical Small Team Composition (`Master PRD Sec 23` aligned, 4 FTEs assumed for model):**
  1. **Engineer A — Senior Backend / Database Architect:** PostgreSQL 16 DDL, `FORCE RLS`, composite FKs, `btree_gist` locks, stock ledger, billing/outbox, `labops_app` role enforcement.
  2. **Engineer B — Backend / API & Celery Engineer:** DRF ViewSets, serializers, RBAC `ScopeResolver`, `drf-spectacular` OpenAPI, Celery/Beat workers, S3 presign, CSV/XLSX parser, analytics queries.
  3. **Engineer C — Senior Frontend Engineer (`Next.js` / `TypeScript`):** App Router `(auth)`/`(platform)`/`(platform-admin)`, `server-fetch.ts` + CSRF/refresh `client.ts`, Design System primitives, TanStack Query (`APPROVED` `GOV-033`), module UIs, Recharts, PWA shell.
  4. **Engineer D — QA / Security & DevOps/SRE Engineer *(may split fractional duties)*:** Real-PG CI gates, RBAC/RLS test suites, Playwright E2E, `k6`/`Locust` load benchmarks, OWASP verification, staging/prod cloud IaC, backup restore drills.
- **Assumed Team Capacity (Planning Assumption):** ~`40–50` story points / 2-week sprint across all 4 contributors once Sprint 1 setup stabilizes (`1 point ≈ ~0.5 ideal focused engineer-day` incl. unit/integration tests + code review).
- **Important Schedule Realism Check vs. Master PRD `12-Week` (`6`-Sprint) Target:**
  - The Master PRD explicitly notes **`12 weeks` is aggressive** (`Sec 17`) requiring focused MVP scope, limited custom integrations, and zero unapproved churn.
  - Under the hypothetical 4-person team below, **`P0` build spans 6 two-week sprints (`12 weeks`)** with **Sprint 7** buffered specifically for staging load tests, DR drills, legal/commercial lock, and live pilot onboarding (or running Pilot prep in parallel with Sprint 6). Dropping to 1–2 full-stack engineers stretches this proportionally (e.g., 9–11 sprints / 18–22 weeks) **or** requires even narrower workflow deferrals—never skipping RLS, auth, or restore testing (`Master PRD Sec 23`).

---

## 2. Role-to-Discipline Responsibility Split

| Track | Primary Ownership Across Sprints | Mandatory Cross-Track Handoff |
|---|---|---|
| **Database & Multi-Tenancy** | Engineer A | Delivers migrated DDL + `labops_app` PG fixtures + seed data first in every sprint |
| **Backend Services, Celery & APIs** | Engineers A + B | Exports validated `openapi-v1.yaml` before frontend integration hooks finalize |
| **Frontend UI (`Next.js` App Router)** | Engineer C | Uses MSW + generated TypeScript DTOs cleanly; never trusts client-side role checks alone |
| **Testing, Security & SRE** | Engineer D + All | Blocks PR merge on real PG 16 RLS tests; owns CI stages, E2E journeys, load & DR drills |

---

## 3. Dependency-Ordered Sprint Breakdown (`Sprints 1–7`, Illustrative Only)

### Sprint 1 — Engineering Foundation, Core RLS Database & Auth Shell
- **Planning Assumptions:** `2 weeks` · Target ~`42 pts` *(Assumed — Unapproved)*
- **Sprint Goal:** Boot containerized local & CI real PostgreSQL 16 (`labops_app` `NOBYPASSRLS`), deploy core Tier 1–3 tenancy/audit DDL, and stand up Next.js shell + core Auth/MFA endpoints.
- **Stories Assigned:**
  - `PHASE-0` Foundation Setup (`US-SEC-01` CI/header stubs)
  - `US-PLT-01` (Atomic Tenant Onboarding), `US-TNT-01` (Fail-closed `FORCE RLS` & `SET LOCAL`)
  - `US-AUT-01` (Invite-Only Activation), `US-AUT-02` (Cookie JWT, CSRF, Refresh Rotation), `US-AUT-03` (Mandatory Admin TOTP MFA)
- **Dependencies:** `ADR-001`–`ADR-006` (**ACCEPTED**); requires Security alignment on JWT TTLs (`15m`/`7d`) & proposed CI tools.
- **Expected Deliverables:** Passing CI pipeline running real PG 16 as `labops_app`, Tenant onboarding Control Plane API, live login/MFA/invite flows in Next.js `(auth)` + `(platform)/layout.tsx`.
- **Sprint Exit Criteria:** Zero failing RLS isolation or refresh-reuse tests; `MFA_ENROLLMENT_REQUIRED` enforced cleanly; PgBouncer session bleed test passes.
- **Risks & Blockers:** Local vs CI PgBouncer `SET LOCAL` edge cases; missing `import-linter` contract setup early.

---

### Sprint 2 — RBAC, Organization Hierarchy, S3 Documents, Outbox & Billing Guard
- **Planning Assumptions:** `2 weeks` · Target ~`46 pts` *(Assumed — Unapproved; **Actual Repo Execution Status:** Phase 7 `P7.1` [`PR #31`], `P7.3` [`PR #32`], `P7.6` [`PR #33`], `P7.7` [`PR #34`], & `GOV-004` docs [`PR #35`, `main` `623510fc`, CI `52585247755` `4/4` green] are merged on `main`; `P7.2 Stage 1 + Stage 2` are implemented on `feat/phase7-p7.2-sponsored-iot-workflow` pending PG16 CI & `G4-Q7` backfill gate; `P7.4` [Workflow C E2E] stays next; **`P7.5` [Workflow D] stays blocked on `GOV-024`**, commercial tier caps/pricing stay `PENDING` [`G4-Q4`/`G4-Q5`], and Phase 7 remains NOT complete)*
- **Sprint Goal:** Complete Shared Core: server-side tenant switching, 15-role RBAC + overrides, campus/department hierarchy, two-step S3 upload/confirm, transactional outbox + Celery/Redis, and subscription quota/expiry foundation.
- **Stories Assigned:**
  - `US-TNT-02` (`switch-tenant` + cache clear), `US-PLT-02` (Campuses & Depts), `US-PLT-03` (Org Profile & Relationships), `US-PLT-04` (Two-step S3 Presigned Upload), `US-PLT-05` (Audit Logs & Support Tickets)
  - `US-AUT-04` (15 Roles, Custom Roles & `GRANT`/`DENY` overrides), `US-NTF-01` (Outbox Dispatcher & DLQ)
  - `US-BIL-01` (Manual GST Invoices & UTR Verification), `US-BIL-02` (Quota Guard + Grace + Non-destructive Expiry)
- **Dependencies:** Sprint 1 exit criteria met; **`REQUIRES SECURITY APPROVAL`** on the 5 proposed RBAC permissions (`API_SPEC §10`) before role fixtures finalize.
- **Expected Deliverables:** Complete Platform Control Plane billing/invoicing, `SubscriptionGuard` blocking expired operational writes while leaving exports open, working S3 MinIO/cloud upload pipeline, functional outbox email dispatch.
- **Sprint Exit Criteria:** `AC-PLT-01`–`07`, `AC-SUB-01`–`03` pass automated tests; Playwright Journeys `#1`–`#5`, `#18`–`#19` pass.
- **Risks & Blockers:** Ambiguity in proposed RBAC `.view` keys (`API_SPEC §10`); slow S3 presign tests without MinIO in CI.

---

### Sprint 3 — LabOps MVP (Part 1: Labs, Assets, QR, Maintenance, Calibration & Bulk Import)
- **Planning Assumptions:** `2 weeks` · Target ~`48 pts` *(Assumed — Unapproved)*
- **Sprint Goal:** Deliver core LabOps physical resource registry, mobile QR scanning, corrective maintenance lifecycle, calibration alerting, and self-service CSV/XLSX bulk equipment import (`ADR-012`). *(Start parallel `ResearchOps` DB table migration prep cleanly so Phase 4/5 integration stays unblocked.)*
- **Stories Assigned:**
  - `US-LAB-01` (Laboratories & Categories), `US-LAB-02` (Assets & Authenticated Mobile QR), `US-LAB-03` (Assignments, Transfers & History-Protected Retirement/Delete)
  - `US-LAB-04` (Maintenance Requests, Assignments, Expenses & Closure), `US-LAB-05` (Calibration Records & Beat Due Alerts)
  - `US-LAB-08` (Bulk CSV/XLSX Asset Dry-Run & Import)
  - `US-NTF-02` (Partial: Inbox UI, Preferences & Calibration Beat Sweep)
- **Dependencies:** Sprint 2 exit criteria (`FileUploader`, Outbox, Quotas).
- **Expected Deliverables:** Mobile `/q/[qrIdentifier]` workflow, printable PNG/SVG QR labels, end-to-end maintenance & repair ledger, 1,000-row Excel bulk importer.
- **Sprint Exit Criteria:** `AC-LAB-01`–`05`, `AC-LAB-09` pass; asset deletion blocked (`409`) once maintenance/calibration exists; CSV formula neutralization verified; Playwright Journeys `#6`–`#8`, `#10`, `#12` pass.
- **Risks & Blockers:** `openpyxl` worker memory spike on messy institutional spreadsheets; mobile camera permissions testing on HTTPS dev hosts.

---

### Sprint 4 — LabOps Completion (Inventory & `btree_gist` Bookings) + ResearchOps Core
- **Planning Assumptions:** `2 weeks` · Target ~`48 pts` *(Assumed — Unapproved)*
- **Sprint Goal:** Close LabOps MVP (`P0`) with concurrent stock ledger & `btree_gist` bookings, while launching ResearchOps faculty/non-login student profiles and unified 3-type research projects (`ADR-008`).
- **Stories Assigned:**
  - **LabOps Close:** `US-LAB-06` (Consumables, Suppliers, Purchases, Atomic Ledger & Adjustments), `US-LAB-07` (`btree_gist` Lab/Asset Bookings & `FOLLOW_LAB_LOCK` service check)
  - **ResearchOps Start:** `US-RES-01` (Faculty & Zero-Seat Student Profiles), `US-RES-02` (Unified `FACULTY_RESEARCH` / `STUDENT_PROJECT` / `INNOVATION` Lifecycle), `US-RES-03` (Guides, XOR Team Members & Milestones)
- **Dependencies:** Sprint 3 (`PHASE-3` shared core & quotas); `FOLLOW_LAB_LOCK` booking default w/ permitted per-resource `EXCLUSIVE_INDEPENDENT` override (`GOV-009` **`APPROVED` `2026-11-27`**); separated `FACULTY_RESEARCH` (`max_research_projects`), `STUDENT_PROJECT` (`max_student_projects`), and `INNOVATION` (`max_innovation_projects`) quotas with uniform `{DRAFT, CANCELLED, REJECTED}` exclusion (`COMPLETED` retains quota), `DRAFT`-only lift (`G4-Q3`), preserved RBAC (`G4-Q6`), & controlled active-subscription backfill (`G4-Q7`) (`GOV-004` **`APPROVED` `2026-11-27` / `2026-12-29`**, implemented in `P7.2 Stage 1 + Stage 2` on `feat/phase7-p7.2-sponsored-iot-workflow` pending PG16 CI & `G4-Q7` backfill gate; `P7.4` Workflow C E2E remains next; commercial numeric caps `G4-Q4` & add-on pricing `G4-Q5` remain **`PENDING`**).
- **Expected Deliverables:** Contention-safe bookings & inventory ledger, unified project workspace + guide allocation + milestone scheduler.
- **Sprint Exit Criteria:** `AC-LAB-06`–`08`, `AC-RES-01`–`04` pass; 10-thread stock & parallel booking concurrency suites green; Playwright Journeys `#9`, `#11`, `#13`, `#14` pass.
- **Risks & Blockers:** Deadlock risk in `FOLLOW_LAB_LOCK` room-vs-contained-asset lock ordering (`GOV-009` `APPROVED`, mitigated via deterministic parent-first lock ordering); unresolved commercial tier numeric quota limits (`GOV-003` / `G4-Q4`) & add-on pricing (`G4-Q5`), while `P7.2 Stage 1 + Stage 2` (`max_innovation_projects` backfill/unlock) await live PG16 CI & `G4-Q7` backfill gate before merge (`P7.4` Workflow C E2E remains next).

---

### Sprint 5 — ResearchOps Completion + IndustryOps MVP
- **Planning Assumptions:** `2 weeks` · Target ~`48 pts` *(Assumed — Unapproved; **Actual Repo Execution Status:** ResearchOps `PHASE-5` + IndustryOps `M6.0`–`M6.7` [`PR #18`–`#29`, `US-IND-01`–`05` & `M6.7` dashboard `AC-IND-06`] are **merged on `main`** at `f3c8b5fa`, CI Run `50656859895` `4/4` green, and formally audited in [M6_8_PHASE_6_CLOSURE_REPORT.md](./M6_8_PHASE_6_CLOSURE_REPORT.md))*
- **Sprint Goal:** Complete ResearchOps (`funding_transactions`, verified publications/patents, prototypes) and deliver full IndustryOps MVP (companies, non-login contacts, MoUs + expiry sweeps, officer-managed internships, visits, expert sessions, staged sponsored projects & outcomes [`Stage 1` merged; `Stage 2A` SponsoredProject backend -> `Stage 2B` CollaborationOutcome scope/backend -> `Stage 2C` frontend], plus the separate Phase-6 `M6.7` operational dashboard per `M6-PO-03`).
- **Stories Assigned:**
  - **ResearchOps Close *(Delivered on `main`)*:** `US-RES-04` (Funding Ledger), `US-RES-05` (Publications, Patents Verification & Prototypes)
  - **IndustryOps `P0` *(Delivered on `main` [`f3c8b5fa`, CI `50656859895`])*: ** `US-IND-01` (Companies, Contacts & Interactions — *Merged `M6.2`*), `US-IND-02` (MoUs & Expiry Beat Alerts — *Merged `M6.3`*), `US-IND-03` (Officer-Managed Internships & PPOs — *Merged `M6.4`, `GOV-024` fail-closed*), `US-IND-04` (Industrial Visits & Expert Sessions — *Merged `M6.5`*), `US-IND-05` (Sponsored Projects & Collaboration Outcomes — *Merged via `M6.6 Stage 1` [`PR #23`], `Stage 2A` [`PR #25`], `Stage 2B` [`PR #26`], & `Stage 2C` [`PR #28`]*), plus **`M6.7`** operational IndustryOps dashboard (`GET /api/v1/industryops/dashboard/` & `/industryops`, `AC-IND-06` per `M6-PO-03` Option A — *Merged `PR #29`*)
  - `US-NTF-02` (Complete Beat Milestone/MoU/Internship deadline sweeps — *Delivered on `main`*)
- **Dependencies:** Sprint 4 (`US-RES-01` student profiles & `US-RES-02` project creation service; `M6.6 Stage 2A` `PR #25` delivered bounded `researchops.services.create_project_for_sponsorship(...)` & `researchops.selectors.list_sponsorable_research_projects_queryset(...)`).
- **Expected Deliverables:** Complete standalone + linkable ResearchOps and IndustryOps modules across API and Next.js App Router (`M6.1`–`M6.7` merged on `main`, audited in `M6_8_PHASE_6_CLOSURE_REPORT.md`).
- **Sprint Exit Criteria:** `AC-RES-05`–`06`, `AC-IND-01`–`06` pass (`M6-PO-01`–`M6-PO-10` compliant; all IndustryOps tests, PG16 RLS suites, Vitest, Build & Playwright Journeys `#15`–`#17` passing in CI `50656859895` on `main` `f3c8b5fa`); zero `import-linter` boundary violations (`industryops` never touches `researchops.models` directly for writes).
- **Risks & Blockers:** Engineering delivery of `M6.0`–`M6.8` (`AC-IND-01`–`06`, preserving `catalog.py` unchanged & `GOV-015` disabled) and Phase 7 `P7.1`/`P7.3`/`P7.6`/`P7.7` (`main` `623510fc`, `PR #35`) is merged on `main`; `P7.2 Stage 1 + Stage 2` are implemented on `feat/phase7-p7.2-sponsored-iot-workflow` pending PG16 CI & controlled `G4-Q7` backfill gate (`P7.4` Workflow C E2E remains next), while active open gates remain `M6-PO-08-A` keeping `P7.5`/Workflow D internship nomination & onboarding blocked fail-closed under `GOV-024`, unresolved commercial limits/pricing (`GOV-003`/`G4-Q4`/`G4-Q5`), `GOV-006` CA GST review, and corporate B2B contact audit scrubbing (`SECURITY_SPECIFICATION.md §26` & `DATA_PRIVACY.md §5`).

---

### Sprint 6 — Cross-Module Workflows (`A`–`E`), Analytics (Unified / Trends / `38` Metrics) & Compliance Exports
- **Planning Assumptions:** `2 weeks` · Target ~`46 pts` *(Assumed — Unapproved; **Actual Repo Execution Status:** Phase 7 `P7.1` [`PR #31`], `P7.3` [`PR #32`], `P7.6` [`PR #33`], `P7.7` [`PR #34`], & `GOV-004` docs [`PR #35`, `main` `623510fc`, CI `52585247755` `4/4` green] are merged on `main`; `P7.2 Stage 1 + Stage 2` are implemented on `feat/phase7-p7.2-sponsored-iot-workflow` pending PG16 CI & `G4-Q7` backfill gate; `P7.4` [Workflow C E2E] stays next; **`P7.5` [Workflow D] stays blocked on `GOV-024`**, `G4-Q4`/`G4-Q5` commercial limits/pricing stay `PENDING`, Phase 8 Unified Analytics stays deferred, and Phase 7 remains NOT complete)*
- **Sprint Goal:** Integrate Workflows A–E end-to-end, deliver the Unified institutional dashboard + Phase-8 advanced analytics (`38` canonical metrics, trends, Recharts charts, Redis caching + outbox invalidation), implement 4 standard CSV/XLSX/PDF reports + DPDP full-archive export/anonymization (`US-SEC-02`), and enforce query-count assertions.
- **Stories Assigned:**
  - `US-XMD-01` (`Workflow A`), `US-XMD-02` (`Workflow B`), `US-XMD-03` (`Workflow C`), `US-XMD-04` (`Workflow D`), `US-XMD-05` (`Workflow E`)
  - `US-ANA-01` (Unified Institutional Dashboard, `/analytics/trends/`, cached upgrades across `38` Metrics, Recharts), `US-ANA-02` (4 Sanitized Report Exports)
  - `US-SEC-01` (Full OWASP Matrix Sweep), `US-SEC-02` (DPDP Archive Exports & PII Anonymization)
- **Dependencies:** Sprint 5 complete.
- **Expected Deliverables:** Complete 10-minute integrated product demo (`Master PRD Sec 21.4`) running smoothly, Unified & trend analytics cached/invalidated via outbox, sanitized reports & full tenant archive exports.
- **Sprint Exit Criteria:** All `38` `AC-*` specs (`AC-PLT-*`, `AC-LAB-*`, `AC-RES-*`, `AC-IND-*`, `AC-XMOD-*`, `AC-SUB-*`, `AC-LAB-10` [extended `12` Phase-8 LabOps KPIs], `AC-RES-07`, `AC-IND-06` [cached/Recharts reconciliation]) pass in real PG CI; Playwright Journeys `#16`, `#20` pass.
- **Risks & Blockers:** Unindexed multi-table aggregate queries exceeding SQL query/latency budget; Recharts SSR/mobile rendering regressions.

---

### Sprint 7 — Staging Hardening, Load & DR Verification, Pilot Onboarding & Launch Gate
- **Planning Assumptions:** `2 weeks` · Target ~`36 pts` *(Assumed Hardening/Launch Buffer — Unapproved)*
- **Sprint Goal:** Deploy production-mirrored India-region staging & production infrastructure, validate `k6`/`Locust` load & pre-launch DR restore drills, seed approved commercial/tax parameters, onboard >=2 pilot institutions, migrate >=80% pilot equipment assets, and run formal Go/No-Go sign-off.
- **Stories Assigned:**
  - `US-OPS-01` (India Cloud Topology, Startup Guards & Observability)
  - `US-OPS-02` (`k6`/`Locust` Load Suite, `pg_stat_statements` Review, Full 20-Path Playwright + `@axe-core` Regression)
  - `US-OPS-03` (Pre-Launch PostgreSQL WAL PITR + S3 Versioning Restore Drill & Skew Check)
  - `PILOT_ROLLOUT_PLAN` Onboarding + `PRODUCTION_READINESS_CHECKLIST` Final Sign-Off
- **Dependencies:** Sprint 6 complete + **ALL remaining `UNRESOLVED` / `PENDING SPECIALIST REVIEW` approvals resolved** (Infra vendor, RPO/RTO, CA Tax/GST, Pricing / Post-Grace policy, Legal DPA/Privacy/Terms, Final PO/Security Go/No-Go).
- **Expected Deliverables:** Signed load benchmark, signed DR restore verification, completed `PRODUCTION_READINESS_CHECKLIST.md`, >=2 live institutional pilots, >=1 annual customer pipeline ready.
- **Sprint Exit Criteria:** Zero `BLOCKER` checklist items open; Minimum Pilot Readiness Gates (`ACCEPTANCE_CRITERIA §8`) formally signed.
- **Risks & Blockers:** External CA/legal/vendor delays blocking production cutover; dirty pilot Excel spreadsheets delaying >=80% import validation.

---

## 4. Minimum Viable Implementation Path, Critical Path & Parallel View

```mermaid
flowchart TB
    subgraph CP["Critical Path (Cannot Slip Without Delaying Launch)"]
        S1["Sprint 1: PG 16 RLS + Auth/MFA"] --> S2["Sprint 2: RBAC + S3 + Outbox + Billing Guard"]
        S2 --> S3["Sprint 3: LabOps Assets/QR/Maint + Import"]
        S3 --> S4["Sprint 4: LabOps Concurrency + ResearchOps Core"]
        S4 --> S5["Sprint 5: ResearchOps Close + IndustryOps MVP"]
        S5 --> S6["Sprint 6: Workflows A-E + 38 Metrics + Exports"]
        S6 --> S7["Sprint 7: Load/DR Drills + Pilot Launch"]
    end
    subgraph PAR["Parallelizable Tracks"]
        FE["Design System Primitives & MSW Story UIs"] -.->|"Syncs per OpenAPI v1"| S3
        PO["PO Discovery, CA Tax, DPDP Legal, Infra Procurement"] -.->|"Must Finish Before Sprint 7"| S7
    end
```

- **Minimum Viable Implementation Path:** All `42` pure `P0` stories + `P0` halves of `US-ANA-02`, `US-NTF-02`, and `US-SEC-02`. Zero `P1` (`PSC-01`–`PSC-09`, transfer stock tx, student CSV bulk import, 14 `P1` alerts, downgrade pre-check) or `P2` items are required before pilot launch.
- **Tasks Explicitly Blocked Until Governance / Specialist Decisions (Distinguishing Approved Decisions from Remaining Open Items):**
  1. Final role permission seeding (`API_SPEC §10` 5 `.view`/support permissions, `GOV-015`) → **Blocked pending `REQUIRES SECURITY APPROVAL`** (Sprint 2).
  2. ~~Default lab-vs-asset booking mode (`FOLLOW_LAB_LOCK` vs `EXCLUSIVE_INDEPENDENT`)~~ → **`APPROVED` (`GOV-009` `2026-11-27`)**: `FOLLOW_LAB_LOCK` is the approved default with `EXCLUSIVE_INDEPENDENT` retained as a permitted per-resource override *(no longer awaiting PO approval)*.
  3. ~~Whether `STUDENT_PROJECT` counts toward `max_research_projects`~~ & ~~Final `INNOVATION` quota/lifecycle treatment~~ → **`APPROVED` (`GOV-004` `2026-11-27` + `2026-12-29` `G4-Q1`/`Q2`/`Q3`/`Q6`/`Q7`)**: `FACULTY_RESEARCH` uses `max_research_projects`, `STUDENT_PROJECT` uses `max_student_projects`, and `INNOVATION` uses dedicated `max_innovation_projects` with `{DRAFT, CANCELLED, REJECTED}` exclusion (`COMPLETED` retains quota), `DRAFT`-only freeze lifted, preserved RBAC (`GOV-015` disabled, 0-seat student profiles), and mandatory active-subscription backfill before fail-closed enforcement (implemented in `P7.2 Stage 1 + Stage 2` on `feat/phase7-p7.2-sponsored-iot-workflow` pending PG16 CI & `G4-Q7` backfill gate; `P7.4` Workflow C E2E remains next); **commercial tier numeric limits (`G4-Q4`) & add-on packaging/pricing (`G4-Q5`) remain `PENDING`** (commercial seeding / `PRC-16-01`).
  4. Staging/Production India cloud vendor, email service, APM vendor, and RPO/RTO SLAs (`GOV-026`–`031`) → **Blocked pending `REQUIRES INFRASTRUCTURE APPROVAL`** (Sprint 7 provisioning).
  5. Unresolved paid billing & post-grace launch parameters: annual tier `base_price_paise`, add-on rates, numeric `limits`, final **post-grace access/suspension policy** (`GOV-005` `15-day` restricted grace period is **`APPROVED` `2026-11-27`** and not awaiting approval), and CA tax verification (`gst_rate_bps`, `sac_code`, `tax_inclusive=false` [`GOV-006`], invoice retention [`GOV-008`]) → **Blocked pending Product Owner Commercial Lock + CA Tax Review** (Sprint 7 live invoicing).
  6. Commercial pilot/launch legal go-live (Privacy Policy, ToS, DPA, minor `<18` clause, breach SLA) → **Blocked pending `REQUIRES LEGAL REVIEW`** (Sprint 7 external onboarding).
  7. Any `P1` implementation of **`PSC-01`–`PSC-09`** → **Blocked pending `REQUIRES PRODUCT OWNER APPROVAL`** (Post-MVP).

---

## 5. Scope & Estimate Change-Control Process

Whenever sprint velocity diverges, an external approval slips, or pilot interviews surface a change request:
1. **Impact Triage:** Log change request classifying affected specs (`DATA_DICTIONARY`, `API_SPEC`, `ACCEPTANCE_CRITERIA`), DB migration risk (`ADR-002`–`ADR-012`), and critical-path delta.
2. **Scope Protection Rule (Zero `P1`/`P2` Creep into `P0`):** Never absorb `P1` items (`PSC-01`–`PSC-09`), online payment gateways, or external portals inside `P0` sprints without pushing timelines or removing equal-complexity items explicitly.
3. **Invariant Check:** Changes **cannot** weaken PostgreSQL `FORCE RLS`, mandatory all-in-one 3-module subscriptions, zero student staff-seat counting (`ADR-003`), non-destructive subscription expiry (`ADR-012`), or pre-launch restore drills.
4. **Formal Sign-Off:** Re-baseline sprint allocation only upon explicit Product Owner (scope/commercial) + Technical Lead (architecture/RLS/DB) approval, updating `EPICS_USER_STORIES.md` & `SPRINT_PLAN.md` in the same PR.
