# LabOps — Phase-2 Pre-Commit Security, Architecture & Quality Audit

**Date:** 2026-11-29  
**Audit Scope:** `PHASE-2` — Authentication, TOTP MFA, 15-Role RBAC (`ScopeResolver`, `DENY`-wins overrides), Organization Admin API, Platform Control Plane, Migrations (`accounts/0003`, `permissions/0005`), Frontend App Router & Offline/CI Test Readiness  
**Baseline Audited:** Uncommitted Phase-2 working tree atop Phase-1 closure commit `d1a8a11` (`main`)  
**Verdict:** **`CONDITIONAL PASS (Remediated 2026-11-29)`** *(Section 6 pre-push review identified **5 Critical** and **10 High** findings [`HOLD`]; all Critical, High, and security-sensitive Medium/Low findings were remediated and re-verified in [PHASE_2_SECURITY_REMEDIATION_REPORT.md](./PHASE_2_SECURITY_REMEDIATION_REPORT.md) with `105 passed, 12 deselected` offline backend tests at `92%` coverage and `14/14` Vitest tests. Awaits remote PG 16/Redis/Playwright CI execution + open specialist approvals `GOV-006`–`GOV-025`.)*

---

## 1. Executive Summary

An independent, adversarial audit of the Phase-2 implementation was conducted prior to staging, committing, or pushing changes. While the core Phase-2 design (custom PBKDF2/Argon2-ready `User`, Fernet-encrypted RFC 6238 TOTP secrets, `DENY`-wins RBAC evaluator, transaction-local PostgreSQL RLS binding, and isolated `platform_admin` alias) was structurally sound, deep code and boundary inspection uncovered **11 concrete security, privilege-escalation, resilience, and UX defects** plus an offline Phase-2 coverage gap on organization/RBAC HTTP views and domain services.

All 11 defects have been remediated in code and verified with expanded unit and API regression suites:

- **Backend Phase-2 Offline Coverage:** Raised from `87 passed` (`66%` across `apps`) to **`96 passed, 9 deselected` (`3` `postgres_rls` + `6` `cloud_live` deselected)** with **`92%` statement coverage (`3,136` statements, `244` missed) across all Phase-2 apps** — every core Phase-2 service, view, crypto, and evaluator module now sits at **`85%`–`100%`**.
- **Frontend Verification:** Expanded Vitest coverage from `9` to **`11 passed`** (`3` files), plus Playwright unauthenticated/accessibility specs (`frontend/e2e/smoke.spec.ts`), `0` ESLint/TypeScript/Prettier/npm-audit issues, and a clean Next.js `16.4.6` production build (`16` App Router pages).
- **Master PRD Integrity:** `docs/labops-master-prd-architecture.md` remains byte-for-byte unmodified (`52,623` bytes, SHA-256 `E1E42ACE48537281A15A95CDB0BC2067B063673E3FC3628EFE852A2C87F0E1C1`).

```mermaid
flowchart LR
  A["Phase-2 Initial Audit"] --> B["11 Findings Identified<br/>(Auth, RBAC Scope/Escalation, Control Plane, SSR Refresh)"]
  B --> C["Targeted Remediations Applied<br/>(backend + frontend)"]
  C --> D["96 Offline Tests Passed<br/>(92% Phase-2 Coverage >= 85% Target)"]
  C --> E["11 Vitest + Build/Lint/Audit OK"]
  D --> F{"PG 16 + Redis + Playwright CI?"}
  E --> F
  F -->|"Pending PO Push Approval"| G["CONDITIONAL PASS"]
```

---

## 2. Audit Findings & Remediations

### 2.1 Authentication, MFA, CSRF, Cookies & Password Reset

