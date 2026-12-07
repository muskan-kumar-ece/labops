# LabOps — Phase-4 Readiness Assessment & Execution Plan

**Assessment & Plan Date:** 2026-12-01  
**Target Phase:** `PHASE-4` — **LabOps MVP (Module A)** ([IMPLEMENTATION_ROADMAP.md §3](./IMPLEMENTATION_ROADMAP.md))  
**Upstream Baseline:** Phase-3 Formally Closed (`PASS` at CI-verified HEAD `471a8d87c1f033aae9a28746e07694a7d7929652`, closure commit `dec118acabc72c290b72ff5ba923c96bd128038e`, GitHub Actions Run [`46480466827`](https://github.com/muskan-kumar-ece/labops/actions/runs/46480466827))  
**Master PRD (`docs/labops-master-prd-architecture.md`):** **UNCHANGED** (`E1E42ACE48537281A15A95CDB0BC2067B063673E3FC3628EFE852A2C87F0E1C1`)  
**Phase Status:** **`PHASE-4 FORMALLY CLOSED (ENGINEERING SCOPE) — M4.7 MERGED & POST-MERGE CI VERIFIED; PHASE-5 KICKOFF AUTHORIZED`**  
**Primary Sources:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) · [GOVERNANCE_DECISION_REGISTER.md](./GOVERNANCE_DECISION_REGISTER.md) (`GOV-003`, `GOV-009`, `GOV-010`, `GOV-014`, `GOV-032`–`037`) · [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md) · [MODULE_DEPENDENCIES.md](../01-architecture/MODULE_DEPENDENCIES.md) · [DATA_DICTIONARY.md §4](../02-database/DATA_DICTIONARY.md) · [LABOPS_SPECIFICATION.md](../04-modules/LABOPS_SPECIFICATION.md) · [SUBSCRIPTION_BILLING_SPECIFICATION.md §3](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md) · [ANALYTICS_REPORTING_SPECIFICATION.md](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md) · [ACCEPTANCE_CRITERIA.md §3](../09-quality/ACCEPTANCE_CRITERIA.md)

---

## 1. Phase Identification & Finalized Governance Decisions (`2026-12-01`)

**Phase Name:** `PHASE-4` — **LabOps MVP (Module A)**  
**Intended Objective:** Deliver complete `P0` Laboratory Operations Management (`laboratories`, `assets` + 128-bit+ QR, `maintenance_*`, `calibration_*`, `inventory` atomic stock ledger & adjustments, `suppliers`/`purchase_records`, `btree_gist` `bookings` w/ `FOLLOW_LAB_LOCK`, `import_jobs` `.csv`/`.xlsx` bulk asset import, and the Phase-4 basic operational dashboard summary), supported by foundational referential integrity for optional `research_project_id` links.

### Product Owner Decisions Approved (`2026-12-01`)

| Decision ID | Scope Summary | Status (`2026-12-01`) | Explicit Exclusions / Preserved Boundaries |
|---|---|---|---|
| **`GOV-036`** | **Minimal `researchops.ResearchProject` Foundation in Phase 4:** Create a minimal foundational `researchops.ResearchProject` model inside `apps/researchops` during Phase 4 solely for PostgreSQL composite FK `(tenant_id, id)` referential integrity (`bookings.research_project_id`, `stock_transactions.research_project_id`) with Tier-3 `FORCE RLS`, reversible migration support, and minimal read-only selector interfaces. | **`APPROVED`** | **Zero** ResearchOps workflows, UI routes (`/researchops/*`), research dashboards, or faculty/student/guide/funding/IP lifecycle code (`PHASE-5` remains deferred and separately authorized). |
| **`GOV-037`** | **LabOps Dashboard Delivery Split (`AC-LAB-10` Resolved):** Phase 4 delivers the basic scoped operational dashboard (`GET /api/v1/labops/dashboard/` implementing the `11` operational summary cards in [LABOPS_SPECIFICATION.md §3.8](../04-modules/LABOPS_SPECIFICATION.md#L135-L155)); **Phase 8** retains historical trends, unified analytics, the full **`12` LabOps analytics KPIs** in `§4.2` (`Avg Maintenance Resolution Time (Hrs)`, `Booking Cancellation Rate (%)`, and multi-dimensional utilization/spend analysis within the `38`-metric platform analytics dictionary: `6` Unified + `12` LabOps + `11` ResearchOps + `9` IndustryOps), Recharts visualizations, and Redis analytics caching + outbox invalidation. | **`APPROVED`** | **Do NOT** pull Phase-8 historical trends, `38`-metric analytics engine, advanced visualizations, Redis dashboard cache, or scheduled report digests into Phase 4. |
| **`GOV-003`** *(Sub-Decision)* | **`max_assets` Non-Retired Counting Rule:** `max_assets` quota excludes assets whose `operational_status IN ('DECOMMISSIONED', 'DISPOSED')`; all other eligible assets (`ACTIVE`, `UNDER_MAINTENANCE`, `INACTIVE`) count per canonical lifecycle rules; decommissioned and disposed records **remain preserved permanently** (zero historical deletion). Must be consistent across usage calculation, advisory-locked reservation, bulk import, lifecycle transitions, and regression tests. | **Counting Rule `APPROVED`** *(Overall `GOV-003` remains **`PENDING`**)* | Numeric `max_assets` tier limits (`250`/`1,000`/`5,000`, etc.), add-on unit prices, `max_companies` rules, and optional `max_student_profiles` caps remain **`PENDING`** and must **not** be invented or hardcoded. |

---

## 2. Phase-3 Dependencies Satisfied & Remaining Upstream Technical Tasks

| Dependency Area | Satisfied Phase-1–3 Evidence (`dec118ac` / Run `46480466827`) | Required Phase-4 Startup Wiring |
|---|---|---|
| **Multi-Tenancy, Hierarchy & RBAC** | `tenants`, `campuses`, `departments`, `memberships`, `tenant_context()`, `FORCE RLS` (`23` tables), `ScopeResolver`, `52` canonical permissions (including active `labops.*` permissions), `15` active roles. | Inherit `TenantScopedModel`, composite tenant FKs, and `ScopeResolver` across all 25 LabOps tables + minimal `research_projects`. |
| **Transactional Outbox (`M3.1`)** | `apps/outbox` (`OutboxService.publish`, `claim_outbox_batch()`, Beat sweep) & `apps/integrations`. | Emit `labops.maintenance.*`, `labops.calibration.*`, `labops.inventory.low_stock`, and `labops.booking.*` cleanly (`notifications_v1` already subscribes to `labops.*`). |
| **Private S3 Document Pipeline (`M3.2`)** | `apps/documents` (`FileRecord`, presigned upload/confirm/download, magic bytes, SHA-256, `max_storage_bytes`). | Attach asset manuals/docs, maintenance proofs, calibration certificates, supplier purchase bills, and bulk-import source/error CSV files. |
| **Subscriptions & Quota Engine (`M3.3`)** | `apps/subscriptions`, `apps/core/quotas.py` (`SubscriptionActiveWriteRequired`, `pg_advisory_xact_lock`, `EntitlementKey.MAX_LABORATORIES` / `MAX_ASSETS`). | Extend Layer-0 `apps/core/quotas.py` with a usage-counter registry (preserving `.importlinter` `Layer 1 -> 0` separation) for `max_laboratories` and non-retired `max_assets` (`operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')`). |
| **Shared UI & OpenAPI Tooling (`M3.6`)** | `DataTable`, `ServerPagination`, `ConfirmDialog`, `DateRangePicker`, `FileUploader`, `NotificationBell`, `SubscriptionBanner`, `drf-spectacular` + `openapi-typescript`. | Reuse primitives across `(platform)/labops/*` and `/q/[qrIdentifier]`, regenerating `openapi-v1.yaml` and `v1.ts`. |
| **PostgreSQL Extensions & Tooling** | CI initializes `btree_gist` & `pgcrypto` under `01-init-roles-and-extensions.sql`. | Add vetted `.xlsx` safe streaming parser (e.g., `openpyxl`) + QR image library (e.g., `qrcode`/`segno`) to `backend/requirements.txt` (`pip-audit` clean) inside `M4.1`. |

---

## 3. Dependency-Ordered Milestone Execution Plan (`M4.1` – `M4.7`)

Each milestone below is structured to be implemented and verified sequentially when Phase 4 is explicitly authorized.

### Milestone `M4.1` — Startup Contracts, Minimal `ResearchProject` Model & Quota Hook Architecture

| Dimension | Specification |
|---|---|
| **Objective** | Establish acyclic `LabOps ↔ ResearchOps` and `Subscriptions ↔ LabOps` startup contracts, add minimal `researchops.ResearchProject` foundation (`GOV-036`), and add vetted `.xlsx`/QR runtime packages. |
| **Scope** | Minimal `apps/researchops/models.py` (`ResearchProject` only), reversible `apps/researchops/migrations/0001_initial.py` + `0002_research_project_constraints_rls.py`, read-only selector interface (`apps/researchops/selectors.py`), Layer-0 `apps/core/quotas.py` usage-counter registry implemented by `apps/labops` (`max_laboratories`, non-retired `max_assets` excluding `DECOMMISSIONED`/`DISPOSED` per `GOV-003`), and `backend/requirements.txt` updates for safe `.xlsx` parsing and QR label image generation. |
| **Dependencies** | Phase-3 closed baseline (`dec118ac`); `GOV-036` (`APPROVED`), `GOV-003` `max_assets` sub-decision (`APPROVED`). |
| **Expected Deliverables** | Minimal migrated `research_projects` table with Tier-3 `FORCE RLS`, composite uniqueness `(tenant_id, id)`, read selector checking tenant-active project state, Layer-0 usage counter registry, updated `requirements.txt` passing `pip-audit`. |
| **Database / API / Frontend** | **DB:** `research_projects` table (`§5.3` core columns, composite FK to `departments(tenant_id, campus_id, id)` & `memberships(tenant_id, id)`, Tier-3 `FORCE RLS`). **API/Frontend:** None (internal backend contracts only). |
| **Security Requirements** | `.importlinter` keeps `researchops` dependency-free of `labops`/`industryops` (`5/5` contracts kept); `ResearchProject` selector fails closed outside `tenant_context(tenant_id)`; cross-tenant UUID lookup returns `None`/`404`. |
| **Tests** | Unit tests for Layer-0 quota usage registry & `ResearchProject` selector fail-closed behavior; `.importlinter` contract check; `pip-audit` zero CVEs; PG 16 migration/RLS isolation test on `research_projects`. |
| **Acceptance Criteria** | `apps.labops` can reference `research_projects(tenant_id, id)` and call `ResearchProject` read selector and `assert_entitlement_quota` without circular imports or DAG violations. |
| **Exit Gate** | Clean `ruff`, `mypy`, `lint-imports`, `bandit`, `pip-audit`, and `manage.py makemigrations --check --dry-run`. |
| **Deferred Functionality** | All ResearchOps UI (`/researchops/*`), workflows, proposals, `faculty_profiles`, `student_profiles`, `project_guides`, milestones, funding, publications, patents, and research dashboards (`PHASE-5`). |

---

### Milestone `M4.2` — 25-Table LabOps Schema, `FORCE RLS`, Immutability & `btree_gist` Constraints

| Dimension | Specification |
|---|---|
| **Objective** | Author reversible migrations and ORM models for all `25` P0 LabOps tables (`DATA_DICTIONARY.md §4.1–§4.25`) under `labops_migrator` with PostgreSQL `FORCE RLS`, exclusion constraints, and ledger immutability. |
| **Scope** | Django models & migrations for `laboratory_types`, `laboratories`, `asset_categories`, `assets`, `asset_documents`, `asset_assignments`, `asset_transfers`, `asset_status_history`, `maintenance_tickets`, `maintenance_assignments`, `maintenance_records`, `maintenance_attachments`, `calibration_providers`, `calibration_records`, `inventory_categories`, `consumables`, `inventory_locations`, `inventory_balances`, `stock_transactions`, `stock_adjustments`, `suppliers`, `purchase_records`, `bookings`, `booking_approvals`, and `import_jobs`. |
| **Dependencies** | `M4.1` (`research_projects(tenant_id, id)` composite FK target ready). |
| **Expected Deliverables** | Complete `apps/labops/models.py` + `migrations/0001_initial.py` + `0002_labops_constraints_rls_and_triggers.py` + Stage 7a CI verification update (asserting `56` total domain tables and `49` `FORCE RLS` tables cleanly, incl. minimal `research_projects`). |
| **Database / API / Frontend** | **DB:** Tier-3 `FORCE RLS` (`tier3_rls_runsql`) on all 25 tables; composite hierarchy & `research_project_id` FKs; partial unique indexes (`uq_asset_active_custodian`, `uq_calib_latest`, `uq_maint_current_tech`); `bookings` `time_slot` (`TSTZRANGE`) + `btree_gist` `EXCLUDE USING gist` on `(tenant_id, asset_id, time_slot)` & `(tenant_id, laboratory_id, time_slot)` for `status IN ('APPROVED', 'CHECKED_IN')`; `REVOKE UPDATE, DELETE` from `labops_app` + `prevent_immutable_mutation()` on `stock_transactions`, `asset_status_history`, and `booking_approvals` (+ `asset_transfers`). **API/Frontend:** None. |
| **Security Requirements** | Zero `BYPASSRLS` grants; strict composite FKs preventing cross-tenant FK injection across campuses/departments/labs/assets/file_records/research_projects; `labops_app` blocked from `UPDATE`/`DELETE` on immutable ledgers. |
| **Tests** | Migration AST & SQL grammar unit tests (`test_migrations_and_sql.py` patterns); Stage 7a populated-DB rollback/re-apply on PG 16; PG 16 RLS isolation tests inserting/selecting/updating across Tenant A vs Tenant B on every new tenant table. |
| **Acceptance Criteria** | Zero migration drift (`makemigrations --check`), populated Stage 7a rollback passes on PG 16, and every tenant-scoped LabOps table passes fail-closed & cross-tenant RLS checks under `labops_app`. |
| **Exit Gate** | All 25 tables + constraints + triggers + Stage 7a PG 16 checks pass cleanly before exposing service/API endpoints. |
| **Deferred Functionality** | `PSC-01` (`laboratory_documents`) and `PSC-02` (`maintenance_tickets.ticket_type` & `preventive_maintenance_schedules`) excluded per `GOV-010`. |

---

### Milestone `M4.3` — Laboratories, Equipment/Assets, 128-bit+ QR & Lifecycle Quota Rules

| Dimension | Specification |
|---|---|
| **Objective** | Deliver laboratory types/registry, equipment/asset management, server-assigned 128-bit+ QR codes with label generation & authenticated lookup, custodian assignments, atomic transfers, operational-history deletion guard, and non-retired `max_assets` quota recalculation. |
| **Scope** | Laboratory types & laboratories CRUD (`max_laboratories` check + `lock_contained_assets`); asset categories & assets CRUD (`max_assets` excluding `DECOMMISSIONED`/`DISPOSED`, preserving retired records without deletion per `GOV-003`); printable QR labels + authenticated `/api/v1/labops/qr/{qr}/` & `/q/[qrIdentifier]` routing; `asset_documents` links via `apps/documents`; custodian assignments (`unassigned_at IS NULL` single active check); atomic transfers (`asset_transfers` + upcoming booking impact warning); operational status transitions (`asset_status_history`, recalculating `max_assets`); history-checked deletion guard (`409 ASSET_HAS_OPERATIONAL_HISTORY`). |
| **Dependencies** | `M4.1`, `M4.2`, `apps/documents`, `apps/core/quotas`. |
| **Expected Deliverables** | Services, serializers, RBAC + `ScopeResolver`-enforced ViewSets under `/api/v1/labops/{laboratory-types,laboratories,asset-categories,assets,qr}/`, and `(platform)/labops/{laboratories,assets}/` + `/q/[qrIdentifier]` UI. |
| **Database / API / Frontend** | **DB:** Writes across `laboratory_types`, `laboratories`, `asset_categories`, `assets`, `asset_documents`, `asset_assignments`, `asset_transfers`, `asset_status_history`. **API:** Lab, asset, transfer, assignment, status, QR lookup, printable QR label download, and `SubscriptionActiveWriteRequired` guards. **FE:** Lab registry, Asset catalog + detail tabs, printable QR label dialog, mobile `/labops/scan` & authenticated `/q/[qrIdentifier]` flow. |
| **Security Requirements** | Unauthenticated `/q/{qr}` redirects strictly to `/login?next=/q/{qr}` disclosing zero asset metadata (`401`/`302` guard); cross-tenant QR scan returns `404`; QR token uses `secrets.token_urlsafe(16)` (>=128-bit entropy); transfers verify caller `ScopeResolver` rights on both source and target labs; hard delete blocked (`409`) whenever operational history exists. |
| **Tests** | `AC-LAB-01`, `AC-LAB-02`, `AC-LAB-03`; lifecycle transition tests verifying `DECOMMISSIONED`/`DISPOSED` frees `max_assets` headroom while preserving DB records and reactivation re-checks quota; atomic transfer rollback test; QR unauthenticated non-disclosure & cross-tenant `404` tests. |
| **Acceptance Criteria** | All `AC-LAB-01`–`AC-LAB-03` tests and `GOV-003` asset lifecycle quota recalculation checks pass on PG 16. |
| **Exit Gate** | Assets create, transfer, lock history, count accurately under non-retired `max_assets` (`operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')`), and resolve QR securely across desktop and mobile flows. |
| **Deferred Functionality** | Laboratory-level general document attachments (`PSC-01`). |

---

### Milestone `M4.4` — Corrective Maintenance & Calibration Tracking

| Dimension | Specification |
|---|---|
| **Objective** | Deliver end-to-end corrective maintenance ticket workflow and non-certification calibration recordkeeping with atomic `is_latest` integrity and Beat alerts. |
| **Scope** | `maintenance_tickets` (`MNT-YYYY-NNNN` generation), triage (`IN_REVIEW`), technician assignment (`maintenance_assignments`), vendor parts pause (`WAITING_PARTS`), repair log entries (`maintenance_records` cost in paise), attachments (`maintenance_attachments`), asset outage (`UNDER_MAINTENANCE` flagging upcoming `APPROVED`/`PENDING` bookings `impact_flagged = true` & emitting outbox alerts), resolution/closure checks; plus `calibration_providers`, immutable `calibration_records`, atomic `is_latest` flip, and daily Beat `due_soon` / `overdue` outbox sweep. |
| **Dependencies** | `M4.2`, `M4.3`, `apps/outbox`, `apps/documents`. |
| **Expected Deliverables** | Maintenance & calibration services/endpoints under `/api/v1/labops/{maintenance,calibration,calibration-providers}/`, Celery Beat daily calibration alert task, and UI views (`kanban`/`table`, repair log modal, calibration log + alert badges). |
| **Database / API / Frontend** | **DB:** Maintenance & calibration tables (`§4.9–§4.14`) + atomic lock flipping `calibration_records.is_latest`. **API:** Create/assign/log-record/resolve/close/cancel endpoints; provider & calibration endpoints (`is_latest` read filter). **FE:** Maintenance queue + ticket detail + repair cost form; calibration provider/log pages + certificate PDF uploader/download. |
| **Security Requirements** | Self-closure restricted cleanly (`labops.maintenance.close` required; closing with zero `maintenance_records` returns `400`); old `calibration_records` mutations disallowed; `next_due_date >= calibrated_at` validated; `SubscriptionActiveWriteRequired` + `ScopeResolver` enforced. |
| **Tests** | `AC-LAB-04`, `AC-LAB-05`; concurrent calibration insert verifying single `is_latest = true` row per asset under `uq_calib_latest`; `freezegun` Celery Beat `due_soon` & `overdue` idempotent outbox dedup test; maintenance-outage `impact_flagged = true` propagation test. |
| **Acceptance Criteria** | `AC-LAB-04` and `AC-LAB-05` pass end-to-end; calibration history remains strictly immutable with exactly one `is_latest` row per calibrated asset. |
| **Exit Gate** | Maintenance closure requires repair records, outage propagates cleanly to bookings/outbox, and calibration alerts deduplicate cleanly across Beat re-runs. |
| **Deferred Functionality** | Preventive ticket tagging (`PSC-02` P1) and automated recurring PM schedules (`PSC-02` P2). |

---

### Milestone `M4.5` — Atomic Inventory Ledger, Adjustments, Suppliers & Purchases

| Dimension | Specification |
|---|---|
| **Objective** | Deliver consumable catalog, locations, suppliers, purchase records, row-locked atomic stock ledger (`SELECT ... FOR UPDATE`), approval-gated adjustments, optional `research_project_id` attribution on issue, and `low_stock` alerts. |
| **Scope** | `inventory_categories`, `consumables`, `inventory_locations`, `inventory_balances` locking, immutable `stock_transactions` (`OPENING`, `RECEIPT`, `ISSUE`, `RETURN`, `ADJUSTMENT_IN`, `ADJUSTMENT_OUT`), `stock_adjustments` (`PENDING -> APPROVED/REJECTED`), `suppliers`, `purchase_records` (w/ `file_records` bill upload), and `labops.inventory.low_stock` outbox event emission. |
| **Dependencies** | `M4.1` (`research_projects` selector for `stock_transactions.research_project_id`), `M4.2`, `M4.3`, `apps/outbox`, `apps/documents`. |
| **Expected Deliverables** | Inventory, supplier, purchase, and adjustment services/endpoints (`/api/v1/labops/{consumables,inventory-locations,stock-transactions,stock-adjustments,suppliers,purchase-records}/`) and corresponding UI tabs/pages. |
| **Database / API / Frontend** | **DB:** Row locks (`select_for_update()`) on `inventory_balances(tenant_id, consumable_id, location_id)` preventing negative stock; append-only `stock_transactions` enforced via trigger + `REVOKE UPDATE, DELETE`. **API:** Stock movement, adjustment decision, supplier, and purchase endpoints. **FE:** Consumables register + current balances + immutable ledger drawer + adjustment approval table + suppliers/purchases pages. |
| **Security Requirements** | Direct `UPDATE`/`DELETE` on `stock_transactions` blocked at PostgreSQL role/trigger level (`restrict_violation`); `lab_technician` blocked from approving `stock_adjustments` (`403`, requires `labops.inventory.adjust`); optional `research_project_id` verified in active `tenant_context` (`404` on cross-tenant UUID); `negative balance` blocked (`409 INSUFFICIENT_STOCK`). |
| **Tests** | `AC-LAB-06`, `AC-LAB-07`; real PG 16 `ThreadPoolExecutor` 10-thread concurrent stock-issue exhaustion test (`4` pass, `6` `409 INSUFFICIENT_STOCK`, final balance exact); trigger immutability test blocking `UPDATE`/`DELETE` as `labops_app`; low-stock threshold outbox emission test. |
| **Acceptance Criteria** | Zero race discrepancies under concurrent stock contention; `AC-LAB-06` and `AC-LAB-07` pass cleanly in PG 16 CI. |
| **Exit Gate** | Atomic stock ledger and supplier procurement pass concurrency, immutability, and RBAC checks. |
| **Deferred Functionality** | Inter-location stock transfer UI/paired `TRANSFER_OUT`/`TRANSFER_IN` workflow (`P1`). |

---

### Milestone `M4.6` — Bookings (`btree_gist` + `FOLLOW_LAB_LOCK`) & Bulk `.csv`/`.xlsx` Import (`import_jobs`)

| Dimension | Specification |
|---|---|
| **Objective** | Deliver room and asset bookings backed by PostgreSQL `btree_gist` `EXCLUDE` constraints and deterministic `FOLLOW_LAB_LOCK` / `EXCLUSIVE_INDEPENDENT` lock ordering (`GOV-009`), plus async CSV/XLSX bulk asset import (`import_jobs`). |
| **Scope** | `bookings` CRUD, overlap validation & approval (`booking_approvals`), `CHECK` enforcing single target (`LABORATORY` or `ASSET`), check-in/complete/cancel transitions, optional `research_project_id` link (`GOV-036`), `FOLLOW_LAB_LOCK` cross-level blocking (`GOV-009`), booking notifications; plus `import_jobs` template download, `.csv`/`.xlsx` upload, Celery `imports_exports` dry-run validation (`max_assets` headroom under `GOV-003`), formula-safe error CSV download, idempotent commit creating `assets` + `asset_status_history` + `qr_identifier`s. |
| **Dependencies** | `M4.1` (`research_projects` selector & `max_assets` quota hook), `M4.2`, `M4.3`, `apps/documents`, `apps/outbox`. |
| **Expected Deliverables** | `/api/v1/labops/{bookings,assets/imports}/` endpoints, deterministic advisory/row lock helper, async Celery import tasks, booking calendar + conflict UI, and 3-step CSV/XLSX import wizard UI. |
| **Database / API / Frontend** | **DB:** `btree_gist` exclusion constraints on `bookings`; `booking_approvals` append-only history; `import_jobs` status tracking (`PENDING -> PREVIEW_READY -> COMMITTED/FAILED`) w/ `Idempotency-Key` or row-locked commit idempotency. **API:** Booking create/approve/reject/check-in/complete/cancel (`409 BOOKING_CONFLICT`); import upload/status/error-csv/confirm (`403 QUOTA_EXCEEDED`). **FE:** Booking calendar, conflict warning & approval queue; 3-step bulk import wizard. |
| **Security Requirements** | Deterministic parent-first (`laboratory_id` -> `asset_id`) `pg_advisory_xact_lock` / `select_for_update()` preventing deadlocks under concurrent `FOLLOW_LAB_LOCK` approvals; `.xlsx` upload enforces strict compressed & decompressed size bounds, row caps, safe `read_only=True` streaming without XML entity expansion, `415` magic-byte checks, and `CWE-1236` (`= + - @ \t \r`) escaping on generated error CSVs; idempotent import confirm preventing duplicate asset creation on double-submit. |
| **Tests** | `AC-LAB-08`, `AC-LAB-09`; real PG 16 `ThreadPoolExecutor` concurrent booking approval race (`1` `200`, `N` `409 BOOKING_CONFLICT`); parameterized `FOLLOW_LAB_LOCK` vs `EXCLUSIVE_INDEPENDENT` cross-lock & deadlock-free concurrency tests; 200-row `.xlsx` dry-run + error CSV formula neutralization + `max_assets` over-quota `403` + double-confirm idempotency tests. |
| **Acceptance Criteria** | `AC-LAB-08` and `AC-LAB-09` pass cleanly in PG 16 CI with deterministic deadlock-free conflict locking and safe `.xlsx` processing. |
| **Exit Gate** | Concurrent bookings never double-book or deadlock, and bulk `.xlsx` import validates, rejects quota excess, neutralizes formulas, and commits idempotently. |
| **Deferred Functionality** | Preventive outage auto-rescheduling (outages flag `impact_flagged = true` & notify requester cleanly; rebooking remains user-driven). |

---

### Milestone `M4.7` — Basic Operational Dashboard (`AC-LAB-10`), OpenAPI/TS Sync, E2E & Security Closure

| Dimension | Specification |
|---|---|
| **Objective** | Deliver the Phase-4 basic LabOps operational dashboard (`GOV-037` / `AC-LAB-10`), synchronize `openapi-v1.yaml` and `frontend/src/types/api/v1.ts`, stabilize E2E checks, execute desktop/mobile Playwright + Axe suites, and complete an independent pre-closure security review. |
| **Scope** | `GET /api/v1/labops/dashboard/` implementing exact `LABOPS_SPECIFICATION.md §3.8` (`11` operational metrics) inside `tenant_context` + `ScopeResolver` (configurable open-hours parameter for `GOV-013`), `(platform)/labops/` operational summary cards UI, `spectacular --validate --fail-on-warn`, `openapi-typescript` regeneration, Vitest suites, full-stack Playwright E2E + Axe journeys across QR, booking conflict, maintenance/inventory, and import flows, and independent read-only security/architecture audit. |
| **Dependencies** | `M4.1`–`M4.6`. |
| **Expected Deliverables** | `schema/openapi-v1.yaml`, `frontend/src/types/api/v1.ts`, LabOps operational dashboard endpoint & summary UI, Playwright specs (`e2e/phase4-labops-*.spec.ts`), updated CI Stage 7a/8 coverage checks, and independent Phase-4 security audit report. |
| **Database / API / Frontend** | **DB:** Verify composite indexes (`EXPLAIN` / bounded queries) support basic operational summary queries without N+1 patterns. **API:** OpenAPI 0-warning sync; `GET /api/v1/labops/dashboard/`. **FE:** LabOps module home operational KPI cards + full navigation wiring; Vitest component/hook coverage; desktop + mobile Chromium E2E + `@axe-core/playwright`. |
| **Security Requirements** | `AC-LAB-10` scoped metrics strictly honor `ScopeResolver` ceilings (`department_head` / `campus_admin` isolation); independent security review verifies RLS, QR authorization, booking lock ordering, ledger immutability, `.xlsx` hardening, and RBAC across every Phase-4 endpoint prior to closure. |
| **Tests** | `AC-LAB-10` scoped query & N+1 count unit/PG16 tests; full CI suite (`ruff`, `mypy`, `lint-imports`, `bandit`, `pip-audit`, `npm audit`, `Vitest`, `next build`, Stage 7a PG 16 migration rollback across `56` tables / `49` `FORCE RLS`, Stage 8 `>= 85%` coverage, Playwright desktop/mobile + Axe, Gitleaks). |
| **Acceptance Criteria** | All `AC-LAB-01`–`AC-LAB-10` verified in CI (`4/4` jobs green), independent security audit passes with zero open Critical/High findings, and Phase-8 advanced analytics scope remains cleanly untouched. |
| **Exit Gate** | Green remote GitHub Actions CI run + clean independent security review prior to any Phase-4 formal closure. |
| **Deferred Functionality** | Phase-8 advanced analytics (the full `38`-metric dictionary across `6` Unified + `12` LabOps KPIs + `11` ResearchOps KPIs + `9` IndustryOps KPIs — incl. `Avg Maintenance Resolution Time (Hrs)` and `Booking Cancellation Rate (%)` — time-series trends, Recharts dashboards, Redis analytics caching + outbox invalidation, scheduled digests), `PHASE-5` ResearchOps, and `PHASE-6` IndustryOps. |

---

## 4. Mandatory Engineering Controls (Non-Negotiable Execution Guardrails)

All `15` engineering controls below are **mandatory** across Phase-4 implementation and verification:

| # | Mandatory Engineering Control | Verification Mechanism |
|---|---|---|
| **1** | **Real PostgreSQL 16 Verification in GitHub Actions** | All migrations, triggers, `btree_gist` `EXCLUDE` constraints, `FORCE RLS`, and contention tests run against CI `PostgreSQL 16.16` under `labops_app` (`NOBYPASSRLS`) and `labops_migrator`. |
| **2** | **No Local Docker or PostgreSQL Installation** | Zero Docker, WSL2 PostgreSQL, Redis, or OS database services installed on the Windows workstation; authoritative PG16/Redis verification executes in GitHub Actions CI. |
| **3** | **No Destructive Operations on Managed Neon DB** | Never reset, truncate, drop, or run un-authorized destructive migrations against the managed Neon dev database. |
| **4** | **RLS & Cross-Tenant Isolation Tests on Every New Tenant Table** | All `25` LabOps tables + minimal `research_projects` (`26` new tenant tables -> `49` total `FORCE RLS`) verified in `@pytest.mark.postgres_rls` for fail-closed zero rows, `INSERT`/`UPDATE`/`DELETE` rejection, and cross-tenant FK isolation. |
| **5** | **Deterministic Locking for Laboratory & Asset Bookings** | Parameterized `FOLLOW_LAB_LOCK` / `EXCLUSIVE_INDEPENDENT` (`GOV-009`) uses deterministic parent-first (`laboratory_id` -> `asset_id`) `pg_advisory_xact_lock` / row lock ordering backed by `btree_gist` `EXCLUDE` constraints cleanly handling `409 BOOKING_CONFLICT` without deadlocks. |
| **6** | **Concurrent Stock-Issue Tests** | Real PostgreSQL 16 multi-threaded (`ThreadPoolExecutor`) stock-issue contention test against `inventory_balances` `SELECT ... FOR UPDATE` guaranteeing zero negative balances (`409 INSUFFICIENT_STOCK`). |
| **7** | **Immutable Stock Ledger** | `stock_transactions` (alongside `asset_status_history`, `booking_approvals`, `asset_transfers`) protected by `REVOKE UPDATE, DELETE` from `labops_app` + `prevent_immutable_mutation()` triggers verified by negative SQL tests. |
| **8** | **Secure QR Identifiers & Authorization** | Server-assigned 128-bit+ opaque `qr_identifier`; unauthenticated `/q/{qr}` redirects to `/login?next=` with zero asset disclosure; cross-tenant/unauthorized scan yields uniform `404`/`403`. |
| **9** | **Safe XLSX Streaming, Archive Limits & Formula Neutralization** | Bounded compressed/decompressed `.xlsx` sizes & row caps, `read_only=True` streaming avoiding XML bombs/OOM, `415` magic-byte checks, and `CWE-1236` (`= + - @ \t \r`) prefix escaping on error/export CSVs. |
| **10** | **Atomic Asset Transfers** | Moving an asset (`asset_transfers`) updates `assets.laboratory_id`/`campus_id`/`department_id` and records immutable transfer history inside `@transaction.atomic()`, validating caller scope across both labs and rolling back completely on error. |
| **11** | **Calibration Latest-Record Integrity** | `calibration_records` preserves immutable history and flips `is_latest` under row lock + partial unique index `uq_calib_latest` so concurrently recorded calibrations maintain at most one `is_latest = true` row per asset. |
| **12** | **Idempotent Imports & Notifications** | `import_jobs` commit enforces row-locked / idempotency-key protection against duplicate asset creation on retries; Beat calibration/low-stock/booking notifications enforce deterministic `dedup_key` + `outbox_processed_consumers` deduplication. |
| **13** | **OpenAPI Validation & TypeScript Synchronization** | `manage.py spectacular --validate --fail-on-warn` (`0` warnings/errors) paired with `frontend/src/types/api/v1.ts` codegen and strict `tsc --noEmit` in every milestone touchpoint. |
| **14** | **Desktop/Mobile Playwright & Accessibility Tests** | Live Django + Next.js + PG 16 + Redis 7 E2E specs (`desktop-chromium`, `mobile-chromium`) + `@axe-core/playwright` (`0` serious/critical WCAG violations), stabilizing prior Phase-3 MFA redirect timing. |
| **15** | **Independent Security Review Before Final Phase-4 Closure** | Dedicated read-only adversarial security, DB/RLS, concurrency, and authorization audit by independent review context(s) before any Phase-4 closure sign-off. |

---

## 5. Governance, Specialist Approval & Readiness Separation

To prevent conflating engineering readiness with commercial/production launch approval:

1. **Product Owner Decisions Approved (`15` Total + `GOV-003` & `GOV-006` PO Sub-Decisions):**
   - Core Phase-4 architecture/decisions are **`APPROVED`**: `GOV-001`, `GOV-002`, `GOV-004`, `GOV-005`, `GOV-009` (`FOLLOW_LAB_LOCK`), `GOV-010` (`PSC-01`/`02` P1 deferral), `GOV-011`, `GOV-014`, `GOV-032`–`035`, **`GOV-036`** (`2026-12-01`, minimal `ResearchProject` dependency), **`GOV-037`** (`2026-12-01`, Phase-4 basic operational dashboard vs Phase-8 advanced analytics), and **`GOV-038`** (`2026-12-05`, mandatory dual-actor stock-adjustment maker-checker). Under partial PO approvals: **`GOV-003`** has approved independent capacity add-ons (`2026-11-27`) and the non-retired `max_assets` counting rule (`operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')`, preserving retired records permanently, `2026-12-01`) while overall `GOV-003` remains `PENDING`; and **`GOV-006`** has approved PO `tax_exclusive` pricing direction (`tax_inclusive = false`, GST itemized separately, `2026-11-27`) while overall `GOV-006` remains `PENDING SPECIALIST REVIEW`.
2. **Engineering Architecture Finalized & Dependencies Satisfied:**
   - Phase 1–3 foundations are formally closed (`PASS`, CI Run `46480466827`), `.importlinter` boundary contracts are preserved, and `M4.1`–`M4.7` execution steps + all 15 engineering controls are explicitly defined.
3. **Unresolved Commercial & Performance Sub-Decisions Still `PENDING` (`8` Entries):**
   - Overall **`GOV-003` (`PENDING`)** leaves numeric quotas (including numeric `max_laboratories` & `max_assets` tier caps), `max_companies`, optional `max_student_profiles` guardrail, and add-on pricing unresolved; default bookable open hours / SLA targets (`GOV-013`), and cloud/email/APM/DR infrastructure targets (`GOV-026`–`031`) also remain `PENDING` — Phase-4 keeps limits and daily bookable hours strictly parameterized in database/settings records.
4. **External Specialist Approvals Still `PENDING SPECIALIST REVIEW` (`15` Entries):**
   - CA Tax (**`GOV-006`**, where PO `tax_exclusive` direction `tax_inclusive = false` w/ itemized GST was approved `2026-11-27` while Chartered Accountant verification remains outstanding, plus `GOV-007`–`008`), Legal/Brand/DPDP (`GOV-012`, `GOV-020`–`025`), and Security Owner (`GOV-015`–`019`, notably ClamAV enforcement `GOV-019` and proposed `.view`/support RBAC permissions `GOV-015` remaining unapproved with `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`) remain open. Active Phase-4 attachments reuse the Phase-3 `documents` `CLEAN`/`SKIPPED` posture without pre-approving `GOV-019`.
5. **Production-Readiness Requirements Still Pending:**
   - Phases `4`–`10` (all operational modules, cross-module integration, full analytics, `k6` load testing, OWASP checks, staging DR restore drills, and institutional pilots) remain incomplete. **Production readiness is NOT established.**

---

## 6. Reassessed Readiness Verdict

- **Phase-4 Execution State:** **`M4.1`–`M4.6` MERGED TO `main`; `M4.7` IMPLEMENTED LOCALLY — CI & CLOSURE PENDING`**
- **Milestone Readiness:** `M4.5` (PR #3 merged `11e0a8547b52b9316597f7ab6334ad306588c112`, CI Run [`47685052859`](https://github.com/muskan-kumar-ece/labops/actions/runs/47685052859) `4/4` `success`) and `M4.6` (PR #4 merged `3aebd24533e9117905a1e2169b08c9a581a6d74b`, CI Run [`47685097611`](https://github.com/muskan-kumar-ece/labops/actions/runs/47685097611) `4/4` `success`) are integrated on `origin/main`. `M4.7` (`feat/labops-m4.7-operational-dashboard`, [M4_7_IMPLEMENTATION_PLAN.md](./M4_7_IMPLEMENTATION_PLAN.md)) is implemented locally with offline backend/frontend/OpenAPI checks verified and staged closure status documented in [PHASE_4_FORMAL_CLOSURE_REPORT.md](./PHASE_4_FORMAL_CLOSURE_REPORT.md), awaiting authorized CI push (PG16 + Redis + Playwright) and owner acceptance. **Formal Phase-4 closure, Phases `5`–`10`, and production launch remain `HOLD` / unstarted.**

**Evidence Justification:** All three architectural and governance questions raised prior to Phase-4 readiness (`research_projects` FK sequencing, dashboard scope split / `AC-LAB-10`, and `max_assets` non-retired counting) are now formally approved and documented (`GOV-036`, `GOV-037`, `GOV-003` sub-decision). Every Phase-3 shared service dependency is CI-verified on real PostgreSQL `16.16` and Redis `7` (`Run 46480466827`), and `M4.1`–`M4.7` includes explicit security, concurrency, and independent audit gates. Implementation may begin cleanly once the Product Owner explicitly authorizes Phase-4 kickoff; until then, Phase 4 remains un-started and unauthorized.


## 7. Final Phase-4 Closure Update (2026-12-07 — Supersedes Historical Assessment Status)

- **Phase-4 status:** `PASS — FORMALLY CLOSED` for the LabOps engineering scope (`M4.1`–`M4.7`). The earlier readiness narrative above is retained as a dated historical planning snapshot and is superseded by this section and [PHASE_4_FORMAL_CLOSURE_REPORT.md](./PHASE_4_FORMAL_CLOSURE_REPORT.md).
- **Merged baseline:** PR #5 merged to `main` at `8b90c056456e4037fb6cecb747231580feb2cec8`.
- **Post-merge CI:** GitHub Actions Run [#100](https://github.com/muskan-kumar-ece/labops/actions/runs/47824229989), run ID `47824229989`, completed successfully with all `4/4` jobs green.
- **Owner decision:** Product Owner authorized PR #5 merge and subsequently authorized starting Phase-5 kickoff on `2026-12-07`.
- **Phase-5 state:** Kickoff/readiness planning initiated; implementation is constrained by [PHASE_5_READINESS_AND_KICKOFF_PLAN.md](./PHASE_5_READINESS_AND_KICKOFF_PLAN.md). This does not authorize Phase-6 or later phases.
- **Production status:** Not production-ready; no deployment performed. Open governance and specialist gates remain open.
