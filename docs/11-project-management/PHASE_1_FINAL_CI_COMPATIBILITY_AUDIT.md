# LabOps — Phase-1 Final CI Compatibility Audit

**Audit Date:** `2026-11-29`  
**Scope:** Final pre-staging compatibility verification of GitHub Actions PostgreSQL 16 service networking, `db_safety.py`, Django alias database sharing, Neon fail-closed protections, and sequential `test_postgres_rls.py` repeatability  
**Related Documents:** [PHASE_1_CI_DATABASE_ISOLATION_REMEDIATION_REPORT.md](PHASE_1_CI_DATABASE_ISOLATION_REMEDIATION_REPORT.md) · [PHASE_1_CI_EXECUTION_READINESS.md](PHASE_1_CI_EXECUTION_READINESS.md) · [ci.yml](../../.github/workflows/ci.yml)

---

## Final Verdict: **`PASS`**

All six targeted CI compatibility requirements pass with verified evidence. During the sequential execution audit of [`test_postgres_rls.py`](../../backend/tests/test_postgres_rls.py), one latent collision risk in `run_tag` (`generate_uuid7().hex[:8]`, which remains constant across the upper 32-bit timestamp epoch for ~65.5 seconds) was identified and resolved (`generate_uuid7().hex[-12:]`), and explicit parametrized CI hostname/rejection assertions (`localhost`, `127.0.0.1`, `::1`, `postgres`, plus Neon/RDS/Supabase/Render/staging/prod/external hosts) were added to [`test_test_db_isolation.py`](../../backend/tests/test_test_db_isolation.py).

**Authorized Recommendation:** Repository staging, commit creation, remote configuration, and pushing to trigger the GitHub Actions CI pipeline on a dedicated PostgreSQL 16 runner may now be authorized. *(Not executed during this audit.)*

---

## 1. Evidence by Requirement

### 1.1 GitHub Actions PostgreSQL 16 Service Configuration & `db_safety.py`
- **Workflow Configuration ([`.github/workflows/ci.yml`](../../.github/workflows/ci.yml)):**
  - Both `backend-checks` (lines `16–29`, `40–52`) and `e2e-smoke` (lines `170–183`, `194–207`) run on `ubuntu-latest` directly on the runner host and configure `services.postgres` (`image: postgres:16-alpine`, `POSTGRES_DB: labops_ci`, `POSTGRES_USER: postgres`, published `ports: 5432:5432`, health-checked via `pg_isready -U postgres -d labops_ci`).
  - Both jobs export `DJANGO_SETTINGS_MODULE: config.settings.test`, `DATABASE_HOST: localhost`, `DATABASE_PORT: "5432"`, `DATABASE_NAME: labops_ci`, `DATABASE_APP_USER: labops_app`, `DATABASE_ADMIN_USER: labops_platform_admin`, `DATABASE_SSL_MODE: disable`, and `DATABASE_CONN_MAX_AGE: "0"`.
  - Stage 6 initializes extensions/roles in `labops_ci`, creates `test_labops_ci`, and initializes extensions/roles in `test_labops_ci` (`01-init-roles-and-extensions.sql`). Stage 7a runs rollback/re-apply on `labops_ci` and migrates `DATABASE_NAME=test_labops_ci` as `labops_migrator`. Stage 8 asserts test DB alias convergence and executes single-process sequential `pytest --reuse-db -m "not cloud_live" --cov=apps --cov-report=term-missing`.
- **Safety Guard Implementation ([`backend/tests/db_safety.py`](../../backend/tests/db_safety.py)):**
  - Lines `10–24`: `DISPOSABLE_TEST_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "postgres"})`, `REQUIRED_TEST_ALIASES = ("default", "platform_admin")`, `_PROHIBITED_TEST_RUNTIME_USERS = frozenset({"postgres", "neondb_owner", "neon_superuser", "labops_migrator"})`, and `_CLOUD_HOST_MARKERS` (`neon.tech`, `.neon.`, `-pooler.`, `.rds.amazonaws.com`, `.supabase.`, `.render.com`, `.azure.com`, `.upstash.io`).
  - `_validate_disposable_host()` (lines `38–60`) fails closed (`RuntimeError: TEST_DB_SAFETY_VIOLATION`) on empty hosts, any cloud marker in `_CLOUD_HOST_MARKERS`, `"prod"` or `"staging"` substrings, or any host outside `DISPOSABLE_TEST_HOSTS`.

