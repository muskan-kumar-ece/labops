# LabOps — Phase-2 Targeted Security Remediation & Re-Verification Report

**Date:** 2026-11-29  
**Baseline:** Commit `d1a8a11` on `main` + targeted remediation over [PHASE_2_FINAL_INDEPENDENT_SECURITY_AUDIT.md](./PHASE_2_FINAL_INDEPENDENT_SECURITY_AUDIT.md) (`HOLD` baseline)  
**Authorizing Mandate:** Product Owner Phase-2 Targeted Security Remediation Authorization (`2026-11-29` — strictly targeted remediation, local test verification & governance sync; zero staging, commits, pushes, deployments, or Phase-3 work performed)  
**Verdict:** **`CONDITIONAL PASS`** *(Every offline-verifiable **Critical** blocker in CI/PG16 tests, **Medium** RBAC/Frontend SSR MFA gap, and scoped **Low** defect is fixed and locally verified across `110` backend unit/security/migration tests [`92%` coverage], `21` frontend Vitest specs, static/security gates, and Next.js production build. **Live PostgreSQL `16`, Redis `7`, Playwright + Axe E2E [`14` specs], and Gitleaks were NOT executed locally** due to the absence of local Docker/PG16/Redis services and await GitHub Actions CI execution after explicit Product Owner push authorization.)*

---

## 1. Executive Summary

The independent post-remediation security audit ([PHASE_2_FINAL_INDEPENDENT_SECURITY_AUDIT.md](./PHASE_2_FINAL_INDEPENDENT_SECURITY_AUDIT.md)) returned **`HOLD`** after identifying two Critical execution blockers guaranteed to fail real PostgreSQL `16` CI (`AUDIT-CRITICAL-01`, `AUDIT-CRITICAL-02`), four Medium RBAC and SSR/E2E gaps (`AUDIT-MED-01`–`AUDIT-MED-04`), and four Low hardening/accessibility/coverage findings (`AUDIT-LOW-01`–`AUDIT-LOW-04`).

This targeted remediation cycle resolves both Critical CI/PG16 defects, closes all four Medium findings and `AUDIT-LOW-01`/`AUDIT-LOW-02`, closes the primary accessibility and migration-test components of `AUDIT-LOW-04`, and formally records explicit architectural deferrals (`AUDIT-LOW-03` and the `2500ms` slow-SSR fallback timer inside `AUDIT-LOW-04`) with rationale.

---

## 2. Finding-by-Finding Remediation Matrix

