# LabOps — Phase-5 M5.5 Technical Design & Implementation Plan
## Research Funding Allocations & Immutable Expenditure Ledger (`AC-RES-05`)

**Plan Date:** 2026-12-11  
**Branch:** `feat/researchops-m5.5-funding-ledger` *(worktree `c:/workflow/procamp-m55`; protected WIP `c:/workflow/procamp` untouched)*  
**Base Commit (`origin/main`):** `e204dca3ab632882bfd4dcbf4f51e815ea18bbd2` *(PR #10 merged `2026-12-11T08:02:30Z`; post-merge CI Run `#138 / 48741318865` green `4/4`)*  
**Primary Acceptance Criterion:** `AC-RES-05` (`US-RES-04`)  
**Authoritative References:** [PHASE_5_READINESS_AND_KICKOFF_PLAN.md](./PHASE_5_READINESS_AND_KICKOFF_PLAN.md) · [RESEARCHOPS_SPECIFICATION.md §4.6](../04-modules/RESEARCHOPS_SPECIFICATION.md) · [BUSINESS_LOGIC_SPECIFICATION.md](../06-business/BUSINESS_LOGIC_SPECIFICATION.md) · [API_SPECIFICATION.md §5.2](../05-api/API_SPECIFICATION.md) · [DATA_DICTIONARY.md §5.8–5.9](../02-database/DATA_DICTIONARY.md) · [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md) · [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md) · [EPICS_USER_STORIES.md `US-RES-04`](./EPICS_USER_STORIES.md)

---

## 1. Stage 1 Read-Only Architecture Audit & Gap Matrix

| Component | Baseline State (`e204dca3`) | Status & Verified Gaps / Inconsistencies | M5.5 Planned Action |
|---|---|---|---|
| **Database Schema & Immutability (`research_funding`, `funding_transactions`)** | Deployed in `0003_researchops_m51_core_tables.py` & `0004_researchops_m51_fks_rls_and_triggers.py` (`BIGINT` paise checks `>= 0` / `> 0`, `source_type` / `status` / `transaction_type` checks, composite FKs to `research_projects` / `research_funding` / `memberships`, `AppendOnlyTenantManager`, Tier-3 `FORCE RLS`, `REVOKE UPDATE, DELETE ON funding_transactions FROM labops_app`, `trg_funding_transactions_immutable`) | **Already implemented (`0` schema defects).** Wait-free PostgreSQL immutability already verified at DB trigger + privilege level. | **Zero new migrations.** Preserve `0001`–`0005` untouched; verify `makemigrations --check --dry-run`. |
| **Core Funding Services (`apps/researchops/services/funding.py`)** | `create_research_funding()`, `compute_funding_balance_summary()`, `get_funding_balance_summary()`, `record_funding_transaction()` exist from M5.1 with strict integer paise validation and `SELECT ... FOR UPDATE` on `ResearchFunding`. | **Partially implemented.** Gaps: (1) no batch balance aggregation (`compute_funding_balances_map` -> risk of N+1 queries on list endpoints); (2) no scoped list/detail/enrichment services (`list_project_fundings*`, `enrich_project_fundings`, `get_research_funding`, `list_funding_transactions*`, `enrich_funding_transactions`); (3) missing `require_writable_subscription()` inside `create_research_funding` & `record_funding_transaction`; (4) no `sanction_reference`/`voucher_reference` `max_length=100`, ASCII `currency`, `BIGINT` max overflow, or `CANCELLED`/`REJECTED` project checks; (5) hard-coded default booleans instead of reading central `RESEARCHOPS_FUNDING_STRICT_BUDGET` (`True`) / `RESEARCHOPS_FUNDING_ENFORCE_CASH_IN_HAND` (`False`) settings and returning non-strict budget over-allocation warning metadata. | Extend `funding.py` while keeping all existing M5.1 signatures and behavior intact (`allow_over_allocation` / `enforce_cash_in_hand` default via `None` -> settings; batch balance `GROUP BY`; batch recorder name resolution). |
| **HTTP Status Code Note (`ValidationDomainError` vs `API_SPECIFICATION §5.2`)** | Existing `record_funding_transaction()` raises `ValidationDomainError` (`400 VALIDATION_ERROR`) when expenditure exceeds remaining allocation or cash-in-hand (or refund exceeds cash-in-hand), and `InvalidStateTransitionError` (`409`) when grant is `PROPOSED`/`CLOSED` or `EXHAUSTED` on `EXPENDITURE`. Existing `test_phase5_m51_unit.py` & `test_phase5_m51_postgres.py` assert `ValidationDomainError` directly. | **Spec inconsistency (`API_SPEC §5.2` line 194):** `API_SPECIFICATION.md §5.2` mentions "`409` if strict cap exceeded", whereas the deployed M5.1 service + test contract returns `400 VALIDATION_ERROR` for balance/cap validation failures and `409 INVALID_STATE_TRANSITION` for blocked grant states (`PROPOSED`/`CLOSED`/`EXHAUSTED`). | Preserve M5.1's `ValidationDomainError` (`400`) & `InvalidStateTransitionError` (`409`) contracts untouched; reconcile `API_SPECIFICATION.md §5.2` and OpenAPI response docs to match the code accurately. |
| **DRF Serializers, Views & URLs (`apps/researchops/`)** | `views.py`, `serializers.py`, `urls.py` currently expose M5.3/M5.4 routes only (`/members/`, `/guides/`, `/documents/`, `/milestones/`). | **Missing.** Needs `GET`/`POST /projects/{project_id}/funding/` and `GET`/`POST /funding/{funding_id}/transactions/` with mandatory `Idempotency-Key` on transaction `POST`, strict integer paise field (`bool`/`float`/`Decimal`/`str` rejected in JSON payloads), strict unknown-field rejection, `LabOpsPagination`, canonical RBAC (`researchops.projects.view` + `researchops.funding.manage`), `SubscriptionActiveWriteRequired`, and `405` on `PUT`/`PATCH`/`DELETE`. | Add M5.5 serializers, views, and URL paths; reuse `execute_idempotent_operation()` (`apps.billing.services`); expose **zero** `UPDATE`/`DELETE` endpoints for financial transactions. |
| **Settings & OpenAPI/TS Contracts** | `SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]` lacks funding enums; `openapi-v1.yaml` and `frontend/lib/api/generated/v1.ts` lack M5.5 paths. | **Missing.** | Register `FundingSourceTypeEnum`, `ResearchFundingStatusEnum`, `FundingTransactionTypeEnum` and `RESEARCHOPS_FUNDING_*` flags in `settings/base.py`; regenerate `openapi-v1.yaml` and `frontend/lib/api/generated/v1.ts` only (no workspace UI ahead of M5.7). |
| **Verification Suite** | M5.1 covers unit/PG16 smoke on `funding.py` only; no M5.5 API, HTTP idempotency, concurrency Barrier, query-budget, or crash-rollback suites exist. | **Missing.** | Add comprehensive offline unit (`tests/test_phase5_m55_unit.py`) and real PG16 `labops_app` integration (`tests/test_phase5_m55_postgres.py`) suites covering all 20 required scenarios. |

---

## 2. Reused Shared & M5.1 Components (Zero Duplication)

- **Models & Constraints:** `ResearchFunding`, `FundingTransaction`, `AppendOnlyTenantManager`, `trg_funding_transactions_immutable`, `REVOKE UPDATE, DELETE FROM labops_app`, `FORCE RLS`, composite tenant FKs (`0003`/`0004`).
- **Services & Helpers:** `apps.researchops.services.funding` (`create_research_funding`, `compute_funding_balance_summary`, `get_funding_balance_summary`, `record_funding_transaction`), `apps.researchops.services.access` (`require_matching_tenant`, `require_writable_subscription`, `assert_has_any_permission`, `require_active_membership`, `get_project_for_scope`), `apps.audit.services.AuditService`, `apps.billing.services.execute_idempotent_operation` (with PG advisory locks, SHA-256 request hashing, 24h TTL, `422 IDEMPOTENCY_KEY_MISMATCH`), `apps.subscriptions.guards.SubscriptionActiveWriteRequired`, `apps.core.pagination.LabOpsPagination`, `apps.core.tenancy.tenant_context`.

---

## 3. Exact Files Planned for M5.5

- `backend/config/settings/base.py` *(`RESEARCHOPS_FUNDING_STRICT_BUDGET`, `RESEARCHOPS_FUNDING_ENFORCE_CASH_IN_HAND`, 3 OpenAPI enum overrides)*
- `backend/apps/researchops/services/funding.py` *(subscription guard, strict bounds/lengths, batch balance & recorder enrichment without N+1, list/get services, configurable strict budget/cash-in-hand & non-strict warning output)*
- `backend/apps/researchops/services/__init__.py` *(export new M5.5 funding list/get/enrichment helpers & dataclasses)*
- `backend/apps/researchops/serializers.py` *(`StrictIntegerPaiseField`, `FundingBalanceSummarySerializer`, `ResearchFundingSerializer`, `ResearchFundingCreateSerializer`, `FundingTransactionSerializer`, `FundingTransactionCreateSerializer`, `FundingTransactionCreateResponseSerializer`)*
- `backend/apps/researchops/views.py` *(`_run_required_idempotent_post`, `ProjectFundingListCreateView`, `FundingTransactionListCreateView`)*
- `backend/apps/researchops/urls.py` *(2 M5.5 routes: `projects/<uuid:project_id>/funding/`, `funding/<uuid:funding_id>/transactions/`)*
- `backend/schema/openapi-v1.yaml` & `frontend/lib/api/generated/v1.ts`
- `backend/tests/test_phase5_m55_unit.py` & `backend/tests/test_phase5_m55_postgres.py`
- `docs/05-api/API_SPECIFICATION.md`, `docs/11-project-management/M5_5_IMPLEMENTATION_PLAN.md`, `docs/11-project-management/M5_5_IMPLEMENTATION_REPORT.md`, `docs/00-project-foundation/DOCUMENTATION_INDEX.md`

---

## 4. Strict Boundaries & Governance Preservation

- **No M5.6–M5.7 / IndustryOps Scope:** No publications, patents, innovation prototypes, ResearchOps dashboard/UI, or IndustryOps code.
- **No Unapproved Accounting / ERP:** Operational institutional grant recordkeeping only (no GL posting, GST, TDS, payroll, or vendor bank payouts).
- **No Mutation Endpoints on Financial Ledger:** No `PUT`, `PATCH`, or `DELETE` routes or handlers on `funding_transactions` (`405` on unsupported methods; DB triggers + privilege revocations enforce append-only immutability).
- **Governance Unchanged:** `GOV-003` unresolved numeric caps, `GOV-004` separated quotas & Innovation quota blocker, `GOV-015` disabled proposed RBAC (`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`), and `GOV-024` student PII minimization / minor gate remain completely intact.
