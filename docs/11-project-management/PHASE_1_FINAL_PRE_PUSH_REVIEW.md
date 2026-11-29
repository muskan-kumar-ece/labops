# LabOps — Phase-1 Final Independent Pre-Push Review Report

**Review Date:** `2026-11-29`  
**Reviewer Posture:** Independent Pre-Staging / Pre-Push Code, Security, Migration & Git Review *(zero application/test/CI code modified during this review; zero staging/commit/remote/push/deploy/Phase-2 actions)*  
**Baseline Documents Audited:** [PHASE_1_PRE_CI_READINESS_REPORT.md](./PHASE_1_PRE_CI_READINESS_REPORT.md) | [PHASE_1_PRE_CI_REMEDIATION_REPORT.md](./PHASE_1_PRE_CI_REMEDIATION_REPORT.md) | [PHASE_1_REMEDIATION_REPORT.md](./PHASE_1_REMEDIATION_REPORT.md) | [PHASE_1_ARCHITECTURE_SECURITY_AUDIT.md](./PHASE_1_ARCHITECTURE_SECURITY_AUDIT.md) | [GOVERNANCE_DECISION_REGISTER.md](./GOVERNANCE_DECISION_REGISTER.md)  
**Canonical Master PRD Integrity (Independently Verified):** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) is **byte-for-byte unchanged** (`52,623` bytes on disk; `SHA-256 E1E42ACE48537281A15A95CDB0BC2067B063673E3FC3628EFE852A2C87F0E1C1`; `git hash-object` == `git rev-parse HEAD:docs/labops-master-prd-architecture.md` == `7df575b22fc20a71c8c03849052feeb9c8b526d9`).

---

## 1. Executive Verdict

### **`GO` — Authorized for Staging, Commit & Remote Push to Execute Phase-1 CI Verification**
### **`HOLD` — Do NOT Authorize or Begin `PHASE-2`**

**Rationale Supported by Independent Inspection:**
1. All `PRECI-01`–`PRECI-04` defects identified prior to push are genuinely fixed in code, tests, CI workflow YAML, and roadmap docs without weakening PostgreSQL `FORCE RLS`, composite foreign keys, triggers, or ORM fail-closed tenancy guards.
2. Git working tree contains zero unintended Phase-2 endpoints/models, zero committed `.env` files, zero real secrets (`0` non-test credential matches across `146` non-doc source files), zero migration conflicts, and an unmodified Master PRD (`52,623` bytes).
3. One non-blocking arithmetic discrepancy was found during Git working-tree reconciliation ([PHASE_1_PRE_CI_READINESS_REPORT.md](./PHASE_1_PRE_CI_READINESS_REPORT.md) line `26` cites `46` uncommitted files instead of the actual **`48`** prior to this review report, **`49`** including this report); this does not affect code or CI correctness.
4. All live **PostgreSQL 16** and **Redis** runtime checks remain **`BLOCKED` / `NOT VERIFIED` locally** under the Dockerless workstation policy and require execution inside GitHub Actions CI before `PHASE-1` sign-off or `PHASE-2` authorization.

---

## 2. Evidence Provenance Matrix (Independent Inspection vs. Prior Reports)