| ID | Severity | Component | Defect Identified | Remediation Implemented & Verified |
|---|---|---|---|---|
| **P2-AUTH-01** | **Critical** | `apps/accounts/auth_crypto.py`<br>`apps/organizations/auth.py` | 5-minute `mfa_challenge` JWTs shared the same signing secret as access JWTs and previously decoded as valid `access_jwt` tokens inside `_decode_access_jwt` on non-MFA routes. | Added explicit `"purpose": "access"` claim in `issue_access_jwt()` and enforced `purpose in (None, "access")` inside `_decode_access_jwt()`. |
| **P2-AUTH-02** | **High** | `apps/accounts/password_reset.py`<br>`apps/permissions/auth_views.py` | Weak password submissions rejected by validation in `PasswordResetConfirmView.post` burned the single-use email reset token before save (`cache.delete(key)` occurred prematurely); redundant non-user-bound `validate_password` pre-check also lived in the view. | Removed redundant view pre-check; moved `cache.delete(key)` inside `with transaction.atomic():` using `select_for_update()` and a `password_changed_at` check so weak passwords raise `ValidationDomainError` (`400`) without burning a valid token while blocking concurrent replay. |
| **P2-AUTH-03** | **High** | `apps/permissions/auth_services.py` | During MFA verification/context resolution on an inactive tenant, tenant binding previously downgraded silently to `tenant_id=None` instead of failing closed. | Enforced fail-closed `TenantAccessDeniedError` when tenant status is inactive during MFA flow. |
| **P2-AUTH-04** | **Medium** | `apps/permissions/auth_services.py`<br>`apps/permissions/auth_views.py` | (a) TOTP verification allowed intra-window 90s replay; (b) recovery backup code consumption had a TOCTOU race; (c) stale `labops_access` cookies blocked `challenge_token` requests on MFA views; (d) expired-access `LogoutView` requests skipped DB session revocation; (e) `401` refresh failures left stale auth cookies set; (f) `AuthCSRFView.get` duplicated cookie logic. | Blocked TOTP step replay via cache-step consumption and locked backup code consumption with `select_for_update()` (`auth_services.py`); cleared `authentication_classes = []` on MFA views (`MFAEnrollView` / `MFAVerifyView`); matched refresh hash in `LogoutView` even on expired access JWTs; cleared auth cookies on `401` refresh; simplified `AuthCSRFView.get` to reuse `set_csrf_cookie(resp, request._request)`; preserved throttling on `/invitations/verify/`. |

### 2.2 RBAC, `ScopeResolver`, Privilege Escalation & Org Admin Boundaries

| ID | Severity | Component | Defect Identified | Remediation Implemented & Verified |
|---|---|---|---|---|
| **P2-RBAC-01** | **Critical** | `apps/permissions/role_services.py`<br>`apps/permissions/org_views.py` | Scoped and non-owner administrators could escalate privileges across five vectors: (1) assign roles containing permissions the caller did not hold; (2) assign or edit `institution_owner`; (3) assign `scope_level` broader than caller's scope or campuses/departments outside caller's allowed locations; (4) modify self or existing owner/broader-scoped memberships; (5) drop all roles (`role_ids=[]`) from an `ACTIVE` membership or mutate `is_portal_role`. | Added `_SCOPE_RANK`, `_assert_scope_within_caller()`, `_assert_permissions_within_caller()`, and `_parse_uuid_list()` in `role_services.py`. Locked `is_portal_role` (`409`); blocked non-owners from editing `institution_owner`, modifying self or owner memberships/overrides, assigning unheld permissions or `institution_owner`, setting broader `scope_level` / foreign campus or department IDs, or leaving an `ACTIVE` membership with `role_ids=[]`; blocked scoped admins from modifying targets whose existing `membership.scope_level` exceeds caller scope. Passed caller roles/permissions/scope consistently from `org_views.py`. |
| **P2-RBAC-02** | **High** | `apps/permissions/org_views.py` | Multiple Org Admin endpoints omitted `ScopeResolver` object/queryset checks, allowing horizontal IDOR across campuses/departments or cross-scope mutations (`CAMPUS`/`DEPARTMENT` admin modifying `TENANT` profile or foreign campuses/invitations/memberships). Also omitted self-MFA reset protection. | Added `_scope()` and `_rbac()` helpers in `org_views.py`; enforced `ScopeResolver` checks across `OrganizationProfileView.patch`, `InstitutionRelationshipListCreateView.post`, `CampusListCreateView`, `CampusDetailView`, `DepartmentListCreateView`, `DepartmentDetailView`, `InvitationListCreateView` (`get` + `post`), `InvitationRevokeView`, `MembershipDetailView`, `MembershipOverridesView`, and `MembershipResetMFAView` (`owner_attrs=()`, blocking self MFA reset). |
| **P2-RBAC-03** | **High** | `apps/permissions/role_services.py`<br>`apps/permissions/org_views.py`<br>`apps/organizations/org_services.py` | Domain inputs triggered unhandled HTTP `500`s instead of deterministic `400` client errors: raw `django.core.exceptions.ValidationError` inside `role_services.py`, unvalidated `?campus_id=` query parameter in `DepartmentListCreateView`, invalid `timezone_name`, and unvalidated GSTIN length (`>15`). | Replaced all `django.core.exceptions.ValidationError` raises in `role_services.py` with `ValidationDomainError` (`400`); added `_coerce_optional_uuid()` before queryset construction in `DepartmentListCreateView`; validated `timezone_name` via `zoneinfo.ZoneInfo` and enforced `len(gstin) <= 15` in `org_services.update_tenant_profile()`. |
| **P2-RBAC-04** | **Medium** | `apps/permissions/org_views.py`<br>`apps/platform_admin/views.py` | Invitation responses returned raw `accept_path` in all environments, risking token/path leakage in staging/production JSON logs if proxies or telemetry capture responses. | Added `_expose_dev_accept_path()` in `org_views.py` and matching suppression in `platform_admin/views.py` when `LABOPS_STRICT_ENV_VALIDATION` is set or `LABOPS_ENVIRONMENT in {"staging", "production"}`. |

