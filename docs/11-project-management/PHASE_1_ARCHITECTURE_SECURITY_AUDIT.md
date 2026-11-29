# LabOps — Phase-1 Post-Implementation Architecture, Database & Security Audit

**Audit Date:** `2026-11-28`  
**Audit Scope:** `PHASE-1 — Database and Multi-Tenant Foundation` (`15` Shared Core tables, runtime isolation primitives, audit service, PostgreSQL 16 migrations, and test suites)  
**Host Execution Mode:** Dockerless Workstation *(No Docker, PostgreSQL 16, or Redis installed; SQLite strictly excluded)*  
**Master PRD Integrity Check:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) verified unchanged (`52,623` bytes)  
**Pre-Phase-2 Gate Verdict:** **`HOLD` — Do NOT authorize `PHASE-2` until Priority 1 security/isolation fixes land AND real PostgreSQL 16 CI execution verifies all migrations, `FORCE RLS`, composite FKs, triggers, and `SECURITY DEFINER` helpers.**

> **Post-Audit Remediation Status (`2026-11-28` Addendum — Historical Findings Preserved):** Code-level remediations and local regression tests for `C-01`, `H-01`–`H-05`, and `M-01`–`M-07` are recorded in [PHASE_1_REMEDIATION_REPORT.md](./PHASE_1_REMEDIATION_REPORT.md). All original `FAIL` findings below remain preserved verbatim for audit traceability, and live PostgreSQL 16 / Redis CI verification remains **`BLOCKED` / `NOT VERIFIED`** pending authorized CI execution.

---

## 1. Executive Summary

The `PHASE-1` foundation establishes the right architectural structure: `UUIDv7` primary keys (`apps/core/models.py`), `TenantScopedModel` / `TenantCreatedModel` fail-closed read managers, transaction-local `set_config('app.current_tenant_id', ..., true)` binding, `PlatformControlPlaneRouter` separation, `Argon2id` password hashing (`AUTH_USER_MODEL = "accounts.User"`), reversible migrations for all `15` Tier 1–3 Shared Core tables, PostgreSQL `ENABLE` + `FORCE ROW LEVEL SECURITY` (`PERMISSIVE` base + `AS RESTRICTIVE tenant_isolation_policy`), column-specific `ON DELETE SET NULL (<col>)` composite foreign keys, `prevent_immutable_mutation()` triggers + `REVOKE`, and `SECURITY DEFINER` pre-tenant helpers (`auth_get_user_memberships`, `auth_lookup_invitation`).

All locally runnable static, typing, DAG boundary, dependency-audit, migration-graph, OpenAPI, frontend, and offline unit checks (`32/32` backend at `91%` coverage, `6/6` Vitest, `tsc`, `eslint`, `next build`) **passed**.

However, code-level adversarial inspection identified **real security and architectural defects** that must be remediated before `PHASE-2`, alongside the absence of any live PostgreSQL 16 runtime verification on this Dockerless workstation:

- **Secret Redaction Gap (`CRITICAL / HIGH`):** `SENSITIVE_KEY_TOKENS` in [logging.py](../../backend/apps/core/logging.py) misses `api_key`, `signing_key`, `otp`, `totp`, `recovery_code`, `backup_code`, `bearer`, and `session_id` (notably demonstrated by [test_postgres_rls.py](../../backend/tests/test_postgres_rls.py#L323) passing `metadata={"api_key": "secret-leak"}` which is **not** matched or redacted by `redact_value()`), and direct `AuditLog.objects.create()` bypasses `AuditService` redaction.
- **ORM Write & `for_tenant()` Fail-Open Paths (`HIGH`):** `TenantScopedManager.for_tenant()` allows querying a target tenant when `active_tenant_id()` is `None`; `TenantCreatedModel.save()` / `bulk_create()` do not verify `active_tenant_id() == self.tenant_id` in Python; and `TenantScopedManager.get_queryset()` inside `platform_admin_db_context()` drops the Python tenant check while still routing to `"default"` (`labops_app`) instead of failing or routing cleanly.
- **DRF vs. Middleware Sequencing Gap (`HIGH`):** `TenantContextMiddleware` runs inside Django's middleware chain **before** DRF `DEFAULT_AUTHENTICATION_CLASSES`, so Phase-2 cookie/JWT DRF views will see `request.tenant_id = None` unless JWT/session middleware or a DRF view/auth wrapper binds `tenant_context()`.
- **DB-Level Privilege-Escalation Guard Missing (`HIGH`):** `role_permissions` and `membership_permissions` have no database-level rule preventing a tenant role/override from referencing `permissions` where `is_platform_only = true` (`platform.*`).
- **Reverse Migration SQL Defect (`HIGH`):** `_TENANTS_RLS_REVERSE_SQL` in [organizations/0002](../../backend/apps/organizations/migrations/0002_hierarchy_constraints_and_rls.py#L30-L39) omits `REVOKE SELECT ON tenants FROM labops_platform_admin;`.
- **PostgreSQL 16 Runtime Gates (`BLOCKED` / `NOT VERIFIED`):** Live `migrate`, `migrate zero`, `test_postgres_rls.py` (`2` collected tests), `btree_gist`/`pgcrypto` checks, `FORCE RLS` execution, and PgBouncer session-bleed verification have **never executed against PostgreSQL 16**.

### Audit Classification Tally
| Classification | Meaning | Areas Covered |
|---|---|---|
| `PASS` | Verified empirically in code & local tooling | Local static/lint/mypy/DAG/bandit/pip-audit/frontend/build checks; 15-table model creation; migration graph & offline `makemigrations --check`; immutable app-layer `AuditLog`/`PlatformAuditLog` update/delete blocks |
| `FAIL` | Concrete code, schema, security, or reverse-SQL defect found | Redaction allowlist (`api_key`, etc.) & log filter gaps; ORM `save()`/`for_tenant()`/`platform_admin_db_context()` gaps; `TenantContextMiddleware` vs DRF execution order; `RolePermission`/`MembershipPermission` `is_platform_only` guard; reverse `REVOKE SELECT`; stray `permission_id` annotation in `MembershipRole`; missing `test_postgres_rls.py` cases |
| `BLOCKED` | Requires PostgreSQL 16 + Redis (unavailable under Dockerless directive) | Live `migrate`, `migrate zero`, `pytest -m postgres_rls`, `01-init-roles-and-extensions.sql`, live PgBouncer pooling test |
| `NOT VERIFIED` | Cannot be proven without PostgreSQL 16 / CI runtime | Actual PostgreSQL 16 `FORCE RLS` evaluation, `SECURITY DEFINER` runtime execution under `labops_app`, live trigger enforcement, live composite FK failure behavior |

---

## 2. Files and Components Inspected

### Specifications
- [DATABASE_DESIGN.md](../02-database/DATABASE_DESIGN.md)
- [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md)
- [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) (`§1–§3`, `§8.3–§8.4`)
- [ER_DIAGRAM.md](../02-database/ER_DIAGRAM.md)
- [MULTI_TENANCY_SPECIFICATION.md](../01-architecture/MULTI_TENANCY_SPECIFICATION.md)
- [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md)
- [SECURITY_SPECIFICATION.md](../03-security/SECURITY_SPECIFICATION.md)
- [MODULE_DEPENDENCIES.md](../01-architecture/MODULE_DEPENDENCIES.md)
- [GOVERNANCE_DECISION_REGISTER.md](./GOVERNANCE_DECISION_REGISTER.md)
- [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md)
- [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md)
- [PHASE_1_PROGRESS_REPORT.md](./PHASE_1_PROGRESS_REPORT.md)

### Backend, Migrations, CI & Infrastructure
- Settings, Routing & Entrypoints: [base.py](../../backend/config/settings/base.py), [test.py](../../backend/config/settings/test.py), [db_routers.py](../../backend/config/db_routers.py), [asgi.py](../../backend/config/asgi.py), [celery.py](../../backend/config/celery.py), [.importlinter](../../backend/.importlinter), [pyproject.toml](../../backend/pyproject.toml)
- Core Foundation: [tenancy.py](../../backend/apps/core/tenancy.py), [models.py](../../backend/apps/core/models.py), [middleware.py](../../backend/apps/core/middleware.py), [logging.py](../../backend/apps/core/logging.py), [exceptions.py](../../backend/apps/core/exceptions.py), [env_validation.py](../../backend/apps/core/env_validation.py), [sql_migrations.py](../../backend/apps/core/sql_migrations.py)
- Domain Apps: [accounts/models.py](../../backend/apps/accounts/models.py), [organizations/models.py](../../backend/apps/organizations/models.py), [permissions/models.py](../../backend/apps/permissions/models.py), [audit/models.py](../../backend/apps/audit/models.py), [audit/services.py](../../backend/apps/audit/services.py)
- Migrations: [accounts/0001](../../backend/apps/accounts/migrations/0001_initial.py), [accounts/0002](../../backend/apps/accounts/migrations/0002_user_session_fk_and_grants.py), [organizations/0001](../../backend/apps/organizations/migrations/0001_initial.py), [organizations/0002](../../backend/apps/organizations/migrations/0002_hierarchy_constraints_and_rls.py), [permissions/0001](../../backend/apps/permissions/migrations/0001_initial.py), [permissions/0002](../../backend/apps/permissions/migrations/0002_rbac_constraints_and_rls.py), [audit/0001](../../backend/apps/audit/migrations/0001_initial.py), [audit/0002](../../backend/apps/audit/migrations/0002_audit_constraints_rls_and_triggers.py)
- Tests & Infra: [test_tenancy_and_env.py](../../backend/tests/test_tenancy_and_env.py), [test_audit_and_middleware.py](../../backend/tests/test_audit_and_middleware.py), [test_tier1_models.py](../../backend/tests/test_tier1_models.py), [test_tier2_tier3_models.py](../../backend/tests/test_tier2_tier3_models.py), [test_migrations_and_sql.py](../../backend/tests/test_migrations_and_sql.py), [test_postgres_rls.py](../../backend/tests/test_postgres_rls.py), [01-init-roles-and-extensions.sql](../../infra/postgres/init/01-init-roles-and-extensions.sql), [ci.yml](../../.github/workflows/ci.yml), [frontend/package.json](../../frontend/package.json)

---

## 3. Specification-to-Implementation Reconciliation (`15` Phase-1 Tables)

| # | Canonical Table (`DATA_DICTIONARY.md`) | Spec Tier | Implemented Model & File | Columns, Types & Nullability vs. Spec | Constraints, Checks & Indexes vs. Spec | FKs, Delete Actions & RLS / Triggers | Audit Status |
|---|---|---|---|---|---|---|---|
| 1 | `users` (`§2.1`) | Tier 1 Global | `User` ([accounts/models.py](../../backend/apps/accounts/models.py#L75)) | All 14 cols match (`password` mapped to `password_hash` `VARCHAR(255)`; `last_login` to `last_login_at`) | `uq_users_email_lower` on `LOWER(email)`, `chk_users_status`, `idx_users_platform_admin` (`WHERE is_platform_admin = true`) | Tier 1 (no tenant RLS); `GRANT SELECT ON users TO labops_platform_admin` (`accounts/0002`). Minor gap: `User.save()` does not normalize email case outside `UserManager` | `PASS` *(live PG index/migration `NOT VERIFIED`)* |
| 2 | `user_sessions` (`§2.2`) | Tier 1 Global | `UserSession` ([accounts/models.py](../../backend/apps/accounts/models.py#L175)) | All 13 cols match | `uq_user_sessions_refresh_hash`, `chk_user_sessions_expiry` (`expires_at > created_at`), `idx_user_sessions_user_active`, `idx_user_sessions_family` | `user_id` FK `CASCADE`; `fk_user_sessions_active_tenant -> tenants(id)` `SET NULL` (`accounts/0002`) | `PASS` *(live PG `CHECK` `NOT VERIFIED`)* |
| 3 | `permissions` (`§2.3`) | Tier 1 Catalog | `Permission` ([permissions/models.py](../../backend/apps/permissions/models.py#L33)) | All 7 cols match | `uq_permissions_code`, `chk_permissions_scope` (`7` namespaces), `idx_permissions_module` | Read-only catalog (`is_platform_only`) | `PASS` |
| 4 | `tenants` (`§3.1`) | Tier 2 Gov | `Tenant` ([organizations/models.py](../../backend/apps/organizations/models.py#L91)) | All 14 cols match | `uq_tenants_slug`, `chk_tenants_status` (`GOV-005` `GRACE_PERIOD`), `chk_tenants_type`, `idx_tenants_status` | `ENABLE`+`FORCE RLS`: `labops_app` `SELECT` only; `labops_platform_admin` `ALL`; `labops_migrator` `SELECT`. Reverse SQL misses `REVOKE SELECT` (`FAIL`) | `FAIL` *(reverse grant leak)* / PG `NOT VERIFIED` |
| 5 | `campuses` (`§3.2`) | Tier 3 | `Campus` ([organizations/models.py](../../backend/apps/organizations/models.py#L154)) | All 9 cols match | `uq_campuses_tenant_id_id`, `uq_campuses_tenant_code`, `chk_campuses_status`, `idx_campuses_tenant` | `fk_campuses_tenant` (`RESTRICT`), `ENABLE`+`FORCE RLS` | `PASS` *(PG `NOT VERIFIED`)* |
| 6 | `departments` (`§3.3`) | Tier 3 | `Department` ([organizations/models.py](../../backend/apps/organizations/models.py#L191)) | All 9 cols match | `uq_departments_tenant_campus_id`, `uq_departments_tenant_id_id`, `uq_departments_code`, `chk_departments_status`, `idx_departments_tenant_campus` | `fk_departments_tenant` (`RESTRICT`), `fk_departments_campus` (`RESTRICT`), `fk_departments_head_membership` (`ON DELETE SET NULL (head_membership_id)`), `FORCE RLS` | `PASS` *(PG `NOT VERIFIED`)* |
| 7 | `memberships` (`§3.4`) | Tier 3 | `Membership` ([organizations/models.py](../../backend/apps/organizations/models.py#L237)) | All 16 cols match (`scoped_*_ids` JSONB lists require app validation) | `uq_memberships_tenant_id_id`, `uq_memberships_tenant_user`, `chk_memberships_status`, `chk_memberships_scope`, `idx_memberships_tenant_status`, `idx_memberships_user` | `user` `RESTRICT`; composite campus (`RESTRICT`) & dept (`SET NULL (primary_department_id)`) FKs; lacks same-campus consistency FK `(tenant_id, primary_campus_id, primary_department_id)` | `PASS` w/ medium campus-dept consistency gap |
| 8 | `invitations` (`§3.5`) | Tier 3 | `Invitation` ([organizations/models.py](../../backend/apps/organizations/models.py#L317)) | All 13 cols match (`TenantCreatedModel`, no `updated_at`) | `uq_invitations_token_hash`, `chk_invitations_status`, `idx_invitations_tenant_email` (`(tenant_id, LOWER(email), status)`). Missing `chk_invitations_expiry` (`expires_at > created_at`) | `fk_invitations_tenant` (`RESTRICT`), composite campus/dept/inviter FKs (`SET NULL (<col>)`), `FORCE RLS`, `auth_lookup_invitation(VARCHAR)` | `PASS` w/ medium expiry/min-length gaps |
| 9 | `institution_relationships` (`§3.6`) | Tier 3 | `InstitutionRelationship` ([organizations/models.py](../../backend/apps/organizations/models.py#L372)) | All 10 cols match (`TenantCreatedModel`, no `updated_at`) | `chk_inst_rel_type`, `chk_inst_rel_status`, `idx_inst_rel_tenant`. Missing self-tenant `<>` check & date-order check | `fk_inst_rel_tenant` (`RESTRICT`), `related_tenant` (`SET NULL`), `FORCE RLS` | `PASS` w/ medium check gaps |
| 10 | `roles` (`§2.4`) | Tier 3 | `Role` ([permissions/models.py](../../backend/apps/permissions/models.py#L72)) | All 11 cols match | `uq_roles_tenant_id_id`, `uq_roles_tenant_slug`, `chk_roles_scope`, `idx_roles_tenant` | `fk_roles_tenant` (`RESTRICT`), `FORCE RLS` | `PASS` *(PG `NOT VERIFIED`)* |
| 11 | `role_permissions` (`§2.5`) | Tier 3 | `RolePermission` ([permissions/models.py](../../backend/apps/permissions/models.py#L111)) | All 5 cols match (`TenantCreatedModel`) | `uq_role_permissions_pair`, `idx_role_permissions_role` | `fk_role_permissions_role` (`CASCADE`), `FORCE RLS`. Missing DB guard preventing `is_platform_only=True` mapping (`FAIL`) | `FAIL` (`platform.*` escalation guard) |
| 12 | `membership_roles` (`§2.6`) | Tier 3 | `MembershipRole` ([permissions/models.py](../../backend/apps/permissions/models.py#L142)) | All 6 cols match at DB layer; model has stray dead annotation `permission_id: uuid.UUID` (`L146`) | `uq_membership_roles_pair`. Index shortened to `idx_memb_roles_membership` (spec: `idx_membership_roles_membership`) due to Django `E034` 30-char limit | `fk_membership_roles_membership` (`CASCADE`), `fk_membership_roles_role` (`RESTRICT`), `fk_membership_roles_assigned_by` (`SET NULL (assigned_by_membership_id)`), `FORCE RLS` | `FAIL` (minor stray attr + E034 name diff) |
| 13 | `membership_permissions` (`§2.7`) | Tier 3 | `MembershipPermission` ([permissions/models.py](../../backend/apps/permissions/models.py#L171)) | All 8 cols match | `uq_membership_permissions_pair`, `chk_membership_perm_effect`. Index shortened to `idx_memb_perm_member` (spec: `idx_membership_permissions_member`) due to Django `E034` | `fk_membership_perms_membership` (`CASCADE`), `granted_by` (`SET NULL`), `FORCE RLS`. Missing DB guard vs `is_platform_only=True` (`FAIL`) | `FAIL` (`platform.*` guard + E034 name diff) |
| 14 | `audit_logs` (`§8.3`) | Tier 3 | `AuditLog` ([audit/models.py](../../backend/apps/audit/models.py#L111)) | All 12 cols match (`TenantCreatedModel`) | 3 composite indexes (`idx_audit_logs_tenant_created`, `idx_audit_logs_resource`, `idx_audit_logs_actor`; spec `DBC §7` uses name `idx_audit_timeline`) | `fk_audit_logs_tenant` (`RESTRICT`), `actor_user` (`SET NULL`), `actor_membership` (`SET NULL`), `REVOKE UPDATE, DELETE FROM labops_app`, `trg_audit_logs_immutable`, `FORCE RLS` | `PASS` *(PG `NOT VERIFIED`; redaction bug in service)* |
| 15 | `platform_audit_logs` (`§8.4`) | Tier 1 Admin | `PlatformAuditLog` ([audit/models.py](../../backend/apps/audit/models.py#L173)) | All 9 cols match | `idx_plat_audit_tenant`, `idx_plat_audit_actor` | `REVOKE ALL FROM labops_app`, `GRANT SELECT, INSERT TO labops_platform_admin`, `trg_platform_audit_logs_immutable` | `PASS` *(PG `NOT VERIFIED`)* |

---

## 4. Tenant Isolation Findings

1. **`PASS` — Transaction-Local Context Binding & Cross-Tenant Nesting Guard ([tenancy.py](../../backend/apps/core/tenancy.py#L35-L65)):** Binds `app.current_tenant_id` using parameterized `SELECT set_config('app.current_tenant_id', %s, true)` inside `transaction.atomic()` (`CONN_MAX_AGE = 0` safe), rejects conflicting nested `tenant_context(tenant_b)` while `tenant_a` is active, and restores previous GUC value when nested inside an outer transaction block (`pytest @django_db`).
2. **`PASS` — Client Header / Query Spoofing Defense ([middleware.py](../../backend/apps/core/middleware.py#L33-L46)):** `ClientTenantHeaderRejectMiddleware` runs early in `MIDDLEWARE`, explicitly resets `request.tenant_id = None` and `request._verified_tenant_id = None`, and ignores `X-Tenant-ID` and `?tenant_id=`.
3. **`PASS` — `TenantScopedManager.get_queryset()` Read Guard ([core/models.py](../../backend/apps/core/models.py#L41-L51)):** Raises `TenantContextMissingError` whenever `active_tenant_id()` is `None` (unless inside `platform_admin_db_context()`).
4. **`FAIL` — `TenantScopedManager.for_tenant()` & Model `.save()` / `.bulk_create()` Fail-Open Paths (`H-01`):**
   - `for_tenant(tenant_id)` (`core/models.py:53-61` and `audit/models.py:58-67`) only raises if `bound is not None and bound != validated`. If `active_tenant_id()` is `None`, callers can still query/filter/update via `.for_tenant(other_id)` without entering `tenant_context()` (PG RLS blocks rows at runtime, but ORM fails open in Python and tests).
   - `TenantCreatedModel` / `TenantScopedModel` do not override `save()` or manager `bulk_create()`. Instantiating `Campus(tenant_id=tenant_b, ...).save()` outside `tenant_context()`, or with `tenant_b` while inside `tenant_context(tenant_a)`, sends the SQL `INSERT` to PostgreSQL instead of failing closed in the Python ORM layer.
5. **`FAIL` — `platform_admin_db_context()` Disables Python Tenant Guard While Routing Tier 3 Queries to `labops_app` (`H-02`):**
   - When `active_tenant_id() is None` and `is_platform_admin_db_context()` is `True`, `get_queryset()` (`core/models.py:45-46`) returns unfiltered `qs` using `self._db` (`"default"` -> `labops_app` where `app.current_tenant_id` is unset -> `0` rows silently in PG), bypassing fail-closed errors in Python tests. Conversely, `unscoped_for_admin()` (`core/models.py:63-69`) routes to `"platform_admin"` (`labops_platform_admin`), which has **no** `GRANT SELECT` and **no** permissive RLS policy on Tier 3 tables (`campuses`, `departments`, `memberships`, `audit_logs`), contradicting `ADR-005`/`MULTI_TENANCY_SPECIFICATION.md §18`.
6. **`FAIL` — `TenantContextMiddleware` Runs Before DRF Authentication & Accepts Public `request.tenant_id` (`H-03`):**
   - In [base.py](../../backend/config/settings/base.py#L83-L86), `TenantContextMiddleware` executes in Django's middleware phase **before** DRF `APIView.dispatch()` runs `DEFAULT_AUTHENTICATION_CLASSES`. In `PHASE-2`, cookie-based JWT DRF views will hit views with `request.tenant_id == None` unless middleware performs JWT resolution or DRF auth/views enter `tenant_context()`. Additionally, reading `request.tenant_id` as fallback at [middleware.py#L58](../../backend/apps/core/middleware.py#L58) depends on `ClientTenantHeaderRejectMiddleware` always remaining ahead of it in settings.
7. **`NOT VERIFIED` / `BLOCKED` — Real PostgreSQL 16 Cross-Tenant Query, Write & Pooled Session Isolation:** Actual `SET LOCAL` rollback/commit behavior under PgBouncer and `FORCE RLS` enforcement across all 11 RLS-enabled tables could not be executed locally without PostgreSQL 16.

---

## 5. PostgreSQL Security Findings

1. **`PASS` — Non-Superuser, Non-Bypass Runtime Role (`01-init-roles-and-extensions.sql`):** [01-init-roles-and-extensions.sql](../../infra/postgres/init/01-init-roles-and-extensions.sql#L11-L45) configures `labops_app` and `labops_platform_admin` with `NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOREPLICATION`, enforces schema `CREATE` restriction on `public`, and fails init DDL if `rolsuper` or `rolbypassrls` is true. *(Live PG verification `BLOCKED`)*
2. **`PASS` — `PERMISSIVE` + `AS RESTRICTIVE` `FORCE RLS` Composition ([sql_migrations.py](../../backend/apps/core/sql_migrations.py#L47-L93)):** All `10` Tier 3 tables enable `ENABLE` + `FORCE ROW LEVEL SECURITY` with an explicit `PERMISSIVE` policy for `labops_app` paired with `AS RESTRICTIVE` `USING`/`WITH CHECK` matching `NULLIF(current_setting('app.current_tenant_id', true), '')::uuid`. `tenants` enforces `SELECT`-only `FORCE RLS` for `labops_app` (`REVOKE INSERT, UPDATE, DELETE`) and explicit `ALL` policy for `labops_platform_admin`.
3. **`PASS` — `SECURITY DEFINER` Function Hardening ([organizations/0002](../../backend/apps/organizations/migrations/0002_hierarchy_constraints_and_rls.py#L41-L113)):** `auth_get_user_memberships(UUID)` and `auth_lookup_invitation(VARCHAR)` pin `SET search_path = public, pg_temp`, transfer `OWNER TO labops_migrator`, execute `REVOKE ALL ... FROM PUBLIC`, `GRANT EXECUTE ... TO labops_app`, and pair with `FOR SELECT TO labops_migrator` policies on `tenants`, `memberships`, and `invitations` so `FORCE RLS` on the table owner does not break pre-tenant login discovery.
4. **`PASS` — Append-Only Triggers & Role Grants ([audit/0002](../../backend/apps/audit/migrations/0002_audit_constraints_rls_and_triggers.py#L55-L102)):** `REVOKE UPDATE, DELETE ON audit_logs FROM labops_app` + `trg_audit_logs_immutable`; `REVOKE ALL ON platform_audit_logs FROM labops_app` + `GRANT SELECT, INSERT ... TO labops_platform_admin` + `trg_platform_audit_logs_immutable`.
5. **`FAIL` — `role_permissions` & `membership_permissions` Permit `is_platform_only=True` Rows at DB Layer (`H-04`):** Neither schema constraints nor DB triggers stop a tenant role or membership override from binding a `platform.*` permission row. Phase-2 RBAC validation must reject this in services, and a DB `BEFORE INSERT OR UPDATE` trigger or composite FK `(permission_id, is_platform_only=false)` should enforce it in SQL.
6. **`FAIL` — Reverse SQL Missing `REVOKE SELECT ON tenants FROM labops_platform_admin` (`H-05`):** [organizations/0002#L30-L39](../../backend/apps/organizations/migrations/0002_hierarchy_constraints_and_rls.py#L30-L39) leaves `SELECT` granted on `tenants` after rollback.
7. **`FAIL` — `audit/0002` Implicit Owner on `prevent_immutable_mutation()` (`M-07`):** [audit/0002#L14-L23](../../backend/apps/audit/migrations/0002_audit_constraints_rls_and_triggers.py#L14-L23) re-declares `CREATE OR REPLACE FUNCTION prevent_immutable_mutation()` without an explicit `ALTER FUNCTION ... OWNER TO labops_migrator;` statement (safe only while `LABOPS_MIGRATION_JOB=true` enforces `labops_migrator`).
8. **`NOT VERIFIED` / `BLOCKED` — Live `UPDATE`/`DELETE` RLS, `platform_audit_logs` Denial, Triggers & Functions:** All PG 16 runtime checks in [test_postgres_rls.py](../../backend/tests/test_postgres_rls.py) remain `BLOCKED` locally.

---

## 6. Authentication and Authorization Findings

1. **`PASS` — Custom `User` Identity & Password Storage ([accounts/models.py](../../backend/apps/accounts/models.py#L75-L173)):** `AUTH_USER_MODEL = "accounts.User"`, `Argon2PasswordHasher` primary / `PBKDF2PasswordHasher` fallback ([base.py#L155-L158](../../backend/config/settings/base.py#L155-L158)), `AUTH_PASSWORD_VALIDATORS` min length `10`, `uq_users_email_lower`, and exact `password_hash` / `last_login_at` schema columns.
2. **`PASS` — Session Families & Pre-Tenant Discovery ([accounts/models.py#L175-L242)):** `UserSession` tracks `token_family_id`, unique `refresh_token_hash`, `chk_user_sessions_expiry`, and `fk_user_sessions_active_tenant` (`ON DELETE SET NULL`), while `auth_get_user_memberships` filters out `TERMINATED` tenants and non-`ACTIVE`/`INVITED` memberships.
3. **`PASS` — Client Tenant Switching Defense:** `ClientTenantHeaderRejectMiddleware` neutralizes spoofed `X-Tenant-ID` / `?tenant_id=` inputs prior to request handling.
4. **`FAIL` — `MembershipRole` Stray `permission_id` Annotation (`M-02`):** [permissions/models.py#L146](../../backend/apps/permissions/models.py#L146) contains a dead `permission_id: uuid.UUID` type hint with no matching column/FK.
5. **`FAIL` — Direct `User.save()` / QuerySet `.update()` Skips Email Normalization (`M-03`):** `UserManager.normalize_email()` lowercases cleanly on `create_user()`, whereas direct `User(email="Upper@X.com").save()` skips normalization.
6. **`PASS` w/ Phase-2 Validation Dependency — JSONB Role/Scope Arrays:** `Membership.scoped_campus_ids`, `Membership.scoped_department_ids`, and `Invitation.intended_role_ids` cannot use SQL FKs as `JSONB` arrays; Phase-2/3 services must assert every element UUID belongs to `tenant_id`.
7. **`FAIL` (Hardening Gap) — `auth_lookup_invitation` Unbounded Input Length (`M-04`):** [organizations/0002#L74-L108](../../backend/apps/organizations/migrations/0002_hierarchy_constraints_and_rls.py#L74-L108) returns cross-tenant invite PII (`email`, `full_name`) matching exact `p_token_hash` without requiring `length(p_token_hash) = 64` or filtering out `TERMINATED` tenants.

---

## 7. Migration Findings

1. **`PASS` — Acyclic Graph & Zero Drift Offline Verification:** `MigrationLoader` verifies a clean single-leaf graph per Phase-1 app (`accounts`, `audit`, `organizations`, `permissions`) without cross-app circular dependencies (`migrations` split `0001_initial` table creation from `0002` cross-app FKs/RLS); `makemigrations --check --dry-run` reports `No changes detected`.
2. **`PASS` — All Operations Declare Reversibility Offline:** [test_migrations_and_sql.py](../../backend/tests/test_migrations_and_sql.py) confirms every Phase-1 operation declares `reversible = True` and non-empty `reverse_sql` across all `RunSQL` operations (`audit/0002` intentionally uses `RunSQL.noop` on shared function creation so downstream triggers are preserved).
3. **`FAIL` — Missing `REVOKE SELECT` in `tenants` Reverse SQL (`H-05`):** [organizations/0002#L30-L39](../../backend/apps/organizations/migrations/0002_hierarchy_constraints_and_rls.py#L30-L39) fails to reverse `GRANT SELECT ON tenants TO labops_platform_admin`.
4. **`PASS` (Documented Exception) — Django `models.E034` Index Naming Length Deviations (`M-05`):** `idx_memb_roles_membership` (`25` chars vs. DD `§2.6` `idx_membership_roles_membership` `31` chars), `idx_memb_perm_member` (`20` chars vs. DD `§2.7` `idx_membership_permissions_member` `33` chars), and `idx_audit_logs_tenant_created` (vs. `DATABASE_CONSTRAINTS.md §7` `idx_audit_timeline`).
5. **`FAIL` (Minor Missing Checks) — `M-01` & `M-04`:** Missing `chk_invitations_expiry` (`expires_at > created_at`), `institution_relationships` self-link/date-order `CHECK`s, and `memberships` same-campus department composite FK `(tenant_id, primary_campus_id, primary_department_id)` where both are populated.
6. **`BLOCKED` / `NOT VERIFIED` — Live `migrate` & `migrate zero` Execution:** Cannot be verified without a PostgreSQL 16 instance (`postgres:16-alpine` in CI or hosted PG 16).

---

## 8. Audit Logging Findings

1. **`PASS` — Application-Layer Append-Only Enforcement ([audit/models.py](../../backend/apps/audit/models.py#L25-L226)):** `AuditLog` and `PlatformAuditLog` block non-creation `save()`, instance `delete()`, `QuerySet.update()`/`.delete()`, and `Manager.update()`/`.delete()` with `AppendOnlyViolationError`.
2. **`PASS` — Tenant/Platform Separation & Actor Metadata ([audit/services.py](../../backend/apps/audit/services.py#L34-L150)):** `AuditService.log_tenant_event()` enforces `active_tenant_id() == tenant_id`; `AuditService.log_platform_event()` requires `is_platform_admin_db_context()` and a non-empty `reason`; both populate truncated `request_id`, `user_agent`, `actor_user_id`, and automatic UTC `created_at`.
3. **`FAIL` — Sensitive-Key Redaction Bypass (`C-01`):**
   - `SENSITIVE_KEY_TOKENS` in [logging.py#L16-L26](../../backend/apps/core/logging.py#L16-L26) contains `("password", "token", "cookie", "secret", "mfa_", "authorization", "csrf", "private_key", "dsn")`.
   - Common credential/PII keys **`api_key`**, **`signing_key`**, **`otp`**, **`totp`**, **`recovery_code`**, **`backup_code`**, **`bearer`**, **`session_id`**, and **`session_key`** do **not** match any token. Indeed, [test_postgres_rls.py#L323](../../backend/tests/test_postgres_rls.py#L323) calls `AuditService.log_platform_event(..., metadata={"api_key": "secret-leak"})`, which currently leaves `"secret-leak"` unredacted.
   - Calling `AuditLog.objects.create(tenant_id=..., changes={"password": "raw"})` directly bypasses `AuditService` redaction completely, and `SensitiveDataRedactionFilter` ([logging.py#L86-L94](../../backend/apps/core/logging.py#L86-L94)) only scrubs `record.extra_data` when a `dict`, leaving formatted `record.msg` / `record.args` unscrubbed.
4. **`FAIL` — Unhandled `ValueError` on Proxy IP Headers (`M-06`):** `_normalize_ip()` ([audit/services.py#L15-L22](../../backend/apps/audit/services.py#L15-L22)) passes `ip_address` straight to `ipaddress.ip_address()` — a malformed or multi-hop `X-Forwarded-For` string raises `ValueError` and could abort an audited mutation.
5. **`NOT VERIFIED` — PostgreSQL 16 `prevent_immutable_mutation()` Triggers & Revoked Table Privileges:** Trigger behavior on `audit_logs` and `platform_audit_logs` awaits live PG 16 execution.

---

## 9. Automated Verification Results (`2026-11-28`)

### 9.1 Locally Executed Checks
| Check Command | Scope | Outcome | Observed Result |
|---|---|---|---|
| `ruff format --check .` | Backend Python formatting | `PASS` | `82 files already formatted` |
| `ruff check .` | Backend lint & Django rules | `PASS` | `All checks passed!` |
| `mypy config apps` | Strict static typing | `PASS` | `Success: no issues found in 73 source files` |
| `lint-imports` | Acyclic Layer 4→0 DAG | `PASS` | `5 kept, 0 broken` (`61` files, `27` dependencies) |
| `bandit -r config apps -c pyproject.toml` | Backend SAST scan | `PASS` | `0` issues across `3,837` lines (`0` skips) |
| `pip-audit --local --progress-spinner off` | Python dependency CVEs | `PASS` | `No known vulnerabilities found` |
| `python manage.py check` | Django system checks | `PASS` | `0 issues (1 silenced)` (`auth.E003` documented for `uq_users_email_lower`) |
| `python manage.py makemigrations --check --dry-run` | Offline migration drift | `PASS` *(offline)* | `No changes detected` *(PG connection timed out cleanly)* |
| `python manage.py spectacular --validate --fail-on-warn` | OpenAPI v1 schema validity | `PASS` | Exit `0` |
| `pytest -m "not postgres_rls" --cov=apps` | Offline unit & SQL tests | `PASS` *(partial)* | `32 passed, 2 deselected` in `2.13s`; **`91%`** overall coverage (`1,034` stmts, `95` miss) |
| Frontend (`format:check`, `lint`, `typecheck`, `vitest`, `next build`) | Web app & UI harness | `PASS` | Prettier/ESLint/TSC clean; Vitest `6/6` passed (`2` files); Next.js `16.4.6` Turbopack build clean |

### 9.2 Coverage Gaps & Unexecuted PostgreSQL Tests
- **`BLOCKED` / `NOT VERIFIED` — PostgreSQL 16 Suite (`pytest --collect-only -m postgres_rls`):** `2/34` tests collected (`test_postgres_btree_gist_extension_and_non_bypassrls_role`, `test_rls_enforces_strict_tenant_isolation_across_phase1_tables`). Both require live PG 16.
- **Missing PG 16 / Unit Test Coverage Identified:**
  1. No PG 16 test yet verifies cross-tenant **`UPDATE` / `DELETE`** statements (`0` rows affected under `USING`/`WITH CHECK`).
  2. No PG 16 test verifies **sequential PgBouncer connection reuse** (`TENANT_A -> COMMIT -> TENANT_B -> COMMIT -> UNBOUND`) checking zero GUC bleed (`PRC-03-03`).
  3. Composite FK negative tests cover `departments -> campuses` and `membership_roles -> roles`, omitting `departments.head_membership`, `memberships.primary_campus`/`primary_department`, `invitations.*`, `role_permissions.role`, `membership_roles.membership`/`assigned_by`, `membership_permissions.*`, and `audit_logs.actor_membership`.
  4. `auth_get_user_memberships` exclusion of `TERMINATED` tenants and `SUSPENDED`/`REVOKED` memberships is untested.
  5. `migrate zero` full rollback + re-migrate test is missing from CI/integration verification.
  6. `apps/core/env_validation.py` sits at `69%` coverage (Sentry event scrubber untested); `apps/audit/models.py` at `82%` and `apps/core/models.py` at `86%`.

---

## 10. Critical Defects
1. **`C-01` — Incomplete Secret Redaction Allowlist (`logging.py` & `AuditService`):** `SENSITIVE_KEY_TOKENS` omits `api_key`, `signing_key`, `otp`, `totp`, `recovery_code`, `backup_code`, `bearer`, and `session_id` (actively unredacted in `test_postgres_rls.py:323` `{"api_key": "secret-leak"}`), while direct `AuditLog.objects.create()` bypasses `AuditService` redaction entirely.

---

## 11. High-Priority Defects
1. **`H-01` — `TenantScopedManager.for_tenant()` & Model `.save()` / `.bulk_create()` Bypass Python Tenant Context Fail-Closed Checks:** `for_tenant()` permits queries when `active_tenant_id()` is `None`, and model `save()`/`bulk_create()` do not enforce `tenant_id == active_tenant_id()` in Python before hitting SQL.
2. **`H-02` — `platform_admin_db_context()` Disables Python Tenant Guard on `"default"` Alias & `unscoped_for_admin()` Lacks PG Grants:** Inside `platform_admin_db_context()`, Tier 3 `.objects.all()` drops `TenantContextMissingError` while querying `"default"` (`labops_app` -> `0` rows), whereas `unscoped_for_admin()` hits `labops_platform_admin` without Tier 3 SQL grants/policies.
3. **`H-03` — `TenantContextMiddleware` Executes Prior to DRF Authentication & Accepts Public `request.tenant_id`:** Unaddressed before Phase 2 auth endpoints, cookie-JWT DRF views will run outside `TenantContextMiddleware`'s `tenant_context()`.
4. **`H-04` — Missing DB Defense Blocking `is_platform_only=True` Permissions Inside Tenant Roles/Overrides:** `role_permissions` and `membership_permissions` can reference `platform.*` permissions at SQL/ORM level.
5. **`H-05` — Incomplete Reverse Grant Cleanup on `tenants` (`organizations/0002`):** `_TENANTS_RLS_REVERSE_SQL` omits `REVOKE SELECT ON tenants FROM labops_platform_admin;`.

---

## 12. Medium-Priority Improvements
1. **`M-01` — Same-Campus Department Consistency on `Membership`:** Enforce campus-department alignment `(tenant_id, primary_campus_id, primary_department_id)` when both are non-null.
2. **`M-02` — Dead Annotation in `MembershipRole`:** Remove stray `permission_id: uuid.UUID` at [permissions/models.py#L146](../../backend/apps/permissions/models.py#L146).
3. **`M-03` — `User` Email Normalization in `save()` / `clean()`:** Enforce lowercased stripped `email` on direct `User.save()` in addition to `UserManager.normalize_email()`.
4. **`M-04` — Missing `CHECK` & Function Input Guards:** Add `chk_invitations_expiry` (`expires_at > created_at`), `institution_relationships` non-self (`related_tenant_id IS NULL OR related_tenant_id <> tenant_id`) and date-order checks, plus `length(p_token_hash) = 64` & `t.status <> 'TERMINATED'` check in `auth_lookup_invitation`.
5. **`M-05` — Documentation Index Naming Sync:** Reconcile `idx_memb_roles_membership`, `idx_memb_perm_member`, and `idx_audit_logs_tenant_created` explicitly in `DATA_DICTIONARY.md` / `DATABASE_CONSTRAINTS.md` (due to Django `models.E034`).
6. **`M-06` — Resilient IP Normalization & `tenancy.py` Cleanup Guard:** Make `AuditService._normalize_ip()` handle/reject comma-separated proxy chains gracefully without aborting mutations; guard `tenancy.py` `finally` GUC reset against secondary DB disconnect exceptions; scrub `record.msg`/`args` patterns if interpolated.
7. **`M-07` — Explicit Trigger Function Ownership & Expanded PG Tests:** Ensure `ALTER FUNCTION prevent_immutable_mutation() OWNER TO labops_migrator;` in `audit/0002` and add PgBouncer reuse, `UPDATE`/`DELETE` RLS, `TERMINATED` exclusion, all composite FKs, and `migrate zero` tests.

---

## 13. PostgreSQL Runtime Verification Blockers

Per Product Owner Dockerless policy, local Docker, PostgreSQL 16, and Redis are unavailable on this workstation. Consequently, the following mandatory `PHASE-1` exit gates remain **`BLOCKED` / `NOT VERIFIED`**:
1. Execution of `infra/postgres/init/01-init-roles-and-extensions.sql` (`btree_gist`, `pgcrypto`, `labops_app NOBYPASSRLS`, `labops_migrator`, `labops_platform_admin`).
2. `LABOPS_MIGRATION_JOB=true python manage.py migrate --noinput` (and reverse `migrate zero` spot-check) as `labops_migrator`.
3. `pytest -m postgres_rls` (`test_postgres_rls.py`) executing real `FORCE ROW LEVEL SECURITY` (`SELECT`, `INSERT`, `UPDATE`, `DELETE`), composite FKs, `prevent_immutable_mutation()` triggers, `REVOKE` denials, `SECURITY DEFINER` helpers, and PgBouncer transaction-mode connection reuse.
4. Redis connectivity + `python manage.py runserver` `/health/ready/` and full-stack Playwright `e2e-smoke` in [ci.yml](../../.github/workflows/ci.yml).

---

## 14. Remediation Plan

### Mandatory Before `PHASE-2` Authorization (Blocking Fixes)
1. **Expand Redaction & Enforce Model-Level Scrubbing (`C-01`):** Extend `SENSITIVE_KEY_TOKENS` (`api_key`, `signing_key`, `otp`, `totp`, `recovery`, `backup_code`, `bearer`, `session_id`, `session_key`), move/mirror redaction inside `AuditLog.save()` / `PlatformAuditLog.save()` as defense-in-depth, and add `test_postgres_rls.py` assertion verifying `"api_key"` is persisted as `"[REDACTED]"`.
2. **Harden ORM Fail-Closed Enforcement (`H-01`, `H-02`):** Require active `tenant_context()` inside `TenantScopedManager.for_tenant()` (or introduce an explicit service-only helper), validate `active_tenant_id() == self.tenant_id` in `TenantCreatedModel.save()`, and remove Tier 3 `unscoped_for_admin()` / `platform_admin_db_context()` fallthrough on `TenantScopedManager` unless explicitly routed and granted per ADR.
3. **Define Middleware + DRF Auth Boundary (`H-03`):** Document and implement either pre-view JWT/cookie resolution middleware before `TenantContextMiddleware` or a mandatory `TenantAPIView` / DRF auth hook entering `tenant_context()`, and gate `TenantContextMiddleware` to trust only server-signed `_verified_tenant_id`.
4. **Block `is_platform_only` Tenant Role Mapping (`H-04`) & Fix Reverse SQL (`H-05`):** Add PostgreSQL validation trigger (or constraint) on `role_permissions` and `membership_permissions` blocking `is_platform_only = true` permissions; add `REVOKE SELECT ON tenants FROM labops_platform_admin;` to `_TENANTS_RLS_REVERSE_SQL`.
5. **Apply Cleanups & Missing PG 16 Tests (`M-02`, `M-03`, `M-06`, `M-07`) & Run CI Stage 6–8 (`Approach B`):** Add `UPDATE`/`DELETE` RLS, PgBouncer sequential-reuse, full composite FK, `TERMINATED` exclusion, and `migrate zero` checks, then execute [ci.yml](../../.github/workflows/ci.yml) on PostgreSQL 16 + Redis (or isolated managed PG 16 after `GOV-026`) and attach passing CI logs.

### Early `PHASE-2` / Non-Blocking Hardening
- Add `M-01` (same-campus membership FK), `M-04` (`chk_invitations_expiry`, `institution_relationships` checks, `auth_lookup_invitation` hash-length/status guard), `M-05` (dictionary index-name note sync), and expand unit tests for `env_validation.py` Sentry scrubbing (`>= 85%` per-module target).

---

## 15. Final `PHASE-2` Readiness Recommendation

**Recommendation: `HOLD` — Do NOT start `PHASE-2`.**  
Phase-1 offline deliverables are structurally well-engineered (`32/32` offline unit checks passing, `91%` coverage, `0` lint/mypy/bandit/import-linter issues), **but two gates block `PHASE-2` entry**:
1. Remediating the code-level security defects (`C-01`, `H-01`–`H-05`) identified above.
2. Executing live PostgreSQL 16 migrations and the expanded `test_postgres_rls.py` isolation suite under `labops_app` (`NOBYPASSRLS`) and `labops_migrator` via GitHub Actions CI (`Approach B`) or an isolated hosted PG 16 instance (`Approach A`) and confirming `0` failures.
