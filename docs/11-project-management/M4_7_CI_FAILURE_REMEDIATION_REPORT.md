# LabOps M4.7 — CI Failure Investigation & Remediation Report

**Report Date:** 2026-12-07  
**Status:** **`REMEDIATION PARTIALLY COMPLETE — BLOCKERS REMAIN`**  
**Target Repository & Branch:** `muskan-kumar-ece/labops` — `feat/labops-m4.7-operational-dashboard`  
**Pre-Remediation Commit (CI Baseline):** `15e563d8a51ddbdc399d6af0abdc268cf34d3da2` (atop `origin/main` `3aebd24533e9117905a1e2169b08c9a581a6d74b`)  
**Phase-4 Closure / Production Readiness Claim:** **NOT CLAIMED** *(Remote PostgreSQL 16 + Redis + Playwright CI verification and unresolved `GOV-*` governance approvals remain open.)*

---

## 1. Original CI Failure Evidence

- **GitHub Actions Run:** `47738043268` (Workflow Run `#96`), URL `https://github.com/muskan-kumar-ece/labops/actions/runs/47738043268`
- **Tested Commit:** `15e563d8a51ddbdc399d6af0abdc268cf34d3da2` (`feat/labops-m4.7-operational-dashboard`)
- **Job Matrix:**
  1. `Secret Detection (Gitleaks)` (`146362601050`): `completed` / **`success`**
  2. `Frontend Format, Lint, Typecheck, Vitest & Next Build` (`146362601428`): `completed` / **`success`**
  3. `Backend Lint, Typecheck, DAG, OpenAPI & Real PG 16 Tests` (`146362601444`): `completed` / **`failure`**
     - Stages 1–7b (`ruff`, `mypy config apps`, `import-linter`, `bandit` + `pip-audit`, PostgreSQL 16.16 + Redis 7 init, migration upgrade/rollback/privilege checks, OpenAPI validation, and live `labops_app` DB/Redis connectivity): **Passed**
     - Stage 8 (`pytest --reuse-db -m "not cloud_live" --cov=apps --cov-branch --cov-fail-under=85 --cov-report=term-missing`): **Failed**
       - Result: **`2 failed, 272 passed, 6 deselected, 11 warnings in 44.50s`**
       - Branch coverage: **`87.32%`** (`18073 Stmts, 1612 Miss, 5326 Branch, 1034 BrPart`, rounded `87%`; `>= 85%` gate met)
  4. `Phase 0-3 Full-Stack Playwright Smoke & Accessibility (PG 16 + Redis)` (`146363644037`): `completed` / **`skipped`** (gated on `backend-checks` and `frontend-checks`)
- **Exact Failing Test Cases:**
  1. `FAILED tests/test_phase4_m47_postgres.py::TestPhase4M47PostgresIntegration::test_m47_dashboard_metrics_boundaries_scoping_rls_and_query_budget - TypeError: _create_session_for_user() got an unexpected keyword argument 'mfa_verified'` (`backend/tests/test_phase4_m47_postgres.py:89` pre-fix)
  2. `FAILED tests/test_phase4_m47_postgres.py::TestPhase4M47PostgresIntegration::test_m47_postgres_boundaries_upcoming_today_empty_scopes_and_owned_only - AttributeError: 'TestPhase4M47PostgresIntegration' object has no attribute '_cleanup_tenants'` (`backend/tests/test_phase4_m47_postgres.py:1163` pre-fix)
- **Expected Negative-Path DB Log Evidence:** Container logs in Run `47738043268` recorded PostgreSQL RLS rejection lines (e.g., `ERROR: new row violates row-level security policy for table "payment_transactions"` and `"laboratory_types"`). These are intentional assertions verifying fail-closed `FORCE ROW LEVEL SECURITY`, not CI defects.

---

## 2. Root Cause of Failure A (`TypeError` in Session Creation Helper)

- **Production Signature (`backend/apps/permissions/auth_services.py:272-330`):**
  `_create_session_for_user(*, user, tenant_id, membership, mfa_verified_at: Any | None, token_family_id=None, ip_address=None, user_agent="") -> AuthSessionTokens` accepts a nullable timestamp `mfa_verified_at` (evaluating `mfa_satisfied = mfa_verified_at is not None`), enters `with tenant_context(tenant_id):` for RBAC MFA lookup, and returns a single `AuthSessionTokens` dataclass (not a tuple).
