# LabOps — Epics & User Stories Backlog

**Document Status:** Active (Wave 7 — Implementation Readiness & Project Management)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)  
**Authoritative Contracts:** [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) | [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md) | [BUSINESS_LOGIC_SPECIFICATION.md](../06-business/BUSINESS_LOGIC_SPECIFICATION.md) | [API_SPECIFICATION.md](../05-api/API_SPECIFICATION.md) | [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md)

> **Backlog & Governance Integrity Note:** All stories strictly reflect documented requirements (`Waves 1–6`). Open items marked **`PROPOSED`**, **`UNRESOLVED`**, or **`PSC-01`–`PSC-09`** are explicitly flagged and **never silently promoted to accepted P0 commitments**. Unapproved `P1`/`P2` stories remain clearly isolated below `P0` launch gates.

---

## 1. Epic Registry Overview (12 Domain Epics)

| Epic ID | Epic Name | Business Objective | Priority | Dependencies |
|---|---|---|---|---|
| `EP-PLT` | Platform Foundation & Governance | Establish Platform Control Plane, tenant provisioning, campus/department hierarchy, file storage, and audit infrastructure | `P0` (incl. `P1`/`P2` items noted) | None (Infra/CI setup) |
| `EP-AUT` | Authentication & Authorization | Deliver zero-trust invite-only auth, rotating cookie JWTs, CSRF, mandatory admin MFA, 15-role RBAC, and scoping | `P0` (`P2` SSO/All-Staff MFA) | `EP-PLT` (`tenants`, `users`) |
| `EP-TNT` | Multi-Tenancy & Isolation | Guarantee PostgreSQL `FORCE RLS`, transaction-local context, composite FKs, PgBouncer pool safety, and workspace switching | `P0` | `EP-PLT`, `EP-AUT` |
| `EP-LAB` | LabOps (Laboratories & Assets) | Centralize labs, assets, authenticated QR, maintenance, calibration, atomic inventory, suppliers, bookings, and bulk import | `P0` (`PSC-01`/`02` `P1`/`P2`) | `EP-PLT`, `EP-AUT`, `EP-TNT`, `EP-BIL` |
| `EP-RES` | ResearchOps (Research & Innovation) | Track faculty & non-login student profiles, unified 3-type projects, guides, milestones, funding ledger, pubs/patents, and prototypes | `P0` (`PSC-03`–`05` `P1`) | `EP-PLT`, `EP-AUT`, `EP-TNT`, `EP-BIL` |
| `EP-IND` | IndustryOps (Collaborations & Internships) | Manage companies, non-login contacts, MoUs, officer internships, visits, sessions, sponsored projects, and outcomes | `P0` (`PSC-06`–`08` `P1`) | `EP-PLT`, `EP-AUT`, `EP-TNT`, `EP-RES`, `EP-BIL` |
| `EP-XMD` | Cross-Module Workflows (`A`–`E`) | Connect Industry → Research → Lab end-to-end with explicit composite FKs, transactional outbox integrity, and multi-campus isolation | `P0` | `EP-LAB`, `EP-RES`, `EP-IND`, `EP-NTF` |
| `EP-BIL` | Subscription & Billing | Enforce all-in-one annual plans, server quotas, manual invoice/UTR settlement, configurable grace, and non-destructive expiry | `P0` (`PSC-09` `P1`, Gateway `P2`) | `EP-PLT`, `EP-AUT` |
| `EP-ANA` | Analytics & Reporting | Deliver unified institutional & module dashboards (38 metrics), Recharts views, Redis caching, and sanitized CSV/XLSX/PDF exports | `P0` (`P2` Digests) | `EP-XMD`, `EP-NTF` |
| `EP-NTF` | Notifications & Outbox Engine | Deliver reliable transactional outbox dispatch, Beat sweeps, deduplication, user preferences, and in-app/email channels | `P0` (`14` events `P1`, SMS/WA `P2`) | `EP-PLT`, `EP-TNT` |
| `EP-SEC` | Security, Privacy & Compliance | Enforce malware/magic-byte file verification, CSV formula sanitization, DPDP privacy rights/exports/erasure, and OWASP security testing | `P0` (AV optionality / Legal gates noted) | `EP-AUT`, `EP-TNT`, `EP-PLT` |
| `EP-OPS` | Deployment, Observability & DR | Establish India-region cloud topology, health probes, env fail-fast checks, encrypted PITR backups, DR drills, and CI/CD gates | `P0` (Vendors/SLAs **`UNRESOLVED`**) | All `P0` functional epics |

---

## 2. Detailed Epics & User Stories

---

### Epic `EP-PLT` — Platform Foundation & Governance

- **Epic ID:** `EP-PLT`
- **Name:** Platform Foundation & Governance
- **Business Objective:** Enable controlled institutional tenant provisioning, organizational hierarchy (`Tenant → Campus → Department`), document infrastructure, immutable auditing, and platform support administration.
- **Scope:** Platform Super Admin tenant onboarding, campus & department management, `institution_relationships` metadata, two-step presigned S3 document storage (`file_records`), immutable `audit_logs` & `platform_audit_logs`, support tickets (`P0`), tenant termination archive (`P0`/`P1`).
- **Dependencies:** Core PostgreSQL 16 schema & 3-role DB privilege setup (`labops_migrator`, `labops_app`, `labops_platform_admin`).
- **Priority:** `P0`
- **Acceptance Conditions:** Tenants provision atomically with `"Main Campus"`, 15 seeded roles, and initial subscription; hierarchy composite FKs block cross-campus/tenant drift; immutable audit logs reject `UPDATE`/`DELETE`; files require live authorization for presigned access.

#### `US-PLT-01` — Atomic Tenant Onboarding (`P0`)
- **Story ID:** `US-PLT-01` | **Epic ID:** `EP-PLT` | **Priority:** `P0`
- **User Role:** `platform_super_admin`
- **User Story:** As a `platform_super_admin`, I want to provision a new institution tenant with an initial subscription plan, default `"Main Campus"`, 15 seeded roles, and an owner invitation in one atomic transaction, so that institutions onboard cleanly without partial setup state.
- **Functional Requirements:** `POST /api/v1/platform/tenants/` validates unique `slug`, selects active `subscription_plans` (`includes_all_modules = true`), creates `tenants`, default `"Main Campus"` (`is_default = true`), 15 tenant roles, `subscriptions` (`PENDING_ACTIVATION` or `PILOT`) + `subscription_entitlements`, owner `invitations` (72h hashed token), and emits `platform.tenant.onboarded` outbox email + `platform_audit_logs` entry requiring `reason`.
- **Acceptance Criteria:** **Given** a verified MFA `platform_super_admin` **When** submitting valid tenant, plan, owner email, and audit `reason` **Then** tenant, `"Main Campus"`, 15 seeded roles, subscription, and hashed invitation commit atomically (`201`), `platform_audit_logs` records the creation, and invitation email queues after commit.
- **Negative / Security Scenarios:** Non-`is_platform_admin` or MFA-unverified user receives `403`; duplicate `slug` returns `409 DUPLICATE_RESOURCE`; empty `reason` fails `400 VALIDATION_ERROR`; `labops_app` role cannot execute Tier 1/control-plane write.
- **Dependencies:** API: `POST /api/v1/platform/tenants/`, DB: `tenants`, `campuses`, `roles`, `role_permissions`, `subscriptions`, `subscription_entitlements`, `invitations`, `platform_audit_logs`, `outbox_events`; FE: `(platform-admin)/platform/tenants/`.
- **Testing Requirements:** Atomicity rollback test on bad `plan_id`, `platform_audit_logs` immutability test, Playwright onboarding path (`Journey #1`).
- **Dependencies (Story):** None (first onboarding story).
- **Definition of Completion:** Automated tests + code review + `AC-PLT-01` verified (`DOCUMENTATION_INDEX`, `API_SPECIFICATION.md §3.1`, `AC-PLT-01`).

#### `US-PLT-02` — Campus & Department Hierarchy Management (`P0`)
- **Story ID:** `US-PLT-02` | **Epic ID:** `EP-PLT` | **Priority:** `P0`
- **User Role:** `institution_owner`, `institution_admin`, `university_admin`, `campus_admin`, `department_head`
- **User Story:** As an `institution_admin`, I want to organize campuses and campus-bound departments within plan limits, so that laboratories, projects, and staff permissions follow our exact institutional structure.
- **Functional Requirements:** Enforce `Tenant → Campus → Department` composite FKs (`ADR-006`), `max_campuses` quota, single-campus UI auto-selection when `max_campuses = 1`, protect sole active `"Main Campus"`, and block archival (`INACTIVE`) of campuses/departments owning active labs or projects (`409`).
- **Acceptance Criteria:** **Given** a multi-campus university (`max_campuses > 1`) **When** `university_admin` creates Campus B and a department under Campus B **Then** DB composite FKs bind department strictly to Campus B and audit log records changes; **When** creating Campus 2 on a `max_campuses = 1` plan **Then** server returns `403 QUOTA_EXCEEDED`.
- **Negative / Security Scenarios:** Binding Campus B's department to Campus A's campus ID fails `400`/`404` & PostgreSQL composite FK; `campus_admin` scoped to Campus A cannot modify Campus B departments (`403`/`404`).
- **Dependencies:** API: `/api/v1/organization/campuses/`, `/departments/`; DB: `campuses`, `departments`; FE: `/organization/campuses/`, `/departments/`.
- **Testing Requirements:** Composite FK violation test, quota breach test, Playwright path (`Journey #5`).
- **Dependencies (Story):** `US-PLT-01`, `US-TNT-02`.
- **Definition of Completion:** `AC-PLT-04` verified (`ADR-006`, `LABOPS_SPECIFICATION.md §3.1`, `AC-PLT-04`).

#### `US-PLT-03` — Institutional Profile & Relationship Metadata (`P0`)
- **Story ID:** `US-PLT-03` | **Epic ID:** `EP-PLT` | **Priority:** `P0`
- **User Role:** `institution_owner`, `institution_admin`
- **User Story:** As an `institution_owner`, I want to update institutional profile metadata and record university/affiliated-college metadata relationships, so that invoices, headers, and institutional affiliations reflect official records without merging unrelated tenant data.
- **Functional Requirements:** Update permitted tenant profile fields (`GET / PATCH /api/v1/organization/profile/`) and metadata-only `institution_relationships` (`/api/v1/organization/relationships/`, `ADR-007`) with zero cross-tenant RLS/query grants.
- **Acceptance Criteria:** **Given** an affiliated college metadata row in `institution_relationships` linking `related_tenant_id = Tenant B` **When** Tenant A users query dashboards or assets **Then** zero Tenant B records are visible or aggregated.
- **Negative / Security Scenarios:** Attempting cross-tenant queries via relationship links returns zero rows / `404`.
- **Dependencies:** API: `/api/v1/organization/profile/`, `/relationships/`; DB: `tenants`, `institution_relationships`; FE: `/organization/profile/`.
- **Testing Requirements:** Cross-tenant relationship leak regression test (`AC-XMOD-E`).
- **Dependencies (Story):** `US-PLT-01`, `US-TNT-01`.
- **Definition of Completion:** Profile & relationship CRUD + `ADR-007` isolation tests pass (`ADR-007`, `AC-XMOD-E`).

#### `US-PLT-04` — Private Two-Step S3 File Upload & Signed Download (`P0`)
- **Story ID:** `US-PLT-04` | **Epic ID:** `EP-PLT` | **Priority:** `P0`
- **User Role:** `institution_admin`, `lab_manager`, `faculty_member`, `industry_relations_officer`
- **User Story:** As an authorized institutional user, I want to upload and download PDFs, spreadsheets, and equipment photos securely via presigned URLs, so that private institutional documents stay protected from public URL exposure and oversized proxy transfers.
- **Functional Requirements:** Two-step `upload-url` → direct S3 `PUT` (`content-length-range` locked, `tenants/{tid}/...`) → `confirm` (size & magic-byte validation, triggers optional ClamAV / explicit `SKIPPED` vs `CLEAN` tracking) → short-lived (`60–300s`) `download-url` (`Content-Disposition: attachment`). Prohibits `.svg` and executables; enforces `max_storage_bytes`.
- **Acceptance Criteria:** **Given** storage within `max_storage_bytes` **When** requesting upload for a valid PDF, uploading directly to S3, and calling `confirm` **Then** `file_records.upload_status` becomes `AVAILABLE` and authorized `/download-url/` returns a 60–300s signed attachment URL.
- **Negative / Security Scenarios:** Uploading `.exe` renamed `.pdf` fails magic-byte check on confirm (`415 UNSUPPORTED_FILE_TYPE`); exceeding `max_storage_bytes` returns `403 QUOTA_EXCEEDED`; `QUARANTINED` files reject `/download-url/` (`403`/`404`); cross-tenant `file_record_id` returns `404`.
- **Dependencies:** API: `/api/v1/documents/upload-url/`, `/{id}/confirm/`, `/{id}/download-url/`; DB: `file_records`, `subscriptions`; FE: `FileUploader`.
- **Testing Requirements:** Magic-byte spoofing test, quota exhaustion integration test, S3 mock/MinIO integration test.
- **Dependencies (Story):** `US-TNT-01`, `US-BIL-02`.
- **Definition of Completion:** Presigned upload/confirm/download verified with `file_records` & `SECURITY_SPECIFICATION.md §16–19` (`SEC §16–19`, `BS §2.18`).

#### `US-PLT-05` — Immutable Audit Logs Inspection & Platform Support Tickets (`P0`)
- **Story ID:** `US-PLT-05` | **Epic ID:** `EP-PLT` | **Priority:** `P0` *(Proposed RBAC split `platform.support.manage` **REQUIRES SECURITY APPROVAL**)*
- **User Role:** `institution_owner`, `institution_admin`, `auditor`, `platform_super_admin`
- **User Story:** As an `auditor` or `institution_owner`, I want to inspect immutable activity audit logs and submit support requests, so that institutional governance changes are traceable and operational blockers reach platform support.
- **Functional Requirements:** Paginated cursor/page view of `audit_logs` (`/api/v1/organization/audit-logs/`, `organization.audit.view`); redact sensitive fields/tokens; DB `REVOKE UPDATE, DELETE` + trigger immutability; `support_tickets` triage on Control Plane (`/api/v1/platform/support-tickets/`).
- **Acceptance Criteria:** **Given** permission/asset/billing mutations **When** `auditor` filters `audit_logs` **Then** chronological redacted audit entries render; **When** any DB query attempts `UPDATE`/`DELETE` on `audit_logs` or `platform_audit_logs` **Then** PostgreSQL rejects mutation.
- **Negative / Security Scenarios:** `faculty_member` / `read_only_user` denied `audit_logs` (`403`); passwords, JWTs, or MFA secrets never appear in `audit_logs.changes`; platform logs stay unreachable from tenant connections.
- **Dependencies:** API: `/api/v1/organization/audit-logs/`, `/api/v1/platform/audit-logs/`, `/support-tickets/`; DB: `audit_logs`, `platform_audit_logs`, `support_tickets`; FE: `/organization/audit-logs/`, `/platform/support-tickets/`.
- **Testing Requirements:** Trigger immutability test, secret redaction test, permission denial test.
- **Dependencies (Story):** `US-PLT-01`, `US-AUT-04`.
- **Definition of Completion:** `audit_logs` immutability, secret redaction, and `AC-PLT-05` audit trail verified (`BS §2.20`, `API_SPEC §3.1–3.2`).

---

### Epic `EP-AUT` — Authentication & Governance

- **Epic ID:** `EP-AUT`
- **Name:** Authentication, Sessions & RBAC Governance
- **Business Objective:** Protect institutional access using invite-only onboarding, XSS-proof cookie sessions, rotating refresh families, mandatory admin MFA, and granular 15-role RBAC with `GRANT`/`DENY` overrides.
- **Scope:** Login/logout/reset, invite acceptance, cookie JWT + CSRF, refresh family reuse detection, session manager, TOTP MFA enroll/verify/reset, staff invitations, 15 seeded roles + custom roles + `GRANT`/`DENY` overrides + `ScopeResolver` (`P0`); post-MVP SAML/OIDC SSO & tenant-wide staff MFA enforcement (`P2`).
- **Dependencies:** `EP-PLT` (`users`, `tenants`, `memberships`), `EP-TNT` (RLS & session context).
- **Priority:** `P0` (`P2` SSO / All-staff MFA)
- **Acceptance Conditions:** Zero tokens in browser storage; stolen refresh token replay revokes token family; non-MFA owners/admins cannot enter tenant workspace; `DENY` beats role `GRANT`; unapproved JWT/TTL & proposed `.view` keys remain flagged **`REQUIRES SECURITY APPROVAL`**.

#### `US-AUT-01` — Invite-Only Onboarding & Account Activation (`P0`)
- **Story ID:** `US-AUT-01` | **Epic ID:** `EP-AUT` | **Priority:** `P0`
- **User Role:** `institution_admin`, `institution_owner`, Invited Staff User
- **User Story:** As an `institution_admin`, I want to invite staff by email with pre-assigned roles and campus/department scope so they activate accounts within our licensed seat cap without open public signup.
- **Functional Requirements:** `POST /api/v1/organization/invitations/` locks subscription row (`SELECT ... FOR UPDATE`), verifies active+invited seat count `< max_staff_users` (`ADR-003`), stores `SHA-256(256-bit token)` with 72h expiry, emails link `/accept-invite?token=...`. `GET /auth/invitations/verify/` checks token via `auth_lookup_invitation()`; `POST /auth/invitations/accept/` creates new user (Argon2id password) or links authenticated existing user's membership. Blocks inviting `student_portal_user` in MVP.
- **Acceptance Criteria:** **Given** seat headroom under `max_staff_users` **When** invitee completes `/accept-invite` with valid password **Then** `invitations.status → ACCEPTED`, `memberships.status → ACTIVE`, and audit log records activation.
- **Negative / Security Scenarios:** Concurrent invites exceeding `max_staff_users` return `403 QUOTA_EXCEEDED`; expired/revoked token returns `410 INVITATION_EXPIRED`; public `/register` does not exist; attempting to invite Student portal role returns `400`.
- **Dependencies:** API: `/api/v1/organization/invitations/`, `/api/v1/auth/invitations/verify/`, `/accept/`; DB: `invitations`, `users`, `memberships`, `subscriptions`; FE: `/organization/members/`, `/accept-invite`.
- **Testing Requirements:** Concurrent seat-cap race test, token expiry (`freezegun`), Playwright `Journey #2` & `#3`.
- **Dependencies (Story):** `US-PLT-01`, `US-BIL-02`.
- **Definition of Completion:** `AC-PLT-03` passes (`AUTH §1`, `AC-PLT-03`).

