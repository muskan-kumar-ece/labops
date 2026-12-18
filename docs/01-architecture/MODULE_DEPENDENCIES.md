# LabOps — Module Dependencies & Boundaries

**Document Status:** Active (Wave 2 — Architecture)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md)  
**Architecture Decisions:** [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md)  
**Sibling Specifications:** [SYSTEM_ARCHITECTURE.md](./SYSTEM_ARCHITECTURE.md) | [MULTI_TENANCY_SPECIFICATION.md](./MULTI_TENANCY_SPECIFICATION.md) | [INTEGRATION_ARCHITECTURE.md](./INTEGRATION_ARCHITECTURE.md)

---

## 1. Purpose and Scope

This document defines authoritative entity ownership, dependency direction, permitted synchronous vs. asynchronous interfaces, and anti-circularity rules across all modules of the LabOps modular monolith:

- **Shared Platform Foundation:** `core`, `accounts`, `organizations`, `permissions`, `documents`, `outbox`
- **Operational Modules:** `labops`, `researchops`, `industryops`
- **Commercial & Cross-Cutting Modules:** `subscriptions`, `billing`, `notifications`, `analytics`, `reports`, `audit`, `integrations`, `platform_admin`

Every module shares one tenant workspace, identity model, permission engine, PostgreSQL database, and unified annual subscription.

---

## 2. Module Ownership & Authoritative Entity Registry

No entity may have two authoritative writers. Each table/entity is owned and mutated strictly by one module:

| Module | Authoritative Entities / Tables Owned | Write Authority |
|---|---|---|
| **Shared Foundation (`accounts`, `organizations`, `permissions`, `documents`, `outbox`)** | `users`, `user_sessions`, `invitations`, `tenants`, `campuses`, `departments`, `memberships`, `institution_relationships`, `roles`, `permissions`, `role_permissions`, `membership_roles`, `membership_permissions`, `platform_user_permissions`, `file_records`, `outbox_events`, `outbox_processed_consumers` | Owns identity, tenant workspace, org hierarchy, RBAC, files, outbox |
| **Subscriptions & Billing (`subscriptions`, `billing`)** | `subscription_plans`, `subscriptions`, `subscription_entitlements`, `billing_invoices`, `payment_transactions`, `api_idempotency_records`, `webhook_events`, `support_tickets` | Owns plan limits, subscription lifecycle, invoices, payment verification |
| **Audit (`audit`)** | `audit_logs`, `platform_audit_logs` | Append-only audit persistence via core service / outbox |
| **Notifications (`notifications`)** | `notifications`, `notification_preferences` | In-app notifications & email delivery state |
| **LabOps (`labops`)** | `laboratories`, `laboratory_types`, `asset_categories`, `assets`, `asset_documents`, `asset_transfers`, `asset_assignments`, `asset_status_history`, `maintenance_tickets`, `maintenance_assignments`, `maintenance_records`, `maintenance_attachments`, `calibration_providers`, `calibration_records`, `inventory_categories`, `consumables`, `inventory_locations`, `inventory_balances`, `stock_transactions`, `stock_adjustments`, `suppliers`, `purchase_records`, `bookings`, `booking_approvals`, `import_jobs` | Owns physical labs, assets, maintenance, calibration, stock ledger, bookings |
| **ResearchOps (`researchops`)** | `faculty_profiles`, `student_profiles`, `research_projects`, `research_project_members`, `project_guides`, `research_milestones`, `project_status_history`, `research_funding`, `funding_transactions`, `publications`, `publication_authors`, `patents`, `innovation_projects`, `prototype_records`, `project_documents` *(Foundational minimal `research_projects` table & read selector contract land in Phase 4 per `GOV-036` for LabOps FK integrity only; full ResearchOps implementation lands in Phase 5)* | Owns profiles, research/student/innovation projects, milestones, grants, IP |
| **IndustryOps (`industryops`)** | `companies`, `company_contacts`, `company_interactions`, `mou_agreements`, `mou_status_history`, `internship_opportunities`, `internship_applications`, `student_internships`, `faculty_industry_visits`, `sponsored_projects`, `expert_sessions`, `collaboration_outcomes`, `industry_documents` | Owns corporate partners, MoUs, internships, visits, sponsored projects, outcomes |
| **Analytics & Reports (`analytics`, `reports`)** | `data_exports` (and ephemeral Redis dashboard caches) | Read-only aggregations across modules + export jobs |
| **Platform Admin (`platform_admin`)** | No exclusive business tables; orchestrates Tier 1/2 governance via `subscriptions`/`billing`/`organizations` control-plane services | Audited cross-tenant provisioning & billing settlement |

---

