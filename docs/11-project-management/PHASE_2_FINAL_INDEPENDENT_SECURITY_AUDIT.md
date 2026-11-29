# LabOps — Phase-2 Final Independent Post-Remediation Security Audit

**Date:** 2026-11-29  
**Target Baseline:** Commit `d1a8a11` on `main` + uncommitted Phase-2 working tree (`82` workspace files prior to this report: `21` modified tracked + `61` untracked)  
**Audit Scope:** Completely independent, read-only adversarial verification of all 6 domains (`AUDIT 1`–`AUDIT 6`) and all `5` Critical + `10` High + Medium/Low claims in [PHASE_2_SECURITY_REMEDIATION_REPORT.md](./PHASE_2_SECURITY_REMEDIATION_REPORT.md)  
**Original Audit Verdict (`2026-11-29`):** **`HOLD`** *(Historical pre-remediation verdict — see Addendum below for post-remediation status.)*  
**Post-Remediation Cross-Reference:** **`CONDITIONAL PASS`** — Targeted remediation completed in [PHASE_2_TARGETED_REMEDIATION_REPORT.md](./PHASE_2_TARGETED_REMEDIATION_REPORT.md) (fixes applied and locally verified across `AUDIT-CRITICAL-01`–`02`, `AUDIT-MED-01`–`04`, `AUDIT-LOW-01`–`02`, and `AUDIT-LOW-04` primary items; explicit deferrals recorded for `AUDIT-LOW-03` and slow-SSR timer; live PG16 / Redis / Playwright / Gitleaks await GitHub Actions CI after PO push authorization).

---

## 1. Executive Verdict (`HOLD`)

Per the Product Owner audit mandate (**if any Critical or High issue remains, return `HOLD`**), Phase-2 is **NOT** ready for staging, commit, push, or Phase-3 advancement.

While most of the production application fixes claimed in [PHASE_2_SECURITY_REMEDIATION_REPORT.md](./PHASE_2_SECURITY_REMEDIATION_REPORT.md) hold up under direct source-code inspection (`TenantContextMiddleware` prefix bypass paired with explicit view/service context checks, `campus_admin` invitation/role escalation blocking, atomic TOTP / password-reset locks, cookie/CSRF single-flight rotation, and `permissions/0005` snapshot unseeding), the remediation cycle relied heavily on **`487` mock/patch unit patterns** (`backend/tests/test_*unit*.py`) and never executed any test or rollback script against real **PostgreSQL 16** or **Redis 7**.

As a direct result, **two blocking Critical failures** currently exist in the exact CI verification scripts designed to prove PostgreSQL 16 compliance:

1. **`AUDIT-CRITICAL-01` (`backend/tests/test_phase2_postgres_regressions.py` Guaranteed PG16 CI Crash):**  
   Two of the three new `@pytest.mark.postgres_rls` tests (`test_c01_cross_tenant_switch_invite_accept_and_platform_bypass` and `test_c04_c05_h01_h03_rbac_scope_mfa_reset_and_sql_privileges`) **cannot pass against real PostgreSQL 16** because they reference nonexistent `InstitutionType.UNIVERSITY` (`L155`, `L306`) and `InstitutionType.COLLEGE` (`L169`, `L320`) enums (`AttributeError`), submit invalid `"relationship_type": "AFFILIATED_INSTITUTION"` (`HTTP 400`, `L398`), and assert `PlatformAuditLog.objects.filter(action="platform.user_mfa_reset")` (`L710`) while `admin_reset_user_mfa` writes `"platform.user.mfa_reset"` (`platform_admin/services.py:402`).
2. **`AUDIT-CRITICAL-02` (`.github/workflows/ci.yml` Stage 7a Populated-DB Rollback Guaranteed PG16 CI Crash):**  
   The populated-database migration rollback verification added to [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) (`L105-L141`) **cannot execute cleanly against PostgreSQL 16**:
   - `L118`: Uses nonexistent `InstitutionType.UNIVERSITY` (`AttributeError`).
   - `L123-L127`: Inserts `Role` and `RolePermission` rows while `LABOPS_MIGRATION_JOB="true"` (`labops_migrator`). Both `roles` and `role_permissions` enforce `FORCE ROW LEVEL SECURITY` (`apps/core/sql_migrations.py:47-93`, `allow_migrator_select=False`) with policies granted strictly `TO labops_app`; under PostgreSQL `FORCE ROW LEVEL SECURITY`, table owners (`labops_migrator`) are **not exempt** and fail with `InsufficientPrivilege`.
   - `L134`: Executes `DELETE FROM tenants WHERE slug = 'ci-rollback-check'` as `labops_migrator` **before** rolling back `organizations` to `0001` (`L135`), while `tenants` still has `FORCE ROW LEVEL SECURITY` enabled with only a `FOR SELECT TO labops_migrator` policy (`organizations/migrations/0002:13-28`), lacking any `FOR DELETE` policy.

In addition, adversarial code inspection identified **Medium** and **Low** residual security/correctness issues (detailed in Section 4), including a **Medium** inconsistency in `replace_membership_overrides()` (`apps/permissions/role_services.py:810-862`) allowing peer `institution_admin`/`university_admin` denial or `DENY`-removal elevation, a **Medium** gap in `InvitationRevokeView.delete` (`apps/permissions/org_views.py:710-721`), missing mandatory-MFA SSR layout gating in `frontend/app/(platform)/layout.tsx`, and Phase-0-only Playwright coverage (`frontend/e2e/smoke.spec.ts`).