#### `US-AUT-02` — Secure Cookie JWT Login, CSRF, Refresh Rotation & Session Management (`P0`)
- **Story ID:** `US-AUT-02` | **Epic ID:** `EP-AUT` | **Priority:** `P0` *(JWT TTLs `15m`/`7d` & rate limits **`PROPOSED` — `REQUIRES SECURITY APPROVAL`**)*
- **User Role:** Authenticated Institutional Staff / `platform_super_admin`
- **User Story:** As an institutional user, I want to sign in securely with rotating `HttpOnly` cookie sessions, password reset, and active device inspection so my credentials and sessions cannot be stolen via XSS or reused silently.
- **Functional Requirements:** `POST /api/v1/auth/login/` verifies Argon2id password, sets `labops_access` (`HttpOnly; Secure; SameSite=Lax`), `labops_refresh` (`Path=/api/v1/auth/`), and `csrftoken`; requires `X-CSRFToken` on all unsafe methods. `POST /auth/refresh/` performs single-use rotation in `user_sessions` (`token_family_id`). Password reset (`POST /password-reset/request/` always `202`, `confirm/` revokes all sessions). `GET /auth/sessions/`, `DELETE /auth/sessions/{id}/`, `POST /auth/logout/`, `POST /auth/logout-all/`.
- **Acceptance Criteria:** **Given** active session cookies **When** refreshing via `POST /api/v1/auth/refresh/` **Then** `refresh_token_hash` rotates cleanly inside `token_family_id` and issues new cookies; **When** the superseded refresh token is replayed **Then** the whole `token_family_id` revokes immediately (`401 SESSION_REVOKED`) and cookies clear.
- **Negative / Security Scenarios:** Bad credentials return generic `401 INVALID_CREDENTIALS`; missing `X-CSRFToken` or untrusted `Origin` returns `403 CSRF_VALIDATION_FAILED`; brute-force >limit returns `429 RATE_LIMIT_EXCEEDED`; users with 0 active memberships get `403 TENANT_ACCESS_DENIED`.
- **Dependencies:** API: `/api/v1/auth/login/`, `/refresh/`, `/logout/`, `/logout-all/`, `/me/`, `/sessions/*`, `/password-reset/*`; DB: `users`, `user_sessions`; FE: `/login`, `/forgot-password`, `/reset-password`, `client.ts` single-flight refresh lock.
- **Testing Requirements:** Refresh reuse theft simulation, CSRF origin check, session revocation on password reset (`AUTH §2–8, §11, §13`, `AC-PLT-07`).
- **Dependencies (Story):** `US-PLT-01`, `US-AUT-01`.
- **Definition of Completion:** `AC-PLT-07` & `TESTING_STRATEGY §7` auth tests pass.

#### `US-AUT-03` — Mandatory TOTP MFA for Privileged Roles & Recovery (`P0`)
- **Story ID:** `US-AUT-03` | **Epic ID:** `EP-AUT` | **Priority:** `P0`
- **User Role:** `platform_super_admin`, `institution_owner`, `institution_admin`, `university_admin` *(optional for other staff in MVP)*
- **User Story:** As an `institution_owner` or `platform_super_admin`, I want TOTP authenticator MFA enforced at login with encrypted secrets and recovery backup codes, so that high-privilege accounts resist credential compromise.
- **Functional Requirements:** `POST /auth/mfa/enroll/` generates encrypted RFC 6238 TOTP secret (`MFA_ENCRYPTION_KEY`) + 10 single-use hashed backup codes (`mfa_recovery_hashes`). `POST /auth/mfa/verify/` completes enrollment/login challenge (`challenge_token` 5-min TTL, max `5 attempts / 5 min`). Admin MFA reset revokes all sessions and emits audit logs.
- **Acceptance Criteria:** **Given** a newly activated `institution_owner` or `institution_admin` without MFA **When** signing in **Then** workspace endpoints block access with `401/403 MFA_ENROLLMENT_REQUIRED` redirecting to `/mfa` until TOTP enrollment + verification succeed, setting `mfa: true` on Access JWT.
- **Negative / Security Scenarios:** Wrong TOTP >5 times in 5 min returns `429`; plain `faculty_member` proceeds without mandatory MFA in MVP; Platform Control Plane rejects valid super-admin session if JWT claim `mfa = false`.
- **Dependencies:** API: `/api/v1/auth/mfa/enroll/`, `/verify/`; DB: `users`, `user_sessions`, `audit_logs`, `platform_audit_logs`; FE: `/mfa`.
- **Testing Requirements:** MFA gate enforcement across roles, rate-limit lock, recovery backup code one-time invalidation (`AC-PLT-02`, `Journey #2`).
- **Dependencies (Story):** `US-AUT-02`.
- **Definition of Completion:** `AC-PLT-02` verified (`AUTH §10, §12`).

#### `US-AUT-04` — Role Management, Custom Roles, Overrides & Scoped Evaluation (`P0`)
- **Story ID:** `US-AUT-04` | **Epic ID:** `EP-AUT` | **Priority:** `P0` *(5 Proposed RBAC `.view`/support keys **`REQUIRES SECURITY APPROVAL`**)*
- **User Role:** `institution_owner`, `institution_admin`
- **User Story:** As an `institution_owner`, I want to assign predefined roles, create custom scoped roles, and apply direct `GRANT`/`DENY` membership overrides, so that every staff member's API and UI actions respect least privilege (`DENY` always wins).
- **Functional Requirements:** Manage custom roles (`GET / POST / PATCH / DELETE /api/v1/organization/roles/`), membership roles (`PATCH /organization/memberships/{id}/`), and direct overrides (`PUT /organization/memberships/{id}/overrides/`). Enforce `(Role Grants ∪ GRANT) \ DENY` + `ScopeResolver` (`TENANT`, `CAMPUS`, `DEPARTMENT`, `OWNED_ONLY`), increment `memberships.permission_version` to invalidate Redis `perm:m:{mid}:v{ver}`, protect sole active `institution_owner`, and block deletion of `is_system_role = true` or in-use roles.
- **Acceptance Criteria:** **Given** a custom role granting `labops.assets.view` **When** an explicit `DENY` override is set on a membership **Then** `DENY` overrides the role grant (`403 PERMISSION_DENIED`), `permission_version` increments, Redis cache clears immediately, and `audit_logs` records the change.
- **Negative / Security Scenarios:** Assigning `platform.*` permission inside tenant role fails `403`; deactivating/suspending sole `institution_owner` returns `409`; suspending membership immediately revokes active sessions.
- **Dependencies:** API: `/api/v1/organization/roles/`, `/memberships/*`, `/overrides/`; DB: `permissions`, `roles`, `role_permissions`, `memberships`, `membership_roles`, `membership_permissions`, `audit_logs`; FE: `/organization/roles/`, `/organization/members/`.
- **Testing Requirements:** Full role × endpoint matrix test, `DENY` precedence test, `permission_version` cache invalidation test (`AC-PLT-05`, `BS §2.4–2.5`).
- **Dependencies (Story):** `US-PLT-02`, `US-AUT-01`, `US-SEC-01`.
- **Definition of Completion:** `AC-PLT-05` passes across all 15 roles.

#### `US-AUT-05` — Institutional SSO (SAML / OIDC) & Tenant-Wide Mandatory MFA (`P2`)
- **Story ID:** `US-AUT-05` | **Epic ID:** `EP-AUT` | **Priority:** `P2` *(Future Scope — `Master PRD Sec 13.1`, `ADR-004`)*
- **User Role:** `institution_owner`
- **User Story:** As an `institution_owner`, I want to enable Google Workspace, Microsoft Entra ID, or institutional SAML/OIDC SSO and enforce mandatory MFA for all staff, so that enterprise universities align with campus identity standards post-MVP.
- **Functional Requirements:** Per-tenant `require_mfa_all_staff` toggle + OIDC/SAML identity broker preserving tenant membership verification (no open unauthorized auto-join without domain/membership policy).
- **Acceptance Criteria:** *(Deferred `P2` — planned post-MVP Wave 1+ after built-in auth stabilization.)*
- **Negative / Security Scenarios:** IdP assertion for user lacking active tenant membership denied (`403`).
- **Dependencies:** `US-AUT-02`, `US-AUT-03`.
- **Testing Requirements:** Deferred `P2` OIDC assertion & tenant binding tests.
- **Dependencies (Story):** `US-AUT-04`.
- **Definition of Completion:** Excluded from MVP `P0`; clean interface hooks documented only (`Master PRD Sec 13.1`, `AUTH §10`).

---

### Epic `EP-TNT` — Multi-Tenancy & Isolation

- **Epic ID:** `EP-TNT`
- **Name:** Multi-Tenancy & Defense-in-Depth Isolation
- **Business Objective:** Prevent cross-tenant data exposure mathematically via server-signed tenant claims, PostgreSQL `FORCE ROW LEVEL SECURITY`, PgBouncer-safe `SET LOCAL`, composite FKs, and atomic tenant switching.
- **Scope:** Transaction-local RLS policies across Tier 2/3 tables, `TenantScopedManager`, composite FK integrity, server-side `switch-tenant`, isolated Redis cache keys, and automated cross-tenant isolation testing.
- **Dependencies:** `EP-PLT`, `EP-AUT`.
- **Priority:** `P0`
- **Acceptance Conditions:** Unset `app.current_tenant_id` fails closed under `labops_app`; sequential pooled requests show zero session bleed; switching tenant clears client cache and issues fresh signed cookies.

#### `US-TNT-01` — Fail-Closed PostgreSQL `FORCE RLS` & Transaction-Local `SET LOCAL` Context (`P0`)
- **Story ID:** `US-TNT-01` | **Epic ID:** `EP-TNT` | **Priority:** `P0`
- **User Role:** System / Platform Engineering (`labops_app` Runtime Role)
- **User Story:** As a system architect, I want every tenant-scoped request and worker task to bind `app.current_tenant_id` strictly inside a PostgreSQL transaction under a non-`BYPASSRLS` role, so that no missing ORM `.filter()` can ever leak another institution's records.
- **Functional Requirements:** Middleware verifies JWT `tid` & active membership, opens transaction, runs `SELECT set_config('app.current_tenant_id', %s, true)`, and restricts `labops_app` via `ENABLE` + `FORCE ROW LEVEL SECURITY` checking `NULLIF(current_setting('app.current_tenant_id', true), '')::uuid`. `CONN_MAX_AGE = 0` for PgBouncer transaction mode.
- **Acceptance Criteria:** **Given** a connection running as `labops_app` (`rolbypassrls = false`) **When** querying any Tier 2/3 table without calling `set_config` **Then** `SELECT` returns 0 rows and `INSERT` fails with PG RLS violation (`42501`); **When** consecutive Tenant A and Tenant B requests reuse the same PgBouncer connection **Then** zero Tenant A context persists.
- **Negative / Security Scenarios:** Sending `X-Tenant-ID: <TenantB>` header, `?tenant_id=`, or `tenant_id` in JSON body is ignored/rejected; external HTTP/S3 calls prohibited inside open transactions.
- **Dependencies:** API: Middleware & `tenant_context(tid)`; DB: PostgreSQL 16 + `labops_app` + Tier 2/3 RLS DDL; FE: N/A.
- **Testing Requirements:** Mandatory real-PG-16 isolation suite & PgBouncer bleed test (`TESTING_STRATEGY §4.1`).
- **Dependencies (Story):** `US-PLT-01`, `US-AUT-02`.
- **Definition of Completion:** 100% of Tier 2/3 tables pass unset-context, cross-tenant read/write/FK tests (`MULTI_TENANCY §6–13`, `TESTING_STRATEGY §4`).

#### `US-TNT-02` — Multi-Tenant Server-Side Workspace Switching (`P0`)
- **Story ID:** `US-TNT-02` | **Epic ID:** `EP-TNT` | **Priority:** `P0`
- **User Role:** Multi-Tenant Staff Member
- **User Story:** As a faculty member or administrator belonging to two institutions, I want to switch active institutional workspaces seamlessly, so that I operate safely in one institution at a time without data cross-contamination.
- **Functional Requirements:** `GET /api/v1/auth/memberships/` lists active memberships across non-terminated tenants (`auth_get_user_memberships`); `POST /api/v1/auth/switch-tenant/` validates active membership & non-suspended/terminated tenant, rotates refresh token in `user_sessions`, updates signed cookies (`tid`, `mid`), and frontend calls `queryClient.clear()` + `router.refresh()`.
- **Acceptance Criteria:** **Given** active memberships in Tenant A and Tenant B **When** calling `POST /api/v1/auth/switch-tenant/` with Tenant B **Then** server rotates `HttpOnly` cookies bound to `tid = Tenant B`, clears client query cache, and subsequent requests return Tenant B data only.
- **Negative / Security Scenarios:** Switching to a `tenant_id` without active membership returns `403 TENANT_ACCESS_DENIED`; switching to a `SUSPENDED` tenant returns `403 TENANT_SUSPENDED`; querying Tenant A UUID afterward yields `404`.
- **Dependencies:** API: `GET /api/v1/auth/memberships/`, `POST /api/v1/auth/switch-tenant/`; DB: `memberships`, `tenants`, `user_sessions`; FE: `WorkspaceSwitcher` in `(platform)/layout.tsx`.
- **Testing Requirements:** Cross-tenant switch test, cache-clear assertion (`AC-PLT-06`, Playwright `Journey #4`).
- **Dependencies (Story):** `US-AUT-02`, `US-TNT-01`.
- **Definition of Completion:** `AC-PLT-06` & `Journey #4` verified cleanly (`ADR-004`, `AC-PLT-06`).

---

### Epic `EP-LAB` — LabOps (Laboratory & Physical Asset Operations)

- **Epic ID:** `EP-LAB`
- **Name:** LabOps — Laboratory Operations Management
- **Business Objective:** Digitize institutional laboratories, equipment registries, QR workflows, maintenance, calibration, atomic consumable stock, suppliers/purchases, non-overlapping bookings, and spreadsheet bulk onboarding.
- **Scope:** All 25 LabOps tables, `/api/v1/labops/*`, `/q/[qrIdentifier]` mobile workflow, Phase-4 basic operational LabOps dashboard (`GET /api/v1/labops/dashboard/`, `11` cards per `LABOPS_SPECIFICATION.md §3.8` / `GOV-037`), `P0` capabilities (`US-LAB-01`–`09`), plus `P1`/`P2` (`US-LAB-10` covering `PSC-01`, `PSC-02`, stock transfer types). *(Minimal foundational `researchops.ResearchProject` model/RLS/read selector lands in Phase 4 per `GOV-036` solely for composite FKs.)*
- **Dependencies:** `EP-PLT`, `EP-AUT`, `EP-TNT`, `EP-BIL`, `EP-NTF`.
- **Priority:** `P0` (`P1`/`P2` flagged cleanly)
- **Acceptance Conditions:** `AC-LAB-01` through `AC-LAB-10` (Phase-4 basic dashboard scope per `GOV-037`) pass in real PostgreSQL CI; `FOLLOW_LAB_LOCK` is the **`APPROVED` (`GOV-009`)** default w/ permitted per-resource `EXCLUSIVE_INDEPENDENT` override.

#### `US-LAB-01` — Laboratory & Category Management (`P0`)
- **Story ID:** `US-LAB-01` | **Epic ID:** `EP-LAB` | **Priority:** `P0`
- **User Role:** `lab_manager`, `department_head`, `institution_admin`
- **User Story:** As a `lab_manager`, I want to register laboratories and equipment categories linked cleanly to campus departments within our subscription cap, so that every lab asset and booking maps to an authoritative room.
- **Functional Requirements:** CRUD on `laboratory_types`, `laboratories` (`max_laboratories` quota, `incharge_membership_id`, `is_bookable`, configurable `lock_contained_assets`, composite dept/campus FK), and `asset_categories` (self-parent `CHECK parent_id <> id`). Archival via `status = INACTIVE`.
- **Acceptance Criteria:** **Given** active department and quota headroom **When** `lab_manager` creates a lab with `code` and `incharge_membership_id` **Then** lab persists under `tenant_id` with composite department FK and `201` response.
- **Negative / Security Scenarios:** Duplicate `(tenant_id, campus_id, code)` → `409`; exceeding `max_laboratories` → `403 QUOTA_EXCEEDED`; cross-campus department mismatch → `400`/`404`.
- **Dependencies:** API: `/api/v1/labops/laboratory-types/`, `/laboratories/`, `/asset-categories/`; DB: `laboratory_types`, `laboratories`, `asset_categories`; FE: `/labops/laboratories/`.
- **Testing Requirements:** Quota check, composite FK violation, Playwright `Journey #6` (`AC-LAB-01`).
- **Dependencies (Story):** `US-PLT-02`, `US-BIL-02`.
- **Definition of Completion:** `AC-LAB-01` passes.

#### `US-LAB-02` — Asset Registration, Opaque QR Identification & Mobile Lookup (`P0`)
- **Story ID:** `US-LAB-02` | **Epic ID:** `EP-LAB` | **Priority:** `P0`
- **User Role:** `lab_manager`, `lab_technician`, `faculty_member`
- **User Story:** As a `lab_manager`, I want each asset to receive a server-generated unguessable QR identifier returning authorized equipment details on mobile scan, so that staff identify physical assets fast without exposing public records.
- **Functional Requirements:** `POST /api/v1/labops/assets/` enforces `max_assets` (`GOV-003` sub-decision **`APPROVED` `2026-12-01`**: non-retired count excluding `operational_status IN ('DECOMMISSIONED', 'DISPOSED')` while preserving retired records permanently; numeric tier limits remain `PENDING`), derives `campus_id`/`department_id` from `laboratory_id`, stores `purchase_cost_paise` (`BIGINT`), generates 128-bit+ `qr_identifier`, writes initial `asset_status_history`. `GET /api/v1/labops/assets/{id}/qr/` renders PNG/SVG QR label; `GET /api/v1/labops/assets/qr/{qr_identifier}/` & Next.js `/q/[qrIdentifier]` resolve strictly behind auth + RLS + `labops.assets.view`.
- **Acceptance Criteria:** **Given** an active asset with `qr_identifier` **When** an authorized tenant user scans `/q/{qr_identifier}` on mobile (`390x844`) **Then** asset metadata, maintenance action, and authorized tabs load via authenticated session.
- **Negative / Security Scenarios:** Unauthenticated scan of `/q/{qr_identifier}` redirects cleanly to `/login?next=/q/{qr_identifier}` with zero asset details leaked; cross-tenant QR scan returns `404 RESOURCE_NOT_FOUND`.
- **Dependencies:** API: `/api/v1/labops/assets/`, `/{id}/qr/`, `/qr/{qr_identifier}/`, `/{id}/documents/`; DB: `assets`, `asset_status_history`, `asset_documents`; FE: `/labops/assets/`, `/labops/scan/`, `/q/[qrIdentifier]`.
- **Testing Requirements:** QR auth/cross-tenant secrecy tests, Playwright `Journey #7` & `#8` (`AC-LAB-02`).
- **Dependencies (Story):** `US-LAB-01`, `US-PLT-04`.
- **Definition of Completion:** `AC-LAB-02` & security QR scenario pass.

