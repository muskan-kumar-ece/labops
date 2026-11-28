# LabOps — Phase 0 Runtime Verification Report

**Document Status:** Active (`PHASE-0` Verification Hold — Runtime Prerequisites Missing Locally)  
**Baseline Commit:** `c7b4b38f3a6069213f227f6a68d3ae1909f149d8` (`main`)  
**Verification Date:** `2026-11-28`  
**Primary References:** [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md) | [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) | [GOVERNANCE_DECISION_REGISTER.md](./GOVERNANCE_DECISION_REGISTER.md) | [DOCUMENTATION_FINAL_AUDIT.md](./DOCUMENTATION_FINAL_AUDIT.md)

> **Evidence Integrity Rule Applied:** No `PHASE-0` exit criterion or runtime gate is marked `PASSED` without live execution evidence on the required services. Every unexecutable database, Redis, PgBouncer, live Playwright API, or GitHub Actions gate is recorded below as **`BLOCKED`**, **`FAILED`**, or **`NOT VERIFIED`**.

---

## 1. Environment Verification

Fresh workstation inspection conducted on `2026-11-28 22:02 +05:30` without installing system software, modifying Windows configuration, or restarting the host:

| Component | Status | Observed Host Details |
|---|---|---|
| **WSL2** | **Available (No Distro)** | `C:\WINDOWS\system32\wsl.exe` (`Default Version: 2`), `WSLService` `Running`, **zero installed Linux distributions** (`Windows Subsystem for Linux has no installed distributions`). |
| **Ubuntu Distribution** | **Missing (`NOT INSTALLED`)** | `wsl --list --verbose` reports no distributions installed. |
| **Docker Desktop / CLI** | **Missing (`NOT_FOUND`)** | `docker` command absent; `C:\Program Files\Docker\Docker\Docker Desktop.exe` and `docker.exe` absent (`%LOCALAPPDATA%\Docker` remnant directory exists without runtime). |
| **Docker Compose** | **Unavailable** | Missing alongside Docker Desktop / CLI. |
| **PostgreSQL 16** | **Missing (`NOT_FOUND`)** | `psql`, `postgres`, `pg_isready`, `C:\Program Files\PostgreSQL`, and Windows PostgreSQL services absent; TCP port `5432` not listening. |
| **Redis** | **Missing (`NOT_FOUND`)** | `redis-server`, `redis-cli`, `C:\Program Files\Redis`, `C:\Program Files\Memurai`, and Redis services absent; TCP port `6379` not listening. |
| **PgBouncer** | **Missing (`NOT_FOUND`)** | `pgbouncer` command absent; TCP port `6432` not listening. |
| **Git** | **Available** | `C:\Program Files\Git\cmd\git.exe` (`git version 2.52.0.windows.1`), `user.name = Muskan Kumar`, `user.email = muskankumar7842@gmail.com`, branch `main`, commit `c7b4b38`, `0` remotes. |
| **Python & Virtualenv** | **Available** | Python `3.11.9` + `backend/.venv/`. |
| **Node.js & npm** | **Available** | `node.exe`, `npm.ps1` + `frontend/node_modules/` + Playwright Chromium `159.0.8154.6` (`chromium-1255` & `chromium_headless_shell-1255`). |
| **Canonical Master PRD** | **Preserved** | [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) unchanged at `52,623` bytes. |

### Exact Installation Instructions for Missing Runtimes

Run the following steps in an elevated PowerShell prompt to provision the required local container stack without weakening PostgreSQL parity:

```powershell
# 1. Install WSL2 Ubuntu distribution and finish initial Linux user setup
wsl --install -d Ubuntu
# Reboot Windows if requested, set Ubuntu UNIX credentials, then confirm:
wsl --list --verbose

# 2. Install Docker Desktop (includes Docker Engine + Docker Compose v2)
winget install -e --id Docker.DockerDesktop
# Open Docker Desktop -> Settings -> General -> enable "Use the WSL 2 based engine"

# 3. Verify Docker & boot the Phase-0 local parity stack from repo root
docker version
docker compose version
docker compose -f infra/docker/docker-compose.yml up -d
```