---

## 2. Independent Finding-by-Finding Verification Matrix

Status legend:
- **VERIFIED (CODE):** Production remediation confirmed in source files; live PG16/Redis/Playwright execution still pending CI.
- **FAILED AT VERIFICATION GATE:** Production logic implemented, **but** its CI/PG16 verification script or `@postgres_rls` test fails on inspection.
- **PARTIAL (RESIDUAL RISK):** Primary vector closed, but a related edge case remains open.

| Claimed ID | Claimed Outcome | Independent Audit Status | Evidence & Independent Assessment |
|---|---|---|---|
| **P2-PUSH-C01** | Fixed (`TenantContextMiddleware` prefix bypass + safe auth/platform handling) | **PARTIAL / FAILED AT PG16 TEST GATE** | **Production code holds:** [`middleware.py`](../../backend/apps/core/middleware.py) (`L22-L26`) bypasses ambient binding on `/api/v1/auth/`, `/api/v1/platform/`, `/health/`, asserting `active_tenant_id() is None` prior to dispatch. Every auth/platform query hitting RLS tables opens explicit `tenant_context(...)` or `SECURITY DEFINER` (`auth_get_user_memberships`, `auth_lookup_invitation`). **PG16 regression test fails:** `test_c01_...` (`test_phase2_postgres_regressions.py:155,169`) crashes with `AttributeError: UNIVERSITY` / `COLLEGE` before running. |
| **P2-PUSH-C02** | Fixed (PG16 immutable-trigger teardown & `cache.clear()`) | **BLOCKED — NOT EXECUTED ON PG16** | **Design sound, unverified live:** `_fixture_teardown()` in `test_phase2_postgres.py` & `test_phase2_postgres_regressions.py` deletes child RBAC/role/session rows, marks tenants `TERMINATED`, clears cache, and isolates by UUIDv7 tail (`run_tag`), avoiding `TRUNCATE` and `audit_logs` deletes. Cannot be marked verified until actually executed sequentially (`--reuse-db`) against PostgreSQL 16 + Redis 7. |
| **P2-PUSH-C03** | Fixed (`/forgot-password` heading matches Playwright) | **VERIFIED (BUILD & TEST)** | Confirmed directly in [`frontend/app/(auth)/forgot-password/page.tsx`](<../../frontend/app/(auth)/forgot-password/page.tsx>) (`L52`), [`frontend/e2e/smoke.spec.ts`](../../frontend/e2e/smoke.spec.ts) (`L96`), and built `.next/server/app/forgot-password.html` (`<h3 ...>Reset Password</h3>`). Live browser execution in CI `e2e-smoke` still pending. |
| **P2-PUSH-C04** | Fixed (`campus_admin` -> `TENANT` escalation eliminated) | **PARTIAL / FAILED AT PG16 TEST GATE** | **Primary vectors blocked:** `CampusListCreateView.post` (`org_views.py:302`), `OrganizationProfileView.patch` (`L236`), `TenantAuditLogListView.get` (`L1326`), `InstitutionRelationshipListCreateView.post` (`L1290`), `InvitationListCreateView.post` (`L645-L666`), and `update_custom_or_system_role` / `delete_custom_role` (`role_services.py:325-442`) enforce scope & `_PROTECTED_ADMIN_ROLE_SLUGS`. **Residual Medium gaps:** `replace_membership_overrides` (`role_services.py:810-862`) & `InvitationRevokeView` (`org_views.py:710-721`) omit `_PROTECTED_ADMIN_ROLE_SLUGS` checks; `test_c04_c05_...` fails at `L306`/`L320`/`L398`/`L710`. |
| **P2-PUSH-C05** | Fixed (Multi-tenant MFA reset secured & platform-admin boundary hardened) | **FAILED AT PG16 TEST GATE** | **Production code holds:** [`org_views.py`](../../backend/apps/permissions/org_views.py) (`L1140-L1229`) blocks self-reset, `is_platform_admin`, `_PROTECTED_ADMIN_ROLE_SLUGS`, out-of-scope targets, and multi-tenant users (`403`), and revokes all active sessions (`locked_user` under `select_for_update`); [`platform_admin/services.py`](../../backend/apps/platform_admin/services.py) (`L365-L418`) blocks peer platform-admin reset and validates `target_tenant_id`. *(Minor Medium note: `campus_admin` omitted from `protected_admin_targets`.)* **PG16 regression test fails:** `L710` queries nonexistent action `"platform.user_mfa_reset"` vs `"platform.user.mfa_reset"`. |
| **P2-PUSH-H01** | Fixed (`role__slug` ORM crash in `replace_membership_overrides`) | **PARTIAL (CODE FIXED, TEST FAILS, RESIDUAL OVERRIDE GAP)** | Fixed via `_membership_role_slugs(tenant_id, membership.id)` (`role_services.py:765-779`). PG16 verification test (`test_c04_c05_...`) fails earlier on `L306`; `replace_membership_overrides` also exhibits the Medium protected-admin `DENY` & `DENY`-removal gaps noted in Section 4. |
| **P2-PUSH-H02** | Fixed (`permissions/0005` snapshot & `FORCE RLS` populated-DB rollback) | **FAILED AT CI STAGE 7a SCRIPT** | [`0005_seed_canonical_permissions.py`](../../backend/apps/permissions/migrations/0005_seed_canonical_permissions.py) snapshots 52 permissions cleanly and creates/drops temporary `_tmp_migrator_unseed_*` policies inside `try/finally`. **However, `.github/workflows/ci.yml:105-134` fails prior to testing `permissions/0005`** (`InstitutionType.UNIVERSITY`, `FORCE RLS` blocking `labops_migrator` on `roles`/`role_permissions`, and unpermitted `DELETE FROM tenants`). Also `test_migrations_and_sql.py` was not updated for `accounts/0003` & `permissions/0005`. |
| **P2-PUSH-H03** | Fixed (Scoped arrays & `CAMPUS`->dept ownership checks) | **PARTIAL / FAILED AT PG16 TEST GATE** | **Production code holds:** `_assert_member_within_caller_scope()` (`org_views.py:121-168`), DB existence + campus ownership checks (`role_services.py:539-608`), and array delete guards (`org_services.py:359-368, 548-557`) all verified in code. **PG16 test fails** before reaching `L639`. |
| **P2-PUSH-H04** | Fixed (XFF spoofing, rate-limit races/fail-closed, TOTP replay) | **VERIFIED (CODE) / UNVERIFIED ON LIVE REDIS** | [`rate_limit.py`](../../backend/apps/accounts/rate_limit.py) validates `TRUSTED_PROXY_IPS` right-to-left, retries expired `incr()`, fails closed (`503`) in strict/staging/prod, enforces IP-independent account/user buckets; [`auth_crypto.py`](../../backend/apps/accounts/auth_crypto.py) rejects `step < 0`, sets `TOTP_STEP_SECONDS * (2 * valid_window + 2)` TTL, and returns `False` on cache error. Live Redis 7 execution unverified locally. |
| **P2-PUSH-H05** | Fixed (Session revocation on MFA enroll, `mfa_enabled` gate, `/sessions/` block) | **VERIFIED (CODE)** | `verify_totp_enrollment_or_challenge()` (`auth_services.py:581-589`) revokes all other sessions (`MFA_ENROLLED`), `check_mfa_gate_for_context` (`evaluator.py:266-278`) enforces `user.mfa_enabled` / `requires_mfa`, and `_assert_mfa_satisfied_for_sensitive_auth_action` (`auth_views.py:89-109`) blocks pre-MFA `/sessions/`, `/sessions/<id>/`, `/logout-all/`, `/switch-tenant/`. |
| **P2-PUSH-H06** | Fixed (Atomic `select_for_update` locks & `on_commit` cache delete) | **VERIFIED (CODE)** | End-to-end `transaction.atomic()` wraps `User.select_for_update()` + `UserSession.select_for_update()` + `_load_membership_if_active()` prior to saving secrets/recovery hashes, deferring `cache.delete(pending_key)` to `transaction.on_commit()` (`auth_services.py:468-590`). |
| **P2-PUSH-H07** | Fixed (Mandatory `"purpose": "access"` JWT claim) | **VERIFIED (CODE & UNIT)** | `_decode_access_jwt()` (`organizations/auth.py:35-48`) enforces `[alg]`, `options={"require": ["sub", "sid", "exp", "purpose"]}`, and `payload.get("purpose") == "access"`. |
| **P2-PUSH-H08** | Fixed (`FRONTEND_ORIGIN`, strict TLS/Fernet/alg/SameSite validation) | **VERIFIED (CODE & UNIT)** | Added `FRONTEND_ORIGIN`, `TRUSTED_PROXY_IPS`, `COOKIE_SAMESITE` to [`config/settings/base.py`](../../backend/config/settings/base.py) (`L147-L163`) and strict checks to [`env_validation.py`](../../backend/apps/core/env_validation.py) (`L224-L280`), plus `PlatformAdminMFARequired` on OpenAPI in `staging.py`/`production.py`. |
| **P2-PUSH-H09** | Fixed (StrictMode `SessionRefreshGate` hang & fallback timer) | **VERIFIED (CODE & VITEST)** | [`SessionRefreshGate.tsx`](../../frontend/components/auth/SessionRefreshGate.tsx) delegates deduplication to module-level `inflightRefreshPromise` cleanly under StrictMode (`<React.StrictMode>` tested in `phase2-auth-rbac.test.tsx`). |
| **P2-PUSH-H10** | Fixed (Fresh `X-CSRFToken` read on `401` retry in `apiFetch`) | **VERIFIED (CODE & VITEST)** | [`client.ts`](../../frontend/lib/api/client.ts) (`L127-L141`) rebuilds headers and re-reads `getCsrfTokenFromDocument()` on every attempt (fetching `/auth/csrf/` if missing). |

