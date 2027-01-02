# LabOps — Subscription & Billing Specification

**Document Status:** Active (Wave 4 — Commercial & Billing Architecture; `GOV-004` `2026-12-29` Policy Synced)
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 7`, `Sec 14`)  
**Architecture & DB Contracts:** [ARCHITECTURE_DECISIONS.md](../00-project-foundation/ARCHITECTURE_DECISIONS.md) (`ADR-003`, `ADR-005`, `ADR-012`) | [DATA_DICTIONARY.md](../02-database/DATA_DICTIONARY.md) | [DATABASE_CONSTRAINTS.md](../02-database/DATABASE_CONSTRAINTS.md)  
**Security & Business Rules:** [AUTHENTICATION_AUTHORIZATION.md](../03-security/AUTHENTICATION_AUTHORIZATION.md) | [BUSINESS_LOGIC_SPECIFICATION.md](./BUSINESS_LOGIC_SPECIFICATION.md)

---

## 1. Purpose & Non-Negotiable Commercial Architecture

This specification governs commercial subscriptions, configurable entitlements, GST invoicing, manual bank-transfer settlement, lifecycle transitions, and post-expiration data protection.

### Locked Commercial Invariants & Approved Governance Framework
1. **Unified All-in-One Product (`ADR-012`):** `LabOps`, `ResearchOps`, and `IndustryOps` are **one unified product**. Every paid and pilot subscription unlocks **all three modules** simultaneously (`subscription_plans.includes_all_modules = true` enforced by PostgreSQL `CHECK` constraint).
2. **Zero Module Unbundling:** Never create module-exclusive plans disabling one of the three modules (`Starter`, `Growth`, `Professional`, and `Enterprise` all include all three modules per `GOV-002`, `APPROVED`).
3. **Approved Pricing & Tier Framework (`GOV-001`–`GOV-006`):**
   - **Hybrid Annual Pricing Model (`GOV-001`, `APPROVED`):** Base annual subscription pricing based on institution size + tier-based capacity limits + optional independently purchasable resource add-ons (`GOV-003`).
   - **Four Subscription Tiers (`GOV-002`, `APPROVED`):** `Starter`, `Growth`, `Professional`, and `Enterprise` (differentiated by institutional capacity, resource limits, support, and advanced capabilities).
   - **Tax-Exclusive Pricing Display (`GOV-006`, PO Approved `2026-11-27` — CA Verification Outstanding):** Display base subscription prices before GST, itemize applicable GST separately, and display the final payable amount (`tax_inclusive = false`).
   - **Approved & Unresolved `GOV-003` / `GOV-004` / `GOV-005` / `GOV-006` Boundaries (`PROPOSED — VALIDATION REQUIRED` / `PENDING`):** Under **`GOV-004` (`2026-12-29` `G4-Q1`–`Q3`, `G4-Q6`–`Q7` `APPROVED`; `P7.2` `PR #36` & `P7.4` `PR #38`/`#37` merged on `main` `a2ff0a96`, subject to pre-rollout staging `G4-Q7` `--verify-only` check before live activation):** `INNOVATION` projects use dedicated `max_innovation_projects` (`G4-Q1`), `NON_QUOTA_CONSUMING_PROJECT_STATUSES = {DRAFT, CANCELLED, REJECTED}` applies uniformly across all 3 project types (`COMPLETED` retains quota, `G4-Q2`), the `INNOVATION` `DRAFT`-only freeze is lifted (`G4-Q3`), RBAC and zero-seat non-login `student_profiles` remain unchanged (`G4-Q6`), and existing active subscriptions require `max_innovation_projects` provisioning or controlled auditable backfill prior to fail-closed enforcement without ever treating missing/malformed entitlements as unlimited (`G4-Q7`). Under `GOV-003`, `max_assets` non-retired counting (`operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')`, `APPROVED` `2026-12-01`) and `max_companies` non-`INACTIVE` counting (`PROSPECT`/`ACTIVE`, `M6-PO-04` Option A `APPROVED` `2026-12-14`) are approved while `GOV-003` stays `PENDING` overall. **Explicitly Remaining `PENDING`:** Exact annual tier prices (`GOV-001`), **commercial tier numeric limits across `Starter`/`Growth`/`Professional`/`Enterprise` (`G4-Q4` / `GOV-003`)**, **capacity add-on packaging, quantities, SKUs & INR unit pricing (`G4-Q5` / `GOV-003`)**, numeric `max_assets` & `max_companies` tier limits, optional `max_student_profiles` guardrail, post-grace access/suspension policy (`GOV-005`), GST rate (`gst_rate_bps`), and `sac_code` (`GOV-006`/`GOV-007`) remain unconfirmed and database/config-driven without hardcoding.

