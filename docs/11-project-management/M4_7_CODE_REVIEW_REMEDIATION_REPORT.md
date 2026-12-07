# LabOps M4.7 Code Review Remediation Report

**Branch:** `feat/labops-m4.7-operational-dashboard` (`c:/workflow/procamp-m45-reconcile`)  
**Original Code Review Target SHA:** `d5e7af9557c8d06be676460e76649221ba151efc`  
**Base (`origin/main`):** `3aebd24533e9117905a1e2169b08c9a581a6d74b`  
**Date:** 2026-12-07  
**Protected WIP Preserved:** `c:/workflow/procamp` (`e4a701065c7e144d56c8763bedabe79284521c3f`, untouched)

---

## 1. Summary Matrix

| Finding ID | Severity | Summary | Status | Remaining Gate |
|---|---|---|---|---|
| **`M47-CR-01`** | **High** | Service-scoped `assertNumQueries(8)` vs HTTP middleware/RBAC stack | **`FIXED`** | Remote PG16 + Redis 7 execution |
| **`M47-CR-02`** | **Medium** | Canonical permission gating aligned with `AppShell.tsx` (`GOV-015` disabled) | **`FIXED`** | None (verified locally via `75/75` Vitest & `tsc`) |
| **`M47-CR-03`** | **Medium** | Expanded PG16 boundary, Tenant B, empty-scope, `OWNED_ONLY`, HTTP `400`, & E2E nav tests | **`FIXED`** | Remote PG16 & Playwright `--repeat-each=3` execution |
| **`M47-CR-04`** | **Low** | Single-source date alert, `Clear dates` preserving filters, paginated org filter dropdowns | **`FIXED`** | None (verified locally via Vitest) |
| **`M47-CR-05`** | **Low** | `>100%` utilization math, explicit UTC behavior, non-enumerating out-of-scope `200` zeros | **`FIXED`** | Remote PG16 execution of `>100%` test case |
| **`M47-CR-06`** | **Low** | Branch coverage separation (`--cov-branch`), CRLF cause documented, reports synchronized | **`FIXED`** | Remote PG16 `--cov-fail-under=85` CI verification |

---

## 2. Finding-by-Finding Remediation Details

### `M47-CR-01` — Fix Query-Count Assertion (**High**) — Status: **`FIXED`**
- **Original finding:** `self.assertNumQueries(8, using="default")` wrapped the entire DRF HTTP `adm_client.get(...)` call, conflating `8` dashboard service SQL statements with HTTP authentication (`UserSession`), `tenant_context` `set_config` savepoints, `Tenant`/`Membership` lookups, and `evaluate_membership_rbac` queries.
- **Root cause:** HTTP middleware (`apps/organizations/auth.py`, `apps/core/middleware.py`, `apps/core/tenancy.py`, `apps/permissions/evaluator.py`) adds `> 0` SQL queries before `LabOpsDashboardView.get` invokes `get_labops_dashboard_summary`.
- **Changed files:**
  - `backend/tests/test_phase4_m47_postgres.py`
  - `docs/11-project-management/M4_7_IMPLEMENTATION_PLAN.md`
  - `docs/11-project-management/PHASE_4_FORMAL_CLOSURE_REPORT.md`
- **Exact correction:**
  - Moved `self.assertNumQueries(8, using="default")` directly around `get_labops_dashboard_summary(...)` executed inside `tenant_context(tenant_a.id)` with `ScopeResolver(m_adm)`.
  - Wrapped the HTTP `adm_client.get(...)` request separately in `CaptureQueriesContext(connections["default"])`, asserting `status_code == 200` and bounded middleware + service query count (`8 < len(http_queries) <= 22`).
- **Regression tests added:** Updated `TestPhase4M47PostgresIntegration.test_m47_dashboard_metrics_boundaries_scoping_rls_and_query_budget` in `backend/tests/test_phase4_m47_postgres.py`.
- **Verification commands & outcome:** `pytest --collect-only -q tests/test_phase4_m47_postgres.py` (`2` collected, `RC=0`); `ruff check`/`format` (`0`); `mypy` (`0`). Live SQL execution pending remote PG16 CI.
- **Remaining limitations:** PostgreSQL 16 + Redis 7 are unavailable locally; exact SQL query count execution on `labops_app` will execute on push to GitHub Actions CI.

### `M47-CR-02` — Correct Dashboard Permission Gating (**Medium**) — Status: **`FIXED`**
- **Original finding:** `DashboardQuickLinks` checked disabled `GOV-015` permission `labops.maintenance.view`, and the Calibration & Inventory card action checked `labops.calibration.view` ahead of `labops.inventory.view`, hiding `"Maintenance Queue"` and `"Review Calibrations"` for all canonical roles under `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`. Vitest masked this by injecting `.view` strings into mock auth state.
- **Root cause:** Mismatch between `LabOpsDashboardSections.tsx` and canonical permission expressions in `AppShell.tsx` / `backend/apps/permissions/catalog.py`.
- **Changed files:**
  - `frontend/components/labops/LabOpsDashboardSections.tsx`
  - `frontend/tests/phase4-m47-labops.test.tsx`