### 2.3 Platform Control Plane Isolation & Validation

| ID | Severity | Component | Defect Identified | Remediation Implemented & Verified |
|---|---|---|---|---|
| **P2-PLAT-01** | **Medium** | `apps/platform_admin/views.py`<br>`apps/platform_admin/services.py` | (a) `PlatformTenantDetailView.get` reported `metrics.member_count` from `len(members[:25])` (silently capping displayed tenant member counts at `25`); (b) malformed `?target_tenant_id=` crashed instead of returning `400`; (c) `create_relationship()` lacked `related_tenant_id` existence validation inside `platform_admin_db_context()`. | Fixed `metrics.member_count` to query `Membership.objects.filter(tenant_id=tenant.id).count()`; coerced `?target_tenant_id=` via `coerce_uuid()` -> `400`; validated `related_tenant_id` existence inside `platform_admin_db_context()`. |

### 2.4 Frontend Session Continuity, Permission Gates & Error Resilience

| ID | Severity | Component | Defect Identified | Remediation Implemented & Verified |
|---|---|---|---|---|
| **P2-FE-01** | **High** | `frontend/app/(platform)/layout.tsx`<br>`frontend/app/(platform-admin)/platform/layout.tsx`<br>`frontend/components/auth/SessionRefreshGate.tsx`<br>`frontend/lib/api/client.ts` | SSR layouts redirected active users to `/login` as soon as the 15-minute `labops_access` JWT expired, even when a valid 7-day `HttpOnly` `labops_refresh` cookie (`labops_session`) was present. | Added SSR `labops_session` / `labops_refresh` fallback check alongside `SessionRefreshGate` + `refreshSessionWithCsrf()` (`POST /auth/csrf/` -> `POST /auth/refresh/` -> `router.refresh()`) so expired 15m access tokens recover seamlessly; invalid/revoked refreshes still redirect to `/login`. |
| **P2-FE-02** | **Medium** | `frontend/app/(platform)/organization/{audit-logs,campuses,departments,members,profile,roles}/page.tsx`<br>`frontend/app/(platform-admin)/platform/tenants/page.tsx` | Workspace and platform administration pages either omitted `<ErrorState>` handling on failed queries (rendering misleading empty states) or fired privileged API queries before checking client RBAC permissions (`audit-logs`, `roles`, `members`). | Added `<ErrorState>` failure states on `tenants`, `campuses`, `departments`, `profile`, `roles`, and `members`; wrapped privileged views with `<PermissionGate fallback={...}>` and gated query `enabled` flags by caller permission (`audit-logs`, `roles`, `members`). |

---

## 3. Database, PostgreSQL 16 Compatibility & Migration Analysis

1. **No Premature Phase-3 Schema Drift:** Confirmed `manage.py makemigrations --check --dry-run` reports `No changes detected`. The schema remains strictly at the Phase-1 15-table relational core; transient reset/enrollment tokens reside safely in Redis/cache outside tenant RLS.
2. **Column-Level Control-Plane Privilege Migration ([`accounts/0003_phase2_admin_user_mfa_grants.py`](../../backend/apps/accounts/migrations/0003_phase2_admin_user_mfa_grants.py)):**
   - **Forward:** `GRANT UPDATE (mfa_enabled, mfa_secret_encrypted, mfa_recovery_hashes, status, updated_at) ON users TO labops_platform_admin;`
   - **Reverse:** `REVOKE UPDATE ON users FROM labops_platform_admin;`
   - **Assessment:** Standard PostgreSQL column-level privilege SQL compatible with both PostgreSQL 16 and 18. Preserves `labops_app` `NOBYPASSRLS` / `NOSUPERUSER` posture while allowing the isolated `platform_admin` connection alias to execute audited MFA resets and user status transitions.
3. **Canonical RBAC Catalog Migration ([`permissions/0005_seed_canonical_permissions.py`](../../backend/apps/permissions/migrations/0005_seed_canonical_permissions.py)):**
   - Reversible data migration seeding the canonical global permissions (`57` total including `GOV-015` isolated under `PROPOSED_PERMISSIONS_GOV_015` and disabled via `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`) and initial role template seeding (`15` active roles including `campus_admin` + `1` inactive `student_portal_user`).
4. **Live PG 16 / Neon Safety Gate:**
   - All live PG integration tests in `tests/test_phase2_postgres.py` and `tests/test_postgres_rls.py` carry `@pytest.mark.postgres_rls` (`3/105` collected via `pytest -m postgres_rls --collect-only`) and guard against mutating managed cloud hosts (`db_safety.py`).
   - Added `?campus_id=bad-uuid` `400` and `campus_admin` IDOR/self-escalation assertions to `tests/test_phase2_postgres.py` for full PG 16 HTTP+RLS verification once pushed to GitHub Actions CI.

---

