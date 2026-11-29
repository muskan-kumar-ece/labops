# Managed Cloud Development Setup (Dockerless Workflow)

**Status:** Active Development Guide (Phase-1+ Dockerless Architecture)  
**Target Stack:** Neon PostgreSQL 16 · Upstash Redis (`rediss://`) · GitHub Actions CI · Cloudflare R2 (Optional in Dev)  
**Related Specs:** [ENVIRONMENT_CONFIGURATION.md](ENVIRONMENT_CONFIGURATION.md) · [02-init-neon-roles-and-extensions.sql](../../infra/postgres/init/02-init-neon-roles-and-extensions.sql) · [ci.yml](../../.github/workflows/ci.yml)

---

## 1. Architecture Overview & Non-Negotiable Security Rules

Because LabOps enforces **PostgreSQL Row-Level Security (`FORCE ROW LEVEL SECURITY`)**, composite tenant foreign keys, immutable ledger triggers, and strict runtime role separation without local Docker containers:

- **SQLite is permanently prohibited.** Both local tests and cloud development run against PostgreSQL 16 guarantees.
- **No Production Sharing.** Provision isolated `dev` databases/projects on Neon, Upstash, and Cloudflare R2.
- **Least-Privilege DB Role Separation is Mandatory.** Never point `DATABASE_URL` at `neondb_owner`, `neon_superuser`, `postgres`, or `labops_migrator`. Neon's default owner role inherits `neon_superuser` (`BYPASSRLS`) and owns tables — running Django as the owner role silently defeats tenant RLS isolation.
- **Pooled Runtime vs. Direct Migrations.** Runtime Django web/worker processes connect to Neon's PgBouncer **pooled (`-pooler.`)** hostname using `labops_app` (`DATABASE_URL`), whereas schema migrations connect separately using the **direct unpooled** hostname (`DATABASE_URL_UNPOOLED`) with `LABOPS_MIGRATION_JOB=true` and `labops_migrator`.
- **Native Redis TLS Only.** Use `rediss://` TCP endpoints for Upstash Redis — never Upstash REST `https://` URLs.

---

## 2. Step-by-Step Neon PostgreSQL 16 Setup

### 2.1 Create the Neon Project (PostgreSQL 16)
1. Sign in to the Neon Console and create a new project (e.g., `labops-dev`) pinned explicitly to **PostgreSQL 16** (matches CI and `GOV` specs).
2. Choose a cloud region geographically close to your Upstash Redis region to minimize round-trip query latency.
3. Open the Neon SQL Editor connected as the default database owner (`neondb_owner`).

### 2.2 Initialize Roles, Extensions & Security Functions
Execute the repository initialization script [`infra/postgres/init/02-init-neon-roles-and-extensions.sql`](../../infra/postgres/init/02-init-neon-roles-and-extensions.sql) inside your Neon `neondb` database, replacing the placeholder passwords with strong generated secrets:

1. Enables `btree_gist` (overlapping reservation exclusion constraints) and `pgcrypto`.
2. Creates three separated SQL roles, each with `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, and `NOBYPASSRLS`:
   - `labops_migrator` (owns schema tables and runs DDL migrations via direct unpooled connection)
   - `labops_app` (runtime web/Celery application user subject to `FORCE ROW LEVEL SECURITY`)
   - `labops_platform_admin` (control-plane provisioning role isolated via DB router)
3. Runs `GRANT labops_migrator TO CURRENT_USER WITH SET TRUE;` (required on PostgreSQL 16 for non-superuser `neondb_owner` to execute `ALTER DEFAULT PRIVILEGES FOR ROLE labops_migrator` and transfer ownership of `prevent_immutable_mutation()`).
4. Verifies `rolsuper = false`, `rolbypassrls = false`, and zero `neon_superuser` inheritance for all three roles.

### 2.3 Collect Two Separate Connection Strings
From the Neon Console **Connection Details** panel, construct two URLs for your `backend/.env`:

| Purpose | Hostname Form | SQL Role | Environment Variable | Allowed Where |
|---|---|---|---|---|
| **Runtime (Web & Celery)** | `ep-...-pooler.<region>.aws.neon.tech` | `labops_app` | `DATABASE_URL` | `backend/.env`, runtime containers |
| **Migrations Only** | `ep-...<region>.aws.neon.tech` (NO `-pooler.`) | `labops_migrator` | `DATABASE_URL_UNPOOLED` | Migration shell/job ONLY (`LABOPS_MIGRATION_JOB=true`) |

Example formats (replace placeholders with your real Neon endpoint and passwords):

```dotenv
DATABASE_URL=postgresql://labops_app:<APP_PASSWORD>@ep-cool-rain-123456-pooler.us-east-1.aws.neon.tech/neondb?sslmode=require
```

Never place `DATABASE_URL_UNPOOLED` or `DATABASE_MIGRATOR_USER` in web/worker `.env` or production runtime containers — staging/production startup validation (`env_validation.py`) rejects them immediately.

### 2.4 Neon PgBouncer Transaction-Pool Compatibility Checklist
Configured automatically in [`backend/config/settings/_env.py`](../../backend/config/settings/_env.py) and [`backend/config/settings/base.py`](../../backend/config/settings/base.py):

- `CONN_MAX_AGE = 0` (clean connection release per request under transaction pooling)
- `CONN_HEALTH_CHECKS = True` (gracefully recovers from Neon idle/scale-to-zero disconnects)
- `DISABLE_SERVER_SIDE_CURSORS = True` (required in PgBouncer transaction pooling mode)
- `OPTIONS["prepare_threshold"] = None` (disables psycopg3 named server-side prepared statements across pooled backend swaps)
- `OPTIONS["sslmode"] = "require"` (enforced automatically for remote hosts)
- `SET LOCAL app.current_tenant_id = ...` via `tenant_context()` (strictly transaction-scoped; resets automatically on commit/rollback with zero cross-request connection leakage)

---

## 3. Step-by-Step Upstash Redis Setup

### 3.1 Provision Upstash Database & Copy Native TCP URL
1. Create a Redis database in Upstash Console (same region as Neon, TLS enabled).
2. In Upstash **Connect -> Redis CLI / Python (`redis-py`)**, copy the native TLS connection string starting with `rediss://default:<TOKEN>@<HOST>:6379`.
3. **CRITICAL:** Do **NOT** copy the Upstash REST API (`https://...`) URL or `UPSTASH_REDIS_REST_*` token. Django `django-redis` and Celery/Kombu require native Redis TCP (`rediss://`).