## 3. Data Access Matrix & Dependency Matrix

### 3.1 Dependency Matrix

| Consumer \ Provider | Shared Core | Subscriptions / Billing | Audit | LabOps | ResearchOps | IndustryOps | Notifications | Outbox |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Shared Core** | — | Read entitlement status (middleware) | Service call | ✗ | ✗ | ✗ | ✗ | Writes events |
| **Subscriptions / Billing** | Depends on `tenants`, `users` | — | Writes audit | Reads counts (via quota interface) | Reads counts (via quota interface) | Reads counts (via quota interface) | ✗ (via Outbox) | Writes billing events |
| **LabOps** | Depends on `tenants`, `campuses`, `departments`, `memberships`, `documents`, `permissions` | Enforced via quota/status guard | Writes audit | — | Optional nullable FK `research_project_id` on `bookings`/`stock_transactions` (validates existence via ResearchOps read service) | ✗ | ✗ (via Outbox) | Writes `labops.*` events |
| **ResearchOps** | Depends on `tenants`, `campuses`, `departments`, `memberships`, `documents`, `permissions` | Enforced via quota/status guard | Writes audit | None in backend (`LabOps → ResearchOps` only; frontend composes read-only `GET /labops/bookings/` & `GET /labops/stock-transactions/` via `?research_project_id=` when permitted per `PO-M57-05`) | — | ✗ | ✗ (via Outbox) | Writes `researchops.*` events |
| **IndustryOps** | Depends on `tenants`, `campuses`, `departments`, `memberships`, `documents`, `permissions` | Enforced via quota/status guard | Writes audit | ✗ | Reads `student_profiles`; links/creates `research_projects` via ResearchOps service; links outcomes via FK | — | ✗ (via Outbox) | Writes `industryops.*` events |
| **Notifications** | Reads `users`, `memberships`, `tenants` | ✗ | ✗ | Subscribes to `labops.*` events | Subscribes to `researchops.*` events | Subscribes to `industryops.*` events | — | Consumes `outbox_events` |
| **Analytics & Reports** | Reads org hierarchy & `documents` | Reads plan status | Reads `audit_logs` | Read-only queries/services | Read-only queries/services | Read-only queries/services | ✗ | Cache invalidation consumer |
| **Integrations** | Uses shared contracts | Subscribes to billing | Writes audit | Orchestrates cross-module workflows | Orchestrates cross-module workflows | Orchestrates cross-module workflows | ✗ | Dispatches & handles events |

> **Critical Rule (`✗`):** No operational module (`LabOps`, `ResearchOps`, `IndustryOps`) directly imports or mutates internal models of `Notifications`, `Analytics`, `Reports`, or `Billing`, nor directly writes another operational module's tables.

---

## 4. Dependency Graph (Strict Acyclic Layering)

```mermaid
flowchart BT
    Core["Layer 0: Shared Foundation\n(core, accounts, organizations, permissions, documents, audit, outbox)"]
    Billing["Layer 1: Commercial Governance\n(subscriptions, billing)"]

    Lab["Layer 2A: LabOps\n(labs, assets, maintenance,\ncalibration, inventory, bookings)"]
    Res["Layer 2B: ResearchOps\n(profiles, projects, milestones,\nfunding, publications, patents)"]
    Ind["Layer 2C: IndustryOps\n(companies, mous, internships,\nsponsored_projects, outcomes)"]

    Int["Layer 3: Cross-Module & Async Consumers\n(integrations, notifications, analytics, reports)"]
    Admin["Layer 4: API Gateway & Control Plane\n(DRF v1 views, platform_admin)"]

    Billing --> Core
    Lab --> Core
    Lab --> Billing
    Res --> Core
    Res --> Billing
    Ind --> Core
    Ind --> Billing

    Ind -->|"Calls Public Service Contract\n(Link/Create ResearchProject,\nRead StudentProfile)"| Res
    Lab -->|"Validates Optional FK\n(research_project_id)"| Res

    Int --> Lab
    Int --> Res
    Int --> Ind
    Int --> Core
    Int --> Billing

    Admin --> Int
    Admin --> Lab
    Admin --> Res
    Admin --> Ind
    Admin --> Billing
```