#### `US-LAB-03` — Asset Assignments, Transfers & Protected Lifecycle Transitions (`P0`)
- **Story ID:** `US-LAB-03` | **Epic ID:** `EP-LAB` | **Priority:** `P0`
- **User Role:** `lab_manager`, `department_head`
- **User Story:** As a `lab_manager`, I want to assign custodians, transfer assets between laboratories atomically, and retire assets (`DECOMMISSIONED`/`DISPOSED`) while blocking accidental deletion once history exists, so that audit and repair records remain intact.
- **Functional Requirements:** Custodian assignment (`uq_asset_active_custodian`), atomic inter-lab transfer (`asset_transfers` + derived `campus_id`/`department_id` update + `outbox_events`), controlled lifecycle transitions writing immutable `asset_status_history`. `DELETE /assets/{id}/` allowed ONLY when zero operational history exists (`409 ASSET_HAS_OPERATIONAL_HISTORY`, `ADR-011`).
- **Acceptance Criteria:** **Given** an `ACTIVE` asset with maintenance history **When** transferring to Lab B **Then** `asset_transfers` and `assets.laboratory_id` commit atomically; **When** `DELETE` is called **Then** API returns `409 ASSET_HAS_OPERATIONAL_HISTORY`; **When** setting `DECOMMISSIONED` **Then** `asset_status_history` appends and asset becomes non-bookable.
- **Negative / Security Scenarios:** Assigning two active custodians fails `uq_asset_active_custodian`; transferring to `from_laboratory_id == to_laboratory_id` fails PG `CHECK`; transferring to another tenant's lab fails `404`.
- **Dependencies:** API: `/api/v1/labops/assets/{id}/assignments/`, `/transfer/`, `/status/`, `DELETE /assets/{id}/`, `/history/`; DB: `assets`, `asset_assignments`, `asset_transfers`, `asset_status_history`; FE: `/labops/assets/[id]`.
- **Testing Requirements:** Delete block with history vs draft delete tests (`AC-LAB-03`).
- **Dependencies (Story):** `US-LAB-02`.
- **Definition of Completion:** `AC-LAB-03` & `ADR-011` delete guard pass.

#### `US-LAB-04` — Corrective Maintenance Workflow & Repair Expenses (`P0`)
- **Story ID:** `US-LAB-04` | **Epic ID:** `EP-LAB` | **Priority:** `P0` *(`GOV-015` proposed `labops.maintenance.view` **`REQUIRES SECURITY APPROVAL`**; runtime `GET` falls back to `labops.assets.view` / `labops.maintenance.*` behind `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`)*
- **User Role:** `faculty_member`, `lab_manager`, `lab_technician`
- **User Story:** As a `lab_manager`, I want staff to report equipment faults, assign technicians, record repair worklogs and expenses in paise, and close verified repairs, so that downtime and repair spend stay accountable.
- **Functional Requirements:** State machine `OPEN → IN_REVIEW | ASSIGNED | CANCELLED`, `ASSIGNED → IN_PROGRESS | WAITING_PARTS | CANCELLED`, `IN_PROGRESS ↔ WAITING_PARTS → RESOLVED`, `RESOLVED → CLOSED | IN_PROGRESS` (`MNT-YYYY-NNNN`). Max 1 current `maintenance_assignments` (`uq_maint_current_tech`). Closing requires `>= 1` `maintenance_records` (unless cancelled). Emits `labops.maintenance.reported`, `.assigned`, `.closed`.
- **Acceptance Criteria:** **Given** an `OPEN` fault ticket **When** `lab_manager` assigns `lab_technician`, tech logs worklog + `repair_cost_paise` (`maintenance_records`) + transitions to `RESOLVED`, and `lab_manager` verifies & sets `CLOSED` **Then** status history and expenses persist and alerts dispatch.
- **Negative / Security Scenarios:** Closing with 0 worklogs returns `400 VALIDATION_ERROR`; `lab_technician` closing ticket without `.close` permission returns `403`.
- **Dependencies:** API: `/api/v1/labops/maintenance/*`; DB: `maintenance_tickets`, `maintenance_assignments`, `maintenance_records`, `maintenance_attachments`; FE: `/labops/maintenance/`.
- **Testing Requirements:** State transition matrix, single active tech unique index, Playwright `Journey #10` (`AC-LAB-04`).
- **Dependencies (Story):** `US-LAB-02`, `US-NTF-01`.
- **Definition of Completion:** `AC-LAB-04` passes.

#### `US-LAB-05` — Equipment Calibration Records & Beat Alerts (`P0`)
- **Story ID:** `US-LAB-05` | **Epic ID:** `EP-LAB` | **Priority:** `P0` *(`GOV-015` proposed `labops.calibration.view` **`REQUIRES SECURITY APPROVAL`**; runtime `GET` falls back to `labops.assets.view` / `labops.calibration.manage` behind `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`)*
- **User Role:** `lab_manager`, `lab_technician`
- **User Story:** As a `lab_manager`, I want to maintain calibration providers, append immutable calibration records with PDF certificates, and receive automated due/overdue reminders, so that lab precision instruments stay tracked operationally without losing historical certificates.
- **Functional Requirements:** CRUD on `calibration_providers`; append-only `calibration_records` (`SELECT ... FOR UPDATE` flips prior `is_latest` cleanly via `uq_calib_latest`), optional `file_record_id` certificate PDF, daily Celery Beat checks (`30d`, `7d` `due_soon`, and `overdue`) with `dedup_key` anti-spam alerts. Preserves non-certification disclaimer.
- **Acceptance Criteria:** **Given** a calibrated asset with `next_due_date` 7 days out **When** logging calibration + PDF cert **Then** prior `is_latest` clears, new `is_latest = true`, and Beat emits deduplicated `labops.calibration.due_soon` once per window.
- **Negative / Security Scenarios:** `next_due_date < calibrated_at` fails `400`; `UPDATE`/`DELETE` on historical `calibration_records` blocked.
- **Dependencies:** API: `/api/v1/labops/calibration-providers/`, `/calibration/`, `/calibration/alerts/`; DB: `calibration_providers`, `calibration_records`; FE: `/labops/calibration/`.
- **Testing Requirements:** `is_latest` concurrency flip, `freezegun` Beat alert dedup (`AC-LAB-05`).
- **Dependencies (Story):** `US-LAB-02`, `US-PLT-04`, `US-NTF-02`.
- **Definition of Completion:** `AC-LAB-05` passes.

#### `US-LAB-06` — Consumable Catalog, Suppliers, Purchases & Atomic Stock Ledger (`P0`)
- **Story ID:** `US-LAB-06` | **Epic ID:** `EP-LAB` | **Priority:** `P0`
- **User Role:** `inventory_manager`, `lab_manager`, `lab_technician`
- **User Story:** As an `inventory_manager`, I want to manage consumables, storage locations, suppliers, purchase records, atomic receipts/issues (`NUMERIC(14,3)`), and approval-gated stock adjustments, so that inventory balances never drift or go negative under concurrent requests.
- **Functional Requirements:** Catalog (`inventory_categories`, `consumables`, `inventory_locations`), `suppliers`, `purchase_records` (`total_cost_paise >= 0`, `quantity > 0`), atomic `stock_transactions` (`SELECT ... FOR UPDATE` on `inventory_balances`, `Idempotency-Key` support, optional `research_project_id`), immutable trigger + `REVOKE UPDATE, DELETE` on `stock_transactions`, low-stock outbox alert (`<= minimum_threshold`), `stock_adjustments` (`PENDING → APPROVED | REJECTED`).
- **Acceptance Criteria:** **Given** `20.000` units and `minimum_threshold = 5.000` **When** issuing `-16.000` units **Then** `inventory_balances` updates atomically to `4.000`, `stock_transactions` appends `balance_after = 4.000`, and `labops.inventory.low_stock` fires; **When** `10` concurrent threads issue `-5.000` units against `20.000` **Then** exactly 4 succeed and 6 fail with `409 INSUFFICIENT_STOCK`.
- **Negative / Security Scenarios:** `UPDATE`/`DELETE` on `stock_transactions` blocked by DB privilege & trigger; `lab_technician` approving `stock_adjustments` fails `403`; duplicate `Idempotency-Key` replays cached `201`.
- **Dependencies:** API: `/api/v1/labops/inventory-categories/`, `/inventory-locations/`, `/consumables/`, `/stock-transactions/`, `/stock-adjustments/*`, `/suppliers/`, `/purchase-records/`; DB: `inventory_*`, `stock_*`, `suppliers`, `purchase_records`; FE: `/labops/inventory/`, `/suppliers/`.
- **Testing Requirements:** 10-thread contention test, ledger immutability test, idempotency replay test, Playwright `Journey #11` (`AC-LAB-06`, `AC-LAB-07`).
- **Dependencies (Story):** `US-LAB-01`, `US-NTF-01`.
- **Definition of Completion:** `AC-LAB-06`, `AC-LAB-07`, and `TESTING_STRATEGY §6` concurrency suite pass.

#### `US-LAB-07` — Resource & Laboratory Bookings with PostgreSQL Overlap Exclusion (`P0`)
- **Story ID:** `US-LAB-07` | **Epic ID:** `EP-LAB` | **Priority:** `P0` *(`FOLLOW_LAB_LOCK` default **`APPROVED`** per `GOV-009` `2026-11-27` w/ `EXCLUSIVE_INDEPENDENT` override; `GOV-015` proposed `labops.bookings.view` **`REQUIRES SECURITY APPROVAL`** — runtime `GET` falls back to `labops.laboratories.view` / `labops.assets.view` / `labops.bookings.*`)*
- **User Role:** `faculty_member`, `lab_manager`, `department_head`
- **User Story:** As a `faculty_member` or `lab_manager`, I want to request and approve exclusive laboratory room or equipment bookings with DB-level overlap prevention, so that two approved sessions never double-book the same lab or asset.
- **Functional Requirements:** Mutually exclusive target `CHECK` (`LABORATORY` XOR `ASSET`), `TSTZRANGE` `[starts_at, ends_at)`, `PENDING` overlap permitted, `APPROVED`/`CHECKED_IN` protected by PostgreSQL `btree_gist` `EXCLUDE USING gist` mapping `ExclusionViolation` to `409 BOOKING_CONFLICT`, optional `research_project_id` link, parameterized `FOLLOW_LAB_LOCK` vs `EXCLUSIVE_INDEPENDENT` service lock check, `booking_approvals` audit, check-in/complete/cancel transitions.
- **Acceptance Criteria:** **Given** an `APPROVED` booking `[10:00, 12:00)` on Asset X **When** two concurrent threads approve overlapping `[11:00, 13:00)` bookings **Then** strictly 1 returns `200` and 1 returns `409 BOOKING_CONFLICT`.
- **Negative / Security Scenarios:** Setting both `laboratory_id` and `asset_id` fails PG `CHECK` (`400`); approving booking on `UNDER_MAINTENANCE` asset fails (`400`/`409`); requester cannot self-approve without `.approve`.
- **Dependencies:** API: `/api/v1/labops/bookings/*`; DB: `bookings`, `booking_approvals` + `btree_gist`; FE: `/labops/bookings/`.
- **Testing Requirements:** Parallel approval race test, parameterized `FOLLOW_LAB_LOCK` tests, Playwright `Journey #9` (`AC-LAB-08`).
- **Dependencies (Story):** `US-LAB-02`, `US-NTF-01`.
- **Definition of Completion:** `AC-LAB-08` & `TESTING_STRATEGY §5` pass.

#### `US-LAB-08` — Bulk CSV/Excel Asset Import (`ADR-012`) (`P0`)
- **Story ID:** `US-LAB-08` | **Epic ID:** `EP-LAB` | **Priority:** `P0`
- **User Role:** `lab_manager`, `institution_admin`
- **User Story:** As a `lab_manager`, I want to upload a standardized `.csv`/`.xlsx` spreadsheet of laboratory equipment, review a dry-run row validation preview, and commit valid rows into assets with QR identifiers, so that we can onboard >=80% of institutional equipment during pilot launch rapidly.
- **Functional Requirements:** `POST /api/v1/labops/assets/imports/` (`Idempotency-Key`), async Celery `imports_exports` parser validating headers, composite lab/category lookups, duplicate `asset_code`s, and total `max_assets` headroom (`PREVIEW_READY`), sanitized downloadable error CSV (`= + - @ \t \r` escaped), explicit `POST /.../confirm/` batch commit + QR generation + `labops.import.completed` outbox event.
- **Acceptance Criteria:** **Given** a 200-row `.xlsx` with 195 valid rows and 5 invalid lab codes **When** dry-run completes **Then** `import_jobs` shows `PREVIEW_READY` with 195 valid, 5 invalid, and sanitized error CSV; **When** confirmed (within `max_assets`) **Then** 195 assets commit atomically with unique `qr_identifier`s.
- **Negative / Security Scenarios:** Formula strings (`=CMD()`) neutralized in error CSV; batch exceeding `max_assets` rejects (`403 QUOTA_EXCEEDED`); cross-tenant lab code fails row validation.
- **Dependencies:** API: `/api/v1/labops/assets/imports/*`; DB: `import_jobs`, `assets`, `asset_status_history`, `file_records`; FE: `/labops/assets/import/`.
- **Testing Requirements:** Formula injection test, quota rejection test, 1,000-row SLA benchmark (`PERFORMANCE_REQUIREMENTS §2`), Playwright `Journey #12` (`AC-LAB-09`).
- **Dependencies (Story):** `US-LAB-02`, `US-PLT-04`, `US-NTF-01`.
- **Definition of Completion:** `AC-LAB-09` passes.

#### `US-LAB-09` — LabOps Post-Launch Extensions (`PSC-01`, `PSC-02`, Inter-Location Transfers) (`P1`/`P2`)
- **Story ID:** `US-LAB-09` | **Epic ID:** `EP-LAB` | **Priority:** `P1` (`PSC-01`, `PSC-02` `ticket_type`, `TRANSFER_IN`/`OUT`) / `P2` (`preventive_maintenance_schedules`)
- **User Role:** `lab_manager`
- **User Story:** As a `lab_manager`, I want lab-level SOP document attachments, paired inter-location consumable transfers, and preventive maintenance scheduling post-launch, so that mature lab programs track compliance SOPs and recurring servicing cleanly.
- **Functional Requirements:** Strictly **blocked** from P0: requires schema approval & migrations for **`PSC-01`** (`laboratory_documents`) and **`PSC-02`** (`ticket_type` + Wave 2 `preventive_maintenance_schedules`). (`TRANSFER_IN`/`OUT` uses existing `stock_transactions` schema in `P1`.)
- **Acceptance Criteria:** *(Deferred `P1`/`P2` — implement only after P0 pilot completion and PO approval of `PSC-01` & `PSC-02`.)*
- **Negative / Security Scenarios:** Cross-tenant/lab document isolation & paired zero-sum transfer atomicity.
- **Dependencies:** API: `/laboratories/{id}/documents/` (`PSC-01`), `/labops/pm-schedules/` (`PSC-02`); DB: `laboratory_documents`, `preventive_maintenance_schedules`.
- **Testing Requirements:** Deferred post-MVP schema/integration suite.
- **Dependencies (Story):** `US-LAB-01`, `US-LAB-04`, `US-LAB-06`.
- **Definition of Completion:** Documented backlog item; **`REQUIRES PRODUCT OWNER APPROVAL`** before migration.

---

### Epic `EP-RES` — ResearchOps (Research, Student Projects & Innovation)

- **Epic ID:** `EP-RES`
- **Name:** ResearchOps — Research & Innovation Management
- **Business Objective:** Centralize faculty research profiles, zero-seat student participant profiles, unified research/student/innovation projects, guide assignments, milestones, grant expenditure tracking, verified publications/patents, and prototype tracking.
- **Scope:** All 15 ResearchOps tables, `/api/v1/researchops/*`, `P0` features (`US-RES-01`–`05`), plus `P1`/`P2` (`US-RES-06`: student CSV import, `PSC-03`–`05`, Wave 3 `grant_applications`).
- **Dependencies:** `EP-PLT`, `EP-AUT`, `EP-TNT`, `EP-BIL`, `EP-NTF`.
- **Priority:** `P0` (`P1`/`P2` separated)
- **Acceptance Conditions:** `AC-RES-01` through `AC-RES-07` pass; `student_profiles` consume `0` `max_staff_users` seats.