## 4. Verification Results & Coverage Growth

### 4.1 Backend Static, Security & Architectural Gates (Post-Final-Edit)

| Check | Command | Result | Notes |
|---|---|---|---|
| Formatting | `ruff format --check .` | **PASS** | `126 files already formatted` |
| Lint | `ruff check .` | **PASS** | `All checks passed!` |
| Strict Typing | `mypy apps config` | **PASS** | `Success: no issues found in 109 source files` |
| Architecture DAG | `lint-imports` | **PASS** | `Contracts: 5 kept, 0 broken` (`96` files, `139` deps) |
| Static SAST | `bandit -q -r apps config -ll` | **PASS** | `0` High/Medium findings (`BANDIT_LL_PASS`) |
| Dependency Audit | `pip-audit` | **PASS** | `No known vulnerabilities found` |
| Django Checks | `manage.py check` | **PASS** | `System check identified no issues (3 silenced)` |
| Migration Drift | `manage.py makemigrations --check --dry-run` | **PASS** | `No changes detected` *(offline local PG timeout warning expected; no local PG)* |
| OpenAPI Validation | `manage.py spectacular --validate --fail-on-warn --file NUL` | **PASS** | Exit code `0`, `0` warnings |
| PG16 Collection | `pytest -m postgres_rls --collect-only` | **PASS** | `3/105 tests collected (102 deselected)` |
| Offline Pytest Suite | `pytest -m "not postgres_rls and not cloud_live" --cov=...` | **PASS** | **`96 passed, 9 deselected`** (`3` `postgres_rls` + `6` `cloud_live`) |

### 4.2 Phase-2 Offline Statement Coverage (`92%` Overall Across Phase-2 Apps)

Before audit remediation, offline coverage stood at `87 passed` (`66%` across all `apps`). Adding [`test_phase2_org_api_and_security_unit.py`](../../backend/tests/test_phase2_org_api_and_security_unit.py) and expanding [`test_phase2_auth_unit.py`](../../backend/tests/test_phase2_auth_unit.py) / [`test_phase2_rbac_and_platform_unit.py`](../../backend/tests/test_phase2_rbac_and_platform_unit.py) brought **every Phase-2 module cleanly above the `85%` bar**:

| Module | Stmts | Miss | Coverage |
|---|---|---|---|
| `apps/accounts/auth_crypto.py` | 178 | 10 | **94%** |
| `apps/accounts/models.py` | 102 | 5 | **95%** |
| `apps/accounts/password_reset.py` | 59 | 4 | **93%** |
| `apps/accounts/rate_limit.py` | 50 | 0 | **100%** |
| `apps/organizations/auth.py` | 105 | 10 | **90%** |
| `apps/organizations/models.py` | 156 | 3 | **98%** |
| `apps/organizations/org_services.py` | 248 | 38 | **85%** |
| `apps/organizations/services.py` | 27 | 2 | **93%** |
| `apps/permissions/auth_services.py` | 303 | 40 | **87%** |
| `apps/permissions/auth_views.py` | 275 | 11 | **96%** |
| `apps/permissions/catalog.py` | 35 | 0 | **100%** |
| `apps/permissions/evaluator.py` | 162 | 13 | **92%** |
| `apps/permissions/management/commands/seed_rbac_catalog.py` | 12 | 0 | **100%** |
| `apps/permissions/models.py` | 133 | 5 | **96%** |
| `apps/permissions/org_views.py` | 503 | 44 | **91%** |
| `apps/permissions/role_services.py` | 261 | 34 | **87%** |
| `apps/permissions/serializers.py` | 158 | 1 | **99%** |
| `apps/permissions/services.py` | 40 | 5 | **88%** |
| `apps/platform_admin/serializers.py` | 41 | 0 | **100%** |
| `apps/platform_admin/services.py` | 137 | 15 | **89%** |
| `apps/platform_admin/views.py` | 119 | 4 | **97%** |
| **Total (`accounts`, `organizations`, `permissions`, `platform_admin`)** | **3,136** | **244** | **92%** |

### 4.3 Frontend Static, Test & Build Gates (Post-Final-Edit)

| Check | Command | Result | Notes |
|---|---|---|---|
| Prettier Check | `npm run format:check` & `npx prettier --check e2e/smoke.spec.ts next.config.ts` | **PASS** | All matched files formatted cleanly |
| ESLint | `npm run lint` | **PASS** | `0` errors, `0` warnings |
| TypeScript | `npm run typecheck` (`next typegen && tsc --noEmit`) | **PASS** | Exit code `0` |
| Unit / Component Tests | `npm test` (`vitest run`) | **PASS** | **`3` files, `11 passed`** (incl. `SessionRefreshGate` & `ErrorState` specs) |
| Supply Chain Audit | `npm audit --audit-level=high` | **PASS** | `0` high/critical vulnerabilities |
| Production Build | `npm run build` (`Next.js 16.4.6` Turbopack) | **PASS** | Built cleanly (`8` static + `10` dynamic entries, all `16` App Router pages) |