### Why This Graph Has Zero Cycles
- **Base dependency direction:** `Layer 4 → Layer 3 → Layer 2 → Layer 1 → Layer 0`.
- **Operational module relationships (`Layer 2`):** Strictly unidirectional at the code-import level:
  - `IndustryOps → ResearchOps` (via `researchops.services` public interface only: looking up `student_profiles`, creating/linking a `research_project`, validating `publication_id`/`patent_id` for outcomes). `ResearchOps` **never imports `IndustryOps`**.
  - `LabOps → ResearchOps` (via `researchops.services` / `researchops.selectors` read-only project lookup to validate `bookings.research_project_id` or `stock_transactions.research_project_id` against the minimal foundational `researchops.ResearchProject` model introduced in Phase 4 per `GOV-036`; ResearchOps workflows/UI/dashboards remain Phase 5). `ResearchOps` **never imports `LabOps`** models directly!
  - Whenever `ResearchOps` needs laboratory utilization metrics or `IndustryOps` needs combined sponsorship outcomes, either `Analytics`/`Integrations` (`Layer 3`) composes both read services, or `Outbox` domain events (`Layer 3`) propagate updates asynchronously!

---

## 5. Module Independence & Cross-Module Integration Rules

Per [Master PRD Section 11.3](../labops-master-prd-architecture.md#L1054-L1062):
1. **LabOps operates standalone:** Registering labs, assets, maintenance, calibration, inventory, and general bookings requires zero `ResearchOps` or `IndustryOps` records.
2. **ResearchOps operates standalone:** Creating faculty/student projects, milestones, funding, publications, and patents requires zero `IndustryOps` or `LabOps` records.
3. **IndustryOps operates standalone:** Recording companies, contacts, MoUs, internships, visits, and expert sessions requires zero `ResearchOps` or `LabOps` records.
4. **Optional Explicit Cross-Module Links:** All cross-module FKs (`sponsored_projects.research_project_id`, `bookings.research_project_id`, `stock_transactions.research_project_id`, `collaboration_outcomes.research_project_id`) are **nullable** and **tenant-scoped via composite FKs**.

---

## 6. Authoritative Cross-Module Workflow: Industry-Sponsored IoT Prototype Project

This canonical workflow demonstrates how all three modules collaborate cleanly without duplicating records or violating module boundaries:

```mermaid
sequenceDiagram
    actor Officer as Industry / Placement Officer
    actor Faculty as Faculty Guide / PI
    actor Tech as Lab In-charge / Technician
    actor Dean as Principal / Director

    participant Ind as IndustryOps
    participant Res as ResearchOps
    participant Lab as LabOps
    participant Outbox as Outbox + Notifications
    participant Ana as Analytics / Dashboard

    Note over Officer,Ind: Phase 1 — Partnership & Sponsorship (IndustryOps)
    Officer->>Ind: Register Company + Contacts + active MoU
    Officer->>Ind: Create Sponsored Project ("IoT Smart Grid Prototype")
    Ind->>Res: Call researchops.services.create_project_for_sponsorship(...) inside atomic tx
    Res-->>Ind: Return research_project_id (FK stored on sponsored_projects)
    Ind->>Outbox: Enqueue industryops.sponsored_project.created (telemetry; no user alerts)

    Note over Faculty,Res: Phase 2 — Research Execution & Team (ResearchOps)
    Faculty->>Res: Assign Faculty Guide + Student Team (student_profiles) + Milestones
    Faculty->>Res: Record grant budget allocation (research_funding)
    Res->>Outbox: Enqueue researchops.project.updated / milestone events

    Note over Faculty,Lab: Phase 3 — Laboratory Resources & Usage (LabOps)
    Faculty->>Lab: Request Lab / Oscilloscope / IoT Kit Booking (research_project_id FK)
    Lab->>Res: Validate research_project_id belongs to same tenant & active state
    Lab-->>Lab: Verify no overlap (PostgreSQL EXCLUDE constraint)
    Tech->>Lab: Approve Booking + issue consumables (stock_transactions.research_project_id)
    Tech->>Lab: Log usage / report maintenance if fault occurs
    Lab->>Outbox: Enqueue labops.booking.approved / labops.maintenance.reported

    Note over Faculty,Ana: Phase 4 — Outcomes & Unified Reporting
    Faculty->>Res: Mark Milestones & Project COMPLETED; log Prototype & Patent
    Res->>Outbox: Enqueue researchops.project.completed
    Officer->>Ind: Record Collaboration Outcome referencing research_project_id & patent_id
    Ind->>Outbox: Enqueue industryops.outcome.recorded (telemetry; no user alerts)
    Outbox-->>Ana: Invalidate tenant analytics cache
    Dean->>Ana: View Unified Dashboard (1 Sponsored Project -> Research Output -> Lab Hours)
```

### Boundary Enforcement During This Workflow
1. **No Duplicate Records:** The IoT project title, team, and milestones live **once** in `research_projects`; `sponsored_projects` holds corporate sponsorship metadata (company, MoU, sponsorship terms) plus the explicit `research_project_id` FK.
2. **Synchronous vs. Asynchronous Split:**
   - **Synchronous (`transaction.atomic()`):** Creating `sponsored_projects` + bounded `researchops.services.create_project_for_sponsorship(...)` (`M6-PO-10-A1` enforcing caller `ScopeResolver`, `OWNED_ONLY` denial, `{DRAFT, PROPOSED}`, and `GOV-004` without granting general `researchops.projects.create`), validating `bookings.research_project_id`, and checking PostgreSQL `EXCLUDE` overlap constraints.
   - **Asynchronous (`outbox_events` → Celery):** Persisting `industryops.sponsored_project.*` and `industryops.outcome.recorded` as **telemetry-only (`recipient_membership_ids: []` — zero M6.6 `P0` user notifications per `M6-PO-10-F3-B`)**, dispatching user notifications where configured (LabOps/ResearchOps/`M6-PO-01`/`02`), logging secondary audit/timeline projections, and invalidating cached dashboard KPIs.

---

## 7. Transactional Outbox, Retry & Idempotency Rules

- **Authoritative Writer:** `apps.outbox` owns `outbox_events` and `outbox_processed_consumers`. Every domain service emits events via `OutboxService.publish(tenant_id, event_type, aggregate_type, aggregate_id, payload, idempotency_key)` inside the same `transaction.atomic()` block as the database mutation.
- **At-Least-Once Guarantee:** Workers lock rows via `SELECT ... FOR UPDATE SKIP LOCKED`, set transaction-local `tenant_context(event.tenant_id)`, and execute subscribed consumer handlers.
- **Retry & Dead-Letter:** Failures retry up to 5 times with exponential backoff; permanent failures transition to `DEAD_LETTER` and alert Sentry without blocking unrelated tenants' events.
- **Consumer Idempotency:** Each consumer atomically inserts `(consumer_name, outbox_event_id)` into `outbox_processed_consumers` (`UNIQUE` constraint) before applying side effects.
- *(Full schema, JSON payload envelope, and recovery workflows are specified in [INTEGRATION_ARCHITECTURE.md](./INTEGRATION_ARCHITECTURE.md).)*

---

## 8. Circular Dependency Prevention & Enforcement

To prevent the modular monolith from degenerating into a tangled codebase:

1. **Allowed Import Rules:**
   - `core` / `accounts` / `organizations` / `permissions` / `documents` / `audit` / `outbox`: Cannot import `labops`, `researchops`, `industryops`, `analytics`, `reports`, or `integrations`. (Exception: `subscriptions` queries tenant resource counts through a lightweight protocol/registry registered at startup rather than hard model imports, or via `integrations`/dedicated count queries).
   - `labops`, `researchops`, `industryops`: May import Shared Core (`Layer 0–1`); `industryops` and `labops` may import **only** `researchops.services` / `researchops.selectors` (never `researchops.models` directly for writes).
   - `researchops`: Never imports `labops` or `industryops`.
   - `analytics` / `reports` / `integrations`: May read across `labops`, `researchops`, and `industryops` selectors/services.
2. **Cross-Module Foreign Key Rule in Django:**
   - Foreign keys pointing across module boundaries (`bookings.research_project`, `sponsored_projects.research_project`, `collaboration_outcomes.research_project`) reference models via Django string app labels (`'researchops.ResearchProject'`) with `on_delete=models.PROTECT` (or `SET_NULL` where appropriate), avoiding Python module-level circular `import` statements.
3. **CI Enforcement:** Configure architectural boundary tests (e.g., `import-linter` contracts in Wave 6–7 CI) to fail builds on forbidden cross-module imports.

---

## 9. Future Module Expansion

| Expansion | Integration Placement | Impact on Existing Boundaries |
|---|---|---|
| **Student Self-Service Portal** | Auth endpoints in `accounts` + portal views in `researchops`/`industryops` linking `student_profiles.membership_id` | Zero schema rewrites; uses existing RBAC + RLS |
| **External Company Partner Portal** | Partner auth scope in `accounts` + restricted `industryops` endpoints via `source_channel` & `company_contacts` | Isolated partner RBAC; zero impact on `labops` or internal `researchops` |
| **Preventive Maintenance & Procurement** | New submodules inside `apps.labops` (`preventive_schedules`, `procurement_requests`) | Consumes `suppliers`, `assets`, `outbox`, and `notifications` cleanly |
| **Grant Lifecycle & Publication Indexing** | Extended submodules inside `apps.researchops` + external DOI/ORCID adapter in `apps.integrations` | External API calls isolated in `integrations` via Celery |
| **University Cross-Campus / Institutional Intelligence** | Extended read models inside `apps.analytics` (and optional opt-in federated layer if approved by future ADR) | Keeps core operational modules untouched |