### 3.2 Logical DB `0` Rule & Prefix Isolation
Standard self-hosted Redis supports logical databases `/0` (cache) and `/1` (Celery broker). **Upstash supports only logical database `0` (`/0`).** LabOps handles this as follows:

- **Local Development (`DJANGO_DEBUG=True` / non-strict mode):**
  Point both `REDIS_URL` and `CELERY_BROKER_URL` at your dev Upstash `rediss://.../0` URL, using isolated key prefixes configured in `base.py`:
  - `REDIS_CACHE_KEY_PREFIX=labops:v1:cache` (`django-redis` `KEY_PREFIX`)
  - `CELERY_BROKER_KEY_PREFIX=labops:v1:celery:` (`kombu` `global_keyprefix`)
- **Staging / Production (`LABOPS_STRICT_ENV_VALIDATION=True`):**
  Provision **two separate Upstash databases** (different hostnames) for cache vs. Celery broker so cache eviction settings (`allkeys-lru` / `volatile-lru`) can never evict queued Celery tasks. Strict environment validation enforces separate instances in staging/production.

### 3.3 TLS Verification & Command-Minimizing Settings
Configured in [`backend/config/settings/base.py`](../../backend/config/settings/base.py) and [`backend/apps/core/health.py`](../../backend/apps/core/health.py):

- Strict TLS validation (`ssl.CERT_REQUIRED`, `ssl_check_hostname=True`; query strings like `?ssl_cert_reqs=none` or `optional` are rejected at startup).
- `CELERY_RESULT_BACKEND=` defaults to unset/`None` so idle result polling does not consume Upstash daily command quotas.
- `CELERY_WORKER_PREFETCH_MULTIPLIER = 1`
- `CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True`
- `REDIS_SOCKET_CONNECT_TIMEOUT = 5`, `REDIS_SOCKET_TIMEOUT = 5`, `CELERY_REDIS_HEALTH_CHECK_INTERVAL = 30`

---

## 4. Optional Cloudflare R2 Setup (Document Storage Interface)

Object storage is **optional** during Phase-0/1 development (`verify_cloud_connections` marks unconfigured R2 as `[SKIP]` unless `--check-storage` is passed). When enabling R2 for upcoming upload workflows:

1. Create a private Cloudflare R2 bucket (e.g., `labops-dev-media`) with public access disabled.
2. Create an R2 S3 API Token scoped strictly to that bucket (Object Read & Write).
3. Configure [`backend/apps/core/storage.py`](../../backend/apps/core/storage.py) environment variables in `backend/.env`:

```dotenv
S3_BUCKET_NAME=labops-dev-media
S3_REGION=auto
S3_ENDPOINT_URL=https://<ACCOUNT_ID>.r2.cloudflarestorage.com
S3_ACCESS_KEY_ID=<R2_ACCESS_KEY_ID>
S3_SECRET_ACCESS_KEY=<R2_SECRET_ACCESS_KEY>
S3_ADDRESSING_STYLE=virtual
```

---

## 5. Workstation Configuration, Migrations & Verification