---

## 5. Pending Gates & Final Recommendation

- **CI Execution Required (`PENDING GITHUB CI EXECUTION`):** Local execution covers offline mocked unit/API/UI suites only because the workstation has no local Docker/PostgreSQL/Redis instances and Neon development data is strictly protected. Full **PostgreSQL 16 + Redis 7** verification (`test_phase2_postgres.py`, migration rollback-to-zero of `accounts/0003` and `permissions/0005`, H-05 role separation) and live **Playwright E2E + Axe** (`frontend/e2e/smoke.spec.ts`) + **Gitleaks** must execute cleanly in GitHub Actions once the Product Owner authorizes staging, commit, and push.
- **Open Governance & Production Blockers Preserved:** Security specialist sign-offs `GOV-015`–`GOV-019` (default JWT TTLs, auth rate limits, and 5 proposed `.view` / `platform.support.manage` permissions behind `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`) and commercial/legal checklist items (`GOV-006`–`008`, `GOV-012`, `GOV-020`–`025`, and checklist blockers in [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md)) remain intentionally open.

**Recommendation:** **`HOLD`** *(See Section 6 below — do not stage, commit, or push until all Section 6 Critical/High security and CI-blocking defects are remediated and re-verified.)*

---

## 6. Final Pre-Push Review Addendum (`2026-11-29` — Verdict: `HOLD`)

An adversarial end-to-end pre-push review across all **72** changed working-tree files (`14` modified tracked + `58` untracked new files), migrations, `.github/workflows/ci.yml`, `test_phase2_postgres.py`, SSR/client auth flows, and Neon PostgreSQL 18.7 read-only state superseded the earlier `CONDITIONAL PASS` with **`HOLD`**.

Wait-free local offline checks (`96 passed, 9 deselected` at `92%` Phase-2 statement coverage; `11/11` Vitest tests; clean `next build`, `ruff`, `mypy`, `lint-imports`, `bandit -ll`, `pip-audit`, `npm audit`) masked multiple real-PG16, Playwright E2E, HTTP 500, and privilege-escalation defects due to mocked services and `APIClient` CSRF bypasses.

### 6.1 Critical & CI-Blocking Findings

| ID | Severity | Location | Verified Defect & Impact |
|---|---|---|---|
| **P2-PUSH-C01** | **Critical (CI + Prod HTTP 500)** | `apps/core/middleware.py:108-146`<br>`apps/core/tenancy.py:35-43`<br>`apps/permissions/auth_services.py:357-361, 818`<br>`apps/platform_admin/views.py:164`<br>`tests/test_phase2_postgres.py:476-482` | `TenantContextMiddleware` binds `with tenant_context(validated_tenant):` for the whole HTTP request whenever `labops_access` resolves a tenant (`A`). `tenant_context(B)` forbids nested switching across tenants (`A != B`), raising `TenantContextMissingError` (HTTP `500`). Crashes `/api/v1/auth/switch-tenant/`, cross-tenant `/api/v1/auth/invitations/accept/` (**directly failing `test_phase2_postgres.py:476-482` in PG16 CI**), cross-tenant `/login/` / `/refresh/`, and `/api/v1/platform/tenants/*` whenever a platform admin also holds an active tenant membership (`authenticate_with_password` binds `eligible[0]["tenant_id"]`). |
| **P2-PUSH-C02** | **Critical (CI Stage 8 Crash)** | `tests/test_phase2_postgres.py:43-61` (`:53`)<br>`apps/audit/migrations/0002_audit_constraints_rls_and_triggers.py:48-62` | `_fixture_teardown()` executes `Membership.objects.filter(tenant_id=tid).delete()` after test steps that insert `AuditLog` rows with non-NULL `actor_membership_id`. `fk_audit_logs_actor_membership` fires `ON DELETE SET NULL (actor_membership_id)`, tripping `trg_audit_logs_immutable` (`BEFORE UPDATE OR DELETE ON audit_logs`) and crashing PG16 CI teardown (`ProgrammingError`). Additionally leaves `User` / `UserSession` / `AuditLog` / `PlatformAuditLog` / `TERMINATED` `Tenant` rows behind and can hit Redis `invite_verify` `429` throttling (`20 / 300s`) across repeated `--reuse-db` runs. |
| **P2-PUSH-C03** | **Critical (CI `e2e-smoke` Crash)** | `frontend/e2e/smoke.spec.ts:95-98`<br>`frontend/app/(auth)/forgot-password/page.tsx:52` | `smoke.spec.ts` asserts `getByRole("heading", { name: /Reset your password/i })` on `/forgot-password`, whereas `ForgotPasswordPage` renders `<CardTitle>Reset Password</CardTitle>`. Guaranteed Playwright CI failure on `e2e-smoke`. |
| **P2-PUSH-C04** | **Critical (Privilege Escalation: `CAMPUS` -> `TENANT`)** | `apps/permissions/catalog.py:189-307`<br>`apps/permissions/org_views.py:546-590`<br>`apps/permissions/role_services.py:280-379, 382-422`<br>`apps/permissions/auth_services.py:849-852` | `campus_admin` (`default_scope=CAMPUS`) holds `ALL_TENANT_CANONICAL_CODES` (identical to `institution_admin`, yet without mandatory MFA) and can escalate to full `TENANT` control via two paths: (a) `InvitationListCreateView.post` checks location and permission subset, but never checks `intended_role.default_scope <= caller_scope`, letting a `campus_admin` invite an accomplice as `institution_admin` / `university_admin`; (b) `update_custom_or_system_role` only checks `_assert_scope_within_caller` when `default_scope` is supplied in the payload (never validating existing `role.default_scope`), allowing `CAMPUS`/`DEPARTMENT` admins to mutate `TENANT`-wide roles, strip/deactivate `institution_admin`, and `delete_custom_role` lacks caller-scope checks altogether. |
| **P2-PUSH-C05** | **Critical (Cross-Tenant MFA Reset Takeover)** | `apps/permissions/org_views.py:1062-1154` | `MembershipResetMFAView.post` resets global `User` fields (`mfa_enabled=False`, `mfa_secret_encrypted=None`, `mfa_recovery_hashes=[]`), revoking `UserSession`s **only for `active_tenant_id=tenant_id`** while leaving other-tenant sessions active (weakening protection for multi-tenant users/owners in Tenant B). It also never checks `target.scope_level <= caller_scope` or protects `institution_admin` / `university_admin` from lower-scoped admins. |