---

## 2. Subscription Model (`P0`)

| Attribute | Rule | Backing Table / Mechanism |
|---|---|---|
| **Billing Frequency & Model** | Hybrid annual institutional billing (`billing_interval = 'ANNUAL'`, `GOV-001` `APPROVED`): base annual subscription by institution size + tier capacity limits + optional independent resource add-ons (`GOV-003`) | `subscription_plans`, `subscriptions`, `subscription_entitlements` |
| **Tier Catalog (`GOV-002` `APPROVED`)** | `Starter`, `Growth`, `Professional`, `Enterprise` (plus time-bound `PILOT`), all including `LabOps`, `ResearchOps`, `IndustryOps` | `subscription_plans` (`STARTER`, `GROWTH`, `PROFESSIONAL`, `ENTERPRISE`, `PILOT`) |
| **Tenant Granularity** | One subscription per independently governed `Tenant` (1 college OR 1 centrally governed multi-campus university; affiliated colleges maintain separate tenants & subscriptions) | `subscriptions` (`uq_sub_active_per_tenant`) |
| **Multi-Campus Universities** | Supported via `max_campuses` entitlement and `Enterprise` / custom agreements (`custom_annual_price_paise`) | `subscription_entitlements`, `subscriptions` |
| **Configurability** | Plan prices (`base_price_paise`), add-on unit capacity adjustments, tax rates, grace period (`grace_period_days`), and all quota values are DB-driven records, never hardcoded application constants | `subscription_plans`, `subscription_entitlements` |

---

## 3. Plan Entitlements & Quota Counting Rules (`P0`)

All entitlements are enforced **server-side** inside `@transaction.atomic()` guards (`ADR-005`, `ADR-012`), **never treating missing entitlements silently as unlimited (`GOV-004` `G4-Q7`)**. Under **`GOV-003`** (overall status `PENDING`; partial PO approvals), **institutions can purchase additional individual resource capacity independently without upgrading their entire subscription tier** (`APPROVED` `2026-11-27`, modifying effective per-tenant `subscription_entitlements.limit_value` cleanly — subject to approved configurable boundaries during engineering while **`G4-Q5` commercial add-on packaging/quantities/INR pricing & SKUs remain `PENDING`**), non-retired `max_assets` excludes `DECOMMISSIONED`/`DISPOSED` assets while preserving retired records (`APPROVED` `2026-12-01`), and `max_companies` counts `PROSPECT` and `ACTIVE` companies (`<> 'INACTIVE'`) while preserving `INACTIVE` history, enforcing reactivation quota & normalized company-name uniqueness, and excluding `company_contacts` (`M6-PO-04` Option A `APPROVED` `2026-12-14`). Under **`GOV-004` (`2026-12-29` `G4-Q1`–`Q3`, `G4-Q6`–`Q7` `APPROVED` — queued for `P7.2`/`P7.4` implementation):** `FACULTY_RESEARCH`, `STUDENT_PROJECT`, and `INNOVATION` each consume strictly separate keys (`max_research_projects`, `max_student_projects`, **`max_innovation_projects`**) excluding `{DRAFT, CANCELLED, REJECTED}` (`COMPLETED` continues consuming quota) after guaranteeing active subscriptions hold `max_innovation_projects` via provisioning or controlled auditable backfill (`G4-Q7`), while **commercial tier numeric limits (`G4-Q4`), optional `max_student_profiles` guardrail, and add-on pricing (`G4-Q5`) remain `PENDING` / unresolved**:

| Entitlement Key | Resource Governed | Counting Rule (What Consumes Quota) & Approval State | Proposed Illustrative Defaults *(Unconfirmed — `PENDING`)* |
|---|---|---|---|
| `max_campuses` | `campuses` | Count of `campuses` where `status = 'ACTIVE'` *(numeric limits `PENDING`)* | Illustrative only — Tier numeric caps unresolved (`GOV-003`) |
| `max_staff_users` | `memberships` (Staff/Operators) | Count of `memberships` where `status IN ('INVITED', 'ACTIVE') AND counts_toward_seat_limit = true` *(excludes `student_profiles` per `ADR-003` & `G4-Q6`)* | `25` / `75` / `200` / Custom *(Unresolved `PROPOSED` hypotheses only)* |
| `max_laboratories` | `laboratories` | Count of `laboratories` where `status <> 'INACTIVE'` | Unresolved (`GOV-003`) |
| `max_assets` | `assets` | **Counting Rule `APPROVED` (`GOV-003`, `2026-12-01`):** Count assets where `operational_status NOT IN ('DECOMMISSIONED', 'DISPOSED')` *(all other lifecycle states count; decommissioned/disposed records remain preserved without deletion; applied consistently in usage calculations, advisory-locked quota reservations, bulk import & lifecycle transitions)*; numeric tier limits remain **`PENDING`** (`GOV-003`) | Unresolved — Numeric tier limits (`PENDING` under `GOV-003`) |
| `max_research_projects` | `research_projects` (`FACULTY_RESEARCH`) | **Approved (`GOV-004` `2026-11-27` & `G4-Q2` `2026-12-29`):** Counts `FACULTY_RESEARCH` excluding `NON_QUOTA_CONSUMING_PROJECT_STATUSES = {DRAFT, CANCELLED, REJECTED}` (`COMPLETED` continues consuming quota; never shares `STUDENT_PROJECT` or `INNOVATION`) | Unresolved commercial tier caps (`G4-Q4` **`PENDING`**) |
| `max_student_projects` | `research_projects` (`STUDENT_PROJECT`) | **Approved (`GOV-004` `2026-11-27` & `G4-Q2` `2026-12-29`):** Counts `STUDENT_PROJECT` excluding `NON_QUOTA_CONSUMING_PROJECT_STATUSES = {DRAFT, CANCELLED, REJECTED}` (`COMPLETED` continues consuming quota; never consumes `max_research_projects` or `max_innovation_projects`) | Unresolved commercial tier caps (`G4-Q4` **`PENDING`**) |
| `max_innovation_projects` | `research_projects` (`INNOVATION`) | **Approved Policy (`GOV-004` `G4-Q1`/`G4-Q2`/`G4-Q3`/`G4-Q7`, `2026-12-29`):** `P7.2 Stage 1` (`G4-Q7`) adds `SubscriptionEntitlement.source` provenance (`PLAN_DEFAULT`, `TENANT_OVERRIDE`, `LEGACY_UNKNOWN` via `subscriptions/0003`), removes the silent fallback `25` for explicit non-bootstrap plans, enforces valid `max_innovation_projects` on payment/plan activations, and provides the transactional `provision_innovation_entitlements` CLI (`--dry-run` / `--verify-only` / audited backfill across `ACTIVE_LIKE_SUBSCRIPTION_STATUSES`). **Pending `P7.2 Stage 2`/`P7.4` Implementation:** Runtime `INNOVATION` quota counter registration & `DRAFT`-only unlock (`NON_QUOTA_CONSUMING_PROJECT_STATUSES = {DRAFT, CANCELLED, REJECTED}`; `COMPLETED` continues consuming quota; current runtime stays `403 GOVERNANCE_POLICY_PENDING` until Stage 2 / `P7.4` lands). | Unresolved commercial tier caps (`G4-Q4` **`PENDING`**) & add-on pricing (`G4-Q5` **`PENDING`**) |
| `max_companies` | `companies` | **Counting Rule `APPROVED` (`M6-PO-04` Option A, `2026-12-14`):** Count companies where `status IN ('PROSPECT', 'ACTIVE')` (`<> 'INACTIVE'`). `INACTIVE` companies do not count while preserving historical records; both creation (`PROSPECT`/`ACTIVE`) and reactivation (`INACTIVE → PROSPECT \| ACTIVE`) enforce advisory-locked `subscription_entitlements` quota headroom; tenant-scoped normalized company name uniqueness enforced; `company_contacts` consume `0` company quota; add-ons expand capacity without tier upgrade. Numeric tier limits remain **`PENDING`** (`GOV-003`) | Unresolved — Numeric tier limits (`PENDING` under `GOV-003`) |
| `max_storage_bytes` | `file_records` | `SUM(size_bytes)` where `upload_status IN ('PENDING_UPLOAD', 'AVAILABLE')` | Unresolved (`GOV-003`) |
| `max_student_profiles` | `student_profiles` | **Optional guardrail (`PENDING`, `GOV-003`):** proposed configurable/unlimited in MVP; per `ADR-003`, `student_profiles` require no MVP login and consume **zero** `max_staff_users` seats | Optional configurable / unlimited *(Unresolved `GOV-003`)* |
| **Support Level, Exports, History** | Operational & differentiation capabilities | Differentiated across tiers by institutional capacity, resource limits, support, and advanced capabilities (`GOV-002`); self-service `data_exports` and all 3 modules included across all tiers | Included across all tiers (`Accepted`) |