| Finding ID | Severity | Audit Scope | Final Disposition | Implemented Fix & Verification Evidence |
|---|---|---|---|---|
| **AUDIT-CRITICAL-01** | **CRITICAL** | [`test_phase2_postgres_regressions.py`](../../backend/tests/test_phase2_postgres_regressions.py) | **FIXED IN CODE & STATICALLY VERIFIED** *(Live PG16 CI Run Pending)* | Replaced invalid `InstitutionType.UNIVERSITY`/`COLLEGE` with `PRIVATE_UNIVERSITY`, `MULTI_CAMPUS_UNIVERSITY`, `ENGINEERING_COLLEGE`, and `SCIENCE_COLLEGE`; replaced invalid `"AFFILIATED_INSTITUTION"` with `InstitutionRelationshipType.AFFILIATED_COLLEGE`; aligned `Membership(..., primary_campus_id=..., scoped_campus_ids=...)` and `MembershipRole(..., role_id=...)`; updated audit assertion to `action="platform.user.mfa_reset"` + `actor_user_id`; added PG16 HTTP assertions for `AUDIT-MED-01`/`02`/`03` and `AUDIT-LOW-01`. Verified via AST/enum audit (`PG16_TEST_ENUM_AUDIT_BAD= []`) and `pytest -m postgres_rls --collect-only` (`6/122`). |
| **AUDIT-CRITICAL-02** | **CRITICAL** | [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) (`Stage 7a`) | **FIXED IN WORKFLOW & YAML-VALIDATED** *(Live PG16 CI Run Pending)* | Rebuilt Stage 7a into 6 explicit phases: (1) `check` + `makemigrations --check`; (2) Phase-1 baseline migrations (`accounts 0002`, `organizations 0004`, `audit 0002`, `permissions 0004`); (3) Phase-2 forward migrate + `labops_platform_admin` column-grant / `52`-permission / `11` `FORCE RLS` table verification; (4) synthetic populated `Tenant` (`PRIVATE_UNIVERSITY` via `platform_admin_db_context`), `User`, `Campus`, `Membership`, `Role`, `RolePermission`, and `MembershipPermission` rows inserted via legitimate runtime roles (`LABOPS_MIGRATION_JOB=false`, `labops_app` / `labops_platform_admin`), **never** via `labops_migrator` on `FORCE RLS` tables; (5) Phase-2 rollback (`permissions 0004`, `accounts 0002`) verifying `0` permissions, `0` leaked `_tmp_migrator_%` policies, and revoked `users` update grants; (6) Phase-2 re-apply + ordered full rollback-to-zero (`audit` -> `permissions` -> `organizations 0001` [`NOT SELECT` check] -> `organizations zero` -> `accounts zero` [`to_regclass('public.users') IS NULL`]) + clean re-apply. Validated via `yaml.safe_load`. |
| **AUDIT-MED-01** | **MEDIUM** | [`role_services.py`](../../backend/apps/permissions/role_services.py) (`replace_membership_overrides`) | **FIXED** *(Unit-Tested; PG16 HTTP Assertion Added)* | Guarded `_PROTECTED_ADMIN_ROLE_SLUGS` (`institution_owner`, `institution_admin`, `university_admin`) both pre-lock and inside `transaction.atomic()` (`select_for_update()`); enforced non-owner `GRANT` permission ceiling before lock and added `existing_deny_codes - next_deny_codes` parity check against `caller_permissions` inside transaction so delegated roles cannot strip `DENY` overrides for unheld permissions. Verified in `test_audit_med_01_override_blocks_protected_admins_and_deny_removal` (incl. positive companion removing held `DENY`). |
| **AUDIT-MED-02** | **MEDIUM** | [`org_views.py`](../../backend/apps/permissions/org_views.py) (`InvitationRevokeView.delete`) | **FIXED** *(Unit-Tested; PG16 HTTP Assertion Added)* | Replaced `"institution_owner"`-only check with loading `intended_roles = list(Role.objects.filter(tenant_id=tenant_id, id__in=inv.intended_role_ids))`; rejects revoking invitations targeting any `_PROTECTED_ADMIN_ROLE_SLUGS` role and validates every `intended_role.default_scope` with `_assert_scope_within_caller` for non-owners. Verified in `test_audit_med_02_invitation_revoke_blocks_out_of_scope_admins`. |
| **AUDIT-MED-03** | **MEDIUM** | [`org_views.py`](../../backend/apps/permissions/org_views.py) (`MembershipResetMFAView.post`) | **FIXED** *(Unit-Tested; PG16 HTTP Assertion Added)* | Replaced `protected_admin_targets` with `_PROTECTED_ADMIN_ROLE_SLUGS` and added guard blocking peer `campus_admin` callers from resetting another `campus_admin`'s MFA (requiring caller membership in `_PROTECTED_ADMIN_ROLE_SLUGS` at `TENANT` level). Verified in `test_audit_med_03_peer_campus_admin_cannot_reset_campus_admin_mfa`. |
| **AUDIT-MED-04** | **MEDIUM** | [`(platform)/layout.tsx`](<../../frontend/app/(platform)/layout.tsx>), [`AppShell.tsx`](../../frontend/components/layout/AppShell.tsx), [`PlatformAdminShell.tsx`](../../frontend/components/layout/PlatformAdminShell.tsx), [`phase2-auth-flows.spec.ts`](../../frontend/e2e/phase2-auth-flows.spec.ts), [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) (`e2e-smoke`) | **FIXED IN CODE & VITEST/BUILD VERIFIED** *(Live Playwright E2E + Axe CI Run Pending)* | Added server-side redirect in `PlatformWorkspaceLayout` when `(auth.requires_mfa || auth.user.mfa_enabled) && !auth.mfa_verified` -> `/mfa` or `/mfa?enroll=1`; added missing mobile `aria-label` attributes on `Sign Out` and `Workspace` icon-collapsed controls; created `phase2-auth-flows.spec.ts` covering mandatory-MFA pre-enrollment `/dashboard` block -> live RFC 6238 TOTP enrollment -> workspace Axe WCAG 2.2 AA check -> `Sign Out` -> post-logout `/dashboard` block and enrolled admin MFA challenge + `/settings` check; updated `e2e-smoke` with `CSRF_TRUSTED_ORIGINS`, elevated auth test rate limits, dynamic ephemeral CI crypto keys via `$GITHUB_ENV` (preventing seed-vs-runserver `MFA_ENCRYPTION_KEY` mismatch), and per-project desktop/mobile accounts (preventing parallel TOTP replay collisions). Verified in Vitest (`ssr-mfa-gate-and-a11y.test.tsx`), `next build`, and `playwright test --list` (`14` specs). |
| **AUDIT-LOW-01** | **LOW** | [`org_services.py`](../../backend/apps/organizations/org_services.py), [`org_views.py`](../../backend/apps/permissions/org_views.py) | **FIXED** *(Unit-Tested; PG16 HTTP Assertion Added)* | Updated `create_department` and `update_department` `head_membership_id` lookup to enforce `status="ACTIVE"`; added `scope.allows_location(...)` check on target `head_membership_id`'s primary campus/department in `DepartmentListCreateView.post` and `DepartmentDetailView.patch`. Verified in `test_audit_low_01_and_02_head_membership_and_delete_role_checks`. |
| **AUDIT-LOW-02** | **LOW** | [`role_services.py`](../../backend/apps/permissions/role_services.py), [`org_views.py`](../../backend/apps/permissions/org_views.py) (`RoleDetailView.delete`) | **FIXED** *(Unit-Tested)* | Added optional `caller_permissions` check in `delete_custom_role` loading existing `RolePermission` codes for non-owners and calling `_assert_permissions_within_caller(...)`; wired `caller_permissions=rbac.permissions` from `RoleDetailView.delete`. Verified in `test_audit_low_01_and_02_head_membership_and_delete_role_checks`. |
| **AUDIT-LOW-03** | **LOW** | [`auth.py`](../../backend/apps/organizations/auth.py) | **DEFERRED** | Fail-closed active-tenant suspension handling intentionally preserved. Suspended multi-tenant members simply re-authenticate cleanly at `/login` into any remaining active institution, avoiding partial/downgraded session-cookie mutation during Phase-2 stabilization. |
| **AUDIT-LOW-04** | **LOW** | [`card.tsx`](../../frontend/components/ui/card.tsx), `(auth)/*`, [`dialog.tsx`](../../frontend/components/ui/dialog.tsx), [`sheet.tsx`](../../frontend/components/ui/sheet.tsx), [`test_migrations_and_sql.py`](../../backend/tests/test_migrations_and_sql.py), [`SessionRefreshGate.tsx`](../../frontend/components/auth/SessionRefreshGate.tsx) | **PARTIALLY FIXED (`3` Fixed, `1` Deferred)** | **Fixed:** (1) Added `as?: "h1" \| "h2" \| "h3"` to `CardTitle` and applied `as="h1"` on primary `<CardTitle>` landmarks across `/login`, `/mfa`, `/forgot-password`, `/reset-password`, and `/accept-invite`; (2) Added `useId()` unique heading IDs, `Tab`/`Shift+Tab` focus wrapping, initial focus movement, and trigger focus restoration to `Dialog` and `Sheet`; (3) Expanded `test_migrations_and_sql.py` to test `accounts/0003` 5-column `GRANT UPDATE` allowlist + reverse `REVOKE`, `permissions/0005` `52`-permission snapshot isolation (`catalog.py` unimported via AST), and `_unseed_canonical_permissions` temporary `_tmp_migrator_*` policy lifecycle + `finally` cleanup on SQL errors. **Deferred:** `SessionRefreshGate.tsx` `2500ms` slow-SSR fallback timer (intentional UX resilience tradeoff on cold SSR loads). |