---

## 3. Direct Source-Code Audit Evidence (Audits 1–6)

### 3.1 AUDIT 1 — Tenant Isolation & Middleware Bypass
- **Middleware Prefix Bypass & Explicit Context Binding:**  
  [`TenantContextMiddleware`](../../backend/apps/core/middleware.py) skips ambient `tenant_context(verified.tenant_id)` for `/api/v1/auth/`, `/api/v1/platform/`, and `/health/` (`L22-L26`) and asserts `active_tenant_id() is None` prior to invoking the view (`L130-L158`).
- **Route-by-Route Verification of Bypassed Endpoints:**
  - `/api/v1/auth/login/` (`authenticate_with_password`, `auth_services.py:312-391`): Uses `lookup_user_memberships` (`auth_get_user_memberships` `SECURITY DEFINER`), selects non-`SUSPENDED`/non-`TERMINATED` membership via `with tenant_context(selected_tid):` (`L157`), and binds audit logs inside `with tenant_context(selected_tid):` (`L377`). Platform admins without tenant memberships cleanly authenticate with `active_tenant_id=None`.
  - `/api/v1/auth/switch-tenant/` (`SwitchTenantView`, `auth_views.py:462-505` -> `switch_session_tenant`, `organizations/services.py:22-78`): Enforces `_assert_mfa_satisfied_for_sensitive_auth_action`, validates active membership + non-`SUSPENDED`/`TERMINATED` tenant inside `with tenant_context(target_tid), transaction.atomic():`, updates `session.active_tenant_id`, re-issues access JWT (`labops_access`) for `target_tid`, and logs `auth.tenant_switched`.
  - `/api/v1/auth/invitations/verify/` & `/accept/` (`InvitationVerifyView`, `InvitationAcceptView`, `auth_services.py:731-978`): Resolves invitation hash via `auth_lookup_invitation` (`SECURITY DEFINER`, rejects short/non-hex64 or `TERMINATED` tenants per `organizations/0004:43-47`), checks non-suspended/terminated tenant inside `with tenant_context(...)`, and executes membership + role assignment inside `with tenant_context(tenant_id), transaction.atomic():` regardless of prior cookie tenant.
  - `/api/v1/auth/refresh/` (`rotate_refresh_session`, `auth_services.py:633-728`) & `/api/v1/auth/me/`, `/logout/`, `/logout-all/`: Wrap all tenant/membership/audit queries inside `with tenant_context(tid):`.
  - `/api/v1/platform/*` (`platform_admin/views.py:43-298`, `platform_admin/services.py:61-419`): Uses `platform_admin_db_context()` for `Tenant` (`requires_platform_admin_db = True`) and `PlatformAuditLog`, uses `with tenant_context(tenant.id):` whenever inspecting tenant-scoped `Campus`/`Membership` counts (`PlatformTenantDetailView.get:177-184`) or onboarding tenant resources, and avoids reading `TenantScopedModel` tables outside `tenant_context`.
  - `/api/v1/organization/*` (`TenantBoundAPIView` + `TenantWorkspaceMemberRequired` in `evaluator.py:282-298`): Platform admins **without** a tenant membership have `ctx.membership is None` and `ctx.tenant_id is None`, failing closed (`403`) at `TenantWorkspaceMemberRequired.has_permission` before any view handler executes.
  - `/health/live/`, `/health/ready/` (`core/health.py:31-116`): Touch only `SELECT 1` / `assert_non_bypassrls_runtime_role` and Redis `PING`.