**Quota Breach Behavior:** Attempting to create/import beyond a hard limit returns `403 QUOTA_EXCEEDED` with structured details (`entitlement_key`, `limit`, `current_usage`), preserving existing records cleanly.

---

## 4. Billing & Settlement Architecture

### 4.1 MVP Payment Workflow (`P0` — Invoice & Manual Bank Transfer)
Automated gateways (e.g., Razorpay) are **`OUT OF SCOPE` / Deferred (`P2`)** for initial launch unless approved later (`Master PRD Sec 14`, `webhook_events` kept ready).

```mermaid
sequenceDiagram
    actor Owner as Institution Owner / Finance
    actor Admin as Platform Super Admin
    participant CP as Platform Control Plane (platform_admin + MFA)
    participant DB as PostgreSQL (Tier 2)
    participant Outbox as Outbox & Email

    Owner->>Admin: 1. Request Subscription / Select Tier + Optional Add-Ons
    Admin->>CP: 2. Create Tenant + Subscription (PENDING_ACTIVATION) + SubscriptionEntitlements
    CP->>DB: 3. Generate BillingInvoice (status=ISSUED, tax_exclusive itemized GST config)
    CP-->>Outbox: Email Invoice PDF to billing_email
    Owner->>Owner: 4. Execute NEFT / RTGS / IMPS Bank Transfer
    Owner->>Admin: 5. Share UTR / Payment Advice (or submit ref)
    Admin->>CP: 6. Record PaymentTransaction & Verify Settlement
    CP->>DB: BEGIN; Update Payment=VERIFIED, Invoice=PAID, Subscription=ACTIVE (12 months), Tenant=ACTIVE
    CP->>DB: Write platform_audit_logs + billing.subscription.activated
    CP->>DB: COMMIT
    Outbox-->>Owner: Send Activation Receipt Email
```

### 4.2 GST & Tax Configuration (`GOV-006` PO Tax-Exclusive Approved — CA Verification Outstanding `GOV-006` / `GOV-007`)
- `subscription_plans.base_price_paise` (and any independent add-on charges) store base price before GST.
- `billing_invoices` snapshots configurable tax configuration at issuance:
  - `tax_inclusive` (`BOOLEAN`, **`false` approved by Product Owner per `GOV-006`, subject to CA confirmation** — base subscription price shown before GST, applicable GST itemized separately, final payable total displayed)
  - `gst_rate_bps` (`INTEGER`, `0` safe placeholder until Chartered Accountant confirms GST registration/statutory rate — **do not invent rate**, `GOV-007` `PENDING SPECIALIST REVIEW`)
  - `cgst_paise`, `sgst_paise`, `igst_paise` (computed once confirmed by CA per `GOV-007`)
  - `sac_code` (`''` placeholder until CA confirms Indian SAC classification — `GOV-007`), `institution_gstin`
  - **PostgreSQL Invariant:** `total_paise = subtotal_paise + cgst_paise + sgst_paise + igst_paise`.
- Once `billing_invoices.status` becomes `ISSUED` or `PAID`, monetary fields are immutable; errors are handled by voiding (`VOID`) and issuing a replacement invoice.