- **Exact correction:**
  - Updated `DashboardQuickLinks` & section link visibility in `LabOpsDashboardSections.tsx` to match `AppShell.tsx` canonical codes (`labops.assets.view`, `labops.maintenance.{create,assign,close}`, `labops.calibration.manage`, `labops.inventory.{view,transact,adjust}`, `labops.bookings.{approve,request}`, `labops.laboratories.view`) with zero disabled `GOV-015` codes.
  - Stripped `labops.maintenance.view` and `labops.calibration.view` from `buildAuth()` in `phase4-m47-labops.test.tsx`.
- **Regression tests added:** Role matrix in `phase4-m47-labops.test.tsx` covering `institution_admin`, `department_head`, `lab_manager`, `lab_technician`, `inventory_only_viewer`, empty permissions (`DashboardQuickLinks`), and denied `student_portal_user` (`0` queries). Also added `"Maintenance Queue"` & `"Review Calibrations"` visibility checks for dynamically provisioned `department_head` in `frontend/e2e/phase4-m47-labops.spec.ts`.
- **Verification commands & outcome:** `npm test` -> `75/75` passed (`0`); `npm run lint` (`0`); `npm run typecheck` (`0`); `npm run build` (`0`).

### `M47-CR-03` — Strengthen Integration and Boundary Tests (**Medium**) — Status: **`FIXED`**
- **Original finding:** Missing PG16 / boundary coverage for `upcoming_bookings_today_count`, multi-table Tenant B isolation, empty `CAMPUS`/`DEPARTMENT`/`OWNED_ONLY` scopes, zero-location unfiltered `TENANT` low-stock path, zero-booking non-zero-capacity utilization, isolated `OWNED_ONLY` ticket/spend attribution, HTTP `400` reversed-date / `>3650d` validation, and desktop/mobile UI navigation click-through in Playwright.
- **Root cause:** Initial PG16 test relied on single-fixture overlap and mocked unit assertions for `upcoming_bookings_today_count` and edge branches, and E2E used `page.goto("/labops/dashboard")`.
- **Changed files:**
  - `backend/tests/test_phase4_m47_postgres.py`
  - `backend/tests/test_phase4_m47_unit.py`
  - `frontend/e2e/phase4-m47-labops.spec.ts`
- **Exact correction:**
  - Added multi-domain Tenant B records (`Asset`, `MaintenanceTicket`, `MaintenanceRecord`, `CalibrationProvider`, `CalibrationRecord`, `InventoryCategory`, `InventoryLocation`, `Consumable`, `InventoryBalance`, `Booking`) and verified bidirectional Tenant A / Tenant B isolation under `labops_app` `FORCE RLS`.
  - Added `test_m47_postgres_boundaries_upcoming_today_empty_scopes_and_owned_only` in `test_phase4_m47_postgres.py` (patching `apps.labops.views.get_labops_dashboard_summary` solely to pass fixed midday `now` without disturbing session/middleware `timezone.now()`) exercising real PG16 `FORCE RLS` across: `APPROVED` + `CHECKED_IN` upcoming today vs `PENDING`/`CANCELLED`/`REJECTED`/next-day midnight exclusions, empty `CAMPUS`/`DEPARTMENT`/`OWNED_ONLY` fail-closed zeros, zero-location unfiltered `TENANT` (`Coalesce(zero, zero)`) vs zero-leakage sub-scoped `DEPARTMENT`, zero-booking non-zero-capacity utilization (`0.00%`), `>100%` utilization (`150.00%`), and 5 isolated `OWNED_ONLY` ticket/spend cases (owned asset, reported-by, current-assigned vs historical-reassigned & unrelated).
  - Added HTTP `400` checks (`date_from > date_to`, span `> 3650d`, `department_id=bad`, `unknown_param=1`), `?campus_id=` filter, empty query params `?campus_id=&department_id=`, and `TenantContextMissingError` check.
  - Added unit tests in `test_phase4_m47_unit.py` bringing `apps/labops/services/dashboard.py` offline branch coverage from `92%` to `97%`.
  - Updated `frontend/e2e/phase4-m47-labops.spec.ts` so `department_head` clicks `"LabOps Dashboard"` via desktop sidebar or opened mobile `Sheet` drawer (`Open navigation menu`), and verifies drawer hiding for `student_portal_user`.