- **Fail-Closed Active-Tenant Suspension Side Effect (`LOW` UX note):**  
  In [`VerifiedSessionTenantMiddleware`](../../backend/apps/organizations/auth.py) (`L121-L131`), if a multi-tenant user's `active_tenant_id` (`Tenant A`) is suspended or membership revoked while `Tenant B` remains active, middleware returns `AnonymousUser` across `/api/v1/auth/me/`, `/memberships/`, and `/switch-tenant/`, requiring fresh login (`POST /api/v1/auth/login/` excludes `SUSPENDED` tenants cleanly at `auth_services.py:338-340`).

### 3.2 AUDIT 2 — RBAC & Privilege Escalation
- **Permission Evaluation & `platform.*` Separation:**  
  [`evaluate_membership_rbac`](../../backend/apps/permissions/evaluator.py) (`L50-L132`) computes `(Union(Active Roles) U GRANT) - DENY` excluding `is_platform_only=True`, version-keyed via Redis `perm:m:{membership_id}:v{permission_version}`. Atomic `F("permission_version") + 1` bumps occur across `update_custom_or_system_role`, `update_membership_access`, `replace_membership_overrides`, and re-invitations (`auth_services.py:934`). Database triggers `trg_role_permissions_no_platform` and `trg_membership_permissions_no_platform` (`permissions/0004`) reinforce model checks.
- **Confirmed Protections (`campus_admin`, `department_head`, `institution_admin`):**
  - `campus_admin` cannot create campuses (`org_views.py:302`), change default campus (`org_services.py:248-256`), patch institution profile (`org_views.py:236`), create relationships (`L1290`), view tenant audit logs (`L1326`), invite `TENANT` roles or unheld permissions (`L645-L666`), mutate/deactivate `_PROTECTED_ADMIN_ROLE_SLUGS` or system roles (`role_services.py:325-339`), mutate broader-scope custom roles (`L340-L344`), delete broader-scope custom roles (`L438`), or manage external-campus members (`_assert_member_within_caller_scope`, `org_views.py:121-168`).
  - `_count_other_active_owners` uses `select_for_update()` inside `transaction.atomic()` (`role_services.py:470-493, 650-691`) preventing concurrent removal of the sole active `institution_owner`.
- **Newly Found RBAC Residual Gaps (`MEDIUM` / `LOW`):**
  1. **`replace_membership_overrides` Missing `_PROTECTED_ADMIN_ROLE_SLUGS` Guard & `DENY`-Removal Escalation (`MEDIUM`):** See Section 4 (`AUDIT-MED-01`).
  2. **`InvitationRevokeView.delete` Only Protects `institution_owner` (`MEDIUM`):** See Section 4 (`AUDIT-MED-02`).
  3. **`MembershipResetMFAView.post` Omits `campus_admin` from Protected Targets (`MEDIUM`) & `delete_custom_role` Skips `existing_role_perms` (`LOW`):** See Section 4 (`AUDIT-MED-03`).
  4. **`Department` `head_membership_id` Cross-Campus Validation (`LOW`):** [`org_services.py`](../../backend/apps/organizations/org_services.py) (`L408-L416`, `L495-L502`) verifies `tenant_id` but not whether `head_membership_id` belongs to `campus_id` or `ACTIVE` status.

