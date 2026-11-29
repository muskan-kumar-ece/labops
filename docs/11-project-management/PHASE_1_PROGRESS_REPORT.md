# LabOps — Phase-1 Progress & Dockerless Database Strategy Report

**Date:** `2026-11-28`  
**Phase:** `PHASE-1 — Database and Multi-Tenant Foundation` *(Stopped cleanly before `PHASE-2`)*  
**Execution Mode:** Dockerless Workstation Policy *(No Docker Desktop, WSL2 Ubuntu, local PostgreSQL, or local Redis installed; zero SQLite fallback)*  
**Canonical Master PRD Integrity:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) unchanged (`52,623` bytes)  
**Sibling Tracking Artifacts:** [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md) | [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) | [PHASE_0_RUNTIME_VERIFICATION_REPORT.md](./PHASE_0_RUNTIME_VERIFICATION_REPORT.md) | [PHASE_1_ARCHITECTURE_SECURITY_AUDIT.md](./PHASE_1_ARCHITECTURE_SECURITY_AUDIT.md) | [PHASE_1_REMEDIATION_REPORT.md](./PHASE_1_REMEDIATION_REPORT.md)

---

## 1. Dockerless Database & Redis Strategy Investigation (`Approach A` vs. `Approach B`)

Because local Docker Desktop, WSL2 Ubuntu, and local PostgreSQL/Redis services are excluded on the development workstation, two non-SQLite strategies preserve production PostgreSQL 16 + Redis parity (`ADR-005`, `GOV-032`, `GOV-035`):

| Evaluation Criterion | Approach A: Hosted Managed PostgreSQL 16 + Managed Redis (Dev Services) | Approach B: GitHub Actions PostgreSQL 16 + Redis Service Containers |
|---|---|---|
| **Workstation Footprint** | Zero local Docker/WSL/DB processes; Python + Node.js only | Zero local Docker/WSL/DB processes; Python + Node.js only |
| **Setup & External Dependencies** | Requires selecting a managed provider (blocked under `GOV-026`), creating isolated non-prod dev instances, and injecting TLS env vars on each workstation | Already configured in [ci.yml](../../.github/workflows/ci.yml) (`postgres:16-alpine`, `redis:7-alpine`, `01-init-roles-and-extensions.sql`, `labops_migrator` + `labops_app` role split, `e2e-smoke`) |
| **PostgreSQL 16 Feature Parity** | Depends on vendor extensions (`btree_gist`, `pgcrypto`), `NOBYPASSRLS` role creation, and `FORCE RLS` superuser policies | 100% stock `postgres:16-alpine` initialized by `01-init-roles-and-extensions.sql` cleanly on every push/PR |
| **State Isolation & Reproducibility** | Shared hosted dev databases risk dirty migration state across developers unless provisioned per developer/branch | Ephemeral clean database (`labops_ci` + `test_labops_ci`) rebuilt cleanly on every workflow run |
| **Local Interactive `runserver` Support** | Supports running local `manage.py runserver` against live DB over WAN TLS (adds network latency to tests) | Does not provide a persistent local interactive DB during offline laptop sessions |
| **Cost & Credential Hygiene** | Requires non-zero vendor signup / quota management and per-developer secret distribution | Free for standard CI usage; zero developer cloud credentials needed locally |

### Recommendation
- **Primary Immediate Workflow — Adopt Approach B (`GitHub Actions PG 16 + Redis CI`)** alongside fast local Dockerless verification (`ruff`, `mypy`, `lint-imports`, `bandit`, `pip-audit`, `manage.py check`, `makemigrations --check --dry-run`, `spectacular --validate`, `pytest -m "not postgres_rls"`, `eslint`, `tsc`, `vitest`, `next build`, `npm audit`).
  - It requires zero external accounts, keeps SQLite strictly prohibited (`env_validation.py`), and executes real PostgreSQL 16 migrations (`labops_migrator`), `FORCE ROW LEVEL SECURITY` tests (`labops_app NOBYPASSRLS`), Redis probes, and Playwright `e2e-smoke` automatically on push/PR.
- **Secondary Phase-2+ Supplement — Optional Isolated Managed Dev Instance (`Approach A`)**: Once Infrastructure/PO vendor selection (`GOV-026`, `PRC-17-01`) concludes and interactive Phase-2 auth/API UI sessions require a live persistent dev API outside CI, provision an isolated non-production managed PostgreSQL 16 + Redis dev environment injected exclusively via untracked environment variables.
- **Current Action Constraint Compliance:** Zero external cloud accounts, paid plans, or real service credentials were created or committed in this phase.

---

## 2. Phase-1 Engineering Implementation Summary

All `15` Shared Core Tier 1, Tier 2, and Tier 3 tables and runtime multi-tenancy guardrails have been implemented cleanly within modular-monolith boundaries (`backend/.importlinter`):

