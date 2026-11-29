# LabOps — Phase-1 Pre-CI Repository Readiness Report

**Initial Review Date:** `2026-11-28`  
**Pre-CI Remediation Update:** `2026-11-29` *(see [PHASE_1_PRE_CI_REMEDIATION_REPORT.md](./PHASE_1_PRE_CI_REMEDIATION_REPORT.md))*  
**Stage:** Pre-Push / Pre-CI Gate Review (`PHASE-1` Remediation Complete Locally; `PHASE-2` Not Authorized)  
**Canonical Master PRD Integrity:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) unchanged (`52,623` bytes; clean in `git diff` / `git status`)  
**Push / CI Verdict:** **`GO FOR AUTHORIZED REMOTE PUSH (CI VERIFICATION)`** — All `PRECI-01`–`PRECI-04` blockers resolved cleanly and locally verified (`43 passed, 2 deselected` offline unit tests at `93%` coverage; live PostgreSQL 16 & Redis runtime gates remain **`BLOCKED` / `NOT VERIFIED` locally** until CI runs; **`PHASE-2` remains on `HOLD`** pending green CI).

---

## 1. Executive Summary & Remediation Status (`PRECI-01`–`PRECI-04`)

During pre-CI static tracing of the `PHASE-1` codebase against Django 5.2.19 & PostgreSQL 16 semantics, four findings (`PRECI-01`–`PRECI-04`) were raised and subsequently resolved in the follow-up remediation pass without weakening any security control, weakening any DB constraint/RLS rule, touching migration history, or introducing `PHASE-2` code:

| ID | Severity | Original Issue | Correction Implemented | Files Changed | Regression Tests Added / Updated | Local Status |
|---|---|---|---|---|---|---|
| **`PRECI-01`** | **`CRITICAL` CI Blocker** | Four multi-exception blocks in `test_postgres_rls.py` executed `pytest.raises(...)` inside a shared `tenant_context()` `transaction.atomic()` block without inner savepoints, risking `InFailedSqlTransaction` / `TransactionManagementError` cascades on PG 16 | Wrapped each expected PG failure (`DatabaseError`, `IntegrityError`, `ProgrammingError`) inside a nested `transaction.atomic()` savepoint inside `tenant_context()`, caught outside the savepoint, asserted rollback to savepoint, subsequent usable DB operations, and outer/exit tenant context restoration | [test_postgres_rls.py](../../backend/tests/test_postgres_rls.py), [test_tenancy_and_env.py](../../backend/tests/test_tenancy_and_env.py) | Updated `test_rls_enforces_strict_tenant_isolation_across_phase1_tables` (`postgres_rls`); added `test_preci01_nested_savepoint_rollback_preserves_tenant_context_and_tx` (offline unit) | **Code & Unit `PASS`** *(live PG 16 RLS suite `BLOCKED` / `NOT VERIFIED` locally)* |
| **`PRECI-02`** | **`MEDIUM`** | [test.py](../../backend/config/settings/test.py) hardcoded `LABOPS_VERIFY_DB_ROLE_ON_STARTUP = False`, silently overriding `LABOPS_VERIFY_DB_ROLE_ON_STARTUP="true"` in CI `e2e-smoke` | Replaced hardcoded `False` in `test.py` with `_get_env_bool("LABOPS_VERIFY_DB_ROLE_ON_STARTUP", default=False)` (preserving `False` default for offline tests while enabling runtime role check in `e2e-smoke`); added `assert settings.LABOPS_VERIFY_DB_ROLE_ON_STARTUP is True` in CI `Stage 7b` | [test.py](../../backend/config/settings/test.py), [ci.yml](../../.github/workflows/ci.yml), [test_health_and_errors.py](../../backend/tests/test_health_and_errors.py) | `test_preci02_test_settings_honor_verify_db_role_env_var`, `test_preci02_readiness_probe_rejects_bypassrls_role_when_enabled` | **Offline `PASS`** *(live `e2e-smoke` PG probe `NOT VERIFIED`)* |
| **`PRECI-03`** | **`LOW-MEDIUM`** | [ci.yml](../../.github/workflows/ci.yml) omitted an explicit `permissions:` block | Added top-level `permissions: contents: read` (zero write scopes) and job-level read-only `contents: read` + `pull-requests: read` on `secret-scan` for `gitleaks-action@v2` PR commit inspection | [ci.yml](../../.github/workflows/ci.yml) | Reviewed across all 4 CI jobs (`backend-checks`, `frontend-checks`, `e2e-smoke`, `secret-scan`) | **`PASS` (static YAML audit)** |
| **`PRECI-04`** | **`LOW` Doc Sync** | [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md#L114) cited outdated pre-remediation counts (`32/32`, `91%` coverage) | Updated Phase-1 verification table to cite verified remediation figures (`40` passed, `93%` coverage) plus post-pre-CI offline count (`43 passed, 2 deselected`, `93%` coverage) and distinguish local offline checks from blocked PG 16/Redis gates | [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md) | Automated markdown link check across `docs/**/*.md` (`0` broken links) | **`PASS`** |

---

## 2. Git Repository State

- **Branch & Remote Posture:** On `main` (`HEAD` at `26f4931 docs(phase-0): record Phase-0 runtime verification report and blockers`, preceded by `c7b4b38`), with **no remote configured** (`git remote -v` empty) and **no files committed/staged** (`46` modified/untracked files total after adding [PHASE_1_PRE_CI_REMEDIATION_REPORT.md](./PHASE_1_PRE_CI_REMEDIATION_REPORT.md)).
- **Files Changed Across Pre-CI Remediation (`PRECI-01`–`04`):**
  - Backend: [backend/tests/test_postgres_rls.py](../../backend/tests/test_postgres_rls.py), [backend/tests/test_tenancy_and_env.py](../../backend/tests/test_tenancy_and_env.py), [backend/config/settings/test.py](../../backend/config/settings/test.py), [backend/tests/test_health_and_errors.py](../../backend/tests/test_health_and_errors.py)
  - CI: [.github/workflows/ci.yml](../../.github/workflows/ci.yml)
  - Docs: [IMPLEMENTATION_ROADMAP.md](./IMPLEMENTATION_ROADMAP.md), [PHASE_1_PRE_CI_READINESS_REPORT.md](./PHASE_1_PRE_CI_READINESS_REPORT.md), [PHASE_1_PRE_CI_REMEDIATION_REPORT.md](./PHASE_1_PRE_CI_REMEDIATION_REPORT.md)
- **Ignored & Secret Posture:** Zero `.env` / `.env.local` / `.pem` / `.key` / `.sqlite3` / `.db` files tracked or present on disk beyond `.env.example` templates; zero migration files added or modified (`makemigrations --check --dry-run` reports `No changes detected`).

---

## 3. CI Configuration & Migration Assessment

- **CI Services & Role Separation:** `backend-checks` and `e2e-smoke` run `postgres:16-alpine` + `redis:7-alpine` with health checks, separate Redis `/0` cache vs `/1` Celery broker URLs, `Stage 6` initialization (`01-init-roles-and-extensions.sql`), `Stage 7a` migration forward -> `zero` rollback -> `H-05` `has_table_privilege` assertion -> re-apply under `labops_migrator`, `Stage 7b` runtime `labops_app` role + Redis + OpenAPI checks, `Stage 8` `pytest --reuse-db` (`set_as_test_mirror()` preserves `labops_platform_admin` credentials), least-privilege read-only `permissions`, and `e2e-smoke` Playwright + `/health/ready/` runtime DB role check.
- **Migration Graph:** All `12` Phase-1 migrations across `accounts` (`0001`–`0002`), `organizations` (`0001`–`0004`), `permissions` (`0001`–`0004`), and `audit` (`0001`–`0002`) remain unchanged, conflict-free (`MigrationLoader.detect_conflicts() == {}`), and aligned with `Stage 7a` rollback ordering.

---

## 4. Verification Results (`2026-11-29` Post-Remediation)

### 4.1 Local Offline Checks (`PASS`)
- `ruff format --check .`: **`PASS`** (`89 files already formatted`)
- `ruff check .`: **`PASS`** (`All checks passed!`)
- `mypy config apps`: **`PASS`** (`Success: no issues found in 80 source files`)
- `lint-imports`: **`PASS`** (`Contracts: 5 kept, 0 broken.` across `68` files / `43` dependencies)
- `bandit -r config apps -c pyproject.toml`: **`PASS`** (`No issues identified.` across `4,723` lines, `0` skips)
- `pip-audit --local --progress-spinner off`: **`PASS`** (`No known vulnerabilities found`)
- `python manage.py check`: **`PASS`** (`System check identified no issues (3 silenced).`)
- `python manage.py makemigrations --check --dry-run`: **`PASS`** (`No changes detected`; offline consistency only, PG connection timed out locally)
- `python manage.py spectacular --validate --fail-on-warn`: **`PASS`** (exit `0`)
- `pytest -m "not postgres_rls" --cov=apps --cov-report=term-missing`: **`PASS`** — **`43 passed, 2 deselected in 4.72s`** (`93%` overall statement coverage across `1,377` statements, `95` missed; `health.py` `100%`)
- Frontend (`npm run format:check`, `npx prettier --check "e2e/**/*.ts" next.config.ts`, `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`): **`PASS`** (Prettier clean; ESLint exit `0`; `tsc --noEmit` clean; Vitest `2` files / `6` tests passed; `next build` on Next.js `16.4.6` Turbopack clean)
- Documentation & PRD checks: Master PRD unchanged (`52,623` bytes); markdown link verification pending final re-run after writing this update and [PHASE_1_PRE_CI_REMEDIATION_REPORT.md](./PHASE_1_PRE_CI_REMEDIATION_REPORT.md).

### 4.2 Remaining Blockers (`BLOCKED` / `NOT VERIFIED` Locally)
- **PostgreSQL 16 Live Execution (`pytest --collect-only -m postgres_rls`):** `2` integration test functions (`test_postgres_btree_gist_extension_and_non_bypassrls_role` & `test_rls_enforces_strict_tenant_isolation_across_phase1_tables` in [test_postgres_rls.py](../../backend/tests/test_postgres_rls.py)) remain **`BLOCKED` / `NOT VERIFIED`** locally (no Docker/PG 16/Redis locally).
- **Live Redis, `runserver`, `/health/ready/` E2E Role Probe & Rollback Execution:** `Stage 7a` live `migrate` + `migrate zero -> migrate` + `H-05` `psql` check, `Stage 7b` runtime PG/Redis probe, `Stage 8` PG RLS execution, `e2e-smoke` Playwright suite, and `secret-scan` `gitleaks` remain **`BLOCKED` / `NOT VERIFIED`** until an authorized commit + remote push triggers GitHub Actions CI.
- **Unresolved Governance Approvals ([GOVERNANCE_DECISION_REGISTER.md](./GOVERNANCE_DECISION_REGISTER.md)):** Vendor selection (`GOV-026`), security TTLs/rate limits/proposed `.view` permissions (`GOV-015`–`GOV-018`), commercial limits/GST (`GOV-003`, `006`–`008`), and legal pack (`GOV-020`–`025`).

---

## 5. Final Recommendation

- **`GO` for Authorized Remote Push & Phase-1 CI Execution** (once Product Owner authorizes staging/committing the working tree, configuring a remote, and pushing).
- **`HOLD` on Final `PHASE-1` Sign-Off & `PHASE-2` Authorization** until `.github/workflows/ci.yml` executes cleanly with `0` failures across PostgreSQL 16, Redis, and Playwright E2E gates.