*(Alternative non-Docker path: install native PostgreSQL 16 with `btree_gist` and `pgcrypto` plus a Redis-compatible server on `localhost:6379`, create `labops_dev` and `test_labops_dev`, and execute [01-init-roles-and-extensions.sql](../../infra/postgres/init/01-init-roles-and-extensions.sql) as the superuser against both databases.)*

---

## 2. Docker Compose Startup Evidence

- **Execution Status:** **`BLOCKED` / `NOT EXECUTED`**
- **Blocker:** `docker` CLI and Docker Desktop runtime are absent on the workstation (`docker compose -f infra/docker/docker-compose.yml up -d` cannot run).
- **Verified Configuration Parity (Static Inspection Only):**
  - [docker-compose.yml](../../infra/docker/docker-compose.yml) defines `postgres:16-alpine` (mounting [01-init-roles-and-extensions.sql](../../infra/postgres/init/01-init-roles-and-extensions.sql) read-only into `/docker-entrypoint-initdb.d`, healthcheck `pg_isready`), `redis:7-alpine` (`--appendonly yes --maxmemory-policy noeviction`, healthcheck `redis-cli ping`), and `minio/minio:latest`.
  - Root [`.env.example`](../../.env.example), [`backend/.env.example`](../../backend/.env.example), and `01-init-roles-and-extensions.sql` share aligned local development password placeholders (`local_dev_app_change_me`, `local_dev_admin_change_me`, `local_dev_migrator_change_me`).

---

## 3. PostgreSQL Role and Extension Verification

- **Execution Status:** **`NOT VERIFIED` (`BLOCKED` on missing PostgreSQL 16 runtime)**
- **Unverified Runtime Invariants (Awaiting Live PG 16):**
  - `labops_app` `rolsuper = false`, `rolcreatedb = false`, `rolcreaterole = false`, `rolbypassrls = false`, and lack of `CREATE` privilege on `public`.
  - `labops_migrator` schema creation privileges (`USAGE, CREATE ON SCHEMA public`, `ALTER DEFAULT PRIVILEGES` granting DML to `labops_app`, function owner of `prevent_immutable_mutation()`).
  - `labops_platform_admin` isolation (`NOBYPASSRLS`, separate [PlatformControlPlaneRouter](../../backend/config/db_routers.py) route alias).
  - Live `btree_gist` and `pgcrypto` extension presence inside `pg_extension`.
- **Static Artifacts Verified:** Role assertions in [`env_validation.py`](../../backend/apps/core/env_validation.py) (`assert_non_bypassrls_runtime_role`) passed unit mock tests, and [01-init-roles-and-extensions.sql](../../infra/postgres/init/01-init-roles-and-extensions.sql) enforces `rolsuper`/`rolbypassrls` assertions on container init — **not counted as live DB verification**.

---

## 4. Migration Results

- `python manage.py check` (`DJANGO_SETTINGS_MODULE=config.settings.test`): **`PASSED` (`EXIT=0`)** — zero system issues.
- `python manage.py check --database default`: **`PASSED` (`EXIT=0`)** — Django database config check only (no TCP socket test).
- `python manage.py makemigrations --check --dry-run`: **`WARNING` / Live History Unverified** — emitted `RuntimeWarning: Got an error checking a consistent migration history performed for database connection 'default': connection timeout expired` (`host: 'localhost', port: '5432'`), then `No changes detected`.
- Live `python manage.py migrate --noinput` under `labops_migrator`: **`NOT VERIFIED` (`BLOCKED`)** — PostgreSQL 16 unavailable locally.

---

## 5. RLS Test Results