### 3.3 AUDIT 3 — Authentication, MFA & Password Reset
- **JWT, Cookies & CSRF:**
  - `access` JWT (`auth_crypto.py:242-265`) and `mfa_challenge` JWT (`L268-L286`) strictly separate `"purpose": "access"` vs `"purpose": "mfa_challenge"` (`organizations/auth.py:44-45`, `auth_crypto.py:298-299`).
  - Once `MFAVerifyView` succeeds, prior `locked_session` is marked `revoked_at=now, revoked_reason="MFA_UPGRADED"` (`auth_services.py:577-579`), rendering replay of the 5-minute `mfa_challenge` token invalid (`401`).
  - `refresh_token` (`HttpOnly`, `path=/api/v1/auth/`, `SameSite=Lax`, `Secure=COOKIE_SECURE`) rotates atomically under `select_for_update()`; reuse of `"ROTATED"` or `"MFA_UPGRADED"` tokens revokes the entire `token_family_id` (`auth_services.py:646-674`).
  - `_enforce_csrf` executes on `LoginView`, `RefreshTokenView`, `LogoutView`, authenticated `MFAEnrollView` / `MFAVerifyView` / `InvitationAcceptView`, and all endpoints using `LabOpsCookieJWTAuthentication` (honoring Django test client `_dont_enforce_csrf_checks` only when test harness opts out; verified with `enforce_csrf_checks=True` in unit regression tests). `rotate_token()` rotates CSRF on login, MFA verification, and invitation acceptance.
- **MFA Enrollment, Replay & Password Reset:**
  - `verify_totp_enrollment_or_challenge()` (`auth_services.py:453-630`) holds `transaction.atomic()` + `User.select_for_update()` + `UserSession.select_for_update()` across TOTP/recovery code checks, `_load_membership_if_active()` verification, single-use recovery code slicing (`consume_backup_code`), other-session revocation (`MFA_ENROLLED`), and `transaction.on_commit(lambda: cache.delete(pending_key))`.
  - [`consume_password_reset_token()`](../../backend/apps/accounts/password_reset.py) (`L46-L105`) acquires `User.select_for_update()` inside `transaction.atomic()`, verifies `user.password_changed_at.isoformat() == recorded_ts`, rejects weak passwords before consuming the token, updates `password` + `password_changed_at`, revokes all active `UserSession`s (`PASSWORD_RESET`), and deletes cache key via `transaction.on_commit()`.
- **Rate Limiting & Fail-Closed Outages:**
  - [`rate_limit.py`](../../backend/apps/accounts/rate_limit.py) restricts `X-Forwarded-For` right-to-left parsing strictly to `TRUSTED_PROXY_IPS`, retries expired `cache.incr()` inside `for _ in range(3)` without bypassing caps, and raises `503 SERVICE_UNAVAILABLE` when `LABOPS_STRICT_ENV_VALIDATION` or `LABOPS_ENVIRONMENT in {"staging", "production"}`. `verify_and_consume_totp_code` returns `False` on Redis exception regardless of environment.

### 3.4 AUDIT 4 — Database Migrations, PostgreSQL 16 & CI Rollback
- **Migration Graph & Triggers:**
  - All `14` migrations across `accounts` (`0001`–`0003`), `audit` (`0001`–`0002`), `organizations` (`0001`–`0004`), and `permissions` (`0001`–`0005`) build an acyclic graph with reversible definitions and `0` pending model drift (`makemigrations --check --dry-run` clean).
  - [`accounts/migrations/0003_phase2_admin_user_mfa_grants.py`](../../backend/apps/accounts/migrations/0003_phase2_admin_user_mfa_grants.py) restricts `labops_platform_admin` `UPDATE` exclusively to `(mfa_enabled, mfa_secret_encrypted, mfa_recovery_hashes, status, updated_at)` and revokes cleanly (`REVOKE UPDATE ON users FROM labops_platform_admin`).
  - [`permissions/migrations/0005_seed_canonical_permissions.py`](../../backend/apps/permissions/migrations/0005_seed_canonical_permissions.py) self-contains all `52` canonical Phase-2 permissions (`4` platform-only + `48` tenant) and wraps PostgreSQL reverse unseeding in temporary `PERMISSIVE ... TO labops_migrator` policies on `role_permissions` & `membership_permissions` inside `try/finally`.
- **Blocking CI Defect in Stage 7a (`AUDIT-CRITICAL-02`):** See Section 4 (`AUDIT-CRITICAL-02`).

### 3.5 AUDIT 5 — Test Quality & Real PG16 Readiness
- **Blocking Defect in `backend/tests/test_phase2_postgres_regressions.py` (`AUDIT-CRITICAL-01`):** See Section 4 (`AUDIT-CRITICAL-01`).
- **Mock Overuse vs Behavioral Coverage (`LOW`):**
  - Across `backend/tests/test_*unit*.py`, **`487` occurrences of `patch(` / `MagicMock`** mock out Django ORM managers, `tenant_context`, `transaction.atomic`, and DB connections.
  - Because unit tests heavily mocked DB models instead of instantiating real enum fields or running real PostgreSQL queries, **`4` fatal bugs in `test_phase2_postgres_regressions.py`** and **`3` fatal errors in `.github/workflows/ci.yml`** slipped through undetected while offline CI reported `105 passed` (`92%` coverage).
  - Note [`test_migrations_and_sql.py`](../../backend/tests/test_migrations_and_sql.py) still checks `PHASE1_MIGRATION_MODULES` (`12` modules) and omits `accounts/0003` and `permissions/0005`.