### 1.2 Acceptance of CI Service Hostnames & Expected `test_labops_ci` Database
- Both the actual `ci.yml` runner hostname (`localhost` over published port `5432`) and container-networked service hostname (`postgres`) are explicitly whitelisted by `DISPOSABLE_TEST_HOSTS`.
- **Direct CI Simulation Verified (`config.settings.test` with exact CI `env` variables):**
  - `DATABASE_HOST=localhost` -> `PASS localhost test_labops_ci [('labops_ci', ['default', 'platform_admin'])]`
  - `DATABASE_HOST=postgres` -> `PASS postgres test_labops_ci [('labops_ci', ['default', 'platform_admin'])]`
- **Parametrized Unit Coverage ([`backend/tests/test_test_db_isolation.py`](../../backend/tests/test_test_db_isolation.py)):**
  - `test_safety_guard_accepts_approved_disposable_local_test_db` verifies all four approved hosts (`localhost`, `127.0.0.1`, `::1`, `postgres`) both pre-setup (`NAME=labops_ci`, `TEST.NAME=test_labops_ci`, `check_live_db_name=False`) and post-setup (`NAME=test_labops_ci`, `check_live_db_name=True`).
  - `test_safety_guard_rejects_neon_staging_prod_and_cloud_hosts_fail_closed` verifies fail-closed rejection across Neon, RDS, Supabase, Render, `staging-pg.internal`, `prod-pg.internal`, and `db.example.com`.

### 1.3 Single Disposable Test Database with Separate Alias Credentials
- In [`backend/config/settings/test.py`](../../backend/config/settings/test.py) (line `15`) and [`backend/config/settings/_env.py`](../../backend/config/settings/_env.py) (lines `388–433`), `configure_shared_test_databases(DATABASES)` sets both `default` and `platform_admin` to identical `ENGINE`, `HOST`, `PORT`, `OPTIONS`, `NAME`, and `TEST: {"NAME": "test_labops_ci", "MIRROR": None, ...}`, while preserving distinct `USER` (`labops_app` vs. `labops_platform_admin`) and `PASSWORD`.
- Confirmed via Django's `get_unique_databases_and_mirrors(["default", "platform_admin"])`: returns **1 unique DB entry** (`('labops_ci', ['default', 'platform_admin'])`) and `mirrors == {}`. No extra privileges were granted to `labops_app`.

### 1.4 Neon Fail-Closed Protection Intact
- In [`backend/tests/conftest.py`](../../backend/tests/conftest.py) (lines `11–19`), `pytest_collection_finish` invokes `assert_disposable_postgres_test_environment(check_live_db_name=False)` whenever any `postgres_rls` test is collected outside `--collect-only`, inspecting `settings.DATABASES` plus `DATABASE_URL`, `DATABASE_URL_UNPOOLED`, and `DATABASE_ADMIN_URL`.
- Executed `LABOPS_RUN_CLOUD_TESTS=true pytest -m postgres_rls --tb=short` locally while Neon credentials were present in `backend/.env`: aborted cleanly before `django_db_setup` with **`EXIT_CODE=3`** (`RuntimeError: TEST_DB_SAFETY_VIOLATION: Managed cloud/Neon host 'ep-old-pond-biygnbue-pooler.c-5.ap-southeast-1.aws.neon.tech' in env:DATABASE_URL is strictly prohibited for PostgreSQL test suites.`).
- Additionally, inside every PostgreSQL RLS test, `assert_live_connections_are_disposable_test_db(connections, expected_test_db_name=...)` runs `SELECT current_database(), current_user;` on both `default` and `platform_admin` before writes.

