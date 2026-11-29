# LabOps — Phase-1 CI Execution Readiness Report

**Report Date:** `2026-11-29`  
**Audit Scope:** PostgreSQL 16 Verification Plan, CI Workflow Audit, RLS Test Suite Safety, Git Repository Readiness  
**Primary References:** [ci.yml](../../.github/workflows/ci.yml) · [test_postgres_rls.py](../../backend/tests/test_postgres_rls.py) · [PHASE_1_LIVE_INFRASTRUCTURE_ACCEPTANCE_REPORT.md](PHASE_1_LIVE_INFRASTRUCTURE_ACCEPTANCE_REPORT.md) · [MANAGED_CLOUD_DEVELOPMENT_SETUP.md](../10-deployment/MANAGED_CLOUD_DEVELOPMENT_SETUP.md)

---

## Final Verdict: **`HOLD`** *(Do Not Push or Trigger CI Until Blockers Below Are Resolved)*

Although all offline checks, frontend checks, static scans, and live **PostgreSQL 18.7** Neon + Upstash Redis/Celery checks pass locally, direct code and `pytest-django` inspection identified **two execution blockers** in `test_postgres_rls.py` / `ci.yml` Stage 8 plus **unconfigured Git repository prerequisites** (`0` commits ahead of `26f4931`, `0` configured remotes). Pushing as-is will fail CI `Stage 8` with cross-database foreign-key `IntegrityError` failures.

### Primary Reasons for `HOLD`
1. **CI Stage 8 `"default"` vs. `"platform_admin"` Split-Database Defect (`CRITICAL`):** Verified with `pytest --collect-only` and `pytest_django.fixtures._get_databases_for_setup()` — `pytest` only binds alias `{"default"}` (`test_labops_ci`), leaving `"platform_admin"` pointed at **`labops_ci`**. Cross-alias writes in `test_postgres_rls.py` (`User` in `test_labops_ci` vs. `Tenant`/`PlatformAuditLog` in `labops_ci`) will fail `fk_campuses_tenant` and `fk_platform_audit_actor_user` during Stage 8.
2. **Unprotected Direct-DB Execution Risk in `test_postgres_rls.py`:** `test_rls_enforces_strict_tenant_isolation_across_phase1_tables` lacks `@pytest.mark.django_db` and runtime DB-target protection; running it standalone (`-k test_rls_enforces`) targets `DATABASES["default"]` directly and commits undeletable `Tenant` and trigger-locked `AuditLog`/`PlatformAuditLog` rows.
3. **Repository Not Yet Push-Ready (Per Restrictions):** No GitHub remote is configured (`git remote -v` empty), `21` modified tracked files and `33` untracked files/directories remain uncommitted on `main`, and no dedicated PostgreSQL 16 verification run has occurred yet.

---

## 1. PostgreSQL 16 Verification Plan (Preserving Existing Dev DB)

### 1.1 Existing Neon Dev Environment Posture (Do Not Modify or Reset)
- **Active Endpoint:** `ep-old-pond-biygnbue-pooler.c-5.ap-southeast-1.aws.neon.tech` (`neondb`), running **`PostgreSQL 18.7`** (`180007`).
- **Rule:** Keep this dev database intact (`27` applied migrations, `0` user/tenant rows, runtime role `labops_app`). Do **not** drop, reset, or run `test_postgres_rls.py` against it.

### 1.2 Path A — Primary Ephemeral CI PostgreSQL 16 Verification ([ci.yml](../../.github/workflows/ci.yml))
GitHub Actions runs clean ephemeral containers (`postgres:16-alpine` + `redis:7-alpine`) per workflow run:
1. Initializes `labops_ci` and `test_labops_ci` via [01-init-roles-and-extensions.sql](../../infra/postgres/init/01-init-roles-and-extensions.sql) (`postgres` superuser).
2. Migrates forward -> rolls back `audit zero` -> `permissions zero` -> `organizations 0001` -> validates H-05 privilege revocation -> `organizations zero` -> `accounts zero` -> re-applies cleanly -> migrates `test_labops_ci` (`labops_migrator`).
3. Executes Django check, OpenAPI schema validation, live `labops_app` role/Redis check, full `pytest` suite (including `postgres_rls`), and Playwright `e2e-smoke`.