### 3.6 AUDIT 6 — Frontend Security, SSR, CSRF, Playwright & Accessibility
- **Cookie Forwarding, SSR Refresh Recovery & CSRF Rotation:**
  - [`server-fetch.ts`](../../frontend/lib/api/server-fetch.ts) forwards incoming Next.js request cookies server-to-server cleanly with `cache: "no-store"` without returning HttpOnly token strings in props.
  - Because `labops_refresh` carries `Path=/api/v1/auth/`, [`(platform)/layout.tsx`](<../../frontend/app/(platform)/layout.tsx>) and [`(platform-admin)/platform/layout.tsx`](<../../frontend/app/(platform-admin)/platform/layout.tsx>) inspect `labops_session` hint cookie (`Path=/`) on `401` and render `<SessionRefreshGate redirectOnFail="/login" />`, deduplicated via module-level `inflightRefreshPromise` in [`client.ts`](../../frontend/lib/api/client.ts) cleanly across React `StrictMode`.
  - [`client.ts`](../../frontend/lib/api/client.ts) (`L127-L162`) re-reads `csrftoken` cookie on every attempt so `401` refresh retries send rotated `X-CSRFToken`. [`context.tsx`](../../frontend/lib/auth/context.tsx) (`L133`, `L151`) clears TanStack Query cache on `switchTenant` and `logout`.
- **Frontend Security UX, Accessibility & Playwright Gaps (`MEDIUM` / `LOW`):**
  1. **Missing UI Mandatory-MFA Redirect on `(platform)/layout.tsx` (`MEDIUM`):** Unlike `(platform-admin)/platform/layout.tsx:45-47`, [`(platform)/layout.tsx`](<../../frontend/app/(platform)/layout.tsx>) (`L37-L49`) does not redirect `(auth.requires_mfa || auth.user.mfa_enabled) && !auth.mfa_verified` to `/mfa`, letting pre-MFA enrollment sessions land on workspace routes (`/organization/members`, `/settings`) where React Query fires requests receiving `403 MFA_ENROLLMENT_REQUIRED` (backend still denies data safely).
  2. **Playwright E2E Covers Phase-0 Only (`MEDIUM`):** [`frontend/e2e/smoke.spec.ts`](../../frontend/e2e/smoke.spec.ts) (`10` specs across `desktop-chromium` + `mobile-chromium`) checks `/`, 404, health/schema, unauthenticated redirects (`/dashboard`, `/organization/members`, `/platform/tenants` -> `/login`), `/forgot-password` heading, and `/auth/csrf/` — zero authenticated Phase-2 flows (login, TOTP enroll/verify, recovery codes, tenant switch, invite accept, org/platform admin UI) have Playwright coverage.
  3. **Accessibility & Primitive Gaps (`LOW`):** [`Dialog`](../../frontend/components/ui/dialog.tsx) (`L48-L84`) and [`Sheet`](../../frontend/components/ui/sheet.tsx) (`L44-L68`) lack focus trap, initial focus placement, and focus restoration, and `Dialog` hardcodes `id="dialog-title"` (`members/page.tsx` & `tenants/page.tsx` mount multiple dialogs). Auth pages render `<CardTitle>` (`<h3>`) with no `<h1>` in `(auth)/layout.tsx`. `SessionRefreshGate.tsx:32-36` uses a fixed `2500ms` timeout if slow SSR revalidation occurs.

---

## 4. Prioritized Issue Register (Blocking & Residual Findings)

