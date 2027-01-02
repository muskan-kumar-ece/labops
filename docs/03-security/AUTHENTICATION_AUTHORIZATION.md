# LabOps — Authentication & Authorization Specification

**Document Status:** Active (Wave 3 — Security Architecture)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)  
**Architecture Decisions:** [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-002`, `ADR-003`, `ADR-004`, `ADR-005`)  
**Companion Specs:** [MULTI_TENANCY_SPECIFICATION.md](../01-architecture/MULTI_TENANCY_SPECIFICATION.md) | [SECURITY_SPECIFICATION.md](./SECURITY_SPECIFICATION.md) | [DATA_PRIVACY.md](./DATA_PRIVACY.md)

---

## 1. User Registration and Invitation (`ADR-004`)

- **No Unrestricted Public Self-Registration:** Public `/register` endpoints do not exist for institutions or arbitrary staff.
- **Bootstrap Flow:** Platform Super Admin creates the `Tenant`, seeds the 15 default roles, auto-creates `"Main Campus"`, and sends an initial `Institution Owner` invitation.
- **Staff Invitation Flow:** Institution Owner / Institution Admin / authorized Campus Admin invites staff via `POST /api/v1/organization/invitations/`.
  - Generates a 256-bit cryptographically random secret sent once via email link (`/accept-invite?token=...`), storing **only** `SHA-256(token)` in `invitations.token_hash` (72-hour configurable expiry).
  - Enforces `max_staff_users` subscription limit before issuing or activating staff seats (`ADR-003`).
  - If the email has no existing `users` record, `/accept-invite` sets `full_name` and password; if an existing multi-tenant user accepts, they authenticate first and link the new `memberships` row.

---

## 2. Login

- **Endpoint:** `POST /api/v1/auth/login/` (email + password; case-insensitive lookup on `LOWER(email)`).
- **Password Hashing:** Django Argon2id primary hasher (with strong parameters) and constant-time comparison; uniform generic failure message (`"Invalid email or password"`) preventing email enumeration.
- **Account & Membership Checks:** Rejects `DISABLED` / `LOCKED` accounts; checks active memberships (`auth_get_user_memberships(user_id)`). If user has `is_platform_admin = false` and zero active non-suspended memberships, denies workspace login cleanly.
- **MFA Gate:** If MFA is enrolled (or mandatory for user's role), returns `{ "mfa_required": true, "challenge_token": "..." }` (short-lived 5-minute signed challenge) prior to issuing workspace auth cookies.

---

## 3. Logout

- **Single-Session Logout (`POST /api/v1/auth/logout/`):** Marks current `user_sessions` row `revoked_at = now()`, `revoked_reason = 'LOGOUT'`, and clears `access_jwt` and `refresh_jwt` cookies (`Max-Age=0`).
- **Logout All Devices (`POST /api/v1/auth/logout-all/`):** Revokes all active `user_sessions` for `request.user.id`.

---

## 4. Access Token

- **Format:** Signed JWT (`EdDSA` or `RS256` recommended; `HS256` with high-entropy rotating secret acceptable initially).
- **Lifetime Default:** **15 minutes** *(configured via `AUTH_ACCESS_TOKEN_TTL_MINUTES`, explicitly subject to security review before launch)*.
- **Claims:** `sub` (`user_id`), `sid` (`user_session_id`), `tid` (`active_tenant_id`, nullable for platform-only admins), `mid` (`active_membership_id`), `mfa` (`true`/`false`), `iat`, `exp`, `jti`.
- **Zero-Trust Validation:** Middleware verifies JWT signature, expiration, active session/revocation state (fast Redis revocation check when needed), and server-bound `tid`.

---

## 5. Refresh Token Rotation

- **Lifetime Default:** **7 days** *(configured via `AUTH_REFRESH_TOKEN_TTL_DAYS`, explicitly subject to security review)*.
- **Single-Use Rotation (`POST /api/v1/auth/refresh/`):**
  1. Reads `refresh_jwt` cookie; computes `SHA-256` hash.
  2. Looks up matching `user_sessions` row.
  3. If valid (`revoked_at IS NULL` and `expires_at > now()`): generates a new refresh token inside the **same `token_family_id`**, updates `refresh_token_hash`, extends/rotates expiry per sliding/absolute cap, re-verifies active `membership` and `tenant` status, and issues fresh `access_jwt` + `refresh_jwt` `HttpOnly` cookies.

---

## 6. Refresh Token Revocation & Reuse Detection

- **Reuse Detection:** If a previously rotated/revoked `refresh_token_hash` (or invalid token belonging to an active family) is presented, the server treats it as a **token theft indicator**: immediately revokes **every session in that `token_family_id`** (and optionally all user sessions), emits a high-severity `audit_logs` alert, and clears cookies (`401 Unauthorized`).
- **Forced Revocation Triggers:** Password reset, password change, MFA reset, membership suspension/revocation, or admin session termination immediately revokes affected `user_sessions`.

---

## 7. HttpOnly Cookies (`ADR-004`)

| Cookie Name | Flags | Purpose |
|---|---|---|
| `labops_access` | `HttpOnly; Secure; SameSite=Lax; Path=/` | Carries 15-min Access JWT (inaccessible to JS) |
| `labops_refresh` | `HttpOnly; Secure; SameSite=Lax; Path=/api/v1/auth/` | Scoped strictly to `/api/v1/auth/` endpoints (`refresh`, `logout`, `switch-tenant`) |
| `csrftoken` | `Secure; SameSite=Lax; Path=/` (JS-readable) | Supplies CSRF token read by frontend and echoed in `X-CSRFToken` header |

*(In local HTTP development only, `Secure` may be toggled via environment flag; staging and production require `HTTPS` everywhere.)*

---

## 8. CSRF Protection

- Required on **all** cookie-authenticated unsafe HTTP methods (`POST`, `PUT`, `PATCH`, `DELETE`).
- Enforced by Django `CsrfViewMiddleware`: validates `X-CSRFToken` header against `csrftoken` cookie AND verifies `Origin` / `Referer` against `CSRF_TRUSTED_ORIGINS`.
- Next.js SSR Server Components perform read-only `GET` requests forwarding cookies; client mutations send `credentials: 'include'` + `X-CSRFToken` (or execute via same-origin reverse proxy `/api/v1/*`).

---

## 9. Tenant Switching (`ADR-004`)

1. Authenticated user requests `GET /api/v1/auth/memberships/` → returns only `ACTIVE` memberships belonging to `request.user.id` across non-terminated tenants.
2. User selects target institution via `POST /api/v1/auth/switch-tenant/` with `{ "tenant_id": "<uuid>" }` + `X-CSRFToken`.
3. Server verifies active `memberships` row for `(request.user.id, tenant_id)` and checks `tenant.status NOT IN ('SUSPENDED', 'TERMINATED')`.
4. Server updates `user_sessions.active_tenant_id = tenant_id`, rotates tokens, and sets fresh `labops_access` & `labops_refresh` cookies carrying the new server-signed `tid` & `mid`.
5. Client-provided headers (`X-Tenant-ID`), query parameters, or body `tenant_id` overrides on operational endpoints are **never** honored.

---

## 10. MFA / TOTP Policy

| Role / Category | MVP Requirement | Post-MVP Expansion |
|---|---|---|
| **Platform Super Admin** | **Mandatory** (enforced at login & control-plane routes) | Mandatory |
| **Institution Owner** | **Mandatory** (enforced at invite acceptance / first login before accessing workspace) | Mandatory |
| **Institution Administrator** (and University Admin) | **Mandatory** (enforced via MFA enrollment gate) | Mandatory |
| **All Other Institutional Staff** | Optional self-enrollment supported in MVP | Configurable tenant-wide enforcement (`require_mfa_all_staff` tenant policy) |

- **Implementation:** RFC 6238 TOTP (6-digit, 30s step, ±1 step window), `mfa_secret_encrypted` encrypted with KMS/application envelope key, plus 10 hashed single-use recovery backup codes (`mfa_recovery_hashes`). Rate-limited to max 5 verification attempts per 5 minutes.

---

## 11. Password Reset

- Initiated via `POST /api/v1/auth/password-reset/request/` (`{ email }`): always returns `202 Accepted` regardless of email existence to prevent enumeration.
- Generates single-use 256-bit token (hashed SHA-256, 30-minute expiry) emailed via Celery worker.
- Confirmation (`POST /api/v1/auth/password-reset/confirm/`) validates password strength, updates `password_hash`, **revokes all `user_sessions`**, and logs `password.reset` in `audit_logs`.

---

## 12. Account Recovery

1. **Self-Service MFA Recovery:** User submits a single-use backup recovery code on the MFA challenge step (consumes and invalidates that hash).
2. **Institutional Admin Reset:** If a staff member loses both authenticator device and backup codes, an `Institution Owner` / `Institution Administrator` (for tenant users) or `Platform Super Admin` (for Owners, after out-of-band identity verification) triggers an MFA reset, revoking existing sessions and requiring fresh TOTP enrollment. All resets are logged permanently in `audit_logs` / `platform_audit_logs`.

---

## 13. Session Management

- Users inspect active sessions (`GET /api/v1/auth/sessions/`) showing device/browser user-agent, masked/approximate IP, `active_tenant`, `last_used_at`, and `is_current`.
- Users can revoke any individual session (`DELETE /api/v1/auth/sessions/{id}/`).
- Changing role permissions or membership status bumps `memberships.permission_version` (invalidating Redis permission cache immediately) and revokes sessions upon suspension/revocation.

---

## 14. Role-Based Access Control (RBAC)

- **Effective Permission Formula:**  
  `EffectivePermissions(membership) = (Union(Permissions of Active Assigned Roles via membership_roles) ∪ Direct GRANT overrides) \ Direct DENY overrides`  
  *Explicit `DENY` in `membership_permissions` always overrides any role grant.*
- **Custom Roles:** Institutions can clone or create custom roles inside `roles` and bind granular permissions from the global `permissions` catalog.
- **Role Namespaces (7 Canonical Namespaces):** `platform.*`, `organization.*`, `labops.*`, `researchops.*`, `industryops.*`, `billing.*`, `analytics.*` (note: audit log viewing sits under `organization.audit.view`; reports/exports sit under `analytics.reports.*` & `organization.exports.*`).

---

## 15. Object-Level Permissions & Hierarchical Scoping

RBAC permissions answer *"Can the user perform action X?"*; **Scope Resolution** answers *"On which institutional records?"*:

| Membership `scope_level` | Visibility & Write Scope |
|---|---|
| `TENANT` | All campuses, departments, labs, projects, and companies in the tenant |
| `CAMPUS` | Records where `campus_id IN membership.scoped_campus_ids` |
| `DEPARTMENT` | Records where `department_id IN membership.scoped_department_ids` (or assigned lab `incharge_membership_id = membership.id`) |
| `OWNED_ONLY` | Records created by / assigned to the user (`reported_by`, `requested_by`, `technician_membership_id`, `principal_investigator_id`, `project_guides`) |

**Special Object Rules:**
- **QR Asset Lookup (`GET /api/v1/labops/assets/qr/{qr_identifier}/`):** Requires active session + `labops.assets.view` + asset within caller's campus/department scope (or read-only fault-reporting visibility if permitted); cross-tenant QR scans return `404`.
- **Asset Hard Delete (`labops.assets.delete`):** Blocked for all roles once operational history exists (`409 Conflict`, `ADR-011`).
- **ResearchOps Scoped Enforcement & Composite Dashboard Gate (`M5.7` Gates #2–#4):** `faculty_member` lacking `researchops.projects.approve` is self-only on `faculty_profiles` and cannot reassign peer project PIs; `OWNED_ONLY` profile creates/updates enforce `scope.campus_ids` / `scope.department_ids` (`ScopeResolver`); `GET /api/v1/researchops/members/` grants scoped candidate lookup (`TENANT`/`CAMPUS`/`DEPARTMENT`/`OWNED_ONLY` self-only) to holders of `researchops.profiles.manage | .projects.create | .projects.update | .projects.approve` without requiring admin `organization.*` permissions; and `GET /api/v1/researchops/dashboard/` requires **both** `analytics.dashboard.view` **AND** `researchops.projects.view` (preserving `GOV-015` disabled).
- **IndustryOps MoU Authorization & Strict Fail-Closed Org Scope (`M6-PO-07` — `D-02` & `D-07`, Planned M6.3):**
  - **`D-02` Split:** MoU metadata reads (`GET /mous/`, `/{id}/`, `/mous/expiring/`, `/{id}/history/`) accept `industryops.mous.manage` **OR** `industryops.companies.view`; **signed MoU PDF download** (`MouAgreement.signed_document_id`, `/mous/{id}/signed-document/download-url/`, `mou`-typed `industry_documents`, and shared `/documents/{file_id}/download-url/`) and **all MoU writes** (create/update/activate/terminate/renew/PDF upload-attach) require **`industryops.mous.manage` ONLY** (`industryops.companies.view` alone must fail closed `403` on signed PDFs and writes; `GOV-015` stays disabled).
  - **`D-07` Fail-Closed Org Scope:** `TENANT`-scoped admins (`institution_owner`, `institution_admin`, `university_admin`) and `industry_relations_officer` memberships access institution-wide (`NULL, NULL`) MoUs as well as campus and department MoUs per their permissions; `CAMPUS`-scoped users access **only** `campus_id IN scope.campus_ids` MoUs; `DEPARTMENT`-scoped users access **only** `department_id IN scope.department_ids` MoUs; `OWNED_ONLY` stays fail-closed within any assigned org scope and NEVER widens to `(NULL, NULL)` institution-wide rows. Creating/updating with `department_id` and omitted `campus_id` auto-resolves `campus_id` from `Department`; mismatched `(campus_id, department_id)` fails `400`, backed by M6.3 `chk_mou_dept_requires_campus` (`department_id IS NULL OR campus_id IS NOT NULL`).
- **IndustryOps Visits & Expert Sessions Authorization & Scope (`M6-PO-09-A` & `M6-PO-09-B`, Approved):**
  - **RBAC (`D-02` Resolved):** Visit reads (`GET /visits/`, `/{id}/`) accept `industryops.visits.manage` **OR** `industryops.companies.view`, while visit mutations require `industryops.visits.manage` ONLY. Expert session reads accept `industryops.visits.manage` **OR** `industryops.companies.manage` **OR** `industryops.companies.view`, while expert session writes accept `industryops.visits.manage` **OR** `industryops.companies.manage` (honoring `DENY` overrides on every permission). Holding `.visits.manage` never grants CRM mutations on `/companies/*`, `/contacts/*`, `/interactions/*`, or `/companies/{id}/documents/`. `catalog.py` remains unchanged and `GOV-015` disabled.
  - **Faculty `DEPARTMENT` vs `OWNED_ONLY` & Company Reference:** Both tables enforce tenant, campus (`Department.campus_id`), and `department_id` boundaries. `ScopeLevel.OWNED_ONLY` restricts access strictly to records where `lead_faculty_membership_id == caller.membership.id` (visits) or `coordinator_membership_id == caller.membership.id` (sessions) intersected with assigned org bounds. Seeded `faculty_member` roles (`default_scope = DEPARTMENT` in `catalog.py`) lacking HOD, officer, or admin oversight (`department_head`, `industry_relations_officer`, `placement_officer`, `.companies.manage`, `organization.departments.manage`, admins) are capped identically to **self-led / self-coordinated ownership** inside their `DEPARTMENT` bounds (cannot read/mutate peer faculty engagements -> `403`). Authorized users may link any tenant non-`INACTIVE` company on visits/sessions without `Company.owner_membership_id` blocking dept/faculty actors, backed by minimal read-only `GET /api/v1/industryops/companies/options/`.
- **IndustryOps Sponsored Projects & Collaboration Outcomes Authorization & Hybrid Scope (`M6-PO-10-A1`–`A6` & `M6-PO-10-B1`/`B2`/`B2-C1`, Approved Governance Baseline):**
  - **`M6-PO-10-A1` Bounded Internal ResearchOps Adapter:** `industryops.sponsored_projects.manage` callers (including `industry_relations_officer`, who lacks general `researchops.projects.create`) create atomic `ResearchProject` links strictly via `researchops.services.create_project_for_sponsorship(...)` (`catalog.py` unchanged; `/researchops/*` UI/API stays gated; `ScopeResolver`, `OWNED_ONLY` denial, `{DRAFT, PROPOSED}`, and `GOV-004` preserved).
  - **`M6-PO-10-A2` / `A4` / `A5` Sponsored Projects & SOW Confidentiality:** All `SponsoredProject` reads (`GET /sponsored-projects/*`), selector options (`GET /research-projects/options/`), and writes require **`industryops.sponsored_projects.manage` ONLY** (`companies.view`, `outcomes.manage`, `visits.manage`, `researchops.*` excluded `403`). `sponsorship_amount_paise` MUST remain hidden from non-`.sponsored_projects.manage` callers (`A4`). Dedicated SOW endpoints (`/sponsored-projects/{id}/sow/*`) AND shared `/api/v1/documents/{file_id}/download-url/` require `.sponsored_projects.manage` + org scope ONLY (`M6.6 Stage 1` [`PR #23`] implemented the `/sow/*` routes and fail-closed `industryops/services/documents.py` confirm/read/AV & `/companies/{id}/documents/` SOW isolation).
  - **`M6-PO-10-A3` Scoped Non-Financial Outcome Reads:** Outcome reads (`GET /outcomes/*`) accept **`industryops.outcomes.manage` OR (`analytics.dashboard.view` AND (`researchops.publications.verify` OR `researchops.patents.verify` OR `organization.audit.view`))** inside `(campus_id, department_id)` org bounds (omitting `sponsorship_amount_paise` per `A4`; excluding `read_only_user`, `faculty_member`, `lab_*`, `inventory_manager`, and `.companies.view`-only callers); outcome writes (`POST`/`PATCH`) require `industryops.outcomes.manage` ONLY.
  - **`M6-PO-10-B1` / `B2` / `B2-C1` Hybrid Org Scope:** Nullable `(campus_id, department_id)` (`merged in Stage 1 0005_sponsored_project_org_scope` [`PR #23`] for `sponsored_projects`; `merged in Stage 2B 0006_collaboration_outcome_org_scope` [`PR #26`] for `collaboration_outcomes`) with fail-closed `D-07` `ScopeResolver` visibility (`TENANT` sees all incl. `NULL, NULL`; `CAMPUS`/`DEPARTMENT` restricted strictly to matching bounds; `OWNED_ONLY` denied `403`; single-scope consistency across linked entities; never inferred from `Company.owner_membership_id` or city).

---

## 16–28. Canonical Role Profiles (MVP Operational & Administrative Roles)

*(Aligned with [Master PRD Sec 3.3](../labops-master-prd-architecture.md#L121-L139) and Wave 3 §4 requirements 16–29.)*

| # | Role (Predefined Slug) | Scope Level | Core Responsibilities & Capabilities |
|---:|---|---|---|
| 16 | **Platform Super Admin** (`platform_super_admin`, `is_platform_admin=true`) | Global Control Plane (`platform.*`) | Provisions tenants, approves subscriptions, generates/verifies invoices & payments, manages `subscription_plans`, views `platform_audit_logs` & `support_tickets`. Isolated from ordinary tenant operations; MFA mandatory. |
| 17 | **Institution Owner** (`institution_owner`) | `TENANT` | Highest institutional authority: full control across `organization.*`, `billing.*`, `labops.*`, `researchops.*`, `industryops.*`, `analytics.*`, including security settings & data exports. MFA mandatory. |
| 18 | **Institution Administrator** (`institution_admin`) *(+ `university_admin`, `campus_admin`)* | `TENANT` (or `CAMPUS` for Campus Admin) | Day-to-day org admin: manages campuses/departments, invites staff, manages roles, views audit logs, oversees all 3 modules (`university_admin` spans all university campuses; `campus_admin` scoped to assigned `campus_ids`). MFA mandatory for Institution/University Admin. |
| 19 | **Department Head (HOD)** (`department_head`) | `DEPARTMENT` | Manages labs, assets, transfers, approvals, research/student project approvals, guide assignments, and departmental analytics within assigned `department_ids`. |
| 20 | **Lab Manager / Lab In-charge** (`lab_manager`) *(maps to PRD "Laboratory In-charge")* | `DEPARTMENT` / Assigned Labs | Full management of assigned labs, assets, QR tags, CSV imports, maintenance triage/assignment/closure, calibration, bookings approval, and consumable inventory. |
| 21 | **Lab Technician** (`lab_technician`) | `DEPARTMENT` / Assigned Labs | Views assigned labs/assets, creates & updates maintenance worklogs (`maintenance_records`), records stock issues/receipts, views calibration & bookings. Cannot delete assets or approve stock variances. |
| 22 | **Faculty Member** (`faculty_member`) | `DEPARTMENT` *(default in `catalog.py`; self-capped on profiles & M6.5 visits/sessions)* / `OWNED_ONLY` | Maintains `faculty_profiles`, creates/leads research projects & student projects, logs own led industrial visits & coordinated expert sessions (`M6-PO-09-B`), manages milestones/funding/publications/patents/prototypes, reports maintenance faults, requests lab/asset bookings. |
| 23 | **Research Coordinator** (`research_coordinator`) *(+ `research_director`)* | `DEPARTMENT` (Coordinator) / `TENANT` (Director) | Approves/reviews projects, allocates guides, verifies publications/patents/innovation records, monitors grant utilization & research KPIs (`research_director` holds tenant-wide research oversight). |
| 24 | **Industry Relations Officer** (`industry_relations_officer`) | `TENANT` | Manages `companies`, `company_contacts`, interactions, `mou_agreements`, `faculty_industry_visits`, `sponsored_projects` (including creating linked `research_projects`), `expert_sessions`, and `collaboration_outcomes`. |
| 25 | **Placement Officer** (`placement_officer`) | `TENANT` | Manages `companies`, `internship_opportunities`, `internship_applications`, `student_internships`, `student_profiles` placement tracking, and industry engagement reports. |
| 26 | **Inventory Manager** (`inventory_manager`) | `TENANT` or `CAMPUS` / `DEPARTMENT` | Specialized optional/predefined storekeeper role managing `consumables`, `inventory_locations`, `stock_transactions`, `stock_adjustments` approvals, `suppliers`, and `purchase_records` across labs/stores. |
| 27 | **Auditor** (`auditor`) | `TENANT` | Read-only inspection across `labops.*.view`, `researchops.*.view`, `industryops.*.view`, `billing.*.view`, `analytics.*.view`, and `organization.audit.view`. Zero mutation permissions. |
| 28 | **Read-Only User** (`read_only_user`) | `DEPARTMENT` or `CAMPUS` | Scoped view-only access to permitted module records and dashboards without audit logs or billing access. |

---

## 29. Future Student and External Partner Roles (Reserved Inactive in MVP)

- **`Student` (`student_portal_user`, `is_portal_role = true`):** Seeded inactive in MVP (`ADR-003`). `student_profiles` operate without login credentials in MVP; activating Student Portal post-MVP attaches `membership_id` with `counts_toward_seat_limit = false` and `OWNED_ONLY` access to their own projects, milestones, and internship records.
- **`Company Partner` (`external_partner`, deferred):** Excluded from MVP (`ADR-009`). Future partner portal will scope external contacts strictly to their own `company_id` opportunities and sponsored project summaries via `source_channel = 'PARTNER_PORTAL'`.

---

## 30. Complete Permission Matrix (Canonical Namespaces)

Legend: `V` = View, `M` = Manage (Create/Update/Approve/Manage), `C` = Create/Report only, `O` = Owned/Assigned only, `—` = None. *(Platform Super Admin operates exclusively on `platform.*` via Control Plane and holds `—` on tenant operational namespaces. `university_admin` inherits `Inst Admin` across all campuses under a university tenant; `campus_admin` inherits `Inst Admin` scoped strictly to assigned `campus_ids`; `research_director` inherits `Res Coord` at `TENANT` scope.)*

| Canonical Permission | Plat Admin | Owner | Inst Admin | HOD | Lab Mgr | Lab Tech | Faculty | Res Coord | Ind Officer | Place Officer | Inv Mgr | Auditor | Read Only |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `platform.tenants.manage` | **M** | — | — | — | — | — | — | — | — | — | — | — | — |
| `platform.subscriptions.manage` | **M** | — | — | — | — | — | — | — | — | — | — | — | — |
| `platform.billing.verify` | **M** | — | — | — | — | — | — | — | — | — | — | — | — |
| `platform.audit.view` | **V** | — | — | — | — | — | — | — | — | — | — | — | — |
| `organization.profile.manage` | — | **M** | **M** | V | V | V | V | V | V | V | V | V | V |
| `organization.campuses.manage` | — | **M** | **M** | V | V | V | V | V | V | V | V | V | V |
| `organization.departments.manage` | — | **M** | **M** | M (dept) | V | V | V | V | V | V | V | V | V |
| `organization.users.invite` | — | **M** | **M** | — | — | — | — | — | — | — | — | — | — |
| `organization.roles.manage` | — | **M** | **M** | — | — | — | — | — | — | — | — | — | — |
| `organization.audit.view` | — | **V** | **V** | — | — | — | — | — | — | — | — | **V** | — |
| `organization.exports.manage` | — | **M** | **M** | — | — | — | — | — | — | — | — | — | — |
| `billing.subscription.view` | — | **V** | **V** | — | — | — | — | — | — | — | — | **V** | — |
| `billing.subscription.manage` | — | **M** | **M** | — | — | — | — | — | — | — | — | — | — |
| `labops.laboratories.view` | — | V | V | V | V | V | V | V | V | — | V | V | V |
| `labops.laboratories.manage` | — | **M** | **M** | **M** | **M** | — | — | — | — | — | — | — | — |
| `labops.assets.view` | — | V | V | V | V | V | V | V | — | — | V | V | V |
| `labops.assets.create` / `.update` | — | **M** | **M** | **M** | **M** | — | — | — | — | — | — | — | — |
| `labops.assets.decommission` / `.delete` | — | **M** | **M** | **M** | **M** | — | — | — | — | — | — | — | — |
| `labops.assets.import` | — | **M** | **M** | **M** | **M** | — | — | — | — | — | — | — | — |
| `labops.maintenance.create` | — | C | C | C | C | C | C | C | — | — | C | — | — |
| `labops.maintenance.assign` / `.close` | — | **M** | **M** | **M** | **M** | **O** (worklog) | — | — | — | — | — | — | — |
| `labops.calibration.manage` | — | **M** | **M** | **M** | **M** | **C** | — | — | — | — | — | — | — |
| `labops.inventory.view` | — | V | V | V | V | V | V | — | — | — | V | V | V |
| `labops.inventory.transact` | — | **M** | **M** | **M** | **M** | **M** | — | — | — | — | **M** | — | — |
| `labops.inventory.adjust` | — | **M** | **M** | **M** | **M** | — | — | — | — | — | **M** | — | — |
| `labops.suppliers.manage` | — | **M** | **M** | **M** | **M** | — | — | — | — | — | **M** | — | — |
| `labops.bookings.request` | — | C | C | C | C | C | C | C | — | — | — | — | — |
| `labops.bookings.approve` | — | **M** | **M** | **M** | **M** | — | — | — | — | — | — | — | — |
| `researchops.profiles.manage` | — | **M** | **M** | **M** | — | — | **O** | **M** | — | — | — | — | — |
| `researchops.students.manage` | — | **M** | **M** | **M** | — | — | **C/O** | **M** | — | **M** | — | — | — |
| `researchops.projects.view` | — | V | V | V | V | — | V | V | V | — | — | V | V |
| `researchops.projects.create` / `.update` | — | **M** | **M** | **M** | — | — | **O** | **M** | — | — | — | — | — |
| `researchops.projects.approve` | — | **M** | **M** | **M** | — | — | — | **M** | — | — | — | — | — |
| `researchops.funding.manage` | — | **M** | **M** | **M** | — | — | **O** | **M** | — | — | — | — | — |
| `researchops.publications.manage` / `.verify` | — | **M** | **M** | **M** | — | — | **O** (submit) | **M** (verify) | — | — | — | — | — |
| `researchops.patents.manage` / `.verify` | — | **M** | **M** | **M** | — | — | **O** (submit) | **M** (verify) | — | — | — | — | — |
| `researchops.innovation.manage` | — | **M** | **M** | **M** | — | — | **O** | **M** | — | — | — | — | — |
| `industryops.companies.view` | — | V | V | V | — | — | V | V | V | V | — | V | V |
| `industryops.companies.manage` | — | **M** | **M** | — | — | — | — | — | **M** | **M** | — | — | — |
| `industryops.mous.manage` | — | **M** | **M** | V *(Meta via `companies.view`; PDF/Write denied)* | — | — | — | — | **M** | V *(Meta via `companies.view`; PDF/Write denied)* | — | V *(Meta via `companies.view`; PDF/Write denied)* | V *(Meta via `companies.view`; PDF/Write denied)* |
| `industryops.internships.manage` | — | **M** | **M** | — | — | — | — | — | **M** | **M** | — | — | — |
| `industryops.sponsored_projects.manage` | — | **M** | **M** | — | — | — | — | — | **M** | — | — | — | — |
| `industryops.visits.manage` | — | **M** | **M** | **M** | — | — | **M (`O` — own led/coord in dept)** | V *(Reads via `companies.view`)* | **M** | **M** | — | V *(Reads via `companies.view`)* | V *(Reads via `companies.view`)* |
| `industryops.outcomes.manage` | — | **M** | **M** | **V** *(Non-fin via `A3`)* | — | — | — | **V** *(Non-fin via `A3`)* | **M** | **M** | — | **V** *(Non-fin via `A3`)* | — |
| `analytics.dashboard.view` | — | **V** | **V** | **V** (dept) | **V** (lab) | **V** (lab) | **V** (dept) | **V** | **V** | **V** | **V** | **V** | **V** |
| `analytics.reports.export` | — | **M** | **M** | **M** (dept) | **M** (lab) | — | — | **M** | **M** | **M** | **M** | — | — |

> **`D-02` / `D-07` / `M6.7` / `M6-PO-06` / `M6-PO-09` / `M6-PO-10` Canonical RBAC Note (`permissions.catalog` Unchanged; `GOV-015` Disabled):** In `backend/apps/permissions/catalog.py`, `industryops.companies.view` is the sole seeded read key across the `7` `industryops.*` permissions (`Place Officer`, `HOD`, `Faculty`, `Res Coord`, `Res Dir`, `Auditor`, and `Read Only` do **not** currently hold `industryops.mous.manage`, `.internships.manage`, `.sponsored_projects.manage`, or `.outcomes.manage`, `Ind Officer` does **not** hold `researchops.students.manage` or `researchops.projects.create`, and `HOD`/`Faculty` lack `industryops.internships.manage`). For **M6.3 MoUs (`D-02` & `D-07` Approved via `M6-PO-07`)**: MoU metadata reads accept **`industryops.mous.manage` OR `industryops.companies.view`** strictly within `D-07` fail-closed org scope (with `campus_admin` holding `.mous.manage` scoped to `CAMPUS`), whereas **signed MoU PDF download and all MoU writes require `industryops.mous.manage` ONLY** + tenant & `D-07` org scope (`companies.view`-only roles receive `403` on signed PDF download & writes, preserving `catalog.py` unchanged and `GOV-015` `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`). For **M6.4 Internships (`M6-PO-06` Option A + `M6-PO-08-A/B/C` Approved)**: **every** M6.4 endpoint — `/students/`, `/internships/*`, `/internship-applications/*`, `/student-internships/*`, and completion certificate upload/download (including shared `/documents/{file_id}/download-url/`) — is gated strictly and exclusively on `industryops.internships.manage` (`companies.view`-only roles & faculty mentors excluded; `OWNED_ONLY` denied `403`; nomination/onboarding fail-closed pending `GOV-024`). For **M6.5 Visits & Expert Sessions (`M6-PO-09-A`/`B`/`D` Approved)**: Visit reads (`GET /visits/*`) accept `.visits.manage` OR `.companies.view` and Expert Session reads (`GET /expert-sessions/*`) accept `.visits.manage` OR `.companies.manage` OR `.companies.view` (permitting `research_coordinator`, `research_director`, `auditor`, and `read_only_user` scoped reads without mutations); Visit writes require `.visits.manage` ONLY, while Expert Session writes accept `.visits.manage` OR `.companies.manage`; `faculty_member` (lacking HOD/officer/admin oversight) and `OWNED_ONLY` callers are self-scoped (`lead_faculty_membership_id`/`coordinator_membership_id == caller`) inside org bounds without granting CRM writes or `company_documents` access (`M6-PO-09-C`); minimal `/companies/options/` (`id`, `name`, `status`, `industry_sector`, `city`) & `/members/` accept `.visits.manage`. For **M6.6 Sponsored Projects & Collaboration Outcomes (`M6-PO-05`, `M6-PO-10-A1`–`A5`, & `M6-PO-10-B1`/`B2` Approved)**: all `SponsoredProject` reads/writes, SOW uploads/downloads (`/sponsored-projects/{id}/sow/*` & shared `/documents/{file_id}/download-url/`), `research-projects/options/`, and `sponsorship_amount_paise` visibility require **`industryops.sponsored_projects.manage` ONLY** (`companies.view`, `outcomes.manage`, `visits.manage`, and `researchops.*` excluded `403`), while `industry_relations_officer` creates atomic linked `ResearchProject` rows solely via `researchops.services.create_project_for_sponsorship(...)` (`A1`, respecting `ScopeResolver`, `OWNED_ONLY` denial, `{DRAFT, PROPOSED}`, & `GOV-004`); `CollaborationOutcome` reads accept **`industryops.outcomes.manage` OR (`analytics.dashboard.view` AND (`researchops.publications.verify` OR `researchops.patents.verify` OR `organization.audit.view`))** strictly inside `(campus_id, department_id)` org bounds without financial exposure (`A3`/`A4`: enabling `department_head`, `research_coordinator`, `research_director`, & `auditor`, while excluding `read_only_user`, `faculty_member`, `lab_*`, `inventory_manager`, and `.companies.view`-only roles), and outcome writes require `industryops.outcomes.manage` ONLY (`OWNED_ONLY` denied across both). For `M6.7` (`GET /api/v1/industryops/dashboard/`), access requires **both** `analytics.dashboard.view` **AND** at least one seeded canonical `industryops.*` permission — blocking LabOps-only roles cleanly with `403`.
> *(Phase 7 Closure Remediation Governance Note — Auditor Read-Only & Export Separation): Per `backend/apps/permissions/catalog.py` and Product Owner Decision #2, the `auditor` role holds strictly read/view permissions (`organization.audit.view`, `billing.subscription.view`, `labops.laboratories.view`, `labops.assets.view`, `labops.inventory.view`, `researchops.projects.view`, `industryops.companies.view`, `analytics.dashboard.view`) with **zero** export permissions (`organization.exports.manage` and `analytics.reports.export` remain `—`). Future Phase 8 analytical report exports (`analytics.reports.export`) remain distinct from tenant-wide `organization.exports.manage` archives (`reports/views.py`, `ScopeLevel.TENANT`), which stay restricted without widening institutional export permissions (Product Owner Decisions #2, #4).*