### 1.3 Path B — Dedicated Managed Cloud PostgreSQL 16 Target (Optional Neon PG 16 Branch/Project)
If verifying against Neon PG 16 independently of GitHub Actions:
1. Create a **separate** Neon project/compute explicitly selecting **Postgres 16** (distinct from `ep-old-pond-biygnbue...`).
2. Run [02-init-neon-roles-and-extensions.sql](../../infra/postgres/init/02-init-neon-roles-and-extensions.sql) as `neondb_owner` (unpooled) with newly generated PG 16 role passwords.
3. Apply migrations via direct unpooled connection (`LABOPS_MIGRATION_JOB=true`, `DATABASE_URL_UNPOOLED` pointing to the PG 16 host without `-pooler.`), then clear migration env vars.
4. Temporarily point shell env `DATABASE_URL` to the PG 16 **pooled** endpoint (`labops_app`) and execute:
   - `python manage.py verify_cloud_connections --spawn-worker`
   - `$env:LABOPS_RUN_CLOUD_TESTS="true"; python -m pytest -m cloud_live -rs`

---

## 2. CI Workflow Audit ([.github/workflows/ci.yml](../../.github/workflows/ci.yml))

| Workflow Area | Lines | Audit Result | Notes / Action Required |
|---|---|---|---|
| **PostgreSQL 16 Service** | `L17–29, L169–181` | **PASS** | `postgres:16-alpine` (`5432`), `pg_isready` health checks (`5s` interval, `10` retries). |
| **Redis Service** | `L30–38, L182–190` | **PASS** | `redis:7-alpine` (`6379`), `redis-cli ping` health checks; `/0` cache vs `/1` Celery separated. |
| **Lint / Type / DAG / Bandit / Audit** | `L68–86` | **PASS** | Verified locally (`ruff`, `mypy`, `lint-imports`, `bandit`, `pip-audit --local` = exit `0`). Note: `pip-audit --local` runs clean in isolated setup-python env. |
| **Database Initialization** | `L88–93, L223–224` | **PASS** | Creates `labops_ci` & `test_labops_ci`, executes `01-init-roles-and-extensions.sql` on both. |
| **Migration Forward & Rollback** | `L94–112` | **PASS** | Verified migration DAG dependency order (`audit zero -> permissions zero -> organizations 0001 -> H-05 -> organizations zero -> accounts zero -> migrate -> test_labops_ci migrate`). |
| **H-05 Privilege Verification** | `L107` | **PASS** | Verifies `REVOKE SELECT ON tenants FROM labops_platform_admin` on rollback before zeroing `organizations`. |
| **Re-Migration & Startup Checks** | `L110–120` | **PASS** | Sets `LABOPS_VERIFY_DB_ROLE_ON_STARTUP="true"`, runs `assert_non_bypassrls_runtime_role`, verifies `REDIS_URL` & `CELERY_BROKER_URL` ping cleanly without migrator env vars. |
| **Stage 8 Pytest + RLS Suite** | `L122–125` | **HOLD (Defect)** | Runs `pytest --reuse-db` across `65` collected tests (`6` `cloud_live` tests skip cleanly, or add `-m "not cloud_live"`), **but `"platform_admin"` stays pointed at `labops_ci` while `"default"` switches to `test_labops_ci` -> guaranteed `IntegrityError`**. |
| **Frontend Static & Build** | `L146–163` | **PASS** | Verified locally including CI-extra `npx prettier --check "e2e/**/*.ts" next.config.ts`, ESLint, `tsc`, Vitest (`6/6`), `next build`; CI also runs `npm audit --audit-level=high`. |
| **Playwright E2E** | `L164–249` | **PASS (Design)** | Uses `config.settings.test`, migrates `labops_ci` via isolated `LABOPS_MIGRATION_JOB=true`, removes migrator env before `runserver`, checks `/health/live/` + `/health/ready/` + `smoke.spec.ts` (including WCAG 2.2 AA `AxeBuilder`). Runs live only in Linux CI (`chromium`). |
| **Gitleaks Secret Scan** | `L250–262` | **CONDITIONAL** | Full git history scan (`fetch-depth: 0`); `GITHUB_TOKEN` works on personal repos, requires `GITLEAKS_LICENSE` secret if hosted in a GitHub Organization. |
| **CI Env & Secret Separation** | `L40–53, L96–100, L228` | **PASS** | Synthetic CI-only passwords; `DATABASE_MIGRATOR_USER`/`PASSWORD`/`LABOPS_MIGRATION_JOB` strictly scoped to `Stage 7a` and `L228` `migrate` call — absent from runtime tests, readiness checks, and `runserver`. |