| Finding ID | Severity | Location | Exact Defect & Security / CI Impact |
|---|---|---|---|
| **AUDIT-CRITICAL-01** | **CRITICAL** | `backend/tests/test_phase2_postgres_regressions.py:155,169,306,320,398,710` | Real PG16 regression tests crash at runtime (`InstitutionType.UNIVERSITY` & `InstitutionType.COLLEGE` `AttributeError`, invalid `"AFFILIATED_INSTITUTION"` returning `400` instead of `201`, and querying `"platform.user_mfa_reset"` instead of `"platform.user.mfa_reset"`). Blocks GitHub Actions CI `Stage 8` and leaves `P2-PUSH-C01/C04/C05/H01/H03` unverified on PG16. |
| **AUDIT-CRITICAL-02** | **CRITICAL** | `.github/workflows/ci.yml:118,123-127,134` | CI `Stage 7a` populated-DB rollback check crashes on `InstitutionType.UNIVERSITY` (`L118`), attempts `Role`/`RolePermission` inserts as `labops_migrator` under `LABOPS_MIGRATION_JOB=true` without `labops_migrator` RLS policies on `FORCE RLS` tables (`L123-L127`), and runs `DELETE FROM tenants` as `labops_migrator` before `organizations 0001` without a `DELETE` policy (`L134`). Blocks CI `Stage 7a` and leaves `P2-PUSH-H02` rollback gate broken. |
| **AUDIT-MED-01** | **MEDIUM** | `backend/apps/permissions/role_services.py:810-862` | `replace_membership_overrides` (`PUT /api/v1/organization/memberships/<id>/overrides/`) checks only `"institution_owner"` instead of `_PROTECTED_ADMIN_ROLE_SLUGS` (`institution_admin`, `university_admin`), allowing horizontal peer admins to apply `DENY` overrides disabling other protected admins; additionally skips checking `caller_permissions` when deleting pre-existing `DENY` overrides (`overrides=[]`). |
| **AUDIT-MED-02** | **MEDIUM** | `backend/apps/permissions/org_views.py:710-721` | `InvitationRevokeView.delete` only blocks `"institution_owner"` invitations, allowing a `CAMPUS`-scoped `campus_admin` to revoke a `TENANT`-scoped `institution_admin`/`university_admin` invitation whose `primary_campus_id` happens to match that campus. |
| **AUDIT-MED-03** | **MEDIUM** | `backend/apps/permissions/org_views.py:1179-1191` | `MembershipResetMFAView.post` omits `campus_admin` from `protected_admin_targets`, permitting a peer `campus_admin` in the same campus to reset another `campus_admin`'s MFA and revoke active sessions. |
| **AUDIT-MED-04** | **MEDIUM** | `frontend/app/(platform)/layout.tsx` & `frontend/e2e/smoke.spec.ts` | `(platform)/layout.tsx` lacks SSR redirect to `/mfa` when `(requires_mfa || mfa_enabled) && !mfa_verified`; Playwright E2E covers only Phase-0 unauthenticated routes with zero authenticated/MFA/RBAC UI specs. |
| **AUDIT-LOW-01** | **LOW** | `backend/apps/organizations/org_services.py:408-416,495-502` | `create_department` / `update_department` validate `head_membership_id` against `tenant_id`, not `campus_id` or `ACTIVE` status. |
| **AUDIT-LOW-02** | **LOW** | `backend/apps/permissions/role_services.py:420-452` | `delete_custom_role` checks scope & unused state, not `existing_role_perms <= caller_permissions`. |
| **AUDIT-LOW-03** | **LOW** | `backend/apps/organizations/auth.py:121-131` | Multi-tenant user whose `active_tenant_id` becomes `SUSPENDED` receives `401` on `/auth/me/` & `/auth/switch-tenant/`, requiring fresh login to select remaining active tenants. |
| **AUDIT-LOW-04** | **LOW** | `frontend/components/ui/{dialog,sheet}.tsx`, `(auth)/layout.tsx`, `SessionRefreshGate.tsx` | Missing focus trap / restoration + duplicate `#dialog-title`, missing `<h1>` on auth card pages, fixed `2500ms` slow-SSR fallback timer, `test_migrations_and_sql.py` missing `accounts/0003` & `permissions/0005`. |

---

## 5. Fresh Local Read-Only Verification Results (`2026-11-29`)

Every check below was freshly executed in read-only mode during this independent audit using `backend\.venv\Scripts\python.exe` and `frontend` toolchains:

### 5.1 Executed & Passed Locally (Offline / Mocked Scope)
- `ruff format --check .`: **`128 files already formatted`** (`exit 0`)
- `ruff check .`: **`All checks passed!`** (`exit 0`)
- `mypy apps config`: **`Success: no issues found in 109 source files`** (`exit 0`)
- `lint-imports`: **`Contracts: 5 kept, 0 broken`** (`96` files, `142` dependencies, `exit 0`)
- `bandit -q -r apps config -ll`: **PASS** (`exit 0`)
- `pip_audit --local --progress-spinner off`: **`No known vulnerabilities found`** (`exit 0`)
- `python manage.py check`: **`System check identified no issues (3 silenced)`** (`exit 0`)
- `python manage.py makemigrations --check --dry-run`: **`No changes detected`** (`exit 0`)
- `python manage.py spectacular --validate --fail-on-warn --file NUL`: **PASS** (`exit 0`)
- `pytest -m postgres_rls --collect-only`: **`6/117 tests collected (111 deselected)`**
- `pytest -m "not postgres_rls and not cloud_live" --cov=apps/accounts --cov=apps/permissions --cov=apps/organizations --cov=apps/platform_admin --cov-report=term-missing`: **`105 passed, 12 deselected, 11 warnings in 17.42s`** (`6` `postgres_rls` + `6` `cloud_live` deselected; `92%` coverage across `3,392` statements, `272` missed; note heavy mocking: `487` `patch(`/`MagicMock` occurrences across unit test files)
- `npm run format:check` & `npx prettier --check "e2e/**/*.ts" next.config.ts`: **PASS** (`exit 0`)
- `npm run lint`: **PASS** (`0` errors)
- `npm run typecheck` (`next typegen && tsc --noEmit`): **PASS** (`exit 0`)
- `npx vitest run`: **`Test Files 3 passed (3)` | `Tests 14 passed (14)`** (`7.07s`)
- `npm audit --audit-level=high`: **`found 0 vulnerabilities`** (`exit 0`)
- `npm run build`: **PASS** (`Next.js 16.4.6` Turbopack, `16` app routes + `_not-found`); verified `.next/server/app/forgot-password.html` renders `<h3 ...>Reset Password</h3>` cleanly
- `npx playwright test --list`: **`Total: 10 tests in 1 file`** (list only, browser suite **not executed**)
- `.github/workflows/ci.yml` YAML validation (`yaml.safe_load`): **`ci.yml YAML OK`**

