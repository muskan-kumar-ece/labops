# LabOps — Product Owner Governance Decision Register

**Document Status:** Active (`PHASE-0`–`PHASE-6` Closed/Merged; Phase 7 `P7.1`, `P7.3`, `P7.6`, & `P7.7` Merged on `main` [`209760f8`, CI `52566813741` `4/4` Green]; `2026-12-29` `GOV-004` Resolution Recorded [`G4-Q1`–`Q3`, `G4-Q6`–`Q7` `APPROVED`, `G4-Q4`/`G4-Q5` `PENDING`]; `GOV-001`–`038` Totals Preserved: `15 APPROVED / 8 PENDING / 15 PENDING SPECIALIST REVIEW`)

**Stage:** `PHASE-6` (`M6.0`–`M6.8`) closed & merged; Phase 7 active engineering slices `P7.1` (`PR #31`), `P7.3` (`PR #32`), `P7.6` (`PR #33`), `P7.7` (`PR #34`), `GOV-004` docs (`PR #35`), `P7.2` (`PR #36`, `12d1da53`, CI `53002932655`), and `P7.4` Stage A+B (`PR #38`/`#37`, `main` `a2ff0a96`, post-merge CI `53331054872` `4/4` green) merged on `main`; Phase 7 closure remediation (`INNOVATION` Workflow A E2E, genuine `OWNED_ONLY` Workflow C E2E, Auditor view-only alignment, formal `P7.5` deferral under `GOV-024`, and stale-doc synchronization) delivered; **`P7.5` (Workflow D) formally deferred on `GOV-024`**; Phase 8–10 and production launch remain ON HOLD / unauthorized

**Documentation Baseline:** Seven planned documentation waves completed (`Waves 1–7` atop canonical `Wave 0` Master PRD), Governance Resolution (`2026-11-27`, `2026-12-01`, `2026-12-05`, Phase-6 `M6-PO-01`–`M6-PO-10`, & `2026-12-29` `GOV-004` `G4-Q1`–`G4-Q7`), Phase-1–5 formal closures ([PHASE_3_FORMAL_CLOSURE_REPORT.md](./PHASE_3_FORMAL_CLOSURE_REPORT.md), [M5_8_PHASE_5_FORMAL_CLOSURE_REPORT.md](./M5_8_PHASE_5_FORMAL_CLOSURE_REPORT.md)), and Phase-6 closure ([M6_8_PHASE_6_CLOSURE_REPORT.md](./M6_8_PHASE_6_CLOSURE_REPORT.md))

**Implementation Status:** `PHASE-0`–`PHASE-6` and Phase 7 slices `P7.1`, `P7.2`, `P7.3`, `P7.4` (Stage A + B), `P7.6`, & `P7.7` (`main` `a2ff0a96`, CI Run `53331054872` `4/4` green) are merged on `main`, with Phase 7 closure remediation completed on `feat/phase7-closure-remediation` ([PHASE_7_GOV024_DEFERRAL_RECORD.md](./PHASE_7_GOV024_DEFERRAL_RECORD.md), [PHASE_7_CLOSURE_DECISION.md](./PHASE_7_CLOSURE_DECISION.md)). **`P7.5` (Workflow D) is formally deferred pending `GOV-024`**; staging `provision_innovation_entitlements --verify-only` check remains documented pending staging DB access prior to live activation; Phases `8`–`10` and production deployment remain **STRICTLY ON HOLD (`NOT STARTED` / `NOT AUTHORIZED`)**; pending commercial numeric tier limits (`GOV-003` / `G4-Q4`), add-on packaging/pricing (`GOV-003` / `G4-Q5`), Legal/DPDP (`GOV-024`), CA (`GOV-006`–`008`), Security Owner (`GOV-015` disabled), and infrastructure gates remain open and un-waived.
**Primary Authority:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) | [DOCUMENTATION_FINAL_AUDIT.md](./DOCUMENTATION_FINAL_AUDIT.md) | [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) | [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md)

> **Strict Governance Guardrail:** No **`PROPOSED`** or **`UNRESOLVED`** item documented in `Waves 1–7` may be treated as **`APPROVED`** without an explicit logged sign-off below. Every decision status is restricted strictly to `PENDING`, `APPROVED`, `REJECTED`, `DEFERRED`, or `PENDING SPECIALIST REVIEW`. Product Owner blanket authorization (`2026-11-27`) resolves ordinary product, workflow, architecture, and engineering decisions while keeping all specialist reviews (`PENDING SPECIALIST REVIEW`), unverified commercial pricing/quotas, and unbenchmarked performance/DR targets explicitly provisional (`PROPOSED — VALIDATION REQUIRED`).

---

## 1. Governance Rules & Allowed Statuses