### 5.1 Create Local `backend/.env` (Git-Ignored)
1. Copy [`backend/.env.example`](../../backend/.env.example) to `backend/.env`.
2. Fill in `DATABASE_URL` (Neon pooled `labops_app`), `REDIS_URL`, `CELERY_BROKER_URL` (`rediss://...`), `DATABASE_ADMIN_PASSWORD`, and optional `S3_*` settings.
3. Confirm `.gitignore` excludes `backend/.env` (`git status` must never show `backend/.env`).
4. Do **not** store `DATABASE_URL_UNPOOLED` or `DATABASE_MIGRATOR_USER` permanently inside `backend/.env`.

### 5.2 Apply Initial Migrations via Direct Unpooled Connection
Run migrations in a dedicated shell with `LABOPS_MIGRATION_JOB=true` and `DATABASE_URL_UNPOOLED`, then clear those migration variables immediately afterward (PowerShell):

```powershell
cd c:\workflow\procamp\backend
$env:LABOPS_MIGRATION_JOB = "true"
$env:DATABASE_MIGRATOR_USER = "labops_migrator"
$env:DATABASE_URL_UNPOOLED = "postgresql://labops_migrator:<MIGRATOR_PW>@ep-...region.aws.neon.tech/neondb?sslmode=require"

.\.venv\Scripts\python.exe manage.py migrate

Remove-Item Env:LABOPS_MIGRATION_JOB
Remove-Item Env:DATABASE_MIGRATOR_USER
Remove-Item Env:DATABASE_URL_UNPOOLED
```

### 5.3 Run Executable Live Verification
Once migrations are applied and `backend/.env` contains your `labops_app` `DATABASE_URL` and Upstash `rediss://` URLs:

```powershell
cd c:\workflow\procamp\backend

# 1. Verify Neon PG 16, non-owner NOBYPASSRLS role, extensions, FORCE RLS, Upstash TLS + cache, and Celery broker
.\.venv\Scripts\python.exe manage.py verify_cloud_connections

# 2. Optional: Spawn a temporary solo worker briefly to verify end-to-end Celery task execution
.\.venv\Scripts\python.exe manage.py verify_cloud_connections --spawn-worker

# 3. Optional: Verify Cloudflare R2 bucket access via head_bucket
.\.venv\Scripts\python.exe manage.py verify_cloud_connections --check-storage

# 4. Run the gated live cloud pytest integration suite (never runs during default offline pytest)
$env:LABOPS_RUN_CLOUD_TESTS = "true"
.\.venv\Scripts\python.exe -m pytest -m cloud_live -rs
Remove-Item Env:LABOPS_RUN_CLOUD_TESTS
```

You can also start Django (`.\.venv\Scripts\python.exe manage.py runserver`) and call `GET http://127.0.0.1:8000/health/ready/` to verify PostgreSQL (`labops_app` role check) and Redis `rediss://` readiness live.

---

## 6. GitHub Actions CI Parity & Troubleshooting

### 6.1 GitHub Actions CI Integration
[`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) provisions native PostgreSQL 16 and Redis services on Ubuntu runners and runs full `postgres_rls` forward/rollback/re-migration tests, static analysis, and frontend checks automatically on every push and pull request. Offline unit tests remain runnable locally anytime via:

```powershell
.\.venv\Scripts\python.exe -m pytest -m "not postgres_rls and not cloud_live"
```

### 6.2 Common Errors & Resolutions

| Symptom | Root Cause | Resolution |
|---|---|---|
| `Migration jobs must use a direct unpooled endpoint` | `DATABASE_URL_UNPOOLED` omitted or contains `-pooler.` | Use the direct Neon hostname without `-pooler.` during `LABOPS_MIGRATION_JOB=true`. |
| `SECURITY_VIOLATION` or `Runtime DB user 'neondb_owner' is prohibited` | `DATABASE_URL` uses Neon's owner/superuser role | Re-run [`02-init-neon-roles-and-extensions.sql`](../../infra/postgres/init/02-init-neon-roles-and-extensions.sql) and switch `DATABASE_URL` to `labops_app`. |
| `must use native Redis TCP ... not HTTP/REST` | Copied Upstash REST `https://...` URL | Replace with Upstash native TLS URL `rediss://default:<TOKEN>@<HOST>:6379/0`. |
| `Upstash only supports logical database 0` | Used `/1` on `*.upstash.io` | Change path to `/0`; keep `REDIS_CACHE_KEY_PREFIX` and `CELERY_BROKER_KEY_PREFIX` distinct in dev. |
| `Cloudflare R2 requires S3_REGION='auto'` | Set AWS region name with `r2.cloudflarestorage.com` | Set `S3_REGION=auto` and `S3_ADDRESSING_STYLE=virtual`. |
| First Neon request slow / `timeout expired` | Neon dev compute waking from scale-to-zero sleep | Retry once or increase `DATABASE_CONNECT_TIMEOUT=15` in `backend/.env`. |