- `pytest -m postgres_rls` ([test_postgres_rls.py](../../backend/tests/test_postgres_rls.py)): **`FAILED` / `ERROR` (`EXIT=1`, `1 error in 11.01s` prior to final assertion expansion)**
  - Observed failure: `django.db.utils.OperationalError: connection timeout expired` attempting connections to `localhost:5432` (`::1` and `127.0.0.1`).
  - Live RLS, role-catalog privilege assertions (`labops_app`, `labops_migrator`, `labops_platform_admin`), extension assertions, and transaction-local `SET LOCAL app.current_tenant_id` GUC verification remain **`BLOCKED` / `NOT VERIFIED`**.
- Separate Non-DB Backend Unit & Static Verification (`pytest -m "not postgres_rls"`): **`17 passed, 1 deselected in 2.00s`** (`89%` coverage across `508` statements) alongside `ruff`, `mypy` (`55` files), `lint-imports` (`5 kept, 0 broken`), `bandit`, `pip-audit --local`, and OpenAPI `spectacular --validate` (`EXIT=0`). **These do not satisfy real PostgreSQL RLS verification.**

---

## 6. Redis Verification

- **Live Redis Connectivity (`localhost:6379` Cache DB `/0` & Celery Broker DB `/1`):** **`BLOCKED` / `NOT VERIFIED`** — `redis-server` / `redis-cli` and Docker Redis container are not present on host.
- **Fail-Closed Readiness Behavior:** Unit tests verified `ReadinessProbeView` returns HTTP `503` `SERVICE_UNAVAILABLE` with `"unhealthy_dependencies": ["postgresql", "redis"]` when mocked failures occur, and HTTP `200` `"ready"` when mocked healthy. Live Redis ping remains unverified.

---

## 7. PgBouncer Verification or Explicit Limitation

- **Execution Status:** **`NOT VERIFIED` (Explicit Architectural & Host Limitation)**
- **Explicit Limitation:**
  1. [docker-compose.yml](../../infra/docker/docker-compose.yml) does **not** run a PgBouncer service container (Phase 0 supplies the reference pool config only).
  2. `pgbouncer` is not installed on the Windows host (`NOT_FOUND`, port `6432` closed).
- **Static Configuration Verified:** [pgbouncer.ini.example](../../infra/pgbouncer/pgbouncer.ini.example) defines `pool_mode = transaction`, `auth_type = scram-sha-256`, matching `DATABASE_CONN_MAX_AGE = 0` in [`base.py`](../../backend/config/settings/base.py) and `SELECT set_config('app.current_tenant_id', %s, true)` inside `transaction.atomic()` in [`tenancy.py`](../../backend/apps/core/tenancy.py). Live multi-tenant transaction-pooling verification awaits Phase 1+ PgBouncer runtime testing.

---

## 8. Playwright Desktop Results (`desktop-chromium`, `1280×800`)

Executed with `npx playwright test` (`npm run test:e2e`, Chrome for Testing `159.0.8154.6`) against `next dev` running on `http://127.0.0.1:3000`. Documented Django dev startup (`python manage.py runserver 127.0.0.1:8000 --noreload`) crashed at `self.check_migrations()` with `OperationalError: connection timeout expired` against `localhost:5432`.

| Desktop Test Case ([smoke.spec.ts](../../frontend/e2e/smoke.spec.ts)) | Result | Observed Evidence |
|---|---|---|
| Institutional entry shell renders + WCAG 2.2 AA (`@axe-core/playwright`) | **PASSED** (`8.3s`) | `<h1>Every Lab. Every Project. Every Partnership.</h1>`, `API Health` & `OpenAPI v1` links visible; `0` accessibility violations. |
| Unknown frontend route 404 rendering | **PASSED** (`7.4s`) | `/nonexistent-phase0-page` returned HTTP `404` and rendered `Page not found` + `Return Home`. |
| Backend API connectivity via Next.js proxy (`/health/live/`, `/api/v1/schema/`) | **FAILED** (`216ms`) | `GET /health/live/` expected HTTP `200`, received **`500`** because Django `:8000` failed startup without PG 16. |
| Backend JSON error envelopes via Next.js proxy (`/health/ready/`, `/api/v1/nonexistent-phase0-route/`) | **FAILED** (`270ms`) | `GET /health/ready/` expected `[200, 503]`, received **`500`** because Django `:8000` failed startup without PG 16. |

