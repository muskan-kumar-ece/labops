# LabOps — Phase-4 Implementation & Staged Formal Closure Report

**Report Date:** 2026-12-07  
**Phase:** `PHASE-4` — **LabOps MVP (`M4.1`–`M4.7`)**  
**Final `main` Baseline:** `8b90c056456e4037fb6cecb747231580feb2cec8` (`Merge pull request #5`, `M4.7`) atop `3aebd24533e9117905a1e2169b08c9a581a6d74b` (`M4.6`)  
**M4.7 Feature Branch:** `feat/labops-m4.7-operational-dashboard` *(worktree `c:/workflow/procamp-m45-reconcile`; protected WIP worktree `c:/workflow/procamp` preserved untouched)*  
**Master PRD (`docs/labops-master-prd-architecture.md`):** **UNCHANGED**  
**Review / Methodology Classification:** **Solo-Founder Engineering & Automated Local Verification (`Not Independent Third-Party Security Approval`)**

---

## Executive Verdict

- **Overall M4.7 & Phase-4 Status:** **`PASS — PHASE-4 FORMALLY CLOSED (ENGINEERING SCOPE)`**
- **M4.1–M4.6 (`origin/main`):** **MERGED & CI-VERIFIED (`4/4` GitHub Actions jobs green)** — `M4.5` CI Run [`47685052859`](https://github.com/muskan-kumar-ece/labops/actions/runs/47685052859); `M4.6` CI Run [`47685097611`](https://github.com/muskan-kumar-ece/labops/actions/runs/47685097611).
- **M4.7 (`AC-LAB-10` Basic Operational Dashboard):** **MERGED & POST-MERGE CI-VERIFIED** in PR [#5](https://github.com/muskan-kumar-ece/labops/pull/5), merge commit `8b90c056456e4037fb6cecb747231580feb2cec8`. GitHub Actions Run [#100](https://github.com/muskan-kumar-ece/labops/actions/runs/47824229989) (`47824229989`) completed `success` with `4/4` jobs green on the merge commit: backend/real PG16 + Redis, frontend checks/build, Playwright desktop/mobile + Axe, and Gitleaks. PR-head Runs #98 (`47819238036`) and #99 (`47821514970`) also passed `4/4`.
- **Production Deployment:** **NOT PERFORMED** *(Managed Neon database untouched; zero staging/production deployment executed).*
- **Production Readiness:** **NOT ESTABLISHED (`HOLD`)** — Completing Phase-4 LabOps MVP engineering does **not** establish production readiness. Phase-5 ResearchOps kickoff/readiness work is now authorized and initiated; Phases `6`–`10` (IndustryOps, Cross-Module Workflows, Phase-8 Advanced Analytics, Phase-9 QA/`k6`/DR drills, Phase-10 Launch), all `15` `PENDING SPECIALIST REVIEW` approvals (`CA`, `Legal`, `Security Owner` — including `GOV-006`, where Product Owner `tax_exclusive` pricing direction `tax_inclusive = false` with GST itemized separately was approved `2026-11-27` while Chartered Accountant verification remains outstanding), and all `8` `PENDING` decisions (`GOV-003` overall `PENDING` for numeric quotas, `max_companies`, optional `max_student_profiles` guardrail, and add-on pricing alongside PO-approved `2026-11-27` add-on rule and `2026-12-01` non-retired `max_assets` counting rule; plus `GOV-013`, `GOV-026`–`GOV-031`) remain open.

---

## A. Upstream CI-Verified Phase-4 Baseline (`M4.1`–`M4.6`)

| Scope | Main Merge Commit | Authoritative GitHub Actions CI | Verified Guarantees |
|---|---|---|---|
| **M4.1–M4.4 + M4.5 (`Inventory Ledger, Adjustments, Suppliers & Purchases`)** | `11e0a8547b52b9316597f7ab6334ad306588c112` *(PR #3)* | [`47685052859`](https://github.com/muskan-kumar-ece/labops/actions/runs/47685052859) (`4/4` `success`) | Atomic `SELECT ... FOR UPDATE` stock ledger, immutable `stock_transactions`, partial PO receipts, mandatory `GOV-038` maker-checker (`chk_stock_adj_distinct_approver`), fail-closed document access, PG16 Stage 7a `labops/0003`–`0004` rollback/re-apply guards |
| **M4.6 (`Bookings, Approvals & Bulk CSV/XLSX Asset Imports`)** | `3aebd24533e9117905a1e2169b08c9a581a6d74b` *(PR #4)* | [`47685097611`](https://github.com/muskan-kumar-ece/labops/actions/runs/47685097611) (`4/4` `success`) | `btree_gist` `EXCLUDE` overlap constraints, deterministic `FOLLOW_LAB_LOCK` (`GOV-009`) parent-first locking, disabled `GOV-015` fallback permissions (`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`), bounded streaming `.xlsx` validation (`50 MiB` uncompressed / `256` entries / `<=100:1` ratio), `CWE-1236` CSV escaping, `max_assets` non-retired quota checks (`GOV-003`), Playwright `--repeat-each=3` |

---

## B. M4.7 (`AC-LAB-10`) Delivered Scope & Governance Fidelity

Implemented strictly atop `3aebd24533e9117905a1e2169b08c9a581a6d74b` on `feat/labops-m4.7-operational-dashboard` with **zero database schema migrations**:

1. **`M47-01` — Scoped Dashboard Query Engine & Parameterization:**
   - Added `LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY` (`get_env_int("LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY", 8)`) in `backend/config/settings/base.py`, validated `1..24` in `backend/apps/core/env_validation.py`, and documented in `backend/.env.example`.
   - Built `backend/apps/labops/services/dashboard.py` (`get_labops_dashboard_summary`, **`97%`** offline branch coverage across `182` statements / `46` branches; exported via `backend/apps/labops/services/__init__.py`).
   - Enforces tenant context + `ScopeResolver` (`TENANT`, `CAMPUS`, `DEPARTMENT`, `OWNED_ONLY`, failing closed on empty scopes), boundary-clamped asset utilization (`Least(ends_at, period_end) - Greatest(starts_at, period_start)` with `0`-denominator safety -> `0.00` and raw `>100%` nominal calculation when bookings exceed `GOV-013` daily open hours), multi-store active consumable aggregation for `low_stock_inventory_count` (excluding unstocked catalog items for sub-scoped callers so no catalog leakage occurs), calibration `is_latest` due boundaries (`< today` overdue; `[today, today+30d]` upcoming on non-retired assets), live/today UTC booking counts, unexpired `PENDING` approvals, and period maintenance expenditure in integer paise. Out-of-scope/foreign UUID filter values return `200` with zeroed metrics to prevent identifier enumeration.
   - **Resolved `M4_7_IMPLEMENTATION_PLAN.md §1` vs `API_SPECIFICATION.md §4.4` Discrepancy (`GOV-013`):** User-controlled query overrides (`?bookable_hours_per_day=`) are explicitly prohibited and rejected with `400 VALIDATION_ERROR`; daily open hours remain centrally governed via `LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY` pending `GOV-013` / Phase-8 ratification.
2. **`M47-02` — HTTP Endpoint, OpenAPI & Hardening:**
   - Added `LabOpsDashboardFiltersSerializer`, `LabOpsDashboardMetricsSerializer`, and `LabOpsDashboardResponseSerializer` in `backend/apps/labops/serializers.py`.
   - Added `LabOpsDashboardView` (`GET /api/v1/labops/dashboard/`, `SubscriptionActiveWriteRequired` + `require_tenant_permissions(read=("analytics.dashboard.view",))` + strict query allowlist `{campus_id, department_id, date_from, date_to, include_retired}`) in `backend/apps/labops/views.py` and wired `"dashboard/"` in `backend/apps/labops/urls.py`.
   - Hardened shared `_coerce_optional_date()` in `backend/apps/labops/views.py` to catch Python `ValueError` on syntactically regex-valid invalid calendar dates (e.g., `2026-99-99`) and return canonical `400 VALIDATION_ERROR` instead of `500 INTERNAL_SERVER_ERROR`.
   - Added unit tests (`backend/tests/test_phase4_m47_unit.py`, `7` tests) and full PG16 HTTP/RLS integration tests (`backend/tests/test_phase4_m47_postgres.py`, `2` test suites: service-scoped `assertNumQueries(8)` inside `tenant_context`, `CaptureQueriesContext` HTTP ceiling, bidirectional Tenant A/B isolation across all `7` M4.7 model families, `upcoming_bookings_today_count`, empty-scope fail-closed checks, zero-location `Coalesce`, `>100%` utilization, and isolated `OWNED_ONLY` ticket/spend verification).
3. **`M47-03` — OpenAPI 3 & TypeScript Synchronization:**
   - Regenerated `backend/schema/openapi-v1.yaml` and `frontend/lib/api/generated/v1.ts` (`openapi-typescript`).
   - Added `LabOpsDashboardQueryParams`, `LabOpsDashboardFilters`, `LabOpsDashboardMetrics`, `LabOpsDashboardResponse` (`frontend/lib/types/labops.ts`), `getLabOpsDashboard()`, `listAllOrganizationCampuses()`, `listAllOrganizationDepartments()` using `fetchAllPages(...)` with `id` deduplication (`frontend/lib/api/labops.ts`), and query serialization unit coverage (`frontend/tests/api-client.test.ts`).
4. **`M47-04` — Operational Dashboard UI (`GOV-037` Compliance & Remediation):**
   - Built `frontend/app/(platform)/labops/dashboard/page.tsx` and modular presentational components in `frontend/components/labops/LabOpsDashboardSections.tsx` displaying all **`11` `§3.8` operational KPI cards** across balanced `4 + 3 + 4` responsive grids *(Current / Active Bookings surfaces `upcoming_bookings_today_count` context cleanly alongside `active_bookings_count`; Asset Utilization surfaces booked/capacity supporting breakdown)*, INR paise formatting via `formatPaiseToInr`, paginated & cascading Campus/Department selects, single-source `DateRangePicker` `role="alert"` + `"Clear dates"` (preserving non-date filters), accessible `role="switch"` `Include retired assets` toggle, `ErrorState` retry recovery, `EmptyState` guidance, and canonical `AppShell`-aligned permission gating for Maintenance/Calibration links (`GOV-015` remains `False`).
   - Wired `LabOps Dashboard` into `frontend/components/layout/AppShell.tsx` strictly gated on `analytics.dashboard.view`; denied roles fire **0** `/api/v1/labops/dashboard/` or `/organization/*` queries (`frontend/tests/phase4-m47-labops.test.tsx`, `7` tests). Contains zero Recharts/trend visualizations (`GOV-037`) and zero user capacity overrides (`GOV-013`).
5. **`M47-05` — Playwright E2E, Accessibility & CI Harness:**
   - Authored `frontend/e2e/phase4-m47-labops.spec.ts` (`6` desktop + mobile Chromium tests covering SSR `/login?next=%2Flabops%2Fdashboard` + WCAG 2.2 AA `@axe-core/playwright`, isolated Campus/Dept + retired toggle + single invalid-date alert & `Clear dates` workflow, and real desktop sidebar + mobile `Sheet` drawer navigation checks for dynamically provisioned `department_head` + `student_portal_user`).
   - Registered `"m47"` in `.github/workflows/ci.yml` (`admin_scopes`), `frontend/e2e/helpers/auth.ts` (`E2EAdminScope`, `E2ERoleSlug`), `frontend/e2e/helpers/provision_e2e_user.py`, and `frontend/tests/e2e-auth-helper.test.ts`.
6. **`M47-06` — Documentation Synchronization:**
   - Updated [API_SPECIFICATION.md](../05-api/API_SPECIFICATION.md), [DOCUMENTATION_INDEX.md](../00-project-foundation/DOCUMENTATION_INDEX.md), [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md), [PHASE_4_READINESS_ASSESSMENT.md](./PHASE_4_READINESS_ASSESSMENT.md), [M4_7_IMPLEMENTATION_PLAN.md](./M4_7_IMPLEMENTATION_PLAN.md), and [GOVERNANCE_DECISION_REGISTER.md](./GOVERNANCE_DECISION_REGISTER.md).

---

## C. Verification Evidence Matrix (Local Observed vs. CI Pending)

Per workstation Control #2 (no local Docker, PostgreSQL 16, or Redis 7), local verification proves offline static analysis, schema validation, unit logic, TypeScript compilation, mocked component suites, and Next.js production compilation; real PostgreSQL 16 + Redis 7 + live Playwright verification executes on push in GitHub Actions:

### 1. Checks Executed Locally (Observed Passing After Implementation)

| Layer | Command | Observed Result | Scope & Explicit Conditions |
|---|---|---|---|
| Backend Format | `ruff format --check .` | **`0`** (`252 files already formatted`) | Full `backend/` tree |
| Backend + E2E Script Lint | `ruff check . ..\frontend\e2e\helpers\provision_e2e_user.py` | **`0`** (`All checks passed!`) | All Python source + helper script |
| Static Typing | `mypy config apps` | **`0`** (`Success: no issues found in 206 source files`) | Strict mypy across `config` & `apps` |
| Architecture Boundaries | `lint-imports` | **`0`** (`Contracts: 5 kept, 0 broken`) | `.importlinter` monolith rules (`ResearchOps` isolated from `LabOps`) |
| Security Scan | `bandit -r config apps -c pyproject.toml -q` | **`0`** (`0` issues) | Full `config/` + `apps/` |
| Dependency Audit | `pip-audit --local --progress-spinner off` | **`0`** (`No known vulnerabilities found`) | `.venv` installed packages |
| Django System & Migrations | `python manage.py check` & `makemigrations --check --dry-run` | **`0`** (`No changes detected`; expected local default DB timeout warning only) | Zero new migrations |
| OpenAPI 3 Validation | `python manage.py spectacular --validate --fail-on-warn` | **`0`** (`0` warnings/errors) | Matches `backend/schema/openapi-v1.yaml` |
| Backend Offline Tests (`all apps`) | `pytest -m "not postgres_rls and not cloud_live" --cov=apps --cov-branch` | **`0`** (**`248 passed, 32 deselected, 11 warnings`** in `29.56s`; **`79%`** offline total branch coverage; **`97%`** on `dashboard.py`) | **`32` tests deselected** (`postgres_rls` + `cloud_live`) — PostgreSQL 16 + Redis not local; offline coverage is below CI's `85%` threshold until PG16 runs execute |
| Phase-4 Offline Branch Check | `pytest <test_phase4_*.py> -m "not postgres_rls and not cloud_live" --cov=apps/researchops --cov=apps/labops --cov-branch` | **`0`** (**`88 passed, 15 deselected`** in `9.50s`; **`73%`** offline Phase-4 branch coverage) | **`15` Phase-4 `postgres_rls` tests deselected** — CI `--cov-fail-under=85` requires remote PG16 execution |
| PG16 Test Collection | `pytest --collect-only -q tests/test_phase4_m47_postgres.py` | **`0`** (**`2`** integration tests collected) | Syntax/import verified locally; **NOT executed** (awaiting remote PG16 CI) |
| Frontend Prettier | Strict `npx prettier --check <11 M4.7 files>` / `npm run format:check` | **M4.7: `0`** / **`format:check`: `1`** on Windows | Plain `npm run format:check` flags `w/crlf` on `7` untouched M4.5 files from global Git `core.autocrlf=true` (Git index blobs remain `i/lf` for Linux CI) |
| Frontend Lint & Types | `npm run lint` & `npm run typecheck` | **`0`** (`eslint` 0 errors/warnings; `tsc --noEmit` 0 errors) | Full `frontend/` |
| Frontend Unit & Component Suite | `npm test` (`vitest run`) | **`0`** (**`11` files, `75/75` tests passed** in `12.75s`) | Incl. `tests/api-client.test.ts` (`6`), `tests/phase4-m47-labops.test.tsx` (`7`), `tests/e2e-auth-helper.test.ts` (`6`) |
| Next.js Production Build | `npm run build` (`next build`) | **`0`** (`/labops/dashboard` built dynamically as `ƒ /labops/dashboard`) | Full App Router production bundle |
| Playwright Test Discovery | `npx playwright test --list e2e/phase4-m47-labops.spec.ts` | **`0`** (`6 tests in 1 file`: `desktop-chromium` + `mobile-chromium`) | Compiles & lists tests; **NOT executed** (pending live PG16/Redis CI) |

### 2. Checks Pending Authorized Remote CI Execution (`ubuntu-latest` PG 16.16 + Redis 7)

1. **`test_phase4_m47_postgres.py` (`@pytest.mark.postgres_rls`, `2` test suites):** Execution as non-superuser `labops_app` (`FORCE RLS`) verifying `401`/`403`/`400`/`200`, service-scoped `assertNumQueries(8)` inside `tenant_context` + HTTP `CaptureQueriesContext`, bidirectional `Tenant A`/`Tenant B` isolation across all `7` M4.7 domains, `upcoming_bookings_today_count`, `TENANT`/`CAMPUS`/`DEPARTMENT`/`OWNED_ONLY` + empty-scope fail-closed paths, zero-location `TENANT` low-stock, `>100%` utilization & zero-booking utilization, and isolated `OWNED_ONLY` ticket/spend attribution.
2. **Backend Combined Coverage Gate:** `pytest --reuse-db -m "not cloud_live" --cov=apps --cov-branch --cov-fail-under=85` and Phase-4 focused coverage (`tests/test_phase4_*.py`). *(Threshold unchanged at `85%`.)*
3. **CI Stage 7a & 7b:** Full forward/rollback migration checks + live `PG 16.16` + `Redis 7` readiness as `labops_app`. *(Stage 7a `56 tables` / `49 FORCE RLS` unchanged because M4.7 adds 0 tables/migrations.)*
4. **Playwright Full-Stack E2E (`--repeat-each=3 --retries=0`):** Live `desktop-chromium` & `mobile-chromium` + `@axe-core/playwright` runs including `phase4-m47-labops.spec.ts` with seeded `PLAYWRIGHT_E2E_ADMIN_M47_*`, dynamic provisioning, and desktop/mobile drawer navigation.
5. **Gitleaks Secret Scan & `npm audit --audit-level=high`:** Full commit-range scan and CI vulnerability gate on remote push.

---

## D. Preserved Governance & Specialist Approval Boundaries

Zero `PENDING` or `PENDING SPECIALIST REVIEW` governance decisions were altered, self-approved, or overstated (canonical register tally across `GOV-001`–`GOV-038`: **`15` `APPROVED`**, **`8` `PENDING`**, **`15` `PENDING SPECIALIST REVIEW`**):

- **`GOV-003` (`Status: PENDING` overall):** Retains overall `PENDING` status because numeric quotas, `max_companies`, optional `max_student_profiles` guardrail, and add-on pricing remain unresolved. Explicitly retains its two Product Owner-approved sub-decisions in [GOVERNANCE_DECISION_REGISTER.md](./GOVERNANCE_DECISION_REGISTER.md): the independent capacity add-on rule (`APPROVED` `2026-11-27`) and the non-retired `max_assets` counting rule (`operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')`, historical records preserved permanently, `APPROVED` `2026-12-01`). Not unconditionally approved.
- **`GOV-006` (`Status: PENDING SPECIALIST REVIEW` overall):** Retains `PENDING SPECIALIST REVIEW` status because Chartered Accountant verification remains outstanding. Explicitly retains the Product Owner's `tax_exclusive` pricing direction (`tax_inclusive = false`, displaying base subscription price before GST, itemizing applicable GST separately, and displaying the final payable amount — PO approved `2026-11-27`). Not fully approved.
- **`GOV-007`–`GOV-008`, `GOV-012`, `GOV-013`, `GOV-015`–`GOV-031`** retain exact canonical open statuses in [GOVERNANCE_DECISION_REGISTER.md](./GOVERNANCE_DECISION_REGISTER.md) (`GOV-013` remains `PENDING`; `GOV-015` remains `PENDING SPECIALIST REVIEW` / unapproved; `GOV-038` remains `APPROVED` `2026-12-05`).
- **`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS`** remains `False` (`GOV-015`).
- **`LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY`** defaults provisionally to `8` (`1..24`) pending `GOV-013` validation, with query overrides forbidden.
- **Deferred Scope Preserved:** `PSC-01`, `PSC-02`, `TRANSFER_IN`/`OUT` workflows, `PHASE-5` ResearchOps (`GOV-036`), `PHASE-6` IndustryOps, `PHASE-7` cross-module workflows, and `PHASE-8` `38`-metric analytics/Recharts/Redis cache (`GOV-037`).

---

## E. Owner Acceptance & Formal Closure

- [x] **Owner Acceptance:** Product Owner reviewed the final M4.7 review report and explicitly authorized PR #5 merge on `2026-12-07`; PR #5 merged successfully.
- [x] **Remote CI Verification:** PR-head Runs #98 (`47819238036`) and #99 (`47821514970`) passed `4/4` jobs; post-merge `main` Run #100 (`47824229989`) passed `4/4` jobs.
- [x] **Post-Merge `main` Verification:** `main` verified at `8b90c056456e4037fb6cecb747231580feb2cec8`.
- [x] **Next-Phase Authorization:** Product Owner explicitly authorized starting the next phase on `2026-12-07`; Phase-5 kickoff/readiness work is initiated under [PHASE_5_READINESS_AND_KICKOFF_PLAN.md](./PHASE_5_READINESS_AND_KICKOFF_PLAN.md).

**Closure classification:** `PASS — FORMALLY CLOSED` for Phase-4 engineering scope only. This is not production-readiness, commercial-launch, independent third-party security, CA, Legal/DPDP, Security Owner, or infrastructure sign-off.


## F. Post-Merge Follow-Up Register (2026-12-07)

1. **LOW — Utilization interval overlap:** Track the early-`COMPLETED` booking overlap/double-counting edge case from the final M4.7 review. It does not block Phase-4 engineering closure; resolve or explicitly accept the scheduled-vs-actual utilization semantics before Phase-8 analytics hardening. Do not silently change the calculation during Phase-5.
2. **INFORMATIONAL — Bookability semantics:** Review whether `UNDER_MAINTENANCE` and `INACTIVE` assets marked `is_bookable=True` should remain in the utilization denominator; treat this as a metric/product decision, not an unapproved code change.
3. **Governance correction:** `GOV-005` is `APPROVED` for the 15-day restricted-access grace policy. Only the post-grace access/suspension sub-decision remains `PENDING`.
4. **Preserved open gates:** `GOV-003` numeric quotas/add-on rates, `GOV-013`, `GOV-015` specialist review (and disabled proposed permissions), `GOV-024` minor-related Legal review, and all other pending specialist/infrastructure approvals remain open. No status is auto-approved by this closure.
5. **Production deployment:** Not performed. No staging or production deployment is authorized by this closure.