### 1.5 Sequential RLS Cleanup & Repeatability (`--reuse-db`)
- **Finding Fixed During Audit:** [`test_postgres_rls.py`](../../backend/tests/test_postgres_rls.py) previously derived `run_tag = generate_uuid7().hex[:8]`. Empirically verified with `uuid_utils.uuid7()` that `.hex[:8]` (the upper 32 bits of the 48-bit millisecond timestamp) stays identical (`01a22611 == 01a22611`) for ~65.5 seconds, which would cause unique constraint collisions (`uq_users_email_lower`, `uq_tenants_slug`, `uq_invitations_token_hash`) on consecutive `--reuse-db` runs. Updated line `228` to `generate_uuid7().hex[-12:]` (48-bit random `rand_b` tail).
- **Cleanup & Isolation Review ([`test_postgres_rls.py`](../../backend/tests/test_postgres_rls.py), lines `164–213`, `215–658`):**
  - `TestPostgresRLSIntegration` extends `TransactionTestCase` (`databases = ("default", "platform_admin")`) in autocommit mode, with every expected DB exception isolated cleanly (`transaction.atomic()` savepoints inside `tenant_context`, autocommit single-statement failures in lines `606–617` and `644–658`).
  - `_fixture_teardown()` validates `assert_disposable_postgres_test_environment(check_live_db_name=True)`, deletes mutable test rows in dependency-safe order (`Membership`, `Department`, `Campus`, `Invitation`, `Role`, `MembershipPermission`, `MembershipRole`, `RolePermission`, `InstitutionRelationship`, `Permission`, unreferenced `bob`), transitions created `Tenant` records to `TERMINATED`, and leaves immutable `audit_logs` / `platform_audit_logs` plus `ON DELETE RESTRICT` actor records `run_tag`-isolated.
  - Because `run_tag` is globally unique per execution and RLS filters all `tenant_context(tenant_b.id)` / unset-context `_TIER3_COUNT_QUERIES` queries strictly by `app.current_tenant_id`, sequential `--reuse-db` runs do not interfere with prior terminated artifacts.

### 1.6 Zero Accidental Neon Writes Across the Entire Test Suite
- Audited all 10 test modules in `backend/tests/`:
  - 8 offline unit/migration/schema/safety suites (no `django_db` DB connections; run against mocked/in-memory Django setup).
  - [`test_cloud_connectivity.py`](../../backend/tests/test_cloud_connectivity.py) (`@pytest.mark.cloud_live`): gated off by default unless `LABOPS_RUN_CLOUD_TESTS=true`, performs read-only PostgreSQL/Redis checks, and is excluded by `-m "not cloud_live"` in CI.
  - [`test_postgres_rls.py`](../../backend/tests/test_postgres_rls.py) (`@pytest.mark.postgres_rls`): blocked pre-collection by `pytest_collection_finish` (`conftest.py`) and pre-write by `assert_live_connections_are_disposable_test_db` whenever Neon or non-disposable hosts appear.

---

## 2. Verification Results (Executed After Final Code Edit)

| Check / Command | Scope | Result | Notes |
|---|---|---|---|
| `ruff format --check .` | Backend (`100` files) | **PASS** | `100 files already formatted` |
| `ruff check .` | Backend lint & security (`S`) | **PASS** | `All checks passed!` |
| `mypy config apps` | Strict typing (`87` files) | **PASS** | `Success: no issues found in 87 source files` |
| `lint-imports` | 5 DAG contracts (`74` files) | **PASS** | `Contracts: 5 kept, 0 broken.` |
| `bandit -r config apps -c pyproject.toml -q` | Security AST scan | **PASS** | Exit code `0`, zero findings |
| `python manage.py check` | Django system checks | **PASS** | `0` issues (`3 silenced`) |
| `pytest -m "not postgres_rls and not cloud_live" --cov=apps` | Offline unit + isolation suite | **PASS** | **`74 passed`**, `8 deselected` (`postgres_rls` + `cloud_live`), `91%` coverage |
| CI env simulation (`DATABASE_HOST=localhost` & `postgres`) | `config.settings.test` + `get_unique_databases_and_mirrors` + `db_safety` | **PASS** | Both hosts resolved `('labops_ci', ['default', 'platform_admin'])` -> `test_labops_ci` with distinct roles |
| `LABOPS_RUN_CLOUD_TESTS=true pytest -m postgres_rls` | Live Neon pre-connection block | **PASS (Blocked)** | Exited `3` before DB setup (`TEST_DB_SAFETY_VIOLATION` on Neon host) |
| Master PRD integrity & Git state | PRD + staging + remotes | **PASS** | [`labops-master-prd-architecture.md`](../labops-master-prd-architecture.md) = `52,623` bytes (`7df575b22fc20a71c8c03849052feeb9c8b526d9`); staged: `0`; remotes: `0`; `backend/.env` gitignored |
| Remote PG 16 RLS / Stage 7a rollback / Playwright `e2e-smoke` / Gitleaks | GitHub Actions runner | **READY / UNEXECUTED locally** | No local Docker/PG 16 installed; ready for authorized commit & GitHub Actions execution |
