# LabOps — Multi-Tenancy Specification

**Document Status:** Active (Wave 2 — Architecture)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)  
**Architecture Decisions:** [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-003`, `ADR-004`, `ADR-005`, `ADR-006`, `ADR-007`, `ADR-012`)  
**Sibling Specifications:** [SYSTEM_ARCHITECTURE.md](./SYSTEM_ARCHITECTURE.md) | [MODULE_DEPENDENCIES.md](./MODULE_DEPENDENCIES.md) | [INTEGRATION_ARCHITECTURE.md](./INTEGRATION_ARCHITECTURE.md)

---

## 1. Tenant Model

A **Tenant** (`tenants`) represents a single, legally and administratively independent higher-education customer workspace containing `LabOps`, `ResearchOps`, and `IndustryOps` under one annual subscription:

- **Single-Campus College:** 1 `Tenant` with 1 auto-provisioned default `Campus`.
- **Multi-Campus Centrally Governed University:** 1 `Tenant` with N `Campuses` governed centrally under one `Enterprise` *(formerly working baseline `University`/`Institution Plus` per `GOV-002`)* subscription.
- **Affiliated College:** Always its own independent `Tenant` (never automatically merged into an affiliating university tenant).

### Tenant Lifecycle States

| Status | Operational Read | Operational Write | Billing & Export | Notes |
|---|---|---|---|---|
| `PENDING_ACTIVATION` | Limited (Onboarding/Billing) | Blocked | Invoice/Payment Setup | Tenant created by Platform Admin awaiting initial activation or pilot grant |
| `PILOT` | Full | Full | Full | Time-bound pilot institution workspace |
| `ACTIVE` | Full | Full | Full | Paid active annual subscription within plan entitlements |
| `GRACE_PERIOD` | Read-Only (`GOV-005` `APPROVED`) | **Blocked** *(New bookings, new projects & operational transactions disabled)* | Renewal Alerts + Admin Renewal *(No auto-deletion)* | Approved `15-day` restricted-access grace window (`GOV-005`, `2026-11-27`); post-grace access/suspension policy remains **`PENDING`** |
| `EXPIRED_RESTRICTED` | Full (Historical Data) *(subject to post-grace `GOV-005` policy)* | **Blocked (`403`)** | Billing Settlement + **Data Export Allowed** | Post-grace non-destructive state pending final `GOV-005` post-grace policy lock; data never deleted automatically |
| `SUSPENDED` | **Blocked** | **Blocked** | Platform Admin Contact | Administrative/security suspension |
| `TERMINATED` | **Blocked** | **Blocked** | Controlled Retention Window -> Purge | Formal contract termination & post-export purge workflow |

---

## 2. Tenant Ownership

- Every tenant designates at least one active **Institution Owner** (`memberships` bound to the `Institution Owner` role, mandatory MFA enabled per Wave 2 security default).
- Legal metadata (`legal_name`, `registration_identifier`, `institution_type`, `timezone`, `billing_contact`) lives on `tenants`.
- Platform Super Admins cannot act as ordinary tenant members inside customer workflows unless executing an audited single-tenant support grant; the institution's `Institution Owner` retains administrative control over internal roles, departments, campuses, and staff memberships.

---

## 3. Tenant Onboarding

Onboarding is platform-initiated and invite-only (zero unrestricted public self-registration per `ADR-004`):

```mermaid
sequenceDiagram
    actor Owner as Prospective Institution Owner
    actor Admin as Platform Super Admin
    participant CP as Platform Control Plane (platform_admin + MFA)
    participant DB as PostgreSQL
    participant Mail as Celery Email Worker

    Owner->>Admin: Request Pilot / Annual Subscription
    Admin->>CP: Create Tenant + Select Plan / Pilot Tier
    CP->>DB: BEGIN (labops_platform_admin)
    CP->>DB: Insert Tenant (status=PENDING_ACTIVATION or PILOT)
    CP->>DB: Auto-create Default Campus ("Main Campus", is_default=true)
    CP->>DB: Seed 15 Default Tenant Roles & RolePermissions
    CP->>DB: Create Initial Subscription + BillingInvoice (if paid)
    CP->>DB: Create Initial Owner Invitation + platform_audit_logs
    CP->>DB: COMMIT
    CP-->>Mail: Send Owner Invitation Email (/accept-invite?token=...)
    Owner->>CP: Accept Invite, Set Password & Mandatory TOTP MFA
    CP->>DB: Create User + ACTIVE Membership (Owner)
    Note over Owner,Admin: If paid plan: Owner completes bank transfer -> Admin verifies PaymentTransaction -> Subscription & Tenant become ACTIVE
```

---

## 4. Tenant Membership

- `users` stores global authentication identity (`id`, `email`, `password_hash`, `mfa_enabled`, `is_platform_admin`).
- `memberships` binds a user to a tenant (`id`, `tenant_id`, `user_id`, `status`: `INVITED` | `ACTIVE` | `SUSPENDED` | `REVOKED`, `campus_scope_type`, `department_scope_type`).
- **One User, Many Tenants:** A visiting professor, auditor, or multi-college trustee may hold `ACTIVE` memberships across multiple `tenants`, governed strictly by explicit per-tenant roles and permissions.
- **Licensed Staff Seats (`ADR-003`):** Active staff/operator memberships count toward `subscription_entitlements.max_staff_users`; institution-managed `student_profiles` do **not** consume staff seats and do not require login accounts in MVP.

---

## 5. Tenant Switching

A user with memberships in multiple tenants switches workspaces strictly through a server-verified exchange—never via browser headers (`X-Tenant-ID`) or query parameters (`?tenant_id=`):

```mermaid
sequenceDiagram
    actor User
    participant Web as Next.js App
    participant API as Django Auth API
    participant DB as PostgreSQL

    User->>Web: Open Workspace Switcher
    Web->>API: GET /api/v1/auth/memberships/ (HttpOnly cookie)
    API->>DB: Query memberships WHERE user_id = req.user.id AND status = 'ACTIVE'
    API-->>Web: Return [ { tenant_id, tenant_name, roles } ]
    User->>Web: Select Institution B
    Web->>API: POST /api/v1/auth/switch-tenant/ { tenant_id: B } + X-CSRFToken
    API->>DB: Verify ACTIVE membership for (user_id, B) AND Tenant B not SUSPENDED/TERMINATED
    API->>DB: Rotate Refresh Token session row (active_tenant_id = B)
    API-->>Web: Overwrite HttpOnly access_jwt & refresh_jwt cookies (signed tenant_id = B)
    Web->>Web: Clear client query cache & reload SSR routes for Tenant B
```

---

## 6. Campus and Department Hierarchy

Per `ADR-006`, MVP enforces a strict tree:

`Tenant → Campus → Department → Laboratory → Asset`

- **Single-Campus Institutions:** Auto-provisioned `"Main Campus"` (`is_default = true`) at tenant creation; when `max_campuses == 1`, UI simplifies campus selectors out of everyday forms while preserving full backend `campus_id` integrity.
- **Multi-Campus Universities:** University Admins create multiple `campuses`, assign `departments` per campus (`departments.campus_id NOT NULL`; cross-campus departments deferred post-MVP), and scope Campus Admins to specific `campus_ids`.
- **Composite Foreign-Key Integrity:** Every child carries `(tenant_id, campus_id, ...)` enforced by PostgreSQL composite keys so structural mismatches are impossible.

---

## 7. University and Affiliated-College Separation

| Governance Scenario | LabOps Tenancy Representation | Data Visibility |
|---|---|---|
| **Single College** | 1 Tenant, 1 default Campus | Isolated to college |
| **Multi-Campus Centrally Governed University** | 1 Tenant, N Campuses | University Admin views all campuses under tenant; Campus Admin scoped to assigned campus(es) |
| **University + Independently Governed Affiliated Colleges** | University = Tenant A; Affiliated College 1 = Tenant B; Affiliated College 2 = Tenant C | **Strictly isolated.** `institution_relationships` records metadata only in MVP; zero cross-tenant queries or analytics |

---

## 8. Tenant-Aware Database Relationships

1. Every Tier 2 and Tier 3 table includes `tenant_id UUID NOT NULL` (Tier 2 governance tables and Tier 3 operational tables defined below).
2. Every primary target table declares `UNIQUE (tenant_id, id)`.
3. Foreign keys referencing another tenant-owned table use **composite foreign keys** including `tenant_id` (e.g., `FOREIGN KEY (tenant_id, laboratory_id) REFERENCES laboratories(tenant_id, id)`).
4. **Why Composite FKs Matter:** Even if a malicious or buggy caller passes a valid UUID belonging to Tenant B inside an API payload, PostgreSQL rejects the write at the constraint layer alongside RLS.

---

## 9. PostgreSQL Row-Level Security (RLS)

Every tenant-scoped table enables **both** `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY`:

```sql
-- Standard RLS template applied to all Tier 3 operational tables (and Tier 2 tenant reads)
ALTER TABLE assets ENABLE ROW LEVEL SECURITY;
ALTER TABLE assets FORCE ROW LEVEL SECURITY;

CREATE POLICY assets_tenant_isolation ON assets
    AS RESTRICTIVE
    FOR ALL
    TO labops_app
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    )
    WITH CHECK (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );
```

### Security Properties of This Policy
- `NULLIF(current_setting('app.current_tenant_id', true), '')::uuid`: If the transaction fails to set `app.current_tenant_id` (or resets it to empty string), the expression evaluates to `NULL`. In SQL, `tenant_id = NULL` is `UNKNOWN` (falsy), so **`SELECT`/`UPDATE`/`DELETE` return 0 rows and `INSERT` raises an RLS error**—fail-closed by default.
- Zero `app.is_platform_admin` PostgreSQL GUC exists anywhere in RLS policies (`ADR-005`).

---

## 10. Database Roles & Table Tiering

| PostgreSQL Role | Privileges | Purpose |
|---|---|---|
| `labops_migrator` | Schema DDL owner; runs migrations only | Never used by Gunicorn, Next.js, or Celery runtime workers |
| `labops_app` | `SELECT, INSERT, UPDATE, DELETE` on application tables; **NO `SUPERUSER`, NO `BYPASSRLS`, NOT table owner** | Default Django `DATABASES['default']` connection used by all API requests and tenant Celery tasks |
| `labops_platform_admin` | Dedicated control-plane role for Tier 1/2 governance tables (`tenants`, `subscriptions`, `billing_invoices`, `payment_transactions`, `platform_audit_logs`, `support_tickets`) | Isolated `DATABASES['platform_admin']` alias used exclusively by MFA-verified Platform Super Admin control-plane services |

### Table Classification Matrix

- **Tier 1 (Platform-Global, No Tenant RLS):** `users`, `user_sessions`, `subscription_plans`, `permissions`, `platform_audit_logs`, `webhook_events`, `outbox_processed_consumers` *(system idempotency ledger keyed by `outbox_event_id` with nullable `tenant_id` stored only for diagnostics/cleanup; Celery consumers always bind `tenant_context(event.tenant_id)` before domain writes per `DATA_DICTIONARY.md §8.9` and `DATABASE_DESIGN.md §4`)*.
- **Tier 2 (Tenant-Owned Governance — Tenant-Readable via RLS, Control-Plane Managed):** `tenants`, `subscriptions`, `subscription_entitlements`, `billing_invoices`, `payment_transactions`, `data_exports`, `support_tickets`.
- **Tier 3 (Strictly Tenant-Scoped Operational — `FORCE ROW LEVEL SECURITY`):** All `organizations` hierarchy/RBAC tables (`campuses`, `departments`, `memberships`, `invitations`, `roles`, `role_permissions`, `membership_roles`, `membership_permissions`, `institution_relationships`), `file_records`, `notifications`, `notification_preferences`, `audit_logs`, `outbox_events`, and all `labops`, `researchops`, and `industryops` tables.

---

## 11. Transaction-Local Tenant Context

Tenant context is bound strictly per database transaction using `SET LOCAL` (`set_config(..., is_local=true)`):

```python
# Conceptual reference pattern (implementation pattern for Wave 3/Phase 1)
from contextlib import contextmanager
from django.db import connection, transaction

