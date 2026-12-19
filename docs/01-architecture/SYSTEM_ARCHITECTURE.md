# LabOps — System Architecture

**Document Status:** Active (Wave 2 — Architecture)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)  
**Architecture Decisions:** [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md)  
**Documentation Registry:** [DOCUMENTATION_INDEX.md](../00-project-foundation/DOCUMENTATION_INDEX.md)  
**Sibling Specifications:** [MODULE_DEPENDENCIES.md](./MODULE_DEPENDENCIES.md) | [MULTI_TENANCY_SPECIFICATION.md](./MULTI_TENANCY_SPECIFICATION.md) | [INTEGRATION_ARCHITECTURE.md](./INTEGRATION_ARCHITECTURE.md)

---

## 1. System Overview

LabOps is a **single, unified, multi-tenant B2B SaaS platform** built for Indian colleges, polytechnics, and universities. It unifies three core operational domains under one shared identity workspace, one shared PostgreSQL database, one authorization engine, one billing model, and one integrated reporting layer:

1. **LabOps:** Laboratories, equipment/assets, QR identification, maintenance tickets, calibration records, consumable inventory, suppliers/purchases, and resource bookings.
2. **ResearchOps:** Faculty profiles, unified research/student/innovation projects, team and guide allocations, milestones, funding ledgers, publications, patents, and prototypes.
3. **IndustryOps:** Partner companies, contacts, interactions, MoUs and expiry tracking, internships, industrial visits, industry-sponsored projects, expert sessions, and collaboration outcomes.