### 4.3 Renewal, Upgrade, Independent Add-Ons, Downgrade & Cancellation
- **Annual Renewal (`P0`):** Celery Beat emits renewal alerts at configurable intervals (e.g., **Proposed defaults:** 45d, 15d, 7d prior to `expires_at`). Platform Admin issues renewal invoice (`renewal_status = 'INVOICE_ISSUED'`); verifying bank transfer extends `expires_at` by 1 year (or starts new 12-month `subscriptions` term) seamlessly.
- **Independent Resource Add-Ons (`P0` Framework `GOV-003`):** Platform Admin adjusts specific `subscription_entitlements` limit values without upgrading `plan_id` (issuing itemized add-on/adjustment invoice once rates and GST config are approved).
- **Mid-Term / Renewal Tier Upgrade (`P0`):** Platform Admin adjusts `plan_id` / `subscription_entitlements` via Control Plane — immediately unlocking higher tier capacity.
- **Downgrade (`P1`):** Allowed at renewal boundary only if current active resource usage (`assets`, `staff users`, `labs`, `campuses`, `storage`) fits inside the target lower tier's limits (otherwise blocked until usage is archived/cleaned up, never silently deleting data).
- **Cancellation (`P0`):** Setting `renewal_status = 'NOT_RENEWING'` lets the paid period finish cleanly and transitions at expiry per the resolved expiry/grace lifecycle.

---

### 4.4 `G4-Q7` Operational Provisioning & Safeguard Runbook (`P7.2 Stage 1`)
- **Command:** `python manage.py provision_innovation_entitlements --actor-user-id <PLATFORM_ADMIN_UUID> [--dry-run | --verify-only] [--reason "<audit reason>"] [--default-limit <N>]`
- **Target Scope:** Operates exclusively over `ACTIVE_LIKE_SUBSCRIPTION_STATUSES` (`PENDING_ACTIVATION`, `PILOT`, `ACTIVE`, `GRACE_PERIOD`); excludes `EXPIRED_RESTRICTED` and `CANCELLED` records from automatic mutation.
- **Provenance Resolution:** Missing `max_innovation_projects` rows resolve first from `plan.default_limits["max_innovation_projects"]` (`source = 'PLAN_DEFAULT'`), or from explicit CLI `--default-limit <N>` (`source = 'TENANT_OVERRIDE'`, never implicitly inventing `25`), and fail atomically if unresolved. Existing valid `TENANT_OVERRIDE`, `PLAN_DEFAULT`, and historical `LEGACY_UNKNOWN` rows are preserved untouched without guessing or overwriting (`--verify-only` accepts valid historical `LEGACY_UNKNOWN` while reporting the count; invalid records fail verification cleanly).
- **Safeguards:** Explicit non-bootstrap commercial plan onboarding (`onboard_tenant` / `provision_subscription_for_tenant`), subscription updates/activations (`update_tenant_subscription`), and payment settlement (`verify_payment_transaction(..., decision='VERIFIED')`) fail closed whenever an active-like subscription lacks a valid `max_innovation_projects` entitlement; plan sync (`sync_plan_limits`) refreshes only `PLAN_DEFAULT` entries while preserving `TENANT_OVERRIDE` and `LEGACY_UNKNOWN`.

## 5. Subscription Lifecycle & Transitions

### Mapping Required Lifecycle States to Existing Schema
`DATA_DICTIONARY.md` defines `subscriptions.status IN ('PENDING_ACTIVATION', 'PILOT', 'ACTIVE', 'GRACE_PERIOD', 'EXPIRED_RESTRICTED', 'CANCELLED', 'TERMINATED')`:
- **`PILOT` / `TRIAL`:** Represented by `PILOT` in MVP (`PSC-09` optional `TRIAL`/`PAST_DUE` enum expansion formally deferred to `P1` per `GOV-010`).
- **`GRACE_PERIOD` (`15-day` Restricted Access per `GOV-005` `APPROVED` `2026-11-27`):** Entering grace transitions tenant & subscription to restricted read-only operational mode while permitting login, historical reads, and admin renewal.
- **Post-Grace Policy (`PENDING`):** Exact post-grace access and suspension state once `expires_at + 15 days` elapses remains **`PENDING`** under `GOV-005`.

