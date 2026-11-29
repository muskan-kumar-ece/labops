# LabOps — Phase-1 CI Database Isolation & Test Safety Remediation Report

**Remediation Date:** `2026-11-29`  
**Scope:** Remediation of `CRITICAL-01` (Django Test DB Alias Isolation), `CRITICAL-02` (Fail-Closed PostgreSQL Test Safety Guard & Markers), `CRITICAL-03` (Cleanup & Repeatability), Regression Tests, and CI Workflow Audit  
**Related Reports:** [PHASE_1_CI_EXECUTION_READINESS.md](PHASE_1_CI_EXECUTION_READINESS.md) · [PHASE_1_LIVE_INFRASTRUCTURE_ACCEPTANCE_REPORT.md](PHASE_1_LIVE_INFRASTRUCTURE_ACCEPTANCE_REPORT.md) · [ci.yml](../../.github/workflows/ci.yml)

---

## Final Verdict: **`CONDITIONAL PASS`**

Both critical defects (**`CRITICAL-01`** and **`CRITICAL-02` / `03`**) have been fixed, regression-tested (`64` offline unit tests passing at `91%` coverage), and verified fail-closed before database setup against Neon credentials. **PostgreSQL 16 integration tests (`test_postgres_rls.py`), live rollback-to-zero migration checks, Playwright `e2e-smoke`, and Gitleaks remain unexecuted** locally because no local Docker/PostgreSQL 16 server or pushed GitHub Actions CI run is authorized yet.

---

## 1. Summary of Code & Workflow Remediations

### 1.1 `CRITICAL-01` — Shared Test Database Alias Isolation (Separate Roles Preserved)
- **Files Changed:** [`backend/config/settings/_env.py`](../../backend/config/settings/_env.py), [`backend/config/settings/base.py`](../../backend/config/settings/base.py), [`backend/config/settings/test.py`](../../backend/config/settings/test.py)
- **Implementation:** Added `configure_shared_test_databases(DATABASES)` cleanly resolving both `default` and `platform_admin` to the exact same PostgreSQL server (`ENGINE`, `HOST`, `PORT`, `OPTIONS`), base database `NAME`, and explicit `"TEST": {"NAME": "<test_db_name>", "MIRROR": None, ...}` (`test_labops_ci` in CI, `test_labops_dev` locally), while **preserving separated `USER` and `PASSWORD` identities** (`labops_app` vs. `labops_platform_admin`). No additional privileges (`CREATEDB` or `SUPERUSER`) were granted to `labops_app`.
- **Single-Database Creation Verified:** Confirmed with Django's `get_unique_databases_and_mirrors(["default", "platform_admin"])` returning **1 deduplicated signature entry** (`('labops_dev', ['default', 'platform_admin'])`) and `mirrors == {}`.

### 1.2 `CRITICAL-02` & `CRITICAL-03` — Fail-Closed Test Safety Guard, Markers & Repeatability
- **Files Changed:** [`backend/tests/db_safety.py`](../../backend/tests/db_safety.py), [`backend/tests/conftest.py`](../../backend/tests/conftest.py), [`backend/tests/test_postgres_rls.py`](../../backend/tests/test_postgres_rls.py)
- **Pre-Connection Guard (`db_safety.py` & `conftest.py`):**
  - `assert_disposable_postgres_test_environment()` fails closed (`RuntimeError: TEST_DB_SAFETY_VIOLATION`) unless both `default` and `platform_admin` use PostgreSQL on an explicitly approved disposable host (`localhost`, `127.0.0.1`, `::1`, `postgres`), declare matching `test_`-prefixed `TEST.NAME` (and matching live `test_` `NAME`), share identical `HOST`/`PORT`, keep distinct runtime roles, and carry zero Neon/cloud/production hostnames (`neon.tech`, `-pooler.`, `.rds.amazonaws.com`, `prod`, `staging`) in `DATABASES` or env vars (`DATABASE_URL`, `DATABASE_URL_UNPOOLED`, `DATABASE_ADMIN_URL`).
  - `pytest_collection_finish()` in `conftest.py` enforces this check **before `django_db_setup` executes** whenever any `postgres_rls` test is collected (outside `--collect-only`).
  - `assert_live_connections_are_disposable_test_db()` executes `SELECT current_database(), current_user;` on both `default` and `platform_admin` inside every PostgreSQL RLS test prior to any data write.