@contextmanager
def tenant_context(tenant_id: UUID):
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);",
                [str(tenant_id)],
            )
        yield
        # On commit or rollback, PostgreSQL automatically clears transaction-local GUC
```

- **Connection Pool Compatibility:** Because `is_local = true`, returning the connection to PgBouncer (transaction or session mode) never leaks Tenant A's GUC to Tenant B's next request.

---

## 12. Tenant-Aware Django Querysets & Request Authorization

### Request Authorization Diagram

```mermaid
flowchart TD
    Req["Incoming API Request\n(/api/v1/labops/assets/)"] --> Auth{"1. Valid HttpOnly\nAccess JWT?"}
    Auth -->|No| R401["401 Unauthorized"]
    Auth -->|Yes| CSRF{"2. Unsafe Method?\nValidate X-CSRFToken"}
    CSRF -->|Fail| R403C["403 CSRF Failed"]
    CSRF -->|Pass| Claim["3. Extract server-signed\ntenant_id & membership_id"]
    Claim --> Active{"4. Active Membership\n& Tenant Not Suspended?"}
    Active -->|No| R403M["403 Membership / Tenant Inactive"]
    Active -->|Yes| RLS["5. BEGIN tx +\nSET LOCAL app.current_tenant_id"]
    RLS --> Sub{"6. Write Request & Tenant\nEXPIRED_RESTRICTED?"}
    Sub -->|Yes| R403S["403 SUBSCRIPTION_EXPIRED"]
    Sub -->|No| RBAC{"7. RBAC Permission +\nCampus/Dept Scope Check"}
    RBAC -->|Deny| R403P["403 Permission Denied"]
    RBAC -->|Allow| Query["8. TenantScopedManager Query\n+ Scope Filter + PostgreSQL RLS"]