```mermaid
stateDiagram-v2
    [*] --> PENDING_ACTIVATION: Tenant Created & Invoice Issued
    [*] --> PILOT: Time-Bound Pilot Approved
    PENDING_ACTIVATION --> ACTIVE: Payment Verified
    PILOT --> ACTIVE: Converted to Paid Subscription
    PILOT --> EXPIRED_RESTRICTED: Pilot Ended Without Renewal
    ACTIVE --> GRACE_PERIOD: Past expires_at (15-Day Restricted Grace)
    GRACE_PERIOD --> ACTIVE: Renewal Payment Verified
    GRACE_PERIOD --> EXPIRED_RESTRICTED: Post-Grace Transition (Final Access/Suspension Policy Pending GOV-005)
    EXPIRED_RESTRICTED --> ACTIVE: Late Renewal Payment Verified
    ACTIVE --> CANCELLED: Mutual Cancellation
    EXPIRED_RESTRICTED --> TERMINATED: Formal Offboarding After Retention Window
```

---

## 6. Grace Period, Expiration, Non-Destructive Restriction & Restoration (`P0`)

1. **Zero Automatic Data Deletion (`GOV-005` / `ADR-012`):** Subscription expiration or grace entry **never** automatically deletes institutional data, files, or historical logs.
2. **During `15-Day` Restricted `GRACE_PERIOD` (`expires_at < now <= expires_at + 15 days`, `GOV-005` `APPROVED` `2026-11-27`):**
   - **Permitted Actions:** Users may log in; existing records remain accessible in **read-only mode** across all 3 modules; **Institution Administrators can renew** (`/billing/*`).
   - **Disabled Operational Writes (Server-Side Blocked):** New bookings, new research/student/innovation projects, and new operational transactions (`LabOps`, `ResearchOps`, `IndustryOps`, and operational edits) are disabled (`403` blocked cleanly), UI displays a persistent grace renewal banner, and Celery Beat sends scheduled renewal alerts.
3. **Post-Grace Access & Suspension Policy (`PENDING` — Unresolved Sub-Decision of `GOV-005`):**
   - Pending formal resolution of post-grace access vs. `SUSPENDED` lockout after `now > expires_at + 15 days`, `EXPIRED_RESTRICTED` preserves historical read-only access, admin billing settlement, and non-destructive self-service `data_exports` (`organization.exports.manage`) as the safe non-destructive fallback, with zero automatic deletion.
4. **Instant Restoration on Renewal:** As soon as Platform Super Admin verifies renewal `payment_transactions`, `Subscription` and `Tenant` transition back to `ACTIVE` and Redis entitlement cache (`labops:v1:t:{tenant_id}:sub:state`) invalidates immediately.
5. **Legal Financial Retention (`GOV-008` `PENDING SPECIALIST REVIEW`):** `billing_invoices` and `payment_transactions` remain retained under Indian tax/GST audit rules even if an institution formally terminates (`TERMINATED`, `DATA_PRIVACY.md`).

---

## 7. Scope Classification & Proposed Schema Changes

| Feature | Priority | Status |
|---|---|---|
| Hybrid all-in-one annual tiers (`Starter`, `Growth`, `Professional`, `Enterprise`), independent add-ons architecture, separated project quotas (`max_research_projects`, `max_student_projects`, **`max_innovation_projects`** per `GOV-004` `2026-12-29`), manual invoice (`tax_exclusive` PO choice) + UTR settlement, 15-day restricted grace period | `P0` | Approved Policy (`GOV-001`–`006` — CA Tax, Prices, Commercial Numeric Tier Caps `G4-Q4`, Add-On Pricing `G4-Q5` & Post-Grace Policy Pending; `max_innovation_projects` enforcement & validation hardening merged in `P7.2` `PR #36` `12d1da53` with staging `G4-Q7` `--verify-only` check retained before live activation) |
| Scheduled renewal/expiry reminders & billing audit logs | `P0` | Existing Tables |
| Downgrade pre-check workflow & self-serve plan change request queue | `P1` | Existing Tables |
| Automated online payment gateway (Razorpay + `webhook_events`) | `P2` / Deferred | Existing `webhook_events` |
| **`PSC-09` (Optional State Expansion):** Explicit `TRIAL` and `PAST_DUE` enum values in `subscriptions.status` | `P1` | **Formally Deferred to `P1` (`GOV-010` `APPROVED`)** |