#### `US-RES-01` — Faculty & Minimized Student Participant Profiles (`P0`)
- **Story ID:** `US-RES-01` | **Epic ID:** `EP-RES` | **Priority:** `P0`
- **User Role:** `faculty_member`, `research_coordinator`, `department_head`, `placement_officer`
- **User Story:** As a `research_coordinator`, I want to manage `faculty_profiles` and institution-managed `student_profiles` without issuing student logins, so that students participate in projects and internships without consuming licensed staff seats (`ADR-003`).
- **Functional Requirements:** `1:1` `faculty_profiles` per tenant membership (ORCID/Scopus/Scholar, audit diff logging, `faculty_member` self-only create/edit unless oversight `.approve`); scoped candidate picker `GET /api/v1/researchops/members/` (`Gate #2`, minimum staff fields, no admin org-perm dependency); minimized `student_profiles` (`roll_number`, name, program, semester, graduation year, status — **zero** Aadhaar/address/DOB/bank fields, **API serializers reject `email`/`phone` (`400`) until `GOV-024` legal review completes** and exclude contacts from responses/search/logs/audit/notifications/UI per `PO-M57-03` + `Gate #1`, `OWNED_ONLY` enforces `scope.campus_ids`/`scope.department_ids` per `Gate #4`, no `DELETE` per `PO-M57-04`, `membership_id = NULL`, `counts = 0` against `max_staff_users`).
- **Acceptance Criteria:** **Given** a tenant at `max_staff_users` capacity **When** creating `student_profiles` rows without `email`/`phone` **Then** creation succeeds (`201`), zero `users` rows are created, `max_staff_users` usage stays unchanged, and response JSON omits `email`/`phone`; non-admin ResearchOps users retrieve scoped candidates via `/members/` cleanly (`200`).
- **Negative / Security Scenarios:** Supplying `email` or `phone` on `POST`/`PATCH /student-profiles/` returns `400 VALIDATION_ERROR`; duplicate case-insensitive `roll_number` in tenant returns `409`; unrelated roles blocked from unauthorized student PII or `/members/` (`403`); self-updating only own `faculty_profiles` enforced (`403` on non-self `faculty_member`); `OWNED_ONLY` foreign campus/department placement blocked (`403`); `DELETE /student-profiles/*` returns `405`.
- **Dependencies:** API: `/api/v1/researchops/faculty-profiles/`, `/student-profiles/`, `/members/`; DB: `faculty_profiles`, `student_profiles`, `memberships`; FE: `/researchops/faculty/`, `/researchops/students/`.
- **Testing Requirements:** Zero-seat consumption verification, PII minimization review (`AC-RES-01`).
- **Dependencies (Story):** `US-PLT-02`, `US-AUT-04`.
- **Definition of Completion:** `AC-RES-01` passes (`ADR-003`, `ADR-008`).

#### `US-RES-02` — Unified Research, Student & Innovation Projects (`ADR-008`) (`P0`)
- **Story ID:** `US-RES-02` | **Epic ID:** `EP-RES` | **Priority:** `P0` *(Quota & lifecycle policy **`APPROVED` `GOV-004` `2026-11-27` & `2026-12-29` [`G4-Q1`–`Q3`, `G4-Q6`–`Q7`]**: `FACULTY_RESEARCH` → `max_research_projects`, `STUDENT_PROJECT` → `max_student_projects`, `INNOVATION` → dedicated `max_innovation_projects`, uniform `{DRAFT, CANCELLED, REJECTED}` exemption; `G4-Q4` numeric tier caps & `G4-Q5` commercial packaging remain **`PENDING`**)*
- **User Role:** `faculty_member`, `department_head`, `research_coordinator`
- **User Story:** As a `faculty_member` or `research_coordinator`, I want a unified project lifecycle supporting `FACULTY_RESEARCH`, `STUDENT_PROJECT`, and `INNOVATION` (with TRL 1–9 metadata), so that every academic project shares approvals, milestones, teams, and lab integrations cleanly.
- **Functional Requirements:** State flow (`DRAFT → PROPOSED → UNDER_REVIEW → APPROVED → IN_PROGRESS → ON_HOLD → COMPLETED`, preserving `REJECTED`/`CANCELLED` paths) logging immutable `project_status_history`; checks `GOV-004` project-type-specific quotas (`max_research_projects`, `max_student_projects`, dedicated `max_innovation_projects` per `G4-Q1`–`Q3`/`G4-Q7` on non-exempt transition — merged in `P7.2` `PR #36` `12d1da53` & `P7.4` `PR #38`/`#37` on `main` `a2ff0a96`, subject to pre-rollout staging `G4-Q7` `--verify-only` backfill gate); `1:1` `innovation_projects` (`trl_level` `1–9`, `incubation_stage`); enforces peer-PI & `COMPLETED` structural immutability (`Gate #4`: unauthorized peer PI reassignment blocked `403`; structural fields locked on `COMPLETED` `409` while preserving authorized audited `outcome_summary` updates).
- **Acceptance Criteria:** **Given** a department within quota **When** creating a `FACULTY_RESEARCH`, `STUDENT_PROJECT`, or `INNOVATION` project (`P7.2` `PR #36` unlocks full `INNOVATION` lifecycle under `max_innovation_projects` on `main` `a2ff0a96`) and transitioning `PROPOSED → APPROVED → IN_PROGRESS → COMPLETED` (then updating `outcome_summary` as PI/approver) **Then** `research_projects`, `innovation_projects`, `project_status_history`, `audit_logs`, and outbox `researchops.project.created`/`.status_changed` persist cleanly.
- **Negative / Security Scenarios:** Peer PI hijack or peer mutation returns `403`; editing structural fields on `COMPLETED` project returns `409`; invalid status skip (`DRAFT → COMPLETED`) returns `409 INVALID_STATE_TRANSITION`; `trl_level` outside `1..9` fails `400`; `UPDATE`/`DELETE` on `project_status_history` blocked by PostgreSQL trigger.
- **Dependencies:** API: `/api/v1/researchops/projects/*`; DB: `research_projects`, `innovation_projects`, `project_status_history`, `project_documents`; FE: `/researchops/projects/*`.
- **Testing Requirements:** State-machine transition matrix, quota check, Playwright `Journey #13` (`AC-RES-02`).
- **Dependencies (Story):** `US-RES-01`, `US-PLT-04`, `US-BIL-02`.
- **Definition of Completion:** `AC-RES-02` passes.

#### `US-RES-03` — Project Team, Guide Allocation & Milestones (`P0`)
- **Story ID:** `US-RES-03` | **Epic ID:** `EP-RES` | **Priority:** `P0`
- **User Role:** `department_head`, `research_coordinator`, `faculty_member`
- **User Story:** As a `department_head`, I want to assign faculty guides (`PRIMARY_GUIDE`/`CO_GUIDE`), combine staff and student team members safely, and track milestones with automated overdue alerts, so that research and capstone supervision stays on schedule.
- **Functional Requirements:** `project_guides` assignment (`researchops.project.guide_assigned`); `research_project_members` enforcing PG XOR `CHECK (num_nonnulls(membership_id, student_profile_id) = 1)`; `research_milestones` (`PENDING`, `IN_PROGRESS`, `COMPLETED`, `OVERDUE`, `CANCELLED`) + daily Beat transitioning overdue items (`due_date < today`) and dispatching deduplicated `approaching` (7d) & `overdue` alerts.
- **Acceptance Criteria:** **Given** a `STUDENT_PROJECT` **When** assigning `PRIMARY_GUIDE`, adding faculty + student members, and running Beat after a milestone passes `due_date` **Then** team saves cleanly, milestone flips to `OVERDUE`, and `researchops.milestone.overdue` delivers once.
- **Negative / Security Scenarios:** Submitting both `membership_id` and `student_profile_id` on one member row fails DB `CHECK` (`400`); duplicate member or cross-tenant student/guide fails `409`/`404`.
- **Dependencies:** API: `/projects/{id}/members/`, `/guides/`, `/milestones/*`; DB: `project_guides`, `research_project_members`, `research_milestones`; FE: Project workspace tabs (`Team & Guides`, `Milestones`).
- **Testing Requirements:** XOR `CHECK` test, `freezegun` Beat overdue test, Playwright `Journey #14` (`AC-RES-03`, `AC-RES-04`).
- **Dependencies (Story):** `US-RES-02`, `US-NTF-02`.
- **Definition of Completion:** `AC-RES-03` & `AC-RES-04` pass.

#### `US-RES-04` — Research Funding Allocations & Immutable Expenditure Ledger (`P0`)
- **Story ID:** `US-RES-04` | **Epic ID:** `EP-RES` | **Priority:** `P0`
- **User Role:** `faculty_member`, `research_coordinator`, `department_head`
- **User Story:** As a `research_coordinator`, I want to record grant allocations (`BIGINT` paise) and append-only disbursement/expenditure/refund transactions, so that sanctioned budgets and remaining project funds remain institutionally auditable.
- **Functional Requirements:** `research_funding` (`INTERNAL_INSTITUTION`, `GOVERNMENT_GRANT`, `INDUSTRY_SPONSORSHIP`, `OTHER_EXTERNAL`), immutable `funding_transactions` (`DISBURSEMENT`, `EXPENDITURE`, `REFUND` in `amount_paise > 0`, `Idempotency-Key` support), calculated Remaining Allocated Budget & Cash-in-Hand. (Operational recordkeeping only—non-ERP).
- **Acceptance Criteria:** **Given** `allocated_amount_paise = 50000000` (₹5,00,000) **When** posting `DISBURSEMENT` and `EXPENDITURE` entries **Then** remaining balance updates dynamically and `funding_transactions` rejects updates/deletes.
- **Negative / Security Scenarios:** `amount_paise <= 0` rejected (`400`); `UPDATE`/`DELETE` on `funding_transactions` blocked (`restrict_violation`); duplicate `Idempotency-Key` replays cached `201`.
- **Dependencies:** API: `/api/v1/researchops/projects/{id}/funding/`, `/funding/{fid}/transactions/`; DB: `research_funding`, `funding_transactions`; FE: Project workspace tab (`/researchops/projects/[id]?tab=funding`).
- **Testing Requirements:** Immutability trigger test, paise arithmetic accuracy test, idempotency replay test (`AC-RES-05`).
- **Dependencies (Story):** `US-RES-02`.
- **Definition of Completion:** `AC-RES-05` passes.

#### `US-RES-05` — Publications, Patents Verification & Prototype Records (`P0`)
- **Story ID:** `US-RES-05` | **Epic ID:** `EP-RES` | **Priority:** `P0`
- **User Role:** `faculty_member`, `research_coordinator`, `department_head`
- **User Story:** As a `faculty_member` or `research_coordinator`, I want to submit publications with ordered authors, patent filings, and engineering prototype records with independent coordinator verification, so that verified institutional research outputs feed reporting accurately.
- **Functional Requirements:** `publications` + ordered `publication_authors` (faculty `membership`, `ACTIVE`/`GRADUATED`/`ALUMNI` `student_profile`, or external name, at most 1 corresponding author, unique non-empty DOI), `patents` (unique normalized `(jurisdiction, application_number)`, `created_by_membership_id`, `lead_inventor_membership_id` & doc PDF), verification transition (`SUBMITTED → VERIFIED | REJECTED` via `/verify/` disallowing creator/author/lead-inventor self-verification; controlled `REJECTED → SUBMITTED` via `/resubmit/`; `VERIFIED` bibliographic lock w/ audited prosecution updates preserving `VERIFIED`), `innovation_projects` TRL/stage, `prototype_records` (`INNOVATION` projects only; `IN_BUILD | TESTED | DEMONSTRATED`).
- **Acceptance Criteria:** **Given** a `SUBMITTED` publication/patent by `faculty_member` **When** `research_coordinator` runs `/verify/` **Then** `verification_status → VERIFIED` (`verified_at` & verifier stored) and verified output totals update; **When** creator/author/`lead_inventor` calls `/verify/` on own record **Then** API returns `403`; **When** `REJECTED`, owner edits via `PATCH` and explicitly calls `/resubmit/` (`REJECTED → SUBMITTED`) preserving audit history.
- **Negative / Security Scenarios:** Duplicate `author_order`, >1 corresponding author, `WITHDRAWN` student co-author, or non-`INNOVATION` prototype rejected (`400`); duplicate DOI or patent `(jurisdiction, application_number)` returns `409`; non-coordinator role blocked from verifying (`403`); patent attachment cross-tenant ID returns `404`.
- **Dependencies:** API: `/api/v1/researchops/publications/*`, `/patents/*`, `/projects/{id}/innovation/`, `/projects/{id}/prototypes/*`; DB: `publications`, `publication_authors`, `patents`, `innovation_projects`, `prototype_records`; FE: `/researchops/publications`, `/researchops/patents`, and Project workspace tab (`/researchops/projects/[id]?tab=innovation`).
- **Testing Requirements:** Self-verification block test, author order unique check, `AC-RES-06`.
- **Dependencies (Story):** `US-RES-01`, `US-RES-02`, `US-PLT-04`.
- **Definition of Completion:** `AC-RES-06` passes.

#### `US-RES-06` — ResearchOps Post-Launch Extensions (`PSC-03`–`05`, Student CSV Import, Grant Pipeline) (`P1`/`P2`)
- **Story ID:** `US-RES-06` | **Epic ID:** `EP-RES` | **Priority:** `P1` (`PSC-03`, `PSC-04`, `PSC-05`, Student CSV import) / `P2` (Wave 3 `grant_applications`)
- **User Role:** `research_coordinator`, `faculty_member`
- **User Story:** As a `research_coordinator`, I want bulk student profile import, milestone reviewer submission workflows, multi-inventor patent tracking, prototype test logs, and pre-sanction grant proposal workflows in post-MVP releases, so that research administration deepens progressively.
- **Functional Requirements:** Student bulk import reuses `import_jobs` (`P1`). **`PSC-03`** (`SUBMITTED_FOR_REVIEW`), **`PSC-04`** (`patent_inventors`), **`PSC-05`** (`prototype_test_logs` + FK), and `grant_applications` (`P2`) require schema approval prior to implementation.
- **Acceptance Criteria:** *(Deferred `P1`/`P2` — excludes P0 critical path; schema proposals require Product Owner approval.)*
- **Negative / Security Scenarios:** Formula-escaped error CSV on `STUDENTS` import; strict tenant/project scope checks.
- **Dependencies:** API/DB: `PSC-03`–`05` extensions & `import_jobs`.
- **Testing Requirements:** Deferred `P1`/`P2` test suite.
- **Dependencies (Story):** `US-RES-01`, `US-RES-03`, `US-RES-05`.
- **Definition of Completion:** Tracked clearly as post-MVP backlog items (`RESEARCHOPS_SPECIFICATION §4`).

---

### Epic `EP-IND` — IndustryOps (Industry Collaboration Management)

- **Epic ID:** `EP-IND`
- **Name:** IndustryOps — Industry Relationships & Collaborations
- **Business Objective:** Centralize corporate partner records, MoUs with proactive expiry alerts, internal officer-managed internships, industrial visits, expert sessions, industry-sponsored research linkages, and outcomes.
- **Scope:** All 13 IndustryOps tables, `/api/v1/industryops/*` including operational `GET /api/v1/industryops/dashboard/` (`M6.7` / `M6-PO-03` Option A), `P0` (`US-IND-01`–`05` + Phase-6 module dashboard delivery), plus `P1`/`P2` (`US-IND-06`: `PSC-06`–`08`, Wave 4 external partner portal).
- **Dependencies:** `EP-PLT`, `EP-AUT`, `EP-TNT`, `EP-RES`, `EP-BIL`, `EP-NTF`.
- **Priority:** `P0` (`P1`/`P2` separated)
- **Acceptance Conditions:** `AC-IND-01` through `AC-IND-06` pass (`M6-PO-01`–`M6-PO-06` reconciled: `M6.7` delivers operational `GET /api/v1/industryops/dashboard/` + `/industryops` with `9` canonical metrics backing `11` cards via live bounded PG16 queries `<= 15`, composite RBAC `analytics.dashboard.view AND ANY(industryops.*)` preserving `GOV-015` disabled, tenant/campus/dept isolation, zero student/contact PII, and loading/empty/populated/error UI states, while Unified dashboard, cross-module analytics, trends, Recharts, Redis caching, and exports stay in `EP-ANA` Phase 8); zero external partner logins in MVP (`ADR-009`).

#### `US-IND-01` — Company Portfolio, Non-Login Contacts & Interactions (`P0`)
- **Story ID:** `US-IND-01` | **Epic ID:** `EP-IND` | **Priority:** `P0`
- **User Role:** `industry_relations_officer`, `placement_officer`
- **User Story:** As an `industry_relations_officer`, I want to maintain an institutional directory of partner companies, corporate contacts, documents, and engagement interactions within our quota, so that partnership history is institutional knowledge rather than stuck in personal spreadsheets.
- **Functional Requirements:** `companies` (`M6-PO-04` Option A: `PROSPECT` & `ACTIVE` consume `max_companies` quota on creation & `INACTIVE → PROSPECT | ACTIVE` reactivation via `subscription_entitlements`, `INACTIVE` does not count while historical relations remain preserved, normalized `(tenant_id, LOWER(BTRIM(name)))` uniqueness, `company_contacts` consume 0 quota, non-hardcoded limits/rates per `GOV-003`), non-login `company_contacts` (`ADR-009`), chronological `company_interactions` (`CALL`, `EMAIL`, `MEETING`, `CAMPUS_VISIT`, `FOLLOW_UP`), `industry_documents` linked to `file_records` (`authorize_industryops_document_access` per `D-04`).
- **Acceptance Criteria:** **Given** `max_companies` headroom **When** creating company, primary contact, and meeting interaction **Then** records persist under RLS without creating external `users` rows, and reactivating an `INACTIVE` partner enforces headroom cleanly.
- **Negative / Security Scenarios:** Creating or reactivating beyond `max_companies` returns `403 QUOTA_EXCEEDED`; duplicate normalized company name returns `409`; zero public or partner auth endpoints exist; `lab_technician` receives `403`; corporate contact `email`/`phone` masked in `audit_logs.changes`.
- **Dependencies:** API: `/api/v1/industryops/companies/*`; DB: `companies`, `company_contacts`, `company_interactions`, `industry_documents`; FE: `/industryops/companies/*`.
- **Testing Requirements:** Quota enforcement, non-login verification (`AC-IND-01`, `Journey #15`).
- **Dependencies (Story):** `US-PLT-04`, `US-BIL-02`.
- **Definition of Completion:** `AC-IND-01` passes (`ADR-009`).

