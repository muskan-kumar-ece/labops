# LabOps — Environment Configuration Specification

**Document Status:** Active (Wave 6 — Deployment & Operations)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 19`)  
**Companion Ops Specs:** [DEPLOYMENT_ARCHITECTURE.md](./DEPLOYMENT_ARCHITECTURE.md) | [BACKUP_DISASTER_RECOVERY.md](./BACKUP_DISASTER_RECOVERY.md) | [SECURITY_SPECIFICATION.md](../03-security/SECURITY_SPECIFICATION.md)

> **Security Warning:** This specification defines environment variable schemas only. **Never** commit real `.env` files, API keys, database passwords, or signing secrets into repository source control or documentation.

---

## 1. Environment Configuration Registry

### 1.1 Frontend Variables (`Next.js`)

| Variable Name | Purpose | Req / Opt | Env Scope | Secret? | Placeholder Example | Validation & Rotation |
|---|---|---|---|---|---|---|
| `NEXT_PUBLIC_APP_URL` | Canonical public browser URL (for QR share links & metadata) | Required | All | No | `https://app.labops.example.in` | Valid HTTPS URL in staging/prod; N/A rotation |
| `NEXT_PUBLIC_API_BASE_PATH` | Same-origin browser API prefix | Required | All | No | `/api/v1` | Must match reverse-proxy API path; N/A |
| `INTERNAL_API_BASE_URL` | Server-only internal Django URL used by Next.js SSR (`server-fetch.ts`) | Required | All | No | `http://backend:8000/api/v1` | Never prefixed with `NEXT_PUBLIC_`; valid HTTP(S) URL |
| `NEXT_PUBLIC_SENTRY_DSN` | Client browser error telemetry DSN | Optional | Stg/Prod | No | `https://pub@o0.ingest.sentry.io/0` | Valid Sentry DSN; non-secret public ingest key |
| `SENTRY_AUTH_TOKEN` | Source map upload during CI build | Optional | CI Build | **Yes** | `<ci-secret-sentry-token>` | Stored in CI secret store; rotate annually |

### 1.2 Backend Core, Auth & Security Variables (`Django` & `Celery`)

| Variable Name | Purpose | Req / Opt | Env Scope | Secret? | Placeholder Example | Validation & Rotation |
|---|---|---|---|---|---|---|
| `DJANGO_SETTINGS_MODULE` | Selects `config.settings.{local,staging,production}` | Required | All | No | `config.settings.production` | Must match environment |
| `DJANGO_SECRET_KEY` | Cryptographic signing key (CSRF, sessions, internal HMAC) | Required | All | **Yes** | `<64-char-random-secret>` | Min 50 random chars; fail startup if weak; rotate on compromise / 180d |
| `DJANGO_DEBUG` | Django debug mode | Required | All | No | `False` | Startup guard **must fail** if `True` in staging/prod |
| `ALLOWED_HOSTS` | Comma-separated host header allowlist | Required | All | No | `app.labops.example.in,backend` | Wildcard `*` forbidden in staging/prod |
| `CSRF_TRUSTED_ORIGINS` | Allowed HTTPS origins for cookie-authenticated unsafe methods | Required | All | No | `https://app.labops.example.in` | Must match explicit origin scheme + host |
| `CORS_ALLOWED_ORIGINS` | Explicit CORS origins (empty if strictly same-origin proxy) | Optional | All | No | `""` | Never `CORS_ALLOW_ALL_ORIGINS=True` |
| `COOKIE_SECURE` | Sets `Secure` attribute on `labops_access`, `labops_refresh`, `csrftoken` | Required | All | No | `True` | Must be `True` in staging/prod; `False` only in local HTTP dev |
| `COOKIE_SAMESITE` | Cookie `SameSite` policy | Required | All | No | `Lax` | `Lax` or `Strict` |
| `JWT_SIGNING_ALGORITHM` | Signing algorithm for Access JWT (`EdDSA`/`RS256`/`HS256`) | Required | All | No | `HS256` *(or `EdDSA`)* | Allowlisted algorithms only |
| `JWT_SIGNING_KEY` | Private signing key / secret (separate from `DJANGO_SECRET_KEY`) | Required | All | **Yes** | `<high-entropy-key>` | Separate from Django secret; rotate every 90–180d with overlap window |
| `AUTH_ACCESS_TOKEN_TTL_MINUTES` | Access JWT lifetime (**Proposed default `15`, subject to security review**) | Required | All | No | `15` | Integer `5..60` |
| `AUTH_REFRESH_TOKEN_TTL_DAYS` | Rotating refresh lifetime (**Proposed default `7`, subject to security review**) | Required | All | No | `7` | Integer `1..30` |
| `MFA_ENCRYPTION_KEY` | Symmetric Fernet/KMS envelope key encrypting `users.mfa_secret_encrypted` | Required | All | **Yes** | `<base64-32-byte-key>` | Must be valid 32-byte key; rotate via key-versioned re-encryption script |
| `DEFAULT_GRACE_PERIOD_DAYS` | Default subscription restricted-access grace period in days (**`GOV-005` `APPROVED` `15` days**; post-grace policy & prod infra deployment parameters remain `PENDING`) | Required | All | No | `15` | Non-negative integer |