| Verification Area | Source of Evidence | Verdict |
|---|---|---|
| Git branch, remote (`none`), `14` tracked diffs, `34` pre-existing untracked files (`48` total; `49` incl. this report) | **Independently inspected directly** (`git status -u --short`, `git diff`, file reads) | `VERIFIED` *(count reconciliation mismatch logged below)* |
| Full read of all `14` tracked diffs & all `34` untracked code, migration, test & doc files (`accounts`, `audit`, `core`, `organizations`, `permissions`, `config`, `tests`, `docs`) | **Independently inspected directly** | `VERIFIED` |
| `PRECI-01` savepoint isolation, RLS preservation, `PRECI-02` env -> `test.py` -> `/health/ready/` trace & `SETTINGS_ISOLATION_OK`, `PRECI-03` CI `permissions`, `PRECI-04` roadmap sync | **Independently inspected & traced directly** (`django` inspect, `SETTINGS_ISOLATION_OK` check, file reads) | `VERIFIED` |
| Migration conflict check (`MigrationLoader.detect_conflicts() == {}`), forward plans, reversible SQL & `Phase-2` empty-stub scan | **Independently executed directly** in Python & PowerShell | `VERIFIED` *(offline)* |
| Source secret regex scan (`146` files across `.github`, `infra`, `scripts`, `backend`, `frontend`) & `.env` template check | **Independently executed directly** (`0` real secrets; `2` synthetic test matches in `test_audit_and_middleware.py`) | `VERIFIED` |
| Master PRD byte size (`52,623` bytes) & Git blob hash (`7df575b22fc20a71c8c03849052feeb9c8b526d9`) vs `HEAD` | **Independently executed directly** | `VERIFIED` |
| Markdown link integrity across all `51` docs (`docs/**/*.md`) | **Independently verified directly** | `VERIFIED` (`0` broken links) |
| Offline static/unit checks (`ruff`, `mypy`, `lint-imports`, `bandit`, `pip-audit`, `manage.py check/makemigrations/spectacular`, `43` unit tests `93%` cov, Prettier/ESLint/TSC/Vitest `6/6`/`next build`) | **Prior remediation report & tool output** (`2026-11-29`, executed after final code/CI edit; zero code/CI files touched since) | `CARRIED FORWARD` (`PASS`) |
| Live PostgreSQL 16 (`01-init-roles-and-extensions.sql`, `migrate`, `migrate zero -> migrate`, `test_postgres_rls.py` `2/2`, `FORCE RLS`, triggers) & live Redis / Playwright `e2e-smoke` | **Not executed** (Docker/PG/Redis excluded locally; repo local-only) | **`BLOCKED` / `NOT VERIFIED`** |

---

## 3. Independent Verification of `PRECI-01` Through `PRECI-04`

