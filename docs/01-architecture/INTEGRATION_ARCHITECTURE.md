# LabOps — Integration Architecture

**Document Status:** Active (Wave 2 — Architecture)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)  
**Architecture Decisions:** [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-002`, `ADR-008`, `ADR-010`, `ADR-011`, `ADR-012`)  
**Sibling Specifications:** [SYSTEM_ARCHITECTURE.md](./SYSTEM_ARCHITECTURE.md) | [MODULE_DEPENDENCIES.md](./MODULE_DEPENDENCIES.md) | [MULTI_TENANCY_SPECIFICATION.md](./MULTI_TENANCY_SPECIFICATION.md)

---

## 1. Internal Module Integration

Within the LabOps modular monolith, modules communicate through two strictly governed mechanisms:

| Integration Pattern | When Used | Mechanism |
|---|---|---|
| **Synchronous Service Call + Relational FK** | Operations requiring immediate transactional consistency, validation, or user feedback in the same HTTP response | Caller invokes target module's public `services.py` / `selectors.py` inside `transaction.atomic()` (e.g., IndustryOps creating/linking a ResearchOps project; LabOps validating `research_project_id` on booking) |
| **Asynchronous Transactional Outbox** | Notifications, SLA alerts, secondary audit projections, analytics cache invalidation, async file cleanup, or post-commit reactions | Service writes `outbox_events` inside the **same** PostgreSQL transaction; Celery workers dispatch idempotent consumers after commit |

**Forbidden Pattern:** Synchronous HTTP calls between internal modules, direct cross-module SQL/ORM writes bypassing service contracts, or firing `.delay()` Celery tasks before DB commit without an `outbox_events` record.

---

## 2. Shared Identity Integration

All three operational modules consume one identity core without duplicating user, staff, or student records:

- **`users` & `memberships` (`accounts` / `organizations`):** Single source of authentication and institutional role assignments. Lab technicians, faculty PIs, guides, HODs, and industry officers are all `memberships` IDs (`created_by_membership_id`, `assigned_to_membership_id`, `principal_investigator_id`).
- **`faculty_profiles` (`researchops`):** 1:1 academic extension of `memberships`, usable across ResearchOps projects and IndustryOps expert/visit participation.
- **`student_profiles` (`researchops`):** Shared tenant-scoped participant directory used by **both** `researchops` (`research_project_members`) and `industryops` (`internship_applications`, `student_internships`) without creating licensed login accounts in MVP (`ADR-003`).

---

## 3. Cross-Module Foreign-Key Relationships

All cross-module relationships use explicit PostgreSQL composite foreign keys (`(tenant_id, target_id)`) so cross-tenant links are impossible:

| Source Table (Module) | Target Table (Module) | Column(s) & Nullability | Cardinality & Semantics |
|---|---|---|---|
| `sponsored_projects` (`industryops`) | `research_projects` (`researchops`) | `research_project_id UUID NULL` | Links industry sponsorship directly to its executed research/student/innovation project |
| `bookings` (`labops`) | `research_projects` (`researchops`) | `research_project_id UUID NULL` | Associates lab room or asset reservations with an active research project |
| `stock_transactions` (`labops`) | `research_projects` (`researchops`) | `research_project_id UUID NULL` | Attributes consumable usage to a research project for cost/utilization tracking |
| `collaboration_outcomes` (`industryops`) | `research_projects`, `publications`, `patents` (`researchops`) | `research_project_id UUID NULL`, `publication_id UUID NULL`, `patent_id UUID NULL` | Connects tangible research outputs back to company partnerships and MoUs |
| `asset_documents`, `maintenance_attachments`, `project_documents`, `industry_documents`, `calibration_records` | `file_records` (`documents`) | `file_record_id UUID NOT NULL` | Unified private S3 storage metadata & quota enforcement |

---

## 4. Transactional Outbox Architecture

```mermaid
flowchart LR
    Svc["Domain Service\n(@transaction.atomic)"] -->|"1. INSERT/UPDATE Domain Table"| DomTbl[("Module Table\n(e.g., sponsored_projects)")]
    Svc -->|"2. INSERT PENDING Event"| OutTbl[("outbox_events\n(PostgreSQL)")]
    Svc -.->|"3. on_commit() kick"| Broker[("Redis Broker")]
    Beat["Celery Beat\n(Every 10s Fallback Sweep)"] -->|"Kick Pending"| Broker
    Broker --> Worker["Outbox Dispatcher\n(Celery Worker)"]
    Worker -->|"4. FOR UPDATE SKIP LOCKED"| OutTbl
    Worker -->|"5. Deduplicate + Execute\ninside tenant_context()"| Consumers["Registered Consumers\n(Notifications, Audit, Cache, Sync)"]
    Consumers -->|"6. Insert Receipt"| Dedup[("outbox_processed_consumers")]
```

### Why Transactional Outbox Is Mandatory
If a booking is approved or a sponsored project is created and PostgreSQL rolls back—or Redis temporarily restarts right after commit—plain Celery `.delay()` calls either emit ghost notifications for rolled-back data or lose events forever. Persisting `outbox_events` in the same ACID PostgreSQL transaction makes event emission atomic with business state.

---

## 5. Event Schema

### 5.1 `outbox_events` Table Schema (`ADR-010`)

| Column | Type | Constraints | Purpose |
|---|---|---|---|
| `id` | `UUID` | Primary Key | Globally unique event identifier |
| `tenant_id` | `UUID` | Nullable only for platform-global events; indexed | Tenant RLS & worker context binding |
| `event_type` | `VARCHAR(120)` | Not Null | Canonical `<module>.<entity>.<verb>` event name |
| `aggregate_type` | `VARCHAR(80)` | Not Null | Root entity type (e.g., `research_project`, `booking`) |
| `aggregate_id` | `UUID` | Not Null | Root entity UUID |
| `payload` | `JSONB` | Not Null | Schema-versioned payload envelope |
| `idempotency_key` | `VARCHAR(160)` | Not Null; partial unique indexes per tenant `(tenant_id, event_type, idempotency_key)` & platform-global (`WHERE tenant_id IS NULL`) | Producer deduplication key |
| `processing_status` | `VARCHAR(24)` | Not Null (`PENDING`, `PROCESSING`, `PROCESSED`, `FAILED`, `DEAD_LETTER`) | Delivery state |
| `retry_count` | `INTEGER` | Not Null, default `0` | Attempt counter |
| `next_retry_at` | `TIMESTAMPTZ` | Not Null, default `now()` | Exponential backoff gate |
| `last_error` | `TEXT` | Not Null, default `''` | Sanitized error diagnostic |
| `created_at` | `TIMESTAMPTZ` | Not Null, default `now()` | Event emission timestamp |
| `processed_at` | `TIMESTAMPTZ` | Nullable | Final completion timestamp |

### 5.2 Standard Event JSON Envelope

```json
{
  "schema_version": 1,
  "event_id": "019370a2-9f41-7000-8b2d-5e41c7d89012",
  "event_type": "industryops.sponsored_project.created",
  "tenant_id": "c7c9a8d2-1122-4a9b-9001-0123456789ab",
  "correlation_id": "req-88f12c9a",
  "occurred_at": "2026-11-27T16:15:00Z",
  "actor": {
    "user_id": "a1b2c3d4-...",
    "membership_id": "e5f6a7b8-..."
  },
  "data": {
    "sponsored_project_id": "...",
    "company_id": "...",
    "mou_id": "...",
    "research_project_id": "...",
    "status": "PROPOSED"
  }
}
```
*(Per `M6-PO-10-F2`, M6.6 event payloads MUST omit `sponsorship_amount_paise`, SOW file metadata, B2B contact PII, and student PII.)*

### 5.3 MVP Domain Event Catalog

| Event Type | Producer Module | Primary Consumer(s) |
|---|---|---|
| `labops.asset.status_changed` | `labops` | `notifications`, `analytics`, `bookings` (impact alert handler) |
| `labops.maintenance.reported` / `.assigned` / `.closed` | `labops` | `notifications`, `analytics` |
| `labops.calibration.due_soon` / `.overdue` | `labops` (Beat) | `notifications` |
| `labops.inventory.low_stock` | `labops` | `notifications`, `analytics` |
| `labops.booking.requested` / `.approved` / `.rejected` / `.cancelled` | `labops` | `notifications`, `analytics` |
| `labops.import.completed` | `labops` (Worker) | `notifications`, `analytics`, `audit` |
| `researchops.project.created` / `.approved` / `.completed` | `researchops` | `notifications`, `analytics` |
| `researchops.milestone.approaching` / `.overdue` | `researchops` (Beat) | `notifications`, `analytics` |
| `industryops.mou.expiring` | `industryops` (Beat) | `notifications` |
| `industryops.sponsored_project.created` / `.completed` / `.cancelled` | `industryops` | `analytics`, `audit` (`M6-PO-10-F3-B`: **telemetry-only**, `recipient_membership_ids: []`, zero M6.6 `P0` user notifications) |
| `industryops.internship.deadline_approaching` | `industryops` (Beat) | `notifications` |
| `industryops.outcome.recorded` | `industryops` | `analytics`, `audit` (`M6-PO-10-F3-B`: **telemetry-only**, `recipient_membership_ids: []`, zero M6.6 `P0` user notifications) |
| `billing.subscription.activated` / `.renewal_due` / `.grace_entered` / `.expired` | `billing` / `subscriptions` | `notifications`, `analytics` cache invalidation |

---

## 6. Event Publishing

All services publish via one helper (`OutboxService.publish`) invoked inside `transaction.atomic()`:
1. Validates caller is inside an active database transaction (`transaction.get_connection().in_atomic_block`).
2. Builds the versioned JSON envelope with `correlation_id` from request/task context.
3. Inserts `outbox_events` (`status = 'PENDING'`).
4. Registers `transaction.on_commit(lambda: dispatch_outbox_event.delay(str(event.id)))` as a low-latency hint (if Redis fails right at `on_commit`, the periodic Beat sweep picks up `PENDING` rows within 10–15 seconds automatically).

---

## 7. Event Consumers

- Consumer handlers register cleanly in `apps/integrations/consumers.py` (mapping `event_type` → list of named consumer functions, e.g., `notifications.handle_event`, `analytics.invalidate_cache`, `labops.flag_impacted_bookings`).
- Each event batch sets `tenant_context(event.tenant_id)` before invoking any consumer touching Tier 2/3 tables.
- Platform-global events (`tenant_id IS NULL`) route only to platform handlers and never touch Tier 3 tenant operational tables.

---

## 8. Retry Strategy

| Attempt | Backoff Delay (with ±20% jitter) | Status on Failure |
|---|---|---|
| Initial + Retry 1 | `10s` | `FAILED` |
| Retry 2 | `30s` | `FAILED` |
| Retry 3 | `120s` (2 min) | `FAILED` |
| Retry 4 | `600s` (10 min) | `FAILED` |
| Retry 5 | `1800s` (30 min) | `FAILED` |
| After Retry 5 | — | `DEAD_LETTER` + Sentry Alert |

Transient network/SMTP/Redis errors trigger retries; deterministic schema/validation bugs skip futile retries or fail to `DEAD_LETTER` quickly with diagnostic context (`last_error` scrubbed of secrets/PII).

---

## 9. Idempotency

LabOps enforces idempotency at three layers:
1. **Producer Idempotency (`outbox_events.idempotency_key`):** Unique `(event_type, idempotency_key)` ensures retries of a request or daily Beat sweeps (e.g., `calibration.due_soon:{asset_id}:{due_date}:7d`) never enqueue duplicate outbox events.
2. **Consumer Idempotency (`outbox_processed_consumers`):** Each consumer runs inside its own atomic sub-transaction:
   - Inserts `(consumer_name, outbox_event_id)` into `outbox_processed_consumers` (`UNIQUE` constraint).
   - If `IntegrityError` occurs (already processed), consumer skips gracefully.
   - Otherwise executes handler (sending notification / invalidating cache) and commits.
3. **API Idempotency (`Idempotency-Key` header):** Supported on sensitive creation/billing endpoints (`payment_transactions`, `billing_invoices`, `stock_transactions`, `sponsored_projects`).

---

## 10. Dead-Letter Handling

- Events exceeding `max_retries = 5` transition to `processing_status = 'DEAD_LETTER'`.
- Monitoring alerts via Sentry (`level='error'`, tags: `event_type`, `tenant_id`, `outbox_event_id`, never full payload PII).
- Platform engineering / operations exposes a replay management command & Platform Control Plane action to inspect `last_error`, fix root cause (e.g., invalid template or transient provider outage), and reset `processing_status = 'PENDING'`, `retry_count = 0`, `next_retry_at = now()`.

---

## 11. Notification Integration

- `notifications` subscribes to `labops.*`, `researchops.*`, `industryops.*`, and `billing.*` events.
- Consumer resolves eligible recipients using RBAC + campus/department scope + `notification_preferences` (e.g., Lab In-charges of the asset's lab/department for `labops.maintenance.reported`; Institution Owners & Billing Contacts for `billing.subscription.grace_entered`).
- Writes `notifications` (in-app) immediately inside `tenant_context`, then enqueues actual SMTP/API delivery onto the `notifications` Celery queue so slow email providers never stall outbox dispatching.

---

## 12. Analytics Integration

- Operational mutations and outbox consumers publish cache-invalidation signals to Redis keys `labops:v1:t:{tenant_id}:analytics:*`.
- Keeps KPI dashboards responsive without complex CDC pipelines or stale warehouse drift in MVP.

---

## 13. File / Document Integration

- `apps/documents` is the **single authoritative owner** of `file_records` and S3 pre-signing.
- `labops`, `researchops`, `industryops`, and `reports` never call `boto3` directly; they store `file_record_id` FK references and invoke `documents.services` for upload URL creation, quota accounting (`SUM(size_bytes)` against `max_storage_bytes`), permission-checked signed download URLs, and deletion cleanup.

---

## 14. Future External API Integrations

All future external providers sit behind clean adapters inside `apps/integrations/providers/`:
- **Payment Gateways (e.g., Razorpay):** Webhook receiver verifies HMAC signature, stores raw payload idempotently in `webhook_events` (`UNIQUE (provider, external_event_id)`), and updates `payment_transactions` via `billing.services`.
- **SSO (Google / Entra / SAML / OIDC):** Pluggable identity verifier inside `accounts`, mapping verified email/subject to existing invite-provisioned `users` & `memberships`.
- **Messaging (WhatsApp / SMS) & External Research APIs (ORCID/CrossRef):** Implemented as asynchronous Celery adapters behind `notifications` and `researchops` so external outages never block core HTTP API requests.

---

## 15. Failure Recovery

- **Stuck `PROCESSING` Rows (Worker Crash / OOM):** `outbox_events` includes `locked_at` / lease timeout (`next_retry_at = now() + 5 minutes` while `PROCESSING`); if a worker dies mid-batch, rows automatically become claimable again after lease expiry.
- **Redis Outage:** Outbox rows accumulate safely in PostgreSQL `PENDING` state; once Redis recovers, Celery Beat sweep drains the backlog in chronological order.
- **Database Migration / Schema Rollout:** Add new optional event payload fields safely; consumers tolerate older `schema_version` payloads during rolling deploys.

---

## 16. End-to-End Example Event Flows (Sync vs. Async)

### Flow 1 — Research Project Creation
- **Synchronous (`transaction.atomic`):** Validate caller permission (`researchops.projects.create`), department/campus FK, `GOV-004` project-type quota (`max_research_projects` / `max_student_projects` / dedicated `max_innovation_projects` per `2026-12-29` `G4-Q1`–`Q3`/`Q7`, with `{DRAFT, CANCELLED, REJECTED}` exempt; merged in `P7.2` `PR #36` `12d1da53` & `P7.4` `main` `a2ff0a96`, keeping pre-rollout staging `G4-Q7` `--verify-only` check required before live activation), and guide/member memberships → insert `research_projects`, initial `project_status_history`, `research_project_members`, `project_guides` → insert `outbox_events` (`researchops.project.created`).
- **Asynchronous (`Outbox -> Celery`):** Notify assigned Faculty Guide and HOD (`notifications`), record secondary activity feed, invalidate `analytics` research KPI cache.

### Flow 2 — Industry-Sponsored Project Creation (`M6-PO-05` & `M6-PO-10`)
- **Synchronous (`transaction.atomic`):** Enforce mandatory `Idempotency-Key` + PostgreSQL transaction advisory lock (`M6-PO-10-F1-A`) → validate `industryops.sponsored_projects.manage` (`403` for `OWNED_ONLY` or missing perm) + non-`INACTIVE` `company_id` + enclosing `mou_id` (`M6-PO-10-D3`) + `M6-PO-10-B1`/`B2-C1` org scope + `sponsorship_amount_paise > 0` → under deterministic lock ordering (`Idempotency Advisory Lock → existing ResearchProject [FOR UPDATE] → Quota entitlement/project counts [if inline PROPOSED] → Company/MoU → SponsoredProject`), IndustryOps either links an existing eligible `research_projects` row (`M6-PO-10-C2-B`: exact org scope match, `{DRAFT..ON_HOLD}` or `COMPLETED` for historical backfill) or invokes `researchops.services.create_project_for_sponsorship(...)` (`M6-PO-10-A1`/`C1-B`: bounded internal adapter enforcing `ScopeResolver`, `OWNED_ONLY` denial, `{DRAFT, PROPOSED}`, and `GOV-004` without requiring `researchops.projects.create`) → insert `sponsored_projects` + `AuditService` event → insert `outbox_events` (`industryops.sponsored_project.created`, key `spon_cr:{sponsored_project_id}`, zero amounts/SOW/PII).
- **Asynchronous (`Outbox -> Celery`):** Per `M6-PO-10-F3-B`, M6.6 outbox events are **telemetry-only (`recipient_membership_ids = []`; zero M6.6 `P0` user In-App or Email notifications)**; outbox workers record consumer idempotency and invalidate cross-module analytics cache cleanly.

### Flow 3 — Lab Booking for a Research Project

```mermaid
sequenceDiagram
    actor PI as Faculty / Researcher
    participant LabAPI as LabOps Booking API
    participant ResSvc as ResearchOps Selector
    participant PG as PostgreSQL (RLS + EXCLUDE)
    participant Worker as Celery Outbox + Notifications

    Note over PI,PG: Synchronous Transaction
    PI->>LabAPI: POST /api/v1/labops/bookings/ (asset_id, research_project_id, starts_at, ends_at)
    LabAPI->>ResSvc: Verify research_project_id exists in tenant & active
    LabAPI->>PG: Check asset.operational_status == ACTIVE & is_bookable
    LabAPI->>PG: Insert booking (status=PENDING) + outbox (labops.booking.requested)
    LabAPI-->>PI: 201 Created (PENDING)

    Note over LabAPI,PG: Synchronous Approval (With DB Overlap Lock)
    LabAPI->>PG: BEGIN; SELECT booking/lab locks FOR UPDATE
    LabAPI->>PG: Check FOLLOW_LAB_LOCK & UPDATE status = APPROVED
    alt Overlap Detected (EXCLUDE USING gist)
        PG-->>LabAPI: ExclusionViolation -> 409 Conflict
    else No Overlap
        LabAPI->>PG: Insert booking_approvals + outbox (labops.booking.approved) -> COMMIT
    end

    Note over PG,Worker: Asynchronous Post-Commit
    PG-->>Worker: Dispatch labops.booking.approved
    Worker->>Worker: Notify PI (In-App + Email) & invalidate utilization cache
```

### Flow 4 — Asset Maintenance Affecting an Existing Booking (`Workflow B` / `P7.3`)
- **Controlled QR Scan Entry (`FND-P7-06`):** Printed asset QR SVGs encode `<LABOPS_PUBLIC_APP_URL | FRONTEND_ORIGIN>/q/{qr_identifier}` cleanly via `apps.labops.qr.build_asset_qr_url`. Next.js route `/q/[qrIdentifier]` fails closed behind SSR authentication/MFA and `ScopeResolver` checks (`labops.assets.view`) without revealing cross-tenant QR existence.
- **Synchronous (`transaction.atomic` under canonical `Quota -> Laboratory -> Asset -> MaintenanceTicket -> Booking` lock order, `FND-P7-08`):** Technician or user reports fault (`POST /api/v1/labops/maintenance/`) and Lab In-charge transitions asset to `UNDER_MAINTENANCE` (`asset_status_history` written) → `bookings` query identifies upcoming `APPROVED` / `PENDING` bookings (`ends_at > now()`) on that asset (never cancelling them, leaving `CHECKED_IN` untouched), sets `impact_flagged = true`, blocks new booking approvals for the unavailable resource, resolves deduplicated recipients (`requested_by_membership_id` + active ResearchProject PI and assigned `project_guides` via `apps.researchops.selectors.get_research_project_stakeholder_membership_ids`, omitting student/financial PII), and emits `labops.asset.status_changed` + `labops.booking.impact_flagged` (keyed uniquely per outage transition/cycle so repeat outages publish cleanly while duplicate delivery remains idempotent).
- **Restoration Reconciliation (`FND-P7-07`):** Closing/cancelling maintenance or restoring an asset/laboratory runs `reconcile_restored_bookings_for_resource` inside the same canonical lock transaction (`asset.operational_status == ACTIVE`, `asset.is_bookable == True`, and parent laboratory `FOLLOW_LAB_LOCK` unobstructed) to clear `impact_flagged = false`, record `labops.booking.impact_cleared` audit history, and emit idempotent restoration notifications.
- **Asynchronous (`Outbox -> Celery`):** Outbox consumer creates deduplicated in-app and email notifications for active affected booking requesters, ResearchProject PIs, and active guides (`Notification(idempotency_key)` uniqueness).

### Flow 5 — Subscription Expiration
- **Scheduled Sweep (Celery Beat → Daily Billing Job):**
  1. Queries subscriptions where `status = 'ACTIVE'` and `expires_at < now()` → transitions **synchronously** to `GRACE_PERIOD` (`15-day` restricted-access grace per `GOV-005` `APPROVED` `2026-11-27`), emits `billing.subscription.grace_entered` into `outbox_events`.
  2. Queries subscriptions where `status = 'GRACE_PERIOD'` and `expires_at + make_interval(days => grace_period_days) < now()` → transitions **synchronously** inside control-plane transaction to `EXPIRED_RESTRICTED` (updating `tenants.status = 'EXPIRED_RESTRICTED'`; post-grace policy remains `PENDING` under `GOV-005`), emits `billing.subscription.expired`.
- **Synchronous Request Effect:** Upon entering **either** `GRACE_PERIOD` or `EXPIRED_RESTRICTED`, subsequent operational `POST`/`PUT`/`PATCH`/`DELETE` requests from that tenant hit `SubscriptionGuard` and receive `403 SUBSCRIPTION_EXPIRED`, while read routes, `/billing/`, `/api/v1/organization/exports/`, and `/auth/*` remain accessible and **zero data is deleted**.
- **Asynchronous (`Outbox -> Celery`):** Sends renewal/expiry alert emails to Institution Owner, Billing Contact, and Platform Admin, and invalidates cached subscription status key `labops:v1:t:{tenant_id}:sub:state`.