### 1.3 Database & Pooling Variables

| Variable Name | Purpose | Req / Opt | Env Scope | Secret? | Placeholder Example | Validation & Rotation |
|---|---|---|---|---|---|---|
| `DATABASE_HOST` / `PORT` / `NAME` | PostgreSQL / PgBouncer target coordinates | Required | All | No | `pgbouncer.internal` / `6432` / `labops_prod` | SSL required in staging/prod |
| `DATABASE_APP_USER` | Non-owner, non-`BYPASSRLS` runtime role (`labops_app`) | Required | All | No | `labops_app` | Startup guard verifies `rolbypassrls = false` and `rolsuper = false` |
| `DATABASE_APP_PASSWORD` | Password for `labops_app` | Required | All | **Yes** | `<managed-db-secret>` | Stored in secret manager; rotate every 90d |
| `DATABASE_ADMIN_USER` / `PASSWORD` | Isolated `labops_platform_admin` control-plane credentials | Required | All | **Yes** | `labops_platform_admin` / `<secret>` | Distinct from `labops_app`; rotate every 90d |
| `DATABASE_MIGRATOR_USER` / `PASSWORD` | Schema owner role (`labops_migrator`) used **solely** in CI/migration jobs | CI/Migrate | Stg/Prod | **Yes** | `labops_migrator` / `<secret>` | **Absent** from runtime web/worker container environments |
| `DATABASE_SSL_MODE` | PostgreSQL TLS enforcement | Required | All | No | `verify-full` (prod) / `prefer` (local) | `require` or `verify-full` mandatory in stg/prod |
| `DATABASE_CONN_MAX_AGE` | Connection reuse duration (`0` when behind PgBouncer transaction pool) | Required | All | No | `0` | Integer `>= 0` |

### 1.4 Redis, Celery, Storage & External Services

| Variable Name | Purpose | Req / Opt | Env Scope | Secret? | Placeholder Example | Validation & Rotation |
|---|---|---|---|---|---|---|
| `REDIS_URL` | Redis connection URL (cache & rate limits) | Required | All | **Yes** (password) | `rediss://:pass@redis.internal:6379/0` | Must use `rediss://` + password in stg/prod |
| `CELERY_BROKER_URL` | Celery Redis broker URL (logical DB `1` or dedicated Redis) | Required | All | **Yes** | `rediss://:pass@redis.internal:6379/1` | Separate logical DB from cache so eviction policies never drop queued tasks |
| `S3_BUCKET_NAME`, `S3_REGION`, `S3_ENDPOINT_URL` | Private S3-compatible object storage bucket coordinates | Required | All | No | `labops-prod-media-in`, `ap-south-1` | Bucket verified non-public |
| `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` | Storage credentials (or IAM Task Role ARN in cloud) | Conditional | All | **Yes** | `<iam-role-or-secret>` | Prefer short-lived IAM role credentials over static keys; rotate 90d if static |
| `EMAIL_HOST`, `PORT`, `USER`, `PASSWORD`, `FROM_EMAIL` | Transactional SMTP/API credentials (`EMAIL_PROVIDER` unresolved) | Required | All | **Yes** (password/API key) | `noreply@labops.example.in` | TLS `587`/`465`; rotate API keys every 90–180d |
| `SENTRY_DSN` | Backend & Celery Sentry ingest URL | Optional | Stg/Prod | **Yes** (DSN) | `https://...@sentry.io/...` | `send_default_pii=False` |
| `CLAMAV_HOST` / `MALWARE_SCAN_ENABLED` | Optional ClamAV sidecar/service configuration | Optional | Stg/Prod | No | `False` (staging baseline) / `True` | Explicitly tracks `SKIPPED` vs `CLEAN` in `file_records` |