- **Test Defect (`backend/tests/test_phase4_m47_postgres.py:89` pre-fix):**
  The test helper `_auth_client_for_member` passed an invalid boolean keyword argument `mfa_verified=mfa_verified`, attempted invalid 2-tuple unpacking (`tokens, _ = _create_session_for_user(...)`), and omitted an outer `with tenant_context(tenant_id):` block (compare sibling helpers in `tests/test_phase4_m45_postgres.py` and `tests/test_phase4_m46_postgres.py`).
- **Why Missed Prior to Remote CI:**
  1. `backend/pyproject.toml:29` configures `mypy` with `exclude = ["^\\.venv/", "^tests/"]` and CI runs `mypy config apps`, so test files are not type-checked in standard CI Stage 3.
  2. Local Windows SQLite runs deselect `@pytest.mark.postgres_rls`, leaving `_auth_client_for_member` unexecuted offline.

---

## 3. Root Cause of Failure B (`AttributeError` on `_cleanup_tenants`)

- **Lifecycle Structure (`backend/tests/test_phase4_m47_postgres.py:103-135`):**
  `TestPhase4M47PostgresIntegration` inherits directly from `django.test.TransactionTestCase` (no shared custom integration base class) and defines `_fixture_teardown(self)` reading `_cleanup_tenants` / `_cleanup_users` via `getattr(self, ..., [])`.
- **Inconsistent Per-Method Initialization (pre-fix):**
  Method 1 (`test_m47_dashboard_metrics_boundaries_scoping_rls_and_query_budget`) initialized `self._cleanup_tenants = []`, `self._cleanup_users = []`, and ran `tests/db_safety.py` guards inline inside the test body, whereas Method 2 (`test_m47_postgres_boundaries_upcoming_today_empty_scopes_and_owned_only`) omitted those inline initializations and appended directly (`self._cleanup_tenants.append(tenant_edge.id)` at pre-fix line `1163`), raising `AttributeError`.

---

## 4. Exact Files Changed

Only targeted test and remediation-documentation files were modified/added atop `15e563d8a51ddbdc399d6af0abdc268cf34d3da2`:

| File Path | Change Type | Scope Summary |
|---|---|---|
| [test_phase4_m47_postgres.py](../../backend/tests/test_phase4_m47_postgres.py) | Modified (`+20/-19` lines) | Fixed `_auth_client_for_member` contract + added `TestPhase4M47PostgresIntegration.setUp` lifecycle cleanup init |
| [test_phase4_m47_unit.py](../../backend/tests/test_phase4_m47_unit.py) | Modified (`+110/-2` lines) | Added `2` offline unit regression tests locking session helper signature and `setUp`/`_fixture_teardown` lifecycle |
| [M4_7_CI_FAILURE_REMEDIATION_REPORT.md](./M4_7_CI_FAILURE_REMEDIATION_REPORT.md) | Created | This remediation investigation and verification report |
| [DOCUMENTATION_INDEX.md](../00-project-foundation/DOCUMENTATION_INDEX.md) | Modified (`+1` row) | Registered `M4_7_CI_FAILURE_REMEDIATION_REPORT.md` |

**Zero changes** were made to production backend code (`backend/apps/**`, `backend/config/**`), database migrations, frontend source/config (`frontend/**`), `.github/workflows/ci.yml`, `GOVERNANCE_DECISION_REGISTER.md`, or protected WIP worktree `c:/workflow/procamp`.

---

## 5. Explanation of Each Fix