### 2.1 Runtime Isolation & Audit Primitives
- **Tenant Context & Savepoint Safety ([tenancy.py](../../backend/apps/core/tenancy.py)):**
  - Blocks nested cross-tenant switches (`TenantContextMissingError` if `active_tenant_id()` differs from nested target) while permitting idempotent same-tenant nesting.
  - Restores previous GUC state on exit when nested inside an outer atomic transaction (e.g., `pytest-django` `@django_db` savepoints) without incurring extra SQL roundtrips on top-level requests.
- **Middleware Chain ([middleware.py](../../backend/apps/core/middleware.py), [base.py](../../backend/config/settings/base.py)):**
  - Added `TenantContextMiddleware` immediately after `ClientTenantHeaderRejectMiddleware` to bind strictly server-verified `request._verified_tenant_id` / `request.tenant_id` into `tenant_context()` and structured log correlation IDs, failing closed without opening DB connections when unbound.
- **Base Models & Router Isolation ([models.py](../../backend/apps/core/models.py), [db_routers.py](../../backend/config/db_routers.py)):**
  - Added `TenantCreatedModel` (for append/create-only Tier 3 tables without `updated_at`) as parent of `TenantScopedModel` preserving fail-closed `TenantScopedManager`.
  - Updated `PlatformControlPlaneRouter` (`requires_platform_admin_db = True`) so both `PlatformAuditLog` (`platform_audit_logs`) and `Tenant` (`tenants`) writes fail closed outside `platform_admin_db_context()` and route strictly to `DATABASES['platform_admin']` inside it.
- **Immutable Audit Trail & Redaction ([audit/models.py](../../backend/apps/audit/models.py), [audit/services.py](../../backend/apps/audit/services.py)):**
  - Implemented `AuditLog` (`audit_logs`, Tier 3) and `PlatformAuditLog` (`platform_audit_logs`, Tier 1 control plane) with application-layer append-only guards (`AppendOnlyViolationError` on instance `save()` updates, `delete()`, and queryset/manager bulk `update()` / `delete()`).
  - Implemented `AuditService.log_tenant_event()` (alias `log()`) and `AuditService.log_platform_event()` with mandatory `redact_value()` scrubbing of passwords, tokens, cookies, MFA secrets, and keys prior to persistence.

### 2.2 Schema Models & Reversible Migrations (`15` Tables)
| Tier / App | Table Name | Model Class | Key PostgreSQL Hardening |
|---|---|---|---|
| Tier 1 (`accounts`) | `users` | `User` (`AUTH_USER_MODEL`) | `UUIDv7` PK, `password_hash`/`last_login_at` exact columns, `uq_users_email_lower`, `chk_users_status`, `idx_users_platform_admin`, `GRANT SELECT` to `labops_platform_admin` |
| Tier 1 (`accounts`) | `user_sessions` | `UserSession` | `uq_user_sessions_refresh_hash`, `chk_user_sessions_expiry`, `fk_user_sessions_active_tenant` (`ON DELETE SET NULL`) |
| Tier 1 (`permissions`) | `permissions` | `Permission` | `uq_permissions_code`, `chk_permissions_scope` (`7` namespaces), `idx_permissions_module` |
| Tier 2 (`organizations`) | `tenants` | `Tenant` | `uq_tenants_slug`, `chk_tenants_status` (`GOV-005` `GRACE_PERIOD`), `chk_tenants_type`, `FORCE RLS` (`SELECT` only for `labops_app`; `SELECT/INSERT/UPDATE` for `labops_platform_admin`) |
| Tier 3 (`organizations`) | `campuses` | `Campus` | `uq_campuses_tenant_id_id`, `uq_campuses_tenant_code`, `fk_campuses_tenant`, `FORCE RLS` |
| Tier 3 (`organizations`) | `departments` | `Department` | `uq_departments_tenant_campus_id`, composite `fk_departments_campus` & `fk_departments_head_membership` (`ON DELETE SET NULL (head_membership_id)`), `FORCE RLS` |
| Tier 3 (`organizations`) | `memberships` | `Membership` | `uq_memberships_tenant_id_id`, `uq_memberships_tenant_user`, composite campus/dept FKs, `FORCE RLS`, `auth_get_user_memberships(UUID)` `SECURITY DEFINER` helper |
| Tier 3 (`organizations`) | `invitations` | `Invitation` | `uq_invitations_token_hash`, functional `idx_invitations_tenant_email`, composite campus/dept/inviter FKs, `FORCE RLS`, `auth_lookup_invitation(VARCHAR)` `SECURITY DEFINER` helper |
| Tier 3 (`organizations`) | `institution_relationships` | `InstitutionRelationship` | Metadata-only affiliation (`ADR-007`), `fk_inst_rel_tenant`, `FORCE RLS` |
| Tier 3 (`permissions`) | `roles` | `Role` | `uq_roles_tenant_id_id`, `uq_roles_tenant_slug`, `chk_roles_scope`, `FORCE RLS` |
| Tier 3 (`permissions`) | `role_permissions` | `RolePermission` | `uq_role_permissions_pair`, composite `fk_role_permissions_role`, `FORCE RLS` |
| Tier 3 (`permissions`) | `membership_roles` | `MembershipRole` | `uq_membership_roles_pair`, composite membership (`CASCADE`) & role (`RESTRICT`) FKs, `FORCE RLS` |
| Tier 3 (`permissions`) | `membership_permissions` | `MembershipPermission` | `uq_membership_permissions_pair`, `chk_membership_perm_effect` (`GRANT`/`DENY`), composite FKs, `FORCE RLS` |
| Tier 3 (`audit`) | `audit_logs` | `AuditLog` | `FORCE RLS` (`SELECT`/`INSERT` permissive + `AS RESTRICTIVE`), `REVOKE UPDATE, DELETE ... FROM labops_app`, `trg_audit_logs_immutable` |
| Tier 1 (`audit`) | `platform_audit_logs` | `PlatformAuditLog` | `REVOKE ALL ... FROM labops_app`, `GRANT SELECT, INSERT ... TO labops_platform_admin`, `trg_platform_audit_logs_immutable` |

