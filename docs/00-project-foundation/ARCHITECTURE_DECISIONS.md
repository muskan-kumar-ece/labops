# LabOps — Architecture Decision Records (ADR Log)

**Document Status:** Active (Wave 1 — Foundation)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)  
**Related Index:** [DOCUMENTATION_INDEX.md](./DOCUMENTATION_INDEX.md)  
**Scope:** Resolves architectural, domain, security, database, and commercial ambiguities identified during the initial documentation audit before Wave 2–3 system, database, and API specification lock.

---

## 1. Purpose and Governance

This register documents foundational architectural decisions for the unified **LabOps** SaaS platform (`LabOps`, `ResearchOps`, and `IndustryOps`).

### Status Definitions

| Status | Meaning |
|---|---|
| **Accepted** | Explicitly grounded in locked Master PRD requirements or documented project-owner directives. |
| **Proposed** | Recommended engineering/product default where the Master PRD is ambiguous, contradictory, or silent; requires explicit project-owner approval before locking Wave 2–3 database/API contracts. |
| **Rejected** | Evaluated and explicitly excluded. |
| **Superseded** | Replaced by a later ADR. |

### ADR Summary Register

| ID | Title | Status | Master PRD Reference |
|---|---|---|---|
| [ADR-001](#adr-001--master-prd-location) | Master PRD Location | **Accepted** | Entire PRD; Wave 1 §1 |
| [ADR-002](#adr-002--canonical-naming-convention) | Canonical Naming Convention | **Accepted** *(Wave 2 §2)* | Sec 6.1, 8.4, 8.5, 10, 12, 13.2 |
| [ADR-003](#adr-003--student-accounts-and-subscription-limits) | Student Accounts and Subscription Limits | **Accepted** *(Wave 2 §2)* | Sec 3.3, 4.1, 7.3 |
| [ADR-004](#adr-004--authentication-onboarding-and-tenant-switching) | Authentication, Onboarding and Tenant Switching | **Accepted** *(TTL defaults subject to security review)* | Sec 8.2, 8.5, 9.3, 12.1, 13.1, 13.3, 14, 20 |
| [ADR-005](#adr-005--platform-super-admin-and-postgresql-rls) | Platform Super Admin and PostgreSQL RLS | **Accepted** *(Wave 2 §2)* | Sec 3.3, 9.3, 10.2, 14 |
| [ADR-006](#adr-006--campus-and-department-hierarchy) | Campus and Department Hierarchy | **Accepted** *(Wave 2 §2)* | Sec 7.3, 9.2, 9.4, 10.6, 10.8 |
| [ADR-007](#adr-007--institution-relationships) | Institution Relationships | **Accepted** *(Wave 2 §2)* | Sec 9.1, 10.2 |
| [ADR-008](#adr-008--student-projects-and-research-profiles) | Student Projects and Research Profiles | **Accepted** *(Updated `GOV-004` `2026-11-27` & `2026-12-29`)* | Sec 4.1B, 6.1, 10.4, 10.8, 12.3 |
| [ADR-009](#adr-009--industryops-external-company-access) | IndustryOps External Company Access | **Accepted** *(Wave 2 §2)* | Sec 3.3, 4.1C, 10.5 |
| [ADR-010](#adr-010--cross-module-relationships-and-transactional-outbox) | Cross-Module Relationships and Transactional Outbox | **Accepted** *(Wave 2 §2)* | Sec 5, 10.2–10.8, 11.4 |
| [ADR-011](#adr-011--booking-conflicts-and-asset-lifecycle) | Booking Conflicts and Asset Lifecycle | **Accepted** *(`FOLLOW_LAB_LOCK` Approved Default via `GOV-009`, `2026-11-27`)* | Sec 10.1, 10.3, 10.7, 13.2 |
| [ADR-012](#adr-012--commercial-rules-and-mvp-import-scope) | Commercial Rules and MVP Import Scope | **Partially Approved (`2026-11-27` & `2026-12-29`)** *(Framework/tiers/add-ons/`max_research_projects`/`max_student_projects`/`max_innovation_projects` policy & lifecycle unlock/15d restricted grace/PO tax-exclusive approved via `GOV-001`–`006`; prices/numeric caps/`G4-Q4`–`Q5` packaging/post-grace/CA GST pending)* | Sec 7.2–7.4, 14, 17, 20, 22 |

---

## ADR-001 — Master PRD Location

### 1. ADR Identifier
`ADR-001`

### 2. Title
Master PRD Location

### 3. Status
**Accepted** *(Justified by explicit project-owner directive in Wave 1 §1: keep the original Master PRD as primary source of truth without creating duplicates.)*

### 4. Context
The project's authoritative specification was initially saved at [docs/labops-master-prd-architecture.md](../labops-master-prd-architecture.md). The target documentation directory layout in the audit prompt lists `docs/00-project-foundation/MASTER_PRD.md`, creating potential ambiguity over whether to copy, move, or maintain two PRD files.

### 5. Problem Statement
Where should the canonical Master PRD live so all technical specifications reference one single source of truth without duplication or drift?

### 6. Considered Alternatives
1. **Copy `labops-master-prd-architecture.md` into `00-project-foundation/MASTER_PRD.md`:** High risk of diverging edits across two files; violates no-duplication principle.
2. **Move/rename `labops-master-prd-architecture.md` to `00-project-foundation/MASTER_PRD.md`:** Clean folder symmetry, but alters an existing user-created artifact path that external tools or links may already reference.
3. **Keep `docs/labops-master-prd-architecture.md` canonical and reference it from `DOCUMENTATION_INDEX.md`:** Zero duplication, preserves original path, and keeps `00-project-foundation/MASTER_PRD.md` omitted (or only a pointer if strictly requested later).

### 7. Recommended Decision
- Retain [docs/labops-master-prd-architecture.md](../labops-master-prd-architecture.md) as the single canonical Master PRD file.
- Do **not** create a duplicate `docs/00-project-foundation/MASTER_PRD.md`.
- Register and link `docs/labops-master-prd-architecture.md` as Priority 1 in [DOCUMENTATION_INDEX.md](./DOCUMENTATION_INDEX.md).
- If a file at `00-project-foundation/MASTER_PRD.md` is later required by external tooling, it may only be added as a one-line pointer referencing `../labops-master-prd-architecture.md`.

### 8. Technical Justification
Single-source-of-truth discipline eliminates synchronization bugs between parallel copies of a 1,931-line requirements specification while preserving existing paths.

### 9. Implementation Consequences
- Every downstream specification in `01-architecture/` through `11-project-management/` must cite `../labops-master-prd-architecture.md` directly.
- Documentation CI/lint checks (when introduced) should verify no duplicate PRD file exists.

### 10. Security Implications
None directly; avoids conflicting security requirements across duplicate PRD copies.

### 11. Database Implications
None.

### 12. Related Documents
- [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)
- [DOCUMENTATION_INDEX.md](./DOCUMENTATION_INDEX.md)
- [PROJECT_OVERVIEW.md](./PROJECT_OVERVIEW.md)

---

## ADR-002 — Canonical Naming Convention

### 1. ADR Identifier
`ADR-002`

### 2. Title
Canonical Naming Convention Across Backend, Frontend, Database, APIs, and Permissions

### 3. Status
**Accepted** *(Approved by Project Owner in Wave 2 §2: canonical namespaces `labops`, `researchops`, `industryops`, and `assets` as canonical backend/DB/API noun with "Equipment & Assets" permitted in UI labels.)*

### 4. Context
The Master PRD uses inconsistent terms across layers:
- Module prefixes: `researchops` and `industryops` in Django apps ([Sec 8.4](../labops-master-prd-architecture.md#L595-L602)) and Next.js routes ([Sec 8.5](../labops-master-prd-architecture.md#L646-L655)), vs. `/research/` and `/industry/` in API paths ([Sec 12.3–12.4](../labops-master-prd-architecture.md#L1130-L1156)) and `research.*` / `industry.*` in RBAC permission examples ([Sec 13.2](../labops-master-prd-architecture.md#L1214-L1220)).
- Equipment vs. Assets: UI navigation and Next.js routes use `Equipment` / `equipment/` ([Sec 6.1](../labops-master-prd-architecture.md#L333), [Sec 8.5](../labops-master-prd-architecture.md#L639)), while Django apps, DB tables, APIs, and permissions use `assets` ([Sec 8.4](../labops-master-prd-architecture.md#L588), [Sec 10.3](../labops-master-prd-architecture.md#L800), [Sec 12.2](../labops-master-prd-architecture.md#L1119), [Sec 13.2](../labops-master-prd-architecture.md#L1205)).
- Tenant vs. Organization: Django app `organizations/` and Next.js `/organization/` vs. DB table `tenants` and API `/api/v1/tenants/`.
- IndustryOps `engagements/` appears in Django/Next.js trees ([Sec 8.4–8.5](../labops-master-prd-architecture.md#L609-L661)), whereas DB tables use `company_interactions` + `collaboration_outcomes` and APIs list `/interactions/` + `/outcomes/`.
- DB tables `inventory_locations`, `stock_adjustments`, and `purchase_records` ([Sec 10.3](../labops-master-prd-architecture.md#L812-L816)) have no listed API endpoints in [Sec 12.2](../labops-master-prd-architecture.md#L1115-L1128).

### 5. Problem Statement
How should module namespaces, resource nouns, URLs, table names, and permission strings be standardized so code, APIs, OpenAPI schemas, and docs share one predictable taxonomy?

### 6. Considered Alternatives
1. **Leave mixed prefixes (`/research/` in APIs, `/researchops/` in frontend):** Causes cognitive friction, mismatched permission keys, and brittle OpenAPI-to-TypeScript feature mapping.
2. **Rename everything to short names (`lab`, `research`, `industry`):** Breaks alignment with the product's explicit three-module identity (`LabOps`, `ResearchOps`, `IndustryOps`).
3. **Standardize on full module slugs (`labops`, `researchops`, `industryops`) and canonical domain nouns (`assets`, `tenants`), keeping friendly UI labels:** Aligns every engineering layer while preserving natural user copy.

### 7. Recommended Decision
Adopt the following canonical naming matrix:

| Layer | LabOps Module | ResearchOps Module | IndustryOps Module | Shared Tenancy / Org |
|---|---|---|---|---|
| **Django App Package** | `apps.labops.*` | `apps.researchops.*` | `apps.industryops.*` | `apps.organizations` (owns `Tenant`, `Campus`, `Department`, `InstitutionRelationship`), `apps.accounts`, `apps.permissions` |
| **Next.js Route Prefix** | `/labops/...` | `/researchops/...` | `/industryops/...` | `/organization/...` (UI navigation section) |
| **API v1 Path Prefix** | `/api/v1/labops/...` | `/api/v1/researchops/...` | `/api/v1/industryops/...` | `/api/v1/organization/...` (`/profile/`, `/campuses/`, `/departments/`, `/memberships/`, `/invitations/`, `/roles/`, `/audit-logs/`, `/exports/`, with `/api/v1/tenants/current/` alias) & `/api/v1/platform/...` |
| **RBAC Permission Prefix** | `labops.<resource>.<action>` | `researchops.<resource>.<action>` | `industryops.<resource>.<action>` | `organization.*` (tenant profile, campuses, departments, members, roles), `platform.*` (super-admin), `billing.*`, `reports.*`, `audit.*` |
| **Database Tables** | `snake_case` plural (`assets`, `laboratories`, etc.) | `snake_case` plural (`research_projects`, `faculty_profiles`, etc.) | `snake_case` plural (`companies`, `mou_agreements`, etc.) | `tenants`, `campuses`, `departments`, `memberships` |

Additional canonical noun & missing-endpoint resolutions:
- **Equipment / Assets:** Use `assets` across Django (`apps.labops.assets`), PostgreSQL (`assets`, `asset_categories`, `asset_documents`, `asset_transfers`, `asset_status_history`, `asset_assignments`), API (`/api/v1/labops/assets/`), Next.js routes (`/labops/assets/`), and permissions (`labops.assets.*`). User-facing labels and headings may display **"Equipment & Assets"**.
- **IndustryOps Engagements vs. Outcomes:** Replace vague `engagements` module/route naming with explicit resources matching DB tables: `interactions` (`/api/v1/industryops/companies/{id}/interactions/`), `visits` (`/api/v1/industryops/visits/`), `expert_sessions` (`/api/v1/industryops/expert-sessions/`), and `outcomes` (`/api/v1/industryops/outcomes/`).
- **Missing LabOps Inventory & Purchasing APIs:** Add explicit REST endpoints under `/api/v1/labops/`:
  - `/api/v1/labops/inventory-locations/` (`inventory_locations`)
  - `/api/v1/labops/stock-adjustments/` (`stock_adjustments`)
  - `/api/v1/labops/purchase-records/` (`purchase_records`)
  - `/api/v1/labops/calibration-providers/` (`calibration_providers`)
  - `/api/v1/labops/assets/{id}/assignments/` (`asset_assignments`)
- **Missing ResearchOps Profile APIs:** Standardize `/api/v1/researchops/faculty-profiles/` (`faculty_profiles`) and `/api/v1/researchops/student-profiles/` (`student_profiles`).
- **Domain Events:** Prefix domain events uniformly with module namespace: `labops.*`, `researchops.*`, `industryops.*`, `billing.*`, `organization.*`, `platform.*`.

### 8. Technical Justification
Uniform prefixes eliminate mental translation between `/research/` APIs, `researchops/` frontend folders, and `research.*` permissions; explicit `assets` naming prevents split identifiers across DB, URLs, and QR routing; and registering all missing endpoints closes table-to-API gaps before OpenAPI generation.

### 9. Implementation Consequences
- Supersedes the mismatched `/research/` and `/industry/` API paths and `/labops/equipment/` route in the Master PRD once approved.
- `drf-spectacular` OpenAPI tags and generated TypeScript API client hooks follow `labops`, `researchops`, `industryops`, and shared core tags cleanly.
- Permission seed fixtures and migration seeders must use `researchops.*` and `industryops.*`.

### 10. Security Implications
Consistent `<module>.<resource>.<action>` permission naming lowers the risk of misconfigured RBAC checks or drifted permission string lookups in DRF permission classes.

### 11. Database Implications
Database tables keep clean `snake_case` plural names without redundant module table prefixes (table collisions are avoided because domain nouns are distinct across modules, except `*_documents` which are already module-prefixed: `asset_documents`, `research_documents`, `industry_documents`, or unified via `file_records`).

### 12. Related Documents
- [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (Sections 6.1, 8.4, 8.5, 10, 12, 13.2)
- `01-architecture/MODULE_DEPENDENCIES.md` *(Planned)*
- `05-api/API_SPECIFICATION.md` *(Planned)*

---

## ADR-003 — Student Accounts and Subscription Limits

### 1. ADR Identifier
`ADR-003`

### 2. Title
Student Accounts, Participant Profiles, and Subscription User Seat Limits

### 3. Status
**Accepted** *(Approved by Project Owner in Wave 2 §2: institution-managed `student_profiles` require no MVP login and do not consume licensed staff seats; staff/operators count toward licensed seats; future student portal compatibility preserved.)*

### 4. Context
The Master PRD defines `Student` as a user role ([Sec 3.3](../labops-master-prd-architecture.md#L136)), includes student project registration ([Sec 4.1B](../labops-master-prd-architecture.md#L198)) and student internship tracking/applications ([Sec 4.1C](../labops-master-prd-architecture.md#L239-L240)), yet sets proposed subscription `Users` limits to `25` (Campus), `75` (Professional), and `200` (Institution Plus) ([Sec 7.3](../labops-master-prd-architecture.md#L451)).

### 5. Problem Statement
Typical colleges have 500–5,000+ students. If every student participating in a capstone project or internship requires a login account counted toward the 25/75/200 `Users` cap, almost no institution fits within Campus or Professional plans. How should MVP separate operational platform seats from student participation records?

### 6. Considered Alternatives
1. **Count students inside the 25/75/200 `Users` limit:** Makes ResearchOps student projects and IndustryOps internships commercially unusable for target engineering colleges.
2. **Allow unlimited authenticated `Student` login accounts in MVP at no extra charge:** Expands MVP attack surface, support load, onboarding complexity, and password/MFA/abuse risk before Phase 7 launch.
3. **Separate Licensed Staff/Operator Accounts from Institution-Managed Student Profiles (`student_profiles`):** Staff/faculty/technicians/officers hold licensed login accounts counted against plan limits; student participation in MVP runs through institution-managed `student_profiles` without requiring direct student logins, while preserving a clean upgrade path for an optional future Student Portal.

### 7. Recommended Decision
Adopt a two-tier identity & seat model for MVP:

1. **Licensed Staff / Operator Accounts (`memberships` counted toward `max_users` quota):**
   - Applies to active `memberships` holding operational/administrative roles: Institution Owner, Institution Administrator, University Administrator, Campus Administrator, Department Head, Laboratory In-charge, Lab Technician, Faculty Member, Research Coordinator, Research Director, Industry Relations Officer, Placement Officer, Auditor / Read-only User, and custom staff roles.
   - `Platform Super Admin` accounts do not belong to tenant staff quotas.
   - Invited/pending or deactivated (`SUSPENDED` / `REVOKED`) memberships do not count once deactivated (active seat count is enforced at invite creation and reactivation).
2. **Student Participant Records (`student_profiles` — NOT counted toward `max_users` quota):**
   - Represent enrolled students participating in `research_projects` (`STUDENT_PROJECT` / `FACULTY_RESEARCH` / `INNOVATION`) and `student_internships` / `internship_applications`.
   - Managed by authorized Faculty, Research Coordinators, Department Heads, and Placement/Industry Officers (including CSV/bulk import support).
   - Students do **not** require direct platform login credentials in MVP.
3. **Future Student Portal Compatibility:**
   - Include a nullable `membership_id` foreign key on `student_profiles` (unique per tenant when non-null) and keep `Student` reserved in the role catalog (`is_portal_role = true` / disabled for login in MVP unless explicitly enabled in a future plan tier).
   - Separate entitlement keys in `subscription_entitlements`: `max_staff_users` (25 / 75 / 200) and `max_student_profiles` (configurable, e.g., generous soft/hard cap or unlimited in MVP, pending commercial validation).

### 8. Technical Justification
Decoupling `student_profiles` from authentication `users`/`memberships` preserves the ₹19,999–₹69,999 unit economics, eliminates massive bulk-user onboarding friction during a 12-week MVP build, and enables zero-migration activation of self-service student logins in post-MVP Wave 3/4.

### 9. Implementation Consequences
- `research_project_members`, `internship_applications`, and `student_internships` reference `student_profiles(id)` rather than assuming every student has a `users` row.
- Entitlement checks enforce `max_staff_users` on staff invitation/activation endpoints.
- Student-facing self-service UI routes (if any were implied by "student applies") operate as officer/faculty-entered records in MVP; self-service student portal becomes a post-MVP feature toggle.

### 10. Security Implications
Significantly reduces credential-stuffing, account-takeover, and student PII exposure risk during MVP launch by keeping login surfaces limited to vetted institutional staff.

### 11. Database Implications
Requires adding `student_profiles` (tenant-scoped, linked to `campus_id`, `department_id`, and optional nullable `membership_id`) and updating `research_project_members` / `internship_applications` / `student_internships` FKs accordingly.

### 12. Related Documents
- [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (Sections 3.3, 4.1, 7.3)
- [ADR-008](#adr-008--student-projects-and-research-profiles)
- [ADR-012](#adr-012--commercial-rules-and-mvp-import-scope)
- `06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md` *(Planned)*

---

## ADR-004 — Authentication, Onboarding and Tenant Switching

### 1. ADR Identifier
`ADR-004`

### 2. Title
Authentication Token Transport, Onboarding Model, Next.js SSR Context, and Multi-Tenant Switching

### 3. Status
**Accepted** *(Approved by Project Owner in Wave 2 §2 with explicit security defaults: invite-only onboarding, `HttpOnly` cookies, rotating/revocable refresh tokens, CSRF, server-side tenant switching, and mandatory MFA for Platform Super Admins and Institution Owners/Admins in MVP. Exact 15-minute access-token and 7-day refresh-token TTLs remain subject to security review; expanding mandatory MFA to all staff is slated for post-MVP.)*

### 4. Context
The Master PRD requires short-lived JWT access tokens, refresh token rotation and revocation ([Sec 13.1](../labops-master-prd-architecture.md#L1185-L1187)), CSRF protections "where applicable" ([Sec 13.3](../labops-master-prd-architecture.md#L1232)), Next.js App Router ([Sec 8.5](../labops-master-prd-architecture.md#L620)), multi-tenant `memberships` ([Sec 10.2](../labops-master-prd-architecture.md#L771)), and strict refusal to trust frontend-supplied tenant IDs ([Sec 9.3](../labops-master-prd-architecture.md#L732)). Additionally, [Sec 20](../labops-master-prd-architecture.md#L1739) says "Users can register and authenticate" while [Sec 8.5](../labops-master-prd-architecture.md#L623-L625) omits a public registration route and [Sec 14](../labops-master-prd-architecture.md#L1278) uses admin-approved tenant onboarding.

### 5. Problem Statement
How are tokens stored and transmitted safely across browser + Next.js SSR + Django DRF, how do invited users register/onboard, and how does a user belonging to multiple institutions switch active tenant context without trusting client-side tenant headers?

### 6. Considered Alternatives
1. **Browser `localStorage` + `Authorization: Bearer` headers:** Vulnerable to XSS token theft; incompatible with Next.js Server Components during initial SSR rendering.
2. **Stateless JWT in `HttpOnly` cookies with client-supplied `X-Tenant-ID` header:** Clean SSR cookie forwarding, but relying on a raw frontend `X-Tenant-ID` header requires repeating membership checks everywhere and risks accidental trust if middleware misses a check.
3. **`HttpOnly`, `Secure`, `SameSite=Lax` cookies + Next.js BFF / cookie forwarding + server-bound `tenant_id` in JWT & refresh session + invite-only onboarding:** Eliminates JS token exposure, works natively with Next.js SSR, prevents CSRF via double-submit CSRF token + `SameSite=Lax`, and cryptographically binds `tenant_id` on the server.

### 7. Recommended Decision
1. **Onboarding Model (Invite-Only Registration):**
   - No unrestricted public signup for institutions or users.
   - Institutions are provisioned by Platform Administrators (per [Sec 14](../labops-master-prd-architecture.md#L1278)).
   - Institution/Campus Admins invite members via email; invitees visit `/accept-invite?token=...` (added under `(auth)/`) to register their account name/password (resolving [Sec 20](../labops-master-prd-architecture.md#L1739)'s registration requirement safely). Existing users invited to a second institution accept the invite to link a new `membership`.
2. **Token Storage & Transport:**
   - Django issues short-lived Access JWT (15 min default, subject to security review) and Refresh JWT (7 days default, subject to security review) inside **`HttpOnly; Secure; SameSite=Lax`** cookies (in local non-TLS dev, `Secure` gated by environment config).
   - **MFA Policy (Wave 2 §2 Project-Owner Security Default):** MFA (TOTP authenticator app) is **mandatory** in MVP for `Platform Super Admin`, `Institution Owner`, and `Institution Administrator` accounts, and optional for other roles; future product expansion will support tenant-wide mandatory MFA enforcement for all staff accounts.
   - Refresh tokens are tracked in DB (`user_sessions` / `refresh_tokens` family table) to enforce single-use rotation, reuse detection, and explicit logout/admin revocation.
   - Browser JavaScript never reads raw JWTs.
   - **CSRF Protection:** Required for all cookie-authenticated unsafe methods (`POST`, `PUT`, `PATCH`, `DELETE`) via Django CSRF cookie (`csrftoken`) + `X-CSRFToken` header validation + strict `Origin`/`Referer` checks.
3. **Next.js SSR & BFF Pattern:**
   - Next.js Server Components / Route Handlers read incoming request cookies server-side and forward `Cookie` (and `X-CSRFToken` on mutations via BFF route handlers or direct same-site API subdomain `api.<domain>` / `/api/*` reverse proxy) to Django without ever injecting tokens into HTML or client state.
   - Same-origin reverse proxy (e.g., `app.labops.in` serving Next.js and routing `/api/v1/*` to Django, or same eTLD+1 `api.labops.in` with strict cookie domain) avoids third-party cookie blocking.
4. **Server-Validated Multi-Tenant Switching Workflow:**
   1. User authenticates via `POST /api/v1/auth/login/` (email + password, plus MFA challenge if required).
   2. User queries `GET /api/v1/auth/memberships/` to list active institutional memberships (`tenant_id`, `tenant_name`, `roles`). (If user has exactly 1 active membership, login automatically binds it; if 0 active memberships, login denies tenant workspace access; if >1, user selects active tenant or defaults to `last_active_tenant_id`).
   3. User initiates switch via `POST /api/v1/auth/switch-tenant/` with `{ "tenant_id": "<uuid>" }`.
   4. Backend verifies an `ACTIVE` `memberships` row exists for `(user.id, tenant_id)` AND verifies the tenant is not `SUSPENDED` / terminated.
   5. Backend issues a fresh Access + rotated Refresh JWT containing server-signed `tenant_id` and `membership_id` claims (updating the server session record) and overwrites the `HttpOnly` cookies.
   6. Every subsequent request extracts `tenant_id` exclusively from the **server-verified JWT/session** (never trusting frontend headers or query params), re-verifies active membership (cached with short TTL / invalidated on role/membership revocation), and binds PostgreSQL `SET LOCAL app.current_tenant_id`.

### 8. Technical Justification
Server-signed `tenant_id` inside `HttpOnly` cookies satisfies both strict zero-trust ("no trust in frontend tenant IDs") and Next.js SSR compatibility while protecting against XSS and CSRF.

### 9. Implementation Consequences
- Add `(auth)/accept-invite/` and tenant-switcher UI component to Next.js `(auth)` / `(platform)` layout.
- Add `POST /api/v1/auth/switch-tenant/` and `GET /api/v1/auth/memberships/` to API spec.
- Configure reverse proxy or same-site subdomain cookie sharing across Next.js and Django.
- Any client tab holding stale UI state after a tenant switch must reload/invalidate query caches upon `tenant_id` change in `/auth/me/`.

### 10. Security Implications
- Prevents XSS from stealing refresh/access tokens.
- Prevents CSRF via `SameSite=Lax` + CSRF token validation.
- Prevents horizontal cross-tenant spoofing since switching requires an explicit authenticated server transaction against `memberships`.
- Refresh-token reuse detection immediately revokes compromised session families.

### 11. Database Implications
Requires a `user_sessions` / `refresh_tokens` table (with `token_family_id`, `jti`, `active_tenant_id`, `revoked_at`, `expires_at`, `device_metadata`) and an `invitations` table (tenant-scoped, hashed token, expiry, role bindings).

### 12. Related Documents
- [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (Sections 8.2, 8.5, 9.3, 12.1, 13.1, 13.3, 14, 20)
- [ADR-005](#adr-005--platform-super-admin-and-postgresql-rls)
- `03-security/AUTHENTICATION_AUTHORIZATION.md` *(Planned)*
- `07-frontend/FRONTEND_ARCHITECTURE.md` *(Planned)*

---

## ADR-005 — Platform Super Admin and PostgreSQL RLS

### 1. ADR Identifier
`ADR-005`

### 2. Title
Platform Super Admin Operations Under PostgreSQL Row-Level Security (RLS)

### 3. Status
**Accepted** *(Approved by Project Owner in Wave 2 §2: ordinary DB roles must not bypass RLS; Platform Super Admin privileges remain separate from tenant permissions; no client-controlled security context variables; all cross-tenant operations restricted and audited.)*

### 4. Context
[Section 9.3](../labops-master-prd-architecture.md#L730-L731) mandates PostgreSQL Row-Level Security using transaction-local tenant context as defense in depth. Simultaneously, Platform Super Admins ([Sec 3.3](../labops-master-prd-architecture.md#L123)) must create/approve tenants, manage subscription plans, generate/verify institutional invoices and payments ([Sec 14](../labops-master-prd-architecture.md#L1277-L1286)), and manage support tickets across all tenants.

### 5. Problem Statement
If ordinary application database connections can set a flag like `app.is_platform_admin = 'true'` or connect as a role with `BYPASSRLS`, any SQL injection or middleware bug could bypass multi-tenant isolation. How do Platform Super Admin workflows operate cleanly without weakening tenant RLS guarantees?

### 6. Considered Alternatives
1. **Use one DB role with `BYPASSRLS` or toggleable `app.is_platform_admin` GUC in RLS policies:** Violates least privilege; a single middleware misconfiguration or injection can leak every tenant's data.
2. **Disable RLS on shared tables and use application filters only:** Violates mandatory defense-in-depth rule in [Sec 9.3](../labops-master-prd-architecture.md#L730).
3. **Separate non-privileged tenant role (`labops_app` without `BYPASSRLS`) + isolated Platform Control-Plane DB access path and explicit table tiering:** Normal tenant requests can *never* bypass RLS at the PostgreSQL layer; platform admin operations operate through isolated control-plane modules and audited privileged connections/endpoints.

### 7. Recommended Decision
Enforce a strict three-role PostgreSQL privilege model and explicit table classification:

1. **PostgreSQL Roles:**
   - `labops_migrator`: Owns schema/tables and runs Django migrations only (never used by runtime web/worker traffic).
   - `labops_app` (default Django `DATABASES['default']` role): Does **NOT** own tables, does **NOT** have `SUPERUSER` or `BYPASSRLS`. Every tenant-scoped table has `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY`.
   - `labops_platform_admin` (isolated Django DB connection alias `DATABASES['platform_admin']`, or narrowly scoped `SECURITY DEFINER` control-plane functions): Used **exclusively** by explicitly gated Platform Control-Plane views/services after verifying `user.is_platform_admin == True`, active administrative MFA, and writing a `platform_audit_logs` record.
2. **Table Classification:**
   - **Tier 1 — Platform-Global Tables (no RLS tenant isolation):** `users`, `subscription_plans`, `permissions` (global permission definition catalog), `platform_audit_logs`, `webhook_events` (global provider ingestion before tenant correlation). Writable/listable only via auth or Platform Control-Plane services; ordinary tenant endpoints only query authorized subsets (e.g., active `subscription_plans` or user's own `users` profile).
   - **Tier 2 — Tenant-Owned Governance Tables (RLS enabled for tenant reads; Platform Control Plane writes via isolated alias):** `tenants`, `subscriptions`, `subscription_entitlements`, `billing_invoices`, `payment_transactions`, `data_exports`, `support_tickets`. Tenants can read only their own `tenant_id` rows via `labops_app`; Platform Admin provisions tenants and verifies payments via the audited control-plane path.
   - **Tier 3 — Strictly Tenant-Scoped Operational Tables (`tenant_id NOT NULL` + `FORCE ROW LEVEL SECURITY`):** All organization hierarchy (`campuses`, `departments`, `memberships`, `roles`, `role_permissions`, `membership_roles`, `membership_permissions`, `institution_relationships`, `invitations`), all `labops.*`, `researchops.*`, `industryops.*`, `notifications`, `notification_preferences`, `file_records`, `audit_logs`, `outbox_events`.
3. **Transaction-Local Tenant Context & Reset:**
   - Tenant middleware wraps request DB work in a transaction (`ATOMIC_REQUESTS` or explicit transaction context manager) executing `SELECT set_config('app.current_tenant_id', %s, true)` (`is_local = true`).
   - Using `is_local = true` (`SET LOCAL`) automatically clears the setting when the transaction commits or rolls back—safe for connection pooling (PgBouncer transaction mode).
   - RLS policy checks: `tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid`. If unset or empty, `NULLIF` evaluates to `NULL`, returning **zero rows** and blocking `INSERT`/`UPDATE` via `WITH CHECK`.
   - Never support or inspect any `app.is_platform_admin` PostgreSQL GUC inside `labops_app` RLS policies.
   - *(Wave 3 Database Clarification — Consistent with Accepted Rule):* Narrow system operations that execute before or across a single tenant's request transaction (`auth_get_user_memberships`, `auth_lookup_invitation`, and `claim_outbox_batch`) use tightly scoped, `labops_migrator`-owned `SECURITY DEFINER` PostgreSQL functions (`SET search_path = public, pg_temp`) rather than granting `BYPASSRLS` to `labops_app`. Once claimed, Celery outbox consumers immediately switch into `tenant_context(event.tenant_id)` as `labops_app` under `FORCE ROW LEVEL SECURITY`.
4. **Celery Background Tasks:**
   - Outbox/tenant jobs carry explicit `tenant_id` in task payload and acquire tenant transaction context (`with tenant_context(tenant_id):`) before touching Tier 2/3 tables.
5. **Bounded Tenant Support Impersonation (Optional Pilot Support):**
   - If a Platform Admin must assist with onboarding (e.g., verifying bulk import), they use an explicitly logged support session scoped to **one target `tenant_id`** using `labops_app` with that specific `tenant_id` (audited as `actor_user_id` + `impersonated_tenant_id`), rather than turning off RLS.

### 8. Technical Justification
Separating schema ownership (`labops_migrator`), runtime tenant traffic (`labops_app` without `BYPASSRLS`), and narrowly isolated platform billing/provisioning (`platform_admin`) makes accidental cross-tenant data leakage mathematically impossible through ordinary Django ORM queries.

### 9. Implementation Consequences
- Django router / context manager must enforce explicit DB alias selection for control-plane admin services.
- Automated tests run under `labops_app` (non-superuser) to verify RLS genuinely blocks cross-tenant queries when `app.current_tenant_id` is unset or set to another tenant.
- Django Admin (if enabled internally) must never expose raw Tier 3 tables via `labops_app` without tenant context or should be replaced by a dedicated audited Platform Admin UI/API.

### 10. Security Implications
Eliminates privilege-escalation paths via request headers or GUC injection; ensures full audit trail for every cross-tenant administrative action; enforces mandatory MFA for Platform Super Admins.

### 11. Database Implications
Requires migration tooling (`labops_migrator`) to apply `ALTER TABLE ... ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` on all Tier 2 and Tier 3 tables, and consistent `tenant_id UUID NOT NULL` columns across every Tier 3 table (including join/child tables like `role_permissions`, `asset_documents`, `research_project_members`, `publication_authors`).

### 12. Related Documents
- [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (Sections 3.3, 9.3, 10.2, 13.3, 14)
- [ADR-004](#adr-004--authentication-onboarding-and-tenant-switching)
- `01-architecture/MULTI_TENANCY_SPECIFICATION.md` *(Planned)*
- `02-database/DATABASE_CONSTRAINTS.md` *(Planned)*

---

## ADR-006 — Campus and Department Hierarchy

### 1. ADR Identifier
`ADR-006`

### 2. Title
Campus, Department, Laboratory, and Asset Hierarchy & Redundant Foreign Key Consistency

### 3. Status
**Accepted** *(Approved by Project Owner in Wave 2 §2: strict `Tenant → Campus → Department → Laboratory → Asset` hierarchy, automatic default campus for single-campus institutions, simplified single-campus UI, and multi-campus university support.)*

### 4. Context
The Master PRD depicts `Tenant → Campus → Department → Laboratory → Asset` in [Section 9.2](../labops-master-prd-architecture.md#L705-L722) and [Section 10.6](../labops-master-prd-architecture.md#L858-L890). However, [Section 10.8](../labops-master-prd-architecture.md#L931-L977) places `campus_id` on `Department` AND places both `campus_id` and `department_id` on `Asset` and `Research project`, without specifying how consistency is guaranteed or how single-campus colleges onboard.

### 5. Problem Statement
Can departments span multiple campuses in MVP? How do single-campus institutions handle mandatory `campus_id` fields? Should `campus_id` and `department_id` remain denormalized on `assets` and `research_projects`, and how is structural integrity enforced?

### 6. Considered Alternatives
1. **Normalize away `campus_id`/`department_id` on `assets` (only `laboratory_id`):** Cleanest normalization, but slows down campus-admin and HOD permission/analytics queries (requiring multi-table joins on every list/KPI query) and complicates assets unassigned to a lab (if any).
2. **Allow nullable `campus_id` everywhere and optional cross-campus departments:** Breaks uniform scoping rules and complicates RBAC filters for single-campus vs. multi-campus tenants.
3. **Strict tree `Tenant → Campus → Department → Laboratory → Asset` in MVP, auto-provisioned default campus, plus composite FKs preserving fast `campus_id`/`department_id` filtering:** Enforces strict hierarchy in PostgreSQL while keeping RLS and campus/department scoping fast.

### 7. Recommended Decision
1. **Strict MVP Hierarchy:**
   - `Tenant → Campus → Department → Laboratory → Asset`.
   - Every `Department` belongs to exactly one `Campus` (`campus_id NOT NULL`). Cross-campus shared departments are **not** supported in MVP.
   - Every `Laboratory` belongs to one `Department` and its `Campus` (`campus_id NOT NULL`, `department_id NOT NULL`).
   - Every `Asset` belongs to one `Laboratory` (`laboratory_id NOT NULL`), one `Department`, and one `Campus`. (Institutions needing a general store/unassigned pool create a `"Central Equipment Store"` laboratory record).
2. **Single-Campus Onboarding:**
   - During tenant provisioning, automatically create one default `Campus` (e.g., `"Main Campus"`, `is_default = true`). On single-campus plans (`Campus` and `Professional`, `max_campuses = 1`), UI auto-selects this campus and hides campus-creation clutter.
3. **Composite Foreign Keys for Consistency:**
   - Retain `tenant_id`, `campus_id`, and `department_id` on `laboratories`, `assets`, and `research_projects` (with `campus_id` and `department_id` on `research_projects` as well) so campus-level and department-level RBAC scoping and analytics queries remain single-table indexed scans.
   - Enforce structural consistency at the **PostgreSQL level** using composite unique constraints and composite foreign keys:
     - `campuses`: `UNIQUE (tenant_id, id)`
     - `departments`: `UNIQUE (tenant_id, campus_id, id)` + FK `(tenant_id, campus_id) -> campuses(tenant_id, id)`
     - `laboratories`: `UNIQUE (tenant_id, campus_id, department_id, id)` + FK `(tenant_id, campus_id, department_id) -> departments(tenant_id, campus_id, id)`
     - `assets`: FK `(tenant_id, campus_id, department_id, laboratory_id) -> laboratories(tenant_id, campus_id, department_id, id)`
     - `research_projects`: FK `(tenant_id, campus_id, department_id) -> departments(tenant_id, campus_id, id)`
   - Backend services auto-derive `campus_id` (and `department_id` for assets) from the chosen parent (`laboratory` / `department`) so callers cannot submit mismatched IDs.

### 8. Technical Justification
Composite foreign keys eliminate structural drift (an asset can never reference a lab in Campus B while claiming Campus A) without triggers, while keeping denormalized `campus_id`/`department_id` columns available for fast permission scoping and analytics indexes.

### 9. Implementation Consequences
- Moving a laboratory between departments or an asset between laboratories updates its `department_id`/`campus_id` atomically via the transfer service (`asset_transfers`).
- Multi-campus universities creating the same department name (e.g., "Computer Science") on two campuses create separate `departments` rows per campus (`UNIQUE (tenant_id, campus_id, code)`).
- If cross-campus departments are ever added post-MVP, `Department` -> `Campus` would need to evolve to a many-to-many join (`department_campuses`).

### 10. Security Implications
Guarantees that Campus Administrators and Department Heads can never lose visibility or accidentally leak access due to mismatched `campus_id` vs. `department_id` fields on child records.

### 11. Database Implications
Requires composite `UNIQUE` keys `(tenant_id, ...)` across core hierarchy tables (see [Section 10.7](../labops-master-prd-architecture.md#L905)) and corresponding composite indexes `(tenant_id, campus_id, department_id)`.

### 12. Related Documents
- [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (Sections 7.3, 9.2, 9.4, 10.6–10.8)
- `01-architecture/MULTI_TENANCY_SPECIFICATION.md` *(Planned)*
- `02-database/DATABASE_CONSTRAINTS.md` *(Planned)*

---

## ADR-007 — Institution Relationships

### 1. ADR Identifier
`ADR-007`

### 2. Title
Scope and Data Isolation of `institution_relationships`

### 3. Status
**Accepted** *(Approved by Project Owner in Wave 2 §2: `institution_relationships` remain metadata-only in MVP; independently governed affiliated colleges remain separate tenants; zero automatic cross-tenant data sharing.)*

### 4. Context
[Section 9.1](../labops-master-prd-architecture.md#L701) states that an affiliated college should not automatically merge into a university tenant and its legal/administrative relationship should be represented separately. [Section 10.2](../labops-master-prd-architecture.md#L779) lists an `institution_relationships` table, but defines no columns, permissions, APIs, or cross-tenant query capabilities.

### 5. Problem Statement
What should `institution_relationships` store and enable in MVP, and does it permit one tenant (e.g., a university) to view or aggregate data from another tenant (e.g., an affiliated college)?

### 6. Considered Alternatives
1. **Enable cross-tenant federated queries via `institution_relationships` in MVP:** Directly conflicts with strict tenant RLS isolation, doubles authorization complexity, and compromises the 12-week schedule.
2. **Remove `institution_relationships` completely:** Loses visibility of explicit university/affiliated-college structure requested in [Sec 9.1](../labops-master-prd-architecture.md#L701).
3. **Store metadata-only relationships in MVP with zero cross-tenant data sharing:** Preserves legal/governance representation cleanly while guaranteeing strict tenant isolation.

### 7. Recommended Decision
1. **MVP Scope — Metadata Only:**
   - `institution_relationships` records explicit administrative linkages (e.g., `AFFILIATING_UNIVERSITY`, `AFFILIATED_COLLEGE`, `CONSTITUENT_INSTITUTE`, `RESEARCH_CONSORTIUM`) with `tenant_id` (owning tenant), `related_tenant_id` (nullable FK to `tenants`, set only if the partner is also on LabOps and verified by Platform Admin), `related_institution_name`, `relationship_type`, `status`, `effective_from`, `effective_to`, and `notes`.
2. **Strict No Cross-Tenant Sharing:**
   - An entry in `institution_relationships` grants **zero** read/write permissions, analytics aggregation, or RLS visibility across tenant boundaries in MVP.
3. **Clear Governance Boundary:**
   - **Centrally governed multi-campus university:** Onboarded as **1 Tenant** with multiple `campuses` (all governed under one subscription and shared workspace).
   - **Independently governed affiliated college:** Onboarded as its **own separate Tenant** with its own subscription, users, and isolated database scope.
4. **Deferred Future Architecture:** Federated cross-tenant reporting (explicit opt-in consent + cross-tenant read views) is deferred to a future post-MVP Architecture Decision Record if university demand requires it.

### 8. Technical Justification
Preserves ironclad tenant isolation and RLS simplicity during MVP while keeping the schema forward-compatible for multi-institution university networks.

### 9. Implementation Consequences
- No cross-tenant query bypasses or federated dashboards exist in Wave 2–5 specs.
- Platform Admins (or authorized Institution Owners, for unlinked external metadata) manage relationship records cleanly.

### 10. Security Implications
Prevents accidental cross-tenant data exposure between independent colleges and affiliating universities under the same PostgreSQL cluster.

### 11. Database Implications
`institution_relationships` sits under `organizations` / `tenants` domain; `tenant_id` is RLS-enforced for the owning tenant; `related_tenant_id` carries no cascading access grants.

### 12. Related Documents
- [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (Sections 9.1, 10.2)
- [ADR-005](#adr-005--platform-super-admin-and-postgresql-rls)
- `01-architecture/MULTI_TENANCY_SPECIFICATION.md` *(Planned)*

---

## ADR-008 — Student Projects and Research Profiles

### 1. ADR Identifier
`ADR-008`

### 2. Title
Unified ResearchOps Project Model, Missing Profile Tables, and Guide/Ownership Semantics

### 3. Status
**Accepted** *(Approved by Project Owner in Wave 2 §2: unified `research_projects` model supporting `FACULTY_RESEARCH`, `STUDENT_PROJECT`, and `INNOVATION`, including `faculty_profiles` and `student_profiles`, with student project participation requiring no student login. Updated `2026-11-27` & `2026-12-29` under `GOV-004` [`G4-Q1`–`Q3`, `G4-Q6`–`Q7`]: `FACULTY_RESEARCH` consumes `max_research_projects`, `STUDENT_PROJECT` consumes `max_student_projects`, and `INNOVATION` consumes dedicated `max_innovation_projects` with `{DRAFT, CANCELLED, REJECTED}` exempt across all three types [`COMPLETED` consumes quota] and the governance `DRAFT`-only freeze lifted [merged in `P7.2` `PR #36` `12d1da53` & `P7.4` `PR #38`/`#37` `main` `a2ff0a96`, CI `53331054872` `4/4` green; pre-production staging `provision_innovation_entitlements --verify-only` operational gate preserved prior to live rollout]; `G4-Q4` numeric tier caps and `G4-Q5` commercial add-on packaging/SKUs/pricing remain `PENDING`.)*

### 4. Context
The Master PRD lists "Student project registration" ([Sec 4.1B](../labops-master-prd-architecture.md#L198)), separates "Research projects" and "Student projects" in navigation ([Sec 6.1](../labops-master-prd-architecture.md#L343-L344)), yet defines a single `research_projects` table with `project_type` ([Sec 10.4, 10.8](../labops-master-prd-architecture.md#L824-L976)). Furthermore, [Sec 4.1B](../labops-master-prd-architecture.md#L196) and [Sec 12.3](../labops-master-prd-architecture.md#L1140) specify Faculty Research Profiles (`/research/profiles/`), and [Sec 11.2](../labops-master-prd-architecture.md#L1049) depends on student records, yet `faculty_profiles` and `student_profiles` are absent from [Sec 10.4](../labops-master-prd-architecture.md#L820-L836). `innovation_projects` and `prototype_records` also appear alongside `research_projects` in [Sec 10.4](../labops-master-prd-architecture.md#L834-L835).

### 5. Problem Statement
Should student projects and faculty research projects share one `research_projects` model or use separate tables? How are `faculty_profiles`, `student_profiles`, `project_guides`, `innovation_projects`, and `prototype_records` modeled cleanly without duplication?

### 6. Considered Alternatives
1. **Separate `student_projects` and `research_projects` tables:** Duplicates members, milestones, documents, funding, publications, patents, lab bookings, and dashboard aggregations.
2. **Store faculty/student metadata directly on `users` or `memberships`:** Pollutes core auth/membership tables with academic fields and fails for non-login students (see ADR-003).
3. **Unified `research_projects` with controlled `project_type`, plus dedicated `faculty_profiles` and `student_profiles`:** Single workflow engine, shared cross-module integration, and clean separation of auth vs. academic profiles.

### 7. Recommended Decision
1. **Unified `research_projects` Table:**
   - Model all project initiatives in `research_projects` differentiated by controlled enum `project_type`:
     - `FACULTY_RESEARCH`
     - `STUDENT_PROJECT`
     - `INNOVATION`
   - Frontend navigation items ("Research Projects", "Student Projects", "Innovation") may present pre-filtered views/tabs (`?project_type=...`) backed by the unified `/api/v1/researchops/projects/` resource.
   - `innovation_projects` becomes an optional 1:1 extension table (`research_project_id` PK/FK) for incubation/TRL/startup metadata rather than duplicating core project fields, and `prototype_records` links directly to `research_project_id`.
2. **Project Ownership & Guide Assignment:**
   - Every `research_projects` row belongs to `tenant_id`, `campus_id`, `department_id` (see ADR-006), plus `created_by_membership_id`.
   - `principal_investigator_id` (nullable FK to `memberships` for `FACULTY_RESEARCH`; for `STUDENT_PROJECT`, the assigned Faculty Guide may serve as supervisor/PI or `project_guides` tracks primary & co-guides explicitly).
   - `project_guides` maps faculty `memberships` (`guide_membership_id`, `role`: `PRIMARY_GUIDE` / `CO_GUIDE`, `assigned_by_membership_id`, `assigned_at`, `status`) to `research_projects`.
   - `research_project_members` supports both staff/faculty (`membership_id`) and students (`student_profile_id`) via mutually exclusive nullable FKs enforced by a database `CHECK` constraint (`num_nonnulls(membership_id, student_profile_id) = 1`), with `member_role` (`PI`, `CO_PI`, `STUDENT_LEAD`, `TEAM_MEMBER`, `MENTOR`).
3. **New Profile Tables:**
   - **`faculty_profiles`:** `id`, `tenant_id`, `membership_id` (unique per tenant), `campus_id`, `department_id`, `employee_code`, `designation`, `highest_qualification`, `research_areas` (JSONB/array), `orcid_id`, `scopus_id`, `google_scholar_url`, `bio`, timestamps.
   - **`student_profiles`:** `id`, `tenant_id`, `campus_id`, `department_id`, `membership_id` (nullable FK for future portal), `roll_number` (unique per tenant), `full_name`, `email` / `phone` *(legacy nullable columns; **rejected on ResearchOps M5.7 API serializers until `GOV-024` completes** per `PO-M57-03`)*, `program`, `semester_or_year`, `graduation_year`, `status`, timestamps.

### 8. Technical Justification
Eliminates duplicating milestone, funding, publication, patent, document, and LabOps booking integration logic across separate student and faculty project schemas while resolving the missing profile tables identified during audit.

### 9. Implementation Consequences
- `research_projects` consumes separated `GOV-004` entitlements (`FACULTY_RESEARCH` -> `max_research_projects`, `STUDENT_PROJECT` -> `max_student_projects`, `INNOVATION` -> `max_innovation_projects` per `2026-12-29` `G4-Q1`–`Q3`/`Q7`, with `{DRAFT, CANCELLED, REJECTED}` exempt and `COMPLETED` consuming quota; merged in `P7.2` `PR #36` & `P7.4` `PR #38`/`#37` on `main` `a2ff0a96`, with staging `G4-Q7` `--verify-only` operational gate retained for live rollouts).
- UI filters seamlessly switch between All Projects, Faculty Research, Student Projects, and Innovation.
- `publication_authors` can link to `membership_id` (faculty/staff) or `student_profile_id` or external co-author name cleanly.

### 10. Security Implications
Department/faculty permission scoping on `research_projects` applies uniformly regardless of `project_type`; student PII in `student_profiles` remains tenant- and department-scoped under RLS.

### 11. Database Implications
Adds `faculty_profiles` and `student_profiles` to ResearchOps / Shared Core schema; constrains `research_project_members` with a mutually exclusive participant `CHECK` constraint; makes `innovation_projects` a clean 1:1 extension of `research_projects`.

### 12. Related Documents
- [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (Sections 4.1B, 6.1, 10.4, 10.8, 12.3)
- [ADR-003](#adr-003--student-accounts-and-subscription-limits)
- `04-modules/RESEARCHOPS_SPECIFICATION.md` *(Planned)*
- `02-database/DATA_DICTIONARY.md` *(Planned)*

---

## ADR-009 — IndustryOps External Company Access

### 1. ADR Identifier
`ADR-009`

### 2. Title
IndustryOps Actor Model and External Company Portal Scope

### 3. Status
**Accepted** *(Approved by Project Owner in Wave 2 §2: internal institutional officers manage companies and collaborations; external company login accounts excluded from MVP while keeping schema portal-ready.)*

### 4. Context
The IndustryOps internship workflow in [Section 4.1C](../labops-master-prd-architecture.md#L256) says *"Company creates opportunity → institution records opportunity → student applies → officer tracks application..."*. However, [Section 3.3](../labops-master-prd-architecture.md#L121-L137) lists 15 predefined roles and includes **no** external Company / Recruiter / Partner login role.

### 5. Problem Statement
Do external companies log into LabOps to create internship opportunities or view student records in MVP, or does the institution's staff record opportunities on behalf of companies?

### 6. Considered Alternatives
1. **Build an external company self-service portal in MVP:** Introduces external multi-organization auth, spam/approval workflows, external PII access boundaries, and extra UI screens within a 12-week window.
2. **Internal officer-managed records in MVP, with portal-ready data model:** Industry Relations Officers and Placement Officers enter and manage company opportunities on behalf of partner companies.

### 7. Recommended Decision
1. **MVP Actor Model (Internal Officers Only):**
   - External companies do **not** receive LabOps login accounts in MVP.
   - `Industry Relations Officer`, `Placement Officer`, and authorized institutional admins/coordinators create and manage `companies`, `company_contacts`, `mou_agreements`, `internship_opportunities`, `internship_applications` (linking `student_profiles`), `student_internships`, `faculty_industry_visits`, `sponsored_projects`, `expert_sessions`, and `collaboration_outcomes`.
   - Company opportunities originate offline (email/call/campus drive) and are recorded in IndustryOps by institutional officers (reconciling [Sec 4.1C](../labops-master-prd-architecture.md#L256)).
2. **Business Contact Model:**
   - `company_contacts` stores external contact metadata (`full_name`, `designation`, `email`, `phone`, `department`, `is_primary`) with no `users` account dependency.
3. **Future Company Portal Readiness:**
   - Add `source_channel` (`INTERNAL_OFFICER`, future `PARTNER_PORTAL`) on `internship_opportunities` and keep `company_contacts` cleanly structured so a future partner portal (Wave 4+) can invite verified contacts without altering core IndustryOps tables.

### 8. Technical Justification
Prevents scope creep and protects student/institutional privacy from external unvetted logins during the 12-week MVP build while matching the predefined internal roles in Section 3.3.

### 9. Implementation Consequences
- No external registration or partner login UI needed in Phase 4.
- RBAC rules for `industryops.*` govern internal institutional roles only.

### 10. Security Implications
Eliminates cross-institution external-recruiter exposure of student records and internal institutional metrics in MVP.

### 11. Database Implications
`company_contacts` remains a pure tenant-scoped business table; `internship_opportunities` adds `created_by_membership_id` and `source_channel` (default `INTERNAL_OFFICER`).

### 12. Related Documents
- [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (Sections 3.3, 4.1C, 10.5)
- [ADR-003](#adr-003--student-accounts-and-subscription-limits)
- `04-modules/INDUSTRYOPS_SPECIFICATION.md` *(Planned)*

---

## ADR-010 — Cross-Module Relationships and Transactional Outbox

### 1. ADR Identifier
`ADR-010`

### 2. Title
Explicit Cross-Module Foreign-Key Contracts and Transactional Outbox (`outbox_events`) Architecture

### 3. Status
**Accepted** *(Approved by Project Owner in Wave 2 §2: explicit tenant-scoped cross-module FKs and transactional outbox with reliable processing, retries, and idempotency. Synchronized `2026-12-01` with `GOV-036` (`APPROVED`): minimal foundational `researchops.ResearchProject` schema/RLS and read-only selector interface land in Phase 4 solely for `bookings.research_project_id` and `stock_transactions.research_project_id` composite FK integrity, while ResearchOps workflows/UI/dashboards remain deferred to Phase 5.)*

### 4. Context
[Section 5.2](../labops-master-prd-architecture.md#L285-L295) requires explicit cross-module workflows (`IndustryOps ↔ ResearchOps ↔ LabOps`), [Section 5.3](../labops-master-prd-architecture.md#L301) mandates explicit foreign-key relationships without duplicating records, and [Section 11.4](../labops-master-prd-architecture.md#L1077) requires a transactional outbox pattern. However, [Section 10](../labops-master-prd-architecture.md#L765-L1010) omits both the cross-module linking columns/tables and any `outbox_events` schema.

### 5. Problem Statement
What exact relational foreign keys connect `IndustryOps`, `ResearchOps`, and `LabOps`, and what exact table schema, idempotency guarantees, and retry semantics implement the transactional outbox?

### 6. Considered Alternatives
1. **Loose string IDs or JSON references across modules:** Violates [Sec 5.3](../labops-master-prd-architecture.md#L301), breaks referential integrity, and causes broken links on deletions/updates.
2. **Direct synchronous Django signals (`post_save`) calling Celery `.delay()`:** Risks lost events if the DB transaction rolls back or Redis is unreachable at commit time.
3. **Tenant-safe explicit relational FKs across module boundaries (via service interfaces) + PostgreSQL `outbox_events` table:** Guarantees both structural data integrity and reliable at-least-once event delivery.

### 7. Recommended Decision

#### A. Explicit Cross-Module Foreign Keys (All Tenant-Scoped via Composite FKs `(tenant_id, ...)`):
1. **`IndustryOps → ResearchOps` (`sponsored_projects` ↔ `research_projects`):**
   - `sponsored_projects` carries nullable `research_project_id` FK referencing `research_projects(tenant_id, id)` (`UNIQUE (tenant_id, research_project_id)` where not null, enforcing strict 1:1 link) plus M6.6 hybrid organizational scope (`campus_id`, `department_id` per `M6-PO-10-B1`).
   - *(Implemented in `M6.6 Stage 2A` — `PR #25`)* Creating a sponsored collaboration either links an existing eligible `research_project` (`M6-PO-10-C2-B`: exact org-scope match, statuses `{DRAFT, PROPOSED, UNDER_REVIEW, APPROVED, IN_PROGRESS, ON_HOLD}`, or `COMPLETED` strictly for direct historical `COMPLETED` backfill) or triggers ResearchOps' bounded internal adapter `researchops.services.create_project_for_sponsorship(...)` (`M6-PO-10-A1`/`C1-B`: `{DRAFT, PROPOSED}`, all 3 `ADR-008` types, enforcing `ScopeResolver` and `GOV-004` without granting general `researchops.projects.create`; never mutating `research_projects` directly from IndustryOps models per [Sec 11.3](../labops-master-prd-architecture.md#L1061)).
2. **`ResearchOps ↔ LabOps` (`bookings` ↔ `research_projects` & `asset_usage_logs`):**
   - `bookings` includes nullable `research_project_id` FK referencing `research_projects(tenant_id, id)` so laboratory and asset bookings explicitly associate with a research or student project.
   - Optional `stock_transactions.research_project_id` (nullable FK) allows consumable usage to optionally reference a research project for grant/cost attribution.
   - Optional `asset_usage_logs` (or completed `bookings` duration + equipment metric aggregation) tracks equipment utilization associated with `research_projects`.
3. **`ResearchOps → IndustryOps` (`collaboration_outcomes` ↔ `research_projects`):**
   - `collaboration_outcomes` includes `company_id` (required), nullable FKs to `sponsored_project_id`, `mou_id`, `research_project_id`, `publication_id` (`VERIFIED` required per `M6-PO-10-E2-A`), and `patent_id` (`VERIFIED` required per `M6-PO-10-E2-A`) plus M6.6 hybrid organizational scope (`campus_id`, `department_id` with single-scope consistency per `M6-PO-10-B2` / `B2-C1`), allowing formal linkage of research outputs to industry partnerships without duplicating metadata.

#### B. Transactional Outbox Schema (`outbox_events`):

| Column | PostgreSQL Type | Constraints / Notes |
|---|---|---|
| `id` | `UUID` | Primary Key |
| `tenant_id` | `UUID` | Nullable only for platform-global events; indexed (`(status, next_retry_at)` + `tenant_id`) |
| `event_type` | `VARCHAR(120)` | Not null, canonical dot-notation (e.g., `industryops.sponsored_project.created`) |
| `aggregate_type` | `VARCHAR(80)` | Not null (e.g., `sponsored_project`, `research_project`, `booking`, `asset`) |
| `aggregate_id` | `UUID` | Not null |
| `payload` | `JSONB` | Not null; schema-versioned event body (`{ "schema_version": 1, ... }`) |
| `idempotency_key` | `VARCHAR(160)` | Not null, unique (`UNIQUE (event_type, idempotency_key)`) |
| `created_at` | `TIMESTAMPTZ` | Not null, default `now()` |
| `processing_status` | `VARCHAR(24)` | Not null (`PENDING`, `PROCESSING`, `PROCESSED`, `FAILED`, `DEAD_LETTER`) |
| `retry_count` | `INTEGER` | Not null, default `0` |
| `next_retry_at` | `TIMESTAMPTZ` | Not null, default `now()` |
| `last_error` | `TEXT` | Nullable |
| `processed_at` | `TIMESTAMPTZ` | Nullable |

#### C. Outbox Delivery, Retry & Idempotency Rules:
- **Atomic Write:** Business service writes domain state + `outbox_events` row inside the **same** `transaction.atomic()` block.
- **Dispatch & Claiming:** After `transaction.on_commit()`, a Celery task triggers immediate pickup (backed by a periodic Celery Beat sweep every 5–15 seconds as safety net). Workers claim rows using `SELECT ... FROM outbox_events WHERE processing_status IN ('PENDING', 'FAILED') AND next_retry_at <= now() ORDER BY created_at LIMIT batch FOR UPDATE SKIP LOCKED`.
- **Retries & Dead Letter:** Transient failures increment `retry_count` and set `next_retry_at = now() + exponential_backoff(retry_count)` (e.g., 10s, 30s, 2m, 10m, 30m). Exceeding `max_retries = 5` sets `processing_status = 'DEAD_LETTER'` and emits a Sentry alert.
- **Consumer Idempotency:** Each downstream consumer handler records `(consumer_name, outbox_event_id)` in an `outbox_processed_consumers` table (`UNIQUE (consumer_name, outbox_event_id)`) before executing side effects (notifications, audit projections, analytics rollups), guaranteeing safe at-least-once processing without duplicate emails or duplicate state changes.

### 8. Technical Justification
Composite tenant-scoped foreign keys enforce cross-module integrity at PostgreSQL level, while the outbox pattern prevents split-brain bugs between PostgreSQL commits and Celery/Redis notifications or async workflows.

### 9. Implementation Consequences
- Module boundaries stay clean *(Implemented in `M6.6 Stage 2A` — `PR #25`)*: `industryops` invokes `researchops.services.create_project_for_sponsorship(...)` inside a controlled service boundary for synchronous linkage (`M6-PO-10-A1` with `ScopeResolver`, `OWNED_ONLY` denied, `{DRAFT, PROPOSED}`, and `GOV-004` checks preserved), while telemetry outbox events (`M6-PO-10-F2`/`F3-B`), analytics cache invalidation, and asynchronous projections flow via `outbox_events`.
- Requires an operations admin view/CLI command to inspect and replay `DEAD_LETTER` outbox events.

### 10. Security Implications
Every `outbox_events` row carries `tenant_id`; consumers re-establish `tenant_context(event.tenant_id)` before processing so async workers respect RLS and never leak notifications across tenants. Event payloads MUST exclude `sponsorship_amount_paise`, SOW metadata, B2B contact PII, and student PII (`M6-PO-10-F2`).

### 11. Database Implications
Adds `outbox_events` and `outbox_processed_consumers` to Shared Core schema, plus composite cross-module FKs across `sponsored_projects` (M6.6 adds hybrid `campus_id`/`department_id` org scope), `bookings`, `stock_transactions`, and `collaboration_outcomes` (M6.6 adds hybrid `campus_id`/`department_id` org scope).

### 12. Related Documents
- [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (Sections 5.1–5.3, 10.2–10.8, 11.3–11.4)
- `01-architecture/INTEGRATION_ARCHITECTURE.md` *(Planned)*
- `02-database/DATABASE_CONSTRAINTS.md` *(Planned)*

---

## ADR-011 — Booking Conflicts and Asset Lifecycle

### 1. ADR Identifier
`ADR-011`

### 2. Title
Exclusive Resource Booking Conflict Prevention and Asset Lifecycle / Deletion Semantics

### 3. Status
**Accepted** *(Approved by Project Owner in Wave 2 §2 for DB-level booking conflict protection, operational history preservation, and blocking hard deletion of assets with operational history. Cross-level `FOLLOW_LAB_LOCK` behavior updated `2026-11-27` under `GOV-009` (`APPROVED`): `FOLLOW_LAB_LOCK` (`assets.booking_mode = 'FOLLOW_LAB_LOCK'` and `laboratories.lock_contained_assets = true`) is approved as default policy alongside per-lab and per-asset `EXCLUSIVE_INDEPENDENT` override support.)*

### 4. Context
[Section 10.7 #6](../labops-master-prd-architecture.md#L899) requires preventing booking conflicts for exclusive resources, and [Section 10.3](../labops-master-prd-architecture.md#L817-L818) defines `bookings` and `booking_approvals`. Meanwhile, [Section 10.1](../labops-master-prd-architecture.md#L763) states *"preserve important operational history"*, while [Section 13.2](../labops-master-prd-architecture.md#L1208) includes `labops.assets.delete`.

### 5. Problem Statement
1. How do bookings distinguish laboratory rooms vs. individual equipment assets, and how are race-condition double bookings prevented in PostgreSQL?
2. When may an asset be hard-deleted vs. transitioned through lifecycle states?

### 6. Considered Alternatives
1. **Application-only `SELECT` conflict check before `INSERT`:** Fails under concurrent requests (`TOCTOU` race condition).
2. **Allow soft/hard deletion of any asset with `labops.assets.delete`:** Risks orphaning or corrupting maintenance expenses, calibration certificates, and project utilization history.
3. **PostgreSQL `EXCLUDE USING gist` range constraints + strict operational asset state machine (`ACTIVE`, `UNDER_MAINTENANCE`, `INACTIVE`, `DECOMMISSIONED`, `DISPOSED`):** Guarantees database-level concurrency safety and preserves complete audit/repair history.

### 7. Recommended Decision

#### A. Resource Booking Model & Conflict Prevention:
1. **Explicit Target Separation:**
   - `bookings` includes `resource_type` (`LABORATORY`, `ASSET`), nullable `laboratory_id`, and nullable `asset_id`, enforced by `CHECK`:
     `(resource_type = 'LABORATORY' AND laboratory_id IS NOT NULL AND asset_id IS NULL) OR (resource_type = 'ASSET' AND asset_id IS NOT NULL AND laboratory_id IS NULL)`.
2. **Database-Level Overlap Prevention (`btree_gist`):**
   - Store `time_slot` as `TSTZRANGE` (half-open `[starts_at, ends_at)` with `CHECK (ends_at > starts_at)`).
   - Enable `btree_gist` PostgreSQL extension and define two partial exclusion constraints covering active/reserved statuses (`status IN ('APPROVED', 'CHECKED_IN')`):
     - `EXCLUDE USING gist (tenant_id WITH =, asset_id WITH =, time_slot WITH &&) WHERE (asset_id IS NOT NULL AND status IN ('APPROVED', 'CHECKED_IN'))`
     - `EXCLUDE USING gist (tenant_id WITH =, laboratory_id WITH =, time_slot WITH &&) WHERE (laboratory_id IS NOT NULL AND status IN ('APPROVED', 'CHECKED_IN'))`
   - `PENDING` booking requests may overlap while awaiting approval; upon approval (`booking_approvals`), transitioning to `APPROVED` relies on both a `SELECT FOR UPDATE` service check and the PostgreSQL `EXCLUDE` constraint (mapping `ExclusionViolation` cleanly to `409 Conflict`).
   - **Cross-Level Room vs. Asset Policy (`FOLLOW_LAB_LOCK` Approved Default — `GOV-009` `2026-11-27`):** Each `assets` row carries `booking_mode` (`FOLLOW_LAB_LOCK` approved default, or permitted per-resource `EXCLUSIVE_INDEPENDENT` override) and `is_bookable` boolean; if a laboratory room is booked exclusively (`lock_contained_assets = true`), the booking service also checks whether any contained `FOLLOW_LAB_LOCK` asset has conflicting approved bookings (and vice versa) inside an advisory/row-locked transaction. Unlike `stock_adjustments` (`GOV-038` dual-actor maker-checker), authorized non-`OWNED_ONLY` `labops.bookings.approve` approvers may approve their own reservation requests with full audit logging in `booking_approvals` and `audit_logs`.
   - **Maintenance Interaction:** Transitioning an asset to `UNDER_MAINTENANCE`, `INACTIVE`, `DECOMMISSIONED`, or `DISPOSED` blocks new bookings and flags/auto-notifies affected upcoming `APPROVED`/`PENDING` bookings.

#### B. Asset Lifecycle & Deletion Rules:
1. **Controlled Operational States (`operational_status`):**
   - `ACTIVE` (operational and bookable if `is_bookable = true`)
   - `UNDER_MAINTENANCE` (temporarily unavailable for bookings due to active repair/calibration outage)
   - `INACTIVE` (temporarily out of service / stored)
   - `DECOMMISSIONED` (permanently retired from service; history preserved)
   - `DISPOSED` (scrapped/sold/transferred out permanently; history preserved)
2. **Deletion Policy (`labops.assets.delete`):**
   - Hard delete is allowed **ONLY** for freshly created mistake entries that have **zero** operational history (no `maintenance_tickets`, `calibration_records`, `bookings`, `asset_transfers`, or `asset_assignments`) and requires `labops.assets.delete`.
   - Once an asset has any operational record, hard deletion is strictly rejected (`409 Conflict`: *"Assets with operational history cannot be deleted; decommission or dispose instead"*). Status changes write immutable `asset_status_history` rows.
   - **Quota Counting Alignment (`GOV-003` Sub-Decision `APPROVED` `2026-12-01`):** Non-retired asset subscription quota (`max_assets`, `operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')`) counts `ACTIVE`, `UNDER_MAINTENANCE`, and `INACTIVE` assets while **excluding** `DECOMMISSIONED` and `DISPOSED` assets and preserving retired records permanently without historical deletion.

### 8. Technical Justification
PostgreSQL `EXCLUDE USING gist` eliminates double-booking race conditions under load, and restricting deletion to history-free records satisfies both accidental-entry cleanup (`labops.assets.delete`) and long-term institutional auditability.

### 9. Implementation Consequences
- Migration must enable `CREATE EXTENSION IF NOT EXISTS btree_gist;` in PostgreSQL.
- Booking approval UI must surface overlapping `PENDING` requests and handle `409 Conflict` gracefully.
- Asset UI emphasizes "Decommission / Dispose" actions for active assets instead of destructive delete buttons.

### 10. Security Implications
Prevents booking-approval race exploits and preserves non-repudiable repair/calibration/expense trails for institutional audits.

### 11. Database Implications
Adds `btree_gist` dependency, `TSTZRANGE` / `EXCLUDE USING gist` constraints on `bookings`, `is_bookable` on `assets`/`laboratories`, and `operational_status` enum on `assets`.

### 12. Related Documents
- [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (Sections 10.1, 10.3, 10.7, 13.2)
- `02-database/DATABASE_CONSTRAINTS.md` *(Planned)*
- `04-modules/LABOPS_SPECIFICATION.md` *(Planned)*

---

## ADR-012 — Commercial Rules and MVP Import Scope

### 1. ADR Identifier
`ADR-012`

### 2. Title
GST Tax Configuration, Grace Period & Expiry Degradation, Quota Treatment, and MVP Bulk Import Scope

### 3. Status
**Partially Approved / Governance-Synchronized (`2026-11-27`, `2026-12-01` & `2026-12-29`)** *(Architectural rules **Accepted** earlier; Product Owner Governance Approvals `GOV-001`–`GOV-006` recorded `2026-11-27`, `GOV-003` `max_assets` counting rule recorded `2026-12-01`, and `GOV-004` `G4-Q1`–`Q3`/`G4-Q6`–`Q7` recorded `2026-12-29`: **Approved** hybrid annual pricing model (`GOV-001`), four tiers `Starter`/`Growth`/`Professional`/`Enterprise` (`GOV-002`), independent resource add-on purchases (`GOV-003`), `max_assets` non-retired counting excluding `operational_status IN ('DECOMMISSIONED', 'DISPOSED')` with retired history preserved (`GOV-003`), separated `max_research_projects` / `max_student_projects` / dedicated `max_innovation_projects` quotas (`G4-Q1`), uniform `{DRAFT, CANCELLED, REJECTED}` non-quota-consuming statuses (`G4-Q2`), `INNOVATION` `DRAFT`-only freeze lifted at governance level (`G4-Q3`; merged in `P7.2` `PR #36` & `P7.4` `PR #38`/`#37` on `main` `a2ff0a96`), preserved `catalog.py`/`GOV-015` disabled/zero-seat `student_profiles` (`G4-Q6`), active-subscription `max_innovation_projects` backfill requirement (`G4-Q7`), **`15-day` restricted-access grace period** (`GOV-005`), and PO `tax_exclusive` pricing display (`GOV-006`, subject to CA verification). **Unresolved / Pending:** Actual tier prices, commercial add-on packaging/SKUs/INR pricing (`G4-Q5`), numeric tier quotas (`G4-Q4`/`GOV-003`), `max_companies` numeric caps (counting rule `M6-PO-04` Option A approved), optional `max_student_profiles`, post-grace access/suspension policy, CA GST rate/SAC code, and statutory retention period.)*

### 4. Context
[Section 7.2–7.4](../labops-master-prd-architecture.md#L422-L481) defines initial pricing tiers (`₹19,999`, `₹39,999`, `₹69,999`, `Custom`) as commercial hypotheses, mentions a grace-period policy and retention policy ([line 479–480](../labops-master-prd-architecture.md#L479-L480)), and [Section 14](../labops-master-prd-architecture.md#L1300) requires GST invoice fields without specifying tax inclusivity or grace duration. Meanwhile, [Section 20](../labops-master-prd-architecture.md#L1782) measures pilot success by importing >=80% of agreed assets and [Section 22](../labops-master-prd-architecture.md#L1861) relies on Excel import templates + validation, which are omitted from the Phase 2 build list ([Sec 17](../labops-master-prd-architecture.md#L1461-L1480)).

### 5. Problem Statement
What default billing rules, GST configuration, grace-period behavior, and bulk import scope must engineering implement so subscription enforcement and pilot onboarding work deterministically?

### 6. Considered Alternatives
1. **Hardcode GST-inclusive prices and lock tenants immediately on `expires_at`:** Risks non-compliant B2B GST invoicing and breaks active college operations due to bank-transfer processing delays.
2. **Omit CSV/Excel import from MVP and import pilot assets manually via Django shell:** Fragile, non-repeatable, and contradicts the scalable pilot onboarding gate in Section 20 & 25.
3. **Configurable tax/plan parameters + 15-day restricted grace period + non-destructive expiry policy + CSV/Excel equipment bulk import in MVP:** Protects commercial flexibility, prevents accidental data loss, and delivers self-serve pilot onboarding.

### 7. Recommended Decision *(Synchronized `2026-11-27` with `GOV-001`–`GOV-006`)*
1. **Hybrid Annual Tiers, Add-Ons & Tax-Exclusive GST Configuration (`GOV-001`–`GOV-004`, `GOV-006`):**
   - Tiers follow **`Starter`, `Growth`, `Professional`, `Enterprise`** (`subscription_plans.includes_all_modules = true`, `GOV-002`), scaled by institution size with optional independently purchasable resource add-ons modifying `subscription_entitlements` (`GOV-001`, `GOV-003`).
   - Store `base_price_paise` on `subscription_plans` and add-on line charges as **configurable** commercial records (`₹19,999` / `₹39,999` / `₹69,999` hypotheses and all numeric quotas remain **unresolved / unapproved**).
   - Display base subscription pricing before GST (`tax_inclusive = false`, PO-approved `GOV-006`, **CA verification outstanding**), itemize GST separately, and display final payable `total_paise`; keep `gst_rate_bps` (`0` placeholder) and `sac_code` (`''` placeholder) configurable until CA confirms (`GOV-007`).
2. **15-Day Restricted-Access Grace Period & Non-Destructive Expiry (`GOV-005` `APPROVED` `2026-11-27`):**
   - Keep grace period configurable (`subscription_plans.default_grace_period_days = 15`, **approved `GOV-005`**) using **restricted access** during `GRACE_PERIOD`:
     - Users may log in.
     - Existing records remain accessible in read-only mode.
     - New bookings, new projects, and new operational transactions are disabled (`403`).
     - Institution administrators can renew.
     - Zero automatic data deletion occurs.
   - **Post-Grace Policy (`PENDING`):** Exact post-grace access and suspension policy once `expires_at + 15 days` elapses remains unresolved under `GOV-005` (non-destructive `EXPIRED_RESTRICTED` preserving historical reads, billing settlement, and `data_exports` remains the default non-destructive fallback pending final PO lock; expired data is **never** automatically deleted).
   - Subscription lifecycle states:
     - `PILOT` / `PENDING_ACTIVATION` / `ACTIVE` / `GRACE_PERIOD` (`15-day` restricted access) / `EXPIRED_RESTRICTED` (pending final `GOV-005` post-grace policy) / `TERMINATED`.
3. **Student Seats & Separated Project Quotas (`ADR-003`, `GOV-004` `APPROVED` `2026-11-27` & `2026-12-29` [`G4-Q1`–`Q3`, `G4-Q6`–`Q7`; `G4-Q4`/`G4-Q5` `PENDING`]):**
   - Enforces [ADR-003](#adr-003--student-accounts-and-subscription-limits): `max_staff_users` applies strictly to active staff/operator `memberships`; `student_profiles` do not consume licensed staff seats (`G4-Q6`).
   - Enforces `GOV-004`: `FACULTY_RESEARCH` consumes `max_research_projects`; `STUDENT_PROJECT` consumes `max_student_projects`; `INNOVATION` consumes dedicated `max_innovation_projects` (`G4-Q1`), with uniform `NON_QUOTA_CONSUMING_PROJECT_STATUSES = {DRAFT, CANCELLED, REJECTED}` across all three types (`COMPLETED` consumes quota, `G4-Q2`), governance `DRAFT`-only freeze lifted (`G4-Q3`; merged in `P7.2` `PR #36` & `P7.4` `PR #38`/`#37` on `main` `a2ff0a96`), and existing active subscriptions guaranteed `max_innovation_projects` via provisioning/backfill before fail-closed enforcement (`G4-Q7`). Commercial tier numeric limits (`G4-Q4`) and add-on packaging/SKUs/INR pricing (`G4-Q5`) remain **`PENDING`**.
4. **MVP Bulk Import Scope (`Accepted per Wave 2 §2`):**
   - Include **Equipment & Asset CSV/Excel (`.csv` / `.xlsx`) Bulk Import** inside the LabOps MVP (Phase 2/5): downloadable template, upload + dry-run validation preview (checking campus/lab/category codes and duplicates), row-level error CSV download, atomic or validated batch creation, and automatic QR identifier generation.

### 8. Technical Justification
A restricted 15-day grace window stops unrenewed booking/project/ledger creation immediately after expiry while letting institutional staff verify existing records and submit bank-transfer renewals without fear of data deletion; configurable pricing/tax/quota records allow engineering to build cleanly while CA/commercial numbers finalize. Self-serve asset import directly unblocks the >=80% pilot import criterion.

### 9. Implementation Consequences
- Middleware/permission layer enforces restricted read-only operational behavior during `GRACE_PERIOD` and post-grace states (allowing `/auth/*`, read-only views, `/billing/*` renewals, and self-service `/organization/exports/*` per non-destructive policy).
- Celery Beat daily job transitions `ACTIVE → GRACE_PERIOD` (and post-grace state once finalized) and dispatches renewal notifications.
- LabOps needs a bulk-import parser (e.g., `openpyxl` / CSV streaming) with bounded file size and Celery async execution for large spreadsheets.

### 10. Security Implications
Read-only enforcement happens server-side across API viewsets/services, not merely hidden in UI buttons; bulk Excel/CSV import enforces strict file size limits, formula-injection sanitization (`=`, `+`, `-`, `@` prefix escaping on export), and tenant-scoped foreign-key resolution.

### 11. Database Implications
`subscription_plans`, `subscription_entitlements` (supporting `max_research_projects`, `max_student_projects`, `max_innovation_projects`, and add-on overrides per `GOV-003`/`GOV-004`), and `billing_invoices` require explicit paise tax/subtotal columns and `15`-day `grace_period_days`; add `import_jobs` (optional tracking table for async bulk asset import results and error reports).

### 12. Related Documents
- [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (Sections 7.2–7.4, 14, 17, 20, 22)
- [ADR-003](#adr-003--student-accounts-and-subscription-limits)
- [SUBSCRIPTION_BILLING_SPECIFICATION.md](../06-business/SUBSCRIPTION_BILLING_SPECIFICATION.md)
- [GOVERNANCE_DECISION_REGISTER.md](../11-project-management/GOVERNANCE_DECISION_REGISTER.md) (`GOV-001`–`GOV-007`)
- [LABOPS_SPECIFICATION.md](../04-modules/LABOPS_SPECIFICATION.md)