- **Verification commands & outcome:** `pytest tests/test_phase4_m47_unit.py -v` (`7 passed`, `0`); `pytest --collect-only -q tests/test_phase4_m47_postgres.py` (`2` collected, `0`); `npx playwright test --list e2e/phase4-m47-labops.spec.ts` (`6` tests listed, `0`). Live PG16 & Playwright execution pending CI.

### `M47-CR-04` — Dashboard UI and Accessibility (**Low**) — Status: **`FIXED`**
- **Original finding:** Reversed date range rendered duplicate `role="alert"` banners (`DateRangePicker` + `ErrorState`), labeled a full filter reset action `"Retry"`, and capped campus/department filter dropdowns at `?page_size=100` without pagination.
- **Root cause:** Redundant `ErrorState` wrapper in `dashboard/page.tsx` and unpaginated `/organization/{campuses,departments}/` fetches.
- **Changed files:**
  - `frontend/lib/api/labops.ts`
  - `frontend/components/labops/LabOpsDashboardSections.tsx`
  - `frontend/app/(platform)/labops/dashboard/page.tsx`
  - `frontend/tests/phase4-m47-labops.test.tsx`
  - `frontend/e2e/phase4-m47-labops.spec.ts`
- **Exact correction:**
  - Removed duplicate `ErrorState` on `isDateRangeInvalid`, retaining a single accessible `<p role="alert">` inside `DateRangePicker`, and added a clear non-alert warning strip with a `"Clear dates"` button (`handleClearDates`) that clears only `dateRange` while keeping `campusId`, `departmentId`, and `includeRetired` intact.
  - Added `listAllOrganizationCampuses()` and `listAllOrganizationDepartments()` in `lib/api/labops.ts` using existing `fetchAllPages(...)` until `next === null` with `id` deduplication, loading state in `DashboardFilterBar`, and independent `ErrorState` retry for org filter errors.
- **Regression tests added:** Updated Vitest assertions (`alerts` length strictly `1`, no `"Retry"` button, `Clear dates` preserves campus & `includeRetired`, multi-page `next` loop + duplicate `id` dedupe + error retry recovery) and E2E spec assertions.
- **Verification commands & outcome:** `npm test` (`75/75`, `0`); `npm run build` (`0`).

### `M47-CR-05` — Utilization and Date Semantics (**Low**) — Status: **`FIXED`**
- **Original finding:** `asset_utilization_percent` does not cap values above `100.00%` when bookings exceed nominal `GOV-013` daily hours (`8h`), date cutoffs use `UTC`, and out-of-scope UUID filters return `200` with zeroed metrics; docs needed explicit precision on these intentional semantics.
- **Root cause:** Ambiguous wording (`"capped/guarded"`) in `M4_7_IMPLEMENTATION_PLAN.md` and unstated edge semantics in `API_SPECIFICATION.md`.
- **Changed files:**
  - `backend/tests/test_phase4_m47_unit.py`
  - `backend/tests/test_phase4_m47_postgres.py`
  - `frontend/tests/phase4-m47-labops.test.tsx`
  - `docs/05-api/API_SPECIFICATION.md`
  - `docs/11-project-management/M4_7_IMPLEMENTATION_PLAN.md`
- **Exact correction:** Preserved raw `§3.8` utilization formula (zero-denominator guard -> `0.00`, uncapped above `100.00%`), preserved explicit `(UTC)` labels + non-enumerating zeroed `200` responses for out-of-scope/foreign UUIDs, documented all three behaviors verbatim in `API_SPECIFICATION.md` & `M4_7_IMPLEMENTATION_PLAN.md` (recording tenant-timezone localization as a deferred Phase-8/governance decision), and added unit, PG16, and UI tests verifying `150.00%` rendering.
- **Verification commands & outcome:** `pytest tests/test_phase4_m47_unit.py -v` (`7 passed`, `0`); `npm test` (`75/75`, `0`). PG16 `150.00%` execution pending remote CI.

### `M47-CR-06` — Coverage, Formatting and Report Accuracy (**Low**) — Status: **`FIXED`**
- **Original finding:** Stale coverage/timing figures in `PHASE_4_FORMAL_CLOSURE_REPORT.md`, lack of separation between offline branch coverage (`< 85%`) and CI `--cov-branch --cov-fail-under=85`, and Windows `npm run format:check` failing on 7 untouched M4.5 files.
- **Root cause:**
  - CI enforces `--cov-branch --cov-fail-under=85` across `apps` and `tests/test_phase4_*.py` (`ci.yml:780,782`); local offline execution skips all `32` `postgres_rls`/`cloud_live` tests, yielding `79%` total / `73%` Phase-4 offline branch coverage (vs `97%` on `dashboard.py`).
  - Formatting investigation proved Git system config `core.autocrlf=true` (`C:/Program Files/Git/etc/gitconfig`) checked out `7` pre-existing LF blobs in Git index as CRLF working-tree files (`w/crlf` while index remains `i/lf`), whereas `.prettierrc` uses Prettier `3.x` default `endOfLine: "lf"`. Because Git index is LF and `ubuntu-latest` CI checks out LF natively, mass-reformatting M4.5 files or altering `.gitattributes` across Windows working trees was intentionally avoided.