---

## 9. Playwright Mobile Results (`mobile-chromium`, `390×844`)

Executed in the same Playwright run against `http://127.0.0.1:3000`:

| Mobile Test Case ([smoke.spec.ts](../../frontend/e2e/smoke.spec.ts)) | Result | Observed Evidence |
|---|---|---|
| Institutional entry shell renders + WCAG 2.2 AA (`@axe-core/playwright`) | **PASSED** (`8.3s`) | Responsive layout rendered `/` cleanly with `0` accessibility violations. |
| Unknown frontend route 404 rendering | **PASSED** (`7.3s`) | `/nonexistent-phase0-page` returned HTTP `404` and rendered `Page not found`. |
| Backend API connectivity via Next.js proxy (`/health/live/`, `/api/v1/schema/`) | **FAILED** (`63ms`) | `GET /health/live/` expected `200`, received **`500`** (`:8000` down without PG 16). |
| Backend JSON error envelopes via Next.js proxy (`/health/ready/`, `/api/v1/nonexistent-phase0-route/`) | **FAILED** (`75ms`) | `GET /health/ready/` expected `[200, 503]`, received **`500`** (`:8000` down without PG 16). |

*(Note: Frontend Vitest unit tests (`2` files, `6 passed`), ESLint, `next typegen && tsc --noEmit`, `next build`, and `npm audit --audit-level=high` (`0` vulnerabilities) passed independently and are reported separately from the failed Playwright API-proxy integration checks.)*

---

## 10. GitHub Actions Execution Status & Configuration Review

- **Execution Status:** **`NOT EXECUTED`** (local repository only; `0` remotes configured per explicit hold). Static YAML parsing passed (`CI_JOBS= ['backend-checks', 'frontend-checks', 'e2e-smoke', 'secret-scan']`).
- **Repository & GitHub Setup Requirements:**
  1. Private GitHub repository holding branch `main` (commit `c7b4b38`+) with Actions enabled (`ubuntu-latest` runners).
  2. Configure branch protection on `main` requiring all 4 workflow jobs (`backend-checks`, `frontend-checks`, `e2e-smoke`, `secret-scan`) prior to merge.
- **Required Secrets / Variables:**
  - `GITHUB_TOKEN`: Automatically provisioned by GitHub Actions (used by `gitleaks/gitleaks-action@v2` with `fetch-depth: 0`).
  - `GITLEAKS_LICENSE`: **Required repository secret if hosted under a GitHub Organization** for `gitleaks/gitleaks-action@v2` (free without license only on personal accounts).
  - *No cloud/deploy secrets required in Phase 0* (all service credentials inside [ci.yml](../../.github/workflows/ci.yml) use ephemeral local runner passwords `ci_superuser_password`, `local_dev_app_change_me`, `local_dev_migrator_change_me`, `local_dev_admin_change_me`).
- **Execution Triggers:** Runs automatically on `push` to `main` and `pull_request` targeting `main` (once explicitly authorized to configure a remote and push).
- **Expected Jobs & Acceptance Criteria:**
  1. `backend-checks`: PostgreSQL 16 + Redis 7 services; runs `ruff format`/`check`, `mypy config apps`, `lint-imports`, `bandit`, `pip-audit --local`, `psql` init on `labops_ci` & `test_labops_ci`, `makemigrations --check --dry-run` + `migrate` scoped under `labops_migrator`, `spectacular --validate --fail-on-warn`, and `pytest --reuse-db` strictly under `labops_app` (`NOCREATEDB`, `NOBYPASSRLS`).
  2. `frontend-checks`: Runs `npm ci`, Prettier (`app/`, `components/`, `lib/`, `tests/`, `e2e/`, `next.config.ts`), `eslint .`, `npm run typecheck` (`next typegen && tsc --noEmit`), `npm test` (`vitest run`), `npm audit --audit-level=high`, and `npm run build`.
  3. `e2e-smoke`: Starts PG 16 + Redis 7, initializes roles/migrations, launches Django `runserver 127.0.0.1:8000` (`LABOPS_VERIFY_DB_ROLE_ON_STARTUP=true`) + Next.js `npm run start`, and executes full-stack `npm run test:e2e` across desktop + mobile Chromium.
  4. `secret-scan`: Runs `gitleaks/gitleaks-action@v2` over full Git history (`fetch-depth: 0`).

