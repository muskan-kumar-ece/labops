# LabOps — Deployment & Infrastructure Architecture

**Document Status:** Active (Wave 6 — Deployment & SRE Architecture)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 8.2`, `Sec 19`)  
**Architecture & Security Contracts:** [SYSTEM_ARCHITECTURE.md](../01-architecture/SYSTEM_ARCHITECTURE.md) | [MULTI_TENANCY_SPECIFICATION.md](../01-architecture/MULTI_TENANCY_SPECIFICATION.md) | [SECURITY_SPECIFICATION.md](../03-security/SECURITY_SPECIFICATION.md)  
**Companion Ops Specs:** [ENVIRONMENT_CONFIGURATION.md](./ENVIRONMENT_CONFIGURATION.md) | [BACKUP_DISASTER_RECOVERY.md](./BACKUP_DISASTER_RECOVERY.md)

> **Infrastructure Architecture & Vendor Status (`GOV-026` – `GOV-029`):** Managed Cloud **Option A** architecture (`Managed Cloud VMs/Containers + Managed PostgreSQL 16 + Redis + Private S3` in an **India region**) and provider-neutral SMTP/API email + Sentry (`send_default_pii=False`) + `k6` load testing (`GOV-034`) are approved architectural patterns (`2026-11-27`). Concrete cloud/email/APM vendor contracts and India region IDs remain **`PENDING` (`PROPOSED — VALIDATION REQUIRED`)** pending pre-Phase-9 procurement budget and **`GOV-023` Legal DPA review**.

---

## 1. Deployment Philosophy

LabOps deploys as a **containerized modular monolith** optimized for:
1. **Operational Simplicity:** Single Next.js web container service + single Django/Gunicorn API image + Celery worker/beat image using identical backend build artifacts.
2. **India-First Low Latency & Data Residency:** Prefer managed cloud regions inside India (e.g., Mumbai / Hyderabad / Bengaluru zones where supported) for institutional latency and DPDP alignment.
3. **Production Durability Over Free Tiers:** Never host paid customer tenants on ephemeral/sleeping free tiers lacking automated encrypted backups, PITR, or persistence SLAs (`Master PRD Sec 19.3`).
4. **Defense-in-Depth Network Isolation:** Only the HTTPS reverse proxy / load balancer faces the public internet; PostgreSQL, Redis, and Celery workers reside strictly inside private subnets/VPC networks.

---

## 2. Environment Architecture

| Environment | Purpose | Data Policy | Infrastructure Scale |
|---|---|---|---|
| **Local Development** | Developer laptops (Dockerized/local PostgreSQL 16 + Redis + local S3 emulator) | Synthetic fixtures only | Single-node dev containers |
| **Development (Shared Dev)** *(Optional)* | Early integration preview | Synthetic fixtures only | Minimal non-HA shared dev |
| **Staging** | Pre-production release gate, CI E2E & load testing, DR restore drills | Synthetic multi-tenant data (**Production data prohibited** unless formally anonymized per `DATA_PRIVACY.md`) | Production-mirrored topology (RLS, PgBouncer, Redis, S3, Celery) |
| **Production** | Live paying colleges, universities & pilots | Real institutional data (`FORCE RLS`, encrypted at rest & transit) | Managed HA PostgreSQL, private S3 w/ versioning, multi-worker web/Celery |

---

## 3. Application Topology & Component Roles

| Component | Role in LabOps Topology | Scaling & Isolation |
|---|---|---|
| **Reverse Proxy / Ingress (ALB / Nginx / Cloudflare Edge)** | Terminates TLS 1.2/1.3 (`HTTPS`), enforces security headers (HSTS/CSP), rate-limits edge, routes `app.<domain>/api/v1/*` → Django and `/*` → Next.js under **one origin** (eliminating cross-origin cookie issues) | Stateless edge; zero DB access |
| **Frontend (`Next.js` App Server)** | SSR page rendering, forwards incoming `Cookie` header to internal Django `/api/v1/*` on SSR, serves static/PWA bundle | Horizontally scalable stateless containers |
| **Backend (`Django` + `DRF` via `Gunicorn`)** | REST API, JWT/CSRF auth, `TenantContextMiddleware`, `SubscriptionGuard`, RBAC, domain services, `Platform Control Plane` | Stateless; connects via `labops_app` (and `labops_platform_admin` strictly on admin alias) |
| **PgBouncer** *(Recommended `PROPOSED`)* | Transaction-mode connection pooler sitting between Django/Celery and PostgreSQL | Safe because tenant RLS uses transaction-local `SET LOCAL` |
| **Managed PostgreSQL 16+** | Authoritative transactional database (`81` tables, `btree_gist`, `FORCE RLS`, `outbox_events`) | Private subnet; `labops_migrator` owns schema; encrypted snapshots + WAL |
| **Managed Redis** | Celery task broker (`outbox`, `notifications`, `imports_exports`, `scheduled`), tenant-prefixed cache (`labops:v1:t:{tid}:...`), rate-limit counters | Private subnet; TLS (`rediss://`) + auth required |
| **Celery Workers** | Async execution (`outbox` claiming, emails, `.csv`/`.xlsx` imports, PDF/ZIP exports, optional AV scan) | Queue-isolated worker pools running as `labops_app` inside `tenant_context(tid)` |
| **Celery Beat** | **Single** active scheduler instance triggering periodic outbox sweeps (10s) and daily calibration/MoU/milestone/billing jobs | Singleton process (`RedBeat` or DB lock) avoiding duplicate cron triggers |
| **S3-Compatible Object Storage** | Private encrypted storage (`tenants/{tenant_id}/...`) for documents, calibration certs, MoUs, reports | `BlockAllPublicAccess = True`; accessed via short-lived signed URLs |
| **Email Provider (SMTP / API)** *(Unresolved)* | Delivers invites, password resets, MFA notices, and operational/renewal alerts | SPF / DKIM / DMARC configured on LabOps sending domain |
| **Observability (`Sentry` + Structured Logs)** | Error tracking (scrubbed PII/cookies) + centralized JSON log aggregation + uptime probes (`/health/live/`, `/health/ready/`) | Correlated via `X-Request-ID` |

---

## 4. India-Region Hosting Strategy (`UNRESOLVED — REQUIRES APPROVAL`)

Exact vendor selection remains open pending cost, SLA, and backup comparison against official vendor documentation at provisioning time:

| Hosting Pattern *(Proposed Options)* | Strengths | Trade-offs & Operational Notes |
|---|---|---|
| **Option A: Managed Cloud VMs / Containers + Managed DB/Redis/S3 in India Region** *(Recommended for Phase 7)* | Full network VPC isolation, managed PostgreSQL automated PITR backups, India data residency, predictable cost | Moderate DevOps setup (IaC + container orchestration) |
| **Option B: Developer PaaS (App + Managed Postgres/Redis) + S3** | Fastest initial setup for lean team | Verify India region availability, private DB networking, PgBouncer support, and true non-superuser RLS role creation (`labops_app`) before committing |
| **Option C: Managed Kubernetes (EKS/GKE)** | High flexibility at large scale | Overengineered for initial 12-week MVP (`PROPOSED` to defer until scale demands) |

*Provider selection, email vendor, and monitoring vendor must be verified against current provider terms (persistence guarantees, India-region PITR support, SOC/encryption specs) and approved by the project owner.*

---

## 5. Frontend & Backend Deployment Mechanics

- **Containerization:** Multi-stage `Dockerfile` builds (non-root OS user inside containers, slim runtime images, pinned lockfile installs). *(Actual Dockerfiles are deferred to implementation phase per Wave 6 restrictions.)*
- **Same-Site Cookie & Proxy Routing:** Proxy serves both Next.js (`/*`) and Django (`/api/v1/*`, `/health/*`) under `https://app.<domain>` so `HttpOnly; Secure; SameSite=Lax` auth cookies and `csrftoken` work cleanly without third-party cookie rejection or broad CORS exposure.
- **Health Checks & Timeouts:**
  - `/health/live/`: Lightweight HTTP `200` confirming Gunicorn/Next.js event loop liveness.
  - `/health/ready/`: Verifies `SELECT 1` on PostgreSQL (`labops_app`) and Redis `PING` before load balancer routes traffic.
  - Proxy request timeout `30s`; Gunicorn graceful timeout `30s`; body size cap `25 MB` (large uploads bypass app servers directly to S3 via presigned `PUT` URLs).

---

## 6. Database Deployment & RLS Hardening

1. **PostgreSQL Extensions & Roles:** Initial provisioning runs as DB admin solely to create `labops_migrator` (table owner), `labops_app` (`NOSUPERUSER NOBYPASSRLS`), and `labops_platform_admin` (isolated control-plane privileges), and install `btree_gist`.
2. **Migration Execution:** CI/CD pre-deploy job runs `manage.py migrate` using **`labops_migrator`** credentials **before** rolling out new web/worker containers (`expand-and-contract` backward compatibility enforced).
3. **Failover & Maintenance Windows:** Managed primary PostgreSQL with automated failover/standby (recommended for paid production), scheduled maintenance windows outside Indian institutional daytime hours (e.g., 01:00–04:00 IST).

---

## 7. Background Workers & Celery Operations

- **Queue Topology:** Separate worker processes/deployments or dedicated queue flags:
  - Worker Pool 1 (`outbox,notifications`): Low-latency, high concurrency for `outbox_events` and email dispatch.
  - Worker Pool 2 (`imports_exports,scheduled`): Memory-bounded pool for `openpyxl`/CSV parsing, PDF rendering, and daily Beat sweeps.
- **Graceful Shutdown:** `SIGTERM` triggers Celery warm shutdown (`--time-limit`), finishing in-flight tasks cleanly; any interrupted `outbox_events` row recovers automatically after lease timeout (`INTEGRATION_ARCHITECTURE.md §15`).

---

## 8. Private File Storage Operations

- Private S3 bucket in matching India region (`BlockAllPublicAccess = True`, SSE-KMS/SSE-S3 encryption, bucket versioning enabled).
- Strict `tenants/{tenant_id}/{module}/{resource}/{id}_{filename}` prefix isolation.
- URL obscurity is never treated as authorization: downloads require live authentication + RLS + RBAC check generating a 60–300s presigned `GET` URL (`Content-Disposition: attachment`).

---

## 9. CI/CD Architecture (GitHub Actions — `PROPOSED` Pipeline)

1. **Code Checkout** → 2. **Dependency Install (locked)** → 3. **Formatting & Linting (`ruff`, `eslint`, `prettier`)** → 4. **Static Type Check (`mypy`/`tsc`) & `import-linter` DAG check** → 5. **Unit & Real-PostgreSQL RLS/Concurrency Tests** → 6. **Security & OpenAPI Checks (`bandit`, `pip-audit`, `npm audit`, `gitleaks`, `spectacular --validate`)** → 7. **Immutable Container Image Build & Push** → 8. **Automated Staging Deploy (`labops_migrator` migrate + roll containers)** → 9. **Staging Smoke & Playwright E2E Suite** → 10. **Manual Production Approval Gate** → 11. **Production Deploy (pre-deploy DB snapshot → backward-compatible migrate → rolling app/worker deploy)** → 12. **Post-Deploy Live/Ready Smoke Check & Auto-Rollback on Readiness Failure**.

---

## 10. Architecture & Deployment Mermaid Diagrams (7 Diagrams)

### 10.1 Overall System Topology
```mermaid
flowchart TB
    Users["Institutional Users (Desktop & Mobile PWA)"] -->|"HTTPS 443"| Edge["Reverse Proxy / Load Balancer\n(TLS + HSTS + CSP + Rate Limit)"]
    Admins["Platform Super Admins (MFA)"] -->|"HTTPS 443"| Edge
    Edge -->|"/* (SSR & Static)"| Next["Next.js Web Containers"]
    Edge -->|"/api/v1/* & /health/*"| Django["Django / Gunicorn API Containers"]
    Next -->|"Internal Cookie-Forwarded SSR Fetch"| Django
    Django -->|"labops_app (SET LOCAL RLS)"| PGB["PgBouncer Pooler"]
    Django -->|"labops_platform_admin (Control Plane)"| PG[("Managed PostgreSQL 16+\nIndia Region")]
    PGB --> PG
    Django <-->|"Cache + Broker"| Redis[("Managed Redis\nTLS + Auth")]
    Beat["Celery Beat (Singleton)"] --> Redis
    Redis <--> Workers["Celery Workers\n(outbox, notifications, imports_exports)"]
    Workers -->|"labops_app (tenant_context)"| PGB
    Django -.->|"Presigned URLs"| S3[("Private S3 Bucket\nVersioning + SSE")]
    Workers -->|"Export Archives & Imports"| S3
    Workers -->|"SMTP / API"| Mail["Transactional Email Provider"]
    Django -.->|"Sanitized Errors"| Sentry["Sentry & Central Logs"]
```

### 10.2 Request Flow (Same-Origin Proxy)
```mermaid
sequenceDiagram
    actor User
    participant Proxy as Reverse Proxy
    participant Next as Next.js Server
    participant API as Django API (Gunicorn)
    participant PG as PostgreSQL (RLS)

    User->>Proxy: GET /labops/assets (HttpOnly Cookies)
    Proxy->>Next: Forward Page Request
    Next->>API: SSR GET /api/v1/auth/me/ (Forward Cookie)
    API->>PG: Verify Session + SET LOCAL tenant_id
    PG-->>API: User & Tenant Context
    API-->>Next: 200 JSON (Permissions & Tenant)
    Next-->>User: Rendered HTML + Hydrated UI
    User->>Proxy: POST /api/v1/labops/assets/ (Cookies + X-CSRFToken)
    Proxy->>API: Route /api/v1/* directly to Django
    API->>PG: Atomic Write (FORCE RLS) + Outbox Row
    API-->>User: 201 Created JSON
```

### 10.3 Authentication & Tenant Context Flow
```mermaid
flowchart LR
    Cookie["HttpOnly Access JWT\n(Signed tid & mid)"] --> AuthMW["JWT Auth & CSRF Check"]
    AuthMW --> MemCheck["Verify Active Membership\n& Tenant Status"]
    MemCheck --> Tx["BEGIN transaction.atomic()"]
    Tx --> GUC["SELECT set_config('app.current_tenant_id', tid, true)"]
    GUC --> Guard["SubscriptionGuard & RBAC ScopeResolver"]
    Guard --> RLS["PostgreSQL FORCE RLS Policy\n(labops_app non-BYPASSRLS)"]
    RLS --> Commit["COMMIT (Transaction-Local GUC Clears)"]
```

### 10.4 Background Job & Outbox Flow
```mermaid
flowchart LR
    Tx["Domain Transaction"] -->|"Commit State + outbox_events"| PG[("PostgreSQL")]
    Tx -.->|"on_commit() hint"| Redis[("Redis Broker")]
    Beat["Celery Beat (10s sweep + daily crons)"] -->|"Enqueue Sweep"| Redis
    Redis --> OutboxW["Outbox Worker"]
    OutboxW -->|"claim_outbox_batch() SKIP LOCKED"| PG
    OutboxW -->|"with tenant_context(tid):"| Handlers["Notifications / Cache Bust / Impact Flag"]
    Handlers -->|"Deduplicated via outbox_processed_consumers"| PG
    Handlers -->|"Enqueue Email"| MailQ["Notifications Worker"] --> Email["Email Provider"]
```

### 10.5 File Upload & Download Flow
```mermaid
sequenceDiagram
    actor User
    participant API as Django Documents API
    participant PG as PostgreSQL (RLS)
    participant S3 as Private S3 Bucket

    User->>API: POST /api/v1/documents/upload-url/ (filename, mime, size)
    API->>PG: Check RBAC + max_storage_bytes quota + Insert PENDING_UPLOAD
    API-->>User: 201 { file_record_id, presigned PUT upload_url }
    User->>S3: Direct HTTPS PUT Binary (content-length & content-type locked)
    User->>API: POST /api/v1/documents/{id}/confirm/
    API->>S3: Head/Read Magic Bytes
    API->>PG: Update upload_status=AVAILABLE (or queue AV scan)
    User->>API: GET /api/v1/documents/{id}/download-url/
    API->>PG: Verify RLS + Module Permission + status=AVAILABLE
    API-->>User: Short-lived (60-300s) Signed GET URL (attachment)
```

### 10.6 CI/CD Pipeline
```mermaid
flowchart LR
    PR["Git Push / PR"] --> Lint["Format, Lint, Typecheck & DAG Check"]
    Lint --> Unit["Backend & Frontend Unit Tests"]
    Unit --> PGTest["Real PostgreSQL 16 RLS & Concurrency Suite"]
    PGTest --> Sec["Bandit, Audits, Gitleaks & OpenAPI Diff"]
    Sec --> Build["Build Immutable Docker Images"]
    Build --> Stg["Deploy Staging (Migrator + Rollout)"]
    Stg --> E2E["Smoke + Playwright E2E Suite"]
    E2E --> Gate{"Manual Prod Approval"}
    Gate -->|"Approved"| Snap["Pre-Deploy DB Snapshot"] --> Prod["Migrate + Rolling Prod Deploy"] --> Smoke["Live/Ready Probe Check"]
```

### 10.7 Production Deployment Topology (India Region)
```mermaid
flowchart TB
    Internet["Public Internet"] -->|"TLS 1.3 HTTPS"| LB["Managed Load Balancer / WAF"]
    subgraph VPC["Private Cloud VPC (India Region)"]
        subgraph AppSub["Private App Subnet"]
            FE1["Next.js Pod/Task x2+"]
            BE1["Django Gunicorn Pod/Task x2+"]
            WK1["Celery Outbox/Notif Worker x2+"]
            WK2["Celery Import/Export Worker x1+"]
            Beat1["Celery Beat Singleton"]
        end
        subgraph DataSub["Isolated Data Subnet (No Public IP)"]
            PGB["PgBouncer"] --> PGPrimary[("Managed PostgreSQL Primary\n+ Encrypted WAL/PITR")]
            PGPrimary -.->|"Sync/Async Replica"| PGStandby[("Standby / Failover")]
            RedisCluster[("Managed Redis TLS + Auth")]
        end
    end
    LB --> FE1
    LB --> BE1
    FE1 --> BE1
    BE1 --> PGB
    BE1 --> RedisCluster
    WK1 --> PGB
    WK2 --> PGB
    WK1 --> RedisCluster
    WK2 --> RedisCluster
    Beat1 --> RedisCluster
    BE1 -.->|"Private Endpoint / IAM"| S3Prod[("Private S3 Bucket\nSSE-KMS + Versioning")]
```
