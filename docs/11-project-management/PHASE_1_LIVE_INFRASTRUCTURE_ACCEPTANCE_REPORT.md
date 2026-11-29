# LabOps — Phase-1 Live Infrastructure Acceptance Audit Report

**Audit Date:** `2026-11-29`  
**Scope:** Phase-1 Managed Cloud Runtime Infrastructure Audit (Neon PostgreSQL, Upstash Redis, Celery, Environment Hygiene, PG 16 Compatibility)  
**Authoritative References:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) · [GOVERNANCE_DECISION_REGISTER.md](GOVERNANCE_DECISION_REGISTER.md) · [ENVIRONMENT_CONFIGURATION.md](../10-deployment/ENVIRONMENT_CONFIGURATION.md) · [MANAGED_CLOUD_DEVELOPMENT_SETUP.md](../10-deployment/MANAGED_CLOUD_DEVELOPMENT_SETUP.md) · [ci.yml](../../.github/workflows/ci.yml)

---

## Executive Verdict: **`CONDITIONAL PASS`**

Live cloud development infrastructure (**Neon serverless PostgreSQL**, **Upstash TLS Redis**, **Celery broker + worker**, least-privilege runtime role isolation, non-destructive RLS/GUC/trigger enforcement, and secret separation) is verified operational for ongoing **Dockerless development**.  

Formal **Phase-1 final infrastructure sign-off** remains **conditional** until three open PostgreSQL 16 / CI gates are executed on dedicated **PostgreSQL 16**:

1. **PostgreSQL Major Version Gap:** The current live Neon endpoint runs **PostgreSQL 18.7** (`server_version_num = 180007`), whereas GitHub Actions CI ([ci.yml](../../.github/workflows/ci.yml)) pins **`postgres:16-alpine`** and project governance targets **PostgreSQL 16**. **Passing checks on PG 18.7 does not certify PostgreSQL 16 runtime compatibility.**
2. **Full Committed Multi-Tenant & Rollback Suite (`test_postgres_rls.py`):** `pytest -m postgres_rls` was intentionally **not run** against the shared live Neon dev database because it invokes `CREATE DATABASE` (blocked for `labops_app` `NOCREATEDB`) and commits permanent `tenants` and trigger-locked immutable `audit_logs` / `platform_audit_logs` fixtures that cannot be deleted without a database reset.
3. **Remote GitHub Actions CI Run:** Push/PR workflow verification across `postgres:16-alpine`, `redis:7-alpine`, full rollback-to-zero migration test (`Stage 7a`), `e2e-smoke`, and `gitleaks` has not been executed yet (`No push/deploy authorized`).

*(Optional object storage `Cloudflare R2` remains unconfigured `[SKIP]` in dev — non-blocking for Phase-1.)*

---

## 1. PostgreSQL 16 vs. PostgreSQL 18.7 Compatibility Audit

### 1.1 Environment Parity Comparison
| Attribute | Live Neon Dev Database | GitHub Actions CI ([ci.yml](../../.github/workflows/ci.yml)) | Verdict |
|---|---|---|---|
| **PostgreSQL Version** | **`PostgreSQL 18.7`** (`180007`, `aarch64-unknown-linux-gnu`) | **`postgres:16-alpine`** (PostgreSQL 16) | **Drift — PG 16 test pending** |
| **Connection Topology** | Neon PgBouncer (`ep-old-pond-biygnbue-pooler.c-5.ap-southeast-1.aws.neon.tech`) | Direct TCP (`localhost:5432`) | Pooled behavior verified |
| **Runtime Role** | `labops_app` (`NOSUPERUSER NOBYPASSRLS`) | `labops_app` (`NOSUPERUSER NOBYPASSRLS`) | Parity verified |
| **Extensions Active** | `btree_gist`, `pgcrypto`, `plpgsql` | `btree_gist`, `pgcrypto`, `plpgsql` | Parity verified |

### 1.2 Static Audit of Phase-1 SQL, Migrations, Functions, Triggers & Queries
Inspected all **12 Phase-1 migration files** across `accounts`, `audit`, `organizations`, and `permissions`, plus [sql_migrations.py](../../backend/apps/core/sql_migrations.py), [01-init-roles-and-extensions.sql](../../infra/postgres/init/01-init-roles-and-extensions.sql), [02-init-neon-roles-and-extensions.sql](../../infra/postgres/init/02-init-neon-roles-and-extensions.sql), and runtime validation queries:

| Construct / Feature | Where Used | PG Version Floor | PG 16 Audit Finding |
|---|---|---|---|
| Python-generated `UUID7Field` (`generate_uuid7()`) | All 15 models (`0001_initial`) | Any PostgreSQL `UUID` | **PG 16 Safe.** Does not invoke PG 18's built-in SQL `uuidv7()` function. |
| Column-level `ON DELETE SET NULL (<column>)` | [organizations/0002](../../backend/apps/organizations/migrations/0002_hierarchy_constraints_and_rls.py), [organizations/0004](../../backend/apps/organizations/migrations/0004_remediation_campus_dept_fk_and_invite_fn.py), [permissions/0002](../../backend/apps/permissions/migrations/0002_rbac_constraints_and_rls.py), [audit/0002](../../backend/apps/audit/migrations/0002_audit_constraints_rls_and_triggers.py) | **PostgreSQL 15+** | **PG 16 Safe** (`>= PG 15`); fails on PG 14 or older. |
| `GRANT labops_migrator TO CURRENT_USER WITH SET TRUE` | [02-init-neon-roles-and-extensions.sql](../../infra/postgres/init/02-init-neon-roles-and-extensions.sql) | **PostgreSQL 16+** | **PG 16+ Specific.** Matches PG 16 `CREATEROLE` changes cleanly; CI uses superuser script `01-init-roles-and-extensions.sql` cleanly on PG 16. |
| `ENABLE` + `FORCE ROW LEVEL SECURITY` (`PERMISSIVE` + `RESTRICTIVE`) | All 11 tenant tables (`sql_migrations.py`, `organizations/0002`) | PostgreSQL 10+ | **PG 16 Safe.** |
| `NULLIF(current_setting('app.current_tenant_id', true), '')::uuid` | All RLS policies & `tenancy.py` | PostgreSQL 9.6+ | **PG 16 Safe.** |
| `SECURITY DEFINER` + `SET search_path = public, pg_temp` | `auth_get_user_memberships`, `auth_lookup_invitation` | PostgreSQL 9+ | **PG 16 Safe.** Regex `~ '^[0-9a-f]{64}$'` and `char_length()` standard. |
| Append-only & RBAC triggers (`ERRCODE = 'restrict_violation'` / `'check_violation'`) | `prevent_immutable_mutation()`, `prevent_platform_permission_in_tenant_rbac()` | PostgreSQL 9+ | **PG 16 Safe.** |
| `pg_has_role(oid, oid, 'MEMBER')` catalog query | `verify_non_owner_neon_role()` ([env_validation.py](../../backend/apps/core/env_validation.py)) | PostgreSQL 9+ | **PG 16 Safe.** Gracefully returns `False` if `neon_superuser` absent (CI PG 16). |
| Init SQL role flag consistency (`01` vs `02`) | [01-init-roles-and-extensions.sql](../../infra/postgres/init/01-init-roles-and-extensions.sql#L14) | N/A | **Minor discrepancy (non-blocking):** `01` omits explicit `NOBYPASSRLS` token on `labops_migrator` (PostgreSQL default is `NOBYPASSRLS`); `02` explicitly enforces `NOBYPASSRLS` on all 3 roles. |

### 1.3 PostgreSQL 18 -> PostgreSQL 16 Drift Risks
While no PG 18-only SQL exists today, continuing feature development (especially Phase 4+ `EXCLUDE USING gist`) exclusively on PG 18.7 introduces concrete regression risks:
1. Accidental reliance on PG 18-only DDL/SQL (`DEFAULT uuidv7()`, temporal `WITHOUT OVERLAPS` constraints instead of `btree_gist` `EXCLUDE USING gist`, `RETURNING OLD / NEW`, virtual generated columns, `NOT ENFORCED` constraints).
2. Planner differences (e.g., PG 18 B-tree skip scans masking missing composite `(tenant_id, ...)` leading index columns that cause sequential scans on PG 16).
3. Subtle extension catalog or `pg_stat_*` behavioral shifts.

### 1.4 Safe Dedicated PostgreSQL 16 Verification Plan
1. **Primary Gate — GitHub Actions CI (`postgres:16-alpine`):** Execute [.github/workflows/ci.yml](../../.github/workflows/ci.yml) `backend-checks` and `e2e-smoke` on push/PR (runs `01-init-roles-and-extensions.sql`, full forward -> `audit zero` -> `permissions zero` -> `organizations 0001` -> `0` -> full re-apply under `labops_migrator`, `pytest -m postgres_rls` + unit tests, `/health/ready/`, and Playwright smoke tests on genuine PG 16).
2. **Optional Cloud Dev Parity — Dedicated Neon PostgreSQL 16 Project/Branch:** When convenient without affecting active dev work, provision a Neon branch/project pinned explicitly to **Postgres 16**, run [02-init-neon-roles-and-extensions.sql](../../infra/postgres/init/02-init-neon-roles-and-extensions.sql) + direct migrations (`LABOPS_MIGRATION_JOB=true`), and execute `verify_cloud_connections --spawn-worker` + `pytest -m cloud_live` against PG 16.

---

## 2. Live Neon RLS & Tenant Isolation Verification

All live probes ran safely against `ep-old-pond-biygnbue-pooler.c-5.ap-southeast-1.aws.neon.tech/neondb` using `labops_app` and `labops_platform_admin` inside **explicitly rolled-back transactions (`transaction.set_rollback(True)`)**, leaving **`0` residual rows** across all tables.

| Requirement | Live Neon Evidence Observed | Status |
|---|---|---|
| Runtime role cannot bypass RLS | `pg_roles`: `labops_app` has `rolsuper=False, rolcreatedb=False, rolcreaterole=False, rolbypassrls=False`, `has_neon_su=False`, `can_create_public=False`. `assert_non_bypassrls_runtime_role()` and `verify_non_owner_neon_role()` pass. | **PASS** *(Live Neon)* |
| Tenant tables `ENABLE` + `FORCE ROW LEVEL SECURITY` | `pg_class` & `pg_policies`: All **11** tenant-scoped tables (`audit_logs`, `campuses`, `departments`, `institution_relationships`, `invitations`, `membership_permissions`, `membership_roles`, `memberships`, `role_permissions`, `roles`, `tenants`) have `relrowsecurity=True`, `relforcerowsecurity=True`, `27` policies, all owned by `labops_migrator`. | **PASS** *(Live Neon)* |
| Tenant context is transaction-local | Sequential `tenant_context(t1)` -> `tenant_context(t2)` -> exit verified `app.current_tenant_id` reads `t1` -> `t2` -> `""` cleanly through Neon PgBouncer pooler (zero session bleed). | **PASS** *(Live Neon)* |
| Missing tenant context fails closed | Outside `tenant_context`: `Campus.objects.count()` raised `TenantContextMissingError`; raw SQL `SELECT COUNT(*)` across all `11` RLS tables as `labops_app` returned `0`. | **PASS** *(Live Neon)* |
| Tenant A cannot read/modify Tenant B records | Spoofed `INSERT INTO campuses` under `tenant_context(t1)` with `tenant_id=t2` blocked at PostgreSQL layer (`new row violates row-level security policy "tenant_isolation_policy" for table "campuses"`); `labops_app` blocked from `tenants` `INSERT`/`UPDATE`/`DELETE` (`has_table_privilege=False`). *(Committed multi-connection cross-tenant `SELECT`/`UPDATE`/`DELETE` remains in `test_postgres_rls.py` pending PG 16 CI.)* | **PARTIAL PASS** *(Live spoof INSERT verified; committed 2-tenant suite pending CI)* |
| Cross-tenant FK references rejected | All **37** FKs verified active in live `pg_constraint` (composite `(tenant_id, ...)` FKs on `departments`, `memberships`, `invitations`, `membership_roles`, `membership_permissions`, `role_permissions`, `audit_logs`, `user_sessions`, `platform_audit_logs`). *(Runtime committed cross-tenant `IntegrityError` assertions in `test_postgres_rls.py` pending PG 16 CI.)* | **CATALOG PASS / RUNTIME CI PENDING** |
| Platform-only privileges blocked from tenant RBAC | Inside rolled-back savepoint with `plat_perm (is_platform_only=True)`: raw `INSERT INTO role_permissions` rejected by `trg_role_permissions_no_platform` (`Platform-only permissions cannot be assigned in tenant RBAC table role_permissions`). Triggers `trg_role_permissions_no_platform` and `trg_membership_permissions_no_platform` verified owned by `labops_migrator`. | **PASS** *(Live Neon)* |
| Audit records immutable through runtime ops | `labops_app` privilege matrix shows `UPDATE=False, DELETE=False` on `audit_logs` and `SELECT=False` on `platform_audit_logs`; live queries raised `permission denied` (`app_audit_update_blocked`, `app_audit_delete_blocked`, `app_platform_audit_blocked`). Under `platform_admin_db_context()`, rolled-back `UPDATE`/`DELETE` on `platform_audit_logs` and `DELETE` on `tenants` blocked cleanly (`permission denied` / `trg_platform_audit_logs_immutable`); `PlatformAuditLog` write without context raises `PermissionError`. Post-probe counts verified `0` rows in `users`, `permissions`, `tenants`, `audit_logs`. | **PASS** *(Live Neon)* |

---

## 3. Migration Safety Audit

- **All Phase-1 Migrations Applied:** `MigrationExecutor.migration_plan(leaf_nodes)` returns `[]`; `django_migrations` contains **`27`** applied rows (`accounts`, `audit`, `auth`, `contenttypes`, `organizations`, `permissions`, `sessions`).
- **Table & Object Ownership:** `SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname = 'public'` returns **`[('labops_migrator',)]`** across all **21** tables; all `4` triggers and both `SECURITY DEFINER` helpers are owned by `labops_migrator`.
- **Acyclic Graph & Clean State:** `test_django_migration_graph_builds_acyclic_for_phase1_apps` passes; live `manage.py makemigrations --check --dry-run` returns **`No changes detected`**.
- **Runtime Role DDL Isolation:** Executing `CREATE TABLE public._audit_ddl_probe (id int)` as `labops_app` raises `permission denied for schema public`; `has_schema_privilege('labops_app', 'public', 'CREATE') = False`.
- **Rollback Strategy:** Every Phase-1 migration operation is verified reversible (`op.reversible is True` and non-null `reverse_sql` verified in [test_migrations_and_sql.py](../../backend/tests/test_migrations_and_sql.py)), with privilege-revocation safety tested via reverse SQL checks (`H-05`). Live rollback-to-zero was **not run** on the persistent Neon dev database (to preserve clean environment without reset) and executes automatically on ephemeral `postgres:16-alpine` in CI Stage 7a.

---

## 4. Redis, Celery & Strict-Mode Separation Audit

| Check | Observed Live / Code Result | Status |
|---|---|---|
| **TLS Cert & Hostname Validation** | `TLSv1.3` handshake verified (`ssl.CERT_REQUIRED`, `REDIS_SSL_CHECK_HOSTNAME=True`) on `rational-haddock-99095.upstash.io:6379`. Weak `ssl_cert_reqs=none|optional` and REST `https://` URLs blocked by `env_validation.py`. | **PASS** |
| **Cache Key Isolation** | `django-redis` round-trip (`SET`/`GET`/`DELETE`) passed under `KEY_PREFIX='labops:v1:cache'`. | **PASS** |
| **Celery Key Prefix & Retry Config** | Broker connected & `PING` passed on `rediss://.../0` with `global_keyprefix='labops:v1:celery:'`, `CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP=True`, `CELERY_WORKER_PREFETCH_MULTIPLIER=1`, `socket_connect_timeout=5`, `socket_timeout=5`, `health_check_interval=30`. | **PASS** |
| **Worker Task Execution** | Temporary `--pool=solo` worker consumed and executed `core.cloud_health_ping` live (`verify_cloud_connections --spawn-worker` and `test_live_celery_broker_ping_and_optional_worker`). | **PASS** |
| **No Accidental Result Backend** | `CELERY_RESULT_BACKEND` resolves to `None` (`''` in `backend/.env`), minimizing Upstash command consumption (`disabled://` confirmed in worker banner). | **PASS** |
| **Strict-Mode Redis Separation** | Running `validate_environment(strict=True)` against dev settings immediately raises `ImproperlyConfigured: CELERY_BROKER_URL must use a separate Redis DB/instance from REDIS_URL.` | **PASS** |

**Strict-Mode Instance Determination:**  
Separate cache and Celery Redis instances **are mandatory in `strict=True` (staging/production)** when using **Upstash**. In `_validate_redis_settings()` ([env_validation.py](../../backend/apps/core/env_validation.py)), shared endpoint+DB `/0` (`allow_shared_upstash_dev`) is explicitly restricted to `not is_strict and _is_upstash_host(host) and db_num == 0` with distinct prefixes. Because Upstash only supports logical database `0`, staging/production **must provision two separate Upstash databases** (separate hostnames, allowing LRU cache eviction on cache while keeping `noeviction` on Celery broker). On self-hosted/CI Redis 7, logical DB `/0` and `/1` on one instance pass `strict=True` because `db_num` differs.

---

## 5. Environment & Secret Safety Audit

- **Git Exclusion:** `git check-ignore -v backend/.env` -> `.gitignore:5:**/.env	backend/.env`.
- **Tracked Files Clean:** `git ls-files` contains **`0`** `.env`, `.pem`, `.key`, `.crt`, `.sqlite`, or `.db` files; regex scan across all tracked files found **`0`** real credentials or live hostnames (only static doc/test placeholders).
- **Runtime Least-Privilege Configuration:** `backend/.env` contains `DATABASE_URL` with `labops_app` on `-pooler.` host, real randomized `DATABASE_APP_PASSWORD` & `DATABASE_ADMIN_PASSWORD`, zero owner usernames (`neondb_owner` absent: verified `False`), and zero migrator/unpooled variables (`DATABASE_MIGRATOR_USER`, `DATABASE_MIGRATOR_PASSWORD`, `DATABASE_URL_UNPOOLED`, `LABOPS_MIGRATION_JOB` all `False`).
- **Control-Plane Router Isolation:** Creating `PlatformAuditLog` outside `platform_admin_db_context()` raises `PermissionError` immediately; `platform_admin` connection stays isolated in `config/db_routers.py`.
- **Log & Error Redaction:** `sanitize_url()` / `redact_url()` / `sanitize_error()` strip embedded passwords and query tokens (`SensitiveDataRedactionFilter` unit-tested).

---

## 6. Complete Verification Summary

*(Executed cleanly after final edits unless explicitly marked `BLOCKED` / `SKIPPED`.)*

| Suite / Command | Scope | Result | Notes |
|---|---|---|---|
| `ruff format --check .` | Backend (98 files) | **PASS** | Ran cleanly after final edit |
| `ruff check .` | Backend lint + security (`S`) | **PASS** | `All checks passed!` |
| `mypy config apps` | Strict typing (87 files) | **PASS** | `Success: no issues found` |
| `lint-imports` | 5 DAG contracts (74 files) | **PASS** | `Contracts: 5 kept, 0 broken.` |
| `bandit -r config apps -c pyproject.toml` | Backend AST SAST (6,087 lines) | **PASS** | `No issues identified.` |
| `pip-audit -r requirements.txt` | Python dependencies | **PASS** | `No known vulnerabilities found` |
| `manage.py check` & `makemigrations --check` | Django & live Neon schema | **PASS** | `0` issues; `No changes detected` |
| `manage.py spectacular --validate --fail-on-warn` | OpenAPI schema generation | **PASS** | Zero warnings/errors |
| `pytest -m "not postgres_rls and not cloud_live"` | Offline unit & architecture suite | **PASS** | **57 passed**, `8` deselected |
| `manage.py verify_cloud_connections --spawn-worker` | Live Neon + Upstash + Celery worker | **PASS (R2 SKIP)** | **9 passed, 1 skipped (optional R2), 0 failed** |
| `GET /health/ready/` | Live Django API readiness probe | **PASS** | `200 OK` (`status=ready`, Neon + Upstash) |
| `pytest -m cloud_live -rs` | Live cloud integration suite | **PASS (R2 SKIP)** | **5 passed, 1 skipped (optional R2)**, `59` deselected |
| `pytest -m postgres_rls` | Full committed PG 16 RLS + CI rollback suite | **BLOCKED** | Not run on Neon (`labops_app` lacks `CREATEDB`, test commits immutable `audit_logs` rows without cleanup, Neon is PG 18.7); compensated partially by rolled-back live Neon isolation probes; must execute in PG 16 CI |
| Frontend (`format:check`, `lint`, `typecheck`, `test`, `build`) | Next.js + TypeScript + Vitest | **PASS** | ESLint clean, `tsc --noEmit` clean, Vitest **6/6** passed, `next build` passed |
| `e2e-smoke` (Playwright) | Full-stack browser smoke & a11y | **BLOCKED** | Requires live Next.js + API CI job ([ci.yml](../../.github/workflows/ci.yml)) |
| Master PRD Integrity (`docs/labops-master-prd-architecture.md`) | Governance guard | **PASS** | Unchanged (`52,623` bytes, blob `7df575b22fc20a71c8c03849052feeb9c8b526d9`) |
