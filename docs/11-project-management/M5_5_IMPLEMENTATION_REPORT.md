# LabOps Phase 5 — M5.5 Research Funding Allocations & Immutable Expenditure Ledger Implementation Report

**Project:** LabOps (Unified Multi-Tenant SaaS Monorepo)  
**Milestone:** M5.5 — Research Funding Allocations & Immutable Expenditure Ledger (`AC-RES-05`, `US-RES-04`)  
**Branch:** `feat/researchops-m5.5-funding-ledger`  
**Base Commit (`origin/main`):** `e204dca3ab632882bfd4dcbf4f51e815ea18bbd2` *(PR #10 merged `2026-12-11T08:02:30Z`; post-merge CI Run `#138 / 48741318865` green `4/4`)*  
**Date:** 2026-12-11

---

## 1. Stage 1 Architecture Audit & Gap Summary

Before implementing M5.5 endpoints, the baseline at `e204dca3ab632882bfd4dcbf4f51e815ea18bbd2` was audited read-only and recorded in [M5_5_IMPLEMENTATION_PLAN.md](./M5_5_IMPLEMENTATION_PLAN.md):

| Component | Baseline State (`e204dca3`) | M5.5 Action Taken |
|---|---|---|
| **`research_funding` & `funding_transactions` Schema, FKs & `FORCE RLS`** | Already deployed via `0003_researchops_m51_core_tables.py` & `0004_researchops_m51_fks_rls_and_triggers.py` (`BIGINT` paise constraints `>= 0` / `> 0`, `AppendOnlyTenantManager`, composite tenant FKs, Tier-3 `FORCE RLS`, `REVOKE UPDATE, DELETE ON funding_transactions FROM labops_app`, `trg_funding_transactions_immutable`) | **Zero schema defects; zero migrations added.** Preserved `0001`–`0005` untouched (`makemigrations --check --dry-run` clean). |
| **Domain Services (`apps/researchops/services/funding.py`)** | `create_research_funding`, `compute_funding_balance_summary`, `get_funding_balance_summary`, `record_funding_transaction` existed | Reused existing M5.1 functions and added batch balance aggregation (`compute_funding_balances_map` — single `GROUP BY` query preventing N+1), `_resolve_funding_for_scope`, `assert_funding_in_scope`, `list_project_fundings*`, `enrich_project_fundings`, `get_research_funding`, `list_funding_transactions*`, `enrich_funding_transactions`, `require_writable_subscription()`, `BIGINT`/date/reference/terminal-project/blank-filter guards, parent-first `ResearchProject -> ResearchFunding` locking on writes & locked balance reads, and centralized `RESEARCHOPS_FUNDING_STRICT_BUDGET` / `RESEARCHOPS_FUNDING_ENFORCE_CASH_IN_HAND` configuration with non-strict warning surfacing. |
| **DRF API, Serializers, URLs & OpenAPI** | `/members/`, `/guides/`, `/documents/`, `/milestones/` endpoints only | Added `StrictIntegerPaiseField` (rejecting JSON floats/bools/strings/Decimals), `ResearchFunding*` and `FundingTransaction*` serializers, `ProjectFundingListCreateView`, `FundingTransactionListCreateView` (mandatory `Idempotency-Key`, zero `UPDATE`/`DELETE` routes -> `405`), URL routes, `SPECTACULAR_SETTINGS` enum overrides, `backend/schema/openapi-v1.yaml`, and `frontend/lib/api/generated/v1.ts` only. |
| **`API_SPECIFICATION.md §5.2` Reconciliation** | Listed `409` for strict cap exceeded, diverging from M5.1 `ValidationDomainError` (`400`) & existing tests | Preserved `ValidationDomainError` (`400`) on allocation/cash-in-hand/refund limit violations and `InvalidStateTransitionError` (`409`) on `PROPOSED`/`CLOSED`/`EXHAUSTED` states; reconciled `API_SPECIFICATION.md` §1.3 and §5.2 accurately. |

---

## 2. Implemented Funding Allocation & Ledger API Behavior

- **`GET /api/v1/researchops/projects/{project_id}/funding/`** (`researchops.projects.view` or `researchops.funding.manage`):
  - Enforces tenant context, `ScopeResolver` across parent `ResearchProject` (`TENANT`, `CAMPUS`, `DEPARTMENT`, `OWNED_ONLY`), `LabOpsPagination`, and validated query allowlist (`status`, `source_type`, `page`, `page_size`).
  - Batch-computes `disbursed_paise`, `spent_paise`, `remaining_allocated_paise`, and `cash_in_hand_paise` in O(1) SQL queries per page.
- **`POST /api/v1/researchops/projects/{project_id}/funding/`** (`researchops.funding.manage`):
  - Enforces `SubscriptionActiveWriteRequired` + service-layer `require_writable_subscription()`, supports optional `Idempotency-Key`, validates `StrictIntegerPaiseField(min_value=0)` across all 4 `FundingSourceType` values, rejects `CANCELLED`/`REJECTED` parent projects (`409`), logs `AuditService.log_tenant_event("researchops.funding_created")`, and returns `201` with balance summary.
- **`GET /api/v1/researchops/funding/{funding_id}/transactions/`** (`researchops.projects.view` or `researchops.funding.manage`):
  - Enforces tenant isolation (`404` across tenants) and project `ScopeResolver` (`403` out of scope), validates query filters (`transaction_type`, `budget_head`, `date_from`, `date_to`, `page`, `page_size`), and batch-resolves `recorded_by_name` in one `Membership` query.
- **`POST /api/v1/researchops/funding/{funding_id}/transactions/`** (`researchops.funding.manage`):
  - Validates project `ScopeResolver` (`assert_funding_in_scope`) and cross-tenant non-disclosure (`404` / `403`) **before** payload validation and idempotency lookup, eliminating same-tenant replay/`422` oracles on out-of-scope grants (matched by pre-idempotency `get_project_for_scope` on grant creation).
  - Strictly requires a valid `Idempotency-Key` header (`execute_idempotent_operation`: `400` on missing/blank/whitespace/control-char/`>160`, `201` + `X-Idempotent-Replay: true` on identical replay, `422 IDEMPOTENCY_KEY_MISMATCH` on conflicting payload, crash/rollback safety leaving key unpoisoned).
  - Locks parent `ResearchFunding` via `SELECT ... FOR UPDATE`, enforces integer `amount_paise > 0`, integer-paise arithmetic (`DISBURSEMENT`, `EXPENDITURE`, `REFUND`), strict budget (`RESEARCHOPS_FUNDING_STRICT_BUDGET=True` default) / warning mode (`False`), configurable cash-in-hand enforcement (`RESEARCHOPS_FUNDING_ENFORCE_CASH_IN_HAND=False` default), `SANCTIONED -> ACTIVE -> EXHAUSTED` transitions, and `AuditService.log_tenant_event("researchops.funding_transaction_recorded")`.
  - **Lock-Order & Concurrency Remediation (Post-Review Fix):** Previously, `record_funding_transaction()` locked `ResearchFunding` via `SELECT ... FOR UPDATE` while reading its parent `ResearchProject` unlocked, creating a race condition with `transition_research_project_status()` (`IN_PROGRESS -> CANCELLED` / `REJECTED`) and an AB-BA lock-order risk. `_resolve_funding_for_scope(..., lock_for_update=True)` now standardizes the **global ResearchOps lock acquisition order**:
    1. Transaction-scoped PostgreSQL advisory lock (`pg_advisory_xact_lock` inside `execute_idempotent_operation()` for HTTP ledger writes)
    2. Parent `ResearchProject` row lock (`get_project_for_scope(..., lock_for_update=True)`)
    3. Child `ResearchFunding` row lock scoped to `(tenant_id, id, research_project_id)` (`SELECT ... FOR UPDATE`)
    - This aligns `record_funding_transaction()`, `get_funding_balance_summary(lock_for_update=True)`, `create_research_funding()`, `transition_research_project_status()`, and sibling M5.3/M5.4 services on strict parent-first serialization without deadlocks.
  - **Immutable Ledger Enforcement:** Zero `PUT`/`PATCH`/`DELETE` handlers (`405 Method Not Allowed`), `AppendOnlyTenantManager`, `REVOKE UPDATE, DELETE ON funding_transactions FROM labops_app`, and PG trigger `trg_funding_transactions_immutable`.

---

## 3. Verification Results & Limitations

### Executed & Passed Locally (Offline Environment on Code Head `f4458e5fc2e7cb0f0012f0f0943aa73071c5cc35`)
- `ruff format --check .` & `ruff check .`: Passed (`280` files formatted, `0` lint errors).
- `mypy config apps`: Passed (`0` issues across `224` source files).
- `lint-imports`: Passed (`5 kept, 0 broken`).
- `bandit -r config apps -c pyproject.toml`: Passed (`0` issues across `64,219` lines of code).
- `manage.py check --settings=config.settings.test`: Passed (`0` issues, `5` silenced).
- `manage.py makemigrations --check --dry-run --settings=config.settings.test`: Passed (`No changes detected`).
- `manage.py spectacular --settings=config.settings.test --file schema/openapi-v1.yaml --validate --fail-on-warn` & `git diff --exit-code schema/openapi-v1.yaml`: Passed (`0` diff).
- `pytest tests/test_phase5_m51_unit.py tests/test_phase5_m52_unit.py tests/test_phase5_m53_unit.py tests/test_phase5_m54_unit.py tests/test_phase5_m55_unit.py --cov=apps/researchops --cov-branch --cov-report=term-missing:skip-covered`: Passed (`58 passed in 21.84s`, `93%` ResearchOps unit branch coverage; `funding.py` `99%`).
- `pytest -m "not postgres_rls and not cloud_live" -q` & `pytest tests/test_phase5_m55_postgres.py --collect-only -q`: Passed (`0` failures across offline suite; `2` PG16 integration suites collected).

### Verified Remote GitHub Actions CI (`pull_request` Run `#152 / 48774999067` on `f4458e5fc2e7cb0f0012f0f0943aa73071c5cc35` — `4/4` Green)
- **Backend Lint, Typecheck, DAG, OpenAPI & Real PG 16 Tests** (`149948491311`, `4m22s`): **SUCCESS**
  - Full suite (`-m "not cloud_live"`): `345 passed, 6 deselected, 11 warnings in 59.56s`; total branch coverage `88.80%` (minimum `85%`).
  - Phase 3 (`test_phase3_*.py`): `52 passed in 6.90s`; coverage `87.24%`.
  - Phase 4 (`test_phase4_*.py`): `105 passed in 23.30s`; branch coverage `86.12%`.
  - Phase 5 (`test_phase5_*.py`, real PG16 `labops_app` + RLS + Tests A–E in `TestPhase5M55PostgresIntegration.test_m55_pg16_project_funding_lock_serialization_and_deadlock_safety`): `69 passed in 21.10s`; ResearchOps branch coverage **`95.19%`**; `apps/researchops/services/funding.py` **`100%`** (`288` statements / `0` missed, `98` branches / `0` partial).
- **Frontend Format, Lint, Typecheck, Vitest & Next Build** (`149948490931`, `1m5s`): **SUCCESS** — Prettier, ESLint, TypeScript, Vitest (`11` files / `75 passed`), audit, Next.js build (`8/8` static pages).
- **Secret Detection (Gitleaks)** (`149948491499`, `12s`): **SUCCESS** — PR diff scan and full repository history scan clean.
- **Phase 0-3 Full-Stack Playwright Smoke & Accessibility (PG 16 + Redis)** (`149950823018`, `6m14s`): **SUCCESS** — `50 passed (1.1m)` + `--repeat-each=3 --retries=0`: `150 passed (3.3m)`.
- *(Prior push Run `#151 / 48774992051` on `f4458e5` and prior baseline PR Runs `#146 / 48753840161` and `#148 / 48756323374` also completed `4/4` green.)*
- **Environment Note:** Local Windows environment executes offline SQLite/unit verification only; PostgreSQL 16 `FOR UPDATE` row-lock serialization, Redis idempotency/Playwright, and Gitleaks gates execute in GitHub Actions CI.
- **Pull Request Status:** [PR #11](https://github.com/muskan-kumar-ece/labops/pull/11) targeting `main` remains **OPEN and UNMERGED** with zero production deployment awaiting owner merge approval.

---

## 4. Governance & Scope Compliance Checklist

- **`GOV-003` / `GOV-004`:** Preserved untouched; Innovation quota blocker and numeric caps untouched.
- **`GOV-015`:** `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`; canonical permissions only; zero proposed codes in OpenAPI.
- **`GOV-024`:** Student PII minimization preserved; zero student accounts/logins.
- **No Unapproved Accounting / ERP or Premature UI:** Non-ERP institutional recordkeeping only; no ResearchOps workspace UI (`M5.7`), publications/patents/prototypes (`M5.6`), or IndustryOps code included.