---

## 3. PostgreSQL RLS Test Safety Audit ([test_postgres_rls.py](../../backend/tests/test_postgres_rls.py))

1. **Does the suite require `CREATE DATABASE` privileges?**
   - **Yes in code, mitigated only partially in CI `--reuse-db`:** `test_postgres_btree_gist_extension_and_non_bypassrls_role` (`L64`) uses `@pytest.mark.django_db`. Without `--reuse-db`, Django tries `CREATE DATABASE test_...` as `labops_app` (`NOCREATEDB`) and aborts. With `--reuse-db` (`keepdb=True`), Django attempts `CREATE DATABASE` inside `try/except`, swallows `InsufficientPrivilege`, and reuses pre-created `test_labops_ci`, then runs `call_command("migrate")` (`0` DDL when `test_labops_ci` was already migrated in Stage 7a).
2. **Do all tests run against disposable databases?**
   - **No (Two Gaps Found):**
     - First, `@pytest.mark.django_db` defaults to `databases={"default"}`, so `"platform_admin"` never switches to `test_labops_ci` (`TEST=None` on `platform_admin` in `settings.DATABASES`).
     - Second, `test_rls_enforces_strict_tenant_isolation_across_phase1_tables` (`L147`) uses `django_db_blocker.unblock()` **without** `@pytest.mark.django_db`. If executed alone (`pytest -k test_rls_enforces...`) outside a session that runs `@pytest.mark.django_db`, it writes directly to `DATABASES["default"]` (including live dev DB if `.env` is active).
3. **Are committed fixtures isolated?**
   - Within a single run, `run_tag = generate_uuid7().hex[:8]` suffixes emails, permission codes, slugs (`iit-alpha-{run_tag}`), and token hashes, isolating unique keys across `tenant_a`/`tenant_b`. **However**, cleanup is missing and cross-test database isolation (`default` vs `platform_admin`) is currently broken in Stage 8.
4. **Can immutable audit records affect repeated CI runs?**
   - **Against a persistent DB, YES:** `audit_logs` and `platform_audit_logs` enforce `prevent_immutable_mutation()` (`BEFORE UPDATE OR DELETE`). Repeated runs on a non-ephemeral DB accumulate undeletable audit rows, tenants, users, and permissions. Safe only inside **ephemeral per-run CI containers** (or freshly created disposable test DBs).
5. **Is cleanup guaranteed?**
   - **No:** Neither rolled-back outer transactions nor `teardown` deletes exist in `test_postgres_rls.py` (nor can `labops_app` / `labops_platform_admin` delete `tenants`, `audit_logs`, or `platform_audit_logs` without `labops_migrator`/owner intervention).
6. **Can parallel execution cause interference?**
   - Safe across independent GitHub Actions workflow runs (isolated ephemeral PG containers). Unsafe under `pytest-xdist` against a shared DB or if invoked against any non-disposable dev DB.

**Required Pre-CI Safeguards for `test_postgres_rls.py` & Settings (Blocked Under Current Read-Only Audit Scope):**
1. Add `"TEST": {"NAME": f"test_{admin_name}"}` cleanly (or configure `platform_admin` test DB routing without `MIRROR`, which would overwrite `labops_platform_admin` credentials) and decorate `test_postgres_btree_gist_extension_and_non_bypassrls_role` with `@pytest.mark.django_db(databases=("default", "platform_admin"))` (and verify pre-created `test_labops_ci` in CI `Stage 7a` applies to both aliases pointing at `test_labops_ci`).
2. Add an explicit runtime safety guard inside `test_postgres_rls.py` (`conftest` / fixture) that fails fast (`RuntimeError` / `pytest.skip`) unless both `default` and `platform_admin` resolve to `localhost`/`127.0.0.1`/`postgres` AND the target DB name starts with `test_` (preventing accidental execution against Neon/production).

---

## 4. Required GitHub Secrets