### 6.2 High-Severity Findings

| ID | Severity | Location | Verified Defect & Impact |
|---|---|---|---|
| **P2-PUSH-H01** | **High (Guaranteed HTTP 500)** | `apps/permissions/role_services.py:675`<br>`apps/permissions/models.py` (`MembershipRole`) | `replace_membership_overrides()` queries `MembershipRole.objects.filter(..., role__slug="institution_owner")`, but `MembershipRole` defines `role_id = UUIDField()` rather than a `role` ForeignKey. Every `PUT /api/v1/organization/memberships/<id>/overrides/` call by any non-owner raises `FieldError` -> HTTP `500` (missed offline because unit tests mocked `MembershipRole.objects.filter`). |
| **P2-PUSH-H02** | **High (Rollback Failure on Populated PG16)** | `apps/permissions/migrations/0005_seed_canonical_permissions.py:9, 34-38`<br>`apps/permissions/migrations/0001_initial.py:198-250`<br>`apps/permissions/migrations/0002_rbac_constraints_and_rls.py:32, 76` | `_unseed_canonical_permissions()` runs `Permission.objects.using(db_alias).filter(...).delete()` as `labops_migrator` (`NOBYPASSRLS`). Because `RolePermission`/`MembershipPermission` use Python `on_delete=CASCADE` and enforce `FORCE RLS` (`allow_migrator_select=False`), Django's `Collector` sees `0` child rows and fails on FK `IntegrityError` if any tenant RBAC mappings exist. Also imports live `CANONICAL_PERMISSIONS` instead of snapshotting. |
| **P2-PUSH-H03** | **High (Scope Escape on Multi-Campus/Dept Memberships)** | `apps/permissions/org_views.py:945-954, 969-978, 1033-1042`<br>`apps/permissions/role_services.py:528-547` | `MembershipDetailView` & `MembershipOverridesView` check only `primary_campus_id` / `primary_department_id` while ignoring `scoped_campus_ids` / `scoped_department_ids`. `update_membership_access` also skips the `scoped_department_ids` subset check when `caller_scope.scope_level == CAMPUS`, letting a Campus C1 admin grant departments belonging to Campus C2. |
| **P2-PUSH-H04** | **High (Trivial Rate-Limit Spoofing & Fail-Open Cache Paths)** | `apps/accounts/rate_limit.py:16-46, 52-108`<br>`apps/accounts/auth_crypto.py:153-174` | (a) `extract_client_ip()` blindly trusts leftmost `HTTP_X_FORWARDED_FOR`, and every auth limit (`login`, `mfa_verify`, `pw_reset`, `invite_verify`) keys off IP with no IP-independent per-user/email limit; (b) `enforce_rate_limit` (`add` + `incr`) catches `ValueError` on key expiry between calls and **fails open** on `except Exception:`; (c) `verify_and_consume_totp_code` fails open (`return True`) on any cache error and uses a `90s` TTL (`TOTP_STEP_SECONDS * (valid_window + 2)`). |
| **P2-PUSH-H05** | **High (Pre-MFA Session Survival & Admin Session Revoke)** | `apps/permissions/auth_services.py:483-564, 669-699`<br>`apps/permissions/evaluator.py:252-270`<br>`apps/permissions/auth_views.py:647-711` | Enabling MFA on Device B leaves Device A's non-MFA session (`mfa_verified_at=None`) alive; `check_mfa_gate_for_context` checks `rbac.requires_mfa` rather than `ctx.user.mfa_enabled` (`non-mandatory` MFA users bypass MFA on pre-existing sessions indefinitely through `rotate_refresh_session`); pre-MFA sessions (`mfa=False`) can also invoke `/sessions/<id>/` & `/logout-all/` to revoke MFA-verified sessions. |
| **P2-PUSH-H06** | **High (MFA Verify / Enrollment Concurrency & Commit-Order Bugs)** | `apps/permissions/auth_services.py:455-565` | `verify_totp_enrollment_or_challenge` checks `user.mfa_enabled` and loads `UserSession` (`revoked_at`) outside `transaction.atomic()` without `select_for_update()`, committing MFA secret / backup-code consumption *before* `_load_membership_if_active()` and `UserSession.objects.create()`. Concurrent verify calls or late `TenantAccessDeniedError` (`403`) can overwrite recovery codes or burn backup codes without issuing a session. |
| **P2-PUSH-H07** | **High (Permissive JWT `purpose` Check)** | `apps/organizations/auth.py:47-58` | `_decode_access_jwt` accepts JWTs missing the `"purpose"` claim (`if purpose is not None and purpose != "access":`), rather than strictly requiring `"purpose": "access"` (and `"iat"`/`"jti"`). |
| **P2-PUSH-H08** | **High (`FRONTEND_ORIGIN` Missing in Settings)** | `backend/config/settings/base.py`<br>`apps/core/env_validation.py:207-254`<br>`apps/permissions/auth_views.py:579-582`<br>`apps/platform_admin/views.py:103-112` | `FRONTEND_ORIGIN` is read via `getattr(settings, "FRONTEND_ORIGIN", "http://localhost:3000")` for password-reset and tenant-owner invite emails, yet `FRONTEND_ORIGIN` is never loaded in `settings/base.py` or validated in `env_validation.py` — staging/prod emails will emit `http://localhost:3000/...` links. |
| **P2-PUSH-H09** | **High (StrictMode Session Refresh Hang)** | `frontend/components/auth/SessionRefreshGate.tsx:17-43` | `startedRef.current = true` persists across React StrictMode's simulated unmount (`active = false`), causing mount 2 to exit early while mount 1's async resolution aborts (`if (!active) return;`), leaving `/dashboard` & `/platform/*` permanently frozen on `"Restoring secure institutional session..."` in StrictMode/dev and on persistent SSR `401`. |
| **P2-PUSH-H10** | **High (Stale `X-CSRFToken` on Client 401 Retry)** | `frontend/lib/api/client.ts:123-151` | `apiFetch()` constructs `headers` (capturing initial `csrftoken`) once before `execute()`. When a `POST`/`PUT`/`PATCH`/`DELETE` receives `401` and `refreshSessionSingleFlight()` fetches `/auth/csrf/` + `/auth/refresh/`, the retried `execute()` reuses the stale `headers` object without re-reading the refreshed `csrftoken`, failing with `403 CSRF_VALIDATION_FAILED`. |