#### `US-IND-02` — MoU Agreements Registry, History, Renewal Lineage & Automated Expiry Alerts (`P0` — Reconciled via `M6-PO-01` & `M6-PO-07`)
- **Story ID:** `US-IND-02` | **Epic ID:** `EP-IND` | **Priority:** `P0`
- **User Role:** `industry_relations_officer` (plus `institution_admin` / matching `campus_admin` scoped manage; `companies.view` metadata read only)
- **User Story:** As an `industry_relations_officer`, I want to register signed MoUs in `DRAFT`, activate them once signed PDFs are verified, manage scoped access (`D-07`), renew expiring/expired MoUs via linked successor records, and receive automated alerts in institution timezone, so that valuable corporate partnerships renew cleanly and confidentiality holds.
- **Functional Requirements:** `mou_agreements` (**`M6-PO-07`:** `creation → DRAFT` only, `INACTIVE` companies rejected, mandatory non-blank `reference_number` trimmed & unique per tenant via `uq_mou_tenant_ref_lower` + `chk_mou_ref_nonblank`, `end_date >= start_date`, PDF-only `.pdf` + `application/pdf` `signed_document_id` mandatory for `DRAFT → ACTIVE`, `D-02` metadata read via `.mous.manage` OR `.companies.view` vs signed PDF download & all writes via `.mous.manage` ONLY, `D-07` strict fail-closed org scope + dept->campus auto-resolution + mismatch `400` + additive M6.3 `chk_mou_dept_requires_campus`, renewal via `POST /mous/{id}/renew/` transitioning `ACTIVE`/`EXPIRING_SOON`/`EXPIRED → RENEWED` and creating linked `DRAFT` successor [`predecessor_mou_id` additive M6.3 FK `fk_mous_predecessor` + `chk_mou_no_self_predecessor` + `uq_mou_predecessor`] with independent dates/PDF/history, `GET /mous/expiring/?days=` returning `end_date <= tenant_local_today + days` in `tenants.timezone` incl. overdue rows), immutable `mou_status_history` (`TenantBaseModel` `changed_at`-only matching `ProjectStatusHistory`, zero redundant `created_at`/`updated_at`), daily Beat sweep in **`tenants.timezone`** (`M6-PO-01`: 61d none; 60d `ACTIVE → EXPIRING_SOON` + `60d`; 30d; 7d; `0d` today remains `EXPIRING_SOON`; `<0d` `EXPIRING_SOON`/`ACTIVE → EXPIRED` + `expired`) emitting dedicated-formatted `industryops.mou.expiring` via `mou_exp:{mou_id}:{end_date.isoformat()}:{threshold}` (`NotificationCategory.INDUSTRY_MOUS`) to active `.mous.manage` `industry_relations_officer`, `institution_admin`, and matching `campus_admin` (campus MoUs only, excluding inactive/`DENY`/out-of-scope) with per-tenant isolation, `SELECT FOR UPDATE`, safe retries & empty-recipient recovery.
- **Acceptance Criteria:** **Given** an `ACTIVE` MoU with `end_date` 60 calendar days away in `tenants.timezone` **When** daily Beat executes **Then** status transitions to `EXPIRING_SOON`, `mou_status_history` appends cleanly, and the 60-day alert (`mou_exp:{mou_id}:{end_date}:60d`) triggers once to active scoped officers/admins; subsequent sweeps emit 30d, 7d, and `expired` (`tenant_local_today > end_date`); `POST /renew/` creates linked successor `DRAFT` MoU while marking predecessor `RENEWED`.
- **Negative / Security Scenarios:** `companies.view`-only role receives `200` on metadata GET and `403` on signed PDF download & writes; `CAMPUS`/`DEPARTMENT`/`OWNED_ONLY` never see `(NULL, NULL)` MoUs; `INACTIVE` company fails `400`; `DRAFT -> ACTIVE` without signed PDF or non-PDF fails (`400`/`415`); inconsistent `(campus_id, department_id)` fails `400` and raw SQL `(NULL, dept)` blocked by `chk_mou_dept_requires_campus`; concurrent renewal yields `409`; `end_date < start_date` or blank/duplicate `reference_number` fails (`400`/`409`); `UPDATE`/`DELETE`/`TRUNCATE` on `mou_status_history` fails PostgreSQL trigger.
- **Dependencies:** API: `/api/v1/industryops/mous/`, `/mous/{id}/renew/`, `/mous/expiring/`, `/mous/{id}/history/`, `/mous/{id}/signed-document/*`; DB: `mou_agreements` (+ additive M6.3 `predecessor_mou_id` + `chk_mou_dept_requires_campus`), `mou_status_history`, `industry_documents`; FE: `/industryops/mous/*`.
- **Testing Requirements:** `freezegun` + cross-timezone Beat sweeps, additive M6.3 PG16 migration & constraint tests, concurrency double-renew/Beat tests, `D-02`/`D-07` negative auth, empty-recipient recovery, Playwright `Journey #15` (`AC-IND-02` + `TESTING_STRATEGY §8.1`).
- **Dependencies (Story):** `US-IND-01`, `US-NTF-02`.
- **Definition of Completion:** `AC-IND-02` passes.

#### `US-IND-03` — Officer-Managed Internships, Applications & PPO Conversions (`P0`)
- **Story ID:** `US-IND-03` | **Epic ID:** `EP-IND` | **Priority:** `P0`
- **User Role:** `placement_officer`, `industry_relations_officer`
- **User Story:** As a `placement_officer`, I want to log corporate internship opportunities, nominate `student_profiles`, track selections and active internships, attach completion certificates, and record full-time PPO conversions, so that internship outcomes stay tracked without building a separate ATS or student portal.
- **Functional Requirements:** Officer-created `internship_opportunities` (`source_channel = 'INTERNAL_OFFICER'`, non-`INACTIVE` company per `M6-PO-08-D`, hard max `openings_count >= 1` -> `FILLED` & explicit reopen, `stipend_paise >= 0`, nullable `department_id` with no `campus_id` column), narrow read-only `GET /api/v1/industryops/students/` selector (`M6-PO-06` Option A / `D-03`, **`M6-PO-08-B` strict `industryops.internships.manage` ONLY** returning strictly the `9` minimal academic fields incl. personal data `roll_number`/`full_name` solely for internal officer selection inside `ScopeResolver` with `OWNED_ONLY`, `companies.view`-only roles, and faculty mentors denied `403`, `WITHDRAWN` blocked from nomination, zero company sharing, and rejecting `email`/`phone` `400`; **`M6-PO-08-A` fail-closed legal gate:** do NOT collect `DOB` or treat an institutional checkbox as age verification — student nomination and internship onboarding MUST remain blocked until legally approved adult-eligibility verification establishes under `GOV-024`, introducing no minor-consent workflow in M6.4), `internship_applications` (`UNIQUE (tenant_id, opportunity_id, student_profile_id)`, `APPLIED → SHORTLISTED → SELECTED | REJECTED | WITHDRAWN`, concurrency-locked `openings_count`, `SELECTED` does not auto-create `StudentInternship`), explicit post-selection `student_internships` (`OFFERED` initial status rejecting non-`OFFERED` creation statuses `400` [reconciling M6.1 `IN_PROGRESS` DB default prospectively via deferred migration preserving existing `'IN_PROGRESS'` rows forward/reverse] `→ IN_PROGRESS → COMPLETED | DROPPED`, immutable terminal states, `faculty_mentor_membership_id` metadata-only with zero M6.4 access, `converted_to_full_time` PPO distinct from M6.6 `collaboration_outcomes`, private S3 PDF-only `certificate_file_id` requiring `.internships.manage` ONLY across dedicated & shared `/documents/{file_id}/download-url/` with `confirm_uploaded_document` `require_complete_pdf=True` quarantine of malformed/truncated/non-PDF payloads + cert-linking & target/scope remediation), `ScopeResolver` per `M6-PO-08-C` (`TENANT` incl. null dept; `CAMPUS` non-null depts in campus; `DEPARTMENT` matching dept; `OWNED_ONLY` `403`), and daily Beat `industryops.internship.deadline_approaching` sweep calculating `tenant_local_today` in `tenants.timezone` (`M6-PO-02` & `M6-PO-08-C`: `In-App`/`Email` `Normal` alert when `status = 'OPEN'`, `application_deadline IS NOT NULL`, `application_deadline - 3 days <= tenant_local_today <= application_deadline` inclusive, key `int_dl:{opportunity_id}:{application_deadline}:3d`, changed deadline permits new alert, skip `CLOSED`/`FILLED`/`CANCELLED`/null/past with **no auto-close**, null `department_id` → `TENANT` `placement_officer`/`industry_relations_officer` only and non-null `department_id` → `TENANT` + covering `CAMPUS`/`DEPARTMENT` officers, excluding inactive & explicit `DENY` overrides without widening null scope, `NotificationCategory.INDUSTRY_MOUS`, zero new permissions/categories, `student_profile_id` UUID only outside `/students/`).
- **Acceptance Criteria:** **Given** a non-`INACTIVE` company **When** `.internships.manage` officer creates/updates `internship_opportunities` (always allowed even while nomination/onboarding stays gated under `M6-PO-08-A`), AND once legally approved adult-eligibility verification establishes under `GOV-024`: selects via narrow read-only `/api/v1/industryops/students/`, nominates & advances `→ SELECTED` within locked `openings_count`, explicitly creates `student_internships` (`OFFERED` → `IN_PROGRESS` → `COMPLETED`) with PDF-only `certificate_file_id` + `converted_to_full_time = true` **Then** placement/PPO counts update cleanly without student contact PII, auto-created M6.6 outcomes, or `companies.view`/mentor/checkbox bypasses; **and When** daily Beat evaluates `tenant_local_today` in `tenants.timezone` with `application_deadline - 3 days <= tenant_local_today <= application_deadline` **Then** one `industryops.internship.deadline_approaching` alert (`int_dl:{opportunity_id}:{application_deadline}:3d`, `Normal` priority, `In-App`/`Email`) emits per deadline value to eligible `M6-PO-08-C` officers (with a new alert permitted if `application_deadline` changes).
- **Negative / Security Scenarios:** Nomination & onboarding blocked fail-closed without approved adult-eligibility mechanism (`GOV-024`, `M6-PO-08-A`); `companies.view`-only roles, faculty mentors, and `OWNED_ONLY` denied `403` across all endpoints & `/documents/{file_id}/download-url/` (`M6-PO-08-B/C`); `INACTIVE` companies & `WITHDRAWN` students rejected (`400`); duplicate `(opportunity_id, student_profile_id)` & capacity breach fail (`409`); non-PDF cert / unvalidated upload target rejected; repeated daily sweeps inside the 3-day inclusive window, 4+ days out, `CLOSED`/`FILLED`/`CANCELLED`, `NULL`-deadline, and past-due opportunities emit zero duplicate/spurious alerts and do not auto-close; out-of-scope, null-widened, inactive, muted-pref, or `DENY`-override memberships receive zero alerts; retry/dead-letter handling works; zero new permissions or `INTERNSHIPS` category; zero student `email`/`phone`/DOB/Aadhaar/`student_name` outside `/students/`.
- **Dependencies:** API: `/api/v1/industryops/students/`, `/internships/*`, `/internship-applications/*`, `/student-internships/*` (incl. `/{id}/` & `/certificate/upload-url/`, `/certificate/download-url/`); DB: `internship_opportunities`, `internship_applications`, `student_internships` *(plus deferred M6.4 default reconciliation `'IN_PROGRESS'` -> `'OFFERED'`) *; FE: `/industryops/internships/`.
- **Testing Requirements:** Legal-gate fail-closed `403` test (`M6-PO-08-A`), `.internships.manage` exclusivity & certificate RBAC/PDF-only tests (`M6-PO-08-B`), duplicate nomination `409`, concurrent `openings_count` capacity race `409` & explicit `OFFERED` creation (`M6-PO-08-D`), `INACTIVE` company block, `freezegun` + cross-timezone `tenants.timezone` Beat sweep covering all 12 `M6-PO-02` + `M6-PO-08-C` null/non-null `department_id` criteria (`4d`, `3d`, `0d`, past due without auto-close, `NULL`/`CLOSED`/`FILLED`/`CANCELLED` skip, repeat dedup, changed `application_deadline` new alert, officer scoping, `DENY` overrides/prefs, retry/`DEAD_LETTER`, zero student PII), Playwright `Journey #17` (`AC-IND-03`).
- **Dependencies (Story):** `US-IND-01`, `US-RES-01`, `US-NTF-02`.
- **Definition of Completion:** `AC-IND-03` passes.