- **Database Marker Coverage Across All Tests:**
  - `test_postgres_btree_gist_extension_and_non_bypassrls_role`: marked `@pytest.mark.django_db(databases=("default", "platform_admin"))`.
  - `TestPostgresRLSIntegration(TransactionTestCase)` (`test_rls_enforces_strict_tenant_isolation_across_phase1_tables`): sets `databases = ("default", "platform_admin")` and `@pytest.mark.django_db(databases=("default", "platform_admin"))`; verified via standalone `-k test_rls_enforces...` collection that `_get_databases_for_setup` binds **`{'default', 'platform_admin'}`**.
  - Audited all 7 unit test files (pure mocked/offline checks, `@pytest.mark.unit`) and `test_cloud_connectivity.py` (`@pytest.mark.cloud_live`, gated read/ping live checks behind `LABOPS_RUN_CLOUD_TESTS=true`).
- **Cleanup & Trigger-Safe Repeatability:**
  - `TestPostgresRLSIntegration._fixture_teardown()` omits Django's `flush` (`TRUNCATE`), which `labops_app` intentionally lacks privileges to execute, and safely cleans disposable mutable records (`MembershipPermission`, `MembershipRole`, `RolePermission`, `Role`, `InstitutionRelationship`, `Invitation`, `Membership`, `Department`, `Campus`, `Permission`, unreferenced `User`), archives test `Tenant` rows to `TERMINATED`, and preserves append-only `audit_logs` / `platform_audit_logs` triggers and `ON DELETE RESTRICT` actor integrity untouched inside ephemeral `run_tag`-isolated CI databases.

---

## 2. CI Workflow Verification ([.github/workflows/ci.yml](../../.github/workflows/ci.yml))

Updated Stage 8 to assert both `default` (`labops_app`) and `platform_admin` (`labops_platform_admin`) share `TEST.NAME == "test_labops_ci"` prior to executing single-process sequential `pytest --reuse-db -m "not cloud_live" --cov=apps --cov-report=term-missing`:
- **PostgreSQL 16 & Redis 7 Services:** Isolated per workflow job (`postgres:16-alpine`, `redis:7-alpine`) with active health checks.
- **Database Init & Alias Coverage:** Stage 6 initializes `labops_ci` & `test_labops_ci`; Stage 7a migrates, rolls back (`audit zero -> permissions zero -> organizations 0001 -> H-05 privilege check -> organizations zero -> accounts zero`), re-migrates `labops_ci`, and migrates `test_labops_ci` as `labops_migrator`; Stage 8 executes sequentially in one process (no `-n auto` parallel workers against `test_labops_ci`).
- **E2E & Secret Scan:** `e2e-smoke` migrates cleanly under scoped `LABOPS_MIGRATION_JOB=true`, clears migrator credentials before `runserver`, checks `/health/ready/`, and runs Playwright + `@axe-core/playwright`; `secret-scan` runs `gitleaks/gitleaks-action@v2` (`fetch-depth: 0`, `GITHUB_TOKEN`; `GITLEAKS_LICENSE` needed only if hosted in a GitHub Organization).

---

## 3. Verification Results (Actual Evidence After Remediation)

| Check / Command | Scope | Result | Notes |
|---|---|---|---|
| `ruff format --check .` | Backend (100 files) | **PASS** | Ran cleanly after final code edit |
| `ruff check .` | Backend lint + security (`S`) | **PASS** | `All checks passed!` |
| `mypy config apps` | Strict typing (`87` files) | **PASS** | `Success: no issues found` |
| `lint-imports` | 5 DAG contracts (`74` files) | **PASS** | `Contracts: 5 kept, 0 broken.` |
| `bandit -r config apps -c pyproject.toml` | Security AST scan (`6,133` lines) | **PASS** | `No issues identified.` |
| `manage.py check` | Django system validation | **PASS** | `0` issues |
| `pytest -m "not postgres_rls and not cloud_live" --cov=apps` | Complete offline regression suite (`test_test_db_isolation.py` + existing tests) | **PASS** | **64 passed**, `8` deselected, `91%` coverage |
| `LABOPS_RUN_CLOUD_TESTS=true pytest -m postgres_rls` | Live Neon safety guard test | **PASS (Blocked Fail-Closed)** | Aborted before DB setup (`exit 3`): `TEST_DB_SAFETY_VIOLATION: Managed cloud/Neon host ... in env:DATABASE_URL is strictly prohibited` |
| `LABOPS_RUN_CLOUD_TESTS=true pytest -m cloud_live -rs` | Read-only live Neon/Upstash suite | **PASS (R2 SKIP)** | **5 passed, 1 skipped**, `66` deselected |
| `pytest -m postgres_rls` (on PG 16) / Rollback Stage 7a / `e2e-smoke` / `gitleaks` | GitHub Actions PG 16 gates | **UNEXECUTED locally** | Awaits authorized commit + remote PG 16 CI execution |