---

## 11. Remaining Defects and Blockers

1. **Missing Local Runtime Stack (Hard Infrastructure Blocker):** WSL2 Ubuntu distro, Docker Desktop, Docker Compose, PostgreSQL 16, Redis, and PgBouncer are unavailable locally; blocks Docker Compose boot, live PostgreSQL role/extension/RLS checks, live migrations, `manage.py runserver`, live Redis ping, and full-stack Playwright tests.
2. **Playwright Full-Stack API Integration Failures (`4/8` tests failed):** Next.js proxy `/health/live/`, `/health/ready/`, `/api/v1/schema/`, and `/api/v1/nonexistent-phase0-route/` returned `500` because `manage.py runserver` could not start without PG 16.
3. **Unexecuted GitHub Actions Pipeline:** Remote workflow execution awaits authorized GitHub repository creation and push.
4. **No Live PgBouncer Container in `docker-compose.yml`:** Phase 0 leaves PgBouncer as a reference `.ini.example` file rather than a Compose service; live transaction-pool testing (`PRC-03-03`) must run before RLS multi-tenant soak verification in Phase 1/9.
5. **Preserved Governance Gates (`PHASE-1`–`PHASE-10` Isolation):** `8` `PENDING` items (`GOV-003`, `GOV-013`, `GOV-026`–`031`) and `15` `PENDING SPECIALIST REVIEW` items (`GOV-006`–`008`, `GOV-012`, `GOV-015`–`025`) remain intentionally unresolved without fabricated values (`GOV-015`–`019` needed before Phase 2/3 lock; `GOV-006`–`008`, `012`, `020`–`025` needed before Phase 10).

---

## 12. Updated Acceptance Checklist Summary

- **[IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md#L75-L83) (`Phase 0`):**
  - Static / Unit / Build / OpenAPI / CVE Audits: **`PASSED`**
  - Local Docker / PG 16 / Redis Boot: **`BLOCKED`** *(Blocks Phase 1)*
  - PostgreSQL 16 Role / Extension / `pytest -m postgres_rls`: **`FAILED` / `BLOCKED`** *(Blocks Phase 1)*
  - Full-Stack Playwright E2E (`desktop` + `mobile`): **`FAILED` (`4/8` failed)** *(Blocks Phase 1)*
  - GitHub Actions CI Run: **`NOT RUN`** *(Blocks Phase 1)*
- **[PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md#L13-L35) (`43` items):**
  - **`0 PASSED` | `0 FAILED` | `2 IN PROGRESS` (`PRC-02-01`, `PRC-02-03`) | `33 NOT STARTED` | `8 BLOCKED`**

---

## 13. Final `PHASE-1` Readiness Recommendation

**Recommendation: HOLD — `PHASE-0` NOT APPROVED FOR SIGN-OFF (`NOT READY FOR PHASE-1`).**

Static code quality, modular monolith boundaries, OpenAPI contracts, dependency audits, Git root baseline (`c7b4b38`), and frontend UI shell checks are complete—but **all mandatory runtime Phase-0 exit criteria (Docker Compose boot, real PostgreSQL 16 role/extension/`NOBYPASSRLS` checks, Django migrations under `labops_migrator`, `8/8` full-stack Playwright tests against live `runserver` + PG 16 + Redis, and remote GitHub Actions CI) remain unverified/blocked until the missing runtime is provisioned.**

**Stop here and await Product Owner authorization (plus runtime installation / authorized GitHub CI execution) before running remaining Phase-0 runtime verification or starting `PHASE-1`.**