#### `US-IND-04` — Faculty Industrial Visits & Industry Expert Sessions (`P0` — Reconciled via `M6-PO-09`)
- **Story ID:** `US-IND-04` | **Epic ID:** `EP-IND` | **Priority:** `P0`
- **User Role:** `industry_relations_officer`, `placement_officer`, `department_head`, `faculty_member`, `campus_admin`, `institution_admin` (Manage); `research_coordinator`, `research_director`, `auditor`, `read_only_user` (Scoped Read via `.companies.view`)
- **User Story:** As an `industry_relations_officer`, HOD, or `faculty_member`, I want to schedule (`PLANNED`/`SCHEDULED`) or historically backfill (`COMPLETED`) industrial visits and corporate expert sessions with university-wide partner linking, zero-or-positive participant counts, and controlled audited corrections, so that industry engagement volume is recorded securely without student PII or premature document scope creep.
- **Functional Requirements:** `faculty_industry_visits` (`PLANNED` [`visit_date >= tenant_local_today`] or direct `COMPLETED` backfill [`visit_date <= tenant_local_today`, non-blank `summary`], transitions `PLANNED → COMPLETED | CANCELLED`; `.visits.manage` writes, `.visits.manage || .companies.view` reads) and `expert_sessions` (`SCHEDULED` [`session_date >= now`] or direct `COMPLETED` backfill [`session_date <= now`, explicit count >= 0], TZ-aware ISO `session_date` rejecting naive timestamps `400`, `?date_from`/`?date_to` in `tenants.timezone`, transitions `SCHEDULED → COMPLETED | CANCELLED`; `.visits.manage || .companies.manage` writes, `.visits.manage || .companies.manage || .companies.view` reads). Both enforce `ScopeResolver` (`Department.campus_id`, `department_id`, `OWNED_ONLY`/non-oversight `faculty_member` restricted to own led/coordinated records in dept bounds), cross-scope linking to any non-`INACTIVE` active-tenant partner via minimal `/companies/options/` (`INACTIVE` rejected `400`, historical records preserved), active `Membership`/`User` eligibility with zero `FacultyProfile` required (`/members/` supporting `.visits.manage` + `?campus_id=&department_id=`), valid `participant_count = 0` & `attendee_count = 0` incl. on `COMPLETED`, terminal `COMPLETED`/`CANCELLED` states, controlled audited `COMPLETED` corrections requiring `expected_updated_at` (`409 CONFLICT`) without changing status or structural company/org FKs, no `DELETE` (`405`), `GOV-010` zero visit/session doc uploads (`M6-PO-09-C`), `P1` notification deferral (`M6-PO-09-G`), and zero student PII / external speaker login (`GOV-024`, `ADR-009`).
- **Acceptance Criteria:** **Given** a non-`INACTIVE` tenant company and in-scope department **When** scheduling future events, backfilling past `COMPLETED` events, transitioning to `COMPLETED`/`CANCELLED`, or running controlled `expected_updated_at` corrections (`participant_count = 0` permitted) **Then** records persist under `FORCE RLS` with full `AuditService` logs, `M6-PO-09` permission/scope rules hold, and M6.7 KPI sums aggregate cleanly.
- **Negative / Security Scenarios:** `.companies.view`-only writes (`403`); `.visits.manage` CRM `/companies/*` writes or `/companies/{id}/documents/` uploads (`403`); peer faculty read/edit (`403`); past `PLANNED`/`SCHEDULED` dates (`400`), future `COMPLETED` dates (`400`), naive `session_date` (`400`), negative `participant_count`/`attendee_count` (`400` & DB `CHECK`), omitted/stale `expected_updated_at` on `COMPLETED` correction (`400`/`409`), `COMPLETED`/`CANCELLED` status mutation (`409`), `DELETE` (`405`), and any student PII (`400`).
- **Dependencies:** API: `/api/v1/industryops/visits/*`, `/expert-sessions/*`, `/companies/options/`, `/members/`; DB: `faculty_industry_visits`, `expert_sessions` (zero M6.5 schema migration); FE: `/industryops/visits`, `/industryops/expert-sessions`.
- **Testing Requirements:** M6.5 matrix ([TESTING_STRATEGY.md §8.2](../09-quality/TESTING_STRATEGY.md#L139-L144)), PG16 `CHECK`/`FORCE RLS`/concurrency tests, `15`-role `D-02` & faculty self-ownership matrix, `freezegun` `tenants.timezone` filter & past-date tests, Vitest + Playwright `Journey #15` M6.5 extension (`AC-IND-04`).
- **Dependencies (Story):** `US-IND-01`, `US-PLT-02`.
- **Definition of Completion:** `AC-IND-04` passes.

#### `US-IND-05` — Industry-Sponsored Projects & Collaboration Outcomes (`P0` — Reconciled via `M6-PO-05` & `M6-PO-10-A`–`F`; Merged on `main` via `M6.6 Stage 1` [`PR #23`], `Stage 2A` [`PR #25`], `Stage 2B` [`PR #26`], & `Stage 2C` [`PR #28`])
- **Story ID:** `US-IND-05` | **Epic ID:** `EP-IND` | **Priority:** `P0`
- **User Role:** `industry_relations_officer`, Institution/Campus Admins (`.sponsored_projects.manage` / `.outcomes.manage`); Scoped Research Dir/Coord/HOD/Auditor (Non-financial `collaboration_outcomes` read per `M6-PO-10-A3`)
- **User Story:** As an `industry_relations_officer`, I want to initiate hybrid org-scoped sponsored projects (`B1`) via a bounded ResearchOps adapter or existing scoped project link (`A1`/`C1-B`/`C2-B`), attach isolated PDF-only SOWs (`A5`/`D4-A`), manage audited `ACTIVE` amendments (`D2-A`), and record single-scope-consistent collaboration outcomes (`B2`/`E1`–`E4`), so that institutional ROI from partnerships is verifiable without leaking sponsorship financials or student PII.
- **Functional Requirements:** `POST /api/v1/industryops/sponsored-projects/` (mandatory `Idempotency-Key` `400` + advisory lock + `422 IDEMPOTENCY_KEY_MISMATCH` per `F1-A`) enforces **`industryops.sponsored_projects.manage` ONLY** (`A2`/`A4`/`A5`; `OWNED_ONLY` denied `403`), non-`INACTIVE` `company_id` & enclosing MoU (`D3`), hybrid `(campus_id, department_id)` org scope (`B1`/`B2-C1` fail-closed `D-07`), strictly positive `sponsorship_amount_paise > 0` (`GOV-006` integer paise; zero/negatives invalid; in-kind deferred), creation in `PROPOSED`/`ACTIVE`/direct historical `COMPLETED` (`end_date <= tenant_local_today` per `D1-B`; `PROPOSED -> ACTIVE | CANCELLED`, `ACTIVE -> COMPLETED | CANCELLED`; `COMPLETED`/`CANCELLED` terminal; `DELETE -> 405`), XOR of existing exact-scope `ResearchProject` via `/research-projects/options/` (`C2-B`: `DRAFT..ON_HOLD` or `COMPLETED` for direct `COMPLETED` backfill) OR bounded `researchops.services.create_project_for_sponsorship(...)` (`A1`/`C1-B`: `FACULTY_RESEARCH`, `STUDENT_PROJECT` [optional PI, `max_student_projects` on `PROPOSED`], `DRAFT`-only `INNOVATION` per `GOV-004` without granting `researchops.projects.create`) inside `@transaction.atomic()`, `ACTIVE` amount edits requiring `expected_updated_at` (`409`) + audited non-blank `amendment_reason` (`D2-A`), PDF-only SOWs (dedicated `/sponsored-projects/{id}/sow/upload-url/` & `/sow/confirm/` ONLY — generic `/documents/upload-url/` & `/confirm/` reject `sow`/`sponsored_project` — + `/sow/download-url/` & retained shared `/documents/{file_id}/download-url/`, isolated from `/companies/{id}/documents/` per `A5`/`D4-A`), cancelling preserves linked `ResearchProject`, and ResearchOps badge (`A6`) stays deferred Phase 7. `collaboration_outcomes` (`GET`/`POST`/`PATCH`, zero `DELETE -> 405`) enforces `A3` scoped non-financial read RBAC vs `.outcomes.manage` writes, `B2`/`B2-C1` hybrid single-scope consistency, `E2-A` `VERIFIED`-only publication/patent links, `E3` standalone non-PII types & manual/aggregate `PLACEMENT_CONVERSION` decoupled from `student_internships.converted_to_full_time`, `expected_updated_at` (`E1-A`), zero outcome file attachments in M6.6 (`E4-A`), and **`F2`/`F3-B` telemetry-only outbox events** (`spon_cr`, `spon_cmp`, `spon_can`, `out_rec`: `recipient_membership_ids = []` — **zero M6.6 P0 user notifications**, zero amounts/SOW/PII).
- **Acceptance Criteria:** **Given** a non-`INACTIVE` partner company & enclosing optional MoU within org scope **When** creating `sponsored_projects` (w/ mandatory `Idempotency-Key`, `sponsorship_amount_paise > 0`, & `create_research_project` [`FACULTY_RESEARCH`/`STUDENT_PROJECT` `DRAFT`/`PROPOSED` or `DRAFT` `INNOVATION`] or scoped `/research-projects/options/` link), amending an `ACTIVE` amount with `expected_updated_at` + `amendment_reason`, uploading a PDF-only SOW, and logging a `VERIFIED`-linked or standalone outcome **Then** records commit cleanly under `FORCE RLS`, non-`.sponsored_projects.manage` callers remain excluded from sponsorships/SOWs/amounts, outbox events dispatch telemetry-only (`0` user alerts), and Phase-7 badge deferral (`A6`) holds.
- **Negative / Security Scenarios:** Missing `Idempotency-Key` (`400`) / mismatch (`422`); `sponsorship_amount_paise <= 0` (`0` invalid) or non-int (`400`); non-`DRAFT` `INNOVATION` (`GOV-004`); unverified `SUBMITTED`/`REJECTED` pub/patent (`400`); conflicting link scopes / non-`TENANT` `(NULL, NULL)` creation (`400`/`403`); missing `amendment_reason` on `ACTIVE` amount change (`400`); `.companies.view` or `.outcomes.manage` reading sponsorship/SOW (`403`); malformed/truncated SOW PDF (`QUARANTINED`); `DELETE` (`405`); quota failure rolls back `sponsored_projects` atomically.
- **Dependencies:** API: Stage 1 `/sponsored-projects/{id}/sow/*` (`PR #23`), Stage 2A `/sponsored-projects/*` & `/research-projects/options/` (`PR #25`), Stage 2B `/outcomes/*` (`PR #26`); DB: `sponsored_projects` (`0005`, `PR #23`), `collaboration_outcomes` (`0006`, `PR #26`), `research_projects`, `industry_documents`, `outbox_events`; FE: Stage 2C `/industryops/sponsored-projects`, `/industryops/sponsored-projects/[id]`, `/industryops/outcomes`, `/industryops/outcomes/[id]` (`PR #28`).
- **Testing Requirements:** M6.6 matrix ([TESTING_STRATEGY.md §8.3](../09-quality/TESTING_STRATEGY.md)), cross-module rollback test, PG16 migration & `FORCE RLS`, idempotency/concurrency, `AC-IND-05`.
- **Dependencies (Story):** `US-IND-02`, `US-RES-02`, `US-RES-05`.
- **Definition of Completion:** `AC-IND-05` passes cleanly (`ADR-010`, `MODULE_DEPENDENCIES.md`, `M6-PO-10`).

#### `US-IND-06` — IndustryOps Post-Launch Extensions (`PSC-06`–`08` & Partner Portal) (`P1`/`P2`)
- **Story ID:** `US-IND-06` | **Epic ID:** `EP-IND` | **Priority:** `P1` (`PSC-06`, `PSC-07`, `PSC-08`) / `P2` (External Partner Portal & Company Scoring)
- **User Role:** `industry_relations_officer`, `placement_officer`
- **User Story:** As an `industry_relations_officer`, I want structured internship eligibility/feedback (`PSC-06`), student visit participant rosters/HOD approval (`PSC-07`), sponsored terms & session feedback reports (`PSC-08`), and an optional future partner portal post-launch, so that mature placement & industry cells reduce offline paperwork.
- **Functional Requirements:** Strictly **deferred** pending `PSC-06`–`PSC-08` schema approval (`P1`) and Wave 4 External Partner Portal ADR/security design (`P2`, activating `external_partner` & `source_channel = 'PARTNER_PORTAL'`).
- **Acceptance Criteria:** *(Deferred `P1`/`P2` — excluded from P0 critical path.)*
- **Negative / Security Scenarios:** External partners restricted strictly to own `company_id` records if built in `P2`.
- **Dependencies:** DB: `PSC-06`–`08` proposed tables/columns (`visit_participants`, etc.).
- **Testing Requirements:** Deferred `P1`/`P2` suite.
- **Dependencies (Story):** `US-IND-03`, `US-IND-04`, `US-IND-05`.
- **Definition of Completion:** Preserved cleanly as unresolved/deferred scope (`INDUSTRYOPS_SPECIFICATION §4`).

---

### Epic `EP-XMD` — Cross-Module Workflows (`Workflows A–E`)

- **Epic ID:** `EP-XMD`
- **Name:** Cross-Module Integration (`Workflows A–E`)
- **Business Objective:** Prove LabOps operates as **one unified institutional platform** where industry sponsorships, research execution, lab bookings/consumables/maintenance, and multi-campus governance connect seamlessly without record duplication or circular imports.
- **Scope:** End-to-end orchestration, boundary verification, outbox reliability, and fault injection across `Workflows A, B, C, D, E` (`BUSINESS_LOGIC_SPECIFICATION.md §4`).
- **Dependencies:** `EP-LAB`, `EP-RES`, `EP-IND`, `EP-NTF`.
- **Priority:** `P0`
- **Acceptance Conditions:** `AC-XMOD-A` through `AC-XMOD-E` pass in staging & real PG CI; `import-linter` verifies strictly acyclic DAG (`Layer 4 → 3 → 2 → 1 → 0`).

#### `US-XMD-01` — Workflow A: Industry-Sponsored IoT Research to Lab Usage & Outcome (`P0`)
- **Story ID:** `US-XMD-01` | **Epic ID:** `EP-XMD` | **Priority:** `P0`
- **User Role:** `industry_relations_officer`, `faculty_member`, `lab_manager`
- **User Story:** As an institutional stakeholder, I want an industry-sponsored IoT project to flow seamlessly from partner MoU to linked ResearchOps project/team/milestones to LabOps oscilloscope bookings and consumable issues to final verified outcome, so that leadership views connected institutional impact in one place.
- **Functional Requirements:** End-to-end execution across `companies` + `mou_agreements` → atomic `sponsored_projects` + `research_projects` (`INNOVATION` via bounded `A1` `create_project_for_sponsorship`, `GOV-004` compliant — `P7.2` `PR #36` `12d1da53` merged on `main` `a2ff0a96` unlocks `PROPOSED`..`COMPLETED` `INNOVATION` lifecycle under `max_innovation_projects` with staging `G4-Q7` `--verify-only` gate before live rollout, verified via `phase7-p72-innovation-workflow-a.spec.ts`) → `project_guides` + `student_profiles` + `research_milestones` → `bookings.research_project_id` + `stock_transactions.research_project_id` → `prototype_records` + `COMPLETED` + `VERIFIED` patent → `collaboration_outcomes` (`B2-C1` / `E2-A`) → telemetry outbox events (`M6-PO-10-F3-B`), plus Phase-7 ResearchOps "Sponsored By" badge (`A6`).
- **Acceptance Criteria:** **Given** active tenant across all 3 modules **When** executing Workflow A end-to-end **Then** zero record duplication occurs, outbox events process once per consumer, and unified dashboard reflects 1 connected outcome (`AC-XMOD-A`).
- **Negative / Security Scenarios:** Mid-workflow `max_research_projects` failure (`403`) rolls back `sponsored_projects` cleanly with zero orphan rows; cross-tenant project booking link fails `404`.
- **Dependencies:** API/DB: IndustryOps, ResearchOps, LabOps, Analytics endpoints & tables (`MODULE_DEPENDENCIES`, `INTEGRATION_ARCHITECTURE`); FE: Deep links across `/industryops/`, `/researchops/`, `/labops/`, `/dashboard/`.
- **Testing Requirements:** Failure-injection rollback test, Playwright `Journey #16`, `AC-XMOD-A`.
- **Dependencies (Story):** `US-LAB-06`, `US-LAB-07`, `US-RES-03`, `US-IND-05`.
- **Definition of Completion:** `AC-XMOD-A` & `Journey #16` pass.

#### `US-XMD-02` — Workflow B: QR Maintenance Outage Impacting & Restoring Bookings (`P0`)
- **Story ID:** `US-XMD-02` | **Epic ID:** `EP-XMD` | **Priority:** `P0`
- **User Role:** `faculty_member`, `lab_manager`, `lab_technician`
- **User Story:** As a `lab_manager`, I want reporting a fault via QR and marking equipment `UNDER_MAINTENANCE` to immediately block overlapping new bookings, flag existing upcoming bookings (`impact_flagged = true`), alert affected requesters, and restore bookability once repaired and closed, so that classes never arrive at broken equipment unexpectedly.
- **Functional Requirements:** QR fault report → asset status flip (`UNDER_MAINTENANCE`, `asset_status_history`) → atomic booking impact flagging (`impact_flagged = true`) + `labops.booking.conflict_flagged` outbox → technician repair log → manager closure restoring `ACTIVE`.
- **Acceptance Criteria:** **Given** an `APPROVED` upcoming booking on Asset X **When** Asset X transitions to `UNDER_MAINTENANCE` **Then** upcoming booking flags `impact_flagged = true`, affected requester receives alert, new booking approvals block (`409`/`400`), and closing the verified repair restores Asset X to `ACTIVE`.
- **Negative / Security Scenarios:** Worker crash mid-outbox notification leaves ticket & `impact_flagged` committed while Beat sweep delivers alert idempotently; unauthenticated QR access reveals nothing.
- **Dependencies:** API/DB: `assets`, `maintenance_*`, `bookings`, `outbox_events`; FE: `/q/[qrIdentifier]`, `/labops/maintenance/`, `/labops/bookings/`.
- **Testing Requirements:** Outbox crash recovery simulation, `AC-XMOD-B`, Playwright `Journey #9` & `#10`.
- **Dependencies (Story):** `US-LAB-02`, `US-LAB-04`, `US-LAB-07`.
- **Definition of Completion:** `AC-XMOD-B` passes (`INTEGRATION_ARCHITECTURE §10`).

#### `US-XMD-03` — Workflow C: Student Innovation Project Using Institutional Labs (`P0`)
- **Story ID:** `US-XMD-03` | **Epic ID:** `EP-XMD` | **Priority:** `P0`
- **User Role:** `faculty_member`, `department_head`, `lab_manager`
- **User Story:** As a `faculty_member` or `department_head`, I want student teams (`student_profiles`) to execute `INNOVATION` projects with assigned guides, TRL milestones, prototype iterations, and approved LabOps bookings without consuming staff seats, so that student innovation integrates with physical labs safely.
- **Functional Requirements:** `student_profiles` (0 staff seats per `G4-Q6`) + `research_projects` (`INNOVATION`, under dedicated `max_innovation_projects` per `GOV-004` `2026-12-29` `G4-Q1`–`Q3`/`Q7`, merged in `P7.2` `PR #36` & `P7.4 Stage A/B` `PR #38`/`#37` on `main` `a2ff0a96`, with genuine `ScopeLevel.OWNED_ONLY` E2E coverage in `phase7-p74-workflow-c.spec.ts` and pre-rollout staging `G4-Q7` backfill check preserved) + `innovation_projects` + `project_guides` + `research_milestones` + `prototype_records` + `bookings.research_project_id` + `outcome_summary`.
- **Acceptance Criteria:** **Given** student participants without login accounts **When** executing Workflow C through project completion **Then** staff seat usage does not increase and lab booking hours attribute accurately to the innovation project (`AC-XMOD-C`).
- **Negative / Security Scenarios:** Students cannot self-login in MVP (`student_portal_user` inactive); student team bookings follow standard faculty/coordinator permission checks.
- **Dependencies:** API/DB: ResearchOps + LabOps project/booking links; FE: ResearchOps innovation & LabOps booking links.
- **Testing Requirements:** Zero-seat check + end-to-end integration test (`AC-XMOD-C`).
- **Dependencies (Story):** `US-RES-02`, `US-RES-03`, `US-RES-05`, `US-LAB-07`.
- **Definition of Completion:** `AC-XMOD-C` passes.

#### `US-XMD-04` — Workflow D: Industry Internship Tracking to Completion Outcome (`P0`)
- **Story ID:** `US-XMD-04` | **Epic ID:** `EP-XMD` | **Priority:** `P0`
- **User Role:** `placement_officer`, `industry_relations_officer`
- **User Story:** As a `placement_officer`, I want corporate internships to connect from partner company and opportunity creation through student nomination, completion certificate, PPO conversion, and optional `collaboration_outcomes`, so that student placement achievements link directly to partner history.
- **Functional Requirements:** Partner `companies` → `internship_opportunities` (`INTERNAL_OFFICER`) → `student_profiles` nomination (`internship_applications`) → `student_internships` (`COMPLETED` + certificate PDF + PPO) → optional `collaboration_outcomes` (`PLACEMENT_CONVERSION`) → dashboard & analytics metrics.
- **Acceptance Criteria:** **Given** a partner company and enrolled student profile **When** completing Workflow D **Then** certificate stores safely in S3, PPO reflects on IndustryOps dashboard, and outcome ties back to `companies` (`AC-XMOD-D`).
- **Negative / Security Scenarios:** Duplicate nomination returns `409`; internship deadline alert fires once (`dedup_key`).
- **Dependencies:** API/DB: IndustryOps internship & outcome tables, `student_profiles`, `file_records`; FE: `/industryops/internships/`, `/outcomes/`.
- **Testing Requirements:** Duplicate nomination + Beat deadline alert dedup test (`AC-XMOD-D`, Playwright `Journey #17`).
- **Dependencies (Story):** `US-IND-03`, `US-IND-05`.
- **Definition of Completion:** `AC-XMOD-D` passes.

#### `US-XMD-05` — Workflow E: Multi-Campus University vs. Isolated Affiliated College Governance (`P0`)
- **Story ID:** `US-XMD-05` | **Epic ID:** `EP-XMD` | **Priority:** `P0`
- **User Role:** `university_admin`, `campus_admin`, `institution_owner`
- **User Story:** As a `university_admin`, I want central multi-campus oversight within one university tenant while restricting `campus_admin` to assigned campuses and isolating independently governed affiliated colleges as separate tenants, so that governance boundaries mirror Indian university structures cleanly.
- **Functional Requirements:** 1 University Tenant w/ Campus 1 & Campus 2 (`university_admin` sees both; `campus_admin` scoped strictly to `scoped_campus_ids`); Affiliated College onboarded as Tenant B linked only via metadata `institution_relationships` (`ADR-007`).
- **Acceptance Criteria:** **Given** University Tenant A (`Campus 1`, `Campus 2`) and Affiliated College Tenant B **When** `campus_admin` of Campus 1 queries API/dashboards **Then** Campus 2 and Tenant B remain hidden; **When** `university_admin` opens `/analytics/dashboard/` **Then** unified Campus 1 + 2 totals render with zero Tenant B data (`AC-XMOD-E`).
- **Negative / Security Scenarios:** Cross-campus asset transfer/department assignment rejected by composite FK unless authorized; `institution_relationships` grants zero Tenant B access.
- **Dependencies:** API/DB: `campuses`, `departments`, `memberships`, `institution_relationships`, `analytics`; FE: Campus switcher filter & `/analytics/dashboard/`.
- **Testing Requirements:** Multi-campus scope + affiliated-college isolation test (`AC-XMOD-E`).
- **Dependencies (Story):** `US-PLT-02`, `US-PLT-03`, `US-ANA-01`.
- **Definition of Completion:** `AC-XMOD-E` passes (`ADR-006`, `ADR-007`).

---

### Epic `EP-BIL` — Subscription & Billing

- **Epic ID:** `EP-BIL`
- **Name:** Subscriptions, Entitlements & Institutional Billing
- **Business Objective:** Enforce unified all-in-one annual subscriptions, configurable server-side quotas, manual GST invoice + bank transfer UTR verification, configurable grace windows, and non-destructive expiry protection.
- **Scope:** Plan configuration (`includes_all_modules = true`), annual invoice & manual UTR settlement (`P0`), runtime quota & expiry guards (`P0`), Beat renewal/grace/expiry transitions (`P0`), downgrade pre-check & `PSC-09` (`P1`), Razorpay gateway (`P2`).
- **Dependencies:** `EP-PLT`, `EP-AUT`, `EP-NTF`.
- **Priority:** `P0` (`P1`/`P2` separated)
- **Acceptance Conditions:** `AC-SUB-01` through `AC-SUB-03` pass; `15-day` restricted grace (`GOV-005`) and PO `tax_exclusive` choice (`GOV-006`) are **`APPROVED`**, while unconfirmed prices, numeric quotas, post-grace policy (`GOV-005`), and CA tax rate/SAC/retention (`GOV-006`–`008`) remain DB-driven (`PENDING` / CA Tax & Legal review).

#### `US-BIL-01` — Configurable All-in-One Plans & Manual GST Invoice/UTR Settlement (`P0`)
- **Story ID:** `US-BIL-01` | **Epic ID:** `EP-BIL` | **Priority:** `P0` *(PO `tax_exclusive` choice `APPROVED` `GOV-006`; prices, numeric quotas, GST rate/SAC **`PENDING` / CA Tax Review**)*
- **User Role:** `platform_super_admin`, `institution_owner`, `auditor`
- **User Story:** As a `platform_super_admin`, I want to configure annual plans containing all three modules, issue GST invoices, and verify manual bank-transfer UTR payments so institutions activate cleanly without premature online gateway complexity.
- **Functional Requirements:** Enforce `CHECK (includes_all_modules = true)` on `subscription_plans` (`ADR-012`), configurable `base_price_paise` + `tax_inclusive` + `gst_rate_bps` + `cgst/sgst/igst` + `sac_code` (`total = subtotal + taxes` PG `CHECK`), immutable once `ISSUED`/`PAID`. Institution submits UTR (`POST /billing/invoices/{id}/payments/`); `platform_super_admin` verifies (`POST /platform/payments/{id}/verify/`, `Idempotency-Key`, MFA) transitioning invoice `PAID` + subscription `ACTIVE` (12 months) + `platform_audit_logs` + outbox receipt.
- **Acceptance Criteria:** **Given** an issued annual invoice **When** institution submits UTR and MFA-verified `platform_super_admin` verifies payment **Then** `payment_transactions` marks `VERIFIED`, invoice marks `PAID`, subscription activates for 12 months with all 3 modules enabled, and receipt emails send (`AC-SUB-01`, `AC-SUB-02`).
- **Negative / Security Scenarios:** Creating any module-restricted plan fails `400` & DB `CHECK`; editing monetary fields on `ISSUED`/`PAID` invoice fails; duplicate verification `Idempotency-Key` replays cleanly; tenant role cannot verify own payment (`403`).
- **Dependencies:** API: `/api/v1/platform/plans/`, `/tenants/{id}/invoices/`, `/payments/{id}/verify/`, `/api/v1/billing/subscription/`, `/invoices/*`; DB: `subscription_plans`, `subscriptions`, `billing_invoices`, `payment_transactions`; FE: `/billing/`, `/platform/plans/`, `/platform/billing/`.
- **Testing Requirements:** DB `CHECK` constraint tests, idempotency replay test, Playwright `Journey #18` (`AC-SUB-01`, `AC-SUB-02`).
- **Dependencies (Story):** `US-PLT-01`, `US-AUT-03`, `US-NTF-01`.
- **Definition of Completion:** `AC-SUB-01` & `AC-SUB-02` pass; commercial numbers stay config-driven.

#### `US-BIL-02` — Runtime Quota Guards, Configurable Grace & Non-Destructive Expiry (`P0`)
- **Story ID:** `US-BIL-02` | **Epic ID:** `EP-BIL` | **Priority:** `P0` *(`15-day` restricted-access grace **`APPROVED`** per `GOV-005` `2026-11-27`; numeric quotas & post-grace access/suspension policy remain **`PENDING`**)*
- **User Role:** `institution_owner`, `institution_admin`, System (`SubscriptionGuard` & Beat)
- **User Story:** As an `institution_owner`, I want server-enforced resource quotas, the `15-day` restricted grace window preventing new operational writes while keeping login, read access, billing renewal, and data exports open, so that administrative transfer delays never destroy our institutional records.
- **Functional Requirements:** `@transaction.atomic` quota enforcement (`max_campuses`, `max_staff_users`, `max_laboratories`, non-retired `max_assets` [`GOV-003`], separated `max_research_projects`/`max_student_projects`/dedicated `max_innovation_projects` [`GOV-004` `2026-12-29` `G4-Q1`–`Q3`/`G4-Q7`, merged in `P7.2` `PR #36` `12d1da53` with pre-rollout staging `--verify-only` check; `G4-Q4`/`G4-Q5` commercial tier caps & add-on packaging `PENDING`], `max_companies`, `max_storage_bytes` → `403 QUOTA_EXCEEDED`). Daily Beat transitions `ACTIVE → GRACE_PERIOD` (`15-day` restricted read-only mode blocking new bookings/projects/operational writes via `403 SUBSCRIPTION_EXPIRED`, with warning banners & reminders `45d/15d/7d` while login, admin renewal & exports stay open per `GOV-005`) → `EXPIRED_RESTRICTED` (same write guard while `/auth/*`, `/billing/*`, `/organization/exports/*`, and reads remain open; post-grace suspension policy remains `PENDING`; zero data deletion, `ADR-012`). Renewal immediately clears Redis `sub:state` cache.
- **Acceptance Criteria:** **Given** a subscription passing `expires_at + grace_period_days` **When** tenant enters `EXPIRED_RESTRICTED` **Then** operational `POST/PATCH/DELETE` return `403 SUBSCRIPTION_EXPIRED`, historical reads & `data_exports` succeed, zero rows delete, and payment verification restores `ACTIVE` (`AC-SUB-03`).
- **Negative / Security Scenarios:** Attempting API write via `curl` during `EXPIRED_RESTRICTED` returns `403 SUBSCRIPTION_EXPIRED` (never frontend-only lock); suspended tenant blocks workspace writes (`403 TENANT_SUSPENDED`).
- **Dependencies:** API: `SubscriptionGuard` across all modules; DB: `subscriptions`, `subscription_entitlements`, `data_exports`; FE: Global grace/expired banners & `/billing/`, `/organization/exports/`.
- **Testing Requirements:** `freezegun` expiry sweep test, Playwright `Journey #19` (`AC-SUB-03`).
- **Dependencies (Story):** `US-BIL-01`, `US-SEC-02`, `US-NTF-02`.
- **Definition of Completion:** `AC-SUB-03` & `Journey #19` pass.

#### `US-BIL-03` — Billing Post-Launch: Downgrade Pre-Check, Quota Alerts, `PSC-09` & Online Gateway (`P1`/`P2`)
- **Story ID:** `US-BIL-03` | **Epic ID:** `EP-BIL` | **Priority:** `P1` (`Downgrades`, `90% alerts`, `PSC-09`) / `P2` (Razorpay + `webhook_events`)
- **User Role:** `institution_owner`, `platform_super_admin`
- **User Story:** As an `institution_owner`, I want renewal downgrade safety checks, proactive 90% quota warnings, explicit `TRIAL`/`PAST_DUE` statuses (`PSC-09`), and eventual online gateway payments post-launch, so that scaling down or paying digitally works smoothly when commercially warranted.
- **Functional Requirements:** `P1`: Renewal downgrade validation blocking downward plan shift unless current usage fits target tier; 90% usage notifications; **`PSC-09`** `TRIAL`/`PAST_DUE` enum expansion pending approval. `P2`: Razorpay integration via existing `webhook_events` table.
- **Acceptance Criteria:** *(Deferred `P1`/`P2` — excluded from P0 launch path.)*
- **Negative / Security Scenarios:** Downgrade never silently deletes assets/projects to fit lower limits; webhook handler enforces idempotency (`uq_webhook_provider_event`).
- **Dependencies:** `SUBSCRIPTION_BILLING_SPECIFICATION §4.3, §7`; `DATA_DICTIONARY §7.6`.
- **Testing Requirements:** Deferred `P1`/`P2` billing regression suite.
- **Dependencies (Story):** `US-BIL-02`.
- **Definition of Completion:** Explicitly deferred per `SUBSCRIPTION_BILLING_SPECIFICATION §7`.

---

### Epic `EP-ANA` — Analytics & Reporting

- **Epic ID:** `EP-ANA`
- **Name:** Institutional Analytics & Reporting
- **Business Objective:** Deliver real-time permission-scoped executive visibility across all 3 modules and 38 canonical metrics plus sanitized downloadable reports.
- **Scope:** Phase-8 unified institutional dashboard (`6` Unified metrics + cross-module cards), advanced LabOps (`12` KPIs extending Phase-4 `11` basic operational cards per `GOV-037`), ResearchOps (`11` metrics — operational dashboard delivered live in Phase 5 `AC-RES-07`), IndustryOps (`9` metrics / `11` cards — operational dashboard delivered live in Phase 6 `M6.7` `AC-IND-06` per `M6-PO-03` Option A), time-series `/analytics/trends/`, Recharts visualizations, Redis caching + outbox invalidation, 4 standard CSV/XLSX/PDF exports (`P0`), recurring digests & read replicas (`P2`).
- **Dependencies:** `EP-LAB`, `EP-RES`, `EP-IND`, `EP-XMD`, `EP-NTF`.
- **Priority:** `P0` (`P2` digests/replicas deferred)
- **Acceptance Conditions:** All 38 canonical metrics in `ANALYTICS_REPORTING_SPECIFICATION §4` reconcile accurately under `ScopeResolver` limits; exports sanitize formula prefixes; CI query budget assertions pass.

#### `US-ANA-01` — Scoped Institutional & Module Dashboards (`38 Metrics` & Recharts) (`P0`)
- **Story ID:** `US-ANA-01` | **Epic ID:** `EP-ANA` | **Priority:** `P0`
- **User Role:** `institution_owner`, `university_admin`, `campus_admin`, `department_head`, `lab_manager`, `research_coordinator`, `industry_relations_officer`, `auditor`
- **User Story:** As an institutional leader or scoped manager, I want unified and module-level dashboards displaying accurate KPIs and trend charts filtered strictly to my campus/department scope, so that decision-making uses live operational data.
- **Functional Requirements:** `GET /api/v1/analytics/dashboard/`, `/analytics/trends/`, `/labops/dashboard/`, `/researchops/dashboard/`, `/industryops/dashboard/` implementing all `38` Phase-8 metrics (`6 + 12 + 11 + 9`, extending Phase-4 `EP-LAB`'s `11` basic operational LabOps cards per `GOV-037`, Phase-5 `AC-RES-07`, and Phase-6 `M6.7` `AC-IND-06` per `M6-PO-03`; daily open-hours default parameterized pending `GOV-013`), single-pass PG queries inside `tenant_context`, `ScopeResolver` filtering, Redis caching (`60–300s` TTL at `labops:v1:t:{tid}:analytics:...`) invalidated via outbox version counter, dynamic-imported `Recharts` components with zero-data & populated states.
- **Acceptance Criteria:** **Given** seeded assets, tickets, projects, companies, MoUs, bookings, and outcomes **When** querying unified and module dashboards as Tenant Owner vs Dept A HOD **Then** all 38 metric values match formulas (`ANALYTICS_REPORTING_SPECIFICATION §4`), Dept A HOD sees Dept A totals only, and `billing.subscription.view` hides billing widgets from non-privileged roles.
- **Negative / Security Scenarios:** Redis cache from Dept A never leaks to Dept B or Tenant B; unindexed queries failing `<= 15` N+1 query assertion fail CI; general analytics access without `researchops.projects.view` fails `403` on `/api/v1/researchops/dashboard/` (`Gate #3`, `GOV-015` disabled); LabOps-only roles (`lab_manager`/`lab_technician`/`inventory_manager` holding `analytics.dashboard.view` without `industryops.*`) fail `403` on `/api/v1/industryops/dashboard/` under composite `analytics.dashboard.view AND ANY(industryops.*)` RBAC (`M6-PO-03`, `GOV-015` disabled).
- **Dependencies:** API: `/api/v1/analytics/*`, `/labops/dashboard/`, `/researchops/dashboard/`, `/industryops/dashboard/`; DB: Read-only across all domain indexes; FE: `/dashboard/`, `/labops/dashboard/`, `/researchops/`, `/industryops/`.
- **Testing Requirements:** Formula reconciliation tests for all `38` metrics (`§4.1` [no standalone `AC-*` beyond `AC-XMOD-A`/`E`], `12` LabOps KPIs extending Phase-4 `AC-LAB-10`, `AC-RES-07`, `AC-IND-06`), `django-assert-num-queries` N+1 CI check.
- **Dependencies (Story):** `US-XMD-01`–`05`, `US-NTF-01`.
- **Definition of Completion:** `AC-LAB-10` (extended `12` Phase-8 LabOps KPIs), `AC-RES-07`, `AC-IND-06`, and `ANALYTICS_REPORTING_SPECIFICATION §4.1–§4.4` verified.

#### `US-ANA-02` — Permission-Scoped CSV, XLSX & PDF Standard Reports (`P0`) & Recurring Digests (`P2`)
- **Story ID:** `US-ANA-02` | **Epic ID:** `EP-ANA` | **Priority:** `P0` (4 standard exports) / `P2` (Wave 5 recurring emailed digests & read replicas)
- **User Role:** `institution_owner`, `department_head`, `lab_manager`, `research_coordinator`, `industry_relations_officer`
- **User Story:** As an authorized officer or manager (`analytics.reports.export`), I want to export Institutional Executive, LabOps, ResearchOps, and IndustryOps reports as sanitized CSV/XLSX/PDF files asynchronously, so that committee reviews run cleanly without blocking web servers. *(View-only `auditor` holds `analytics.dashboard.view` without export permissions.)*
- **Functional Requirements:** Async generation via Celery `imports_exports` → `data_exports` → private S3 signed URL (`tenants/{tid}/reports/...`), requiring `analytics.reports.export`, obeying `ScopeResolver` ceiling, escaping `=`, `+`, `-`, `@`, `\t`, `\r` in CSV outputs, auditing every request (`audit_logs`). (`P2`: scheduled weekly/monthly emailed PDF digests & read replicas deferred.)
- **Acceptance Criteria:** **Given** an authorized HOD with `analytics.reports.export` **When** triggering a module CSV/PDF export **Then** job queues asynchronously, `data_exports` reaches `READY`, download delivers Dept-scoped data only, and injected `=CMD()` strings render safely escaped `'=CMD()`.
- **Negative / Security Scenarios:** `read_only_user`/`lab_technician`/`faculty_member` without `.export` denied (`403`); cross-tenant export download returns `404`.
- **Dependencies:** API: `/api/v1/analytics/*` report export endpoints + `data_exports`; DB: `data_exports`, `audit_logs`, `file_records`; FE: `/reports/`.
- **Testing Requirements:** CSV formula sanitization test, role export scope test, Playwright `Journey #20`.
- **Dependencies (Story):** `US-ANA-01`, `US-PLT-04`.
- **Definition of Completion:** 4 standard exports & `Journey #20` pass.

---

### Epic `EP-NTF` — Notifications & Outbox Engine

- **Epic ID:** `EP-NTF`
- **Name:** Transactional Outbox & Multi-Channel Notifications
- **Business Objective:** Guarantee zero lost notifications across commits via PostgreSQL `outbox_events`, idempotent Celery workers, scheduled Beat reminders, and user preference controls.
- **Scope:** Outbox dispatcher + DLQ (`P0`), 30 `P0` in-app/email events (`P0`), Beat sweeps (`P0`), user notification center & category preferences (`P0`), 14 `P1` events (`P1`), SMS/WhatsApp (`P2`).
- **Dependencies:** `EP-PLT`, `EP-TNT`.
- **Priority:** `P0` (`14` events `P1`, SMS/WhatsApp `P2`)
- **Acceptance Conditions:** Rolled-back transactions write 0 outbox rows; duplicate worker runs write 1 notification; `SYSTEM_BILLING` & security alerts remain unmutable.

#### `US-NTF-01` — Transactional Outbox Dispatcher, Deduplication & Retry / DLQ (`P0`)
- **Story ID:** `US-NTF-01` | **Epic ID:** `EP-NTF` | **Priority:** `P0`
- **User Role:** System / SRE (`Celery Outbox & Notification Workers`)
- **User Story:** As a backend architect, I want all asynchronous domain events persisted inside the originating database transaction via `outbox_events` and claimed safely via `SKIP LOCKED`, so that notifications never send on rolled-back writes or get dropped when Redis briefly restarts.
- **Functional Requirements:** `OutboxService.publish()` asserts active transaction, inserts `outbox_events` (`UNIQUE (event_type, idempotency_key)`), sends `on_commit()` Celery hint + Beat 10s fallback sweep, claims via `claim_outbox_batch()` (`FOR UPDATE SKIP LOCKED`), enters `tenant_context(event.tenant_id)` as `labops_app`, records `outbox_processed_consumers`, retries email up to 5 times (`10s → 30s → 120s → 600s → 1800s`), transitions exhausted events to `DEAD_LETTER` + Sentry alert. Executes `30 P0` events across Platform/Billing/LabOps/ResearchOps/IndustryOps.
- **Acceptance Criteria:** **Given** a domain service raising an exception before commit **Then** zero `outbox_events` rows commit; **When** a valid transaction commits and worker crashes or runs twice **Then** `outbox_processed_consumers` ensures strictly single email/in-app notification delivery, and 5 SMTP failures mark `DEAD_LETTER`.
- **Negative / Security Scenarios:** Redis outage leaves events durable in PostgreSQL `outbox_events` and Beat sweep drains chronologically once Redis returns; emails omit raw PII/tokens/secrets.
- **Dependencies:** DB: `outbox_events`, `outbox_processed_consumers`, `claim_outbox_batch()`; Infra: Celery `outbox` & `notifications` pools, singleton Beat.
- **Testing Requirements:** Rollback atomicity test, duplicate consumer test, 5-retry `DEAD_LETTER` fault injection (`TESTING_STRATEGY §8`).
- **Dependencies (Story):** `US-TNT-01`.
- **Definition of Completion:** Outbox reliability & fault-injection suites pass (`INTEGRATION_ARCHITECTURE §4–9`, `NOTIFICATION_SPECIFICATION §2`).

#### `US-NTF-02` — Scheduled Beat Reminders, User Notification Inbox & Preferences (`P0`) + `P1`/`P2` Expansions
- **Story ID:** `US-NTF-02` | **Epic ID:** `EP-NTF` | **Priority:** `P0` (`30` events + preferences) / `P1` (`14` secondary events) / `P2` (SMS/WhatsApp)
- **User Role:** All Institutional Staff Members
- **User Story:** As an institutional staff member, I want an in-app notification inbox, daily deadline/expiry reminders without spam duplicates, and category mute preferences while always receiving critical billing and security notices, so that actionable alerts arrive reliably.
- **Functional Requirements:** Daily Beat sweeps (`labops.calibration.due_soon`/`overdue`, `researchops.milestone.approaching`/`overdue`, `industryops.mou.expiring` [evaluated in `tenants.timezone`, dedicated copy formatter, key `mou_exp:{mou_id}:{end_date.isoformat()}:{threshold}` (`60d`/`30d`/`7d`/`expired`), active `.mous.manage` `industry_relations_officer` + `institution_admin` + matching `campus_admin` for campus MoUs only, per-tenant isolation, safe retries, empty-recipient recovery per `M6-PO-07`], `industryops.internship.deadline_approaching` [inclusive `application_deadline - 3 days <= tenant_local_today <= application_deadline` via `tenants.timezone`, exact key `int_dl:{opportunity_id}:{application_deadline}:3d`, `In-App` & `Email` at `Normal` priority, existing `INDUSTRY_MOUS` category and no `INTERNSHIPS` category per `M6-PO-02` Option A], `billing.subscription.renewal_due`/`grace_entered`/`expired`) protected by `notifications.dedup_key` (date-stamped per cycle for MoU/milestone/internship deadline alerts); `GET /notifications/`, `/read/`, `/read-all/`, `GET / PUT /notifications/preferences/` across 10 categories; mandatory security & `SYSTEM_BILLING` bypass opt-out. (`P1`: remaining 14 informative events; `P2`: SMS/WhatsApp DLT adapters.)
- **Acceptance Criteria:** **Given** user muted `BOOKINGS` emails **When** booking alert fires **Then** in-app renders (if enabled) and email skips; **When** `billing.subscription.grace_entered` fires **Then** email still delivers to admins regardless of mute preference, and repeated Beat sweeps with same `dedup_key` produce 0 duplicates.
- **Negative / Security Scenarios:** User A reading/marking User B's `notification_id` returns `404`; cross-tenant membership notification impossible under RLS.
- **Dependencies:** API: `/api/v1/notifications/*`; DB: `notifications`, `notification_preferences`; FE: Notification bell drawer + `/notifications/`.
- **Testing Requirements:** `dedup_key` idempotency test, preference mute + mandatory override test (`AC-RES-04`, `AC-IND-02`, `AC-IND-03`).
- **Dependencies (Story):** `US-NTF-01`.
- **Definition of Completion:** Notification APIs, Beat sweeps, and preference rules pass (`NOTIFICATION_SPECIFICATION §3–4`).

---

### Epic `EP-SEC` — Security, Privacy & Compliance

- **Epic ID:** `EP-SEC`
- **Name:** Application Security, DPDP Privacy Controls & Audit Compliance
- **Business Objective:** Harden endpoints against OWASP Top 10 / ASVS risks and implement India DPDP engineering workflows (archival exports, correction, anonymization/erasure, termination purge) pending legal contract sign-off.
- **Scope:** Upload/CSV sanitization & optional ClamAV quarantine, HTTP security headers & rate limits, DPDP self-service `FULL_TENANT_ARCHIVE` exports & individual PII anonymization (`P0`), terminated tenant purge (`P0`/`P1`), OWASP verification suite (`P0`), legal drafts (**`REQUIRES LEGAL REVIEW`**).
- **Dependencies:** `EP-PLT`, `EP-AUT`, `EP-TNT`.
- **Priority:** `P0` (Legal/Security approvals noted)
- **Acceptance Conditions:** Zero Critical/High CVEs or OWASP failures; `EXPIRED_RESTRICTED` export pathway verified; erasure preserves non-PII financial/equipment ledger integrity.

#### `US-SEC-01` — Input Validation, Security Headers, Rate Limits & Safe Output Controls (`P0`)
- **Story ID:** `US-SEC-01` | **Epic ID:** `EP-SEC` | **Priority:** `P0` *(Rate limits & ClamAV **`PROPOSED` — `REQUIRES SECURITY APPROVAL`**)*
- **User Role:** System / Application Security Engineer
- **User Story:** As a security engineer, I want strict HSTS/CSP/nosniff headers, allowlisted filtering/ordering, Redis rate limiting, sanitized Sentry/structured logging, and CSV formula escaping enforced globally, so that common injection, XSS, and credential abuse vectors fail cleanly.
- **Functional Requirements:** Security headers (`CSP`, `HSTS`, `X-Content-Type-Options: nosniff`, `frame-ancestors 'none'`, `Referrer-Policy`), ordering/filter field allowlists (`400` on invalid), Redis rate limits returning `429 + Retry-After`, Sentry `send_default_pii = False` + token/password scrubber, CSV cell escaping (`=`, `+`, `-`, `@`, `\t`, `\r`).
- **Acceptance Criteria:** **Given** unsafe SQL injection string in `?ordering=` or `<script>` payload in JSON/upload **When** submitted to API **Then** query rejects with `400 VALIDATION_ERROR` and exported CSVs neutralize `=HYPERLINK(...)` cells cleanly.
- **Negative / Security Scenarios:** Attempted `.svg` upload blocked (`415`); automated log scanner verifies zero JWTs, `mfa_secret_encrypted`, or raw passwords in stdout/Sentry (`TESTING_STRATEGY §7`).
- **Dependencies:** API: Middleware/DRF filters & `EXPORT` serializer mixins; Infra: Reverse proxy headers & Redis limiter; FE: CSP-compatible Next.js build.
- **Testing Requirements:** Complete OWASP-guided security verification matrix (`TESTING_STRATEGY §7`).
- **Dependencies (Story):** `US-PLT-04`, `US-AUT-02`.
- **Definition of Completion:** All 10 security matrix checks pass without claiming external OWASP certification.

#### `US-SEC-02` — DPDP Institutional Data Export, Correction, Erasure & Termination Lifecycle (`P0`/`P1`)
- **Story ID:** `US-SEC-02` | **Epic ID:** `EP-SEC` | **Priority:** `P0` (Self-service export & correction/anonymization) / `P1` (Scheduled post-termination automated purge) — **`REQUIRES LEGAL REVIEW`**
- **User Role:** `institution_owner`, `institution_admin`, `platform_super_admin`
- **User Story:** As an `institution_owner`, I want self-service full institutional data export (`ZIP_JSON`/`CSV` — available even after subscription expiry), profile correction, and individual PII anonymization preserving immutable financial/equipment history, so that institutional data rights operate cleanly under Indian DPDP expectations.
- **Functional Requirements:** `POST /api/v1/organization/exports/` (`FULL_TENANT_ARCHIVE`, `CSV`/`PDF`/`ZIP_JSON` via Celery `imports_exports`, signed download, active during `EXPIRED_RESTRICTED`); audited `PATCH` corrections; individual PII erasure via irreversible anonymization (`redacted_<uuid>`) preserving non-PII `stock_transactions`/`audit_logs`/`funding_transactions`; `TERMINATED` post-window purge retaining statutory GST invoices (`billing_invoices`, `payment_transactions`) and `platform_audit_logs`.
- **Acceptance Criteria:** **Given** a tenant in `EXPIRED_RESTRICTED` or an approved individual erasure request **When** owner triggers `FULL_TENANT_ARCHIVE` export **Then** export succeeds with valid signed URL; **When** erasing individual user PII **Then** auth/PII fields redact to `redacted_<uuid>` and sessions revoke without corrupting ledger history.
- **Negative / Security Scenarios:** Non-Owner/non-Admin callers (including view-only `auditor`) and non-`TENANT` scopes denied `organization.exports.manage` (`403`); legal notice/DPA/Privacy Policy/Terms/minor-student clauses blocked for production until legal counsel review (`DATA_PRIVACY.md §18–20`).
- **Dependencies:** API: `/api/v1/organization/exports/*`, erasure admin command/service; DB: `data_exports`, `users`, `student_profiles`, `billing_invoices`; FE: `/organization/exports/`.
- **Testing Requirements:** Export while expired (`AC-SUB-03`), anonymization integrity test, legal checklist review.
- **Dependencies (Story):** `US-PLT-04`, `US-BIL-02`.
- **Definition of Completion:** Export & anonymization controls tested; **`REQUIRES LEGAL REVIEW`** signed before commercial go-live.

---

### Epic `EP-OPS` — Deployment, Observability & Disaster Recovery

- **Epic ID:** `EP-OPS`
- **Name:** Infrastructure, CI/CD, Observability & DR Operations
- **Business Objective:** Deploy the containerized modular monolith safely inside India cloud infrastructure with automated CI/CD gates, startup configuration validation, encrypted WAL PITR backups, and verified restore drills.
- **Scope:** India-region staging & production topology, same-origin reverse proxy, `k6`/`Locust` load verification, Sentry/uptime monitoring, automated PITR & S3 versioning + DB/S3 skew check, staging restore drills, runbooks (`P0`).
- **Dependencies:** All `P0` functional epics (`EP-PLT` through `EP-SEC`), **`REQUIRES INFRASTRUCTURE APPROVAL`**.
- **Priority:** `P0`
- **Acceptance Conditions:** Staging matches production RLS/PgBouncer/Redis/Celery/S3 architecture; zero unresolved Critical security issues; >=1 full PostgreSQL + S3 staging restore drill passed; load test passes release thresholds.

#### `US-OPS-01` — Containerized Same-Origin Deployment, Startup Guards & Observability (`P0`)
- **Story ID:** `US-OPS-01` | **Epic ID:** `EP-OPS` | **Priority:** `P0` *(Hosting/Email/APM vendors **`UNRESOLVED` — `REQUIRES INFRASTRUCTURE APPROVAL`**)*
- **User Role:** DevOps / SRE Engineer
- **User Story:** As an SRE engineer, I want Next.js, Django/Gunicorn, isolated Celery worker pools, singleton Beat, PgBouncer, Redis TLS, and private S3 deployed inside an India cloud VPC behind a same-origin TLS reverse proxy with fail-fast startup validation, so that cookies, RLS, and queues run securely in staging and production.
- **Functional Requirements:** Reverse proxy routes `app.<domain>/api/v1/*` → Django & `/*` → Next.js; internal SSR cookie forward; `labops_migrator` absent from runtime web/worker containers; startup check fails boot if `DJANGO_DEBUG=True` or `COOKIE_SECURE=False` in stg/prod or `labops_app` holds `rolbypassrls = true`; separate `outbox,notifications` vs `imports_exports,scheduled` Celery queues; singleton Beat; `/health/live/` + `/health/ready/` checks; scrubbed Sentry (`X-Request-ID`).
- **Acceptance Criteria:** **Given** staging/prod containers booting **When** intentionally setting `COOKIE_SECURE=False` or granting `BYPASSRLS` to `labops_app` **Then** Django startup aborts immediately; **When** configured properly **Then** `/health/ready/` verifies PG (`labops_app`) + Redis and reverse proxy serves auth cookies over HTTPS cleanly.
- **Negative / Security Scenarios:** Redis cache sharing `CELERY_BROKER_URL` eviction dropped messages prevented by separate logical DB/`noeviction`; proxy rejects bodies >25 MB.
- **Dependencies:** `DEPLOYMENT_ARCHITECTURE.md §3–9`, `ENVIRONMENT_CONFIGURATION.md §1–5`.
- **Testing Requirements:** Startup misconfig abort tests, staging smoke & Playwright E2E gate (`CI Stages 8–12`).
- **Dependencies (Story):** `US-SEC-01`, `US-ANA-01`.
- **Definition of Completion:** Infrastructure approved, staging operational, startup guards passing.

#### `US-OPS-02` — Performance Benchmarking & CI Quality Gates (`P0`)
- **Story ID:** `US-OPS-02` | **Epic ID:** `EP-OPS` | **Priority:** `P0` *(Thresholds & `k6`/`Locust` **`PROPOSED` — `REQUIRES PRODUCT OWNER APPROVAL`**)*
- **User Role:** QA Architect / SRE Engineer
- **User Story:** As a QA architect, I want staging `k6`/`Locust` baseline, burst, contention, saturation, and soak tests plus blocking CI lint/type/DAG/RLS/OpenAPI/Playwright gates, so that concurrency or query regressions never reach paying pilot institutions.
- **Functional Requirements:** Execute all 5 `k6`/`Locust` scenarios (`PERFORMANCE_REQUIREMENTS §7`) across 10+ synthetic multi-campus tenants; audit `pg_stat_statements` for sequential scans (>10k rows); verify Celery queue lag & Redis cache stability; run all 13 CI stages including 20 Playwright desktop/mobile E2E + `@axe-core/playwright` checks.
- **Acceptance Criteria:** **Given** 10+ synthetic multi-campus staging tenants under baseline & 3x burst load **When** load suite finishes **Then** measured p95/p99 latencies & SQL query counts satisfy approved **Mandatory Release Thresholds** and 0 race errors corrupt DB invariants.
- **Negative / Security Scenarios:** Removing PgBouncer isolation or introducing N+1 regression fails CI `django-assert-num-queries` gate.
- **Dependencies:** `PERFORMANCE_REQUIREMENTS.md §2, §7–8`, `TESTING_STRATEGY.md §9–10`.
- **Testing Requirements:** Signed staging benchmark report + CI green run.
- **Dependencies (Story):** `US-OPS-01`, `US-ANA-01`.
- **Definition of Completion:** Pre-pilot performance gate (`PERFORMANCE_REQUIREMENTS §8`) signed.

#### `US-OPS-03` — Encrypted WAL PITR Backups, Skew Reconciliation & Staging DR Drills (`P0`)
- **Story ID:** `US-OPS-03` | **Epic ID:** `EP-OPS` | **Priority:** `P0` *(RPO/RTO/retention **`PROPOSED` — `REQUIRES INFRASTRUCTURE APPROVAL`**)*
- **User Role:** SRE / Database Administrator
- **User Story:** As an SRE engineer, I want encrypted automated daily DB snapshots + continuous WAL PITR, S3 object versioning with DB/S3 skew reconciliation, isolated single-tenant staging recovery runbooks, and pre-launch restore drills, so that we recover cleanly without destroying live tenants during a single-institution incident.
- **Functional Requirements:** Managed PG encrypted snapshots + continuous WAL PITR isolated from app IAM delete rights; S3 versioning; expand-and-contract migration rule prohibiting destructive prod `DOWN`; DB/S3 missing/orphan reconciliation checks; single-tenant temporary clone extraction runbook (`BACKUP_DISASTER_RECOVERY §6`); pre-launch & monthly staging restore drills validating `pg_checksums`, `FORCE RLS`, and `EXCLUDE` constraints.
- **Acceptance Criteria:** **Given** latest production-like staging snapshot + WAL stream + versioned S3 **When** executing full restore drill to isolated DB **Then** RLS suite passes, ledger row counts match, S3 skew check flags any post-$T_0$ gap cleanly, and measured RTO is logged.
- **Negative / Security Scenarios:** `labops_app` & `labops_platform_admin` denied IAM delete permission on backup vault; single-tenant rewind never runs full-cluster PITR overwrite on live DB.
- **Dependencies:** `BACKUP_DISASTER_RECOVERY.md §1–9`, `ACCEPTANCE_CRITERIA.md §8`.
- **Testing Requirements:** Signed pre-launch DR drill log (`BACKUP_DISASTER_RECOVERY §8`).
- **Dependencies (Story):** `US-OPS-01`.
- **Definition of Completion:** Gate #4 of Minimum Pilot Readiness (`ACCEPTANCE_CRITERIA §8`) verified & signed.

---

## 3. Master Story Count & Traceability Summary

| Epic ID | Story IDs | Total Stories | `P0` | `P1`/`P2` (or Mixed) | Primary Spec Traceability |
|---|---|---:|---:|---:|---|
| `EP-PLT` | `US-PLT-01`–`05` | `5` | `5` | `0` | `MULTI_TENANCY`, `SECURITY`, `API_SPEC §3`, `AC-PLT-01,04,05` |
| `EP-AUT` | `US-AUT-01`–`05` | `5` | `4` | `1` (`US-AUT-05` `P2`) | `AUTH_AUTHZ`, `API_SPEC §2`, `AC-PLT-02,03,05,07` |
| `EP-TNT` | `US-TNT-01`–`02` | `2` | `2` | `0` | `MULTI_TENANCY`, `DATABASE_CONSTRAINTS`, `AC-PLT-06` |
| `EP-LAB` | `US-LAB-01`–`09` | `9` | `8` | `1` (`US-LAB-09` `P1`/`P2`) | `LABOPS_SPEC`, `API_SPEC §4`, `AC-LAB-01`–`10` *(Phase-4 basic dashboard per `GOV-037`)* |
| `EP-RES` | `US-RES-01`–`06` | `6` | `5` | `1` (`US-RES-06` `P1`/`P2`) | `RESEARCHOPS_SPEC`, `API_SPEC §5`, `AC-RES-01`–`07` |
| `EP-IND` | `US-IND-01`–`06` | `6` | `5` | `1` (`US-IND-06` `P1`/`P2`) | `INDUSTRYOPS_SPEC`, `API_SPEC §6`, `AC-IND-01`–`06` *(incl. Phase-6 operational dashboard `M6-PO-03`)* |
| `EP-XMD` | `US-XMD-01`–`05` | `5` | `5` | `0` | `BUSINESS_LOGIC §4`, `INTEGRATION_ARCH`, `AC-XMOD-A`–`E` |
| `EP-BIL` | `US-BIL-01`–`03` | `3` | `2` | `1` (`US-BIL-03` `P1`/`P2`) | `SUBSCRIPTION_BILLING`, `AC-SUB-01`–`03` |
| `EP-ANA` | `US-ANA-01`–`02` | `2` | `1` | `1` (Mixed `P0`+`P2`) | `ANALYTICS_REPORTING`, `AC-LAB-10`, `AC-RES-07`, `AC-IND-06` |
| `EP-NTF` | `US-NTF-01`–`02` | `2` | `1` | `1` (Mixed `P0`+`P1`/`P2`) | `NOTIFICATION_SPEC`, `INTEGRATION_ARCH` |
| `EP-SEC` | `US-SEC-01`–`02` | `2` | `1` | `1` (Mixed `P0`+`P1`) | `SECURITY_SPEC`, `DATA_PRIVACY`, `TESTING_STRATEGY §7` |
| `EP-OPS` | `US-OPS-01`–`03` | `3` | `3` | `0` | `DEPLOYMENT_ARCH`, `ENV_CONFIG`, `BACKUP_DR`, `PERF_REQ` |
| **Total** | **50 Unique Stories** | **`50`** | **`42`** pure `P0` | **`8`** (`P1`/`P2` or mixed) | Full traceability across Waves 1–6 |