---

## 3. Observed Local Verification Ledger (Post-Final Code/Test Edit — `2026-11-29`)

> [!IMPORTANT]
> Every check below reflects **real local command execution after the final code/test edit**. **Real PostgreSQL `16`, Redis `7`, live Playwright browser runs, and Gitleaks were NOT executed locally** because Docker Desktop, PostgreSQL `16`, and Redis are not installed on this workstation; they remain gated on Product Owner authorization to stage, commit, and push to GitHub Actions CI.

### 3.1 Backend Checks (`backend\.venv\Scripts\python.exe`)
- `ruff format --check .`: **PASS** (`129 files already formatted`, `exit 0`)
- `ruff check .`: **PASS** (`All checks passed!`, `exit 0`)
- `mypy apps config`: **PASS** (`Success: no issues found in 109 source files`, `exit 0`)
- `lint-imports`: **PASS** (`Contracts: 5 kept, 0 broken` across `96` files, `142` dependencies)
- `bandit -q -r apps config -ll`: **PASS** (`0` High/Medium issues, `exit 0`)
- `pip_audit --local --progress-spinner off`: **PASS** (`No known vulnerabilities found`, `exit 0`)
- `manage.py check`: **PASS** (`System check identified no issues (3 silenced).`)
- `manage.py makemigrations --check --dry-run`: **PASS** (`No changes detected`)
- `manage.py spectacular --validate --fail-on-warn --file NUL`: **PASS** (`exit 0`, zero warnings)
- `pytest -m postgres_rls --collect-only`: **PASS** (`6/122 tests collected (116 deselected)`)
- `pytest -m "not postgres_rls and not cloud_live" --cov=apps/accounts --cov=apps/permissions --cov=apps/organizations --cov=apps/platform_admin --cov-report=term-missing`: **PASS** (**`110 passed, 12 deselected`**, **`92%` coverage** across `3,424` statements / `264` missed; `11` pre-existing `UserWarning: Overriding setting DATABASES` warnings in `test_cloud_config_unit.py` / `test_test_db_isolation.py`):
  - `accounts`: `auth_crypto.py` (`96%`), `models.py` (`95%`), `password_reset.py` (`93%`), `rate_limit.py` (`92%`)
  - `organizations`: `auth.py` (`91%`), `models.py` (`98%`), `org_services.py` (`85%`), `services.py` (`93%`)
  - `permissions`: `auth_services.py` (`89%`), `auth_views.py` (`95%`), `catalog.py` (`100%`), `evaluator.py` (`92%`), `models.py` (`96%`), `org_views.py` (`90%`), `role_services.py` (`91%`), `serializers.py` (`99%`), `services.py` (`88%`)
  - `platform_admin`: `serializers.py` (`100%`), `services.py` (`88%`), `views.py` (`96%`)
