# LabOps M4.7 Implementation Plan — Operational Dashboard (`AC-LAB-10`), OpenAPI/TS Sync & Phase-4 Closure Prep

**Document Status:** `IMPLEMENTED LOCALLY — REMOTE CI PENDING` *(Implemented on `feat/labops-m4.7-operational-dashboard` atop `origin/main` `3aebd24533e9117905a1e2169b08c9a581a6d74b`; offline backend/frontend/OpenAPI checks verified; remote PG16/Redis/Playwright CI & owner review pending)*  
**Target Milestone:** `M4.7` (Final Phase-4 LabOps MVP Deliverable)  
**Prerequisite Baseline:** Integrated `M4.5` (`feat/labops-m4.5-inventory-ledger`) + `M4.6` (`feat/labops-m4.6-bookings-bulk-imports`) with `4/4` passing GitHub Actions CI jobs  
**Primary Governance Authority:** [GOVERNANCE_DECISION_REGISTER.md](./GOVERNANCE_DECISION_REGISTER.md) · [LABOPS_SPECIFICATION.md §3.8](../04-modules/LABOPS_SPECIFICATION.md#38-labops-dashboard-metrics-p0--basic-operational-dashboard-in-phase-4-vs-advanced-analytics-in-phase-8-per-gov-037) · [ACCEPTANCE_CRITERIA.md (`AC-LAB-10`)](../09-quality/ACCEPTANCE_CRITERIA.md)

---

## 1. Purpose, Governance Boundaries & Strict Scope Split

Milestone **M4.7** completes the Phase-4 LabOps MVP operational workspace by delivering the scoped basic operational dashboard (`GET /api/v1/labops/dashboard/`, `AC-LAB-10`), synchronizing the unified OpenAPI/TypeScript contract (`openapi-v1.yaml` / `v1.ts`), validating all Phase-4 user journeys end-to-end in PostgreSQL 16 + Redis 7 + Playwright, and preparing the Phase-4 independent audit and formal closure package.

### Preserved Governance Constraints (Do Not Violate During M4.7)

1. **`GOV-037` Phased Dashboard Split (`APPROVED`):**
   - **Included in M4.7 (Phase 4):** `GET /api/v1/labops/dashboard/` and the **`11` basic operational summary card metrics** defined in `LABOPS_SPECIFICATION.md §3.8`, computed dynamically via tenant-scoped, `ScopeResolver`-filtered SQL/ORM aggregations on live PostgreSQL 16 tables.
   - **Explicitly Excluded (Deferred to Phase 8 Analytics):** Time-series trend endpoints (`/api/v1/analytics/trends/`), unified cross-module executive dashboards (`/api/v1/analytics/dashboard/`), Phase-8 `§4.2` expanded metrics (`Avg Maintenance Resolution Time (Hrs)`, `Booking Cancellation Rate (%)`), Recharts trend charts, Redis dashboard caching/outbox invalidation, and asynchronous scheduled/digest reporting.
2. **`GOV-013` Daily Bookable Open-Hours Parameterization (`PENDING` — Discrepancy Resolved):**
   - **Asset Utilization (%)** requires dividing booked overlap seconds by `(bookable_hours_in_period * COUNT(bookable non-retired assets) * 3600) * 100`.
   - M4.7 reads daily open hours exclusively from the centralized, env-validated Django setting `settings.LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY` (provisional default `8`, bounded `1..24`). *(Plan Discrepancy Resolution: an earlier draft note in this section mentioned optional per-query overrides; per `API_SPECIFICATION.md §4.4` and `GOVERNANCE_DECISION_REGISTER.md` `GOV-013`, query-parameter overrides `?bookable_hours_per_day=` are explicitly disallowed and fail closed with `400 VALIDATION_ERROR` until `GOV-013` or Phase-8 configurability is formally ratified.)*
3. **`GOV-015` Proposed Permissions Disabled:** `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS` must remain `False`. `GET /api/v1/labops/dashboard/` uses the approved canonical permission **`analytics.dashboard.view`** (`API_SPECIFICATION.md`).
4. **Linear Migration & Zero Unapproved Schema Expansion:** No `PSC-01` (`laboratory_documents`), `PSC-02` (preventive maintenance schedules), `TRANSFER_IN`/`OUT` workflows, or Phase-5 ResearchOps UI/workflows may be pulled into M4.7.

---

## 2. Exact `AC-LAB-10` / `§3.8` Functional & Metric Specification

Endpoint: `GET /api/v1/labops/dashboard/`  
Permission: `require_tenant_permissions(read=("analytics.dashboard.view",))` + `TenantBoundAPIView` (`tenant_context`)  
Supported Query Filters (`400 Bad Request` on unsupported params or malformed UUIDs/dates):
- `campus_id` *(UUID, optional; clamped against `ScopeResolver`)*
- `department_id` *(UUID, optional; clamped against `ScopeResolver`)*
- `date_from`, `date_to` *(ISO date bounds in UTC for period utilization & maintenance spend; validated `date_to >= date_from` and max `3650`-day span; tenant-timezone localization deferred to Phase 8 / separate governance decision)*
- `include_retired` *(boolean, default `false` for Total Assets exclusion of `DECOMMISSIONED` & `DISPOSED`)*
- *(Security note: valid but out-of-scope or cross-tenant `campus_id` / `department_id` UUID filters return `200` with zeroed metrics rather than `404`/`403` to prevent cross-scope identifier enumeration.)*

| # | Metric Key / Title | Authoritative Calculation Rule (`LABOPS_SPECIFICATION.md §3.8`) | Source Tables |
|---|---|---|---|
| 1 | **Total Assets** | `COUNT(*)` where `operational_status IN ('ACTIVE', 'UNDER_MAINTENANCE', 'INACTIVE')` (adds `'DECOMMISSIONED'`, `'DISPOSED'` only when `include_retired=true`) | `assets` |
| 2 | **Active Assets** | `COUNT(*)` where `operational_status = 'ACTIVE'` | `assets` |
| 3 | **Assets Under Maintenance** | `COUNT(*)` where `operational_status = 'UNDER_MAINTENANCE'` | `assets` |
| 4 | **Maintenance Requests (Open / Pending)** | `COUNT(*)` where `status IN ('OPEN', 'IN_REVIEW', 'ASSIGNED', 'IN_PROGRESS', 'WAITING_PARTS')` | `maintenance_tickets` |
| 5 | **Overdue Calibration** | `COUNT(*)` where `is_latest = true AND next_due_date < CURRENT_DATE` on non-retired assets | `calibration_records` JOIN `assets` |
| 6 | **Upcoming Calibration (Next 30 Days)** | `COUNT(*)` where `is_latest = true AND next_due_date BETWEEN CURRENT_DATE AND (CURRENT_DATE + INTERVAL '30 days')` | `calibration_records` JOIN `assets` |
| 7 | **Low-Stock Inventory** | `COUNT(DISTINCT c.id)` of active consumables where `COALESCE(SUM(ib.current_quantity), 0) <= c.minimum_threshold` within scoped inventory locations | `consumables`, `inventory_balances`, `inventory_locations` |
| 8 | **Current / Active Bookings** | `COUNT(*)` where `status IN ('APPROVED', 'CHECKED_IN') AND starts_at <= now() AND ends_at >= now()` (plus upcoming today count) | `bookings` |
| 9 | **Pending Booking Approvals** | `COUNT(*)` where `status = 'PENDING' AND ends_at > now()` | `bookings` |
| 10 | **Asset Utilization (%)** | `SUM(EXTRACT(EPOCH FROM (LEAST(ends_at, period_end) - GREATEST(starts_at, period_start)))) / (bookable_hours_in_period * COUNT(bookable non-retired assets) * 3600) * 100` for `resource_type = 'ASSET'`, `status IN ('APPROVED', 'CHECKED_IN', 'COMPLETED')`, guarding `denominator <= 0 -> Decimal("0.00")` and remaining uncapped above `100.00%` when bookings exceed nominal `GOV-013` daily capacity | `bookings`, `assets` |
| 11 | **Maintenance Expenditure (Period)** | `COALESCE(SUM(repair_cost_paise), 0)` across `maintenance_records` within selected `performed_at` date range *(paise integer + INR formatting on UI)* | `maintenance_records` JOIN `maintenance_tickets` JOIN `assets` |

---

## 3. Dependency-Ordered M4.7 Task Plan

| Task ID | Description | Component | Dependencies | Acceptance Criteria | Required Tests | Priority |
|---|---|---|---|---|---|---|
| **`M47-01`** | Implement tenant- and `ScopeResolver`-filtered dashboard selector/query service computing all `11` §3.8 metrics, zero-denominator utilization guard, `GOV-013` daily open-hours setting parameter, and strict query-parameter allowlist (`campus_id`, `department_id`, `date_from`, `date_to`, `include_retired`) | Backend (`apps/labops/selectors.py` or `apps/labops/services/dashboard.py`, `config/settings/base.py`) | Integrated M4.5 + M4.6 baseline | All 11 metrics match exact `§3.8` SQL/ORM definitions; Dept A caller never receives Dept B counts; `OWNED_ONLY` / empty scope never leaks tenant-wide totals; no un-scoped queries; bounded SQL query count (`<= 12` queries) | Unit tests in `tests/test_phase4_m47_unit.py` covering every formula, boundary date (`CURRENT_DATE`, `+30d`), zero bookable assets denominator, `include_retired`, invalid filters (`400`), and `ScopeResolver` levels (`TENANT`/`CAMPUS`/`DEPARTMENT`/`OWNED_ONLY`) | `P0` |
| **`M47-02`** | Implement `LabOpsDashboardSerializer`, `LabOpsDashboardView` (`GET /api/v1/labops/dashboard/`), URL route, and OpenAPI schema annotations (`@extend_schema`) | Backend (`apps/labops/serializers.py`, `views.py`, `urls.py`) | `M47-01` | Endpoint enforces authenticated active session + membership + `analytics.dashboard.view`; rejects malformed UUID/date params with standardized `LabOpsAPIError` (`400`); executes cleanly as non-superuser `labops_app` under PostgreSQL 16 RLS | DRF view RBAC/400 unit tests + real PG16 HTTP integration tests in `tests/test_phase4_m47_postgres.py` verifying Dept A vs Dept B isolation (`AC-LAB-10`), `assertNumQueries`, multi-tenant RLS `0`-leakage, and utilization period overlap clipping | `P0` |
| **`M47-03`** | Regenerate canonical OpenAPI 3 schema (`openapi-v1.yaml`) and TypeScript client types (`v1.ts`), and add typed API wrappers & interfaces in `frontend/lib/api/labops.ts` and `frontend/lib/types/labops.ts` | Backend Schema & Frontend API Client | `M47-02` | `python manage.py spectacular --validate --fail-on-warn` passes with zero warnings; `npm run api:generate` produces clean `v1.ts` diff matching backend response schema; `tsc --noEmit` green | CI OpenAPI validation + `frontend npm run typecheck` + `tests/api-client.test.ts` | `P0` |
| **`M47-04`** | Build the LabOps Operational Dashboard UI (`/labops/dashboard`) and navigation entry (`AppShell.tsx`), displaying all `11` §3.8 cards, Campus/Department/Date-Range/`include_retired` filters, INR paise formatting, loading skeletons, error/empty states, and `analytics.dashboard.view` UI gating (no Recharts charts per `GOV-037`) | Frontend (`app/(platform)/labops/dashboard/page.tsx`, `components/layout/AppShell.tsx`) | `M47-03` | Zero API requests fired if user lacks `analytics.dashboard.view`; numeric & INR `₹` metrics render accurately with `tabular-nums`; responsive desktop & mobile layouts (`390px` + `1440px`); `role="status"` / `role="alert"` semantics preserved | Vitest suite (`tests/phase4-m47-labops.test.tsx`) testing 11 KPI cards, filter changes, empty/error states, permission gate, and INR formatting; Prettier + ESLint + `next build` clean | `P0` |
| **`M47-05`** | End-to-End Playwright + `@axe-core` coverage for `/labops/dashboard` filter interactions, multi-department scoping verification, navigation & accessibility across repeat-each runs | Frontend E2E (`frontend/e2e/phase4-m47-labops.spec.ts`) | `M47-04` | Passes `playwright test --repeat-each=3 --retries=0` against real PG16 + Redis with zero flakes and zero Axe violations on `/labops/dashboard` and cross-navigation to `/labops/assets`, `/labops/maintenance`, `/labops/bookings` | CI Playwright job (`--repeat-each=3 --retries=0`) | `P0` |
| **`M47-06`** | Sync Phase-4 documentation (`API_SPECIFICATION.md`, `DOCUMENTATION_INDEX.md`, `IMPLEMENTATION_ROADMAP.md`, `PHASE_4_READINESS_ASSESSMENT.md`) cleanly with exact M4.7 behavior, verified coverage (`>= 85%`), and open `GOV-*` boundaries | Documentation | `M47-01`–`M47-05` | Documentation accurately reflects delivered `11`-metric dashboard, `GOV-013` daily-hours parameter default, preserved `GOV-015` disabled status, and exact CI metrics without claiming Phase-8 analytics or production launch readiness | Documentation cross-check & CI `4/4` green run on final M4.7 branch tip | `P1` |
| **`M47-07`** | Open M4.7 PR, complete **independent security & architecture review** across `M4.1`–`M4.7` (covering cross-tenant isolation, `FORCE RLS`, migration safety `0001..0004`, RBAC fail-closed paths, S3/XLSX/CSV upload safety, concurrency/idempotency), resolve any findings, and author `PHASE_4_FORMAL_CLOSURE_REPORT.md` | Release & Security Governance | `M47-06` + clean CI | Independent review signed off cleanly; zero `Critical`/`High` open security findings; `PHASE_4_FORMAL_CLOSURE_REPORT.md` explicitly records external pre-production specialist blockers (`GOV-006..008`, `GOV-012`, `GOV-015..025`, `k6`, DR drills) | Independent review checklist + final green CI on `main` only after explicit owner + independent reviewer approval | `P0` |

---

## 4. Technical Design & Performance Notes

- **Query Efficiency & N+1 Prevention:** Group counts by status/asset attributes using conditional aggregates (`Count("id", filter=Q(...))`) per model family (`Asset` counts in 1 query, `MaintenanceTicket` open count in 1 query, `CalibrationRecord` overdue/upcoming counts in 1 query, `Consumable`/`InventoryBalance` low-stock distinct count in `1`–`2` queries, `Booking` active/upcoming-today/pending counts in 1 query, booking utilization overlap seconds in 1 aggregate query, and `MaintenanceRecord` expenditure sum in 1 query) — enforcing exact `assertNumQueries(8)` on `get_labops_dashboard_summary(...)` inside bound `tenant_context` and a bounded HTTP `CaptureQueriesContext` check covering session, `tenant_context`, and RBAC middleware queries.
- **Database Schema / Migration Impact:** Expected **zero new migrations** unless `EXPLAIN ANALYZE` in PG16 identifies a beneficial partial index (if added, it must pass the same forward + rollback Stage 7a `labops_migrator` CI verification as `labops/0003..0004`).
- **Low-Stock Inventory Calculation Nuance:** Compute scoped balance strictly across non-retired/active `consumables` and `inventory_locations` visible to the caller's `ScopeResolver` (`COALESCE(SUM(ib.current_quantity), 0) <= c.minimum_threshold`), using `COUNT(DISTINCT c.id)` so multi-location consumables below cumulative threshold count accurately per consumable item.

---

## 5. Risks, Mitigations & Rollback Strategy

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| **M4.7 scope creep into Phase-8 Analytics** | Medium | Medium | Reject time-series trend endpoints, Recharts visualizations, or Redis dashboard caching at code review; enforce strict `11`-card schema parity with `LABOPS_SPECIFICATION.md §3.8` (`GOV-037`). |
| **Incorrect Asset Utilization denominator / zero division or boundary double-counting** | Medium | High | Clamp intervals via `LEAST(ends_at, period_end) - GREATEST(starts_at, period_start)`, guard denominator `== 0` -> `Decimal("0.00")`, parameterize daily hours (`GOV-013`), and unit-test boundary-spanning bookings across `period_start`/`period_end`. |
| **Department scope leakage in aggregated counts (`AC-LAB-10`)** | Low | Critical | Route every model queryset through `ScopeResolver`-aware filters and prove Dept A vs Dept B isolation in real PostgreSQL 16 integration tests using `labops_app`. |
| **Multi-campus/location low-stock aggregation drift** | Low | Medium | Aggregate `InventoryBalance` per consumable inside scoped `InventoryLocation`s before comparing `<= minimum_threshold`; verify against zero-balance consumables (`LEFT OUTER JOIN` / `COALESCE(SUM, 0)`). |

- **Rollback Strategy:** Because `M4.7` adds a read-only aggregation endpoint (`GET /api/v1/labops/dashboard/`), read-only selector helpers, and an additive frontend route (`/labops/dashboard`), reverting the M4.7 PR restores the prior M4.6 state cleanly with zero data corruption or forward-only schema migration hazards.

---

## 6. Entry Checklist Before M4.7 Kickoff

- [x] M4.5 security remediations (`M45-REV-01`, `M45-SEC-01`, `M45-SEC-02`) committed forward-only and integrated into M4.6.
- [x] M4.6 hardening (`M46-REV-01`–`04`, `M46-REL-01` duplicate-delivery safety, XML DTD/`ENTITY` defense, live Playwright expansion) verified locally.
- [x] Green `4/4` GitHub Actions CI run confirmed on merged `main` baselines: M4.5 merge PR #3 (`11e0a8547b52b9316597f7ab6334ad306588c112`, CI [`47685052859`](https://github.com/muskan-kumar-ece/labops/actions/runs/47685052859)) and M4.6 merge PR #4 (`3aebd24533e9117905a1e2169b08c9a581a6d74b`, CI [`47685097611`](https://github.com/muskan-kumar-ece/labops/actions/runs/47685097611)).
- [ ] Remote PG16/Redis/Playwright GitHub Actions CI run + formal Phase-4 closure acceptance completed for `feat/labops-m4.7-operational-dashboard` *(pending authorized push & PR)*.