### 6.3 Medium & Low Findings Summary (Verified Directly / Audited)
- **Medium:**
  1. **Invite & re-invite concurrency/state bugs (`auth_services.py:811-886`):** `User.objects.create_user` executes outside `transaction.atomic()`, `SUSPENDED` tenants aren't excluded from invitation verify/accept, and re-inviting an existing member retains prior `scoped_campus_ids`, `scoped_department_ids`, and `MembershipPermission` overrides while reactivating `SUSPENDED` memberships.
  2. **CSRF fixation & masked/unmasked cookie overwrite (`auth_crypto.py:311-329`, `auth_views.py`):** Missing `rotate_token(request)` on login/MFA verification/invite accept; missing CSRF check on `LoginView`; `LogoutView` revocation by `target_session.id` instead of `token_family_id` racing concurrent refresh; `role_services.py` not revoking sessions on transition to `INVITED`.
  3. **Password reset oracle & commit order (`auth_views.py`, `password_reset.py`):** Synchronous `send_mail(..., fail_silently=True)` leaks account existence via SMTP latency; `PasswordResetConfirmView` lacks rate limit/audit log; `cache.delete(key)` executes inside `transaction.atomic()` prior to commit.
  4. **Missing strict env validation (`env_validation.py`):** `MFA_ENCRYPTION_KEY`, `JWT_SIGNING_ALGORITHM`, `CSRF_TRUSTED_ORIGINS`, and `FRONTEND_ORIGIN` are unvalidated even when `LABOPS_STRICT_ENV_VALIDATION=True`; `/api/v1/schema/` uses `AllowAny`.
  5. **Org / Platform RBAC & cache races (`role_services.py`, `org_views.py`, `org_services.py`, `platform_admin/services.py` & `views.py`):** Non-atomic Python `permission_version + 1` in `update_membership_access` / `replace_membership_overrides` (`vs F()` in role updates) + unlocked `_count_other_active_owners`; `TenantAuditLogListView` missing `ScopeResolver`; `PlatformTenantDetailView.get` unaudited cross-tenant member PII read & `admin_reset_user_mfa` unvalidated `target_tenant_id` (`500` FK error); `ci.yml` Stage 7a omits explicit `has_any_column_privilege('labops_platform_admin', 'users', 'UPDATE')` verification for `accounts/0003`; OpenAPI `openapi-v1.yaml` / `v1.ts` response schemas & query params lag behind views.
  6. **Frontend styling tokens, dialogs & MFA routing:** Undefined CSS tokens (`--surface`, `--border-strong`, `--shadow-sm`, `--primary-subtle`, `--shadow-lg` absent from `frontend/app/globals.css`), `platform/layout.tsx:46` unconditionally redirecting `!mfa_verified` to `/mfa?enroll=1` instead of `/mfa` when already enrolled, uncaught `void mutateAsync` calls across CRUD pages, and `/settings` `logout()` / self-session-revocation UX bugs.