- **Static AST/Enum Check (`test_phase2_postgres.py`, `test_phase2_postgres_regressions.py`):** **PASS** (`PG16_TEST_ENUM_AUDIT_BAD= []`)

### 3.2 Frontend & CI Configuration Checks
- `npm run format:check` & `npx prettier --check "e2e/**/*.ts" next.config.ts`: **PASS** (`All matched files use Prettier code style!`, `exit 0`)
- `npm run lint` (`eslint .`): **PASS** (`0` errors, `0` warnings)
- `npm run typecheck` (`next typegen && tsc --noEmit`): **PASS** (`exit 0`)
- `npx vitest run`: **PASS** (`Test Files 4 passed (4)` | `Tests 21 passed (21)`: `api-client.test.ts` [`4`], `ui-primitives.test.tsx` [`3`], `phase2-auth-rbac.test.tsx` [`7`], `ssr-mfa-gate-and-a11y.test.tsx` [`7`])
- `npm audit --audit-level=high`: **PASS** (`found 0 vulnerabilities`)
- `npm run build` (`Next.js 16.4.6` Turbopack): **PASS** (`16` App Router routes compiled: `8` static + `8` dynamic)
- `npx playwright test --list`: **PASS** (`Total: 14 tests in 2 files` across `desktop-chromium` + `mobile-chromium` in `smoke.spec.ts` + `phase2-auth-flows.spec.ts`)
- `.github/workflows/ci.yml` (`yaml.safe_load`): **PASS** (`['backend-checks', 'frontend-checks', 'e2e-smoke', 'secret-scan']`)

### 3.3 Master PRD, Neon PG `18.7`, and Repository Hygiene
- **Master PRD (`docs/labops-master-prd-architecture.md`):** Byte-for-byte **UNCHANGED** (`52,623` bytes, SHA-256 `E1E42ACE48537281A15A95CDB0BC2067B063673E3FC3628EFE852A2C87F0E1C1`).
- **Neon PostgreSQL `18.7` Read-Only Verification:** Untouched baseline (`migrations live_tup = 27`, `permissions = 0`, `tenants = 0`, `has_any_column_privilege('labops_platform_admin', 'users', 'UPDATE') = False`).
- **Git Hygiene:** Baseline `main` at `d1a8a11`, `0` staged files (`git diff --cached --name-only` empty), zero commits or pushes created, zero `.env` or secret leaks.

---

## 4. Handoff Status & Remaining Gates

1. **Product Owner Decision Gate:** Authorize staging, commit review, and push to `origin/main` so GitHub Actions CI executes the live services not runnable on this workstation:
   - `Stage 7a`: Real PostgreSQL `16` populated-DB migration apply, rollback (`permissions 0004`, `accounts 0002`, ordered rollback-to-zero), and clean re-apply.
   - `Stage 8`: Real PostgreSQL `16` + Redis `7` execution of `6` `@pytest.mark.postgres_rls` integration tests (`test_postgres_rls.py`, `test_phase2_postgres.py`, `test_phase2_postgres_regressions.py`).
   - `e2e-smoke`: Live Django + Next.js full-stack Playwright + Axe WCAG 2.2 AA execution across all `14` desktop/mobile specs.
   - `secret-scan`: Live Gitleaks full repository history scan.
2. **External Specialist Governance Preserved:** `GOV-015`–`019` (Security sign-off on JWT TTLs, rate limits, 5 proposed `.view` / `platform.support.manage` keys, ClamAV), `GOV-006`–`008` (CA Tax), and `GOV-012` / `020`–`025` (Legal/DPDP) remain open in [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md).