### Mandatory Rules
1. No proposed value becomes accepted without explicit approval.
2. Legal, tax, and security decisions require the relevant specialist sign-off (`PENDING SPECIALIST REVIEW` until signed).
3. Deferred decisions must record an owner and a reason.
4. Rejected decisions must include the replacement decision.
5. Approved changes must be reflected in the relevant documentation and [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR` updates).
6. [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (canonical Master PRD) must remain unchanged unless separately authorized.
7. Application implementation follows the phase gates in [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md): `PHASE-0`–`PHASE-5` are formally closed (`PASS`), **`PHASE-6` (`IndustryOps MVP`, `M6.0`–`M6.7`)** is merged on `main` (`f3c8b5fa`, CI `50656859895` `4/4` green) with `M6.8` formal closure audited in [M6_8_PHASE_6_CLOSURE_REPORT.md](./M6_8_PHASE_6_CLOSURE_REPORT.md), while Phases `7`–`10` and staging/production deployment remain gated on separate authorization.

### Already-Established Commercial & Architectural Invariants *(Context Only — Not Up for Unbundling)*
- Every subscription tier unconditionally includes **`LabOps` + `ResearchOps` + `IndustryOps`** (`subscription_plans.includes_all_modules = true`; zero separate module purchases per `ADR-012` & [Master PRD Sec 7.1](../labops-master-prd-architecture.md#L414-L421)).
- Non-destructive expiration (`EXPIRED_RESTRICTED` blocks operational writes while preserving historical reads, billing access, and self-service `data_exports` per `ADR-012`).
- Institutional student participation records (`student_profiles`) require no MVP login and consume zero licensed staff seats (`ADR-003`).

---

## 2. Executive Summary Index (`GOV-001` – `GOV-038`)

### Approval Status Summary

| Governance Status | Count | Decision IDs | Notes |
|---|---|---|---|
| `APPROVED` | `15` | `GOV-001`, `GOV-002`, `GOV-004`, `GOV-005`, `GOV-009`, `GOV-010`, `GOV-011`, `GOV-014`, `GOV-032`, `GOV-033`, `GOV-034`, `GOV-035`, `GOV-036`, `GOV-037`, `GOV-038` | `4` core commercial framework/grace approvals + `11` product/architecture/engineering decisions resolved under Product Owner authorization (`2026-11-27`, `2026-12-01`, `2026-12-05`, & **`2026-12-29` `GOV-004` `G4-Q1`/`G4-Q2`/`G4-Q3`/`G4-Q6`/`G4-Q7`**). Commercial tier numeric limits (`G4-Q4` / `GOV-003`), capacity add-on packaging/pricing (`G4-Q5` / `GOV-003`), tier prices (`GOV-001`), and post-grace policy (`GOV-005`) remain explicitly **`PENDING`**. *(Additionally, `GOV-003`'s non-retired `max_assets` counting rule sub-decision (`operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')`) was approved `2026-12-01` while `GOV-003` overall stays `PENDING` for numeric caps/pricing.)* |
| `PENDING` *(Partial Approval / Provisional Targets)* | `8` | `GOV-003`, `GOV-013`, `GOV-026`, `GOV-027`, `GOV-028`, `GOV-029`, `GOV-030`, `GOV-031` | Engineering patterns/capabilities adopted under PO authorization (`2026-11-27`; `GOV-003` non-retired `max_assets` counting rule approved `2026-12-01`), while numeric quota limits (`GOV-003`), vendor procurements/DPAs (`GOV-026`–`GOV-029`), and unmeasured latency/open-hours/DR/retention commitments (`GOV-013`, `GOV-030`, `GOV-031`) remain **`PROPOSED — VALIDATION REQUIRED`** / unresolved until empirical Phase 9/10 evidence or procurement sign-off. |
| `PENDING SPECIALIST REVIEW` | `15` | `GOV-006` *(PO `tax_exclusive` approved; CA pending)*, `GOV-007`, `GOV-008`, `GOV-012`, `GOV-015`–`GOV-025` | Blocked on Chartered Accountant (GST/SAC/tax retention), Indian Legal Counsel (trademark, DPDP Privacy/Terms/DPA/minors/subprocessors/breach SLA), or Security Owner (RBAC keys, JWT TTLs, rate limits, ClamAV, breach SLA). |
| `REJECTED` | `0` | — | — |
| `DEFERRED` | `0` | — | *(Schema extensions `PSC-01`–`PSC-09` cleanly deferred to post-MVP `P1`/`P2` via `GOV-010` `APPROVED` decision.)* |
| **Total** | **`38`** | **`GOV-001` – `GOV-038`** | `PHASE-0`–`PHASE-3` closed (`PASS`); `PHASE-4` governance prerequisites (`GOV-036`, `GOV-037`, `GOV-003` `max_assets` rule) & M4.5 `GOV-038` maker-checker finalized; `PHASE-10` commercial/legal/tax gates isolated cleanly. |

| ID | Category | Decision Title | Spec Baseline | Approval Authority | Status |
|---|---|---|---|---|---|
| `GOV-001` | Commercial | Hybrid annual subscription pricing *(model approved; prices/add-on rates/quotas/tax pending)* | PO Approved *(Model Only)* | Product Owner | `APPROVED` |
| `GOV-002` | Commercial | Four subscription tiers: `Starter`, `Growth`, `Professional`, `Enterprise` *(prices/quotas pending)* | PO Approved *(Tier Structure)* | Product Owner | `APPROVED` |
| `GOV-003` | Commercial | Subscription quotas, counting rules & independent resource add-ons *(add-on capability & `max_assets` non-retired counting rule approved; numeric limits/rates pending)* | Partial PO Approval *(Counting Rule Approved `2026-12-01`; Limits Pending)* | Product Owner | `PENDING` |
| `GOV-004` | Commercial | Separate project quotas (`max_research_projects`, `max_student_projects`, **`max_innovation_projects`**) & `INNOVATION` quota/lifecycle resolution *(`2026-11-27` separation + **`2026-12-29` `G4-Q1`/`Q2`/`Q3`/`Q6`/`Q7` `APPROVED`**; `G4-Q4` commercial tier limits & `G4-Q5` add-on pricing remain **`PENDING`**)* | PO Approved *(Quota & Lifecycle Policy; Commercial Caps/Pricing Pending)* | Product Owner | `APPROVED` |
| `GOV-005` | Commercial | `15-day` restricted-access subscription grace period *(post-grace access/suspension policy pending)* | PO Approved *(Grace Rules)* | Product Owner | `APPROVED` |
| `GOV-006` | Commercial / Tax | Tax-exclusive subscription pricing *(PO approved display model; CA GST review outstanding)* | Partial PO Approval *(CA Review Outstanding)* | Product Owner + CA | `PENDING SPECIALIST REVIEW` |
| `GOV-007` | Tax | GST rate (`gst_rate_bps`) and SAC classification *(keep `0` / `''` unhardcoded until CA confirms)* | Proposed Placeholder *(CA Review Required)* | CA | `PENDING SPECIALIST REVIEW` |
| `GOV-008` | Tax / Legal | Statutory invoice retention period (`8 years` proposed — validation required) | `PROPOSED — VALIDATION REQUIRED` | CA + Legal | `PENDING SPECIALIST REVIEW` |
| `GOV-009` | Product / Arch | Booking conflict policy (`FOLLOW_LAB_LOCK` default with per-resource `EXCLUSIVE_INDEPENDENT` override) | PO Approved *(2026-11-27)* | Product Owner | `APPROVED` |
| `GOV-010` | Product / Schema | Defer `PSC-01` through `PSC-09` schema proposals to post-MVP (`P1`/`P2`) | PO Approved *(2026-11-27)* | Product Owner + Tech Lead | `APPROVED` |
| `GOV-011` | Product / Design | Provisional Design System palette tokens & subtle module accents (MVP baseline via CSS variables) | PO Approved *(2026-11-27)* | Product Owner | `APPROVED` |
| `GOV-012` | Product / Legal | Product brand (`LabOps` working name) and trademark/domain clearance | Working Brand *(Legal Clearance Required)* | Product Owner + Legal | `PENDING SPECIALIST REVIEW` |
| `GOV-013` | Product / Perf | Configurable open hours & internal staging perf budgets *(`8h/day` & SLA targets `PROPOSED — VALIDATION REQUIRED`)* | Partial PO Approval *(Perf/Open-Hours Provisional)* | Product Owner + Tech Lead | `PENDING` |
| `GOV-014` | Product / QA | Automated test coverage baseline (`>= 85%` core backend services + `100%` endpoint RBAC/RLS tests) | PO Approved *(2026-11-27)* | Product Owner + Tech Lead | `APPROVED` |
| `GOV-015` | Security | Five proposed `.view` & support RBAC permissions *(staged pending Security Owner sign-off)* | Proposed Recommendation *(Security Review)* | Security Owner | `PENDING SPECIALIST REVIEW` |
| `GOV-016` | Security | `15-minute` configurable access-token lifetime default *(`PROPOSED — VALIDATION REQUIRED`)* | Proposed Recommendation *(Security Review)* | Security Owner | `PENDING SPECIALIST REVIEW` |
| `GOV-017` | Security | `7-day` configurable refresh-token lifetime default *(`PROPOSED — VALIDATION REQUIRED`)* | Proposed Recommendation *(Security Review)* | Security Owner | `PENDING SPECIALIST REVIEW` |
| `GOV-018` | Security | Proposed API rate limits *(`5/5m` login/MFA TOTP baseline; Security NAT review required)* | Proposed Recommendation *(Security Review)* | Security Owner | `PENDING SPECIALIST REVIEW` |
| `GOV-019` | Security | ClamAV malware scanning enforcement (`CLEAN` prod / explicit `SKIPPED` pilot fallback option) | Proposed Recommendation *(Security Review)* | Security Owner | `PENDING SPECIALIST REVIEW` |
| `GOV-020` | Legal | Institutional Privacy Policy (India DPDP Act 2023 / Rules 2025) | Proposed Baseline *(Legal Review Required)* | Legal | `PENDING SPECIALIST REVIEW` |
| `GOV-021` | Legal | Institutional Terms of Service | Proposed Baseline *(Legal Review Required)* | Legal | `PENDING SPECIALIST REVIEW` |
| `GOV-022` | Legal | Institutional Data Processing Agreement (DPA) | Proposed Baseline *(Legal Review Required)* | Legal | `PENDING SPECIALIST REVIEW` |
| `GOV-023` | Legal | Subprocessor agreements & Subprocessor Register | Proposed Baseline *(Legal Review Required)* | Legal | `PENDING SPECIALIST REVIEW` |
| `GOV-024` | Legal | Student data minimization & `<18` minor-consent clauses | Proposed Baseline *(Legal Review Required)* | Legal | `PENDING SPECIALIST REVIEW` |
| `GOV-025` | Legal / Security | Security-incident & personal data breach notification SLAs | Proposed Baseline *(Legal + Security Review)* | Legal + Security | `PENDING SPECIALIST REVIEW` |
| `GOV-026` | Infrastructure | Cloud hosting architecture pattern *(Option A Managed Cloud approved; vendor procurement `PROPOSED — VALIDATION REQUIRED`)* | Partial PO Approval *(Vendor Procurement Pending)* | Product Owner + Tech Lead | `PENDING` |
| `GOV-027` | Infrastructure | India-only Multi-AZ deployment residency policy *(region ID `PROPOSED — VALIDATION REQUIRED` pending `GOV-026`)* | Partial Approval *(Region ID Pending Vendor)* | Infrastructure Owner | `PENDING` |
| `GOV-028` | Infrastructure | Provider-neutral SMTP/API transactional email abstraction *(vendor `PROPOSED — VALIDATION REQUIRED` pending `GOV-023`)* | Partial Approval *(Vendor Selection Pending)* | Tech Lead | `PENDING` |
| `GOV-029` | Infrastructure | Scrubbed Sentry SDK + structured JSON logging + health probes *(commercial APM plan `PROPOSED — VALIDATION REQUIRED`)* | Partial Approval *(Plan/DPA Pending)* | Tech Lead | `PENDING` |
| `GOV-030` | Infrastructure | Continuous WAL PITR & DR drill test targets *(`RPO <= 5–15m` / `RTO <= 2–4h` `PROPOSED — VALIDATION REQUIRED`, not SLAs)* | Partial Approval *(Phase 9 DR Drill Required)* | Infrastructure Owner | `PENDING` |
| `GOV-031` | Infrastructure | Automated backup retention structure *(`30–35d` rolling / `12m` archive `PROPOSED — VALIDATION REQUIRED`)* | Partial Approval *(Cost & DPDP Alignment Pending)* | Infrastructure Owner | `PENDING` |
| `GOV-032` | Engineering | Automated testing toolchain (`pytest`, `Vitest`, `RTL`, `MSW`, `Playwright`, `@axe-core`, real PG 16) | PO / Tech Lead Approved *(2026-11-27)* | Tech Lead | `APPROVED` |
| `GOV-033` | Engineering | Frontend data-fetching library (`TanStack Query` w/ tenant-namespaced keys & no unsafe optimistic writes) | PO / Tech Lead Approved *(2026-11-27)* | Tech Lead | `APPROVED` |
| `GOV-034` | Engineering | Static linting, typing, DAG boundary, security scans (`ruff`, `mypy`, `import-linter`, `eslint`, `bandit`, `gitleaks`) & `k6` load testing | PO / Tech Lead Approved *(2026-11-27)* | Tech Lead | `APPROVED` |
| `GOV-035` | Engineering | Python `UUIDv7` PKs, `prevent_immutable_mutation()`, optimistic `version` locks & PgBouncer transaction defaults | PO / Tech Lead Approved *(2026-11-27)* | Tech Lead | `APPROVED` |
| `GOV-036` | Engineering / Arch | Minimal foundational `researchops.ResearchProject` model & RLS in Phase 4 solely for LabOps FK integrity *(ResearchOps workflows/UI deferred to Phase 5)* | PO Approved *(2026-12-01)* | Product Owner | `APPROVED` |
| `GOV-037` | Product / Arch | Split LabOps dashboard scope: Phase-4 basic operational dashboard (`AC-LAB-10` per `LABOPS §3.8`) vs Phase-8 advanced analytics & caching | PO Approved *(2026-12-01)* | Product Owner | `APPROVED` |
| `GOV-038` | Product / Security | Mandatory dual-actor maker-checker for inventory stock adjustments (`approved_by_membership_id <> requested_by_membership_id` in service + DB `CHECK`) | Owner Approved *(PR #3 Option B, 2026-12-05)* | Product Owner | `APPROVED` |

---

## 3. Section 1 — Commercial & Subscription Decisions (`GOV-001` – `GOV-008`)

### `GOV-001` — Hybrid Annual Subscription Pricing
- **Decision ID:** `GOV-001`
- **Decision title:** Hybrid annual subscription pricing for institutional plans
- **Background and purpose:** Sets the commercial pricing model for `subscription_plans` and custom institutional contracts before paid invoicing begins ([Master PRD Sec 7.2](../labops-master-prd-architecture.md#L422-L432), [SUBSCRIPTION_BILLING_SPECIFICATION.md §1–2](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md)).
- **Available options:**
  1. Pure fixed-tier annual pricing without modular capacity add-ons (`Master PRD Sec 7.2` initial baseline structure).
  2. **Hybrid annual subscription pricing:** base annual pricing scaled by institution size, tier-based capacity limits, and optional independently purchasable resource add-ons, with all three modules included in every tier.
- **Recommended option:** Option 2 (Hybrid annual subscription pricing model approved by Product Owner).
- **Selected decision:** **`APPROVED` — Hybrid Annual Subscription Pricing Model:**
  - Base annual subscription pricing based on institution size.
  - Tier-based capacity limits.
  - Optional independently purchasable resource add-ons.
  - All three modules (`LabOps`, `ResearchOps`, `IndustryOps`) unconditionally included in every subscription tier.
  - **Remaining Pending Sub-Decisions:** Actual tier prices, add-on unit rates, numerical quotas (`GOV-003`, `GOV-004`), Chartered Accountant verification of tax-exclusive invoicing (`GOV-006` — where Product Owner `tax_exclusive` / `tax_inclusive = false` direction was approved `2026-11-27`), and statutory GST rates/SAC (`GOV-007`) remain **`PENDING` / `PENDING SPECIALIST REVIEW`**.
- **Rationale:** Aligns predictable annual institutional budgeting (base annual subscription scaled by institution size) with flexible resource expansion via optional independent add-ons, without module unbundling (`ADR-012`).
- **Approval authority:** Product Owner
- **Documents affected:** [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md), [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-012`), [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) (`subscription_plans`, `subscription_entitlements`, `billing_invoices`), [PROJECT_OVERVIEW.md](../00-project-foundation/PROJECT_OVERVIEW.md), [PILOT_ROLLOUT_PLAN.md](./PILOT_ROLLOUT_PLAN.md)
- **Implementation dependencies:** `PHASE-3` billing/entitlement design must support base annual tier pricing plus optional independent resource add-on capacity/invoicing alongside dynamic DB pricing (`subscription_plans.base_price_paise` / `subscription_entitlements`); `PHASE-10` commercial price catalog, add-on rate schedule seeding, and paid invoicing (`PRC-16-01`, `US-BIL-01`) remain **blocked** until actual prices, add-on rates, quotas, and tax treatment are approved.
- **Status:** `APPROVED`
- **Approval date:** *Not specified in Product Owner directive (recorded 2026-11-27)*
- **Notes:** **Pricing model `APPROVED`; figures & CA tax verification `PENDING`.** All three modules (`subscription_plans.includes_all_modules = true`) remain mandatory across all tiers (`chk_plans_all_modules`). Previously suggested figures (`₹19,999` / `₹39,999` / `₹69,999`), add-on rates, numeric quotas, Chartered Accountant verification of GST exclusivity (`GOV-006`, where Product Owner `tax_exclusive` / `tax_inclusive = false` commercial direction was approved `2026-11-27` while CA review remains outstanding), and statutory GST rates/SAC (`GOV-007`) remain unapproved/unresolved.

---

### `GOV-002` — Four Subscription Tiers (`Starter`, `Growth`, `Professional`, `Enterprise`)
- **Decision ID:** `GOV-002`
- **Decision title:** Four subscription tiers (`Starter`, `Growth`, `Professional`, `Enterprise`)
- **Background and purpose:** Establishes the commercial tier catalog (`subscription_plans` rows) and differentiation dimensions without module unbundling ([Master PRD Sec 7.2](../labops-master-prd-architecture.md#L426-L432), [SUBSCRIPTION_BILLING_SPECIFICATION.md §2–3](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md)).
- **Available options:**
  1. Legacy working tier names from Master PRD (`Campus`, `Professional`, `Institution Plus`, `University`).
  2. **Approved four-tier structure:** `Starter`, `Growth`, `Professional`, `Enterprise`, all including `LabOps`, `ResearchOps`, and `IndustryOps`.
- **Recommended option:** Option 2 (Approved by Product Owner).
- **Selected decision:** **`APPROVED` — Four Subscription Tiers:**
  1. **`Starter`**
  2. **`Growth`**
  3. **`Professional`**
  4. **`Enterprise`**
  - All four tiers unconditionally include **`LabOps`**, **`ResearchOps`**, and **`IndustryOps`**.
  - Tier differentiation may use institutional capacity, resource limits, support, and advanced capabilities.
  - **Remaining Pending Sub-Decisions:** Actual annual prices per tier (`GOV-001` sub-decision) and numerical quotas per tier (`GOV-003`, `GOV-004`) remain **`PENDING` / unresolved**.
- **Rationale:** Creates a clear four-tier institutional ladder scaling across institution capacity, resource ceilings, support SLAs, and advanced capabilities while preserving all-in-one three-module access across every tier (`chk_plans_all_modules = true`).
- **Approval authority:** Product Owner
- **Documents affected:** [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md), [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) (`subscription_plans`), [PROJECT_OVERVIEW.md](../00-project-foundation/PROJECT_OVERVIEW.md), [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-012`)
- **Implementation dependencies:** `PHASE-3` commercial catalog/support-tier metadata alignment (`subscription_plans` codes `STARTER`, `GROWTH`, `PROFESSIONAL`, `ENTERPRISE` with `includes_all_modules = true`); `PHASE-10` commercial plan catalog seeding, pricing schedule, and quota limits (`PRC-16-01`, `US-BIL-01`) remain **blocked** pending unresolved pricing amounts and numerical quotas.
- **Status:** `APPROVED`
- **Approval date:** *Not specified in Product Owner directive (recorded 2026-11-27)*
- **Notes:** **Tier structure & naming `APPROVED`; prices & numerical quotas `PENDING`.** Every tier must enforce `subscription_plans.includes_all_modules = true` (`chk_plans_all_modules`). Illustrative legacy tier names (`Campus`, `Institution Plus`, `University`) in downstream docs/data dictionary comments remain due for alignment when spec updates are authorized; canonical Master PRD remains untouched.

---

### `GOV-003` — Subscription Quotas and Independent Add-Ons
- **Decision ID:** `GOV-003`
- **Decision title:** Subscription quotas, counting rules, and independent resource add-ons
- **Background and purpose:** Defines concrete `subscription_entitlements.limit_value` rules, independent capacity expansion mechanics, and quota-counting semantics across [SUBSCRIPTION_BILLING_SPECIFICATION.md §3](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md) and [DATA_DICTIONARY.md §7.3](../02-database/DATA_DICTIONARY.md).
- **Available options:**
  - **Capacity Upgrade Model:**
    1. Tier-only upgrades requiring full plan elevation for any single resource bottleneck.
    2. **Independent resource add-ons (Approved by PO):** Institutions can purchase additional individual resource capacity without upgrading their entire subscription tier.
  - **Open Quota Keys & Counting Rules:**
    1. Numerical quotas across tiers (`max_staff_users`, `max_campuses`, `max_laboratories`, `max_assets`, `max_research_projects`, `max_student_projects` per `GOV-004`, `max_companies`, `max_storage_bytes`) *(Preserved `PENDING`)*.
    2. `max_companies` counting rule (**`M6-PO-04` Option A `APPROVED` `2026-12-14`:** `PROSPECT` and `ACTIVE` companies consume quota, `INACTIVE` companies do not count while preserving historical records, creation and `INACTIVE → PROSPECT | ACTIVE` reactivation enforce quota headroom via `subscription_entitlements`, normalized company names are tenant-unique, and `company_contacts` consume zero company quota; numeric `max_companies` tier limits remain **`PENDING`**).
    3. `max_assets` counting rule (**Approved `2026-12-01`:** exclude assets with `operational_status IN ('DECOMMISSIONED', 'DISPOSED')`, count all other eligible assets per lifecycle spec, and preserve retired records permanently without historical deletion; numeric `max_assets` limits remain **`PENDING`**).
    4. Optional `max_student_profiles` guardrail (proposed `Configurable / Unlimited in MVP` — `PENDING`; note locked architectural invariant under `ADR-003` that student profiles consume zero staff seats).
    5. Additional resource pricing (unit prices/rates for independent capacity add-ons — `PENDING`).
- **Recommended option:** Implement Product Owner-approved independent resource add-on capability and `max_assets` non-retired asset counting (`operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')`) cleanly via dynamic `subscription_entitlements`, while preserving historical retired asset records and keeping numerical capacity limits unresolved until finalized.
- **Selected decision:** **`PARTIAL APPROVAL` *(Overall Decision Remains `PENDING`)*:**
  - **Approved Capacity Rule (`2026-11-27`):** Institutions can purchase additional individual resource capacity without upgrading their entire subscription tier.
  - **Approved `max_assets` Counting Rule (`2026-12-01`):** `max_assets` quota **excludes** assets whose `operational_status IN ('DECOMMISSIONED', 'DISPOSED')`. All other eligible assets (`ACTIVE`, `UNDER_MAINTENANCE`, `INACTIVE` — i.e., all non-retired assets) count toward `max_assets` according to the canonical asset lifecycle specification ([LABOPS_SPECIFICATION.md §3.2](../04-modules/LABOPS_SPECIFICATION.md)). Decommissioned and disposed asset records **must remain preserved** (zero historical deletion). Quota counting must be implemented consistently across usage calculations, advisory-locked quota reservations, bulk import validation (`import_jobs`), lifecycle transitions (including tests for lifecycle transitions and quota recalculation), and enforcement.
  - **Approved `max_companies` Counting Rule (`M6-PO-04` Option A, `2026-12-14`):** `PROSPECT` and `ACTIVE` companies count toward `max_companies`; `INACTIVE` companies do not count while preserving historical relationships and records; company creation (`PROSPECT`/`ACTIVE`) and reactivation (`INACTIVE → PROSPECT | ACTIVE`) enforce quota headroom via `subscription_entitlements`; tenant-scoped normalized company name uniqueness is enforced; `company_contacts` consume zero company quota; capacity add-ons increase entitlement without requiring a tier upgrade. Numeric `max_companies` tier limits and add-on pricing remain **`PENDING`**.
  - **Explicit Exclusions:** Numeric `max_assets` tier limits (e.g., `250` / `1,000` / `5,000`), numeric `max_companies` tier limits, add-on unit prices, and optional `max_student_profiles` caps remain **not approved** and must not be invented or hardcoded.
  - **Preserved Unresolved / `PENDING` Items (Do Not Mark Fully Resolved):**
    - Numerical quotas remain **`PENDING` / unresolved**.
    - Numeric `max_companies` limits remain **`PENDING` / unresolved** (`M6-PO-04` Option A resolves counting/enforcement semantics only).
    - Optional `max_student_profiles` guardrail remains **`PENDING` / unresolved**.
    - Additional resource pricing remains **`PENDING` / unresolved**.
    - *Established Architectural Invariant (`ADR-003`):* Student profiles (`student_profiles`) require no MVP login and consume zero staff seats (`max_staff_users`).
- **Rationale:** Independent resource add-ons let institutions scale constrained resources flexibly alongside hybrid annual pricing (`GOV-001`), while counting only non-retired assets (`operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')`) ensures long-term equipment audit history (`ADR-011`) does not consume subscription headroom. Keeping numeric caps and add-on rates open prevents premature pilot restrictions.
- **Approval authority:** Product Owner
- **Documents affected:** [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md), [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) (`subscription_entitlements`, `billing_invoices`, `assets`), [LABOPS_SPECIFICATION.md](../04-modules/LABOPS_SPECIFICATION.md), [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-003`, `ADR-011`, `ADR-012`), [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md), [PHASE_4_READINESS_ASSESSMENT.md](./PHASE_4_READINESS_ASSESSMENT.md)
- **Implementation dependencies:** `PHASE-3` entitlement engine (`SubscriptionGuard` reads dynamic per-tenant `subscription_entitlements` limits supporting independent per-resource add-on capacity increases and invoice add-on line items without tier change); `PHASE-4` wires non-retired `max_assets` counting (`operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')`) via Layer-0 `apps/core/quotas.py` and tests lifecycle recalculation; `PHASE-10` commercial plan seeding, add-on unit rate catalog, and finalized numeric quota validation (`PRC-01-03`, `PRC-16-01`, `US-BIL-02`, `US-LAB-08`) remain **blocked** while numeric limits and pricing sub-decisions remain `PENDING`.
- **Status:** `PENDING` *(Overall; add-on capability `APPROVED` `2026-11-27`; `max_assets` non-retired counting rule sub-decision **`APPROVED` `2026-12-01`**)*
- **Approval date:** `2026-12-01` *(`max_assets` non-retired counting rule approved; overall `GOV-003` remains `PENDING` until numerical limits & pricing are resolved)*
- **Notes:** **Overall `GOV-003` remains `Status: PENDING`.** Only independent resource add-on capability (`2026-11-27`), the non-retired `max_assets` counting rule (`operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')`, historical records preserved, `2026-12-01`), and the non-`INACTIVE` `max_companies` counting rule (`M6-PO-04` Option A, `2026-12-14`) are approved; numerical quotas, optional `max_student_profiles` guardrail, and additional resource pricing remain unresolved. Previously listed illustrative numbers (`25/75/200`, `250/1,000/5,000`, etc.) and `PERFORMANCE_REQUIREMENTS.md §3` capacity estimates are **not** approved quotas. `ADR-003` (`student_profiles` consume zero staff seats) remains `Accepted`.

---

### `GOV-004` — Separate Project Quotas & `INNOVATION` Quota/Lifecycle Resolution
- **Decision ID:** `GOV-004` (`G4-Q1` – `G4-Q7`)
- **Decision title:** Separate project quotas (`max_research_projects`, `max_student_projects`, `max_innovation_projects`), `INNOVATION` quota/lifecycle policy, and commercial boundary preservation
- **Background and purpose:** Under unified `research_projects` (`ADR-008`: `FACULTY_RESEARCH`, `STUDENT_PROJECT`, `INNOVATION`), `2026-11-27` governance separated `FACULTY_RESEARCH` (`max_research_projects`) and `STUDENT_PROJECT` (`max_student_projects`), while leaving final `INNOVATION` quota treatment, `DRAFT`-only freeze removal, commercial limits, and add-on pricing unresolved (keeping `INNOVATION` non-`DRAFT` creation/progression blocked fail-closed with `403 GOVERNANCE_POLICY_PENDING`). Following the post-`P7.7` `GOV-004` Resolution Readiness Audit on `main` (`209760f8`), the Product Owner formally issued decisions `G4-Q1` through `G4-Q7` on `2026-12-29`.
- **Available options:**
  1. Count all non-draft `research_projects` (`FACULTY_RESEARCH`, `STUDENT_PROJECT`, `INNOVATION`) equally `1:1` toward `max_research_projects`, or share `max_student_projects` / collapse buckets.
  2. **Separate project quotas & dedicated `max_innovation_projects` (`G4-Q1`–`G4-Q3`, `G4-Q6`–`G4-Q7` Approved by PO `2026-12-29`):**
     - Faculty research projects use `max_research_projects`.
     - Student projects use `max_student_projects`.
     - Innovation projects use the dedicated `max_innovation_projects` entitlement, lift the `DRAFT`-only restriction across the full ResearchProject lifecycle, apply `NON_QUOTA_CONSUMING_PROJECT_STATUSES = {DRAFT, CANCELLED, REJECTED}` across all 3 types (`COMPLETED` retains quota), preserve existing RBAC (`GOV-015` disabled, zero staff seats for `student_profiles`), and require active subscriptions to hold `max_innovation_projects` via provisioning or controlled auditable backfill before fail-closed enforcement (never treating missing entitlements as unlimited), while keeping `G4-Q4` commercial tier limits and `G4-Q5` add-on packaging/pricing `PENDING`.
- **Recommended option:** Option 2 (Approved by Product Owner on `2026-12-29` across `G4-Q1`, `G4-Q2`, `G4-Q3`, `G4-Q6`, `G4-Q7`, with `G4-Q4` & `G4-Q5` preserved `PENDING`).
- **Selected decision:**
  - **`APPROVED` (`2026-11-27` Separation Framework + `2026-12-29` `G4-Q1`/`G4-Q2`/`G4-Q3`/`G4-Q6`/`G4-Q7`):**
    - `FACULTY_RESEARCH` consumes **`max_research_projects`**; `STUDENT_PROJECT` consumes **`max_student_projects`**; **`INNOVATION` consumes dedicated `max_innovation_projects` (`G4-Q1`)** and never consumes `max_research_projects` or `max_student_projects`.
    - `NON_QUOTA_CONSUMING_PROJECT_STATUSES = {DRAFT, CANCELLED, REJECTED}` applies uniformly across all 3 project types (`FACULTY_RESEARCH`, `STUDENT_PROJECT`, `INNOVATION`), meaning `COMPLETED` projects continue consuming quota (`G4-Q2`).
    - Governance restriction trapping `INNOVATION` in `DRAFT` is lifted for upcoming `P7.2`/`P7.4` implementation (`DRAFT → PROPOSED → UNDER_REVIEW → APPROVED → IN_PROGRESS → ON_HOLD → COMPLETED`, preserving cancel/reject paths, permissions, approvals, and bounded `SponsoredProject` adapter, `G4-Q3`).
    - Existing permission catalog (`catalog.py`), approval requirements, `GOV-015` disabled stance, and non-login zero-seat `student_profiles` (`max_staff_users = 0`) remain preserved (`G4-Q6`).
    - Active subscriptions MUST receive `max_innovation_projects` via provisioning or controlled auditable backfill prior to enabling fail-closed `INNOVATION` quota enforcement; missing entitlements MUST NEVER be treated silently as unlimited (`G4-Q7`).
  - **Remaining Pending Sub-Decisions (`2026-12-29` Confirmed `PENDING`):**
    - **`G4-Q4` (`PENDING`):** Commercial tier numeric limits for `Starter`, `Growth`, `Professional`, and `Enterprise` (`GOV-002` / `GOV-003`).
    - **`G4-Q5` (`PENDING`):** Capacity add-on packaging, quantities, SKUs, and annual INR pricing (`GOV-003`). *(Engineering may use existing configurable per-tenant `SubscriptionEntitlement` records subject to approved boundaries.)*
- **Rationale:** Preserves clean quota isolation across all 3 project buckets under unified `research_projects` (`ADR-008`), uses existing migrated `EntitlementKey.MAX_INNOVATION_PROJECTS` schema without destructive changes, unblocks Phase 7 `P7.2` (full Workflow A) and `P7.4` (Workflow C) engineering delivery on configurable per-tenant entitlements, keeps fail-closed multi-tenant security intact, and cleanly separates engineering readiness from commercial pricing/tier locks (`G4-Q4`/`G4-Q5`).
- **Approval authority:** Product Owner
- **Documents affected:** [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md), [RESEARCHOPS_SPECIFICATION.md](../04-modules/RESEARCHOPS_SPECIFICATION.md), [INDUSTRYOPS_SPECIFICATION.md](../04-modules/INDUSTRYOPS_SPECIFICATION.md), [BUSINESS_LOGIC_SPECIFICATION.md](../06-business/BUSINESS_LOGIC_SPECIFICATION.md), [API_SPECIFICATION.md](../05-api/API_SPECIFICATION.md), [UI_UX_SPECIFICATION.md](../07-frontend/UI_UX_SPECIFICATION.md), [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md), [TESTING_STRATEGY.md](../09-quality/TESTING_STRATEGY.md), [INTEGRATION_ARCHITECTURE.md](../01-architecture/INTEGRATION_ARCHITECTURE.md), [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md), [SPRINT_PLAN.md](./SPRINT_PLAN.md), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md), [EPICS_USER_STORIES.md](./EPICS_USER_STORIES.md), [DOCUMENTATION_INDEX.md](../00-project-foundation/DOCUMENTATION_INDEX.md), [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md), [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-008`, `ADR-012`)
- **Implementation dependencies:** *(Policy approved `2026-12-29`; **`P7.2` [`PR #36`, `12d1da53`, CI `53002932655`] & `P7.4` [`PR #38`/`#37`, `main` `a2ff0a96`, CI `53331054872`] merged on `main`**):* `P7.2` delivered (1) `subscriptions/0003` provenance tracking & `provision_innovation_entitlements` backfill/safeguards (`G4-Q7`); (2) hardened `validate_entitlement_record_fields()` / `check_and_reserve_quota()`, `max_innovation_projects -> count_innovation_projects` registration in `ResearchOpsConfig.ready()`, & `resolve_project_entitlement_key` mapping (`G4-Q1`/`G4-Q2`); (3) lifting `GovernanceBlockerError` for `INNOVATION` in `quota_guards.py`, `projects.py` (`{DRAFT, PROPOSED}` inline boundary preserved), and frontend `ResearchOpsProjectCreateDialog.tsx` / `SponsoredProjectDialogs.tsx` (`G4-Q3`); and (4) preserved RBAC + unit, PG16, and frontend/E2E suites (`G4-Q6`) — while controlled staging `provision_innovation_entitlements --verify-only` check remains mandatory prior to live environment activation (`PHASE_7_REMEDIATION_EVIDENCE.md`), and `G4-Q4` / `G4-Q5` remain **`PENDING`** (`PRC-16-01`) for commercial launch.
- **Status:** `APPROVED`
- **Approval date:** `2026-11-27` *(Separation Rule)*; **`2026-12-29`** *(`G4-Q1`, `G4-Q2`, `G4-Q3`, `G4-Q6`, `G4-Q7` Resolution Approved; `G4-Q4` & `G4-Q5` remain `PENDING`)*
- **Traceability & approval evidence:** Decision `GOV-004` Innovation Quota & Lifecycle Resolution; Product Owner approval date `2026-12-29`; approval evidence recorded in [PR #35](https://github.com/muskan-kumar-ece/labops/pull/35) (`main` `623510fc`, reconciliation commit `8e85724bcd7d0c1c2643299f7a306eabaaabb94d` and PR #35 documentation changes under `docs/` as the reconciliation artifact); `P7.2` (`PR #36`, `12d1da53`) and `P7.4` (`PR #38`/`#37`, `a2ff0a96`) are merged & CI-verified (`4/4` green) on `main` (with pre-rollout staging `G4-Q7` `--verify-only` check documented pending staging DB access), and commercial decisions `G4-Q4` & `G4-Q5` remain `PENDING`.
- **Notes:** **`G4-Q1`, `G4-Q2`, `G4-Q3`, `G4-Q6`, and `G4-Q7` are `APPROVED` (`2026-12-29`) and merged in `PR #36` / `PR #37` / `PR #38`; `G4-Q4` and `G4-Q5` remain `PENDING`.**

#### Formal `GOV-004` Product Owner Decision Breakdown (`G4-Q1` – `G4-Q7` — `2026-12-29`)

- **`G4-Q1` — Innovation Quota Ownership:**
  - **Decision ID:** `G4-Q1`
  - **Status:** `APPROVED`
  - **Date of approval:** `2026-12-29`
  - **Product Owner decision:** `INNOVATION` projects must consume the dedicated entitlement **`max_innovation_projects`** and must never consume `max_research_projects` or `max_student_projects`.
  - **Rationale:** Guarantees clean budget and quota isolation across faculty grants, student academic cohorts, and innovation/prototyping ventures without cross-type quota exhaustion (`ADR-008`).
  - **Technical implications:** Registers `max_innovation_projects` usage counter (`count_innovation_projects`) in `ResearchOpsConfig.ready()`, maps `ResearchProjectType.INNOVATION` to `max_innovation_projects` in `apps.researchops.quota_guards.resolve_project_entitlement_key()`, enforces advisory-locked `DatabaseCommercialQuotaProvider.check_and_reserve_quota()`, and retains zero-schema-change compatibility with existing `EntitlementKey.MAX_INNOVATION_PROJECTS` & `chk_entitlement_key` *(merged in `P7.2` `PR #36` `12d1da53`)*.
  - **Dependencies:** `G4-Q2` (status counting rule), `G4-Q7` (subscription backfill before fail-closed enforcement), `P7.2` & `P7.4` implementation PRs.

- **`G4-Q2` — Quota-Consuming Project Statuses:**
  - **Decision ID:** `G4-Q2`
  - **Status:** `APPROVED`
  - **Date of approval:** `2026-12-29`
  - **Product Owner decision:** Preserve `NON_QUOTA_CONSUMING_PROJECT_STATUSES = {DRAFT, CANCELLED, REJECTED}` across all three project types (`FACULTY_RESEARCH`, `STUDENT_PROJECT`, `INNOVATION`). `COMPLETED` projects continue consuming quota.
  - **Rationale:** Maintains uniform portfolio accounting matching `FACULTY_RESEARCH`/`STUDENT_PROJECT` and aligns institutional non-draft KPI reporting (`ANALYTICS_REPORTING_SPECIFICATION.md §4.3`) with quota usage counters.
  - **Technical implications:** Keep `NON_QUOTA_CONSUMING_PROJECT_STATUSES` unchanged in `apps/researchops/enums.py` and apply `.exclude(status__in=NON_QUOTA_CONSUMING_PROJECT_STATUSES)` inside `count_innovation_projects(...)` identically to `count_faculty_research_projects(...)` and `count_student_projects(...)`; returning `UNDER_REVIEW -> DRAFT` releases a slot and re-submitting re-checks quota cleanly.
  - **Dependencies:** `G4-Q1` (`max_innovation_projects` counter), `P7.2`/`P7.4` unit & PG16 tests.

- **`G4-Q3` — Innovation Lifecycle Restriction Lift:**
  - **Decision ID:** `G4-Q3`
  - **Status:** `APPROVED`
  - **Date of approval:** `2026-12-29`
  - **Product Owner decision:** Lift the governance restriction blocking `INNOVATION` projects from progressing beyond `DRAFT`. Support the full lifecycle `DRAFT → PROPOSED → UNDER_REVIEW → APPROVED → IN_PROGRESS → ON_HOLD → COMPLETED`, preserve existing `CANCELLED` and `REJECTED` paths, and keep all existing permission checks, approval requirements, and bounded `SponsoredProject` adapter rules intact.
  - **Rationale:** Unblocks Workflow C (`P7.4` Student Innovation Project) and full `INNOVATION` support in Workflow A (`P7.2` Sponsored IoT Project), enabling LabOps lab/asset bookings (`APPROVED`/`IN_PROGRESS`/`ON_HOLD`) for validated prototypes.
  - **Technical implications:** Merged in `P7.2` (`PR #36`, `12d1da53`) and `P7.4` (`PR #38`/`#37`, `a2ff0a96`): removed fail-closed `GovernanceBlockerError` (`GOVERNANCE_POLICY_PENDING`) branches in `quota_guards.py` and `services/projects.py` (`_validate_research_project_create_access` and bounded `create_project_for_sponsorship`), preserved `initial_status IN {'DRAFT', 'PROPOSED'}` on `create_project_for_sponsorship`, preserved `.approve`/PI direct-start guards (`DRAFT -> IN_PROGRESS`), and removed UI `DRAFT`-only locks/warning banners in `ResearchOpsProjectCreateDialog.tsx` and `SponsoredProjectDialogs.tsx` (with pre-rollout staging `G4-Q7` `--verify-only` check retained).
  - **Dependencies:** `G4-Q1`, `G4-Q2`, `G4-Q6`, `G4-Q7`; unblocks `P7.2` and `P7.4` implementation eligibility.

- **`G4-Q4` — Commercial Tier Numeric Limits (`Starter`, `Growth`, `Professional`, `Enterprise`):**
  - **Decision ID:** `G4-Q4`
  - **Status:** `PENDING`
  - **Date of approval:** `N/A — PENDING (Reviewed 2026-12-29)`
  - **Product Owner decision:** Numeric limits across `Starter`, `Growth`, `Professional`, and `Enterprise` (`GOV-002`) remain unresolved/pending. No hardcoded or invented tier numbers are approved.
  - **Rationale:** Commercial pricing and tier packaging calibration must be finalized under `GOV-002`/`GOV-003` commercial lock without conflating technical readiness with commercial pricing sign-off.
  - **Technical implications:** Application code continues reading dynamic `SubscriptionPlan.default_limits` and `SubscriptionEntitlement` rows from PostgreSQL via `DatabaseCommercialQuotaProvider` without hardcoding commercial tier ceilings (`_DEV_FALLBACK_LIMITS` remains bootstrap/dev/CI-only); paid billing/commercial launch stays blocked in `PRC-16-01`.
  - **Dependencies:** Coupled with `GOV-001`, `GOV-002`, `GOV-003`, `G4-Q5`, and `PRC-16-01` prior to commercial production launch.

- **`G4-Q5` — Capacity Add-On Packaging & Pricing (`GOV-003`):**
  - **Decision ID:** `G4-Q5`
  - **Status:** `PENDING`
  - **Date of approval:** `N/A — PENDING (Reviewed 2026-12-29)`
  - **Product Owner decision:** Annual INR pricing, add-on pack quantities, and commercial SKUs remain unresolved/pending. No rates or SKUs may be invented or hardcoded. Engineering may continue using existing configurable per-tenant entitlements subject to approved governance boundaries.
  - **Rationale:** Preserves commercial pricing governance (`GOV-003`/`GOV-006`) while allowing Platform Control Plane (`PATCH /api/v1/platform/tenants/{id}/subscription/`) and integration/pilot testing to configure per-tenant `SubscriptionEntitlement` capacities cleanly.
  - **Technical implications:** Existing configurable per-tenant `SubscriptionEntitlement` limits (`limit_value`, `is_unlimited`) and Platform Admin override/cache-invalidation endpoints remain the authoritative mechanism during `P7.2`/`P7.4` engineering implementation and staging verification.
  - **Dependencies:** Coupled with `GOV-003`, `GOV-006`, `G4-Q4`, and `PRC-16-01` before commercial production billing launch.

- **`G4-Q6` — Permissions, RBAC & Non-Login Student Seats:**
  - **Decision ID:** `G4-Q6`
  - **Status:** `APPROVED`
  - **Date of approval:** `2026-12-29`
  - **Product Owner decision:** Preserve the existing permission catalog (`backend/apps/permissions/catalog.py`) and project approval model (`researchops.projects.create`, `.update`, `.approve`, plus bounded `industryops.sponsored_projects.manage` adapter `M6-PO-10-A1`). Do not introduce new permissions or alter `GOV-015`. `student_profiles` remain institution-managed non-login records consuming zero `max_staff_users` seats (`ADR-003`).
  - **Rationale:** Keeps the 15-role RBAC surface audited across Phases 2–7 invariant, protects Security Owner review boundaries on `GOV-015`, and ensures high-volume student project innovation teams remain unhindered by staff seat licensing.
  - **Technical implications:** Zero permission migrations, role-seed edits, or changes to `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`; direct `DRAFT -> IN_PROGRESS` on `INNOVATION` projects lacking an active matching `principal_investigator_id` continues requiring `researchops.projects.approve`; `create_project_for_sponsorship` retains strict `OWNED_ONLY` denial (`403`) and `{DRAFT, PROPOSED}` limits without granting `/researchops/*` permissions.
  - **Dependencies:** Preserves `GOV-015` (`PENDING SPECIALIST REVIEW`), `M6-PO-10-A1`, and `ADR-003`; independent of `GOV-024` (student innovation profiles remain non-login/no-contact per `PO-M57-03`).

- **`G4-Q7` — Existing Subscription Entitlement Provisioning & Fail-Closed Backfill:**
  - **Decision ID:** `G4-Q7`
  - **Status:** `APPROVED`
  - **Date of approval:** `2026-12-29`
  - **Product Owner decision:** Before enabling fail-closed `INNOVATION` quota enforcement, guarantee that existing active subscriptions possess the required `max_innovation_projects` entitlement using provisioning or a controlled, auditable backfill where required. Never silently treat a missing entitlement as unlimited.
  - **Rationale:** Prevents valid active tenants provisioned without an explicit `max_innovation_projects` row from hitting unintended `403 QUOTA_EXCEEDED` failures upon cutover while enforcing a strict zero-silent-bypass security invariant (`fail_closed=True`).
  - **Technical implications:** Verify entitlement presence across active/pilot/grace subscriptions in a controlled, auditable migration or backfill command (recording explicit platform audit trail / deterministic limits from plan defaults without hardcoding unauthorized commercial limits or `is_unlimited=True` bypasses) alongside `P7.2`/`P7.4` enforcement activation; keep `DatabaseCommercialQuotaProvider.check_and_reserve_quota(..., fail_closed=True)` failing closed (`403 QUOTA_EXCEEDED` / `503 ServiceUnavailableDomainError`) whenever an entitlement row or counter is absent.
  - **Dependencies:** Prerequisite `P7.2` (`provision_innovation_entitlements` / `subscriptions/0003`) & live PG16 + tests merged (`PR #36`); controlled staging `provision_innovation_entitlements --verify-only` execution remains mandatory prior to activating live production workloads.

---

### `GOV-005` — Subscription Grace Period (`15 Days` with Restricted Access)
- **Decision ID:** `GOV-005`
- **Decision title:** Subscription grace period (`15 days` with restricted access) and operational grace rules
- **Background and purpose:** Governs the duration (`grace_period_days`) and allowed system actions after `expires_at` passes while an institution settles renewal (`ADR-012`, [SUBSCRIPTION_BILLING_SPECIFICATION.md §6](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md), [BUSINESS_LOGIC_SPECIFICATION.md §4](../06-business/BUSINESS_LOGIC_SPECIFICATION.md)).
- **Available options:**
  1. Earlier proposed draft in `SUBSCRIPTION_BILLING_SPECIFICATION.md §6`: `15-day` full read/write `GRACE_PERIOD` followed by read-only `EXPIRED_RESTRICTED`.
  2. **Adopted Product Owner policy:** **`15-day` grace period with restricted access** (read-only existing records, new operational writes disabled, login/admin renewal enabled, zero automatic deletion).
- **Recommended option:** Option 2 (Approved by Product Owner).
- **Selected decision:** **`APPROVED` — Proposed `15-Day` Grace Period with Restricted Access:**
  - Adopt the **`15-day` grace period** (`grace_period_days = 15` default) with restricted access:
    - Users may log in.
    - Existing records remain accessible in read-only mode.
    - New bookings are disabled.
    - New projects are disabled.
    - New operational transactions are disabled.
    - Institution administrators can renew.
    - No automatic data deletion occurs.
  - **Remaining Pending Sub-Decision:** The **post-grace access and suspension policy** (exact access behavior and state transition rules once the 15-day grace window ends) remains **`PENDING` / unresolved**.
- **Rationale:** Matches institutional renewal processing windows (`15 days`) while immediately curbing unrenewed operational writes (bookings, projects, transactions) without locking out logins, disrupting historical audit read access, obstructing admin renewal, or risking data loss.
- **Approval authority:** Product Owner
- **Documents affected:** [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-012`), [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md) (`§5–6`), [BUSINESS_LOGIC_SPECIFICATION.md](../06-business/BUSINESS_LOGIC_SPECIFICATION.md) (`§4`), [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) (`subscription_plans.default_grace_period_days`, `subscriptions.grace_period_days`), [ENVIRONMENT_CONFIGURATION.md](../10-deployment/ENVIRONMENT_CONFIGURATION.md) (`DEFAULT_GRACE_PERIOD_DAYS`), [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md) (`AC-SUB-03`)
- **Implementation dependencies:** `PHASE-3` Celery Beat expiry sweeper and server-side subscription guard middleware must enforce `15-day` restricted-access `GRACE_PERIOD` semantics (allowing authentication, read-only queries across existing records, and admin renewal flows while rejecting new bookings, new projects, and new operational transactions with zero automatic deletion, `US-BIL-02`, `AC-SUB-03`); `PHASE-3` / `PHASE-10` post-grace transition and suspension handling (`PRC-16-01`, `PRC-16-02`) remain **blocked** until the unresolved post-grace access and suspension policy is approved.
- **Status:** `APPROVED`
- **Approval date:** *Not specified in Product Owner directive (recorded 2026-11-27)*
- **Notes:** **`15-day` restricted-access grace policy `APPROVED`; post-grace access & suspension policy `PENDING`.** **Downstream Spec Synchronization Note:** Existing `ADR-012 §7.2`, `SUBSCRIPTION_BILLING_SPECIFICATION.md §6`, and `BUSINESS_LOGIC_SPECIFICATION.md §4` drafted `GRACE_PERIOD` as permitting operational writes prior to `EXPIRED_RESTRICTED`; those documents and `ADR-012` were left untouched per instruction and must be updated when specification synchronization is authorized. Value remains configurable per subscription in DB.

---

### `GOV-006` — Tax-Exclusive Subscription Pricing *(PO Approved; CA Review Outstanding)*
- **Decision ID:** `GOV-006`
- **Decision title:** Tax-inclusive versus tax-exclusive subscription pricing (`tax_inclusive = false`)
- **Background and purpose:** `billing_invoices` stores `tax_inclusive`, `subtotal_paise`, `cgst_paise`, `sgst_paise`, `igst_paise`, and `total_paise` separately (`ADR-012`); commercial pricing displays must match GST invoice math cleanly.
- **Available options:**
  1. `tax_exclusive` (`tax_inclusive = false`): display base subscription prices before GST, itemize applicable GST separately, and display the final payable amount (`subtotal_paise + tax = total_paise`).
  2. `tax_inclusive` (`tax_inclusive = true`): displayed tier price includes GST, back-calculating `subtotal_paise` + tax components.
- **Recommended option:** Option 1 (`tax_exclusive`, `tax_inclusive = false`) for B2B institutional SaaS clarity, subject to Chartered Accountant tax verification ([SUBSCRIPTION_BILLING_SPECIFICATION.md §4.2](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md)).
- **Selected decision:** **`PARTIAL APPROVAL` (PO Approved `2026-11-27`; CA Verification Outstanding -> Status Remains `PENDING SPECIALIST REVIEW`):**
  - Adopt **`tax_exclusive` subscription pricing** (`tax_inclusive = false`):
    - Display base subscription prices before GST.
    - Itemize applicable GST separately.
    - Display the final payable amount (`total_paise = subtotal_paise + cgst_paise + sgst_paise + igst_paise`).
  - **Specialist Requirement Preserved:** Chartered Accountant (`CA`) verification remains strictly **outstanding** (`PENDING SPECIALIST REVIEW`). No GST rates or SAC codes are asserted or invented.
- **Rationale:** Matches standard Indian B2B SaaS procurement expectations where institutions inspect base license fees separately from tax credits while preserving database configurability (`billing_invoices.tax_inclusive`) until CA sign-off.
- **Approval authority:** Product Owner *(Approved `2026-11-27`)* + CA *(`PENDING SPECIALIST REVIEW`)*
- **Documents affected:** [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md), [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-012`), [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) (`billing_invoices`), [TESTING_STRATEGY.md](../09-quality/TESTING_STRATEGY.md)
- **Implementation dependencies:** `PHASE-3` invoice serializer/calculation defaults to `tax_inclusive = false` while keeping `gst_rate_bps` / `sac_code` configurable; `PHASE-10` paid invoicing (`PRC-16-01`, `US-BIL-01`, `AC-SUB-02`) remains **blocked** pending CA GST verification.
- **Status:** `PENDING SPECIALIST REVIEW`
- **Approval date:** *PO commercial direction approved 2026-11-27; CA verification pending*
- **Notes:** Do **not** fabricate GST rates or SAC codes; tax computation config remains parameterized (`0` / `''` placeholder defaults until `GOV-007` CA sign-off).

---

### `GOV-007` — GST Rate (`gst_rate_bps`) and SAC Classification
- **Decision ID:** `GOV-007`
- **Decision title:** Applicable GST registration threshold, GST rate (`gst_rate_bps`), CGST/SGST vs. IGST rules, and Indian SAC service code (`sac_code`)
- **Background and purpose:** B2B SaaS invoices issued across Indian states require compliant HSN/SAC classification (`SAC` code for SaaS/IT services), statutory GST rate (`gst_rate_bps`), and intra-state vs inter-state tax split (`SUBSCRIPTION_BILLING_SPECIFICATION.md §4.2`).
- **Available options:**
  1. Pre-registration / below statutory threshold (`gst_rate_bps = 0`, non-GST commercial invoice format).
  2. GST-registered commercial billing (`gst_rate_bps` and verified SAC code confirmed by Chartered Accountant) computing `cgst_paise + sgst_paise` vs `igst_paise` by supplier/institution state codes.
- **Recommended option:** Keep `billing_invoices.gst_rate_bps` (`0` safe placeholder) and `sac_code` (`''` placeholder) strictly configurable in PostgreSQL/config (`PROPOSED — VALIDATION REQUIRED`) and enforce the immutable sum constraint `total_paise = subtotal_paise + cgst_paise + sgst_paise + igst_paise` without hardcoding unverified tax rates. **Confirmation Needed:** Written CA determination of entity GST registration applicability, statutory rate, SAC code, and state-of-supply logic.
- **Selected decision:** *Pending CA assessment — engineering supports dynamic config cleanly; statutory values unconfirmed*
- **Rationale:** Incorrect GST/SAC invoicing creates statutory compliance liability (`SUBSCRIPTION_BILLING_SPECIFICATION.md §4.2`). Non-blocked Phase 0–9 development proceeds cleanly with configurable placeholders.
- **Approval authority:** CA *(Chartered Accountant / GST Specialist)*
- **Documents affected:** [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md), [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) (`billing_invoices`), [PILOT_ROLLOUT_PLAN.md](./PILOT_ROLLOUT_PLAN.md)
- **Implementation dependencies:** `PHASE-10` paid customer invoicing (`PRC-16-01`, `US-BIL-01`, `AC-SUB-02`) blocked on CA confirmation; `PHASE-0`–`PHASE-9` engineering unblocked.
- **Status:** `PENDING SPECIALIST REVIEW`
- **Approval date:** *Pending*
- **Notes:** Spec Baseline: `Proposed Placeholder (CA Review Required)`. PG check invariant already accommodates both options.

---

### `GOV-008` — Statutory Invoice Retention Period (`8 years` Proposed)
- **Decision ID:** `GOV-008`
- **Decision title:** Statutory post-termination retention window for `billing_invoices` and `payment_transactions`
- **Background and purpose:** When an institution terminates (`TERMINATED`) and operational Tier 3 data + S3 files purge, Indian corporate/GST accounting rules mandate retaining tax invoices and settlement trails ([DATA_PRIVACY.md §9, §13](../03-security/DATA_PRIVACY.md)).
- **Available options:**
  1. Retain financial/invoice rows for **`8 years`** post-fiscal year / termination (`PROPOSED — VALIDATION REQUIRED`).
  2. Alternative statutory retention schedule (`6 years`, `10 years`, or longer under specific Indian Companies Act / GST mandates) per CA + Legal determination.
- **Recommended option:** Configure billing-record archival flag targeting **`8 years` (`PROPOSED — VALIDATION REQUIRED`)** as configurable retention metadata (`SUBSCRIPTION_BILLING_SPECIFICATION.md §6`, `DATA_PRIVACY.md §9`) while ensuring automated post-termination deletion excludes `billing_invoices` and `payment_transactions` until CA + Legal confirm final statutory period. **Confirmation Needed:** CA + Indian Legal Counsel written confirmation of statutory tax/accounting retention duration.
- **Selected decision:** *Pending CA + Legal confirmation — non-destructive preservation enforced by default*
- **Rationale:** Preserves Indian statutory audit defense while upholding DPDP minimization on purged operational workspace data (`DATA_PRIVACY.md §13`).
- **Approval authority:** CA + Legal
- **Documents affected:** [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md), [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md), [BACKUP_DISASTER_RECOVERY.md](../10-deployment/BACKUP_DISASTER_RECOVERY.md)
- **Implementation dependencies:** `PHASE-10` / Post-MVP automated `TERMINATED` financial-record purge worker (`US-SEC-02`, `PRC-16-01`); `PHASE-0`–`PHASE-9` unblocked.
- **Status:** `PENDING SPECIALIST REVIEW`
- **Approval date:** *Pending*
- **Notes:** Spec Baseline: `PROPOSED — VALIDATION REQUIRED`.

---

## 4. Section 2 — Product & Architecture Decisions (`GOV-009` – `GOV-014`)

### `GOV-009` — Booking Conflict Policy (`FOLLOW_LAB_LOCK` Default Approved)
- **Decision ID:** `GOV-009`
- **Decision title:** Room-level vs. equipment-asset booking lock policy (`FOLLOW_LAB_LOCK` vs `EXCLUSIVE_INDEPENDENT`)
- **Background and purpose:** PostgreSQL `btree_gist` `EXCLUDE` protects each individual lab or asset against same-resource time overlap. Cross-level policy governs whether an exclusive `LABORATORY` reservation blocks booking individual assets housed inside that room (`ADR-011`, [LABOPS_SPECIFICATION.md §3.6](../04-modules/LABOPS_SPECIFICATION.md)).
- **Available options:**
  1. **`FOLLOW_LAB_LOCK`** (`assets.booking_mode = 'FOLLOW_LAB_LOCK'` default; `laboratories.lock_contained_assets = true` default): Approving a lab booking checks/blocks contained assets (and vice versa), preventing class vs. individual researcher room conflicts.
  2. **`EXCLUSIVE_INDEPENDENT`:** Room reservations and contained asset reservations operate independently unless toggled per-asset/lab.
- **Recommended option:** Option 1 (`FOLLOW_LAB_LOCK` default with per-lab/per-asset `EXCLUSIVE_INDEPENDENT` override support preserved in schema per `ADR-011`).
- **Selected decision:** **`APPROVED` — Adopt `FOLLOW_LAB_LOCK` as Default (`2026-11-27`):**
  - Default `laboratories.lock_contained_assets = true` and `assets.booking_mode = 'FOLLOW_LAB_LOCK'`.
  - Retain per-lab and per-asset `EXCLUSIVE_INDEPENDENT` configuration overrides for portable equipment or shared cluster workstations (`DATA_DICTIONARY.md §4.2, §4.4`).
- **Rationale:** Matches physical laboratory operations in Indian colleges where scheduled practicals reserve the room and bench instruments simultaneously, while deterministic `SELECT ... FOR UPDATE` lock ordering prevents deadlocks (`DATABASE_CONSTRAINTS.md §8`).
- **Approval authority:** Product Owner *(Approved under 2026-11-27 authorization)*
- **Documents affected:** [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-011`), [LABOPS_SPECIFICATION.md](../04-modules/LABOPS_SPECIFICATION.md), [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md), [TESTING_STRATEGY.md](../09-quality/TESTING_STRATEGY.md), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-01-02`)
- **Implementation dependencies:** Unblocks `PHASE-4` booking approval service & UI defaults (`US-LAB-07`); `PRC-01-02` governance blocker cleared (moves to `NOT STARTED` awaiting Phase 4 implementation/test evidence).
- **Status:** `APPROVED`
- **Approval date:** `2026-11-27`
- **Notes:** Core `EXCLUDE USING gist` DB lock on same-target overlaps (`ADR-011`) and both parameterized test modes (`TESTING_STRATEGY.md §5`) remain active.

---

### `GOV-010` — Defer `PSC-01` Through `PSC-09` Schema Proposals to Post-MVP
- **Decision ID:** `GOV-010`
- **Decision title:** Approve or defer `PSC-01` through `PSC-09` proposed schema changes
- **Background and purpose:** Wave 4 module/billing specs identified 9 optional capabilities lacking tables/columns in the `81`-table [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) ([BUSINESS_LOGIC_SPECIFICATION.md §5](../06-business/BUSINESS_LOGIC_SPECIFICATION.md), [API_SPECIFICATION.md §9](../05-api/API_SPECIFICATION.md)):
  - `PSC-01`: `laboratory_documents` join table (`LabOps` `P1`)
  - `PSC-02`: `maintenance_tickets.ticket_type` (`P1`) & `preventive_maintenance_schedules` table (`P2`)
  - `PSC-03`: `research_milestones` `SUBMITTED_FOR_REVIEW` + review cols (`ResearchOps` `P1`)
  - `PSC-04`: `patent_inventors` join table (`ResearchOps` `P1`)
  - `PSC-05`: `prototype_test_logs` + `project_documents.prototype_id` (`ResearchOps` `P1`)
  - `PSC-06`: Internship `eligibility_criteria`/`required_skills`/`feedback_summary` (`IndustryOps` `P1`)
  - `PSC-07`: `visit_participants` + visit approval + `industry_documents.visit_id` (`IndustryOps` `P1`)
  - `PSC-08`: `sponsored_projects.terms_summary` + `expert_sessions.{feedback_summary, report_file_id}` (`IndustryOps` `P1`)
  - `PSC-09`: Optional `TRIAL` / `PAST_DUE` enum values in `subscriptions.status` (`Billing` `P1`)
- **Available options:**
  1. Formally **defer all 9 (`PSC-01`–`PSC-09`)** to post-MVP (`Wave 1`/`Wave 2`, preserving clean `81`-table `P0` build).
  2. Cherry-pick specific individual `PSC-*` items into `P0`.
- **Recommended option:** Option 1 (defer all 9 cleanly to post-MVP `P1`/`P2`).
- **Selected decision:** **`APPROVED` — Defer All 9 (`PSC-01`–`PSC-09`) to Post-MVP (`2026-11-27`):**
  - Keep the canonical `81`-table DDL baseline frozen for `P0` implementation across all 3 modules (`PHASE-1`–`PHASE-9`), with zero speculative `P1`/`P2` columns/tables added prematurely.
  - Note on `PSC-09` vs `GOV-004`/`GOV-005`: Quota separation (`GOV-004`, adding `max_student_projects` / configurable `INNOVATION` key on `subscription_entitlements`) proceeds independently of `PSC-01`–`PSC-09`; `subscriptions.status` retains `PILOT` + `GRACE_PERIOD` + `EXPIRED_RESTRICTED` cleanly for `P0` (`PSC-09` `TRIAL`/`PAST_DUE` stays deferred to `P1`).
- **Rationale:** Zero P0 acceptance criteria depend on `PSC-01`–`PSC-09` (`API_SPECIFICATION.md §9`); freezing P0 tables protects delivery velocity and migration stability.
- **Approval authority:** Product Owner + Tech Lead *(Approved under 2026-11-27 authorization)*
- **Documents affected:** [BUSINESS_LOGIC_SPECIFICATION.md](../06-business/BUSINESS_LOGIC_SPECIFICATION.md), [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-01-03`), [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md)
- **Implementation dependencies:** Confirms `PHASE-1`–`PHASE-8` `P0` scope excludes `PSC-01`–`PSC-09`; backlog tracking stays under `US-LAB-09`, `US-RES-06`, `US-IND-06`, `US-BIL-03`.
- **Status:** `APPROVED`
- **Approval date:** `2026-11-27`
- **Notes:** Recorded `APPROVED` deferral decision (so no governance ambiguity remains; backlog items remain prioritized post-MVP `P1`/`P2`).

---

### `GOV-011` — Provisional Design System Color Tokens *(MVP Baseline Approved)*
- **Decision ID:** `GOV-011`
- **Decision title:** Approve Design System palette tokens & subtle module accents for MVP engineering baseline
- **Background and purpose:** [DESIGN_SYSTEM.md §2.1, §4](../07-frontend/DESIGN_SYSTEM.md) defines institutional Indigo/Blue primary (`#1E3A8A` light / `#3B82F6` dark), Slate surface tokens, semantic status colors, and subtle module chip accents (`Teal` LabOps, `Indigo` ResearchOps, `Amber` IndustryOps).
- **Available options:**
  1. Approve `DESIGN_SYSTEM.md §2.1 & §4` token palette for Phase 0–9 and pilot builds via semantic CSS variables, keeping public rebranding decoupled until `GOV-012` trademark/domain clearance completes.
  2. Delay all frontend styling until external brand design finishes.
- **Recommended option:** Option 1 (`DESIGN_SYSTEM.md §2.1 & §4` tokens via CSS custom properties).
- **Selected decision:** **`APPROVED` — Active MVP Engineering & Pilot Design System Baseline (`2026-11-27`):**
  - Adopt `#1E3A8A` (light) / `#3B82F6` (dark), Cool Slate canvas (`#F8FAFC`), semantic states, and subtle module chips strictly as CSS variables in `frontend/app/globals.css`.
  - Keep final public commercial brand/logo lock dependent on Legal trademark clearance (`GOV-012`, `PENDING SPECIALIST REVIEW`), with single-file CSS token swappability.
- **Rationale:** Eliminates arbitrary hardcoded hex values, ensures WCAG 2.2 AA contrast discipline from Phase 0 onward, and prevents legal trademark wait times from stalling UI construction.
- **Approval authority:** Product Owner *(Approved under 2026-11-27 authorization)*
- **Documents affected:** [DESIGN_SYSTEM.md](../07-frontend/DESIGN_SYSTEM.md), [FRONTEND_ARCHITECTURE.md](../07-frontend/FRONTEND_ARCHITECTURE.md), [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md)
- **Implementation dependencies:** Unblocks `PHASE-0` Tailwind CSS + CSS variable & `shadcn/ui` token setup immediately; public commercial polish stays linked to `GOV-012` (`PRC-01-04` remains `BLOCKED` solely on `GOV-012` legal trademark clearance).
- **Status:** `APPROVED`
- **Approval date:** `2026-11-27`
- **Notes:** Engineering tokens approved; commercial brand trademark clearance preserved separately under `GOV-012`.

---

### `GOV-012` — Product Brand & Trademark / Domain Clearance
- **Decision ID:** `GOV-012`
- **Decision title:** Approve working product brand (`LabOps`) and complete trademark & domain clearance
- **Background and purpose:** [Master PRD Sec 1](../labops-master-prd-architecture.md#L12) & `Sec 24` lock `LabOps` strictly as a **working brand pending trademark and domain clearance** across India.
- **Available options:**
  1. Confirm availability & register `LabOps` trademark + institutional domain (`app.<domain>`).
  2. Select replacement commercial brand name + domain if `LabOps` clearance fails trademark search (decoupled from internal `labops` module slugs per `ADR-002`).
- **Recommended option:** Keep **`LabOps`** strictly as working project/product name in code & docs via configurable env/brand settings (`NEXT_PUBLIC_APP_URL`, UI display constants) and obtain Indian trademark attorney clearance prior to public commercial launch (`Phase 10`). **Confirmation Needed:** Registered trademark search clearance + verified production domain registration (`GOV-012`).
- **Selected decision:** *Pending Legal Counsel trademark & domain clearance (working identifier `LabOps` preserved safely in Phase 0–9)*
- **Rationale:** Launching public SaaS sales on an uncleared brand creates rebranding and SPF/DKIM/DMARC disruption risks.
- **Approval authority:** Product Owner + Legal *(Specialist Review Mandatory)*
- **Documents affected:** [PROJECT_OVERVIEW.md](../00-project-foundation/PROJECT_OVERVIEW.md), [DESIGN_SYSTEM.md](../07-frontend/DESIGN_SYSTEM.md), [ENVIRONMENT_CONFIGURATION.md](../10-deployment/ENVIRONMENT_CONFIGURATION.md), Privacy Policy & ToS
- **Implementation dependencies:** Blocks `PHASE-10` public domain DNS, TLS certificates, SPF/DKIM/DMARC setup, and public launch (`PRC-01-04`); zero impact on `PHASE-0`–`PHASE-9`.
- **Status:** `PENDING SPECIALIST REVIEW`
- **Approval date:** *Pending*
- **Notes:** Spec Baseline: `Working Brand (Legal Clearance Required)`.

---

### `GOV-013` — API Latency, Performance Targets & Configurable Bookable Open Hours
- **Decision ID:** `GOV-013`
- **Decision title:** Approve configurable utilization denominator parameter and internal performance test thresholds (`PROPOSED — VALIDATION REQUIRED`)
- **Background and purpose:** [PERFORMANCE_REQUIREMENTS.md §2–3, §8](../09-quality/PERFORMANCE_REQUIREMENTS.md) sets unverified planning targets (`Mandatory Release Threshold`). Separately, `Asset / Lab Utilization (%)` in [ANALYTICS_REPORTING_SPECIFICATION.md §4.2](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md#L79) requires `bookable_hours_in_window` for available lab operating hours per day.
- **Available options:**
  1. Adopt [PERFORMANCE_REQUIREMENTS.md §2](../09-quality/PERFORMANCE_REQUIREMENTS.md) `Mandatory Release Thresholds` (`CRUD p95 <= 350ms`, `<= 15` SQL queries, Cache-miss Dashboard `<= 600ms`, QR `<= 250ms`, 1k-row import `<= 45s`) strictly as **internal staging CI benchmarks** (`PROPOSED — VALIDATION REQUIRED`), plus tenant-configurable `bookable_hours_in_window` defaulting provisionally to **`8 hours/day` (`PROPOSED — VALIDATION REQUIRED`)**.
  2. Treat numbers as commercial SLA guarantees or hardcode `8 hours/day`.
- **Recommended option:** Option 1 (never fabricate commercial performance commitments; keep figures strictly as internal test budgets & configurable defaults labeled `PROPOSED — VALIDATION REQUIRED` pending Phase 9 `k6` telemetry & pilot campus timetable validation).
- **Selected decision:** **`PARTIAL APPROVAL` (Architecture & Test-Budget Design Adopted `2026-11-27`; Numeric Benchmarks & `8h/day` Preserved `PENDING` Empirical Validation):**
  - **Adopted Design (`2026-11-27`):** `bookable_hours_in_window` will be built tenant/setting-configurable (not hardcoded), and `PERFORMANCE_REQUIREMENTS.md §2` `Mandatory Release Thresholds` will be wired as CI query-count (`<= 15`) / Phase 9 `k6` staging test budgets.
  - **Preserved Provisional Status (`PROPOSED — VALIDATION REQUIRED`):** All latency targets, capacity planning table figures (`§3`), and `8 hours/day` default open hours remain **unverified planning targets (NOT approved commercial commitments)**. Finalizing requires measured Phase 9 staging `k6` benchmarks on target hardware and pilot college timetable feedback (`Phase 10`).
- **Rationale:** Avoids fabricating SLA guarantees before hardware/DB telemetry exists while ensuring Phase 0–8 developers enforce `<= 15` query discipline and configurable utilization parameters.
- **Approval authority:** Product Owner + Tech Lead *(Partial authorization `2026-11-27`; empirical sign-off pending Phase 9)*
- **Documents affected:** [PERFORMANCE_REQUIREMENTS.md](../09-quality/PERFORMANCE_REQUIREMENTS.md), [ANALYTICS_REPORTING_SPECIFICATION.md](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md), [LABOPS_SPECIFICATION.md](../04-modules/LABOPS_SPECIFICATION.md), [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-14-01`)
- **Implementation dependencies:** `PHASE-8` configurable denominator parameter (`US-ANA-01`), `PHASE-9` `k6` benchmarks (`US-OPS-02`, `PRC-14-01` remains `BLOCKED` on measured validation).
- **Status:** `PENDING`
- **Approval date:** *Partial engineering design adoption `2026-11-27`; empirical benchmark/value sign-off pending Phase 9*
- **Notes:** **`8 hours/day` and latency thresholds are strictly `PROPOSED — VALIDATION REQUIRED` — not commercial SLA commitments.**

---

### `GOV-014` — Automated Test Coverage Baseline (`>= 85%` Approved)
- **Decision ID:** `GOV-014`
- **Decision title:** Approve automated code-coverage baseline (`>= 85%` core backend services + `100%` endpoint RBAC/RLS tests)
- **Background and purpose:** [TESTING_STRATEGY.md §10](../09-quality/TESTING_STRATEGY.md#L172) notes a proposed coverage baseline across core tenancy/billing/booking/inventory backend services and `100%` endpoint RBAC/RLS isolation coverage.
- **Available options:**
  1. Adopt `>= 85%` core backend service coverage + `100%` endpoint RBAC & RLS coverage check as blocking CI gates.
  2. Set a lower/alternative threshold.
- **Recommended option:** Option 1 (`>= 85%` core backend services + `100%` endpoint RBAC/RLS isolation coverage).
- **Selected decision:** **`APPROVED` — Automated Coverage Quality Gate (`2026-11-27`):**
  - Require **`>= 85%`** line/branch coverage across core backend service modules (`core`, `accounts`, `organizations`, `permissions`, `subscriptions`, `billing`, `documents`, `outbox`, `labops`, `researchops`, `industryops`) plus **`100%`** positive/negative RBAC & cross-tenant RLS test coverage across API endpoints before release readiness (`Phase 9`).
- **Rationale:** Protects critical financial, booking concurrency, stock ledger, and multi-tenant isolation invariants without mandating coverage padding on Django boilerplate (`migrations`, `apps.py`).
- **Approval authority:** Product Owner + Tech Lead *(Approved under 2026-11-27 authorization)*
- **Documents affected:** [TESTING_STRATEGY.md](../09-quality/TESTING_STRATEGY.md), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-15-01`), [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md)
- **Implementation dependencies:** Configures `pytest-cov` in `PHASE-0` CI workflow; `PRC-15-01` unblocks from `BLOCKED` to `NOT STARTED` (awaiting full module coverage in `Phase 9`).
- **Status:** `APPROVED`
- **Approval date:** `2026-11-27`
- **Notes:** Phase 0 bootstraps `pytest-cov` reporting; actual `>= 85%` enforcement applies cleanly to implemented core services as phases build.

---

## 5. Section 3 — Security Decisions (`GOV-015` – `GOV-019`)

### `GOV-015` — Five Proposed RBAC Permissions *(Security Review Required)*
- **Decision ID:** `GOV-015`
- **Decision title:** Approve five proposed read/triage RBAC permissions (`organization.users.view`, `labops.maintenance.view`, `labops.calibration.view`, `labops.bookings.view`, `platform.support.manage`)
- **Background and purpose:** [API_SPECIFICATION.md §10](../05-api/API_SPECIFICATION.md) flagged 5 permission keys not yet in [AUTHENTICATION_AUTHORIZATION.md §30](../03-security/AUTHENTICATION_AUTHORIZATION.md) to enforce least-privilege read/write separation for `auditor`/`read_only_user` and isolate platform support triage.
- **Available options:**
  1. Approve all 5 proposed permissions (`organization.users.view`, `labops.maintenance.view`, `labops.calibration.view`, `labops.bookings.view`, `platform.support.manage`) and merge into `AUTHENTICATION_AUTHORIZATION.md §30` prior to Phase 2 RBAC seeding.
  2. Reject/defer separate `.view` keys and map `GET` access through existing broader keys.
- **Recommended option:** Option 1 (`PROPOSED — VALIDATION REQUIRED` by Security Owner). **Confirmation Needed:** Security Owner sign-off on role mapping for all 5 keys prior to Phase 2 `permissions` fixture seeding (`PRC-05-01`).
- **Selected decision:** *Pending Security Owner sign-off (staged strictly in proposed register until approved)*
- **Rationale:** Least-privilege separation prevents read-only roles from inheriting write/request capabilities (`labops.bookings.request`, `organization.users.invite`); independent Phase 0–1 foundations proceed safely.
- **Approval authority:** Security Owner *(Specialist Review Mandatory)*
- **Documents affected:** [API_SPECIFICATION.md](../05-api/API_SPECIFICATION.md) (`§10`), [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md) (`§30`), [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md)
- **Implementation dependencies:** Blocks locking `PHASE-2` permission catalog seed fixtures (`US-AUT-04`, `PRC-05-01`); zero impact on `PHASE-0`.
- **Status:** `PENDING SPECIALIST REVIEW`
- **Approval date:** *Pending*
- **Notes:** Spec Baseline: `Proposed Recommendation (Security Review)`. Do not claim Security approval prior to sign-off.

---

### `GOV-016` — Access-Token Lifetime (`15-Minute` Proposed Default)
- **Decision ID:** `GOV-016`
- **Decision title:** Approve `15-minute` Access JWT lifetime (`AUTH_ACCESS_TOKEN_TTL_MINUTES`)
- **Background and purpose:** Balances window of exposure if an `HttpOnly` access token were compromised vs. silent refresh frequency across `POST /api/v1/auth/refresh/` (`ADR-004`, [AUTHENTICATION_AUTHORIZATION.md §4](../03-security/AUTHENTICATION_AUTHORIZATION.md)).
- **Available options:**
  1. **`15 minutes`** configurable default via `AUTH_ACCESS_TOKEN_TTL_MINUTES` (`PROPOSED — VALIDATION REQUIRED`).
  2. Shorter (`5–10 minutes`) or longer (`30–60 minutes`) per Security Owner threat/risk review.
- **Recommended option:** Implement `AUTH_ACCESS_TOKEN_TTL_MINUTES` strictly as a validated environment variable (`5..60`, provisional default `15` — **`PROPOSED — VALIDATION REQUIRED`**). **Confirmation Needed:** Security Owner / independent security review sign-off on TTL ceiling before `Phase 2` lock (`PRC-05-01`).
- **Selected decision:** *Pending Security Owner sign-off — configurable env parameter built without hardcoding*
- **Rationale:** Limits credential-exposure window alongside instant `permission_version` / Redis session revocation checks (`ADR-004`), while keeping Security Owner sign-off authoritative.
- **Approval authority:** Security Owner *(Specialist Review Mandatory)*
- **Documents affected:** [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md), [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-004`), [SECURITY_SPECIFICATION.md](../03-security/SECURITY_SPECIFICATION.md), [ENVIRONMENT_CONFIGURATION.md](../10-deployment/ENVIRONMENT_CONFIGURATION.md)
- **Implementation dependencies:** `PHASE-0` includes validated env setting (`AUTH_ACCESS_TOKEN_TTL_MINUTES=15` dev default); `PHASE-2` / `PHASE-9` security lock (`PRC-05-01`) awaits Security Owner approval.
- **Status:** `PENDING SPECIALIST REVIEW`
- **Approval date:** *Pending*
- **Notes:** Spec Baseline: `Proposed Recommendation (Security Review)`.

---

### `GOV-017` — Refresh-Token Lifetime (`7-Day` Proposed Default)
- **Decision ID:** `GOV-017`
- **Decision title:** Approve `7-day` rotating Refresh token lifetime (`AUTH_REFRESH_TOKEN_TTL_DAYS`)
- **Background and purpose:** Governs session idle/rolling expiry in `user_sessions` alongside single-use rotation & reuse family revocation (`ADR-004`, [AUTHENTICATION_AUTHORIZATION.md §5](../03-security/AUTHENTICATION_AUTHORIZATION.md)).
- **Available options:**
  1. **`7 days`** configurable default via `AUTH_REFRESH_TOKEN_TTL_DAYS` (`1..30` range, `PROPOSED — VALIDATION REQUIRED`).
  2. Stricter cap (`1–3 days`, or shorter TTL for `platform_super_admin` sessions).
- **Recommended option:** Implement `AUTH_REFRESH_TOKEN_TTL_DAYS` strictly as a validated env setting (`1..30`, provisional default `7` — **`PROPOSED — VALIDATION REQUIRED`**). **Confirmation Needed:** Security Owner sign-off (including any stricter SLA for `platform_super_admin`).
- **Selected decision:** *Pending Security Owner sign-off — configurable env parameter built without hardcoding*
- **Rationale:** Practical staff session continuity paired with mandatory refresh token-family reuse revocation; final timeout policy requires Security sign-off.
- **Approval authority:** Security Owner *(Specialist Review Mandatory)*
- **Documents affected:** [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md), [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-004`), [ENVIRONMENT_CONFIGURATION.md](../10-deployment/ENVIRONMENT_CONFIGURATION.md)
- **Implementation dependencies:** `PHASE-0` validated env setting (`AUTH_REFRESH_TOKEN_TTL_DAYS=7` dev default); `PHASE-2` / `PHASE-9` (`PRC-05-01`) awaits Security Owner approval.
- **Status:** `PENDING SPECIALIST REVIEW`
- **Approval date:** *Pending*
- **Notes:** Spec Baseline: `Proposed Recommendation (Security Review)`.

---

### `GOV-018` — API Rate Limits *(Security Review Required)*
- **Decision ID:** `GOV-018`
- **Decision title:** Approve proposed API rate limits (`SECURITY_SPECIFICATION.md §12`)
- **Background and purpose:** Protects auth, MFA, password reset, QR lookups, S3 presigning/bulk imports, and general API endpoints against brute-force and abuse ([SECURITY_SPECIFICATION.md §12](../03-security/SECURITY_SPECIFICATION.md)).
- **Available options:**
  1. Approve documented proposed thresholds (`login`/`mfa`: strictly `5 attempts / 5 min` reconciling `AUTH §10` with `SEC §12`; `password-reset`: `3 / 15 min`; `QR lookup`: `60 / min`; `presign & import`: `20 / min`; `general API`: `300 / min`, **`PROPOSED — VALIDATION REQUIRED`**).
  2. Tune NAT-aware thresholds following pilot college traffic profiling.
- **Recommended option:** Recommend Option 1 (`5 / 5 min` login & MFA, `3 / 15 min` reset, `60 / min` QR, `20 / min` presign/import, `300 / min` general API) parameterized in config/DRF throttle settings, pending Security Owner + campus NAT review. **Confirmation Needed:** Security Owner sign-off on exact brute-force windows and shared institutional Wi-Fi/NAT exemptions (`PRC-05-01`, `PRC-06-01`).
- **Selected decision:** *Pending Security Owner sign-off*
- **Rationale:** Balances credential stuffing protection against shared campus public NAT IPs; parameters stay configurable via settings.
- **Approval authority:** Security Owner *(Specialist Review Mandatory)*
- **Documents affected:** [SECURITY_SPECIFICATION.md](../03-security/SECURITY_SPECIFICATION.md), [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md), [TESTING_STRATEGY.md](../09-quality/TESTING_STRATEGY.md)
- **Implementation dependencies:** `PHASE-2` auth throttling, `PHASE-3` presign throttling, `PHASE-9` verification (`US-SEC-01`, `PRC-05-01`); zero blocker for `PHASE-0`.
- **Status:** `PENDING SPECIALIST REVIEW`
- **Approval date:** *Pending*
- **Notes:** Spec Baseline: `Proposed Recommendation (Security Review)`. Resolves `SEC §12` (`5–10`) vs `AUTH §10` (`5`) toward strict `5 / 5m` recommendation awaiting Security approval.

---

### `GOV-019` — ClamAV Malware Scanning Enforcement *(Security Review Required)*
- **Decision ID:** `GOV-019`
- **Decision title:** Decide ClamAV malware scanning enforcement (`CLEAN` mandatory vs. `SKIPPED` deferred) for pilot launch
- **Background and purpose:** Two-step presigned uploads perform extension/MIME checks and magic-byte verification cleanly, and optionally run async ClamAV scanning (`file_records.scan_status`: `CLEAN` vs `QUARANTINED` vs `SKIPPED` when daemon deferred — [SECURITY_SPECIFICATION.md §17](../03-security/SECURITY_SPECIFICATION.md), [ENVIRONMENT_CONFIGURATION.md §1.4](../10-deployment/ENVIRONMENT_CONFIGURATION.md)).
- **Available options:**
  1. Enable ClamAV sidecar/service from Pilot launch (`MALWARE_SCAN_ENABLED = True`, requiring `CLEAN` before `/download-url/`).
  2. Defer ClamAV daemon for early Pilot (`MALWARE_SCAN_ENABLED = False`, tracking `scan_status = 'SKIPPED'` explicitly without claiming malware immunity, activating ClamAV for general launch).
- **Recommended option:** Keep `MALWARE_SCAN_ENABLED` strictly toggleable (`False` local/dev baseline, **`True` recommended in production** per `ENV_CONFIG §1.4`), enforcing extension/MIME/magic-byte validation on all uploads cleanly regardless of AV choice. **Confirmation Needed:** Security Owner risk acceptance decision for Pilot launch (`PRC-06-02`).
- **Selected decision:** *Pending Security Owner sign-off*
- **Rationale:** Infrastructure RAM budget vs. malware exposure tolerance for pilot uploads requires explicit Security Owner risk sign-off (`PRC-06-02`).
- **Approval authority:** Security Owner *(Specialist Review Mandatory)*
- **Documents affected:** [SECURITY_SPECIFICATION.md](../03-security/SECURITY_SPECIFICATION.md), [ENVIRONMENT_CONFIGURATION.md](../10-deployment/ENVIRONMENT_CONFIGURATION.md), [DEPLOYMENT_ARCHITECTURE.md](../10-deployment/DEPLOYMENT_ARCHITECTURE.md), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-06-02`)
- **Implementation dependencies:** `PHASE-0` includes `MALWARE_SCAN_ENABLED` config flag (`False` local dev default); `PHASE-3` document worker implements explicit `SKIPPED` vs `CLEAN`/`QUARANTINED` path; `PHASE-9`/`PHASE-10` blocked on Security sign-off (`PRC-06-02`).
- **Status:** `PENDING SPECIALIST REVIEW`
- **Approval date:** *Pending*
- **Notes:** Spec Baseline: `Proposed Recommendation (Security Review)`.

---

## 6. Section 4 — Legal, Privacy & Compliance Decisions (`GOV-020` – `GOV-025`)

*(All six items in this section live in [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md) marked **`Legal Draft Required`** / **`REQUIRES LEGAL REVIEW`** — Governance Rule 2 mandates qualified Indian legal counsel review before external onboarding or commercial launch.)*

### `GOV-020` — Approve Privacy Policy *(Legal Review Required)*
- **Decision ID:** `GOV-020`
- **Decision title:** Draft and approve LabOps Privacy Policy (India DPDP Act 2023 / Rules 2025 aligned)
- **Background and purpose:** Must disclose LabOps & Grievance Officer identity, personal data categories, collection purposes, retention defaults, subprocessors, Data Principal rights, and strictly necessary auth/CSRF cookie usage ([DATA_PRIVACY.md §18](../03-security/DATA_PRIVACY.md)).
- **Available options:**
  1. Commission Indian legal counsel draft aligned to `DATA_PRIVACY.md §18` requirements *(binding legal text cannot be generated by engineering)*.
- **Recommended option:** Keep DPDP privacy controls (`DATA_PRIVACY.md §18` disclosure points, strictly necessary cookies only, `data_exports` + erasure/anonymization support) wired as engineering baselines, and obtain qualified Indian legal counsel drafting & approval prior to external pilot onboarding (`Phase 10`, `PRC-06-03`). **Confirmation Needed:** Signed Legal Counsel Privacy Policy + appointed Grievance Officer details.
- **Selected decision:** *Pending Indian Legal Counsel review — non-blocked engineering continues cleanly*
- **Rationale:** Regulatory compliance under DPDP Act 2023 / Rules 2025 requires external legal counsel sign-off (`DATA_PRIVACY.md` Disclaimer).
- **Approval authority:** Legal *(Specialist Review Mandatory)*
- **Documents affected:** [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md), [PILOT_ROLLOUT_PLAN.md](./PILOT_ROLLOUT_PLAN.md), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-06-03`)
- **Implementation dependencies:** `PHASE-10` external pilot onboarding & public legal footer (`PRC-06-03`, `US-SEC-02`); zero blocker on `PHASE-0`–`PHASE-9`.
- **Status:** `PENDING SPECIALIST REVIEW`
- **Approval date:** *Pending*
- **Notes:** Spec Baseline: `Proposed Baseline (Legal Review Required)`.

---

### `GOV-021` — Approve Terms of Service *(Legal Review Required)*
- **Decision ID:** `GOV-021`
- **Decision title:** Draft and approve LabOps Institutional Terms of Service
- **Background and purpose:** Must govern annual all-in-one hybrid subscriptions (`GOV-001`–`GOV-006`), institutional data ownership, acceptable use, explicit non-certification disclaimer, limitation of liability, renewal/restricted-grace/termination mechanics, and Indian governing law ([DATA_PRIVACY.md §19](../03-security/DATA_PRIVACY.md)).
- **Available options:**
  1. Commission Indian legal counsel draft incorporating approved commercial framework (`GOV-001`–`GOV-006`) and `DATA_PRIVACY.md §19`.
- **Recommended option:** Commission qualified Indian legal counsel draft aligned to approved `GOV-001`–`GOV-006` terms (hybrid tiers, tax-exclusive display, 15-day restricted grace) plus unresolved post-grace/suspension policy (`GOV-005`) once settled prior to `Phase 10` commercial onboarding (`PRC-06-03`). **Confirmation Needed:** Signed institutional ToS template approved by Legal Counsel.
- **Selected decision:** *Pending Indian Legal Counsel review*
- **Rationale:** Contractual liability caps and non-certification disclaimers require qualified legal drafting before pilot or paid agreements execute.
- **Approval authority:** Legal *(Specialist Review Mandatory)*
- **Documents affected:** [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md), [PILOT_ROLLOUT_PLAN.md](./PILOT_ROLLOUT_PLAN.md), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-06-03`)
- **Implementation dependencies:** `PHASE-10` pilot charter & paid onboarding (`PRC-06-03`); non-blocking for `PHASE-0`–`PHASE-9`.
- **Status:** `PENDING SPECIALIST REVIEW`
- **Approval date:** *Pending*
- **Notes:** Spec Baseline: `Proposed Baseline (Legal Review Required)`.

---

### `GOV-022` — Approve Institutional Data Processing Agreement (DPA) *(Legal Review Required)*
- **Decision ID:** `GOV-022`
- **Decision title:** Draft and approve B2B institutional Data Processing Agreement (DPA)
- **Background and purpose:** Establishes contractual roles (**Data Fiduciary** Institution vs **Data Processor** LabOps, plus direct B2B buyer account boundary), processing only on institutional instructions (`tenant_context`), security safeguards, subprocessor flow-down, breach cooperation, and end-of-contract archival/deletion ([DATA_PRIVACY.md Matrix & §20](../03-security/DATA_PRIVACY.md)).
- **Available options:**
  1. Commission B2B institutional DPA schedule reviewed by Indian counsel under DPDP Act 2023 / Rules 2025.
- **Recommended option:** Prepare technical security & deletion schedules (`SECURITY_SPECIFICATION.md`, `DATA_PRIVACY.md §9–15`) for Indian legal counsel to formalize the B2B DPA prior to ingesting real institutional pilot data (`Phase 10`, `PRC-06-03`). **Confirmation Needed:** Signed Legal Counsel institutional DPA.
- **Selected decision:** *Pending Indian Legal Counsel review*
- **Rationale:** College/university procurement requires legally verified Data Fiduciary vs. Processor boundaries.
- **Approval authority:** Legal *(Specialist Review Mandatory)*
- **Documents affected:** [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md), [PILOT_ROLLOUT_PLAN.md](./PILOT_ROLLOUT_PLAN.md), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-06-03`)
- **Implementation dependencies:** `PHASE-10` real institutional pilot data migration (`PRC-06-03`); non-blocking for `PHASE-0`–`PHASE-9`.
- **Status:** `PENDING SPECIALIST REVIEW`
- **Approval date:** *Pending*
- **Notes:** Spec Baseline: `Proposed Baseline (Legal Review Required)`.

---

### `GOV-023` — Approve Subprocessor Agreements & Register *(Legal Review Required)*
- **Decision ID:** `GOV-023`
- **Decision title:** Execute DPAs and approve contractual Subprocessor Register
- **Background and purpose:** LabOps relies on external infrastructure subprocessors (managed cloud compute/PG/Redis/S3 host, transactional email provider, monitoring/Sentry — [DATA_PRIVACY.md §17](../03-security/DATA_PRIVACY.md)). Must verify DPAs, encryption, and India-region data residency guarantees per selected vendor (`GOV-026`–`GOV-029`).
- **Available options:**
  1. Review and execute DPAs for each contracted vendor (`GOV-026`–`GOV-029`) and publish the Subprocessor Register.
- **Recommended option:** Enforce strict India residency & provider-neutral abstraction during engineering builds (`GOV-026`–`GOV-029`), and require Legal Counsel review & execution of vendor DPAs before deploying non-synthetic institutional data (`Phase 10`, `PRC-06-03`, `PRC-17-01`). **Confirmation Needed:** Executed vendor DPAs + Legal-approved Subprocessor Register.
- **Selected decision:** *Pending Indian Legal Counsel review & concrete vendor contracting (`GOV-026`–`GOV-029`)*
- **Rationale:** Contractual subprocessor authorization requires concrete vendor agreements verified by counsel.
- **Approval authority:** Legal *(Specialist Review Mandatory)*
- **Documents affected:** [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md) (`§17`), [DEPLOYMENT_ARCHITECTURE.md](../10-deployment/DEPLOYMENT_ARCHITECTURE.md), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md)
- **Implementation dependencies:** Downstream of `GOV-026`–`GOV-029`; blocks `PHASE-10` production launch (`PRC-06-03`, `PRC-17-01`); zero blocker on `PHASE-0`–`PHASE-8`.
- **Status:** `PENDING SPECIALIST REVIEW`
- **Approval date:** *Pending*
- **Notes:** Spec Baseline: `Proposed Baseline (Legal Review Required)`.

---

### `GOV-024` — Approve Student Data & Minor-Consent (`<18`) Provisions *(Legal Review Required)*
- **Decision ID:** `GOV-024`
- **Decision title:** Approve student participant PII scope and verifiable parental/guardian minor-consent (`<18`) contractual clauses
- **Background and purpose:** Polytechnic and first-year college students enrolled in `student_profiles` (project teams, internships) may be under 18 years old. `DATA_PRIVACY.md` minimizes `student_profiles` (no Aadhaar/DOB/bank/address/medical data, zero student logins) while flagging DPDP minor-consent duties under Institutional Data Fiduciary obligations ([DATA_PRIVACY.md Matrix & §2](../03-security/DATA_PRIVACY.md)).
- **Available options:**
  1. Contractual institutional warranty inside Terms/DPA confirming the institution (Data Fiduciary) obtains required guardian notices/consents before entering minor student records, paired with minimized `student_profiles`.
  2. Additional product age-gating or institution attestation UI step per Legal specification.
- **Recommended option:** Keep `student_profiles` strictly PII-minimized and login-free (`ADR-003`), while obtaining Indian Legal Counsel validation on institutional warranty/attestation clauses before onboarding polytechnics or `<18` cohorts (`Phase 10`, `PRC-06-03`). **Confirmation Needed:** Legal Counsel written determination on DPDP `<18` parental consent rules & any required attestation UI workflow.
- **Selected decision:** *Pending Indian Legal Counsel review*
- **Rationale:** Eliminates unnecessary sensitive PII storage in MVP while ensuring legal accountability aligns with DPDP Rules 2025.
- **Approval authority:** Legal *(Specialist Review Mandatory)*
- **Documents affected:** [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md), [RESEARCHOPS_SPECIFICATION.md](../04-modules/RESEARCHOPS_SPECIFICATION.md), [PILOT_ROLLOUT_PLAN.md](./PILOT_ROLLOUT_PLAN.md), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md)
- **Implementation dependencies:** `PHASE-10` polytechnic/first-year pilot data migration (`PRC-06-03`, `US-RES-01`); zero impact on `PHASE-0`.
- **Status:** `PENDING SPECIALIST REVIEW`
- **Approval date:** *Pending*
- **Notes:** Spec Baseline: `Proposed Baseline (Legal Review Required)`.

---

### `GOV-025` — Approve Breach-Notification SLAs *(Legal + Security Review Required)*
- **Decision ID:** `GOV-025`
- **Decision title:** Approve DPDP security-incident & personal data breach notification SLAs and notice templates
- **Background and purpose:** [DATA_PRIVACY.md §16](../03-security/DATA_PRIVACY.md) and [BACKUP_DISASTER_RECOVERY.md §5, §9](../10-deployment/BACKUP_DISASTER_RECOVERY.md) define engineering triage and internal `SEV-1` escalation targets (`<= 15 min` proposed target), while statutory DPB / Data Principal / Fiduciary notification SLAs require Legal + Security confirmation.
- **Available options:**
  1. Confirm internal detection-to-Fiduciary notification SLA and standardized breach notice format per DPDP Rules 2025.
- **Recommended option:** Wire internal SRE incident triage runbooks, immutable audit trails, and `SEV-1` paging cleanly (`BACKUP_DISASTER_RECOVERY.md §5, §9`), and obtain joint Legal + Security sign-off on binding contractual & DPDP notification SLAs before external launch (`Phase 10`, `PRC-06-03`). **Confirmation Needed:** Joint Legal + Security approval of statutory notification windows and notice templates.
- **Selected decision:** *Pending Legal + Security joint determination*
- **Rationale:** Contractual breach SLAs carry regulatory consequences and must not be fabricated by engineering.
- **Approval authority:** Legal + Security *(Specialist Review Mandatory)*
- **Documents affected:** [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md) (`§16`), [BACKUP_DISASTER_RECOVERY.md](../10-deployment/BACKUP_DISASTER_RECOVERY.md) (`§5, §9`), [RELEASE_MANAGEMENT.md](./RELEASE_MANAGEMENT.md) (`§7`)
- **Implementation dependencies:** `PHASE-10` incident runbooks & DPA schedules (`PRC-06-03`, `PRC-20-01`); zero blocker on `PHASE-0`–`PHASE-8`.
- **Status:** `PENDING SPECIALIST REVIEW`
- **Approval date:** *Pending*
- **Notes:** Spec Baseline: `Proposed Baseline (Legal + Security Review)`.

---

## 7. Section 5 — Infrastructure, Engineering & Phase-4 Architecture Decisions (`GOV-026` – `GOV-037`)

### `GOV-026` — Cloud / PaaS Provider *(Architecture Approved; Vendor Procurement Pending)*
- **Decision ID:** `GOV-026`
- **Decision title:** Select managed cloud hosting pattern and approve cloud vendor procurement
- **Background and purpose:** [Master PRD Sec 19.3](../labops-master-prd-architecture.md#L1731) prohibits sleeping/ephemeral free tiers lacking PITR and persistence guarantees. [DEPLOYMENT_ARCHITECTURE.md §4](../10-deployment/DEPLOYMENT_ARCHITECTURE.md) contrasts Option A (Managed Cloud Containers + Managed PG/Redis/S3), Option B (Developer PaaS), and Option C (Managed Kubernetes).
- **Available options:** *(per `DEPLOYMENT_ARCHITECTURE.md §4`)*
  1. **Option A — Managed Cloud Containers + Managed PG 16 / Redis / S3 in India Region** *(Recommended P0 pattern)*.
  2. **Option B — Developer PaaS + Managed PG/Redis + S3** *(requires verifying private VPC, PgBouncer, and non-`BYPASSRLS` role support)*.
  3. **Option C — Managed Kubernetes (EKS/GKE)** *(unnecessary operational overhead for MVP)*.
- **Recommended option:** Adopt **Option A** architecture pattern (`Managed Cloud Containers + Managed PostgreSQL 16 w/ btree_gist, PITR & non-BYPASSRLS roles + Managed TLS Redis + Private S3-compatible bucket`); reference commercial vendor (`AWS`, `PROPOSED — VALIDATION REQUIRED`) remains open pending pre-Phase-9 cost approval & `GOV-023` Legal DPA review.
- **Selected decision:** **`PARTIAL APPROVAL` *(Architecture Pattern Adopted `2026-11-27`; Concrete Vendor Selection Preserved `PENDING`)*:**
  - **Adopted Pattern (`2026-11-27`):** **Option A** containerized modular monolith + Managed PG 16 + Managed Redis + Private S3; keep codebase 100% vendor-neutral (`ENVIRONMENT_CONFIGURATION.md` uses standard `DATABASE_*`, `REDIS_URL`, `S3_*` settings; local dev uses Dockerized PG 16 + Redis + MinIO).
  - **Preserved Pending Item (`PROPOSED — VALIDATION REQUIRED`):** Exact commercial vendor selection/account purchase (e.g., `AWS` vs alternative India-region managed cloud) requires budget comparison and `GOV-023` Legal DPA execution before `Phase 9` staging / `Phase 10` provisioning.
- **Rationale:** Rejects overengineered K8s (`Option C`) and fragile free PaaS (`Master PRD Sec 19.3`), guarantees full PostgreSQL non-`BYPASSRLS` + `btree_gist` compatibility, and keeps Phase 0–8 vendor-agnostic without fabricating commercial procurement commitments.
- **Approval authority:** Product Owner + Tech Lead *(Pattern authorized `2026-11-27`; vendor contract pending)*
- **Documents affected:** [DEPLOYMENT_ARCHITECTURE.md](../10-deployment/DEPLOYMENT_ARCHITECTURE.md), [ENVIRONMENT_CONFIGURATION.md](../10-deployment/ENVIRONMENT_CONFIGURATION.md), [BACKUP_DISASTER_RECOVERY.md](../10-deployment/BACKUP_DISASTER_RECOVERY.md), [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md) (`GOV-023`), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-17-01`)
- **Implementation dependencies:** `PHASE-0` local dev container parity (`postgres:16`, `redis:7`, `minio`); concrete cloud contract & `GOV-023` DPA remain required before `PHASE-9` staging / `PHASE-10` production (`PRC-17-01` stays `BLOCKED`).
- **Status:** `PENDING`
- **Approval date:** *Partial architecture adoption `2026-11-27`; commercial vendor contract pending*
- **Notes:** Spec Baseline: `Partial PO Approval (Vendor Procurement Pending)`. Code stays provider-neutral (`RELEASE_MANAGEMENT.md`).

---

### `GOV-027` — India Deployment Region and Availability Zones *(Policy Approved; Exact Zone Pending Vendor)*
- **Decision ID:** `GOV-027`
- **Decision title:** Select primary India deployment region, Multi-AZ availability zones, and optional secondary DR India zone
- **Background and purpose:** [Master PRD Sec 24](../labops-master-prd-architecture.md#L1907) & [DEPLOYMENT_ARCHITECTURE.md §1, §4](../10-deployment/DEPLOYMENT_ARCHITECTURE.md) prioritize India cloud regions for institutional latency, DPDP posture, and cross-region backup copy feasibility ([BACKUP_DISASTER_RECOVERY.md §2–3](../10-deployment/BACKUP_DISASTER_RECOVERY.md)).
- **Available options:**
  1. Primary India-located Multi-AZ region (exact provider zone ID dependent on `GOV-026`, e.g., Mumbai `ap-south-1` `PROPOSED — VALIDATION REQUIRED`) + optional secondary Indian region DB snapshot / S3 replication zone.
- **Recommended option:** Mandate **India-only data residency** with Multi-AZ HA primary + secondary Indian zone cross-region backup replication; finalize exact cloud region IDs alongside `GOV-026` vendor selection (`PROPOSED — VALIDATION REQUIRED`).
- **Selected decision:** **`PARTIAL APPROVAL` *(India-Only Multi-AZ Residency Policy Adopted `2026-11-27`; Exact Region IDs `PENDING` `GOV-026`)*:**
  - Require production PostgreSQL, Redis, and S3 object storage (`BlockAllPublicAccess = True`) strictly inside an Indian cloud region with Multi-AZ failover (`DEPLOYMENT_ARCHITECTURE.md §1`).
  - Final region identifiers (`ap-south-1` / secondary Indian DR zone, `PROPOSED — VALIDATION REQUIRED`) lock once `GOV-026` commercial provider is contracted.
- **Rationale:** Locks DPDP India data-residency architecture cleanly without locking a specific cloud vendor's zone SKU before procurement.
- **Approval authority:** Infrastructure Owner / Product Owner *(Residency policy `2026-11-27`; exact zone pending `GOV-026`)*
- **Documents affected:** [DEPLOYMENT_ARCHITECTURE.md](../10-deployment/DEPLOYMENT_ARCHITECTURE.md), [ENVIRONMENT_CONFIGURATION.md](../10-deployment/ENVIRONMENT_CONFIGURATION.md) (`S3_REGION`), [BACKUP_DISASTER_RECOVERY.md](../10-deployment/BACKUP_DISASTER_RECOVERY.md)
- **Implementation dependencies:** Dependent on `GOV-026`; blocks `PHASE-9` staging cloud provisioning & `PHASE-10` (`PRC-17-01`); zero impact on `PHASE-0`–`PHASE-8`.
- **Status:** `PENDING`
- **Approval date:** *Partial policy adoption `2026-11-27`; exact region ID pending `GOV-026`*
- **Notes:** Spec Baseline: `Partial Approval (Region ID Pending Vendor)`.

---

### `GOV-028` — Transactional Email Provider *(Abstraction Approved; Vendor Selection Pending)*
- **Decision ID:** `GOV-028`
- **Decision title:** Select transactional email (SMTP / API) provider
- **Background and purpose:** Delivers invite tokens (`/accept-invite`), password resets (`30m` tokens), MFA alerts, billing invoices, and scheduled Celery `notifications` alerts with proper `SPF` / `DKIM` / `DMARC` reputation ([DEPLOYMENT_ARCHITECTURE.md §3](../10-deployment/DEPLOYMENT_ARCHITECTURE.md), [NOTIFICATION_SPECIFICATION.md](../06-business/NOTIFICATION_SPECIFICATION.md)).
- **Available options:**
  1. Provider-neutral Django `EMAIL_BACKEND` abstraction over managed SMTP/API transactional vendor supporting dedicated `SPF`/`DKIM`/`DMARC`, bounce tracking, and DPDP DPA (`GOV-023`) (`e.g., India-region SES / Postmark / Resend` evaluated prior to Phase 9 — **`PROPOSED — VALIDATION REQUIRED`**).
- **Recommended option:** Implement provider-neutral Django `EMAIL_BACKEND` + console/Mailpit local dev backend cleanly in Phase 0–3, and finalize specific paid SMTP/API vendor alongside `GOV-023` Legal DPA before Phase 9 staging verification.
- **Selected decision:** **`PARTIAL APPROVAL` *(Provider-Neutral Email Architecture Adopted `2026-11-27`; Vendor Selection `PENDING`)*:**
  - **Adopted (`2026-11-27`):** Standard Django `EMAIL_*` SMTP/API config + Celery `notifications` queue; `SPF`/`DKIM`/`DMARC` mandatory prior to external mail; local dev uses console/local SMTP catcher (`ENVIRONMENT_CONFIGURATION.md`).
  - **Preserved Pending (`PROPOSED — VALIDATION REQUIRED`):** Specific commercial email vendor selection and `GOV-023` Legal DPA execution before `Phase 9`/`10`.
- **Rationale:** Zero code lock-in across transactional providers while preventing unvetted email vendor contracts before launch.
- **Approval authority:** Tech Lead *(Architecture `2026-11-27`; vendor contract + `GOV-023` DPA pending)*
- **Documents affected:** [DEPLOYMENT_ARCHITECTURE.md](../10-deployment/DEPLOYMENT_ARCHITECTURE.md), [ENVIRONMENT_CONFIGURATION.md](../10-deployment/ENVIRONMENT_CONFIGURATION.md) (`EMAIL_*`), [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md) (`GOV-023`)
- **Implementation dependencies:** `PHASE-9` staging deliverability verification, `PHASE-10` production onboarding (`PRC-17-01`); zero blocker on `PHASE-0`–`PHASE-8`.
- **Status:** `PENDING`
- **Approval date:** *Partial architecture adoption `2026-11-27`; vendor selection pending*
- **Notes:** Spec Baseline: `Partial Approval (Vendor Selection Pending)`.

---

### `GOV-029` — Monitoring and APM Provider *(Telemetry Pattern Approved; Commercial Plan Pending)*
- **Decision ID:** `GOV-029`
- **Decision title:** Select error tracking, uptime probing, structured log aggregation, and APM provider
- **Background and purpose:** Docs specify Sentry-style PII-scrubbed error tracking (`send_default_pii = False`), centralized JSON log correlation (`X-Request-ID`), and `/health/live/` + `/health/ready/` uptime probes ([DEPLOYMENT_ARCHITECTURE.md §3](../10-deployment/DEPLOYMENT_ARCHITECTURE.md), [ENVIRONMENT_CONFIGURATION.md §1.4](../10-deployment/ENVIRONMENT_CONFIGURATION.md)).
- **Available options:**
  1. Managed Sentry SDK (`send_default_pii = False`, scrubbed headers/cookies) + stdout structured JSON logs + external `/health/live/` & `/health/ready/` uptime probing (`commercial vendor tier & data residency / GOV-023 DPA evaluation pending`).
  2. Self-hosted error/OpenTelemetry stack.
- **Recommended option:** Adopt Option 1 technical instrumentation pattern (`Sentry SDK` gated cleanly on optional `SENTRY_DSN` + stdout structured JSON logging + `/health/live/` & `/health/ready/`), preserving Sentry SaaS commercial plan selection & `GOV-023` Legal DPA review as **`PROPOSED — VALIDATION REQUIRED`** until Phase 9.
- **Selected decision:** **`PARTIAL APPROVAL` *(Observability Architecture Adopted `2026-11-27`; Commercial Plan & DPA `PENDING`)*:**
  - **Adopted (`2026-11-27`):** `SENTRY_DSN` optional hook (`send_default_pii = False`, redacted headers/tokens), structured stdout JSON logs correlated by `X-Request-ID`, and unauthenticated non-sensitive `/health/live/` + `/health/ready/` probes built from `PHASE-0`.
  - **Preserved Pending (`PROPOSED — VALIDATION REQUIRED`):** Commercial Sentry plan / hosting region selection and `GOV-023` Legal DPA execution before `Phase 9`/`10`.
- **Rationale:** Aligns directly with `Master PRD Sec 8.2` & `ENV_CONFIG`, builds safely with empty `SENTRY_DSN` locally in Phase 0, and defers paid SaaS commitments + subprocessor DPAs honestly.
- **Approval authority:** Tech Lead *(Instrumentation `2026-11-27`; commercial plan + `GOV-023` DPA pending)*
- **Documents affected:** [DEPLOYMENT_ARCHITECTURE.md](../10-deployment/DEPLOYMENT_ARCHITECTURE.md), [ENVIRONMENT_CONFIGURATION.md](../10-deployment/ENVIRONMENT_CONFIGURATION.md), [BACKUP_DISASTER_RECOVERY.md](../10-deployment/BACKUP_DISASTER_RECOVERY.md) (`§9`), [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md) (`GOV-023`)
- **Implementation dependencies:** `PHASE-0` health probes & structured JSON logger; `PHASE-9`/`PHASE-10` commercial APM subscription & DPA (`PRC-17-01`, `PRC-20-01`).
- **Status:** `PENDING`
- **Approval date:** *Partial instrumentation adoption `2026-11-27`; commercial plan & DPA pending*
- **Notes:** Spec Baseline: `Partial Approval (Plan/DPA Pending)`.

---

### `GOV-030` — Production RPO and RTO Targets *(Engineering Targets Adopted; SLAs Pending Phase 9 DR Drills)*
- **Decision ID:** `GOV-030`
- **Decision title:** Approve continuous PITR architecture & internal DR drill targets (`RPO <= 5–15m` / `RTO <= 2–4h` `PROPOSED — VALIDATION REQUIRED`)
- **Background and purpose:** [BACKUP_DISASTER_RECOVERY.md §1](../10-deployment/BACKUP_DISASTER_RECOVERY.md) defines initial recovery targets requiring cloud vendor parity and empirical restore drill timing before any customer SLA commitment can exist.
- **Available options:**
  1. Adopt continuous WAL PITR + S3 versioning + mandatory pre-launch/monthly DR restore drills (`§8`) targeting internal engineering objectives of PostgreSQL RPO `<= 5–15 minutes`, platform RTO `<= 2–4 hours`, S3 RPO near-zero / RTO `<= 2 hours` (**strictly `PROPOSED — VALIDATION REQUIRED`, not contractual SLA guarantees**).
  2. Adjust numeric recovery commitments after Phase 9 staging DR drills and `GOV-026` infra tier pricing review.
- **Recommended option:** Option 1 — implement WAL PITR + versioned S3 + single-tenant recovery SOP cleanly without fabricating customer RPO/RTO SLA guarantees before measured Phase 9 DR drills (`PRC-19-01`, `PRC-19-02`).
- **Selected decision:** **`PARTIAL APPROVAL` *(DR Mechanism & Internal Test Targets Adopted `2026-11-27`; SLA Commitments `PENDING` Phase 9 Verification)*:**
  - **Adopted Mechanism (`2026-11-27`):** Continuous PostgreSQL WAL PITR + S3 Object Versioning + DB/S3 skew reconciliation + mandatory staging DR restore drill prior to launch and monthly thereafter.
  - **Preserved Provisional Status (`PROPOSED — VALIDATION REQUIRED`):** RPO `<= 5–15 minutes` and RTO `<= 2–4 hours` (and S3 RTO `<= 2 hours`) are internal engineering drill targets **NOT guaranteed customer SLAs** until measured in `PHASE-9` Staging DR Drill (`PRC-19-02`) under contracted `GOV-026` infra (`PRC-19-01` stays `BLOCKED` until validated).
- **Rationale:** Strictly complies with Governance Rule 3C prohibiting fabricated RPO/RTO guarantees before verified restore measurements exist.
- **Approval authority:** Infrastructure Owner / Product Owner *(Mechanism `2026-11-27`; SLA guarantee pending Phase 9 drill)*
- **Documents affected:** [BACKUP_DISASTER_RECOVERY.md](../10-deployment/BACKUP_DISASTER_RECOVERY.md), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-19-01`, `PRC-19-02`), [PILOT_ROLLOUT_PLAN.md](./PILOT_ROLLOUT_PLAN.md)
- **Implementation dependencies:** `PHASE-9` DR restore drill measurement & `PHASE-10` SLA sign-off (`PRC-19-01`, `PRC-19-02`, `US-OPS-03`).
- **Status:** `PENDING`
- **Approval date:** *Partial DR mechanism adoption `2026-11-27`; SLA guarantees pending Phase 9 DR verification*
- **Notes:** Spec Baseline: `Partial Approval (Phase 9 DR Drill Required)`. Zero RPO/RTO SLA guarantees claimed prior to empirical drill evidence.

---

### `GOV-031` — Backup Retention Windows *(Engineering Baseline Adopted; Vault & Legal Alignment Pending)*
- **Decision ID:** `GOV-031`
- **Decision title:** Approve automated database snapshot, WAL archive, monthly archival, and S3 object version retention windows
- **Background and purpose:** [BACKUP_DISASTER_RECOVERY.md §1](../10-deployment/BACKUP_DISASTER_RECOVERY.md) proposes `30–35 days` daily snapshot + WAL PITR retention and `12 months` monthly archival snapshots, interacting with cloud vault costs (`GOV-026`) and DPDP erasure aging ([DATA_PRIVACY.md §14](../03-security/DATA_PRIVACY.md)).
- **Available options:**
  1. Adopt immutable off-app backup vault architecture targeting **`30–35 days`** rolling daily snapshots + WAL PITR and **`12 months`** monthly archival snapshots (`PROPOSED — VALIDATION REQUIRED`).
  2. Adjust archival window once Legal (`GOV-020`/`GOV-022`) & CA (`GOV-008`) confirm statutory/DPDP limits and `GOV-026` pricing is known.
- **Recommended option:** Option 1 — implement backup-isolation IAM rules (`labops_app` cannot mutate/delete backups) cleanly while keeping `30–35 days` / `12 months` labeled **`PROPOSED — VALIDATION REQUIRED`** until cloud vault sizing (`GOV-026`) and DPDP erasure aging review (`GOV-022`) conclude.
- **Selected decision:** **`PARTIAL APPROVAL` *(Backup Isolation & Schedule Pattern Adopted `2026-11-27`; Final Windows `PENDING` Legal/Cost Alignment)*:**
  - **Adopted (`2026-11-27`):** KMS-encrypted automated daily snapshots + continuous WAL + S3 versioning isolated from runtime web/worker IAM credentials (`BACKUP_DISASTER_RECOVERY.md §2`).
  - **Preserved Provisional Status (`PROPOSED — VALIDATION REQUIRED`):** Specific `30–35 days` rolling & `12 months` monthly archive durations require pre-Phase-9 `GOV-026` cloud cost confirmation and Legal/CA DPDP alignment (`GOV-008`, `GOV-022`).
- **Rationale:** Enforces backup security immediately while avoiding premature binding storage/DPDP retention commitments.
- **Approval authority:** Infrastructure Owner *(with Legal awareness per `DATA_PRIVACY.md §14`)*
- **Documents affected:** [BACKUP_DISASTER_RECOVERY.md](../10-deployment/BACKUP_DISASTER_RECOVERY.md), [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md) (`§14`), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-19-01`)
- **Implementation dependencies:** `PHASE-9` backup policy IaC setup & `PHASE-10` (`PRC-19-01`, `US-OPS-03`).
- **Status:** `PENDING`
- **Approval date:** *Partial backup-isolation adoption `2026-11-27`; final retention windows pending cost & DPDP alignment*
- **Notes:** Spec Baseline: `Partial Approval (Cost & DPDP Alignment Pending)`.

---

### `GOV-032` — Testing Tools and Frameworks *(Approved)*
- **Decision ID:** `GOV-032`
- **Decision title:** Approve automated backend, frontend, contract, and E2E testing frameworks
- **Background and purpose:** [TESTING_STRATEGY.md §1–3, §9–10](../09-quality/TESTING_STRATEGY.md) proposes specific open-source test runners on top of locked Django/Next.js/PostgreSQL stack choices (`Master PRD Sec 8.2`).
- **Available options:**
  1. Adopt documented `PROPOSED` stack: Backend `pytest`, `pytest-django`, `factory_boy`, `freezegun`, `hypothesis`, `drf-spectacular --validate`; Frontend `Vitest`, `React Testing Library`, `MSW`, `Playwright` + `@axe-core/playwright`; mandatory real PostgreSQL 16 (never SQLite) for DB/RLS tests.
  2. Substitute alternative runners.
- **Recommended option:** Option 1 (`TESTING_STRATEGY.md §2–3`).
- **Selected decision:** **`APPROVED` (`2026-11-27`):** Adopt full documented testing toolchain:
  - **Backend:** `pytest`, `pytest-django`, `factory_boy`, `freezegun`, `hypothesis`, `drf-spectacular --validate`.
  - **Frontend & E2E/A11y:** `Vitest`, `React Testing Library`, `MSW`, `Playwright`, `@axe-core/playwright`.
  - **Mandatory DB Engine Rule:** Real PostgreSQL 16 under non-superuser `labops_app` (`rolbypassrls = false`); SQLite permanently prohibited for PostgreSQL/RLS verification.
- **Rationale:** Industry-standard Python/TypeScript tooling matching async Django/Next.js workflows and real PostgreSQL RLS concurrency testing cleanly from `PHASE-0`.
- **Approval authority:** Tech Lead / Product Owner *(Approved under 2026-11-27 authorization)*
- **Documents affected:** [TESTING_STRATEGY.md](../09-quality/TESTING_STRATEGY.md), [DEVELOPMENT_GUIDELINES.md](./DEVELOPMENT_GUIDELINES.md), [CODING_STANDARDS.md](./CODING_STANDARDS.md), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-02-03`)
- **Implementation dependencies:** Unblocks `PHASE-0` test harness & CI pipeline immediately (`PRC-02-03`).
- **Status:** `APPROVED`
- **Approval date:** `2026-11-27`
- **Notes:** Active engineering baseline for `PHASE-0`–`PHASE-10`.

---

### `GOV-033` — Frontend Data-Fetching Library (`TanStack Query` Approved)
- **Decision ID:** `GOV-033`
- **Decision title:** Approve frontend server-state & cache synchronization library (`TanStack Query`)
- **Background and purpose:** [FRONTEND_ARCHITECTURE.md §4](../07-frontend/FRONTEND_ARCHITECTURE.md#L139) designates `TanStack Query` (`React Query`) for tenant-namespaced caching (`['t', tenantId, ...]`), dashboard invalidation, and clean `queryClient.clear()` on workspace switch.
- **Available options:**
  1. Adopt **`TanStack Query`** per `FRONTEND_ARCHITECTURE.md §4` (with strict prohibition on optimistic updates for bookings/stock/billing/state transitions).
  2. Alternative fetching library (`SWR` / native hooks).
- **Recommended option:** Option 1 (`TanStack Query`).
- **Selected decision:** **`APPROVED` (`2026-11-27`):** Adopt **`@tanstack/react-query`** (`TanStack Query`) with mandatory tenant-namespaced query keys (`['t', tenantId, ...]`), `queryClient.clear()` + `router.refresh()` on workspace switch, and zero optimistic mutations on quotas, bookings, stock, billing, or workflows.
- **Rationale:** Guarantees deterministic cross-tenant UI cache purging alongside App Router Server Component SSR cookie forwarding.
- **Approval authority:** Tech Lead / Product Owner *(Approved under 2026-11-27 authorization)*
- **Documents affected:** [FRONTEND_ARCHITECTURE.md](../07-frontend/FRONTEND_ARCHITECTURE.md), [DEVELOPMENT_GUIDELINES.md](./DEVELOPMENT_GUIDELINES.md), [CODING_STANDARDS.md](./CODING_STANDARDS.md), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-02-03`)
- **Implementation dependencies:** Unblocks `PHASE-0` frontend provider setup and `PHASE-2` `WorkspaceSwitcher` (`US-TNT-02`, `PRC-02-03`).
- **Status:** `APPROVED`
- **Approval date:** `2026-11-27`
- **Notes:** Active engineering baseline.

---

### `GOV-034` — Linting, Dependency-Boundary, Security-Scan & Load-Testing Tools *(Approved)*
- **Decision ID:** `GOV-034`
- **Decision title:** Approve static linting, typing, module DAG boundary, secret/vuln scanning, and load-testing tools (`k6` selected)
- **Background and purpose:** [TESTING_STRATEGY.md §10](../09-quality/TESTING_STRATEGY.md), [PERFORMANCE_REQUIREMENTS.md §7](../09-quality/PERFORMANCE_REQUIREMENTS.md), and [CODING_STANDARDS.md](./CODING_STANDARDS.md) establish static quality/security gates and leave choice between `k6` and `Locust` for load testing.
- **Available options:**
  1. Adopt `ruff`, `mypy`, `import-linter`, `eslint`, `prettier`, `tsc --noEmit`, `bandit`, `pip-audit`, `npm audit`, `gitleaks`, `oasdiff`, and **`k6`** for load/stress/soak testing.
  2. Substitute `pyright` or `Locust`.
- **Recommended option:** Option 1 (including selecting **`k6`** cleanly for lightweight scripted HTTP/load CI execution).
- **Selected decision:** **`APPROVED` (`2026-11-27`):** Adopt:
  - **Backend Static & DAG:** `ruff` (format + check), `mypy` (strict service typing), `import-linter` (enforcing `MODULE_DEPENDENCIES.md` acyclic DAG).
  - **Frontend Static:** `eslint`, `prettier`, `tsc --noEmit`.
  - **Security & API Diff:** `bandit`, `pip-audit`, `npm audit`, `gitleaks`, `oasdiff`.
  - **Load / Stress / Soak Tool:** **`k6`** (resolved cleanly for Phase 9 scripting per `PERFORMANCE_REQUIREMENTS.md §7`).
- **Rationale:** Zero-ambiguity CI gates enforce `Layer 4 -> 0` modular monolith boundaries from Phase 0 onward, while `k6` keeps Phase 9 contention/burst scripting deterministic and fast in CI.
- **Approval authority:** Tech Lead / Product Owner *(Approved under 2026-11-27 authorization)*
- **Documents affected:** [TESTING_STRATEGY.md](../09-quality/TESTING_STRATEGY.md), [PERFORMANCE_REQUIREMENTS.md](../09-quality/PERFORMANCE_REQUIREMENTS.md), [DEVELOPMENT_GUIDELINES.md](./DEVELOPMENT_GUIDELINES.md), [CODING_STANDARDS.md](./CODING_STANDARDS.md), [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-02-03`)
- **Implementation dependencies:** Unblocks `PHASE-0` `pyproject.toml`, `.importlinter`, `.eslintrc`, and GitHub Actions CI immediately (`PRC-02-03`); unlocks `PHASE-9` `k6` script design.
- **Status:** `APPROVED`
- **Approval date:** `2026-11-27`
- **Notes:** Resolves open `k6` vs `Locust` choice in favor of **`k6`**.

---

### `GOV-035` — `UUIDv7` & Trigger-Based Immutability Implementation Defaults *(Approved)*
- **Decision ID:** `GOV-035`
- **Decision title:** Approve Python-generated `UUIDv7` PKs, trigger-based append-only immutability (`prevent_immutable_mutation()`), optimistic `version` locking columns, and PgBouncer transaction-mode defaults
- **Background and purpose:** [DATABASE_DESIGN.md §5, §13, §17](../02-database/DATABASE_DESIGN.md) and [DATABASE_CONSTRAINTS.md §1, §10–13](../02-database/DATABASE_CONSTRAINTS.md) mark specific PostgreSQL implementation mechanisms as `Proposed Implementation Details`.
- **Available options:**
  1. Adopt all documented `DATABASE_DESIGN` & `DATABASE_CONSTRAINTS` defaults: Python `UUIDv7` PK generator, `REVOKE UPDATE, DELETE` + `prevent_immutable_mutation()` triggers on append-only ledgers, optional `BEFORE DELETE` operational-history check on `assets`, `version INTEGER` optimistic locks on `maintenance_tickets`/`research_projects`, narrow `SECURITY DEFINER` helpers (`auth_get_user_memberships`, `auth_lookup_invitation`, `claim_outbox_batch` owned by `labops_migrator` with `search_path = public, pg_temp`), `billing_invoices` `ISSUED`/`PAID` immutability trigger, and PgBouncer transaction-mode defaults (`DATABASE_CONN_MAX_AGE = 0`, `SET LOCAL`).
  2. Delay or omit triggers/UUIDv7.
- **Recommended option:** Option 1 (`DATABASE_DESIGN.md`, `DATABASE_CONSTRAINTS.md`).
- **Selected decision:** **`APPROVED` (`2026-11-27`):** Adopt all documented SQL/Python defaults under Option 1 across `PHASE-0` core models (`UUID7Field`, `TenantScopedModel`, `tenant_context`) and `PHASE-1`+ DDL migrations.
- **Rationale:** Guarantees B-tree index locality on high-write tables, defense-in-depth ledger immutability, zero PgBouncer GUC bleed across pooled connections, and zero `BYPASSRLS` on `labops_app`.
- **Approval authority:** Tech Lead / Product Owner *(Approved under 2026-11-27 authorization)*
- **Documents affected:** [DATABASE_DESIGN.md](../02-database/DATABASE_DESIGN.md), [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md), [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md), [CODING_STANDARDS.md](./CODING_STANDARDS.md), [DEPLOYMENT_ARCHITECTURE.md](../10-deployment/DEPLOYMENT_ARCHITECTURE.md)
- **Implementation dependencies:** Directly governs `PHASE-0` `apps.core` `UUID7Field`, `TenantScopedModel`, `tenant_context()`, and PostgreSQL role init DDL, plus `PHASE-1` initial migrations (`PRC-03-01`, `PRC-03-02`, `PRC-03-03`).
- **Status:** `APPROVED`
- **Approval date:** `2026-11-27`
- **Notes:** Active engineering baseline cleanly unblocking `PHASE-0` and `PHASE-1` database design.

---

### `GOV-036` — Minimal Foundational `researchops.ResearchProject` Model in Phase-4 *(Approved)*
- **Decision ID:** `GOV-036`
- **Decision title:** Create minimal foundational `researchops.ResearchProject` model during Phase 4 solely for LabOps referential integrity
- **Status:** `APPROVED`
- **Approval date:** `2026-12-01`
- **Decision statement:** During `PHASE-4` (`LabOps MVP`), create a minimal foundational `researchops.ResearchProject` model inside `apps/researchops` solely to satisfy PostgreSQL composite foreign-key referential integrity (`(tenant_id, id)`) for `bookings.research_project_id` and `stock_transactions.research_project_id` (`DATA_DICTIONARY.md §4.19, §4.23`; `ADR-010`). Scope covers only the minimal model and required database columns, tenant-scoped identity (`tenant_id`, `(tenant_id, id)` unique constraint, `(tenant_id, project_code)` uniqueness, department/campus hierarchy linkage), Tier-3 `FORCE ROW LEVEL SECURITY` and reversible migration support under `labops_migrator`, and minimal read-only selector/validation interfaces required by `apps/labops` (preserving `.importlinter` acyclic `Layer 2A -> Layer 2B` boundaries).
- **Rationale:** `IMPLEMENTATION_ROADMAP.md` (`L172`) left open whether `research_projects` composite FKs land at Phase-4 startup or wait for Phase 5/7. Establishing the minimal `ResearchProject` table and read-only selector contract at Phase-4 start delivers end-to-end PostgreSQL composite-FK integrity from day one without retrofitting migrations later or conflating Phase-5 feature scope.
- **Implementation implications:**
  - `PHASE-4` (`M4.1`/`M4.2`) adds minimal `researchops.ResearchProject` migration with Tier-3 `FORCE RLS`, composite uniqueness `(tenant_id, id)`, and read-only selector function in `apps/researchops/selectors.py` (or `services.py` thin lookup) so `bookings` and `stock_transactions` enforce `(tenant_id, research_project_id)` composite FKs cleanly in PostgreSQL 16.
  - `.importlinter` remains strictly `apps.labops -> apps.researchops` (unidirectional; `apps.researchops` never imports `apps.labops` or `apps.industryops`).
- **Explicit exclusions:**
  - **No** ResearchOps workflows (proposals, review, approvals, milestone automation, funding ledgers, publication/patent verification).
  - **No** ResearchOps UI routes (`/researchops/*`), forms, or research dashboards.
  - **No** faculty profile (`faculty_profiles`), student profile (`student_profiles`), guide (`project_guides`), or research team (`research_project_members`) lifecycle implementation.
  - **No** broader ResearchOps functionality (`PHASE-5` remains a later, separately authorized phase).
- **Related documents:** [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md), [MODULE_DEPENDENCIES.md](../01-architecture/MODULE_DEPENDENCIES.md), [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) (`§4.19`, `§4.23`, `§5.3`), [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-010`), [PHASE_4_READINESS_ASSESSMENT.md](./PHASE_4_READINESS_ASSESSMENT.md)

---

### `GOV-037` — Split LabOps Dashboard Delivery Across Phase-4 Basic Operational Summary & Phase-8 Advanced Analytics *(Approved)*
- **Decision ID:** `GOV-037`
- **Decision title:** Split dashboard delivery between Phase-4 Basic Operational Dashboard (`AC-LAB-10`) and Phase-8 Advanced Analytics
- **Status:** `APPROVED`
- **Approval date:** `2026-12-01`
- **Decision statement:** Split LabOps dashboard delivery cleanly across two phases:
  1. **Phase 4 (`LabOps MVP` — Basic Operational Dashboard):** Deliver the basic scoped LabOps operational summary endpoint (`GET /api/v1/labops/dashboard/`) and operational summary cards resolving **`AC-LAB-10`** using [LABOPS_SPECIFICATION.md §3.8](../04-modules/LABOPS_SPECIFICATION.md#L135-L155) as the authoritative metric baseline (`Total Assets`, `Active Assets`, `Assets Under Maintenance`, `Maintenance Requests (Open / Pending)`, `Overdue Calibration`, `Upcoming Calibration (Next 30 Days)`, `Low-Stock Inventory`, `Current / Active Bookings`, `Pending Booking Approvals`, `Asset Utilization (%)`, `Maintenance Expenditure (Period)`).
  2. **Phase 8 (`Analytics and Reporting` — Advanced Analytics):** Retains historical time-series trends (`/api/v1/analytics/trends/`), unified cross-module analytics (`/api/v1/analytics/dashboard/`), advanced multi-dimensional utilization analysis and rate metrics across the **`38`-metric platform analytics dictionary** ([ANALYTICS_REPORTING_SPECIFICATION.md §4.1–§4.4](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md): `6` Unified + **`12` LabOps KPIs** + `11` ResearchOps KPIs + `9` IndustryOps KPIs = `38` platform metrics, where `§4.2`'s `12` LabOps KPIs add `Avg Maintenance Resolution Time (Hrs)` and `Booking Cancellation Rate (%)` beyond the `11` Phase-4 operational cards in `§3.8` while omitting the operational queue card `Pending Booking Approvals`), advanced interactive Recharts visualizations, and Redis-backed analytics caching with outbox invalidation (`ANALYTICS_REPORTING_SPECIFICATION.md §6`) in `PHASE-8`.
- **Rationale:** Eliminates ambiguity between `IMPLEMENTATION_ROADMAP.md` (which placed full dashboards/Recharts/Redis analytics in `PHASE-8`) and `ACCEPTANCE_CRITERIA.md` `AC-LAB-10` / `LABOPS_SPECIFICATION.md §3.8` without pulling heavy Phase-8 analytics architecture prematurely into `PHASE-4`.
- **Implementation implications:**
  - Phase 4 (`M4.7`) implements scoped operational summary cards/endpoint over live indexed PostgreSQL queries inside `tenant_context` + `ScopeResolver`, using `LABOPS_SPECIFICATION.md §3.8` definitions and configurable daily open-hours (`GOV-013`, kept parameterized while `GOV-013` remains `PENDING`).
  - Phase 8 upgrades analytics with unified multi-module aggregations, time-series trends, Redis caching (`labops:v1:t:{tid}:analytics:*`) with outbox invalidation, full Recharts dashboards, and CSV/XLSX/PDF report packages.
- **Explicit exclusions:**
  - **Do NOT** move Phase-8 historical trends, cross-module unified dashboard, `38`-metric analytics engine, advanced visualizations, Redis analytics cache invalidation, or digest reporting into Phase 4.
- **Related documents:** [LABOPS_SPECIFICATION.md](../04-modules/LABOPS_SPECIFICATION.md) (`§2`, `§3.8`), [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md) (`AC-LAB-10`), [ANALYTICS_REPORTING_SPECIFICATION.md](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md) (`§2`, `§3`, `§4.2`), [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md), [PHASE_4_READINESS_ASSESSMENT.md](./PHASE_4_READINESS_ASSESSMENT.md)

---

### `GOV-038` — Mandatory Maker-Checker Governance for Stock Adjustments *(Approved — Option B)*
- **Decision ID:** `GOV-038`
- **Decision title:** Enforce mandatory dual-actor maker-checker separation on inventory stock adjustment decisions
- **Status:** `APPROVED` *(PR #3 Owner Direction — Option B)*
- **Approval date:** `2026-12-05`
- **Decision statement:** A `PENDING` `stock_adjustments` request MUST NOT be approved or rejected by the same `Membership` that created it (`requested_by_membership_id`). Approval or rejection requires a distinct active peer `Membership` (`User.status = ACTIVE`, `Membership.status = ACTIVE`) holding `labops.inventory.adjust` and store `ScopeResolver` access. Enforced at both the backend domain service boundary (`decide_stock_adjustment`, raising `403 PermissionDeniedDomainError`), PostgreSQL `CHECK` constraint `chk_stock_adj_distinct_approver` (`approved_by_membership_id IS NULL OR approved_by_membership_id <> requested_by_membership_id`), and UI decision controls.
- **Rationale:** Prevents unilateral shrinkage write-offs or phantom stock inflation by any single custodian/manager, establishing verifiable two-person financial and inventory integrity.
- **Related documents:** [LABOPS_SPECIFICATION.md](../04-modules/LABOPS_SPECIFICATION.md), [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md), [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md), [API_SPECIFICATION.md](../05-api/API_SPECIFICATION.md), [BUSINESS_LOGIC_SPECIFICATION.md](../06-business/BUSINESS_LOGIC_SPECIFICATION.md)

---

## 8. Governance Resolution Summary (`2026-11-27` / `2026-12-01` / `2026-12-05` / `2026-12-29`)

### A. Final Classification Tally (`38 / 38` Tracked Decisions)
1. **`APPROVED` (`15`):** `GOV-001`, `GOV-002`, `GOV-004` *(`2026-11-27` separation + **`2026-12-29` `G4-Q1`/`G4-Q2`/`G4-Q3`/`G4-Q6`/`G4-Q7`**)*, `GOV-005`, `GOV-009`, `GOV-010`, `GOV-011`, `GOV-014`, `GOV-032`, `GOV-033`, `GOV-034`, `GOV-035`, **`GOV-036` (`2026-12-01`)**, **`GOV-037` (`2026-12-01`)**, **`GOV-038` (`2026-12-05`)** *(where `GOV-001`, `002`, `004` [`G4-Q4`/`G4-Q5`], and `005` preserve explicit unresolved commercial prices/numeric tier caps/add-on pricing/post-grace sub-decisions as `PENDING`; additionally, `GOV-003`'s non-retired `max_assets` counting rule (`operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')`) is **`APPROVED` (`2026-12-01`)** while `GOV-003` overall stays `PENDING`)*.
2. **`PENDING` — Partial Approval / Provisional Targets (`8`):** `GOV-003` *(add-on capability `2026-11-27`, non-retired `max_assets` counting rule `2026-12-01`, and `max_companies` counting rule `M6-PO-04` Option A `2026-12-14` approved; numeric limits, optional `max_student_profiles` guardrail & pricing pending)*, `GOV-013`, `GOV-026`, `GOV-027`, `GOV-028`, `GOV-029`, `GOV-030`, `GOV-031` *(engineering architectures/test budgets approved; commercial vendors, numeric quotas, and SLA guarantees strictly labeled `PROPOSED — VALIDATION REQUIRED`)*.
3. **`PENDING SPECIALIST REVIEW` (`15`):** `GOV-006` *(PO `tax_exclusive` approved; CA pending)*, `GOV-007` *(CA)*, `GOV-008` *(CA + Legal)*, `GOV-012` *(Legal + PO trademark)*, `GOV-015`–`GOV-019` *(Security Owner)*, `GOV-020`–`GOV-024` *(Legal)*, `GOV-025` *(Legal + Security)*.

### B. Conflicts Identified & Recorded Resolutions (`2026-11-27`)
1. **`GOV-005` Restricted Grace vs. Prior Full-Write `GRACE_PERIOD` Draft:** Prior Wave 1–6 drafts (`ADR-012 §7.2`, `SUBSCRIPTION_BILLING_SPECIFICATION.md §6`, `BUSINESS_LOGIC_SPECIFICATION.md §4`, `MULTI_TENANCY_SPECIFICATION.md §1`) assumed full read/write continued during `GRACE_PERIOD`. **Resolution:** Preserved approved `GOV-005` (`15-day` restricted read-only grace: login + reads + admin renew allowed; new bookings/projects/operational transactions disabled; no auto-delete; post-grace policy pending) and synchronized dependent specs cleanly without modifying the canonical Master PRD.
2. **`GOV-004` Separate Project Quotas vs. Legacy Single `max_research_projects` Key (`Updated 2026-12-29`):** `DATA_DICTIONARY.md §7.3` previously allowed only `max_research_projects`. **Resolution:** Preserved `GOV-004`, preserved `ADR-008` unified table, synchronized schemas/specs for `max_student_projects` and **`max_innovation_projects`**, and recorded `2026-12-29` PO resolution (`G4-Q1` dedicated `max_innovation_projects`, `G4-Q2` `{DRAFT, CANCELLED, REJECTED}` non-quota statuses across all 3 types with `COMPLETED` retaining quota, `G4-Q3` lifting `DRAFT`-only freeze, `G4-Q6` preserving RBAC & 0-seat students, `G4-Q7` requiring subscription entitlement backfill prior to fail-closed enforcement) while leaving `G4-Q4` commercial numeric caps & `G4-Q5` add-on pricing explicitly `PENDING`.
3. **`GOV-002` Four Tier Names vs. Legacy Master PRD Tier Names (`Campus`, `Institution Plus`, `University`):** **Resolution:** Preserved approved `GOV-002` names (`Starter`, `Growth`, `Professional`, `Enterprise`), synchronized downstream billing/dictionary/tenancy specs, and left canonical Master PRD Section 7.2 untouched per Section 5 rules.
4. **`GOV-001` / `GOV-003` Hybrid Add-Ons vs. Fixed-Tier Only Assumption:** **Resolution:** Synchronized `SUBSCRIPTION_BILLING_SPECIFICATION.md` and `ADR-012` alignment notes to support optional independent resource add-on overrides on `subscription_entitlements` while keeping pricing figures and rates explicitly unresolved.
5. **`GOV-018` Rate-Limit Variance (`SEC §12` `5–10 / 5m` vs. `AUTH §10` `5 / 5m`):** **Resolution:** Recommended unifying on `5 / 5m` for login & TOTP MFA verification, preserved strictly as `PENDING SPECIALIST REVIEW` for Security Owner sign-off.

### C. Phase Authorization Boundary (`PHASE-0`–`PHASE-5` Formally Closed / `PHASE-6` Merged & `M6.8` Audited / Phases `7`–`10` — `NOT STARTED / NOT AUTHORIZED`)
- **`PHASE-3` Formal Technical Closure (`PASS` — `2026-12-01`):** Verified complete at CI-verified HEAD `471a8d87c1f033aae9a28746e07694a7d7929652` (release evidence commit `143cd8bfd3640f0fcc0a5fb210c21635bcb742e0`) via GitHub Actions Run [`46480466827`](https://github.com/muskan-kumar-ece/labops/actions/runs/46480466827) (`PostgreSQL 16.16`, `30` tables, `23` `FORCE RLS` policies, Stage 7a populated rollback/re-apply, Stage 8 `168 passed, 6 deselected` @ `91%` overall coverage + `49` Phase-3 tests @ `89.79%`, `Redis 7`, `Vitest 28/28`, `Next build` `23` routes, `Playwright 24 passed + 2 initially flaky passed on retry` + Axe, `Gitleaks 16 commits / 0 leaks`) and formally closed in [PHASE_3_FORMAL_CLOSURE_REPORT.md](./PHASE_3_FORMAL_CLOSURE_REPORT.md).
- **Phase-4 Execution State (`M4.1`–`M4.6` Merged to `main`; `M4.7` Implemented Locally — CI & Closure Pending):**
  - Core governance prerequisites (`GOV-036` minimal `researchops.ResearchProject`, `GOV-037` basic operational dashboard split, `GOV-003` non-retired `max_assets` counting rule) and `GOV-038` (`2026-12-05` mandatory stock-adjustment maker-checker) are **`APPROVED`**.
  - **M4.6 Operational Governance Clarifications:** (1) `GOV-038` dual-actor maker-checker applies strictly to `stock_adjustments` (`chk_stock_adj_distinct_approver`); authorized `labops.bookings.approve` managers (`scope != OWNED_ONLY`) may approve their own `PENDING` lab/asset booking requests with full actor logging in `booking_approvals` and `audit_logs`. (2) Canonical `research_coordinator` role defaults remain unchanged without `labops.bookings.request`. (3) `GOV-015` proposed `.view` permissions (`labops.bookings.view`, etc.) remain **disabled** behind `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`.
  - **M4.7 `GOV-013` / `GOV-037` Compliance Note (`2026-12-07`):** `GET /api/v1/labops/dashboard/` and `/labops/dashboard` (`feat/labops-m4.7-operational-dashboard`) enforce `analytics.dashboard.view` (`GOV-015` disabled), deliver strictly the `11` §3.8 cards with zero Phase-8 trends/Recharts/Redis cache (`GOV-037`), read daily capacity solely from `settings.LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY` (`8` provisional, validated `1..24`), and reject client query overrides with `400 VALIDATION_ERROR` (`GOV-013` remains `PENDING` empirical validation).
  - **M5.7 ResearchOps Product Owner Decisions (`2026-12-12` — Preserving `GOV-001`–`GOV-038` Register Untouched):** With `M5.1`–`M5.6` merged (`main` `49d3fd50`), the Product Owner approved M5.7 specification decisions **`PO-M57-01`–`PO-M57-05`** and Confirmation Gates **`#1–#4`**: **(1) Gate #1 (`PO-M57-03`):** `POST`/`PATCH /api/v1/researchops/student-profiles/` serializers strictly reject student `email` and `phone` (`400 VALIDATION_ERROR`) with zero collection/storage/exposure until **`GOV-024`** Legal review completes (`PO-M57-04` keeps `DELETE` disabled); **(2) Gate #2:** Approve scoped candidate picker `GET /api/v1/researchops/members/` (minimum fields, active workspace ResearchOps roles only, `ScopeResolver` enforced, zero admin-perm dependency); **(3) Gate #3:** Require **both** `analytics.dashboard.view` **AND** `researchops.projects.view` on `GET /api/v1/researchops/dashboard/` & `/researchops` UI nav while keeping **`GOV-015`** proposed RBAC `.view` permissions disabled (`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`); **(4) Gate #4:** Block unauthorized peer-project `principal_investigator_id` reassignment (`403`), lock structural fields on `COMPLETED` projects (`409`) while preserving authorized audited `outcome_summary` updates, and enforce `scope.campus_ids`/`scope.department_ids` (`ScopeResolver`) on `OWNED_ONLY` profile writes (`403`). `GOV-004` (`INNOVATION` quota fail-closed), `GOV-003` (`PENDING`), `GOV-015` (`PENDING SPECIALIST REVIEW`), and `GOV-024` (`PENDING SPECIALIST REVIEW`) remain unchanged (`15` Approved / `8` Pending / `15` Pending Specialist Review).
  - **M6.0 IndustryOps Product Owner Decisions & M6.1 Schema Closure (`2026-12-14` Reconciliation — `M6-PO-01` & `M6-PO-03`–`06` and Three Schema Micro-Decisions `2026-12-14`, `M6-PO-02` Explicit Product Owner Approval Without Separate Recorded Calendar Date; Preserving `GOV-001`–`GOV-038` Register Totals `15 / 8 / 15` Intact):** With Phase-5 closed (`M5.8`, `main` `3d3bec2a`) and Phase-6 implementation still **NOT authorized**, all six Product Owner decisions and architecture/schema prerequisites are recorded in [M6_0_PHASE_6_READINESS_AUDIT.md](./M6_0_PHASE_6_READINESS_AUDIT.md): **(1) `M6-PO-01` (`APPROVED` Option B):** daily Beat transitions `ACTIVE → EXPIRING_SOON` within `60` calendar days inclusive of `end_date` and emits independently deduplicated `industryops.mou.expiring` alerts at `60/30/7` days plus `EXPIRED`; **(2) `M6-PO-02` (`APPROVED` Option A — Internship Deadline Alerts; full record below):** daily Beat evaluates `tenant_local_today` in each tenant's configured IANA timezone (`tenants.timezone`, never assuming UTC or server-local timezone), alerts when `status = 'OPEN'`, `application_deadline IS NOT NULL`, and `application_deadline - 3 days <= tenant_local_today <= application_deadline` (inclusive of both boundaries), uses exact key `int_dl:{opportunity_id}:{application_deadline}:3d` (permitting a new alert when `application_deadline` changes while preventing duplicates across repeated Beat runs and staying compatible with `uq_outbox_tenant_idempotency` and `uq_notifications_dedup_key` per-recipient suffixing), skips `CLOSED`/`FILLED`/`CANCELLED`/NULL/past-due rows with **no automatic closure**, notifies active `placement_officer` and `industry_relations_officer` memberships via `In-App` and `Email` at `Normal` priority respecting tenant isolation, department/role recipient scope, `industryops.internships.manage` permission checks, notification preferences (`NotificationCategory.INDUSTRY_MOUS`), retry/dead-letter pipeline, and **zero student PII** (**no new permissions**, **no new `INTERNSHIPS` category**); **(3) `M6-PO-03` (`APPROVED` Option A — IndustryOps Dashboard Acceptance):** includes `AC-IND-06` in Phase-6 (`M6.7`) exit criteria (`GET /api/v1/industryops/dashboard/` + `/industryops`, `9` canonical metrics / `11` cards, live bounded PG16 aggregations `<= 15` SQL queries, tenant/campus/dept `ScopeResolver` isolation, composite existing-permission RBAC `analytics.dashboard.view AND ANY(industryops.*)` blocking LabOps-only roles `lab_manager`/`lab_technician`/`inventory_manager` while keeping `GOV-015` disabled, zero student/contact PII, and loading/empty/populated/error UI states), while Phase 8 retains Unified institutional dashboard, cross-module analytics, trends, Recharts, Redis caching, and exports; **(4) `M6-PO-04` (`APPROVED` Option A — Company Quota):** `PROSPECT` and `ACTIVE` companies count toward `max_companies`, `INACTIVE` does not count while preserving historical relationships/records, creation and `INACTIVE → PROSPECT | ACTIVE` reactivation enforce quota headroom via `subscription_entitlements`, tenant-scoped normalized company name uniqueness is enforced, `company_contacts` consume zero quota, add-ons increase entitlement without tier upgrades, and numeric tier limits/add-on pricing remain `PENDING` under `GOV-003`; **(5) `M6-PO-05` (`APPROVED` Option A — Sponsored Projects):** supports linking an existing authorized `ResearchProject` OR creating an unapproved `ResearchProject` (`DRAFT` or `PROPOSED` only) via dedicated public service contract `researchops.services.create_project_for_sponsorship(...)` (`GOV-004` fail-closed `INNOVATION` preserved, zero auto-activation, ResearchOps retains approval & funding allocation authority, strictly positive integer paise sponsorship commitment, zero direct cross-module ORM writes or circular imports, atomic rollback on failure, cancelling sponsorship must not delete/cancel its linked `ResearchProject`); **(6) `M6-PO-06` (`APPROVED` Option A — Student Privacy):** safely gated P0 officer-managed internships explicitly recognizing `roll_number` and `full_name` as minimized student personal data permitted **solely** on the narrow read-only `GET /api/v1/industryops/students/` selector (`industryops.internships.manage`, tenant+campus/dept scope, internal officer purpose limitation, `WITHDRAWN` excluded from nomination, `OWNED_ONLY` denied fail closed, strictly the `9` documented fields `id`, `roll_number`, `full_name`, `campus_id`, `department_id`, `program`, `current_semester`, `graduation_year`, `status`) while rejecting student `email`/`phone` (`400`), prohibiting `DOB`/Aadhaar/address, blocking company contact sharing (`ADR-009`), prohibiting student-identifying personal data across all other IndustryOps APIs (`student_profile_id` UUID only)/notifications (`student_name`/`roll_number` omitted)/dashboard metrics/exports/audit diffs/logs, and keeping under-18 internship onboarding blocked (**`GOV-024` explicitly remains `PENDING SPECIALIST REVIEW` — unresolved**). Documented technical prerequisites (`D-02` role-permission alignment & `M6-PO-05` `researchops.projects.create` confirmation without modifying seeded catalog, `D-03` student lookup, `D-04` document upload permission/authorizer, `D-06` schema hardening incl. `is_active` primary contact & check/FK alignment, and `M6.7` scope/formula contracts) and **all three closed M6.1 schema micro-decisions (`2026-12-14`)** govern `M6.1`–`M6.8` execution once implementation authorization is granted: **(a) Sponsorship Amount (`sponsorship_amount_paise > 0`):** `chk_sponsored_projects_amount_pos CHECK (sponsorship_amount_paise > 0)` enforces strictly positive monetary integer-paise commitments preserving `GOV-006` (zero/negative invalid `400`; `0` is never interpreted as in-kind; in-kind-only deferred until a separate non-cash model is approved); **(b) Normalized MoU Reference (`uq_mou_tenant_ref_lower`):** mandatory non-blank `reference_number` trimmed on input (`chk_mou_ref_nonblank CHECK (BTRIM(reference_number) <> '')`, blank/whitespace rejected `400`) enforced unique per tenant via `(tenant_id, LOWER(BTRIM(reference_number)))` (`409 DUPLICATE_RESOURCE` on case/whitespace collision within tenant while preserving tenant isolation and historical MoUs); **(c) `mou_status_history` Model:** `MouStatusHistory(TenantBaseModel)` carries `changed_at`-only matching `ProjectStatusHistory` without redundant `created_at` or `updated_at`, plus `AppendOnlyTenantManager`, ORM `save`/`delete` guards, Tier-3 `SELECT`/`INSERT` `FORCE RLS`, `REVOKE UPDATE, DELETE`, `trg_mou_status_history_immutable` (`prevent_immutable_mutation()`), and composite tenant FKs `ON DELETE RESTRICT`.
    - **`M6-PO-02` Governance Record — Internship Deadline Alerts:**
      - **Decision ID:** `M6-PO-02`
      - **Title:** Internship Deadline Alerts
      - **Decision status:** `APPROVED`
      - **Selected option:** `Option A`
      - **Approval authority:** Product Owner
      - **Approval basis:** Explicit approval in the project conversation
      - **Decision scope:** IndustryOps internship deadline notifications
      - **Implementation status:** Implemented and merged in `M6.4` (`PR #19`)
      - **Migration requirement:** No migration expected, subject to implementation verification
      - **Dependencies:** Existing Celery Beat, notification outbox, tenant timezone (`tenants.timezone`), role permissions, and notification deduplication infrastructure (`uq_outbox_tenant_idempotency` and `uq_notifications_dedup_key`)
      - **Authoritative Policy Rules:** Evaluate `tenant_local_today` in each tenant's configured IANA timezone (`tenants.timezone`, never UTC or server-local timezone); emit `industryops.internship.deadline_approaching` when `status = 'OPEN'`, `application_deadline IS NOT NULL`, and `application_deadline - 3 days <= tenant_local_today <= application_deadline` (inclusive of both boundaries, including deadlines occurring today); skip `CLOSED`, `FILLED`, `CANCELLED`, null-deadline, and past-deadline opportunities with **no automatic opportunity closure**; deliver via `In-App` and `Email` at `Normal` priority to active `placement_officer` and `industry_relations_officer` memberships respecting tenant isolation, department/role recipient scope, `industryops.internships.manage` permission checks, notification preferences (`NotificationCategory.INDUSTRY_MOUS`), and existing retry/dead-letter delivery pipeline with zero student PII; deduplicate using exact key `int_dl:{opportunity_id}:{application_deadline}:3d` (one alert per opportunity and deadline value; deadline edits permit a new alert for the updated deadline).
  - **M6.3 IndustryOps MoU Lifecycle & Expiry Reconciliation (`2026-12-16` Reconciliation — `M6-PO-07` [`M6-PO-07A`–`M6-PO-07H`, resolving `D-02` & `D-07` for MoUs] `APPROVED`; Preserving `GOV-001`–`GOV-038` Register Totals `15 / 8 / 15` and `GOV-015` Disabled Intact):** Following the M6.2 baseline and M6.3 technical audit, the Product Owner approved comprehensive M6.3 governance decisions for `mou_agreements` and `mou_status_history` (reconciled in documentation only; **implementation NOT yet authorized**, **additive M6.3 migration NOT yet created**):
    - **`M6-PO-07A` (`D-02` — MoU Authorization):**
      - *Approved Decision:* Metadata read is permitted with **`industryops.mous.manage` OR `industryops.companies.view`** (`catalog.py` unchanged; `GOV-015` remains disabled `PENDING SPECIALIST REVIEW` with zero new global permissions). **Signed MoU document download** (`MouAgreement.signed_document_id`, `/mous/{id}/signed-document/download-url/`, `mou` `industry_documents`, and shared `/documents/{file_id}/download-url/`) is restricted **exclusively to `industryops.mous.manage`** AND must pass tenant + `D-07` organizational scope checks (`industryops.companies.view` alone does NOT grant signed PDF access). All MoU write operations (`POST`, `PATCH`, activation, renewal, termination, signed PDF upload/attachment) require **`industryops.mous.manage` ONLY**.
    - **`M6-PO-07B` (`D-07` — Organizational Scope, Strict Fail-Closed):**
      - *Approved Decision:* Enforce strict fail-closed organizational visibility and write scoping on MoUs: `TENANT`-scoped Institution Administrators (`institution_admin`, `institution_owner`, `university_admin`) and `industry_relations_officer` memberships access institution-wide (`campus_id IS NULL, department_id IS NULL`), campus, and department MoUs per their permissions; `CAMPUS`-scoped users access **only** matching `campus_id IN scope.campus_ids` MoUs; `DEPARTMENT`-scoped users access **only** matching `department_id IN scope.department_ids` MoUs; `OWNED_ONLY` users never gain access to `(NULL, NULL)` institution-wide MoUs and remain fail-closed within any assigned org scope. `NULL`-scoped MoUs must never become visible through accidental scope widening. On creation/update, omit-campus + supplied `department_id` automatically resolves `campus_id` from that `Department` within the active tenant, and inconsistent `(campus_id, department_id)` pairs are rejected (`400 VALIDATION_ERROR`). Enforce PostgreSQL CHECK constraint **`chk_mou_dept_requires_campus`**: `department_id IS NULL OR campus_id IS NOT NULL`, while preserving `fk_mous_campus`, `fk_mous_department`, and `fk_mous_campus_department`.
    - **`M6-PO-07C` (Renewal Semantics & Additive Schema Prerequisite):**
      - *Approved Decision:* Renewing an `ACTIVE`, `EXPIRING_SOON`, or `EXPIRED` MoU MUST **create a new successor MoU** (default `DRAFT` per `M6-PO-07E`, requiring valid signed PDF before activation) while atomically transitioning the predecessor MoU to **`RENEWED`** (`renewal_status = 'RENEWED'`) inside `@transaction.atomic()` (`SELECT FOR UPDATE` lock ordering). The successor receives its own unique normalized `reference_number` (`uq_mou_tenant_ref_lower`), independent validity dates (`start_date`/`end_date`), independent `signed_document_id`, independent `mou_status_history` trail, independent `industry_documents`, and an explicit predecessor/successor database link (`predecessor_mou_id`). Do not represent renewal as complete merely by mutating `predecessor.status`.
      - *Technical Migration Design Recommendation (Requires Additive M6.3 Migration — Not Yet Implemented):* Add nullable `predecessor_mou_id UUID NULL` on `mou_agreements` with composite tenant FK `fk_mous_predecessor (tenant_id, predecessor_mou_id) REFERENCES mou_agreements (tenant_id, id) ON DELETE RESTRICT`, self-link guard `chk_mou_no_self_predecessor (predecessor_mou_id IS NULL OR predecessor_mou_id <> id)`, and partial unique index `uq_mou_predecessor ON mou_agreements (tenant_id, predecessor_mou_id) WHERE predecessor_mou_id IS NOT NULL` (blocking concurrent double-renewals in PostgreSQL and indexing predecessor->successor lookup cleanly), alongside `chk_mou_dept_requires_campus`. Must preserve existing M6.1 rows, composite FKs, `FORCE RLS`, `uq_mou_tenant_ref_lower`, and immutable `mou_status_history`.
    - **`M6-PO-07D` (Expiry Alert Idempotency):**
      - *Approved Decision:* Include `end_date` in the MoU expiry deduplication key using the canonical format **`mou_exp:{mou_id}:{end_date.isoformat()}:{threshold}`** across thresholds **`60d`**, **`30d`**, **`7d`**, and **`expired`** (63 chars max base key, remaining within the 160-char limit alongside per-recipient `:{membership_id}` suffixing for `uq_outbox_tenant_idempotency` and `uq_notifications_dedup_key`). Repeated daily Beat sweeps must never duplicate notifications for the same MoU and expiry cycle, while an authorized extension updating `end_date` starts a clean notification cycle for the new date.
    - **`M6-PO-07E` (Creation, Company Eligibility & PDF-Only Activation):**
      - *Approved Decision:* Newly registered MoUs ALWAYS start in **`DRAFT`**. Activation (`DRAFT -> ACTIVE`) REQUIRES an attached, valid signed PDF (`signed_document_id` with `upload_status = 'AVAILABLE'`, not `QUARANTINED`, tenant-owned). Creation (and successor renewal) against **`INACTIVE` companies MUST be rejected** (`PROSPECT` and `ACTIVE` partners eligible). Signed MoU agreements are **strictly PDF-only**: validate BOTH `.pdf` extension AND `application/pdf` MIME type (plus existing server-side PDF magic-byte verification; non-PDF extensions/MIMEs such as `.docx`/`.xlsx`/images rejected).
    - **`M6-PO-07F` (Expiry Notification Recipients):**
      - *Approved Decision:* `industryops.mou.expiring` recipients include **`industry_relations_officer`**, **`institution_admin`**, and **matching `campus_admin` for campus-specific MoUs** (`campus_id IS NOT NULL` matching `campus_admin` scope). Recipient resolution MUST verify active `User`, active `Membership`, effective `industryops.mous.manage` permission, and matching organizational scope, while excluding inactive, unauthorized, out-of-scope (`campus_admin` never receives institution-wide `(NULL, NULL)` MoU alerts under `D-07`), and explicitly `DENY`-overridden memberships.
    - **`M6-PO-07G` (Expiring Endpoint & Tenant Timezone Authority):**
      - *Approved Decision:* `GET /api/v1/industryops/mous/expiring/?days=...` computes `tenant_local_today` using the institution's configured IANA timezone (`tenants.timezone`, never server timezone) and filters non-terminal active agreements (`ACTIVE`, `EXPIRING_SOON`) with **`end_date <= tenant_local_today + days`**, ensuring overdue but not-yet-processed MoUs are surfaced rather than hidden.
    - **`M6-PO-07H` (Lifecycle State Machine, `M6-PO-01` Boundaries & Notification Reliability):**
      - *Approved Decision:* Enforce exact lifecycle state transitions (`Creation -> DRAFT`; `DRAFT -> ACTIVE [signed PDF] | TERMINATED`; `ACTIVE -> EXPIRING_SOON [Beat] | RENEWED [successor] | TERMINATED | EXPIRED [scheduler recovery only]`; `EXPIRING_SOON -> ACTIVE [authorized extension moving end_date > tenant_local_today + 60 days] | RENEWED [successor] | TERMINATED | EXPIRED [Beat]`; `EXPIRED -> RENEWED [successor]`; all invalid transitions rejected `409`), preserving `M6-PO-01` boundaries (`61d` no transition/alert; `60d` `ACTIVE -> EXPIRING_SOON` + `60d` alert; `30d` alert; `7d` alert; `end_date == tenant_local_today` stays `EXPIRING_SOON` with no expired alert; `tenant_local_today > end_date` transitions `EXPIRED` + `expired` alert). Notification pipeline requires dedicated `industryops.mou.expiring` copy formatting in `notifications`, per-tenant failure isolation in Beat sweeps, safe retries, empty-recipient recovery (transition persists while missing-recipient sweeps do not permanently burn alert delivery once an eligible recipient exists), `NotificationCategory.INDUSTRY_MOUS` preference handling, outbox delivery, and `SELECT FOR UPDATE` concurrency preventing duplicate `mou_status_history` or duplicate notification events.
  - **M6.4 IndustryOps Internship Workflow Pre-Implementation Governance (`2026-12-16` Recording — `M6-PO-08` [`M6-PO-08-A`–`M6-PO-08-D`] `APPROVED`; Documentation-Only Synchronization Preserving `GOV-001`–`GOV-038` Totals `15 / 8 / 15`, `GOV-015` Disabled, and `GOV-024` `PENDING SPECIALIST REVIEW`):** Following the M6.4 repository readiness audit and documentation reconciliation, the Product Owner approved all four `M6-PO-08` governance rulings governing future M6.4 implementation (documentation-only recording; **M6.4 implementation and any required schema migration remain NOT started / NOT authorized**):
    - **`M6-PO-08-A` — Under-18 Student Protection *(Approved — Fail-Closed Legal Gate)*:**
      - **Decision ID:** `M6-PO-08-A`
      - **Decision title:** Under-18 Student Protection (`GOV-024` Fail-Closed Legal Gate)
      - **Status:** `APPROVED`
      - **Date of approval:** `2026-12-16`
      - **Decision statement:** Adopt a strict fail-closed legal gate for student internship participation: do **not** collect `DOB` solely for internship eligibility, do **not** treat an institutional checkbox as independent age verification, keep student nomination (`internship_applications`) and internship onboarding (`student_internships`) blocked until a legally approved adult-eligibility verification mechanism is established under `GOV-024`, introduce **no** minor-consent workflow in M6.4, and **never** claim that the application independently verifies student age. Officer-created opportunities (`internship_opportunities`) may still be managed without enabling student nomination or onboarding.
      - **Rationale:** `student_profiles` stores zero birth-date or minor-flag columns (`DATA_PRIVACY.md`), institutional self-attestation checkboxes do not satisfy verifiable parental/legal age checks under India DPDP (`GOV-024`), and blocking student nomination/onboarding fail-closed eliminates accidental underage onboarding risk without storing sensitive `DOB` PII.
      - **Implementation implications:** Future M6.4 runtime code must fail closed on student nomination and internship creation/onboarding until legal adult-eligibility clearance is established (`GOV-024` remains `PENDING SPECIALIST REVIEW`), while still permitting authorized opportunity CRUD (`POST`/`PATCH`/`GET /api/v1/industryops/internships/*`) and daily Beat deadline sweeps (`M6-PO-02`) without enabling student onboarding.
      - **Dependencies:** `GOV-024` Indian Legal Counsel specialist review (`PRC-06-03`); legally approved non-`DOB` adult-eligibility verification mechanism.
      - **Affected milestones:** `M6.4` (Internship Workflow), `M6.7` (Dashboard counts cleanly `0` where student onboarding is blocked), `M6.8` (Phase-6 Acceptance), Pilot Launch (`PRC-06-03`).
      - **Related governance decisions:** `GOV-024` (`PENDING SPECIALIST REVIEW`), `M6-PO-06`, `ADR-003`, `PO-M57-03` / Gate #1.
      - **Explicit boundaries and exclusions:** `GOV-024` remains strictly `PENDING SPECIALIST REVIEW`; no `DOB`/age/`is_minor` column is added; no checkbox bypass is treated as verification; no minor-consent UI or API flow is implemented in M6.4; M6.4 implementation is not authorized here.
    - **`M6-PO-08-B` — Internship API Authorization and Certificate Security *(Approved — Strict `industryops.internships.manage` Authorization)*:**
      - **Decision ID:** `M6-PO-08-B`
      - **Decision title:** Strict `industryops.internships.manage` Exclusivity & Completion Certificate Document Security
      - **Status:** `APPROVED`
      - **Date of approval:** `2026-12-16`
      - **Decision statement:** Gate **all** M6.4 endpoints and operations strictly and exclusively on existing canonical permission `industryops.internships.manage` (`catalog.py` unchanged; no new permissions and `GOV-015` remains disabled): student selector (`GET /api/v1/industryops/students/`), internship opportunity list & detail, internship application list & detail, student internship list & detail, and certificate upload & download (`/student-internships/{id}/certificate/upload-url/`, `/download-url/`). Company-view-only roles (`industryops.companies.view`) MUST NOT access internship records or certificates (`403 PERMISSION_DENIED`), and faculty mentor access (including assigned `faculty_mentor_membership_id`) is excluded from the initial M6.4 MVP. Every request and shared document download URL (`/api/v1/documents/{file_id}/download-url/`) MUST enforce identical `.internships.manage` RBAC plus tenant and organizational scope (`ScopeResolver` + PostgreSQL RLS), validate resource ownership, target-resource existence, and parent scope before upload/link, store files solely in private S3 storage (short-lived 60–300s presigned URLs), allow **PDF files only** (`.pdf` + `application/pdf`), validate **actual file content** (not just filename or declared MIME), enforce complete PDF structural validation (`require_complete_pdf=True` / `verify_pdf_structure`) during `confirm_uploaded_document`, and reject/quarantine malformed PDFs (invalid `obj`/`endobj` structure, missing `%%EOF`, trailing bytes), truncated uploads (`stream_size != actual_head_size`), mismatched `ContentType`, and renamed non-PDF files through the existing quarantine/security pipeline (`QUARANTINED` / `INFECTED`; building on `backend/apps/documents/services.py` & `validators.py`, where M6.3 currently enables `require_complete_pdf=True` solely for `mou` uploads).
      - **Rationale:** Closes documented `D-02` ambiguity for M6.4 without modifying `catalog.py` or enabling `GOV-015`, prevents `TENANT`-scoped `companies.view` roles (e.g., `auditor`) from bypassing certificate confidentiality via shared `/documents/{file_id}/download-url/`, and ensures completion certificates enforce the same target validation, content/structural verification, and private S3 controls as signed MoUs (`M6-PO-07A`/`M6-PO-07E`).
      - **Implementation implications:** Required future M6.4 engineering work (unimplemented): (1) extend `require_complete_pdf=True` in `backend/apps/documents/services.py` (`confirm_uploaded_document`) to internship certificates; (2) refactor MoU-specific hardcoded validation messages in `assert_pdf_only_upload_metadata()` (`backend/apps/industryops/services/documents.py`) into reusable document-type-aware validation; (3) add dedicated certificate-linking validation; (4) enforce resource ownership, target-resource existence, and organizational scope (`authorize_industryops_document_access` write/presign/confirm paths); (5) fix the shared `/documents/{file_id}/download-url/` authorization bypass (`is_internship_cert` check requiring `.internships.manage` + org scope, eliminating `companies.view` `TENANT` fall-through); (6) add regression tests covering unauthorized download, malformed PDF, truncated PDF, spoofed `ContentType`/renamed non-PDF, and unauthorized resource linking; and (7) restrict all M6.4 DRF views & FE routes to `industryops.internships.manage`.
      - **Dependencies:** `backend/apps/researchops/selectors.py` read-only `D-03` student selector; `backend/apps/industryops/services/documents.py` (`authorize_industryops_document_access`) & `backend/apps/documents/services.py` PDF validation confirmation; existing S3 presign pipeline.
      - **Affected milestones:** `M6.4`, `M6.7` (dashboard remains aggregate/zero-PII per `M6-PO-03`), `M6.8`.
      - **Related governance decisions:** `GOV-015` (`PENDING SPECIALIST REVIEW`), `M6-PO-06` (`D-03`), `M6-PO-07A` / `M6-PO-07E` (MoU security parity), `D-04`.
      - **Explicit boundaries and exclusions:** Zero modifications to `backend/apps/permissions/catalog.py`; `GOV-015` remains `PENDING SPECIALIST REVIEW` (`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`); no `faculty_mentor_membership_id` self-view bypass in M6.4 MVP; does **not** alter already-approved M6.3 MoU `D-02` rules; certificate hardening remains an unimplemented code task.
    - **`M6-PO-08-C` — Department/Campus Scope and Notification Recipients *(Approved — Strict Fail-Closed Organizational Scope)*:**
      - **Decision ID:** `M6-PO-08-C`
      - **Decision title:** Strict Fail-Closed Department/Campus Scope & Internship Deadline Notification Recipients
      - **Status:** `APPROVED`
      - **Date of approval:** `2026-12-16`
      - **Decision statement:** Enforce strict fail-closed `ScopeResolver` visibility on `internship_opportunities` (which carries nullable `department_id` and no `campus_id` column per `DATA_DICTIONARY.md §6.6`): **`TENANT`** accesses all tenant opportunities including `department_id IS NULL`; **`CAMPUS`** (`campus_admin`) accesses only opportunities whose non-null `department_id` belongs to `scope.campus_ids` (`NULL`-`department_id` excluded); **`DEPARTMENT`** accesses only matching `department_id IN scope.department_ids` (`NULL`-`department_id` excluded); **`OWNED_ONLY`** has **no internship management access in the initial M6.4 MVP** (`403 PERMISSION_DENIED`). For daily Celery Beat deadline alerts (`industryops.internship.deadline_approaching` under `M6-PO-02`), resolve active recipients strictly as: (a) when `department_id IS NULL`, eligible **`TENANT`-scoped** `placement_officer` and `industry_relations_officer` memberships; (b) when `department_id IS NOT NULL`, eligible **`TENANT`-scoped** officers plus eligible **`CAMPUS`/`DEPARTMENT`-scoped** `placement_officer` and `industry_relations_officer` memberships covering that `department_id`; excluding inactive `User`/`Membership` accounts, honoring explicit permission `DENY` overrides on `industryops.internships.manage`, and never widening non-`TENANT` scope when `department_id IS NULL`. Preserves tenant-local IANA `tenants.timezone`, existing preferences (`NotificationCategory.INDUSTRY_MOUS`), `int_dl:{opportunity_id}:{application_deadline}:3d` dedup, and `M6-PO-02` rules.
      - **Rationale:** Matches the fail-closed non-widening security architecture established by `D-07` / `M6-PO-07B` & `M6-PO-07F` across `internship_opportunities` where `campus_id` is absent, ensuring tenant-wide un-departmentalized listings and alerts never leak across campus or department boundaries.
      - **Implementation implications:** Future M6.4 selectors/services must resolve `department_id -> Department.campus_id` inside active tenant when enforcing `CAMPUS` scope, block `OWNED_ONLY` on all M6.4 APIs (`403`), route Beat deadline sweeps via explicit `"scheduled"` queue in `settings/base.py`, implement `industryops.internship.deadline_approaching` formatting and `M6-PO-08-C` recipient evaluation (`resolve_industryops_members_with_any_permission` respecting `DENY`), and honor empty-recipient safety.
      - **Dependencies:** `ScopeResolver` (`Department` lookup within active `tenant_context()`), `resolve_industryops_members_with_any_permission`, `tenants.timezone`, Celery Beat `scheduled` queue, `outbox_events` / `notifications`.
      - **Affected milestones:** `M6.4`, `M6.7` (consistent indirect org scoping), `M6.8`.
      - **Related governance decisions:** `M6-PO-02`, `M6-PO-06`, `M6-PO-07B` / `M6-PO-07F` (`D-07` parity).
      - **Explicit boundaries and exclusions:** Zero new permissions or `INTERNSHIPS` notification category; `OWNED_ONLY` denied fail-closed throughout M6.4 MVP; institution-wide (`department_id IS NULL`) records/alerts never widen to `CAMPUS`/`DEPARTMENT` roles.
    - **`M6-PO-08-D` — Internship Lifecycle, Capacity and PPO *(Approved — Explicit Transitions, Hard Capacity & Explicit PPO)*:**
      - **Decision ID:** `M6-PO-08-D`
      - **Decision title:** Explicit Lifecycle Transitions, Hard Opening Capacity, Inactive Company Block & PPO Boundary
      - **Status:** `APPROVED`
      - **Date of approval:** `2026-12-16`
      - **Decision statement:** Govern internship workflow states and capacities under four invariants:
        1. **Explicit Lifecycle & Initial Status:** `Opportunity → Application → Selection → OFFERED → IN_PROGRESS → COMPLETED` (with `DROPPED` as a distinct non-completion outcome). Selection (`PATCH` application `→ SELECTED`) does **not** automatically create a `student_internships` row; `StudentInternship` creation requires an explicit post-selection officer action and MUST start strictly in **`OFFERED`** (explicit non-`OFFERED` creation statuses rejected `400`), transitioning to `IN_PROGRESS` upon start, requiring an explicit completion step for `COMPLETED`, keeping `DROPPED` distinct, and blocking silent overwrites of terminal states (`COMPLETED`, `DROPPED`, `REJECTED`, `WITHDRAWN`, `CANCELLED`). Existing `chk_student_internships_status` already accepts both `'IN_PROGRESS'` and `'OFFERED'`; the separately authorized M6.4 migration alters the model/DB default prospectively from `'IN_PROGRESS'` to `'OFFERED'` without rewriting or backfilling historical `'IN_PROGRESS'` records, preserving all existing rows across both forward and reverse migrations without data loss (any schema/migration change remains deferred to separately authorized M6.4 implementation).
        2. **Hard Opening Capacity (`openings_count`):** `openings_count` is a hard maximum; concurrent selection/capacity allocation (`SELECT ... FOR UPDATE`) MUST NOT exceed remaining openings; an opportunity automatically transitions to `FILLED` once all `openings_count` slots are filled; reopening (`FILLED` / `CLOSED` → `OPEN`) requires an explicit authorized officer action.
        3. **Company Eligibility:** `INACTIVE` companies MUST NOT receive new `internship_opportunities` or new nominations (`PROSPECT` / `ACTIVE` allowed); historical internship opportunities, applications, and `student_internships` remain preserved and accessible according to `.internships.manage` + scope.
        4. **PPO Indicator vs Outcomes Boundary:** `StudentInternship.converted_to_full_time` remains the authoritative M6.4 PPO indicator; general `collaboration_outcomes` (`PLACEMENT_CONVERSION`) remain separate and belong to `M6.6`; M6.4 MUST NOT automatically create duplicate placement `collaboration_outcomes` rows.
      - **Rationale:** Prevents accidental placement creation without officer onboarding review, eliminates selection race conditions oversubscribing `openings_count`, preserves historical student records across partner deactivation (`M6-PO-04` parity), and prevents double-counting/collision in `collaboration_outcomes` where no `student_internship_id` FK exists.
      - **Implementation implications:** Future M6.4 backend requires concurrency-safe `SELECT FOR UPDATE` capacity locks on `InternshipOpportunity`, explicit status-transition guards, `INACTIVE` company validation (matching M6.3 `create_mou`), PPO updates on `StudentInternship` without cross-creating `CollaborationOutcome`, and an additive M6.4 `AlterField` default reconciliation migration (leveraging existing `chk_student_internships_status`, which already accepts `'IN_PROGRESS'` and `'OFFERED'`) that changes the model/DB default prospectively from `'IN_PROGRESS'` to `'OFFERED'` without rewriting or backfilling existing historical `'IN_PROGRESS'` records, preserves existing records, composite FKs, `FORCE RLS`, and `CHECK` constraints cleanly on both forward and reverse migration without data loss, and passes PostgreSQL 16 forward and reverse migration tests.
      - **Dependencies:** M6.1 schema (`internship_opportunities`, `internship_applications`, `student_internships`), M6.2 `Company.status`, `M6-PO-08-A` legal gate before nomination/onboarding implementation, separately authorized M6.4 implementation & migration.
      - **Affected milestones:** `M6.4`, `M6.6` (`collaboration_outcomes` stays separate), `M6.7` (dashboard PPO counts read `converted_to_full_time`), `M6.8`.
      - **Related governance decisions:** `M6-PO-04` (`INACTIVE` company retention/exclusion), `M6-PO-06`, `M6-PO-07E` (`INACTIVE` company parity), `M6-PO-08-A`.
      - **Explicit boundaries and exclusions:** No schema/migration, model default edit, service code, or API code is performed during documentation governance recording; `collaboration_outcomes` implementation stays deferred to `M6.6`.
  - **M6.5 IndustryOps Visits & Expert Sessions Pre-Implementation Governance (`2026-12-17` Recording — `M6-PO-09` [`M6-PO-09-A`–`M6-PO-09-H`] & Four Lifecycle Rulings `APPROVED`; Documentation-Only Synchronization Preserving `GOV-001`–`GOV-038` Totals `15 / 8 / 15`, `GOV-010`, `GOV-015` Disabled, and `GOV-024` `PENDING SPECIALIST REVIEW`):** Following M6.4 delivery (`PR #19`) and the M6.5 readiness audit, the Product Owner explicitly approved all eight `M6-PO-09` governance rulings and all four lifecycle rulings governing future M6.5 implementation (documentation-only update; **zero application code, migrations, or permissions modified, and M6.5 implementation NOT yet authorized**):
    - **`M6-PO-09-A` — Read/Write RBAC Alignment (`D-02` Resolved for M6.5):**
      - **Decision ID:** `M6-PO-09-A`
      - **Decision title:** `D-02` Read/Write RBAC Alignment for Visits & Expert Sessions (`catalog.py` Unchanged; `GOV-015` Disabled)
      - **Status:** `APPROVED`
      - **Date of approval:** `2026-12-17`
      - **Decision statement:** Permit scoped read access (`GET /api/v1/industryops/visits/` & `/{id}/`) via **`industryops.visits.manage` OR `industryops.companies.view`**, and (`GET /api/v1/industryops/expert-sessions/` & `/{id}/`) via **`industryops.visits.manage` OR `industryops.companies.manage` OR `industryops.companies.view`** (honoring explicit `DENY` overrides on every checked permission). Restrict all **visit mutations** (`POST`/`PATCH /visits/` & `/{id}/`) strictly to **`industryops.visits.manage` ONLY**; preserve documented compatibility allowing **expert-session mutations** (`POST`/`PATCH /expert-sessions/` & `/{id}/`) under **`industryops.visits.manage` OR `industryops.companies.manage`** (rejecting `companies.view`-only roles `403 PERMISSION_DENIED`). Holding `industryops.visits.manage` MUST **never** grant broad company CRM access (`/companies/*` writes, `/contacts/*`, `/interactions/*`, or `/companies/{id}/documents/`). Keep `backend/apps/permissions/catalog.py` unchanged and `GOV-015` disabled (`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`).
    - **`M6-PO-09-B` — Faculty Scope, Cross-Scope Partner Reference & Minimal Partner Selector:**
      - **Decision ID:** `M6-PO-09-B`
      - **Decision title:** Faculty `DEPARTMENT` vs `OWNED_ONLY` Scope Resolution & University-Wide Partner Company Reference
      - **Status:** `APPROVED`
      - **Date of approval:** `2026-12-17`
      - **Decision statement:** Enforce strict tenant, campus (`Department.campus_id` traversal), and department (`department_id NOT NULL`) `ScopeResolver` boundaries across `faculty_industry_visits` and `expert_sessions`. Resolve `catalog.py`'s `faculty_member` (`default_scope = DEPARTMENT`) vs `OWNED_ONLY` wording explicitly without editing `catalog.py`:
        1. `ScopeLevel.OWNED_ONLY` permits access strictly to records where `lead_faculty_membership_id == actor.membership.id` (visits) or `coordinator_membership_id == actor.membership.id` (expert sessions) intersected with caller's assigned `scope.campus_ids` / `scope.department_ids` (no cross-department escape).
        2. Callers whose role ceiling is `faculty_member` without institutional admin / `department_head` / `industry_relations_officer` / `placement_officer` / `.companies.manage` / `organization.departments.manage` oversight operate under **self-led / self-coordinated ownership** within their `DEPARTMENT` boundary (`lead_faculty_membership_id == actor.membership.id` / `coordinator_membership_id == actor.membership.id` for reads/writes; cannot view, create for, reassign to, or mutate peer faculty engagements -> `403`), whereas `department_head` manages all rows inside `scope.department_ids`, `campus_admin` manages all rows in departments belonging to `scope.campus_ids`, and `TENANT` roles see all tenant visits/sessions (`companies.view`-only oversight roles follow their org `ScopeResolver` ceiling).
        3. Allow authorized faculty, HODs, and officers to link any tenant-owned non-`INACTIVE` partner `Company` on visits and expert sessions without `Company.owner_membership_id` CRM exclusion (`M6.2` `filter_companies_by_scope` remains unchanged on `/companies/*`), rejecting cross-tenant `company_id` (`404`) and **`INACTIVE` company creation or reassignment (`400`)**, while preserving historical visits/sessions when a company later transitions to `INACTIVE`. Expose a strictly minimized read-only company selector (`GET /api/v1/industryops/companies/options/`, gated on `industryops.visits.manage` OR `industryops.companies.manage` OR `industryops.companies.view`) returning non-`INACTIVE` fields **ONLY**: `id`, `name`, `status`, `industry_sector`, `city` (zero `address`, `website`, `owner_membership_id`, `company_contacts` PII, `company_interactions`, or MoUs/docs).
    - **`M6-PO-09-C` — Supporting Document Attachment Boundary (`GOV-010` Preserved):**
      - **Decision ID:** `M6-PO-09-C`
      - **Decision title:** Preserve `GOV-010` Deferral & Prohibit Misusing `industry_documents.company_id` in M6.5
      - **Status:** `APPROVED`
      - **Date of approval:** `2026-12-17`
      - **Decision statement:** Uphold **`GOV-010`** (`PSC-07` `visit_participants` / `industry_documents.visit_id` and `PSC-08` `expert_sessions.report_file_id` stay deferred `P1`). Do **not** introduce visit-specific or expert-session document upload/attachment endpoints or schema FKs in M6.5 `P0`, do **not** misuse `industry_documents.company_id` to simulate visit reports (correcting stale `INDUSTRYOPS_SPECIFICATION.md §5.4` prose), and do **not** expand `authorize_industryops_document_access` company document permissions via `industryops.visits.manage` (keeping `"visit"` / `"expert_session"` fail-closed until `PSC-07`/`PSC-08` `P1` implementation).
    - **`M6-PO-09-D` — Lead Faculty / Coordinator Eligibility & Permission-Aware Member Selector:**
      - **Decision ID:** `M6-PO-09-D`
      - **Decision title:** Active Institutional Membership Eligibility (Zero Mandatory `FacultyProfile`) & Scoped Member Picker
      - **Status:** `APPROVED`
      - **Date of approval:** `2026-12-17`
      - **Decision statement:** `FacultyIndustryVisit.lead_faculty_membership_id` and `ExpertSession.coordinator_membership_id` require an **active institutional `Membership`** paired with an **active `User`** in the active tenant matching caller `ScopeResolver` (self-only for self-restricted `faculty_member` / `OWNED_ONLY`, matching department/campus for `DEPARTMENT`/`CAMPUS`, any active member for `TENANT`). Do **not** require a ResearchOps `FacultyProfile` record or `faculty_member` role (`MODULE_DEPENDENCIES.md` standalone guarantee preserved). Extend existing `GET /api/v1/industryops/members/` read permission tuple to `industryops.companies.view` OR `industryops.companies.manage` OR **`industryops.visits.manage`**, adding allowlisted `?campus_id=` and `?department_id=` filters strictly bounded inside caller `ScopeResolver` (never returning unrestricted tenant-wide membership lists to non-`TENANT` or `OWNED_ONLY`/self-only callers).
    - **`M6-PO-09-E` — Lifecycle States, Historical Backfill, Controlled Completed Corrections, `INACTIVE` Companies & Zero Participant Count (Incorporating All Four Approved Lifecycle Rulings):**
      - **Decision ID:** `M6-PO-09-E`
      - **Decision title:** M6.5 Lifecycle, Historical `COMPLETED` Backfill, Controlled Audited Corrections & Zero Count Validity
      - **Status:** `APPROVED`
      - **Date of approval:** `2026-12-17`
      - **Decision statement (including all four explicit PO lifecycle rulings):**
        1. **Supported Creation States & Historical Backfill (Ruling #1):** Normal creation defaults to `PLANNED` (`faculty_industry_visits`) or `SCHEDULED` (`expert_sessions`). Creating a record directly as **`COMPLETED`** (historical backfill) IS permitted, provided required completion data is supplied (`summary` non-blank, valid non-future `visit_date`, `participant_count >= 0`, `company_id`, `department_id`, `lead_faculty_membership_id` on Visits; required `speaker_name`, `topic`, non-future TZ-aware `session_date`, explicit `attendee_count >= 0`, `company_id`, `department_id`, `coordinator_membership_id` on Expert Sessions) and creation is audited (`AuditService.log_tenant_event`, marking backfill). Direct creation in `CANCELLED` is rejected (`400 VALIDATION_ERROR`).
        2. **Allowed Transitions & Terminal States:** Strictly `PLANNED → COMPLETED | CANCELLED` (visits) and `SCHEDULED → COMPLETED | CANCELLED` (sessions). Both **`COMPLETED`** and **`CANCELLED`** are **terminal lifecycle states**: zero state transitions out of `COMPLETED` or `CANCELLED` (`409 INVALID_STATE_TRANSITION`), and `CANCELLED` records permit zero edits (`409`).
        3. **Controlled Completed-Record Corrections (Ruling #2):** Authorized managers (same write permissions & scope/ownership rules) may perform controlled field corrections on **`COMPLETED`** records (`participant_count`, `summary`, `purpose`, `visit_date <= tenant_local_today` on Visits; `attendee_count`, `speaker_name`, `speaker_designation`, `topic`, `session_date <= now` on Expert Sessions) **strictly when** optimistic concurrency `expected_updated_at` is supplied (`400` if omitted on `COMPLETED` correction; **`409 CONFLICT`** if stale under `SELECT ... FOR UPDATE`), lifecycle `status` is **not** changed (`409 INVALID_STATE_TRANSITION` if another status is passed), structural institutional anchors (`company_id`, `department_id`, `lead_faculty_membership_id` / `coordinator_membership_id`) remain immutable post-`COMPLETED`, and before/after diffs are persisted in `audit_logs`. (`company_id` reassignment is allowed only while `PLANNED`/`SCHEDULED`, rejecting `INACTIVE` target companies `400`.)
        4. **No Delete & Inactive Company Integrity:** Zero `DELETE` endpoints exist (`405 Method Not Allowed`). Creating new visits/sessions or reassigning `company_id` to an `INACTIVE` partner fails (`400 VALIDATION_ERROR`), while existing records remain preserved and accessible if a partner later transitions to `INACTIVE`.
        5. **Participant Count of Zero Valid (Ruling #4):** Integer `participant_count = 0` (`faculty_industry_visits`) and `attendee_count = 0` (`expert_sessions`) are explicitly valid across all lifecycle states including **`COMPLETED`** (`chk_visits_participants_nonneg` / `chk_sessions_attendees_nonneg`: `>= 0`; negative integers, booleans, floats, strings rejected `400`).
    - **`M6-PO-09-F` — `ExpertSession.session_date` Timezone & Event Past-Date Rules (Incorporating Lifecycle Ruling #3):**
      - **Decision ID:** `M6-PO-09-F`
      - **Decision title:** Strict Timezone-Aware `ExpertSession.session_date`, Tenant IANA Filter Boundaries & Past-Date Rule
      - **Status:** `APPROVED`
      - **Date of approval:** `2026-12-17`
      - **Decision statement:** Reject naive `ExpertSession.session_date` API strings (`400 VALIDATION_ERROR`); require ISO-8601 timestamps containing an explicit UTC offset or `Z`. Interpret `?date_from=` and `?date_to=` date-filter boundaries strictly in the institution's configured IANA timezone (`tenants.timezone`, evaluating local midnight `[start_of_day(date_from), start_of_day(date_to + 1d))` for `ExpertSession.session_date` and `[date_from, date_to]` for `FacultyIndustryVisit.visit_date`; matching M6.7 `ANALYTICS_REPORTING_SPECIFICATION.md §4.4`). Under **Lifecycle Ruling #3 (Past Dates)**: **`PLANNED` visits (`visit_date < tenant_local_today`) and `SCHEDULED` sessions (`session_date < now`) CANNOT have past event dates (`400 VALIDATION_ERROR`)** on creation or update; historical past-dated events MUST be created directly as **`COMPLETED`** (`M6-PO-09-E`); and `COMPLETED` records MUST NOT carry future event dates (`visit_date > tenant_local_today` or `session_date > now` -> `400`).
    - **`M6-PO-09-G` — Notifications (`P1` Classification Preserved):**
      - **Decision ID:** `M6-PO-09-G`
      - **Decision title:** Preserve `P1` Deferral of Visit & Expert Session Notifications
      - **Status:** `APPROVED`
      - **Date of approval:** `2026-12-17`
      - **Decision statement:** Keep `industryops.visit.scheduled` (`vis_sch:{visit_id}`) and `industryops.expert_session.scheduled` (`exp_sch:{session_id}`) strictly at **`P1`** in `NOTIFICATION_SPECIFICATION.md §3.4`. M6.5 `P0` MUST NOT depend on implementing or dispatching these notifications. Preserve mandatory `AuditService` audit logging on all M6.5 mutations and preserve the documented `P1` recipient/category design (`NotificationCategory.INDUSTRY_MOUS`, scoped `lead_faculty_membership_id`/`coordinator_membership_id` + `department_head` with `DENY`-honoring filtering) without promoting deferred `P1` work into `P0`.
    - **`M6-PO-09-H` — Frontend Workspaces, Navigation & Strict Scope:**
      - **Decision ID:** `M6-PO-09-H`
      - **Decision title:** Dedicated Visits & Expert Sessions Workspaces Without Deferred `P1` / `M6.7` Bleed
      - **Status:** `APPROVED`
      - **Date of approval:** `2026-12-17`
      - **Decision statement:** Deliver dedicated permission- and scope-aware workspaces at `/industryops/visits` and `/industryops/expert-sessions` (mounted in `AppShell.tsx`), enforcing M6.5 RBAC (`M6-PO-09-A`/`B`), `GOV-005` writable-subscription button gating, historical `COMPLETED` backfill forms, controlled audited `COMPLETED` correction modals with `expected_updated_at`, client/server past-date & TZ validation feedback, minimal partner selector (`/companies/options/`) & scoped member/department selectors, and explicit loading/empty/populated/recoverable-error (`request_id`) states. Exclude `PSC-07`/`PSC-08` UI (`visit_participants` rosters, HOD approval workflows, session ratings/document uploads), `DELETE` actions, student PII (`GOV-024`), and M6.7 `/industryops` dashboard KPI cards.
  - **M6.6 IndustryOps Sponsored Projects & Collaboration Outcomes Pre-Implementation Governance (`2026-12-18` Recording — `M6-PO-05` Preserved + `M6-PO-10-A1`–`A6`, `M6-PO-10-B1`/`B2`/`B2-C1`, `M6-PO-10-C1`/`C2`, `M6-PO-10-D1`–`D4`, `M6-PO-10-E1`–`E4`, & `M6-PO-10-F1`–`F3` `APPROVED`; Documentation-Only Synchronization Preserving `GOV-001`–`GOV-038` Totals `15 / 8 / 15`, `GOV-004`, `GOV-006`, `GOV-010`, `GOV-015` Disabled, and `GOV-024` `PENDING SPECIALIST REVIEW`):** Following M6.5 merge (`PR #21`, commit `fa02a290905a6d14fe0b817333ce6e3d5cbc7fa5`, CI Run `50288600354` `4/4` green) and the M6.6 planning/readiness audits, the Product Owner formally approved `M6-PO-10-A1` through `M6-PO-10-F3` (alongside previously approved `M6-PO-05` Option A) governing future M6.6 implementation (**documentation-only reconciliation; zero application code, migrations, permissions, role seeds, or tests modified, and M6.6 implementation NOT yet authorized**):
    - **`M6-PO-10-A1` — Bounded Internal ResearchOps Project Creation (`D-02` Resolved):**
      - **Status:** `APPROVED` (`2026-12-18`)
      - **Decision statement:** Permit `industryops.sponsored_projects.manage` callers (notably `industry_relations_officer`, who lacks general `researchops.projects.create`) to trigger atomic `ResearchProject` creation strictly through the bounded internal service adapter `researchops.services.create_project_for_sponsorship(...)` without modifying `backend/apps/permissions/catalog.py`, enabling `GOV-015`, or granting `/researchops/*` UI/API project creation access. Inside the adapter, enforce `ScopeResolver` `(campus_id, department_id)` bounds, explicit `OWNED_ONLY` denial (`403`), initial `{DRAFT, PROPOSED}`-only status, `GOV-004` / `max_research_projects` / `max_student_projects` / fail-closed `INNOVATION` quota rules, and zero `trusted_internal` bypasses over scope, `GOV-004`, or direct `IN_PROGRESS` creation.
    - **`M6-PO-10-A2` — Strict `SponsoredProject` Read RBAC:**
      - **Status:** `APPROVED` (`2026-12-18`)
      - **Decision statement:** Gate all `SponsoredProject` reads (`GET /api/v1/industryops/sponsored-projects/` and `/{id}/`) strictly on `industryops.sponsored_projects.manage` ONLY. Roles holding only `industryops.companies.view`, `industryops.outcomes.manage`, `industryops.visits.manage`, or `researchops.*` without `.sponsored_projects.manage` MUST receive `403 PERMISSION_DENIED`.
    - **`M6-PO-10-A3` — Scoped Non-Financial `CollaborationOutcome` Read RBAC:**
      - **Status:** `APPROVED` (`2026-12-18`)
      - **Decision statement:** Gate `CollaborationOutcome` reads (`GET /api/v1/industryops/outcomes/` and `/{id}/`) on **`industryops.outcomes.manage` OR (`analytics.dashboard.view` AND (`researchops.publications.verify` OR `researchops.patents.verify` OR `organization.audit.view`))**, enforcing fail-closed `(campus_id, department_id)` `ScopeResolver` bounds (`research_director` & `auditor` `TENANT`, `research_coordinator` & `department_head` `DEPARTMENT`; `read_only_user`, `faculty_member`, `lab_*`, `inventory_manager`, and `.companies.view`-only roles excluded `403`). All outcome writes (`POST`/`PATCH`) remain strictly `industryops.outcomes.manage` ONLY.
    - **`M6-PO-10-A4` — Sponsorship Financial Confidentiality:**
      - **Status:** `APPROVED` (`2026-12-18`)
      - **Decision statement:** Keep `sponsorship_amount_paise` strictly confidential to callers holding `industryops.sponsored_projects.manage` inside authorized `(campus_id, department_id)` scope. Never expose `sponsorship_amount_paise` (or derived financial amounts) on `/api/v1/industryops/outcomes/*`, outbox payloads, notifications, or non-`.sponsored_projects.manage` projections/endpoints.
    - **`M6-PO-10-A5` — Statement of Work (SOW) Endpoint Isolation & Shared Download Gap Remediation:**
      - **Status:** `APPROVED` (`2026-12-18`)
      - **Decision statement:** Gate SOW upload (`POST /api/v1/industryops/sponsored-projects/{id}/sow/upload-url/`) and confirmation (`POST /api/v1/industryops/sponsored-projects/{id}/sow/confirm/`) **exclusively on dedicated sponsorship SOW routes**, and gate SOW downloads (`/sow/download-url/` AND retained shared `GET /api/v1/documents/{file_id}/download-url/` for SOW files) **exclusively on `industryops.sponsored_projects.manage` + sponsorship `(campus_id, department_id)` `ScopeResolver` authorization**. Generic `POST /api/v1/documents/upload-url/` and `POST /api/v1/documents/{file_id}/confirm/` MUST reject `sow`/`sponsored_project` fail-closed. Engineering must ensure the `industryops/services/documents.py` (and `documents/services.py` SOW `require_complete_pdf=True`) confirmation/read fall-through and `sponsored_project_id` handling on `/companies/{id}/documents/` stay closed *(remediation subsequently implemented and merged in M6.6 Stage 1, PR #23)* so SOWs never enter `/companies/{id}/documents/` (`companies.view` excluded `403`), valid company documents continue to enforce company-document permissions (`industryops.companies.manage` / `.view`) via `/companies/{id}/documents/` and authorized shared downloads, valid MoU (`industryops.mous.manage`) and internship certificate (`industryops.internships.manage`) workflows remain preserved, and unknown, unlinked, outcome, or unrecognized IndustryOps resources fail closed cleanly.
    - **`M6-PO-10-A6` — Defer ResearchOps Project "Sponsored By" Badge to Phase 7:**
      - **Status:** `APPROVED` (`2026-12-18`)
      - **Decision statement:** Defer rendering the "Sponsored By" cross-module indicator on `/researchops/projects/[id]` (`AC-IND-05`) to **Phase 7 (`M7` / cross-module UI)** so M6.6 modifies zero ResearchOps frontend views or `researchops` read RBAC contracts.
    - **`M6-PO-10-B1` & `M6-PO-10-B2` / `M6-PO-10-B2-C1` — Hybrid Organizational Scope & Strict Single-Scope Consistency:**
      - **Status:** `APPROVED` (`2026-12-18`)
      - **Decision statement:** Adopt **Option B1-D** (`sponsored_projects`) and **Option B2-C** (`collaboration_outcomes`) hybrid organizational scoping via an additive M6.6 migration adding nullable `campus_id` and `department_id` (`CHECK (department_id IS NULL OR campus_id IS NOT NULL)` + composite FKs to `campuses` & `departments` `ON DELETE RESTRICT`), deterministic backfill from linked records inside `_temporary_owner_policies` migration context, and strict `D-07` fail-closed `ScopeResolver` visibility: **`TENANT`** accesses all tenant records including historical `(NULL, NULL)` rows; **`CAMPUS`** / **`DEPARTMENT`** access strictly matching assigned org bounds (`(NULL, NULL)` excluded); **`OWNED_ONLY`** denied (`403`). Non-`TENANT` callers CANNOT create `(NULL, NULL)` institution-wide records (`400`/`403`); omitted `campus_id` with supplied `department_id` auto-resolves from `Department` inside active tenant. Under **`M6-PO-10-B2-C1` (Strict Single-Scope Consistency)**: linked `ResearchProject` `(campus_id, department_id)` MUST match `SponsoredProject` scope **exactly** (`(NULL, NULL)` requires matching `(NULL, NULL)`); linked `MouAgreement` `(campus_id, department_id)` MUST enclose child sponsorship/outcome scope (`(NULL, NULL)` encloses any tenant scope; campus encloses matching campus or child dept; dept encloses exact dept); multiple linked records on a `CollaborationOutcome` (`sponsored_project_id`, `mou_id`, `research_project_id`, `publication_id`, `patent_id`) MUST agree without cross-campus or conflicting department pairs (`400`); organizational ownership MUST NEVER be inferred from `Company.owner_membership_id` or company city/address; historical rows without determinable ownership remain `(NULL, NULL)` `TENANT`-only.
    - **`M6-PO-10-C1` & `M6-PO-10-C2` — Inline Creation Types & Linkable `ResearchProject` Rules:**
      - **Status:** `APPROVED` (`2026-12-18`)
      - **Decision statement (`C1-B` & `C2-B`):**
        1. **`M6-PO-10-C1-B` (All 3 `ADR-008` Inline Project Types Supported):** Atomic inline creation supports `FACULTY_RESEARCH` (mandatory `principal_investigator_id`, `max_research_projects` checked on create/PROPOSED), `INNOVATION` (strictly `DRAFT` initial status per `GOV-004` fail-closed rule), and `STUDENT_PROJECT` (optional PI, `max_student_projects` checked when `PROPOSED`). Inline `research_projects` can only start as `DRAFT` or `PROPOSED`.
        2. **`M6-PO-10-C2-B` (Linkable Existing `ResearchProject` Rules & Selector):** Linking an existing `ResearchProject` is 1:1 (`uq_sponsored_research_project` -> `409 DUPLICATE_RESOURCE` on reuse), requires exact org-scope match (`B2-C1`), permits statuses **`DRAFT`, `PROPOSED`, `UNDER_REVIEW`, `APPROVED`, `IN_PROGRESS`, `ON_HOLD`**, plus **`COMPLETED` strictly when creating a retrospective `COMPLETED` sponsorship (`D1-B` historical backfill)**, and permanently excludes `CANCELLED` and `REJECTED` (`409 INVALID_STATE_TRANSITION`). Provide bounded paginated selector `GET /api/v1/industryops/research-projects/options/` backed by `researchops.selectors.list_sponsorable_research_projects_queryset(...)` (gated on `.sponsored_projects.manage` + caller `ScopeResolver`). Independent ResearchOps and IndustryOps lifecycles remain preserved.
    - **`M6-PO-10-D1`..`D4` — SponsoredProject Lifecycle, Financial Mutability, Company/MoU Rules & PDF-Only SOWs:**
      - **Status:** `APPROVED` (`2026-12-18`)
      - **Decision statement (`D1-B`, `D2-A`, `D3`, `D4-A`):**
        1. **`M6-PO-10-D1-B`:** Creation defaults to `PROPOSED`, permits initial `ACTIVE` or direct historical `COMPLETED` backfill (`end_date` required `<= tenant_local_today` on direct `COMPLETED`; initial `CANCELLED` rejected `400`). Allowed transitions: `PROPOSED -> ACTIVE | CANCELLED`, `ACTIVE -> COMPLETED | CANCELLED`; **`COMPLETED`** and **`CANCELLED`** are terminal (`409 INVALID_STATE_TRANSITION`; `CANCELLED` immutable; `DELETE -> 405`). Completing a sponsorship does NOT require closing the linked `ResearchProject`, and cancelling never mutates the linked `ResearchProject`.
        2. **`M6-PO-10-D2-A`:** `sponsorship_amount_paise > 0` integer paise (`GOV-006`; zero/negative `400`; in-kind deferred). Freely editable in `PROPOSED`; editable in **`ACTIVE` ONLY when `expected_updated_at` matches (`409 CONFLICT`) AND non-blank `amendment_reason` is supplied and recorded in `audit_logs`**; immutable in `COMPLETED` / `CANCELLED` (`409`).
        3. **`M6-PO-10-D3`:** Target `Company` MUST NOT be `INACTIVE` (`400`) on creation or company reassignment (`PROSPECT`/`ACTIVE` allowed). Optional `mou_id` on create/reassign MUST belong to the same tenant, match `company_id`, enclose sponsorship org scope, and hold `ACTIVE` or `EXPIRING_SOON` (`400` otherwise, except historical `EXPIRED`/`RENEWED` MoUs permitted solely during direct `COMPLETED` backfill when tenant/company/scope agree). Existing sponsorships stay valid and readable if a partner later becomes `INACTIVE` or an MoU expires/renews/terminates.
        4. **`M6-PO-10-D4-A`:** SOW uploads (`sow_document_id`) are **strictly PDF-only** (`.pdf` + `application/pdf`, `<= 25 MB`) enforcing server-side content/header/structure/`%%EOF`/truncation verification (`require_complete_pdf=True` on confirm), ClamAV scan & quarantine, private S3 60–300s presigned download URLs, and `.sponsored_projects.manage` + org scope on both dedicated SOW endpoints and `/api/v1/documents/{file_id}/download-url/` (`405` on delete; never exposed on `/companies/{id}/documents/`).
    - **`M6-PO-10-E1`..`E4` — CollaborationOutcome Integrity, Verification, Standalone Types & Attachment Deferral:**
      - **Status:** `APPROVED` (`2026-12-18`)
      - **Decision statement (`E1-A`, `E2-A`, `E3`, `E4-A`):**
        1. **`M6-PO-10-E1-A`:** Log-only audited `CollaborationOutcome` lifecycle (non-financial metadata fixes require matching `expected_updated_at` -> `409 CONFLICT` under `.outcomes.manage` inside `B2` org scope; zero `DELETE` `405`).
        2. **`M6-PO-10-E2-A`:** Every linked FK MUST satisfy tenant + single-scope consistency (`B2-C1`): linked `publication_id` and `patent_id` MUST have **`verification_status == 'VERIFIED'`** (`400` for `SUBMITTED`/`REJECTED`); `research_project_id` MUST NOT be `CANCELLED`/`REJECTED`; `sponsored_project_id` (not `CANCELLED` at link time) and `mou_id` MUST belong to the selected `company_id` (using `MOU` active/expiring or matching historical scope); target `company_id` MUST NOT be `INACTIVE` on create (`400`), while existing outcome links remain preserved if records later change status.
        3. **`M6-PO-10-E3`:** Standalone company-only outcomes (`CONSULTANCY`, `LAB_SETUP`, `PROTOTYPE_DELIVERED`, `PLACEMENT_CONVERSION`, `OTHER`) require `achieved_date <= tenant_local_today`, explicit non-`TENANT` placement within caller org scope (no inference from company location/owner), zero student PII (`GOV-024`), and aggregate/manual `PLACEMENT_CONVERSION` strictly decoupled from M6.4 `StudentInternship.converted_to_full_time` (`M6-PO-08-D`).
        4. **`M6-PO-10-E4-A`:** Outcome document attachments (`industry_documents.collaboration_outcome_id`) remain **deferred out of M6.6** (`industry_documents` schema unchanged).
    - **`M6-PO-10-F1`..`F3` — Idempotency, Outbox Telemetry & Zero M6.6 P0 User Notifications:**
      - **Status:** `APPROVED` (`2026-12-18`)
      - **Decision statement (`F1-A`, `F2`, `F3-B`):**
        1. **`M6-PO-10-F1-A`:** **`Idempotency-Key` header is MANDATORY** (`400 VALIDATION_ERROR` if missing) with `24h` response replay, PG transaction advisory lock, and **`422 IDEMPOTENCY_KEY_MISMATCH`** on `POST /api/v1/industryops/sponsored-projects/`. Optional on `POST /outcomes/` and `/sow/*`.
        2. **`M6-PO-10-F2`:** Persist canonical outbox events atomically inside `@transaction.atomic()`: `industryops.sponsored_project.created` (`spon_cr:{sponsored_project_id}`), `industryops.sponsored_project.completed` (`spon_cmp:{sponsored_project_id}`), `industryops.sponsored_project.cancelled` (`spon_can:{sponsored_project_id}`), and `industryops.outcome.recorded` (`out_rec:{outcome_id}`). Event payloads MUST strictly **omit `sponsorship_amount_paise`, SOW metadata, B2B contact PII, and student PII**.
        3. **`M6-PO-10-F3-B` (Telemetry-Only Notifications — Zero M6.6 P0 User Alerts):** All four M6.6 domain events resolve **zero notification recipients (`recipient_membership_ids = []`) — strictly `telemetry-only` / zero M6.6 `P0` user In-App or Email notifications** (superseding prior `Wave 4`/`5` P0 recipient tables for `industryops.sponsored_project.created` and `industryops.outcome.recorded` in `NOTIFICATION_SPECIFICATION.md §3.4`, `BUSINESS_LOGIC_SPECIFICATION.md`, and `INTEGRATION_ARCHITECTURE.md`, with any future user alerts deferred to `P1`). All M6.6 writes still emit immutable `AuditService` audit logs (`expected_updated_at`, amendment reasons) and analytics cache-invalidation/telemetry events.
  - **Phase 7 Complete Engineering Baseline (`main` `a2ff0a96`, CI `53331054872`) & Closure Remediation Decisions:** All approved Phase-6 deliverables (`M6.0`–`M6.8`, `PR #18`–`#30`) plus Phase 7 engineering deliveries `P7.1` (`PR #31`), `P7.3` (`PR #32`), `P7.6` (`PR #33`), `P7.7` (`PR #34`), `GOV-004` docs ([PR #35](https://github.com/muskan-kumar-ece/labops/pull/35)), `P7.2` ([PR #36](https://github.com/muskan-kumar-ece/labops/pull/36), `12d1da53`, CI [`53002932655`](https://github.com/muskan-kumar-ece/labops/actions/runs/53002932655) `4/4` green), `P7.4 Stage A` ([PR #38](https://github.com/muskan-kumar-ece/labops/pull/38), `e6d1ba01`, CI [`53328749652`](https://github.com/muskan-kumar-ece/labops/actions/runs/53328749652) `4/4` green), and `P7.4 Stage B` ([PR #37](https://github.com/muskan-kumar-ece/labops/pull/37), `main` `a2ff0a96`, CI [`53331054872`](https://github.com/muskan-kumar-ece/labops/actions/runs/53331054872) `4/4` green) are merged on `main`. Under **Phase 7 Closure Remediation** Product Owner decisions (preserving `GOV-001`–`GOV-038` register totals `15 / 8 / 15` untouched):
    1. **`P7.5` Workflow D Formal Deferral (`GOV-024`):** Formally defer `P7.5` (`AC-XMOD-D`) until Indian Legal Counsel resolves `GOV-024`, keeping runtime fail-closed enforcement (`403 GOVERNANCE_POLICY_PENDING`, [PHASE_7_GOV024_DEFERRAL_RECORD.md](./PHASE_7_GOV024_DEFERRAL_RECORD.md)).
    2. **Auditor View-Only Confirmation (`catalog.py` Authoritative):** Reconcile contradictory documentation so `auditor` holds strictly view-only permissions (`organization.audit.view`, `billing.subscription.view`, `labops.*.view`, `researchops.projects.view`, `industryops.companies.view`, `analytics.dashboard.view`) with **zero** export permissions (`organization.exports.manage` and `analytics.reports.export` denied).
    3. **Phase 8 Strictly On Hold (`NOT STARTED`):** Defer Unified Analytics (`/api/v1/analytics/*`), composite section RBAC, analytical vs. org archive export rules, non-PII `P7.5` aggregate handling, and Recharts (`90`-day trend default) cleanly to separate future Phase 8 authorization while preserving `GOV-005` export restrictions.
- **Strictly Preserved Open Specialist & Production Gates:** External specialist approvals (`GOV-006`–`008` CA/Legal, `GOV-012` trademark, `GOV-015`–`019` Security Owner, `GOV-020`–`025` Legal/DPDP) and vendor/numeric commercial locks (`GOV-003`/`G4-Q4`/`G4-Q5`, `GOV-013`, `GOV-026`–`031`) remain completely open with zero auto-approvals; staging `provision_innovation_entitlements --verify-only` check requires configured staging DB access before live activation; full production readiness is **not** established or claimed.