### 5.2 NOT Executed Locally — Blocked / Pending CI Verification
Because this workstation has no Docker Desktop, PostgreSQL `16`, or Redis `7` service, and per strict read-only audit rules:
- **Real PostgreSQL 16 `@pytest.mark.postgres_rls` tests (`6` tests):** **NOT EXECUTED LOCALLY — BLOCKED BY `AUDIT-CRITICAL-01` IN CI.**
- **PostgreSQL 16 migration apply & populated-DB rollback-to-zero (`Stage 7a`):** **NOT EXECUTED LOCALLY — BLOCKED BY `AUDIT-CRITICAL-02` IN CI.**
- **Live Redis 7 rate-limiter / TOTP replay / password-reset execution:** **NOT EXECUTED LOCALLY.**
- **Live Playwright E2E + Axe accessibility execution (`10` specs):** **NOT EXECUTED LOCALLY** *(note also lacks Phase-2 authenticated E2E specs).*
- **Gitleaks full repository history scan:** **NOT EXECUTED LOCALLY.**

### 5.3 Master PRD, Neon PG 18.7 & Git Hygiene Checks
- **Master PRD (`docs/labops-master-prd-architecture.md`):** **UNCHANGED** (`52,623` bytes, SHA-256 `E1E42ACE48537281A15A95CDB0BC2067B063673E3FC3628EFE852A2C87F0E1C1`).
- **Neon PostgreSQL `18.7` Read-Only Query:** `migrations=27`, `has_any_column_privilege('labops_platform_admin', 'users', 'UPDATE')=False`, `permissions=0`, `tenants=0` — cleanly untouched.
- **Repository Baseline:** `main` at `d1a8a11`, `0` staged files, zero implementation edits performed during this audit.

---

## 6. Mandatory Exit Criteria to Clear `HOLD`

Before requesting re-review or authorizing staging, commit, push, or GitHub Actions CI:

1. **Fix `AUDIT-CRITICAL-01` (`backend/tests/test_phase2_postgres_regressions.py`):**
   - Replace invalid `InstitutionType.UNIVERSITY` / `InstitutionType.COLLEGE` with valid `InstitutionType` members (`PRIVATE_UNIVERSITY` / `ENGINEERING_COLLEGE` / `SCIENCE_COLLEGE`).
   - Replace `"AFFILIATED_INSTITUTION"` with a valid `InstitutionRelationshipType` (`"AFFILIATED_COLLEGE"` or `"RESEARCH_CONSORTIUM"`).
   - Change `action="platform.user_mfa_reset"` (`L710`) to `action="platform.user.mfa_reset"`.
2. **Fix `AUDIT-CRITICAL-02` (`.github/workflows/ci.yml` Stage 7a):**
   - Replace `InstitutionType.UNIVERSITY` with a valid `InstitutionType` (e.g., `InstitutionType.PRIVATE_UNIVERSITY`).
   - Do not insert `Role`/`RolePermission` or `DELETE FROM tenants` as `labops_migrator` against `FORCE ROW LEVEL SECURITY` tables lacking migrator DML policies; insert synthetic test RBAC rows via `labops_app` (runtime alias inside `tenant_context`) and delete `ci-rollback-check` tenant as `labops_platform_admin` (which holds `platform_admin_tenants_access FOR ALL`) or after `migrate organizations 0001`.
3. **Remediate `AUDIT-MED-01` – `AUDIT-MED-04`:**
   - Guard `_PROTECTED_ADMIN_ROLE_SLUGS` and `DENY`-removal caller permission parity inside `replace_membership_overrides()`.
   - Guard `_PROTECTED_ADMIN_ROLE_SLUGS` and `target_scope <= caller_scope` in `InvitationRevokeView.delete`, and include `campus_admin` in `MembershipResetMFAView.post` `protected_admin_targets` (for peer `campus_admin` protection).
   - Add mandatory-MFA redirect to `frontend/app/(platform)/layout.tsx` and expand Playwright E2E coverage to include Phase-2 authenticated login, MFA, and workspace-switch/RBAC flows.
4. **Re-Verify All Checks & Obtain Product Owner Authorization to Execute GitHub Actions CI (`Stage 7a`, `Stage 8`, `e2e-smoke`, `secret-scan`).**

---

## 7. Post-Audit Targeted Remediation Resolution Addendum (`2026-11-29`)

The exit criteria in Section 6 above (`AUDIT-CRITICAL-01`, `AUDIT-CRITICAL-02`, `AUDIT-MED-01`–`AUDIT-MED-04`, plus `AUDIT-LOW-01`, `AUDIT-LOW-02`, and accessibility/migration test items in `AUDIT-LOW-04`) were addressed and locally re-verified in [PHASE_2_TARGETED_REMEDIATION_REPORT.md](./PHASE_2_TARGETED_REMEDIATION_REPORT.md):

- **Current Disposition:** **`CONDITIONAL PASS`** (offline backend suite `110 passed, 12 deselected` at `92%` coverage; frontend `21/21` Vitest, `14` Playwright specs listed, `next build`, and YAML validation pass locally).
- **Pending Live Runtime Execution:** Real PostgreSQL `16` Stage 7a rollback + `6` `@pytest.mark.postgres_rls` tests, Redis `7`, live Playwright + Axe execution (`14` specs), and Gitleaks remain **not locally executable** (no Docker/PG16/Redis on workstation) and await explicit Product Owner authorization to stage, commit, and push to GitHub Actions CI.