| Secret Name | Used Where | Required? | Notes |
|---|---|---|---|
| `GITHUB_TOKEN` | `secret-scan` (`gitleaks/gitleaks-action@v2`) | Built-in | Automatically injected by GitHub Actions; workflow grants `contents: read`, `pull-requests: read`. |
| `GITLEAKS_LICENSE` | `secret-scan` (`gitleaks/gitleaks-action@v2`) | **Only for GitHub Org Repos** | Free/built-in on personal user repositories; required secret if repository lives under a GitHub Organization. |
| Cloud secrets (`DATABASE_URL`, `REDIS_URL`, `S3_*`) | N/A in `ci.yml` | **Not Required** | Current CI uses ephemeral `postgres:16-alpine` & `redis:7-alpine` with CI-only placeholders; never store production secrets in CI. |

---

## 5. Repository Readiness Inspection

- **Current Branch & `HEAD`:** `main` @ `26f493118162afd3f38c4266785dae0795a24c21` (`docs(phase-0): record Phase-0 runtime verification report and blockers`)
- **Working Tree State:** `21` modified tracked files + `33` untracked files/directories (uncommitted Phase-1 implementation, cloud integration, and audit reports)
- **`.gitignore` Verification:** `git check-ignore -v backend/.env` -> `.gitignore:5:**/.env	backend/.env` (`backend/.env` is ignored cleanly)
- **Tracked Secret Check:** `0` `.env`, `.pem`, `.key`, `.crt`, `.sqlite`, or `.db` files tracked in `git ls-files`; `0` real credentials or live cloud hostnames in tracked files
- **Master PRD Integrity:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) intact (`52,623` bytes, git blob `7df575b22fc20a71c8c03849052feeb9c8b526d9`)
- **Workflow Permissions:** Minimal read-only tokens (`contents: read` workflow-level; `contents: read` + `pull-requests: read` on `secret-scan`)
- **GitHub Remote:** **None configured** (`git remote -v` returns empty)

---

## 6. Exact Pre-CI Remediation & Execution Sequence (Once Authorized)

Do **not** run push/CI until the remediation steps below are explicitly authorized and completed:

```powershell
# Phase A (Authorized Code Remediation Before Commit):
# 1. Fix DATABASES["platform_admin"]["TEST"] + @pytest.mark.django_db(databases=("default", "platform_admin"))
#    so both default and platform_admin use test_labops_ci in Stage 8 (without overwriting platform_admin USER).
# 2. Add explicit local-host + `test_` DB-name safety guard in tests/test_postgres_rls.py so Neon/dev DBs are unreachable.
# 3. Optionally pass `-m "not cloud_live"` in ci.yml Stage 8 for cleaner CI output.

# Phase B (Local Pre-Commit Quality Verification from c:\workflow\procamp):
Set-Location c:\workflow\procamp\backend
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy config apps
.\.venv\Scripts\lint-imports.exe
.\.venv\Scripts\python.exe -m bandit -r config apps -c pyproject.toml
.\.venv\Scripts\python.exe -m pip_audit --local --progress-spinner off
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py spectacular --validate --fail-on-warn
.\.venv\Scripts\python.exe -m pytest -m "not postgres_rls and not cloud_live"

Set-Location c:\workflow\procamp\frontend
npm run format:check
npx prettier --check "e2e/**/*.ts" next.config.ts
npm run lint
npm run typecheck
npm test
npm run build

# Phase C (Git Stage, Commit, Remote Setup & Trigger PG 16 CI — Requires Explicit PO Authorization):
# git status --ignored -s   # confirm backend/.env is NOT staged
# git add -A && git commit -m "chore(phase-1): ..."
# git remote add origin <GITHUB_REPO_URL>
# git push -u origin main   # triggers GitHub Actions PG 16 + Redis + E2E + Gitleaks
```

---

## 7. Summary of Remaining Blockers (`HOLD`)

1. **`test_postgres_rls.py` + `ci.yml` Stage 8 alias split** (`"default"` in `test_labops_ci` vs. `"platform_admin"` in `labops_ci`).
2. **Missing target-DB safety guard** in `test_postgres_rls.py` preventing standalone `-k` invocation against non-`test_` / remote Neon DBs.
3. **Uncommitted Phase-1 tree & missing GitHub remote** (`21` modified + `33` untracked entries, `0` configured remotes).
4. **Pending PostgreSQL 16 execution** (either via `postgres:16-alpine` GitHub Actions CI or a dedicated PG 16 Neon target).