```

### Tenant-Scoped Data Access Diagram

```mermaid
flowchart LR
    View["DRF ViewSet"] -->|"1. request.tenant_id\n(from signed JWT)"| Service["Domain Service\n(Injects tenant_id on writes)"]
    Service -->|"2. Model.objects.for_tenant(tenant_id)\n+ ScopeFilter(campus_ids, dept_ids)"| ORM["Django ORM Query\nWHERE tenant_id = ? AND ..."]
    ORM -->|"3. Connection Role: labops_app\nSET LOCAL app.current_tenant_id = ?"| PG["PostgreSQL FORCE RLS\nUSING (tenant_id = current_setting(...))"]
    PG -->|"4. Composite FK Check\n(tenant_id, target_id)"| Rows["Only Tenant-Owned,\nScope-Permitted Rows"]
```

### Explicit Application Guardrails
- `TenantScopedModel` requires `tenant_id` on every instance; `TenantScopedManager.for_tenant(tenant_id)` raises an explicit error if accessed without active tenant context rather than silently querying all rows.
- Serializers never expose writable `tenant` / `tenant_id` fields; services set `tenant_id = request.tenant_id` unconditionally.

### Fail-Closed Organizational Scoping (`D-07` — MoU Agreements, Planned M6.3)
- **Strict Non-Widening Visibility:** `ScopeResolver` filters `mou_agreements` strictly without widening `NULL` organizational columns:
  - `TENANT` scope (`institution_owner`, `institution_admin`, `university_admin`, `industry_relations_officer`, and `TENANT` metadata readers per `D-02`): may access institution-wide (`campus_id IS NULL AND department_id IS NULL`), campus-scoped, and department-scoped MoUs.
  - `CAMPUS` scope (`campus_admin`, etc.): accesses **only** MoUs matching `campus_id IN scope.campus_ids` (`campus_id IS NULL` institution-wide MoUs stay excluded).
  - `DEPARTMENT` scope (`department_head`, `research_coordinator`, `read_only_user`, etc.): accesses **only** MoUs matching `department_id IN scope.department_ids` (`NULL`-scoped MoUs stay excluded).
  - `OWNED_ONLY` scope: restricted to owned MoUs matching any assigned org bounds and MUST never gain access to `NULL`-scoped institution-wide MoUs via fallback.
- **Department-to-Campus Auto-Resolution & Hierarchy Integrity:** When creating/updating an MoU with `department_id` and omitted `campus_id`, services resolve `campus_id` automatically from that `Department` inside the active tenant and reject inconsistent `(campus_id, department_id)` pairs (`400 VALIDATION_ERROR`). Additive M6.3 PostgreSQL constraint **`chk_mou_dept_requires_campus`** (`CHECK (department_id IS NULL OR campus_id IS NOT NULL)`) + existing `fk_mous_campus_department` (`MATCH SIMPLE`) eliminate `(NULL, department_id)` rows at the database layer.

### Organizational & Faculty Ownership Scoping (`M6-PO-09-B` — Visits & Expert Sessions)
- `faculty_industry_visits` and `expert_sessions` require `department_id NOT NULL` (`fk_fac_visits_department`, `fk_exp_sess_department`) with indirect campus traversal via `Department.campus_id` for `CAMPUS` (`campus_admin`) callers, direct `department_id` filtering for `DEPARTMENT` callers, and strict `lead_faculty_membership_id == caller` / `coordinator_membership_id == caller` filtering intersected with assigned org bounds for `OWNED_ONLY` callers and non-oversight `faculty_member` roles. Linked partner `company_id` values validate against non-`INACTIVE` active-tenant `companies` (via minimal `/companies/options/`) without inheriting M6.2 `Company.owner_membership_id` CRM exclusions, while `/companies/*` CRM routes preserve strict indirect owner scoping.

### Hybrid Organizational Scope & Strict Single-Scope Consistency (`M6-PO-10-B1`, `B2`, `B2-C1` — M6.6 Stage 1 & Stage 2B Merged)
- `sponsored_projects` (`Option B1-D`, **merged in M6.6 Stage 1 `0005_sponsored_project_org_scope` [`PR #23`]**) and `collaboration_outcomes` (`Option B2-C`, **merged in M6.6 Stage 2B `0006_collaboration_outcome_org_scope` [`PR #26`, `65581364`, CI `50516798826`]**) adopt nullable `campus_id` and `department_id` columns (`CHECK (department_id IS NULL OR campus_id IS NOT NULL)` + composite tenant FKs to `campuses` / `departments`, `ON DELETE RESTRICT`), deterministic historical backfill inside migration `_temporary_owner_policies` (preserving `(NULL, NULL)` when legacy outcome links disagree or lack determinable ownership), and fail-closed `D-07` `ScopeResolver` filtering: **`TENANT`** roles access all tenant rows including historical `(NULL, NULL)` rows; **`CAMPUS`** / **`DEPARTMENT`** roles access strictly matching `campus_id` / `department_id` rows (`(NULL, NULL)` excluded); **`OWNED_ONLY`** is denied (`403`). Non-`TENANT` callers CANNOT create `(NULL, NULL)` institution-wide rows; omitting `campus_id` while passing `department_id` auto-resolves `campus_id` from `Department`.
- **Single-Scope Consistency (`M6-PO-10-B2-C1`):** Linked `ResearchProject` `(campus_id, department_id)` MUST match `SponsoredProject` scope **exactly** (`(NULL, NULL)` only matches `(NULL, NULL)`); linked `MouAgreement` `(campus_id, department_id)` MUST enclose child scope; multiple FKs linked to a `CollaborationOutcome` (`sponsored_project_id`, `mou_id`, `research_project_id`, `publication_id`, `patent_id`) MUST agree without cross-campus or conflicting department pairs (`400`). Organizational ownership is **never** inferred from `Company.owner_membership_id` or company city/address; unresolvable historical rows remain `(NULL, NULL)` `TENANT`-only.

---

## 13. Tenant Isolation in APIs

- **Path Design:** Endpoints do **not** put `tenant_id` in URL paths or trust `X-Tenant-ID` headers; active tenant always comes from the server-signed auth cookie/session (`ADR-004`).
- **404 Non-Disclosure Rule:** Accessing `/api/v1/labops/assets/{uuid}/` or `/api/v1/labops/assets/qr/{qr_identifier}/` for a UUID/QR belonging to another tenant returns `404 Not Found` (identical to non-existent UUID), preventing tenant/UUID enumeration.
- **Nested Serializer Validation:** All FK inputs (`laboratory_id`, `research_project_id`, `company_id`, `student_profile_id`) are validated inside tenant-scoped querysets before saving (backed by PostgreSQL composite FKs).

---

## 14. Tenant Isolation in Background Workers

- Celery workers execute as `labops_app` (without `BYPASSRLS`).
- **Mandatory Task Signature Contract:** Every tenant-scoped Celery task accepts `tenant_id: str` explicitly and wraps execution inside `with tenant_context(UUID(tenant_id)):`.
- Scheduled Celery Beat sweeps (e.g., daily calibration due, MoU expiry `M6-PO-01`/`M6-PO-07`, and internship deadline `M6-PO-02`/`M6-PO-08-C` notifications) query active/pilot `tenants` via a dedicated scheduler enumeration query returning `(tenant_id, timezone, ...)` IDs, evaluate **`tenant_local_today` using each tenant's configured IANA `tenants.timezone`** (never assuming UTC or server-local timezone), and execute **strictly isolated per-tenant processing** (`with tenant_context(tenant_id):`) so a failure or bad record in Tenant A never aborts or mixes data with Tenant B. MoU expiry notification recipients (`industry_relations_officer`, `institution_admin`, and matching `campus_admin` for campus-specific MoUs only) must additionally enforce active user, active membership, effective `industryops.mous.manage` (excluding `DENY` overrides), and matching `D-07` organizational scope (never leaking `(NULL, NULL)` institution-wide MoU alerts to `CAMPUS`-scoped `campus_admin`s); symmetrically, per `M6-PO-08-C`, internship deadline recipients target active `.internships.manage` `placement_officer` & `industry_relations_officer` memberships excluding inactive users/memberships and explicit `DENY` overrides (null `department_id` to eligible `TENANT`-scoped officers only; non-null `department_id` to eligible `TENANT` + covering `CAMPUS`/`DEPARTMENT` officers, never widening null `department_id`).

---

## 15. Tenant Isolation in File Storage

- **Bucket Key Namespace:** `tenants/{tenant_id}/{module}/{resource_type}/{resource_id}/{file_uuid}_{sanitized_filename}`
- **Authorization Before Presigning:** `documents` service verifies `file_records.tenant_id == request.tenant_id` (enforced by RLS) AND caller's module permission (`labops.assets.view`, `researchops.projects.view`, or canonical `industryops.*` permissions `industryops.companies.view`, `industryops.mous.manage`, `industryops.internships.manage`, `industryops.sponsored_projects.manage` via `authorize_industryops_document_access` per `D-04`; **with signed MoU PDF downloads requiring `industryops.mous.manage` ONLY + `D-07` MoU `(campus_id, department_id)` org scope and excluding `industryops.companies.view` per `D-02`, completion certificates [`StudentInternship.certificate_file_id` & internship `industry_documents`] requiring `industryops.internships.manage` ONLY + tenant/org scope excluding `industryops.companies.view` and faculty mentors per `M6-PO-08-B`, Statement of Work PDFs [`SponsoredProject` `sow` `industry_documents`: dedicated `/sponsored-projects/{id}/sow/upload-url/`, `/sow/confirm/`, & `/sow/download-url/` routes implemented in M6.6 Stage 1 (`PR #23`) — generic `/documents/upload-url/` & `/documents/{file_id}/confirm/` reject `sow`/`sponsored_project` fail-closed — with shared `/documents/{file_id}/download-url/` retained behind `industryops.sponsored_projects.manage` ONLY + `M6-PO-10-B1` org scope and Stage 1 fail-closed confirm/read, AV, & `/companies/{id}/documents/` isolation remediation merged per `M6-PO-10-A5`/`D4-A`, `collaboration_outcome_id` attachments deferred out of M6.6 per `M6-PO-10-E4-A`, and `industryops.visits.manage` carrying zero M6.5 `P0` visit/session or `/companies/{id}/documents/` access per `M6-PO-09-C` & `GOV-010`**) before generating short-lived pre-signed S3 URLs.
- **Path Traversal & Key Tampering Prevention:** `s3_key` is generated exclusively by backend code; client confirmations validate `file_record.s3_key.startswith(f"tenants/{request.tenant_id}/")`.

---

## 16. Tenant-Aware Cache Keys

Every Redis cache key storing tenant data **must** start with a standardized tenant prefix:

`labops:v1:t:{tenant_id}:{domain}:{scope_hash_or_key}`

Examples:
- Permissions cache: `labops:v1:t:{tenant_id}:perm:m:{membership_id}:v{perm_version}`
- Analytics summary: `labops:v1:t:{tenant_id}:analytics:dashboard:{campus_scope}:{dept_scope}`
- Subscription status cache: `labops:v1:t:{tenant_id}:sub:state`

No global shared cache key may hold tenant-derived objects.

---

## 17. Tenant-Aware Analytics

- All analytics selectors run inside `tenant_context(request.tenant_id)` under `labops_app`.
- Campus/department visibility limits are injected into every aggregation query (`campus_id IN (...)` / `department_id IN (...)`) before caching or rendering.
- Cross-tenant benchmarking (future Wave 5 feature) is strictly excluded from MVP.

---

## 18. Platform Super Admin Access

| Operation Type | Database Role / Mechanism | Mandatory Controls |
|---|---|---|
| **Create / Suspend Tenant, Approve Plan, Generate Invoice, Verify Bank Transfer** | `labops_platform_admin` isolated DB alias on Tier 1/2 governance tables | Requires `user.is_platform_admin == True`, verified TOTP MFA session, isolated `/api/v1/platform/` route prefix, and mandatory `platform_audit_logs` write |
| **Bounded Support / Onboarding Assistance (Optional)** | Ordinary `labops_app` role inside `tenant_context(target_tenant_id)` | Requires explicit time-limited support grant/reason logged in `platform_audit_logs` + `audit_logs` on target tenant; never grants multi-tenant browsing |

Ordinary institutional routes and `labops_app` connections have **zero** access to `labops_platform_admin`.

---

## 19. Cross-Tenant Security Restrictions

1. Client-supplied `X-Tenant-ID`, `tenant_id` body parameters, or `app.*` settings are ignored/rejected.
2. PostgreSQL `app.current_tenant_id` is set exclusively by Django middleware/worker context managers inside `transaction.atomic()`.
3. Bulk CSV/Excel asset imports execute inside `tenant_context` and validate all referenced lab/department codes exclusively within that tenant.
4. Emails/notifications render strictly from single-tenant `tenant_context` jobs; bulk cross-tenant broadcast templates are separate platform notices without tenant operational payloads.

---

## 20. Tenant Deletion and Data Retention

- **Subscription Expiration (`EXPIRED_RESTRICTED`):** Never deletes data; tenant enters read-only mode with self-service data export intact.
- **Controlled Termination & Deletion:** Occurs only after formal institutional termination request + contractual retention window (`DATA_PRIVACY.md` in Wave 3):
  1. Generate final institutional archive (`data_exports`) if requested.
  2. Platform Super Admin transitions tenant to `TERMINATED` (logged in `platform_audit_logs`).
  3. Scheduled purge job deletes S3 prefix `tenants/{tenant_id}/` objects and cascades/purges Tier 2/3 rows inside an audited control-plane task while retaining minimal legal billing/invoice records required under Indian tax/GST law.

---

## 21. Tenant Isolation Testing

CI **must** execute an automated tenant-isolation test suite against a real PostgreSQL instance using the **`labops_app` non-superuser role** (never SQLite or PostgreSQL superuser):

1. **Fail-Closed Default Test:** Querying any Tier 2/3 table without calling `set_config('app.current_tenant_id', ...)` returns 0 rows on `SELECT` and fails `INSERT`.
2. **Cross-Tenant CRUD Test:** Authenticated Tenant A user attempting `GET`, `PATCH`, `DELETE` on Tenant B's asset, research project, MoU, file, or notification receives `404` and mutates 0 rows.
3. **Cross-Tenant FK Injection Test:** Submitting Tenant B's `laboratory_id` or `research_project_id` while authenticated in Tenant A fails both serializer validation (`400`/`404`) and raw SQL FK/RLS checks.
4. **Tenant Switch Spoofing Test:** User belonging only to Tenant A calling `POST /api/v1/auth/switch-tenant/` for Tenant B receives `403`, and tampering with `X-Tenant-ID` headers has zero effect.
5. **PgBouncer / Session Bleed Test:** Sequential transactions on the same connection switching from Tenant A to an unconfigured transaction verify `current_setting('app.current_tenant_id', true)` resets cleanly.
6. **Worker, S3 & Cache Isolation Test:** Celery tasks, S3 pre-signer endpoints, and Redis cache reads validate strict tenant boundaries.