### `PRECI-01` — PostgreSQL Savepoint Isolation & RLS Integrity (`VERIFIED`)
- **Independently Inspected Files:** [test_postgres_rls.py](../../backend/tests/test_postgres_rls.py) (`L345–575`), [test_tenancy_and_env.py](../../backend/tests/test_tenancy_and_env.py) (`L317–409`), [tenancy.py](../../backend/apps/core/tenancy.py) (`L36–71`), [db_routers.py](../../backend/config/db_routers.py).
- **Verified Behavior:**
  - All `4` multi-exception `tenant_context(tenant_a.id)` blocks (`campuses` RLS `INSERT`, `9` composite FK / `M-01` / `M-04` creates, `audit_logs` `UPDATE`/`DELETE`, `Invitation` expiry / `InstitutionRelationship` self-loop) plus both `H-04` raw SQL trigger blocks (`role_permissions` & `membership_permissions`) wrap each expected DB failure in its own nested `with pytest.raises(...), transaction.atomic():` savepoint inside `tenant_context(tenant_a.id)`.
  - Each `pytest.raises(...)` executes **outside** the inner `transaction.atomic()`, so Django's `Atomic.__exit__` issues `ROLLBACK TO SAVEPOINT` cleanly before Python catches the exception.
  - Subsequent valid queries and writes inside the same outer `tenant_context(tenant_a.id)` (`UPDATE`/`DELETE` `rowcount == 0`, `Campus.objects.create(..., code="SOUTH")`, `AuditLog.objects.filter(...)`, `InstitutionRelationship.objects.create(...)`) plus explicit `not Campus.objects.filter(code="SPOOF").exists()`, `not Department.objects.filter(code__in=["XBAD", "XHOD"]).exists()`, `SELECT current_setting('app.current_tenant_id', true)`, `active_tenant_id() == tenant_a.id`, and post-exit `active_tenant_id() is None` are all present cleanly.
  - Control-plane `connections["platform_admin"]` assertions (`L502–525`) sit inside `platform_admin_db_context()` (which only toggles a `ContextVar` without opening `transaction.atomic()`), keeping autocommit clean across consecutive `DatabaseError` checks.
  - Zero RLS policies, constraints, triggers, or tenancy guards were removed or weakened.
  - Offline regression `test_preci01_nested_savepoint_rollback_preserves_tenant_context_and_tx` in [test_tenancy_and_env.py](../../backend/tests/test_tenancy_and_env.py#L317-L409) exercises genuine `django.db.transaction.Atomic` enter/savepoint-rollback/commit behavior against `tenant_context()`.

### `PRECI-02` — Complete Env -> Settings -> `/health/ready/` Role Verification Trace (`VERIFIED`)
- **Independently Traced Execution Path:**
  1. [ci.yml](../../.github/workflows/ci.yml) sets `LABOPS_VERIFY_DB_ROLE_ON_STARTUP: "true"` alongside `DJANGO_SETTINGS_MODULE: config.settings.test` in both `backend-checks` (`Stage 7b`, `L115`) and `e2e-smoke` (`L203`).
  2. [test.py](../../backend/config/settings/test.py#L6-L32) imports `get_env_bool as _get_env_bool` from [base.py](../../backend/config/settings/base.py) and sets `LABOPS_VERIFY_DB_ROLE_ON_STARTUP = _get_env_bool("LABOPS_VERIFY_DB_ROLE_ON_STARTUP", default=False)`. Offline pytest without the variable defaults safely to `False`; CI/E2E `"true"` evaluates to `True`.
  3. In `e2e-smoke`, `python manage.py runserver 127.0.0.1:8000 --noreload` inherits no `DATABASE_MIGRATOR_USER`, connecting as `labops_app` (`Stage 7b` explicitly asserts `settings.LABOPS_VERIFY_DB_ROLE_ON_STARTUP is True` and executes `assert_non_bypassrls_runtime_role(cur)`).
  4. [urls.py](../../backend/config/urls.py) maps `/health/ready/` to `ReadinessProbeView` ([health.py](../../backend/apps/core/health.py#L49-L105)), which runs `SELECT 1;`, runs `assert_non_bypassrls_runtime_role(cursor)` ([env_validation.py](../../backend/apps/core/env_validation.py#L81-L95)), checks Redis `ping()`, and fails closed with `503 SERVICE_UNAVAILABLE` if `rolsuper` or `rolbypassrls` is `True`.
  5. Independent Python check verified `SETTINGS_ISOLATION_OK` (`importlib.reload(config.settings.test)` inside `test_preci02_test_settings_honor_verify_db_role_env_var` leaves active `django.conf.settings.DATABASES["default"]` and `SECRET_KEY` isolated).

### `PRECI-03` — GitHub Actions Least-Privilege Permissions (`VERIFIED`)
- Top-level `permissions: contents: read` declared cleanly at [ci.yml](../../.github/workflows/ci.yml#L9-L10) (all implicit scopes default to `none`; zero write permissions anywhere).
- `backend-checks`, `frontend-checks`, and `e2e-smoke` inherit strictly `contents: read`; `secret-scan` declares job-level `contents: read` + `pull-requests: read` so `gitleaks/gitleaks-action@v2` can inspect `pull_request` commits cleanly without write tokens.

### `PRECI-04` — Documentation Synchronization (`VERIFIED` w/ Minor Reconciliation Note)
- [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md#L106-L115) accurately records `40` passed / `93%` coverage remediation figures alongside post-pre-CI `43 passed, 2 deselected` / `93%` coverage, links all Phase-1 reports cleanly, and explicitly marks live PostgreSQL 16 & Redis runtime checks as `BLOCKED` / `NOT VERIFIED` locally.
- Note historical timestamp items in older docs: [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md#L15) cites `40` tests (`2026-11-28`), and [DOCUMENTATION_INDEX.md](../00-project-foundation/DOCUMENTATION_INDEX.md#L246) lists up through `PHASE_1_REMEDIATION_REPORT.md` (`48` docs at `2026-11-28`); see Section 7 for the `PHASE_1_PRE_CI_READINESS_REPORT.md` file-count discrepancy (`46` vs `48`).

---

## 4. Security Review & Scope Boundary Findings

1. **Secrets & `.env` Hygiene (`PASS`):**
   - Only [.env.example](../../.env.example), [backend/.env.example](../../backend/.env.example), and [frontend/.env.example](../../frontend/.env.example) exist on disk; [.gitignore](../../.gitignore) blocks `.env`, `.env.*`, `*.pem`, `*.key`, `*.crt`, `*.sqlite3`, and `*.db`.
   - Independent Python secret scan across `146` non-doc text files found `0` cloud keys (`AKIA...`), `0` private key headers, `0` GitHub/Slack tokens, and only `2` intentional synthetic test dummy strings (`'sk_live_999'` inside [test_audit_and_middleware.py](../../backend/tests/test_audit_and_middleware.py#L133) testing `SensitiveDataRedactionFilter` — note `11` total chars lies below Gitleaks' 24+ char Stripe rule).
   - CI credentials are isolated container placeholders (`ci_superuser_password`, `local_dev_*_change_me`, test-generated ephemeral Django/JWT/MFA secrets).
2. **PostgreSQL & ORM Multi-Tenant Isolation (`PASS` in Code/SQL; PG Runtime `NOT VERIFIED`):**
   - Verified `VerifiedSessionTenantMiddleware` -> `ClientTenantHeaderRejectMiddleware` -> sealed `VerifiedRequestTenantContext` -> `TenantContextMiddleware` ordering in [base.py](../../backend/config/settings/base.py#L76-L89) and [auth.py](../../backend/apps/organizations/auth.py).
   - Verified `TenantCreatedModel`/`TenantScopedModel`/`TenantScopedManager` fail closed on `get_queryset()`, `for_tenant()`, `save()`, `delete()`, `bulk_create()`, and `unscoped_for_admin()` ([core/models.py](../../backend/apps/core/models.py)).
   - Verified `AuditLog`/`PlatformAuditLog` enforce `sanitize_audit_payload()` inside model `save()`/`bulk_create()` ([audit/models.py](../../backend/apps/audit/models.py)), append-only guards + PG `REVOKE`/`prevent_immutable_mutation()`, and `RolePermission`/`MembershipPermission` block `is_platform_only=True` at ORM, manager bulk, service, and PG trigger levels ([permissions/models.py](../../backend/apps/permissions/models.py), [permissions/0004](../../backend/apps/permissions/migrations/0004_platform_permission_rbac_triggers.py)).
3. **Strict Phase-1 Scope / Zero `PHASE-2` Leakage (`PASS`):**
   - Confirmed all `12` Phase-2+ modules (`analytics`, `billing`, `documents`, `industryops`, `integrations`, `labops`, `notifications`, `outbox`, `platform_admin`, `reports`, `researchops`, `subscriptions`) contain **only** `__init__.py` and `apps.py` stubs (`0` models, `0` views, `0` migrations).
   - Confirmed [urls.py](../../backend/config/urls.py) mounts strictly `/health/live/`, `/health/ready/`, `/api/v1/schema/`, and `APINotFoundView` (`404` envelope) — zero `/api/v1/auth/*`, `/api/v1/platform/*`, or `/api/v1/organization/*` HTTP endpoints exist yet.

---

## 5. PostgreSQL 16 & Redis CI Workflow Readiness ([ci.yml](../../.github/workflows/ci.yml))

| Stage / Job | Independent Static Assessment | Status |
|---|---|---|
| **Services (`backend-checks` & `e2e-smoke`)** | `postgres:16-alpine` (`labops_ci`, `pg_isready` every 5s × 10) & `redis:7-alpine` (`redis-cli ping`), separated `REDIS_URL` (`/0`) and `CELERY_BROKER_URL` (`/1`) pass `validate_environment()`. | `READY` (config) / **`NOT VERIFIED`** live |
| **`Stage 6` Init Script** | Runs [01-init-roles-and-extensions.sql](../../infra/postgres/init/01-init-roles-and-extensions.sql) on `labops_ci` & `test_labops_ci`; installs `btree_gist` & `pgcrypto`, creates `labops_migrator`, `labops_app` (`NOBYPASSRLS`), `labops_platform_admin` (`NOBYPASSRLS`), schema `public` restrictions, `ALTER DEFAULT PRIVILEGES`, and `prevent_immutable_mutation()`. | `READY` (config) / **`NOT VERIFIED`** live |
| **`Stage 7a` Migration Rollback & Re-Apply** | Runs under `LABOPS_MIGRATION_JOB="true"` (`labops_migrator`): forward `migrate`, full rollback (`audit zero` -> `permissions zero` -> `organizations 0001` -> `H-05` `psql` `has_table_privilege('labops_platform_admin', 'tenants', 'SELECT')` check -> `organizations zero` unwinding `accounts/0002` -> `accounts zero`), clean re-apply, and `test_labops_ci` migration. | `READY` (DAG & SQL) / **`BLOCKED`** live PG |
| **`Stage 7b` Runtime Role, Schema & Redis** | Drops `LABOPS_MIGRATION_JOB`, runs under `labops_app`, validates OpenAPI `--validate --fail-on-warn`, checks `settings.LABOPS_VERIFY_DB_ROLE_ON_STARTUP is True`, verifies `assert_non_bypassrls_runtime_role`, and pings Redis `/0` and `/1`. | `READY` (config) / **`NOT VERIFIED`** live |
| **`Stage 8` Pytest (`--reuse-db`)** | `test_labops_ci` pre-migrated in `Stage 7a`; Django `set_as_test_mirror()` keeps `labops_platform_admin` credentials on `"platform_admin"`; `test_postgres_rls.py` tests isolated with savepoints (`PRECI-01`). *(Per-run `run_tag = generate_uuid7().hex[:8]` keeps `Role` slugs and tenant data isolated cleanly.)* | `READY` / **`BLOCKED`** live PG |
| **`e2e-smoke` & `secret-scan`** | Starts `runserver` (`labops_app`, `LABOPS_VERIFY_DB_ROLE_ON_STARTUP="true"`) + `next start`, requires `curl /health/ready/ \| grep -q '"status":"ready"'` before `npm run test:e2e`, and runs `gitleaks-action@v2` with `contents: read` + `pull-requests: read`. | `READY` (config) / **`NOT VERIFIED`** live |

---

## 6. Migration Graph & Reversibility Review (`12` Migrations / `15` Tables)

- **Independent `MigrationLoader` Result:** `detect_conflicts() == {}`, `1` leaf node per Phase-1 app:
  - `accounts`: `0001_initial` -> `0002_user_session_fk_and_grants` (depends on `accounts/0001`, `organizations/0001`; reverses FK & `REVOKE SELECT ON users FROM labops_platform_admin`).
  - `organizations`: `0001_initial` (depends on `accounts/__first__`) -> `0002_hierarchy_constraints_and_rls` (depends on `organizations/0001`, `accounts/0002`; reverses `_TENANTS_RLS_REVERSE_SQL` incl. `H-05` `REVOKE SELECT, INSERT, UPDATE ON tenants FROM labops_platform_admin;` & drops helpers/FKs/RLS) -> `0003_institutionrelationship_chk_inst_rel_not_self_and_more` (4 `CHECK`s) -> `0004_remediation_campus_dept_fk_and_invite_fn` (adds `fk_memberships_campus_department` `SET NULL (primary_department_id)` + hardened `auth_lookup_invitation` hex64/`TERMINATED` guard; reversible cleanly).
  - `permissions`: `0001_initial` -> `0002_rbac_constraints_and_rls` (depends on `permissions/0001`, `organizations/0002`) -> `0003_rename_idx_memb_perm_member_idx_membership_permissions_member_and_more` (reversible `RenameIndex`) -> `0004_platform_permission_rbac_triggers` (drops triggers + function cleanly on reverse).
  - `audit`: `0001_initial` -> `0002_audit_constraints_rls_and_triggers` (depends on `audit/0001`, `accounts/0002`, `organizations/0002`; sets `OWNER TO labops_migrator`, `REVOKE ALL` / `GRANT SELECT, INSERT` on `platform_audit_logs` cleanly reversed via `REVOKE ALL ON platform_audit_logs FROM labops_platform_admin`, drops triggers/RLS/FKs cleanly).
- Every migration operation declares `reversible = True` offline (`audit/0002` intentionally keeps `RunSQL.noop` on shared `prevent_immutable_mutation()`). Live PG rollback verification awaits `Stage 7a`.

---

## 7. Exact Git Working-Tree Inventory & Report Reconciliation

**Observed via `git status -u --short --branch` (Branch `main`, `HEAD` `26f4931`, no remote):**

- **Modified Tracked Files (`14` Total — `+1,156 / -45`):**
  `.github/workflows/ci.yml`, `backend/apps/core/logging.py`, `backend/apps/core/middleware.py`, `backend/apps/core/models.py`, `backend/apps/core/tenancy.py`, `backend/config/db_routers.py`, `backend/config/settings/base.py`, `backend/config/settings/test.py`, `backend/tests/test_health_and_errors.py`, `backend/tests/test_postgres_rls.py`, `backend/tests/test_tenancy_and_env.py`, `docs/00-project-foundation/DOCUMENTATION_INDEX.md`, `docs/11-project-management/IMPLEMENTATION_ROADMAP.md`, `docs/11-project-management/PRODUCTION_READINESS_CHECKLIST.md`.
- **Untracked Individual Files (`34` Prior to This File; `35` Including This File):**
  - Migrations & package inits (`16`): `accounts/migrations/{__init__,0001_initial,0002_user_session_fk_and_grants}.py`, `audit/migrations/{__init__,0001_initial,0002_audit_constraints_rls_and_triggers}.py`, `organizations/migrations/{__init__,0001_initial,0002_hierarchy_constraints_and_rls,0003_institutionrelationship_chk_inst_rel_not_self_and_more,0004_remediation_campus_dept_fk_and_invite_fn}.py`, `permissions/migrations/{__init__,0001_initial,0002_rbac_constraints_and_rls,0003_rename_idx_memb_perm_member_idx_membership_permissions_member_and_more,0004_platform_permission_rbac_triggers}.py`.
  - Backend source modules (`9`): `accounts/models.py`, `audit/{models,services}.py`, `core/sql_migrations.py`, `organizations/{auth,models,services}.py`, `permissions/{models,services}.py`.
  - Test files (`4`): `backend/tests/{test_audit_and_middleware,test_migrations_and_sql,test_tier1_models,test_tier2_tier3_models}.py`.
  - Project management reports (`6` incl. this report): `PHASE_1_ARCHITECTURE_SECURITY_AUDIT.md`, `PHASE_1_PROGRESS_REPORT.md`, `PHASE_1_REMEDIATION_REPORT.md`, `PHASE_1_PRE_CI_READINESS_REPORT.md`, `PHASE_1_PRE_CI_REMEDIATION_REPORT.md`, **`PHASE_1_FINAL_PRE_PUSH_REVIEW.md`**.
- **Reconciliation Note:**
  - `14` modified + `34` untracked = **`48` files** prior to this report (**`49` total files** including this review report).
  - Discrepancy identified: [PHASE_1_PRE_CI_READINESS_REPORT.md](./PHASE_1_PRE_CI_READINESS_REPORT.md#L26) states `46` total uncommitted files instead of `48` (having named [test.py](../../backend/config/settings/test.py) and [test_health_and_errors.py](../../backend/tests/test_health_and_errors.py) accurately on line `28` while omitting `+2` from the headline sum). Also [DOCUMENTATION_INDEX.md](../00-project-foundation/DOCUMENTATION_INDEX.md#L246) (`48` docs) and [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md#L15) (`40` tests) carry their `2026-11-28` timestamps prior to the `2026-11-29` PRECI reports. None of these block staging, pushing, or CI verification.

---

## 8. Remaining Blockers & Exact Next Actions for Product Owner

### Remaining Unverified / Blocked Gates (All External to Local Workstation)
1. **Live PostgreSQL 16 & Redis CI Execution (`BLOCKED` Locally):** `Stage 6`, `Stage 7a` (`migrate` -> `zero` -> `H-05` -> re-apply), `Stage 7b` (`labops_app` role + Redis `/0` & `/1`), `Stage 8` (`test_postgres_rls.py` `2/2` tests), `e2e-smoke` (`/health/ready/` runtime role probe + Playwright), and `secret-scan` (`gitleaks-action@v2`).
2. **Governance / Specialist Approvals Pending ([GOVERNANCE_DECISION_REGISTER.md](./GOVERNANCE_DECISION_REGISTER.md)):** Vendor procurement (`GOV-026`), security TTLs/rate-limits/proposed `.view` keys (`GOV-015`–`GOV-018`), commercial limits/GST (`GOV-003`, `006`–`008`), and legal pack (`GOV-020`–`025`). *(Note `GOV-015`–`018` block locking `PHASE-2` auth/RBAC defaults, not `PHASE-1` CI verification.)*

### Exact Next Actions Required From Product Owner
1. **Authorize Phase-1 Git Commit & Remote CI Execution:**
   - Approve staging and committing all `49` Phase-1 changes (`14` modified tracked files + `35` untracked files cleanly on `main`; optionally fix the `46` -> `48/49` headline number and index entries in `DOCUMENTATION_INDEX.md` if desired).
   - Provide or authorize configuring the target GitHub remote (`origin`) and pushing `main`.
2. **Wait for `.github/workflows/ci.yml` Completion & Evidence Update:**
   - Verify all 4 CI jobs (`backend-checks`, `frontend-checks`, `e2e-smoke`, `secret-scan`) finish green with `0` failures against live PostgreSQL 16 and Redis.
   - Update [PRODUCTION_READINESS_CHECKLIST.md](./PRODUCTION_READINESS_CHECKLIST.md) (`PRC-02-01`, `PRC-02-03`, `PRC-03-01`, `PRC-03-02`, `PRC-04-01`, `PRC-04-02`) with real CI run evidence before issuing final `PHASE-1` sign-off or `PHASE-2` authorization.