---

## 2. Secret Management & Rotation Rules

1. **Managed Secret Store:** Staging and production pull secrets at runtime/deploy time via the hosting platform's encrypted secret manager or KMS—never baked into container layers or committed to Git.
2. **Environment Separation:** Production secrets, S3 buckets, email credentials, and DB passwords are never shared with staging or developer laptops.
3. **CI/CD Secret Handling:** GitHub Actions stores deploy/migrator secrets in scoped Environment Secrets (`staging`, `production` with required manual reviewer approval on `production`).
4. **Emergency Rotation:** Upon suspected compromise, immediately revoke active `user_sessions`, rotate `JWT_SIGNING_KEY` / `DJANGO_SECRET_KEY` / compromised external API key, audit `platform_audit_logs` & `audit_logs`, and document post-incident.

---

## 3. Local Development Environment Expectations

*(No `Dockerfile`, `docker-compose.yml`, or `.env` files are created in Wave 6.)*

Developers run locally using standard open tools aligned with the architecture:
- **Python 3.12+** virtual environment (`uv` or `poetry` / `pip`) running Django dev server & Celery worker/beat.
- **Node.js 20 LTS+** running `next dev` (`localhost:3000`) proxying `/api/v1/*` to Django (`localhost:8000`).
- **PostgreSQL 16** (local service or container) initialized with `btree_gist` and both `labops_migrator` and non-superuser `labops_app` roles so local tests mirror production RLS behavior accurately.
- **Redis 7+** for Celery broker and cache.
- **Local S3-Compatible Emulator (e.g., MinIO)** or approved local private storage backend so two-step presigned URL workflows match production semantics closely.

---

## 4. Security Configuration Hardening

Production startup configuration enforces:
- `SECURE_SSL_REDIRECT = True`, `SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')`
- `SECURE_HSTS_SECONDS = 31536000`, `SECURE_HSTS_INCLUDE_SUBDOMAINS = True`
- `SESSION_COOKIE_HTTPONLY = True`, `SESSION_COOKIE_SECURE = True`, `CSRF_COOKIE_SECURE = True`
- Strict CSP (`default-src 'self'`, `frame-ancestors 'none'`, `object-src 'none'`), `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`
- Request upload limit `25 MB` at proxy & `DATA_UPLOAD_MAX_MEMORY_SIZE` (`10 MB`) in Django
- Redis `noeviction` maxmemory policy on `CELERY_BROKER_URL` Redis instance/DB so task messages are never silently evicted!

---

## 5. Configuration Validation & Drift Detection

1. **Startup Fail-Fast Validator:** Django `AppConfig.ready()` / startup check script validates:
   - All required variables present and correctly typed.
   - `DJANGO_DEBUG is False` when environment is `staging` or `production`.
   - `COOKIE_SECURE is True` when environment is `staging` or `production`.
   - Runtime DB connection user (`labops_app`) **is not a superuser and does not have `BYPASSRLS`** (fatal startup abort if misconfigured!).
   - `CELERY_BROKER_URL` != `REDIS_URL` cache DB when sharing a Redis host.
2. **Secret Leakage Prevention:** Pre-commit and CI `gitleaks` scanning plus Django `SensitiveExceptionReporterFilter` scrubbing environment keys from any crash report.