Every paying institution receives **all three modules** under a single mandatory annual subscription ([Master PRD Sec 7.1](../labops-master-prd-architecture.md#L414-L420)).

---

## 2. Architecture Principles

| Principle | Architectural Requirement | Rationale |
|---|---|---|
| **Modular Monolith First** | Deploy one Django/DRF backend and one Next.js frontend with clean internal domain boundaries; reject premature microservices | Minimizes operational overhead for a lean team targeting a 12-week simultaneous 3-module MVP |
| **Defense-in-Depth Multi-Tenancy** | Shared PostgreSQL DB with server-derived `tenant_id`, Django scoped querysets, composite tenant FKs, and `FORCE ROW LEVEL SECURITY` under a non-`BYPASSRLS` DB role | Prevents cross-tenant leaks even if an application query misses a filter |
| **Unified Core, Isolated Modules** | Auth, RBAC, tenancy, billing, files, notifications, audit, and outbox live in Shared Core; `labops`, `researchops`, and `industryops` never mutate each other's tables directly | Preserves clean ownership while keeping cross-module workflows fast and transactional |
| **Reliable Event Integration** | Cross-module side effects and notifications publish through a PostgreSQL `outbox_events` table consumed idempotently by Celery workers | Prevents split-brain event loss between PostgreSQL commits and Redis/Celery |
| **Zero-Trust Auth & Transport** | Invite-only onboarding; `HttpOnly; Secure; SameSite=Lax` JWT cookies; rotating/revocable refresh tokens; CSRF; server-side tenant switching; mandatory admin MFA | Protects tokens from XSS and prevents tenant spoofing via request headers |
| **DB-Enforced Integrity** | Use PostgreSQL constraints (`EXCLUDE USING gist` for booking overlaps, immutable stock/audit ledgers, composite FKs) over application-only checks | Eliminates race conditions and guarantees institutional auditability |
| **Configurable Commercial Rules** | Store plan limits, pricing, GST settings, and grace period days as database/config attributes rather than hardcoded constants | Separates technical enforcement from unresolved pricing and accounting reviews |
| **Responsive Web & PWA First** | Desktop-first admin dashboards + mobile-friendly QR scan, maintenance, and booking workflows packaged with PWA support | Maximizes adoption across labs and faculty without native app store delays |

---

## 3. High-Level Architecture

### 3.1 System Context Diagram

```mermaid
flowchart LR
    InstUsers["Institutional Users\n(Principals, HODs, Lab Staff,\nFaculty, Officers, Auditors)"] -->|"HTTPS (Desktop & Mobile PWA)"| Platform["LabOps SaaS Platform\n(Next.js + Django Modular Monolith)"]
    PlatAdmin["Platform Super Admins\n(MFA Required)"] -->|"HTTPS + Audited Control Plane"| Platform

    Platform -->|"Transactional Emails\n(Invites, Alerts, Renewals)"| SMTP["Email Provider\n(SMTP / API)"]
    Platform -->|"Private Media & Exports\n(Signed URLs)"| S3["S3-Compatible\nObject Storage"]
    Platform -->|"Errors & Traces\n(Sanitized, No PII/Tokens)"| Sentry["Sentry Observability"]

    Bank["Institutional Bank Transfers\n(Manual Settlement + Invoices)"] -.->|"Offline Payment Verified\nby Platform Admin"| PlatAdmin
```

### 3.2 Container / Component Architecture Diagram

```mermaid
flowchart TB
    subgraph Client["Client & Edge Layer"]
        Browser["Browser / Mobile PWA\n(Cookie Jar: access_jwt, refresh_jwt, csrftoken)"]
        Proxy["Reverse Proxy / Ingress\n(TLS Termination, Same-Site Routing, Rate Limiting)"]
    end

    subgraph Frontend["Next.js App Router (TypeScript + Tailwind + shadcn/ui + Recharts)"]
        SSR["Server Components & BFF Helpers\n(Forwards Cookie Header on SSR; Zero Token Exposure)"]
        UI["Client Feature Modules\n(auth, organization, labops, researchops,\nindustryops, analytics, billing)"]
    end

    subgraph Backend["Django + DRF Modular Monolith (/api/v1/)"]
        MW["Middleware Pipeline\n(Auth Cookie -> CSRF -> Tenant Context -> Subscription Gate)"]
        Core["Shared Core Apps\n(accounts, organizations, permissions,\nsubscriptions, billing, documents, audit, outbox)"]
        Lab["apps.labops\n(laboratories, assets, maintenance,\ncalibration, inventory, suppliers, bookings)"]
        Res["apps.researchops\n(profiles, projects, funding,\npublications, patents, innovation)"]
        Ind["apps.industryops\n(companies, contacts, mous, internships,\nsponsored_projects, visits, outcomes)"]
        Cross["Cross-Cutting Apps\n(analytics, reports, integrations, notifications)"]
        AdminCP["Platform Control Plane\n(MFA + Isolated Admin Endpoints)"]
    end

    subgraph Async["Asynchronous Execution"]
        Redis[("Redis\n(Celery Broker + Tenant-Scoped Cache\n+ Rate Limit Counters)")]
        Worker["Celery Workers\n(Outbox Dispatcher, Notifications,\nBulk Imports, Report Exports)"]
        Beat["Celery Beat Scheduler\n(Calibration Due, MoU Expiry,\nMilestone SLA, Billing Grace/Expiry)"]
    end

    subgraph Data["Persistence Layer (India Region Managed Cloud)"]
        PG[("PostgreSQL\n(Shared DB + Composite FKs +\nFORCE RLS + btree_gist + outbox_events)")]
        Obj[("S3-Compatible Storage\n(tenants/{tenant_id}/...)")]
    end

    Browser --> Proxy
    Proxy -->|"Page Routes"| SSR
    Proxy -->|"/api/v1/*"| MW
    SSR -->|"Internal /api/v1/* + Cookies"| MW
    UI -->|"Same-Site Fetch + X-CSRFToken"| Proxy

    MW --> Core
    Core --> Lab
    Core --> Res
    Core --> Ind
    Lab <--> Cross
    Res <--> Cross
    Ind <--> Cross
    AdminCP -->|"platform_admin DB alias + MFA"| PG

    Core --> PG
    Cross --> Redis
    Redis --> Worker
    Beat --> Redis
    Worker -->|"tenant_context(tenant_id)"| PG
    Core --> Obj
    Worker --> Obj
```

### 3.3 Request Lifecycle Diagram

```mermaid
sequenceDiagram
    actor U as Authenticated User
    participant N as Next.js / Reverse Proxy
    participant M as Django Middleware
    participant P as DRF Permissions & Entitlements
    participant S as Domain Service
    participant DB as PostgreSQL (labops_app)

    U->>N: HTTPS Request (HttpOnly JWT Cookie + X-CSRFToken)
    N->>M: Forward /api/v1/... with Cookie + Headers
    M->>M: 1. Validate Access JWT signature & expiry
    M->>M: 2. Validate CSRF token (unsafe HTTP methods)
    M->>M: 3. Extract server-signed tenant_id & membership_id
    M->>DB: BEGIN TRANSACTION + verify active membership & tenant status
    M->>DB: SELECT set_config('app.current_tenant_id', tenant_id, true)
    M->>P: 4. Check Subscription State (ACTIVE/PILOT vs GRACE_PERIOD/EXPIRED_RESTRICTED read-only)
    M->>P: 5. Check RBAC Permission (<module>.<resource>.<action>) & Scope
    P->>S: 6. Execute Domain Service Logic (auto-inject tenant_id)
    S->>DB: Query/Write Tenant Tables (RLS Enforced) + Insert outbox_events
    DB-->>S: COMMIT (transaction-local tenant_id auto-clears)
    S-->>N: Serialized Response (200 / 201 / 4xx)
    N-->>U: JSON / Rendered UI
```

---

## 4. Frontend Architecture

| Concern | Architectural Choice | Details & Consequences |
|---|---|---|
| **Framework & UI** | Next.js App Router, React, TypeScript, Tailwind CSS, `shadcn/ui`, `Recharts` | Server Components for initial page shells and SEO/landing routes; Client Components for data tables, forms, QR scanning, and interactive charts |
| **Canonical Routes** | `(auth)/` (`login`, `accept-invite`, `forgot-password`, `mfa`) and `(platform)/` (`dashboard`, `organization/*`, `labops/*`, `researchops/*`, `industryops/*`, `reports/*`, `billing/*`, `settings/*`) | Aligned with `ADR-002`: `/labops/assets/`, `/researchops/projects/`, `/industryops/companies/`, etc. |
| **Auth & SSR Integration** | Cookie forwarding via same-site reverse proxy (or thin Next.js BFF Route Handlers) | Server Components read incoming request cookies and call Django `/api/v1/` server-side; browser JS never accesses raw JWTs (`localStorage` prohibited) |
| **API Client & Types** | OpenAPI 3 schema exported from `drf-spectacular` generating TypeScript DTOs and typed API client hooks | Eliminates request/response drift between Django serializers and TypeScript forms |
| **Navigation & RBAC Gating** | `/api/v1/auth/me/` returns active tenant, user permissions, campus/department scopes, and subscription banner state | UI hides unauthorized links cleanly while server enforces authoritative permission checks |
| **Mobile & PWA** | Responsive layouts + Web App Manifest + Service Worker shell + camera QR scanning | Supports technicians and faculty scanning physical asset QR labels on phones; offline write queuing deferred post-MVP |

---

## 5. Backend Architecture

### 5.1 Modular Monolith Layout

```text
backend/
  config/
    settings/          # base, dev, staging, prod
    urls.py            # /api/v1/ + health/readiness endpoints
    celery.py          # Celery app & Beat schedule registry
    db_routers.py      # Explicit routing for platform_admin control-plane alias
  apps/
    core/              # TenantContextMiddleware, RLS helpers, BaseTenantModel, pagination, exceptions
    accounts/          # User identity, JWT cookies, refresh family rotation, MFA, invitations, sessions
    organizations/     # Tenant, Campus, Department, Membership, InstitutionRelationship
    permissions/       # Role, Permission, RolePermission, MembershipRole, MembershipPermission
    subscriptions/     # SubscriptionPlan, Subscription, SubscriptionEntitlement, quota/grace guards
    billing/           # BillingInvoice, PaymentTransaction, GST calculation, manual verification
    documents/         # FileRecord metadata, S3 presigner, MIME/size validation, quota tracking
    audit/             # AuditLog (tenant-scoped) & PlatformAuditLog (global control-plane)
    outbox/            # OutboxEvent, OutboxProcessedConsumer, dispatcher & Beat sweep
    notifications/     # Notification, NotificationPreference, email & in-app delivery
    labops/            # laboratories, assets, maintenance, calibration, inventory, suppliers, bookings, imports
    researchops/       # faculty_profiles, student_profiles, projects, funding, publications, patents, innovation
    industryops/       # companies, contacts, mous, internships, sponsored_projects, visits, expert_sessions, outcomes
    analytics/         # Unified & module KPI query services + tenant cache layer
    reports/           # Async CSV/PDF generation + data_exports orchestration
    integrations/      # Cross-module orchestration contracts & future external adapters
    platform_admin/    # Isolated Super Admin control-plane APIs (MFA + platform_audit_logs)
```

### 5.2 Layered Code Discipline

1. **API Layer (`views.py` / `serializers.py`):** Request parsing, OpenAPI annotations, DRF permission/entitlement checks, response serialization. Zero business rules or raw cross-module queries in views.
2. **Service Layer (`services.py`):** Explicit transactional business logic (`@transaction.atomic`), hierarchy validation, quota enforcement, cross-module service calls, and `OutboxService.publish(...)` calls.
3. **Domain / Model Layer (`models.py` / `managers.py`):** `TenantScopedModel` base class, database constraints, state enums, and custom querysets scoped by `tenant_id` plus campus/department scopes.

---

## 6. Database Architecture

- **Engine:** Managed PostgreSQL 16+ (India region preferred), with `uuid` (v4/v7) public identifiers, `TIMESTAMPTZ` everywhere, `BIGINT` paise for all monetary values, `NUMERIC/DECIMAL` for consumable stock quantities, and `btree_gist` extension enabled for booking exclusion constraints.
- **Privilege Separation (`ADR-005`):**
  - `labops_migrator`: Owns tables and executes migrations exclusively.
  - `labops_app`: Default web/worker runtime role; lacks `SUPERUSER` and `BYPASSRLS`; bound by `FORCE ROW LEVEL SECURITY` on all tenant-owned tables.
  - `labops_platform_admin`: Narrowly isolated DB alias used solely by audited, MFA-protected Platform Control Plane services for Tier 1/2 governance operations.
- **Connection Pooling Safety:** Because tenant context uses `SELECT set_config('app.current_tenant_id', '<uuid>', true)` (`is_local = true`), PgBouncer in **transaction pooling mode** can be safely used without cross-request tenant bleed.
- **Integrity Rules:** Composite unique constraints `(tenant_id, id)` and composite foreign keys ensure an asset, lab, booking, or cross-module link can never cross tenant or campus/department boundaries.

---

## 7. Authentication Architecture

### 7.1 Token Lifecycle & Transport (`ADR-004`)

| Mechanism | Choice | Rationale & Review Status |
|---|---|---|
| **Onboarding** | Invite-only via hashed expiring invitation tokens (`/accept-invite`) | Prevents unauthorized institution/user creation; fulfills registration flow safely |
| **Access Token** | Short-lived JWT (default **15 minutes**, subject to security review) in `HttpOnly; Secure; SameSite=Lax` cookie | Limits exposure window; inaccessible to browser JavaScript; works seamlessly with SSR |
| **Refresh Token** | Rotating DB-tracked JWT/opaque token (default **7 days**, subject to security review) in `HttpOnly; Secure; SameSite=Lax` cookie | Enables immediate revocation, device/session listing, and automatic token-family kill on reuse detection |
| **CSRF Protection** | Django `CsrfViewMiddleware` validating `X-CSRFToken` against `csrftoken` cookie on all unsafe requests + `Origin` verification | Required whenever authentication uses `HttpOnly` cookies |
| **MFA (MVP Policy)** | TOTP MFA mandatory for `Platform Super Admin`, `Institution Owner`, and `Institution Administrator`; optional for other roles (expandable to all staff post-MVP) | Protects highest-privilege institutional and platform accounts from credential compromise |

### 7.2 Authentication & Tenant-Switching Flow

```mermaid
sequenceDiagram
    actor User
    participant Web as Next.js App
    participant Auth as Django Auth Service
    participant DB as PostgreSQL

    User->>Web: Submit email + password (POST /api/v1/auth/login/)
    Web->>Auth: Proxy credentials
    Auth->>DB: Verify password hash + check MFA requirement
    alt MFA Required & Enabled
        Auth-->>Web: 200 { mfa_required: true, challenge_token }
        User->>Web: Submit TOTP code (POST /api/v1/auth/mfa/verify/)
        Web->>Auth: Verify TOTP against secret
    end
    Auth->>DB: Query active memberships for user
    alt Exactly 1 active membership
        Auth->>DB: Create user_session + refresh token family bound to tenant_id
        Auth-->>Web: Set HttpOnly access + refresh cookies (tenant_id signed inside)
    else Multiple active memberships
        Auth->>DB: Create temporary pre-tenant session or bind last_active_tenant_id
        Auth-->>Web: Prompt selection -> GET /api/v1/auth/memberships/
        User->>Web: Select institution (POST /api/v1/auth/switch-tenant/)
        Web->>Auth: Verify ACTIVE membership + non-suspended tenant
        Auth->>DB: Rotate refresh session with new active tenant_id
        Auth-->>Web: Issue fresh HttpOnly cookies signed with new tenant_id
    end
```

---

## 8. Authorization Architecture

- **RBAC + Overrides Model:**
  - `permissions` (global catalog): Canonical `<module>.<resource>.<action>` strings (`labops.assets.view`, `labops.assets.create`, `researchops.projects.approve`, `industryops.mous.manage`, `organization.users.invite`, `billing.subscription.manage`, etc.).
  - `roles` (tenant-scoped): Seeded from the 15 predefined roles on tenant creation, plus custom institution-created roles.
  - `membership_roles` & `membership_permissions`: Support multi-role assignments plus explicit `GRANT` or `DENY` overrides per membership.
- **Hierarchical Data Scoping:** Beyond action permissions, `ScopeResolver` restricts queries based on membership assignment scope:
  - `TENANT_WIDE` (Institution Owner/Admin, University Admin, Research Director, Industry Officer, Auditor)
  - `CAMPUS` (Campus Admin: restricted to assigned `campus_ids`)
  - `DEPARTMENT` (HOD, Faculty, Lab In-charge, Technician, Research Coordinator: restricted to assigned `department_ids` or specific `laboratory_ids`/owned projects).
- **QR Asset Security:** QR labels encode `https://<app-domain>/q/<qr_identifier>` (opaque unguessable token). Accessing `/q/{qr_identifier}` requires active session + verified membership (`tenant_id`) + `labops.assets.view`; unauthenticated scans redirect through `/login?next=/q/...`, and mismatched tenants receive a uniform `404 Not Found`.

---

## 9. Multi-Tenancy Architecture Overview

- **Tenancy Boundary:** One independently governed college = 1 Tenant. One centrally governed multi-campus university = 1 Tenant with multiple `campuses`. Independently governed affiliated colleges = separate Tenants (`institution_relationships` stores metadata only in MVP; zero cross-tenant data queries).
- **Hierarchy (`ADR-006`):** `Tenant → Campus → Department → Laboratory → Asset`, backed by auto-created `"Main Campus"` for single-campus institutions and PostgreSQL composite FKs across `campuses → departments → laboratories → assets` and `departments → research_projects`.
- **Isolation Layers:** Signed server JWT `tenant_id` → Django middleware setting `request.tenant_id` & `SET LOCAL app.current_tenant_id` → `TenantScopedManager` ORM filters → PostgreSQL `FORCE ROW LEVEL SECURITY` → tenant-prefixed S3 keys and Redis cache keys.
- *(Full implementation rules are specified in [MULTI_TENANCY_SPECIFICATION.md](./MULTI_TENANCY_SPECIFICATION.md).)*

---

## 10. File and Object Storage Architecture

- **Storage Provider:** Private S3-compatible object storage bucket (zero public ACLs / zero public bucket policies).
- **Object Key Structure:** `tenants/{tenant_id}/{module}/{resource_type}/{resource_id}/{file_uuid}_{sanitized_filename}`
- **Upload Lifecycle:**
  1. Client requests upload intent (`POST /api/v1/documents/upload-url/`, or module-specific routes such as `/api/v1/industryops/sponsored-projects/{id}/sow/upload-url/` for PDF-only SOWs) with `filename`/`original_filename`, `mime_type`, `size_bytes`, and target metadata.
  2. Backend checks RBAC permission, validates allowed MIME/extension whitelist and max file size, verifies tenant `max_storage_bytes` subscription quota (`SUM(file_records.size_bytes)`), creates `file_records` row (`status = PENDING_UPLOAD`), and returns a short-lived pre-signed S3 `PUT` URL (e.g., 5 minutes).
  3. Client uploads directly to S3; client confirms completion (`POST /api/v1/documents/{id}/confirm/`, or `/api/v1/industryops/sponsored-projects/{id}/sow/confirm/` exclusively for SOW PDFs, where generic `/documents/upload-url/` and `/documents/{id}/confirm/` fail closed for `sow`/`sponsored_project`) -> backend verifies S3 object existence/size/magic bytes/complete PDF structure (`status = AVAILABLE`; optional async AV scan state).
- **Download Lifecycle:** Authenticated user requests download (`GET /api/v1/documents/{id}/download-url/`) -> backend enforces RLS, RBAC, and module ownership -> returns short-lived pre-signed `GET` URL (e.g., 60–300 seconds) with `Content-Disposition: attachment` for untrusted user uploads.

---

## 11. Background Jobs and Task Processing

- **Broker & Workers:** Redis + Celery (`celery_worker` pools + single `celery_beat` scheduler).
- **Dedicated Queues:**
  - `outbox`: High-priority transactional outbox polling/dispatching (`every 5–15s` safety sweep + `on_commit` trigger).
  - `notifications`: In-app record fan-out and SMTP/email delivery.
  - `imports_exports`: Async `.csv`/`.xlsx` equipment bulk imports, CSV/PDF reports, and DPDP/termination `data_exports`.
  - `scheduled`: Daily Celery Beat sweeps (calibration due/overdue, MoU expiry windows, research milestone deadlines, low-stock checks, subscription grace/expiry transitions).

### Background Processing Flow

```mermaid
flowchart LR
    API["Django Request Transaction"] -->|"1. Atomic Commit:\nBusiness Row + outbox_events"| PG[("PostgreSQL")]
    API -.->|"2. transaction.on_commit()\nhint task"| Redis[("Redis Broker")]
    Beat["Celery Beat\n(Periodic Sweep & Daily Checks)"] -->|"Enqueue Sweep"| Redis
    Redis --> Worker["Celery Outbox Worker"]
    Worker -->|"3. SELECT ... FOR UPDATE SKIP LOCKED"| PG
    Worker -->|"4. Set tenant_context(tenant_id)\n& Check outbox_processed_consumers"| PG
    Worker -->|"5. Dispatch Handler"| Consumers["Notifications / Cache Invalidation /\nAudit Projection / Exports"]
    Consumers -->|"Success"| PGMark["Mark PROCESSED"]
    Consumers -->|"Failure (<=5 retries)"| PGRetry["Exponential Backoff\nnext_retry_at"]
    Consumers -->|"Exhausted"| PGDLQ["Mark DEAD_LETTER + Alert Sentry"]
```

---

## 12. Notification Architecture

- **Channels (MVP):** In-app notification center (`notifications` table, read/unread state, deep links) + Email notifications (`EmailMultiAlternatives` via configured provider). WhatsApp/SMS deferred post-MVP.
- **Event Sources:** Triggered either immediately via `outbox_events` (user alerts such as `labops.maintenance.reported` / `labops.booking.approved`, alongside telemetry-only outbox events such as `industryops.sponsored_project.*` & `industryops.outcome.recorded` per `M6-PO-10-F3-B` without P0 user notifications) or daily by Celery Beat (`calibration` due in 30/7/0 days, `mou_agreements` expiring in 60/30/7 days, `internship_opportunities` deadline in 3 days, overdue `project_milestones`, `consumables` below threshold, subscription renewal reminders).
- **Preferences & Deduplication:** Checked against `notification_preferences` (allowing users to toggle email per category while keeping critical security/billing notices active) and deduplicated per `(tenant_id, recipient_membership_id, event_key, window)` so scheduled sweeps do not spam users daily for the same threshold crossing.

---

## 13. Analytics and Reporting Architecture

- **Data Scope:** Unified institutional dashboard plus module-specific views (`LabOps`, `ResearchOps`, `IndustryOps`) and cross-module metrics (industry-sponsored research projects, research projects utilizing laboratories, equipment utilization by research).
- **Query Strategy (MVP):** Live indexed PostgreSQL aggregations inside tenant RLS context, scoped by the caller's campus/department permissions (`ScopeResolver`) and cached short-term in Redis under tenant-and-scope-specific keys (`labops:v1:t:{tenant_id}:analytics:...`). Heavy pre-computed warehouse tables are deferred until scale requires them.
- **Exports:** Synchronous small CSV downloads (formula-injection sanitized) or asynchronous Celery PDF/CSV generation stored in S3 via `data_exports` + `file_records` with signed download links.

---

## 14. Billing and Subscription Architecture

- **All-in-One Entitlement Model:** Every plan enables `LabOps`, `ResearchOps`, and `IndustryOps` unconditionally. `subscription_entitlements` governs resource limits (`max_campuses`, `max_labs`, `max_assets`, `max_staff_users`, `max_research_projects`, `max_companies`, `max_storage_bytes`) — all configurable per plan or custom university contract.
- **Pricing & Tax Configurability (`ADR-012`):** Published pricing tiers (`₹19,999` / `₹39,999` / `₹69,999` / `Custom` in PRD) remain configurable commercial baselines rather than hardcoded prices; `billing_invoices` stores `base_price_paise`, `tax_inclusive` flag, and GST fields (`gst_rate_bps`, `cgst_paise`, `sgst_paise`, `igst_paise`, `sac_code`, `institution_gstin`) separately pending accounting review.
- **Manual Bank Transfer Flow (MVP):** Tenant requests plan -> Platform Admin generates invoice -> Institution pays via NEFT/RTGS/IMPS -> Platform Admin records & verifies `payment_transactions` via audited Platform Control Plane -> `Subscription` activates for 12 months.
- **Grace & Non-Destructive Expiry (`GOV-005` `APPROVED` `2026-11-27`):** The approved `15-day` restricted-access `GRACE_PERIOD` keeps authentication, read-only queries over existing records, admin billing renewal, and data exports open while blocking new operational writes (bookings, projects, operational transactions) with `403 SUBSCRIPTION_EXPIRED`; the post-grace access/suspension policy remains **`PENDING`**, with non-destructive `EXPIRED_RESTRICTED` preserving historical reads, billing settlement, and full data exports. Data is **never** automatically deleted on subscription expiration.

---

## 15. Audit Logging Architecture

- **Tenant Audit Trail (`audit_logs`):** RLS-protected, append-only log inside `organizations`/`audit` capturing security events (logins, MFA changes, role/permission edits, user invites/revocations) and operational state changes (asset creations/transfers/decommissions, maintenance closures, stock adjustments, project approvals, MoU status transitions, subscription/billing changes).
- **Platform Audit Trail (`platform_audit_logs`):** Tier 1 global append-only log recording every Platform Super Admin action (tenant creation, suspension, invoice issuance, payment verification, support impersonation grant) with mandatory `actor_user_id`, `target_tenant_id`, `action`, `reason`, and `correlation_id`.

---

## 16. External Integrations

| Integration | MVP Status | Purpose | Integration Seam |
|---|---|---|---|
| **Transactional Email (SMTP/API)** | **In MVP** | Invites, password resets, MFA notices, operational & renewal alerts | Django `EMAIL_BACKEND` behind Celery `notifications` queue |
| **S3-Compatible Object Storage** | **In MVP** | Asset docs, maintenance photos, calibration certs, MoUs, research docs, exports | `apps/documents` via `boto3` presigned URLs |
| **Sentry** | **In MVP** | Error tracking across Django, Celery, and Next.js | SDK with scrubbed headers/cookies/PII |
| **Razorpay / Online Payments** | **Deferred** | Automated online institutional checkout & webhook reconciliation | `webhook_events` table + `integrations` payment adapter |
| **SSO (Google / Entra / SAML / OIDC)** | **Deferred** | Institutional single sign-on | `accounts` external identity link table |
| **WhatsApp / SMS** | **Deferred** | Instant maintenance/alert messaging | `notifications` channel strategy pattern |

---

## 17. Error Handling and Observability

- **Unified Error Contract:** All DRF exceptions pass through a custom exception handler returning structured JSON (`code`, `message`, `details`, `request_id`, `timestamp`) without leaking stack traces or SQL/RLS errors in production.
- **Correlation:** `RequestIDMiddleware` attaches an `X-Request-ID` UUID to every HTTP response, Django log record, PostgreSQL session context (optional `app.request_id`), Celery task header, and Sentry scope.
- **Structured Logging:** JSON logs emitted to stdout containing `timestamp`, `level`, `logger`, `request_id`, `tenant_id`, `user_id` (UUID only, never email/password/cookie), `path`, `status_code`, and `duration_ms`.
- **Probes:** `/health/live/` (process up) and `/health/ready/` (PostgreSQL + Redis connectivity check, unauthenticated without sensitive payload).

---

## 18. Scalability and Performance

- **Target Initial Scale:** Tens of institutions initially scaling to hundreds of colleges and multi-campus universities without architecture changes.
- **Database Performance:** Composite `(tenant_id, ...)` indexes on every heavily queried table; `select_related` / `prefetch_related` rules enforced in DRF viewsets; mandatory cursor or bounded page-number pagination (default `25`, max `100`).
- **Offloading:** Bulk CSV/Excel asset imports, PDF/CSV report exports, and email batches always execute in Celery workers so Gunicorn web workers remain responsive (`< 200–300 ms` p95 for standard CRUD).
- **Future Scaling Path:** Read replicas for heavy analytics reports, horizontal scaling of stateless Next.js/Django/Celery containers, and eventual module extraction only if independent scaling or team ownership demands it.

---

## 19. Deployment Architecture

- **Environments:** Strict separation of `Development`, `Staging`, and `Production`; production data never copied un-anonymized to dev/staging.
- **Managed Cloud Stack (India Region Preferred):**
  - Reverse Proxy / Load Balancer terminating TLS (`HTTPS` everywhere) and routing `app.<domain>` (Next.js) + `app.<domain>/api/*` (or same-site `api.<domain>`) to Django.
  - Stateless Web Containers: Next.js SSR server + Gunicorn/Django API workers.
  - Stateless Worker Containers: Celery worker(s) + single Celery Beat instance.
  - Managed PostgreSQL (encrypted at rest, automated daily snapshots + PITR, periodic restore drills).
  - Managed Redis (persistence/eviction tuned separately for broker vs. cache, or two logical DBs/instances).
  - Managed Private S3-compatible bucket (encryption at rest + versioning).
- **CI/CD:** GitHub Actions running linting, typechecking, OpenAPI schema drift check, unit/integration tests, and **mandatory non-superuser `labops_app` cross-tenant RLS test suite** prior to staged rollout.

---

## 20. Future Extensibility

The architecture explicitly prepares low-friction expansion seams without complicating MVP delivery:

1. **Student Portal:** Activate via nullable `student_profiles.membership_id` + enabling `Student` portal permissions (`ADR-003`).
2. **External Company Portal:** Activate via `internship_opportunities.source_channel` + scoped partner identities linked to `company_contacts` (`ADR-009`).
3. **Institutional SSO:** Attach SAML/OIDC external provider IDs to `users` and tenant SSO settings (`accounts`).
4. **Online Billing:** Enable Razorpay adapter feeding idempotent `webhook_events` into `billing` (`Sec 10.2`, `Sec 14`).
5. **University Federated Reporting:** Introduce opt-in consent & cross-tenant read projections on top of `institution_relationships` only via a future approved ADR (`ADR-007`).
6. **Preventive Maintenance / Grant Workflows / AI Reporting (Waves 2–5):** Plug directly into existing `labops`, `researchops`, `analytics`, and `outbox` boundaries.
