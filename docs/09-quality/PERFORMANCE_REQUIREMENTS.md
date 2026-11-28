# LabOps — Performance & Scalability Requirements

**Document Status:** Active (Wave 6 — Quality & Reliability Engineering)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 6.2`, `Sec 19`)  
**Architecture & DB Contracts:** [SYSTEM_ARCHITECTURE.md](../01-architecture/SYSTEM_ARCHITECTURE.md) | [DATABASE_DESIGN.md](../02-database/DATABASE_DESIGN.md) | [ANALYTICS_REPORTING_SPECIFICATION.md](../08-analytics/ANALYTICS_REPORTING_SPECIFICATION.md)

> **Important Measurement Disclaimer (`GOV-013`):** All latency, throughput, and capacity numbers below are **Internal Engineering Test Targets (`PROPOSED — VALIDATION REQUIRED`)**—not measured production benchmarks, approved commercial SLAs, or locked quotas. Actual compliance requires measured `k6` staging load verification (`GOV-034`, `Phase 9`).

---

## 1. Performance Principles

1. **Consistent Multi-Tenant Latency:** Tenant-first B-tree indexes (`(tenant_id, ...)`) prevent larger institutions from degrading queries for smaller institutions.
2. **Offload Heavy Work:** Bulk CSV/XLSX imports (`import_jobs`), multi-table PDF/ZIP exports (`data_exports`), email fan-out, and malware scanning never run inside synchronous Gunicorn HTTP worker threads.
3. **Zero Unbounded Queries:** Every collection endpoint enforces pagination (`default = 25`, `max = 100`) and strict query-time/row bounds.
4. **Tenant-Isolated Caching:** Redis caching speeds up repetitive RBAC lookups and dashboard KPIs strictly under `labops:v1:t:{tenant_id}:...` keys.

---

## 2. Proposed Performance Targets & Measurement

*(Targets separated into **Proposed Initial Target**, **Mandatory Release Threshold [Proposed Gate]**, and **Future Scale Target**; all require calibration during staging load tests.)*

| Workload / Operation | Proposed Initial Target | Mandatory Release Threshold *(Proposed)* | Future Scale Target | How Measured |
|---|---|---|---|---|
| **Standard CRUD API (`GET`/`POST`/`PATCH`)** | p50 `<= 60 ms`, p95 `<= 200 ms`, p99 `<= 450 ms` | p95 `<= 350 ms`, p99 `<= 800 ms` | p95 `<= 150 ms` | Django structured request timing logs + k6/Locust API suite (excluding network RTT) |
| **Database Query Budget (per HTTP request)** | `<= 15 ms` SQL total; `<= 8` queries on list endpoints | `<= 50 ms` SQL total; `<= 15` queries max (N+1 CI assertion) | `<= 10 ms` SQL total | `django-assert-num-queries` in CI + PostgreSQL `pg_stat_statements` |
| **Unified & Module Dashboard Load** | Cache Hit: p95 `<= 50 ms`; Cache Miss: p95 `<= 300 ms` | Cache Miss p95 `<= 600 ms` | Cache Miss p95 `<= 200 ms` | Browser LCP / API dashboard endpoint latency |
| **Search & Filtered Tables (Paginated 25 rows)** | p95 `<= 200 ms` | p95 `<= 400 ms` | p95 `<= 150 ms` | Filtered `/assets/`, `/projects/`, `/companies/` under seeded volume |
| **QR Asset Lookup (`GET /assets/qr/{qr}/`)** | p95 `<= 120 ms` | p95 `<= 250 ms` | p95 `<= 100 ms` | Direct unique index `(qr_identifier)` lookup benchmark |
| **File Upload / Download Presign** | Presign API p95 `<= 150 ms`; direct S3 binary transfer | Presign API p95 `<= 300 ms`; max `10–25 MB` per file | Multipart support for larger files | Presign API latency + S3 upload policy enforcement |
| **CSV/XLSX Asset Bulk Import (1,000 rows)** | Queued `< 200 ms` HTTP `202`; worker completion `<= 15 s` | Worker completion `<= 45 s` for 1,000 rows | `<= 10 s` for 5,000 rows | `import_jobs` duration (`completed_at - created_at`) |
| **Async PDF/CSV/Archive Export (`data_exports`)** | Queued `< 200 ms` HTTP `202`; report PDF/CSV `<= 10 s` | Report `<= 30 s`; full ZIP archive `<= 3 min` | Streaming chunked exports `<= 60 s` | `data_exports` worker completion telemetry |
| **Outbox & Notification Dispatch Latency** | `outbox` claim → in-app insert `<= 5 s` (`on_commit` hint); email queued `<= 10 s` | Beat fallback sweep `<= 15 s`; email dispatch `<= 60 s` | `<= 2 s` event-to-inbox | `notifications.created_at - outbox_events.created_at` |

---

## 3. Illustrative Capacity Planning Scenarios *(Planning Estimates Only — Not Commercial Quotas)*

| Metric (Per Tenant Estimate) | Small College | Medium College | Large Institution | Multi-Campus University |
|---|---|---|---|---|
| **Campuses / Departments** | `1` / `5` | `1` / `10` | `2–3` / `20` | `5` / `50` |
| **Licensed Staff Users** | `15–25` | `50–75` | `150–200` | `500–1,000` |
| **Student Profiles (Non-Login)** | `500` | `2,000` | `5,000` | `15,000` |
| **Laboratories / Assets** | `5` / `250` | `20` / `1,000` | `50` / `5,000` | `150` / `15,000` |
| **Active Research Projects** | `30` | `150` | `600` | `2,000` |
| **Companies / Active Bookings (mo)** | `30` / `200` | `150` / `1,000` | `500` / `4,000` | `1,000` / `12,000` |
| **Notifications / Documents** | `2,000/mo` / `2 GB` | `10,000/mo` / `15 GB` | `40,000/mo` / `75 GB` | `120,000/mo` / `250 GB` |
| **Est. Monthly API Requests** | `~100k` | `~500k` | `~2M` | `~6M` |

---

## 4. Database Optimization Strategy

- **Tenant-First Composite Indexes:** Every hot operational query filters `(tenant_id, ...)` first (`DATABASE_DESIGN.md §9`, `DATABASE_CONSTRAINTS.md §7`), backed by partial indexes on active/pending queues (`outbox_events`, `notifications`, `calibration_records`, `mou_agreements`).
- **N+1 Prevention:** Enforce `select_related` / `prefetch_related` across ViewSets; add CI query-count assertions on list & dashboard endpoints.
- **Connection Pooling & Transaction Duration:** Run PgBouncer in `transaction` pooling mode (`SET LOCAL app.current_tenant_id`); forbid external HTTP/S3 calls inside open transactions so row locks (`inventory_balances`, `bookings`, `subscriptions`) complete in `< 10–20 ms`.
- **PostgreSQL Maintenance:** Tune `autovacuum` thresholds on high-churn tables (`outbox_events`, `user_sessions`, `notifications`, `audit_logs`); monitor `pg_stat_statements` weekly for queries exceeding `100 ms`.
- **Partitioning (Deferred Until Justified):** Introduce monthly/yearly partitioning on `audit_logs`, `stock_transactions`, and `outbox_events` only once table sizes cross tens of millions of rows.

---

## 5. Redis & Celery Performance Rules

- **Tenant-Scoped Cache Keys:** All keys follow `labops:v1:t:{tenant_id}:{domain}:{key}` (`MULTI_TENANCY_SPECIFICATION.md §16`).
- **TTL & Invalidation:**
  - Effective RBAC permissions (`perm:m:{mid}:v{ver}`): `15 min` TTL + instant version bump on role/override edits.
  - Subscription status (`sub:state`): `5 min` TTL + instant invalidation on billing payment verification or expiry transition.
  - Analytics dashboards (`analytics:*`): `60–300 s` TTL + version-counter invalidation via `outbox_events` consumers.
- **Queue Isolation & Worker Timeouts:** Separate queues (`outbox`, `notifications`, `imports_exports`, `scheduled`) prevent a slow PDF export or large `.xlsx` import from delaying booking/maintenance alerts.
  - Task soft/hard time limits (`soft_time_limit` / `time_limit`, e.g., `60s`/`90s` for outbox/notifications, `300s`/`360s` for bulk imports/ZIP exports); `acks_late = True` paired with idempotent consumers.

---

## 6. Analytics & Reporting Performance

- Dashboard endpoints execute bounded single-pass aggregate queries (`COUNT(*) FILTER (WHERE ...)`) per module instead of sequential full-table scans.
- Date-range filtering defaults to bounded windows (e.g., last 90 days / current academic year) on trend charts to avoid unbounded multi-year scans.
- Multi-sheet Excel/PDF/archive exports always execute asynchronously in Celery `imports_exports`, never blocking Gunicorn web workers.

---

## 7. Load & Stress Testing Strategy (`k6` Approved Tooling per `GOV-034`, `2026-11-27`)

| Test Type | Objective & Scenario |
|---|---|
| **Baseline Load Test** | Simulate normal daytime academic load (e.g., 50–100 concurrent active staff across 10 synthetic tenants browsing dashboards, QR lookups, tickets, bookings) for 30 minutes |
| **Peak Burst Test** | Simulate semester-start / lab-session rush (3x baseline concurrent booking requests + asset listing + analytics reloads) |
| **Concurrency Contention Test** | Target single asset/lab booking approvals & single consumable SKU deductions under 20+ simultaneous threads verifying zero race corruption (`409` cleanly handled) |
| **Stress & Saturation Test** | Ramp load until CPU/DB connection pool saturation to observe graceful `429`/`503` degradation and verify PgBouncer protects PostgreSQL from connection exhaustion |
| **Soak Test** | Multi-hour continuous run verifying zero memory leaks in Gunicorn/Celery/Next.js and zero PostgreSQL bloat/lock buildup |

---

## 8. Performance Acceptance Gates

1. **Internal / Pre-Pilot Gate:** Zero N+1 regressions in CI; concurrency tests pass under real PostgreSQL; baseline `k6`/`Locust` staging run meets **Mandatory Release Thresholds**.
2. **Pilot & General Release Gate:** Staging stress test verified with 10+ synthetic multi-campus tenants, `pg_stat_statements` reviewed with zero unindexed sequential scans on >10k-row tables, and Redis/Celery queue lag verified under synthetic burst.