1. **Fix A — Align Test Auth Helper with Canonical Session Contract ([test_phase4_m47_postgres.py](../../backend/tests/test_phase4_m47_postgres.py#L81-L99)):**
   - Wrapped `_create_session_for_user(...)` inside `with tenant_context(tenant_id):`.
   - Removed bogus tuple unpacking (`tokens = _create_session_for_user(...)`, receiving `AuthSessionTokens`).
   - Mapped `mfa_verified: bool` to `mfa_verified_at=timezone.now() if mfa_verified else None`, preserving real MFA token claims without altering production `auth_services.py`.
2. **Fix B — Centralize Cleanup Initialization & DB Safety Guards in `setUp` ([test_phase4_m47_postgres.py](../../backend/tests/test_phase4_m47_postgres.py#L108-L135)):**
   - Added `setUp(self) -> None` calling `super().setUp()`, initializing `self._cleanup_tenants: list[uuid.UUID] = []` and `self._cleanup_users: list[uuid.UUID] = []`, and running `assert_disposable_postgres_test_environment(check_live_db_name=True)` and `assert_live_connections_are_disposable_test_db(...)` before every test method runs.
   - Removed duplicate inline cleanup/db-safety setup from `test_m47_dashboard_metrics_boundaries_scoping_rls_and_query_budget` so both PG integration methods follow one lifecycle.
   - Kept `_fixture_teardown` deleting `UserSession` rows first and transitioning created `Tenant` rows to `TenantStatus.TERMINATED` inside `platform_admin_db_context()`, then closing Django DB connections—respecting immutable triggers and `PROTECT` FKs while ensuring cleanup runs even on mid-test failures.

---

## 6. Tests Added or Modified

### Modified PostgreSQL Integration Tests ([test_phase4_m47_postgres.py](../../backend/tests/test_phase4_m47_postgres.py))
- `TestPhase4M47PostgresIntegration.test_m47_dashboard_metrics_boundaries_scoping_rls_and_query_budget` (`L137+`)
- `TestPhase4M47PostgresIntegration.test_m47_postgres_boundaries_upcoming_today_empty_scopes_and_owned_only` (`L1094+`)

### Added Offline Unit Regression Tests ([test_phase4_m47_unit.py](../../backend/tests/test_phase4_m47_unit.py#L691-L793))
1. `test_m47_postgres_auth_helper_matches_session_contract` (`L691-L741`): Binds keyword arguments against `inspect.signature(_create_session_for_user)` (`sig.bind(**kwargs)`), asserts `mfa_verified_at` is a `datetime` for `mfa_verified=True` and `None` for `mfa_verified=False`, asserts `mfa_verified` is absent, and checks `ACCESS_COOKIE_NAME` binding on `APIClient`.
2. `test_m47_postgres_fixture_lifecycle_initializes_and_cleans_up` (`L744-L793`): Executes `case.setUp()` on `test_m47_postgres_boundaries_upcoming_today_empty_scopes_and_owned_only`, verifies `_cleanup_tenants == []` and `_cleanup_users == []`, appends IDs, and asserts `_fixture_teardown()` deletes `UserSession` first, updates `Tenant` to `TenantStatus.TERMINATED`, and closes active connections.

---

## 7. PostgreSQL 16 Verification Results

| Check | Status | Details & Evidence |
|---|---|---|
| Pre-edit local PG16 execution (`pytest tests/test_phase4_m47_postgres.py -v`) | **Failed / Blocked by unavailable infrastructure** | Exited `1` with `django.db.utils.OperationalError: connection timeout expired` on `localhost:5432` (`::1` / `127.0.0.1`). Workstation lacks Docker, WSL2 Linux distros, PostgreSQL 16, and Redis 7 (`tests/db_safety.py` prohibits Neon targets). |
| Post-fix PG16 test collection (`pytest --collect-only -q tests/test_phase4_m47_postgres.py`) | **Passed** | Collected `2` tests cleanly (`tests/test_phase4_m47_postgres.py: 2`). |
| Post-fix PG16 runtime execution (RLS isolation, Tenant A/B isolation, empty scope, `OWNED_ONLY`, SQL budgets, cleanup) | **Not run / Blocked by unavailable infrastructure** | Static source parity audit confirmed `dashboard.py`, `auth.py`, `catalog.py`, `assertNumQueries(8)`, and query-budget compatibility; live PG16 + `labops_app` `FORCE RLS` execution requires remote GitHub Actions CI after owner push authorization. |

---

## 8. Full Backend Test & Static Verification Results

| Check | Status | Exact Result |
|---|---|---|
| `pytest tests/test_phase4_m47_unit.py -v` | **Passed** | `9 passed in 0.69s` (standalone rerun; `9 passed in 0.96s` in batch verification) |
| `pytest -m "not postgres_rls and not cloud_live" --cov=apps --cov-branch` | **Passed (Filtered Offline Subset)** | `250 passed, 32 deselected, 11 warnings in 31.82s` (`32` PG16/cloud tests deselected) |
| `pytest tests/test_phase4_*.py -m "not postgres_rls and not cloud_live" --cov=apps/researchops --cov=apps/labops --cov-branch` | **Passed (Filtered Offline Subset)** | `90 passed, 15 deselected in 9.48s` |
| `ruff format --check .` | **Passed** | `252 files already formatted` |
| `ruff check . ..\frontend\e2e\helpers\provision_e2e_user.py` | **Passed** | `All checks passed!` |
| `mypy config apps` | **Passed** | `Success: no issues found in 206 source files` |
| `mypy tests/test_phase4_m47_postgres.py` | **Passed** | `Success: no issues found in 1 source file` |
| `mypy --explicit-package-bases tests/test_phase4_m47_unit.py` | **Passed** | `Success: no issues found in 1 source file` |
| `lint-imports` | **Passed** | `Analyzed 193 files, 564 dependencies. Contracts: 5 kept, 0 broken.` |
| `bandit -r config apps -c pyproject.toml -q` | **Passed** | Exit `0` |
| `pip-audit --local --progress-spinner off` | **Passed** | `No known vulnerabilities found` |
| `python manage.py check --settings=config.settings.test` | **Passed** | `System check identified no issues (4 silenced).` |
| `python manage.py spectacular --validate --fail-on-warn --settings=config.settings.test` | **Passed** | `OPENAPI_VALIDATE=0` |
| CI PG16 full suite (`-m "not cloud_live" --cov-fail-under=85`) | **Not run / Blocked by unavailable infrastructure** | Offline host lacks PG16/Redis; Run `#96` (`47738043268`) pre-fix baseline was `2 failed, 272 passed, 6 deselected` at `15e563d`. |

---

## 9. Branch Coverage Percentage

- **Offline full backend run (`not postgres_rls and not cloud_live`):** **`79%`** (`18073 Stmts, 2959 Miss, 5326 Branch, 1189 BrPart`) — expected below 85% offline solely because `32` PostgreSQL RLS/cloud integration tests were deselected.
- **Offline Phase-4 run (`test_phase4_*.py -m "not postgres_rls and not cloud_live"`):** **`73%`** across `apps/researchops` and `apps/labops` (`9059 Stmts, 2062 Miss, 2816 Branch, 609 BrPart`), with [dashboard.py](../../backend/apps/labops/services/dashboard.py) at **`97%`** (`182 Stmts, 1 Miss, 46 Branch, 5 BrPart`).
- **Pre-fix PG16 CI baseline (Run `#96 / 47738043268` at `15e563d`):** **`87.32%`** (`>= 85%` required).
- **Post-fix PG16 CI branch coverage:** **Not run / Blocked by unavailable infrastructure** (pending remote CI run after push authorization).

---

## 10. Frontend Verification Results

Zero frontend files were modified. Local checks on `c:/workflow/procamp-m45-reconcile/frontend`:

| Check | Status | Details |
|---|---|---|
| `npx prettier --check` (11 M4.7 TS/TSX files) | **Passed** | `All matched files use Prettier code style!` |
| `npm run lint` (`eslint .`) | **Passed** | Exit `0` |
| `npm run typecheck` (`next typegen && tsc --noEmit`) | **Passed** | Exit `0` (`Types generated successfully`) |
| `npm run test` (`vitest run`) | **Passed** | `11 passed (11)` files, `75 passed (75)` tests in `14.20s` (including `7` M4.7 dashboard tests in `tests/phase4-m47-labops.test.tsx`) |
| `npm run build` (`next build`) | **Passed** | Next.js `16.4.6` (Turbopack) build exited `0` (`/labops/dashboard` dynamic route `ƒ`) |
| `npm audit` | **Not run locally** | Passed in CI Run `#96` (`47738043268`) Stage 5 at `15e563d`; zero frontend files/dependencies modified here. |

---

## 11. Playwright Results (Collection vs. Execution)

- **Collection Only (`npx playwright test tests/phase4-m47-labops.spec.ts --list`):** **Passed** — `Total: 6 tests in 1 file` (`desktop-chromium` + `mobile-chromium` across `3` M4.7 scenarios).
- **Execution (`--repeat-each=3 --retries=0`):** **Not run / Blocked by unavailable infrastructure** — requires live PostgreSQL 16 + Redis 7 + full-stack app servers. In CI Run `#96` (`47738043268`), job `Phase 0-3 Full-Stack Playwright Smoke & Accessibility (PG 16 + Redis)` was **`skipped`** due to `backend-checks` failing. Playwright execution is **not** claimed as passed.

---

## 12. Security & Governance Invariant Verification

All existing security controls and governance boundaries remain unchanged:
- **`GOV-038` (Maker-checker stock adjustments):** **Passed (Unchanged)** — zero modifications to `inventory.py`, models, permissions, or ledger triggers; offline suite passes. Live PG16 enforcement remains pending CI re-run.
- **`GOV-015` (`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`):** **Passed** — verified `default=False` in [base.py](../../backend/config/settings/base.py#L187-L188); `labops.bookings.view` not added/enabled; M4.7 endpoint enforces canonical `analytics.dashboard.view`.
- **`GOV-013` (Utilization default hours pending ratification):** **Passed** — verified `LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY` default `8` in [base.py](../../backend/config/settings/base.py#L190-L193) and tested by `test_resolve_bookable_hours_per_day_and_env_validation` + `test_dashboard_view_rbac_filter_validation_and_gov013_non_override`.
- **Dashboard Contract, Tenant Isolation & Architecture:** `GET /api/v1/labops/dashboard/` retains exact 11 KPI cards, `ScopeResolver` fail-closed behavior, and `import-linter` DAG integrity (`5 kept, 0 broken`). Live `labops_app` `FORCE RLS` runtime proof on PG16 awaits remote CI.

---

## 13. Migration Status

- **Zero** migration files added, modified, or removed.
- `python manage.py makemigrations --check --dry-run --settings=config.settings.test`: **Passed schema diff check (`No changes detected`, exit `0`)**, emitting the expected offline PostgreSQL connection-timeout warning when attempting to query `localhost:5432` for DB migration history.
- Prior CI Stage 7a at `15e563d` confirmed `56` domain tables, `49` `FORCE RLS` tables, `2` GiST exclusion constraints, `>= 52` permissions, and rollback/re-apply integrity; zero schema changes occurred afterward.

---

## 14. Git Branch, HEAD SHA & Working-Tree Status

- **Repository & Branch:** `muskan-kumar-ece/labops` — `feat/labops-m4.7-operational-dashboard`
- **Upstream Base (`origin/main`):** `3aebd24533e9117905a1e2169b08c9a581a6d74b`
- **Parent Commit (CI Run `#96` Commit):** `15e563d8a51ddbdc399d6af0abdc268cf34d3da2` (preserved unmodified; remediation committed locally atop this SHA)
- **Protected WIP Worktree (`c:/workflow/procamp`):** Verified **untouched** at `e4a701065c7e144d56c8763bedabe79284521c3f` (`25` entries in `git status --short`).

---

## 15. Remaining Blockers

1. **Unavailable Local PG16 / Redis Infrastructure:** Workstation has no Docker, WSL2 Linux distro, PostgreSQL 16, or Redis 7 (and `tests/db_safety.py` prohibits Neon targets), blocking local execution of `@pytest.mark.postgres_rls`, `--cov-fail-under=85` with PG16 tests, and full-stack Playwright E2E (`--repeat-each=3 --retries=0`).
2. **Remote Push & CI Re-Run Authorization Required:** `git push` to GitHub Actions is prohibited without explicit owner authorization, so Run `#96` failures are fixed locally and locked by unit regression tests, but a post-fix green GitHub Actions CI run has **not** yet executed.
3. **Unresolved Governance Decisions (Existing Scope Boundary, Unchanged):** Open `GOV-*` items (e.g., `GOV-003` numeric quotas, `GOV-006` CA review, `GOV-013` open-hours ratification) remain outside this task's scope and still block full Phase-4 closure / production launch.

---

## 16. Remote Operation Attestation & Final Verdict

- **No Git push, pull request creation, merge, branch setting change, CI workflow edit, or deployment occurred.**
- **Final Remediation Status:** **`REMEDIATION PARTIALLY COMPLETE — BLOCKERS REMAIN`**