- **Low / Doc Sync:** Blank-string whitespace trimming gaps on names, `ScopeResolver.allows_object` multiple `owner_attrs` early break, mock mismatch (`dict` vs `tuple` for `start_totp_enrollment`) and CSRF-disabled `APIClient` tests in `test_phase2_auth_unit.py`, stale pre-remediation counts (`87` / `9/9`) in `IMPLEMENTATION_ROADMAP.md` and `PRODUCTION_READINESS_CHECKLIST.md`.

### 6.4 Repository Hygiene, Neon PG18.7 & PostgreSQL 16 CI Readiness
- **Exact Working Tree (`git status --porcelain=v1 -uall`):** **`72` files** (`14` modified tracked + `58` new untracked files), **`0` staged changes** (`git diff --cached --name-only` empty), **zero commits/pushes performed** (HEAD remains Phase-1 closure commit `d1a8a11` on `main`).
- **Secrets & Unintended Artifacts Check:** **CLEAN** — `backend/.env` remains gitignored (`0` `.env*`, credentials, keys, SQLite DBs, `.next`, `node_modules`, or debug statements in changed files).
- **Master PRD Integrity:** `docs/labops-master-prd-architecture.md` verified byte-for-byte unchanged (`52,623` bytes, SHA-256 `E1E42ACE48537281A15A95CDB0BC2067B063673E3FC3628EFE852A2C87F0E1C1`).
- **Neon PG 18.7 Non-Mutation Check (Read-Only):** Connected read-only (`SET TRANSACTION READ ONLY`) and verified `PostgreSQL 18.7`, **`27` applied migrations** (Phase-1 baseline only — neither `accounts/0003` nor `permissions/0005` applied), `PLATFORM_ADMIN_USERS_UPDATE_COLS = []`, and `ROW_COUNTS (tenants, users, permissions, roles) = (0, 0, 0, 0)`.
- **PostgreSQL 16 CI Readiness:** **`READY FOR PO-AUTHORIZED PUSH (CONDITIONAL PASS)`** — All `P2-PUSH-C01`–`C05`, `P2-PUSH-H01`–`H10`, and security-sensitive Medium/Low defects are remediated and covered by offline concurrency/unit tests (`105 passed, 12 deselected`, `92%` Phase-2 coverage), `14/14` Vitest specs, built `.next/server/app/forgot-password.html` verification, and `6` `@postgres_rls` integration tests (`test_postgres_rls.py`, `test_phase2_postgres.py`, `test_phase2_postgres_regressions.py`). Full details and post-edit verification output are recorded in [PHASE_2_SECURITY_REMEDIATION_REPORT.md](./PHASE_2_SECURITY_REMEDIATION_REPORT.md).

### 6.5 Post-Remediation Delta & Sync (`2026-11-29`)
- **Final Working Tree (`git status --porcelain=v1 -uall`):** **`82` files** (`21` modified tracked + `61` untracked new files), **`0` staged changes**, zero commits/pushes atop `d1a8a11` (`main`).
- **Documentation Integrity:** `60` markdown files checked across `docs/` with `0` broken internal links; Master PRD unchanged (`52,623` bytes, SHA-256 `E1E42ACE48537281A15A95CDB0BC2067B063673E3FC3628EFE852A2C87F0E1C1`).
- **Final Verdict:** **`CONDITIONAL PASS`** — Authorized engineering remediation complete; final acceptance awaits GitHub Actions CI run (`PG 16`, `Redis`, `Playwright`, `Gitleaks`) + open specialist reviews `GOV-006`–`GOV-025`.