- **Changed files:**
  - `docs/11-project-management/M4_7_CODE_REVIEW_REMEDIATION_REPORT.md` *(this file)*
  - `docs/11-project-management/PHASE_4_FORMAL_CLOSURE_REPORT.md`
  - `docs/00-project-foundation/DOCUMENTATION_INDEX.md`
- **Verification commands & outcome:** Observed offline coverage measured with CI's `--cov-branch` flags and recorded honestly without mutating `.github/workflows/ci.yml` thresholds. Strict Prettier passes cleanly on all `11` M4.7 frontend files (`0`); `npm run format:check` exits `1` on Windows solely on the `7` untouched `w/crlf` M4.5 files.

---

## 3. Observed Post-Remediation Verification Outcomes

- **Backend executed locally (offline — no local PG16 / Redis 7):**
  - `ruff format --check .` -> `0` (`252 files already formatted`)
  - `ruff check . ..\frontend\e2e\helpers\provision_e2e_user.py` -> `0` (`All checks passed!`)
  - `mypy config apps` -> `0` (`206 source files`)
  - `lint-imports` -> `0` (`Contracts: 5 kept, 0 broken`)
  - `bandit -r config apps -c pyproject.toml -q` -> `0`
  - `pip-audit --local --progress-spinner off` -> `0` (`No known vulnerabilities found`)
  - `python manage.py check` -> `0` (`System check identified no issues (4 silenced)`)
  - `python manage.py makemigrations --check --dry-run` -> `0` (`No changes detected`; expected local PG connection timeout warning)
  - `python manage.py spectacular --validate --fail-on-warn` -> `0`
  - `pytest tests/test_phase4_m47_unit.py -v` -> `0` (`7 passed in 0.84s`)
  - `pytest -m "not postgres_rls and not cloud_live" --cov=apps --cov-branch` -> `0` (`248 passed, 32 deselected` in `29.56s`; `79%` offline branch coverage; `dashboard.py` **`97%`**)
  - Phase-4 offline branch check (`tests/test_phase4_*.py -m "not postgres_rls and not cloud_live" --cov=apps/researchops --cov=apps/labops --cov-branch`) -> `0` (`88 passed, 15 deselected` in `9.50s`; `73%` offline Phase-4 branch coverage)
  - `pytest --collect-only -q tests/test_phase4_m47_postgres.py` -> `0` (`2` integration tests collected)
- **Frontend executed locally (offline — no live backend):**
  - Strict `npx prettier --check` on all `11` M4.7 TS/TSX files -> `0`
  - `npm run format:check` -> `1` on Windows only (7 pre-existing `w/crlf` M4.5 files from `core.autocrlf=true`; index blobs `i/lf`)
  - `npm run lint` -> `0`
  - `npm run typecheck` -> `0`
  - `npm test` (`vitest run`) -> `0` (`11` files, `75/75` passed)
  - `npm run build` (`next build`) -> `0`
  - `npx playwright test --list e2e/phase4-m47-labops.spec.ts` -> `0` (`6` tests listed across `desktop-chromium` & `mobile-chromium`)

---

## 4. Remaining Limitations & Remote CI Gate

- **No local PostgreSQL 16 / Redis 7 / full-stack E2E runtime:** `32` tests (`@pytest.mark.postgres_rls` incl. `test_phase4_m47_postgres.py`, plus `@pytest.mark.cloud_live`), `--cov-fail-under=85` combined branch coverage, Stage 7a/7b migration & role checks, live Playwright (`--repeat-each=3 --retries=0`), and Gitleaks remote commit scan await explicit owner push authorization to execute on GitHub Actions CI.
- **No deployment or closure authorization implied:** `PHASE-4` remains **`HOLD`** pending owner review, remote CI green completion, and remaining open governance/specialist gates in [GOVERNANCE_DECISION_REGISTER.md](./GOVERNANCE_DECISION_REGISTER.md) (`15 APPROVED` incl. `GOV-038`; `GOV-003` remains `PENDING` overall for numeric quotas, `max_companies`, optional `max_student_profiles` guardrail, and add-on pricing while preserving PO-approved `2026-11-27` independent capacity add-ons and `2026-12-01` non-retired `max_assets` counting rule; `GOV-006` remains `PENDING SPECIALIST REVIEW` with Chartered Accountant verification outstanding while preserving `2026-11-27` PO `tax_exclusive` / `tax_inclusive=false` direction with GST itemized separately; plus `GOV-007`–`008`, `GOV-012`, `GOV-013` `PENDING`, and `GOV-015`–`031` with `GOV-015` unapproved / `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`).
