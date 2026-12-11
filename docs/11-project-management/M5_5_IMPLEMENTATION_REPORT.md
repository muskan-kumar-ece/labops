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
| **Domain Services (`apps/researchops/services/funding.py`)** | `create_research_funding`, `compute_funding_balance_summary`, `get_funding_balance_summary`, `record_funding_transaction` existed | Reused existing M5.1 functions and added batch balance aggregation (`compute_funding_balances_map` — single `GROUP BY` query preventing N+1), `assert_funding_in_scope`, `list_project_fundings*`, `enrich_project_fundings`, `get_research_funding`, `list_funding_transactions*`, `enrich_funding_transactions`, `require_writable_subscription()`, `BIGINT`/date/reference/terminal-project/blank-filter guards, and centralized `RESEARCHOPS_FUNDING_STRICT_BUDGET` / `RESEARCHOPS_FUNDING_ENFORCE_CASH_IN_HAND` configuration with non-strict warning surfacing. |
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
  - **Immutable Ledger Enforcement:** Zero `PUT`/`PATCH`/`DELETE` handlers (`405 Method Not Allowed`), `AppendOnlyTenantManager`, `REVOKE UPDATE, DELETE ON funding_transactions FROM labops_app`, and PG trigger `trg_funding_transactions_immutable`.

---

## 3. Verification Results & Limitations

### Executed & Passed Locally (Offline Environment)
- `ruff format --check .` & `ruff check .`: Passed (`280` files formatted, `0` lint errors).
- `mypy apps config tests/test_phase5_m51_unit.py tests/test_phase5_m55_unit.py tests/test_phase5_m55_postgres.py`: Passed (`0` issues across `227` source files).
- `lint-imports --config .importlinter`: Passed (`5 kept, 0 broken`).
- `bandit -r config apps -c pyproject.toml -q`: Passed (`0` findings).
- `pip-audit --local --progress-spinner off --timeout 30`: Passed (`No known vulnerabilities found`).
- `manage.py check --settings=config.settings.test`: Passed (`0` issues, `5` silenced).
- `manage.py makemigrations --check --dry-run --settings=config.settings.test`: Passed (`No changes detected`).
- `manage.py spectacular --settings=config.settings.test --file schema/openapi-v1.yaml --validate --fail-on-warn`: Passed (`0` warnings/errors).
- `pytest tests/test_phase5_m51_unit.py tests/test_phase5_m52_unit.py tests/test_phase5_m53_unit.py tests/test_phase5_m54_unit.py tests/test_phase5_m55_unit.py tests/test_phase4_m41_unit.py --cov=apps/researchops --cov-branch --cov-fail-under=85 --cov-report=term-missing -q`: Passed (`94.49%` ResearchOps branch coverage; `funding.py` `97%`, `serializers.py` `96%`, `views.py` `94%`, `urls.py` `100%`).
- `pytest -m "not postgres_rls and not cloud_live" -ra --tb=short`: Passed (`308 passed, 42 deselected, 11 warnings`).
- `pytest --collect-only tests/test_phase5_m55_postgres.py -q`: Collected `1` PG16 integration suite (`TestPhase5M55PostgresIntegration`); awaiting live PG16/Redis execution in GitHub Actions CI.
- Frontend checks (`npx prettier --check --end-of-line lf lib/api/generated/v1.ts`, `npm run lint`, `npm run typecheck`, `npm test` — `11` files / `75` tests, `npm run build` — Next.js `16.4.6` Turbopack): Passed (`0` errors).

### Pending Remote CI Verification (PostgreSQL 16 + Redis 7 + Playwright + Gitleaks)
- Live PG16 (`labops_app` `FORCE RLS`, migration rollback/re-apply, `tests/test_phase5_m55_postgres.py` ledger immutability, `Barrier` concurrency races, crash rollback retry, and O(1) query-count checks), Gitleaks history scan, and full Playwright E2E checks execute on GitHub Actions upon pushing `feat/researchops-m5.5-funding-ledger`.

---

## 4. Governance & Scope Compliance Checklist

- **`GOV-003` / `GOV-004`:** Preserved untouched; Innovation quota blocker and numeric caps untouched.
- **`GOV-015`:** `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`; canonical permissions only; zero proposed codes in OpenAPI.
- **`GOV-024`:** Student PII minimization preserved; zero student accounts/logins.
- **No Unapproved Accounting / ERP or Premature UI:** Non-ERP institutional recordkeeping only; no ResearchOps workspace UI (`M5.7`), publications/patents/prototypes (`M5.6`), or IndustryOps code included.