Reversible RLS/FK/trigger SQL helpers live in [sql_migrations.py](../../backend/apps/core/sql_migrations.py) and migrations `0001_initial.py` + `0002_*.py` across `accounts`, `organizations`, `permissions`, and `audit`.

---

## 3. Verification Ledger & Honest Gaps (`2026-11-28`)

> **Remediation Pass Update (`2026-11-28`):** Following [PHASE_1_ARCHITECTURE_SECURITY_AUDIT.md](./PHASE_1_ARCHITECTURE_SECURITY_AUDIT.md), defects `C-01`, `H-01`–`H-05`, and `M-01`–`M-07` were remediated in code and regressions tested cleanly (`40/40` offline unit tests at `93%` coverage; details in [PHASE_1_REMEDIATION_REPORT.md](./PHASE_1_REMEDIATION_REPORT.md)). Live PostgreSQL 16 and Redis checks remain unexecuted locally.

### 3.1 Executed Offline & Static Checks (Dockerless Workstation)
- **Backend formatting & linting (`ruff format --check .`, `ruff check .`):** Passed (`82` files formatted, `0` lint violations).
- **Backend strict static typing (`mypy config apps`):** Passed (`0` errors across `73` source files).
- **Modular monolith boundaries (`lint-imports`):** Passed (`5 kept, 0 broken` across `61` analyzed files).
- **Backend security & dependency scans (`bandit`, `pip-audit`):** Passed (`0` issues across `3,837` LoC; `0` known vulnerabilities).
- **Django model/migration/OpenAPI offline checks:** `manage.py check` passed (`0` errors, `1` intentional `auth.E003` silenced for `uq_users_email_lower`); `manage.py makemigrations --check --dry-run` (`DATABASE_CONNECT_TIMEOUT=1`) reported `No changes detected`; `spectacular --validate --fail-on-warn` exited `0`.
- **Offline unit & DDL structural tests (`pytest -m "not postgres_rls" --cov=apps`):** `32 passed`, `2 deselected` (`test_postgres_rls.py`), `91%` overall statement coverage across `apps/` (`1034` stmts, `95` miss).
- **Frontend verification (`npm run format:check`, `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`):** Verified cleanly alongside Phase-1 work *(no Phase-1 frontend feature files modified)*.

### 3.2 Unverified / Blocked Runtime Gates (Require PostgreSQL 16 + Redis)
- **NOT EXECUTED LOCALLY — `pytest -m postgres_rls` (`2` test functions in [test_postgres_rls.py](../../backend/tests/test_postgres_rls.py)):** Real PostgreSQL 16 extension/role checks, live `FORCE RLS` cross-tenant read/write rejection, composite FK cross-tenant failure, `prevent_immutable_mutation()` trigger failures, and `SECURITY DEFINER` function execution have **not** run on this host because Docker and PostgreSQL 16 are absent by directive.
- **NOT EXECUTED LOCALLY — `manage.py migrate --noinput` & `migrate zero`:** Live PostgreSQL DDL execution (`labops_migrator`) and SQL rollback test remain unexecuted locally.
- **UNVERIFIED — GitHub Actions CI & `e2e-smoke`:** Repository remains local-only with no remote configured; remote CI workflow execution has not run yet.

---

## 4. Next Required Actions Before `PHASE-2` Sign-Off
1. Push repository to GitHub (or provision an isolated non-production managed PG 16 + Redis dev service after `GOV-026` vendor selection) and execute all CI stages (`backend-checks`, `frontend-checks`, `e2e-smoke`, `secret-scan`).
2. Confirm `0` failures in Stage 7a (`migrate --noinput` as `labops_migrator`), Stage 7b (`spectacular --validate`), Stage 8 (`pytest --reuse-db` including `test_postgres_rls.py` as `labops_app`), and `migrate zero` reversibility spot-check.
3. Update [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) rows `PRC-02-01`, `PRC-02-03`, `PRC-03-01`, `PRC-03-02`, `PRC-04-01`, and `PRC-04-02` with verifiable CI run links before authorizing `PHASE-2`.
