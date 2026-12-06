# LabOps — Backup & Disaster Recovery Specification

**Document Status:** Active (Wave 6 — SRE, Resilience & Disaster Recovery)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 13.3`, `Sec 19.3`)  
**Companion Ops Specs:** [DEPLOYMENT_ARCHITECTURE.md](./DEPLOYMENT_ARCHITECTURE.md) | [ENVIRONMENT_CONFIGURATION.md](./ENVIRONMENT_CONFIGURATION.md) | [DATA_PRIVACY.md](../03-security/DATA_PRIVACY.md)

> **Important Targets & Capability Disclaimer (`GOV-030` / `GOV-031`):** Continuous WAL PITR (`<= 5–15m` RPO test target), `<= 2–4h` RTO drill target, and `30–35d`/`12m` retention policies are **Engineering Design Targets (`PROPOSED — VALIDATION REQUIRED`)**—**not** guaranteed SLAs prior to cloud vendor contracting (`GOV-026`), Phase 9 staging DR restore verification (`PRC-19-02`), and DPDP alignment (`GOV-008`, `GOV-022`).

---

## 1. Proposed Recovery Objectives & Cadence (`PROPOSED — REQUIRES APPROVAL`)

| Metric / Activity | Proposed Initial Production Target *(Requires Approval)* | Notes |
|---|---|---|
| **PostgreSQL RPO (Recovery Point Objective)** | **`<= 5–15 minutes`** (continuous WAL archiving + PITR) | Dependent on managed PostgreSQL WAL shipping interval |
| **PostgreSQL + App RTO (Recovery Time Objective)** | **`<= 2–4 hours`** (full platform recovery) | Dependent on database volume & DNS/container restore speed |
| **Object Storage (S3) RPO / RTO** | **`Near-Zero` (versioned objects)** / **`<= 2 hours`** | Protected via bucket versioning + delete markers (optional cross-region replication) |
| **Automated Full DB Snapshot Frequency** | Daily (off-peak IST) + continuous WAL stream | Encrypted at rest via cloud KMS |
| **Backup Retention** | Daily snapshots `30–35 days`; monthly archival snapshots `12 months` *(subject to DPDP / tax retention)* | Separate immutable backup IAM vault |
| **Restore Verification Drill Frequency** | Pre-launch mandatory gate + **Monthly** automated/scheduled staging restore test | Verified with real `labops_app` RLS checks |

---

## 2. PostgreSQL Backup Strategy

- **Automated Snapshots + Continuous WAL PITR:** Daily base physical backups paired with Write-Ahead Log (WAL) archiving enabling point-in-time recovery to any second within the retention window.
- **Encryption & Access Isolation:** Backups encrypted at rest with KMS; IAM policies strictly prevent production web/worker credentials (`labops_app`, `labops_platform_admin`) from deleting or overwriting backups.
- **Cross-Region Copy *(Recommended `PROPOSED`)*:** Replicate encrypted DB snapshots asynchronously to a secondary Indian cloud region (if supported by chosen provider) to mitigate single-region outage.
- **Integrity Verification:** Restore drills run `pg_checksums` / schema integrity checks, verify `btree_gist` & `FORCE ROW LEVEL SECURITY`, and check immutable ledger row counts.

---

## 3. Object Storage (S3) Backups & DB-File Coordination

- **Bucket Versioning & Lifecycle:** Enable S3 Object Versioning so accidental overwrites or application deletions create recoverable non-current versions/delete markers rather than immediate permanent loss.
- **Encrypted Cross-Region Replication *(Optional `PROPOSED`)*:** Sync critical `tenants/{tenant_id}/` documents to a backup bucket in a secondary India zone.
- **Coordinated Recovery (Handling DB vs. S3 Skew):**
  Because PostgreSQL PITR restores to timestamp $T_0$ while S3 objects may reflect $T_1 > T_0$ (or vice versa):
  1. **DB Record Exists, S3 Object Missing:** Mark `file_records.upload_status = 'QUARANTINED'` or run missing-object reconciliation report; if deleted recently in S3, restore prior S3 object version using `s3_key` + version history; otherwise surface clean `"File unavailable — contact support"` UI error instead of 500 crash.
  2. **S3 Object Exists, DB Record Missing (Orphaned Post-PITR Upload):** An integrity sweep identifies S3 keys created after $T_0$ lacking a `file_records` row, quarantines them to a staging prefix for audit review (preserving potential user uploads made during the RPO gap) rather than blindly deleting them.

---

## 4. Disaster Scenarios Matrix

| # | Disaster Scenario | Primary Impact | Recovery Strategy |
|---|---|---|---|
| 1 | **Accidental DB Deletion / Bad `DELETE`/`UPDATE`** | Data loss across 1 or all tables | PITR restore to staging clone at `(incident_time - 1 min)` → verify → promote or extract affected rows |
| 2 | **Database Corruption / Hardware Failure** | DB unavailable / inconsistent pages | Automated HA standby failover; if logical corruption, PITR from latest clean WAL timestamp |
| 3 | **Ransomware / Malicious Infra Compromise** | Compromised compute or encrypted host volumes | Isolate network, revoke all IAM/DB/JWT keys, rebuild compute from immutable CI images, restore DB + S3 from immutable clean backup vault |
| 4 | **Compromised Secrets / Credentials** | Token or DB password exposure | Emergency key rotation (`ENVIRONMENT_CONFIGURATION.md §2`), revoke all `user_sessions`, inspect `audit_logs` & `platform_audit_logs` |
| 5 | **Redis Outage** | Celery dispatch paused, caches cold, rate-limits reset | Outbox events remain safe in PostgreSQL `outbox_events` (`PENDING`)! Provision replacement Redis → Beat sweep automatically drains backlog chronologically |
| 6 | **Celery Worker / Beat Outage** | Delayed emails, imports, exports, scheduled alerts | Restart stateless Celery containers; stuck `PROCESSING` outbox tasks reclaim cleanly after lease expiry |
| 7 | **Object Storage Outage** | Document upload/download unavailable | Core DB/booking/maintenance APIs stay online; return `503 STORAGE_UNAVAILABLE`; retry async report exports once S3 recovers |
| 8 | **Application Container / Bad Deployment** | HTTP 5xx spike or broken UI | Roll back container image tag immediately via CI/CD (`DEPLOYMENT_ARCHITECTURE.md §9`) |
| 9 | **Cloud Region Outage** | Full zone/region downtime | Restore cross-region DB snapshot + S3 replica into secondary India region, update DNS TTL |
| 10 | **Cross-Tenant Data Leakage Incident** | Security breach (`P0` Severity) | Immediate maintenance mode / isolate endpoint, revoke sessions, preserve immutable logs, forensic scope assessment, DPDP breach notification (`DATA_PRIVACY.md §16`) |
| 11 | **Failed Schema Migration** | Broken queries or locked table | Roll back app if expand-phase; apply forward-fix migration (never blindly run destructive `migrate <prev>`) |
| 12 | **Tenant-Specific Data Corruption** | One institution imports/corrupts bad data | Isolated **staging-clone extraction** (see §6 below) — never overwrite live cluster with single-tenant rewind |

---

## 5. Standard 10-Step Recovery Procedure

For any **SEV-1 / SEV-2** incident:
1. **Detection:** Monitoring alert (`Sentry`, readiness probe failure, replication lag, error spike) or customer report.
2. **Incident Declaration:** Assign **Incident Commander (IC)** and **Comms Lead**; declare severity level (`SEV-1`–`SEV-4`).
3. **Impact Assessment:** Identify affected subsystems, blast radius (single tenant vs. multi-tenant), and exact UTC start timestamp.
4. **Containment:** Enable maintenance/read-only banner if active corruption continues; isolate compromised hosts or revoke exposed tokens/keys.
5. **Recovery Decision:** Choose between app rollback, failover, Redis restart, or PITR restore (approved by IC + Engineering Lead).
6. **Restoration:** Execute verified runbook (rebuild infra / restore PITR snapshot / restore S3 object versions).
7. **Validation:** Run readiness checks, `labops_app` RLS smoke checks, data consistency counts, and critical login/asset/booking checks.
8. **Service Reopening:** Gradually restore traffic, verify Sentry error rate is nominal, flush stale Redis caches if DB rewound.
9. **Communication:** Send factual status & resolution updates to affected Institutional Owners (and DPDP notices if personal data breach confirmed).
10. **Post-Incident Review (Blameless RCA):** Complete within 72 hours with timeline, root cause, and tracked preventive action items.

---

## 6. Tenant-Specific Recovery (Multi-Tenant SaaS Limitations & Strategy)

> **Critical Architectural Honesty:** Because LabOps uses a **shared PostgreSQL database** (`MULTI_TENANCY_SPECIFICATION.md`), native PostgreSQL Point-in-Time Recovery (PITR) rewinds the **entire database cluster**, NOT an individual tenant. **Never** run a full-cluster PITR overwrite in production to fix one institution's mistake—doing so would destroy recent commits for every other live institution.

### Approved Single-Tenant Recovery Workflow
1. Provision an isolated **temporary recovery PostgreSQL instance** restored via PITR to the clean timestamp just before the single-tenant incident.
2. Connect using a controlled recovery script scoped strictly to `target_tenant_id` (plus matching S3 object version checks under `tenants/{target_tenant_id}/`).
3. Export or carefully merge/reconcile **only** the missing/corrupted rows for `target_tenant_id` (respecting composite FKs, `audit_logs`, and `inventory_balances` consistency) back into production inside an audited transaction.
4. Immediately destroy the temporary recovery clone after verification (preserving DPDP data hygiene).

*(If strict per-tenant instant PITR without staging extraction is ever required by a large enterprise University contract post-MVP, dedicated single-tenant database isolation would need a separate ADR.)*

---

## 7. Migration & Rollback Safety Rules

1. **Pre-Deploy Snapshot:** Always trigger an automated on-demand PostgreSQL snapshot immediately before running production schema migrations.
2. **Expand-and-Contract Pattern:** New columns/tables start backward-compatible (nullable or fast default); breaking column removals happen only in the **subsequent** release after old containers have retired.
3. **No Blind Destructive Migration Rollbacks:** If a newly deployed release fails *after* an additive migration runs, roll back **application containers** to the previous image tag (compatible with the expanded schema) rather than executing destructive `DOWN` migrations (`DROP COLUMN` / `DROP TABLE`) against live production data. Fix schema issues via forward-only corrective migrations.

### 7.1 LabOps `0004` Partial-Receipt & Maker-Checker Recovery Procedure

`backend/apps/labops/migrations/0004_labops_m45_partial_receipts_and_maker_checker.py` drops the legacy one-receipt-per-PO unique constraint (`uq_stock_tx_tenant_purchase_record`), creates `idx_stock_tx_purchase_record`, and enforces DB-level maker-checker (`chk_stock_adj_distinct_approver` per `GOV-038`):

1. **Forward Upgrade Safety (`0003 -> 0004`):** `_verify_safe_forward_0004` scans `stock_adjustments` under `FORCE RLS` before adding `chk_stock_adj_distinct_approver`. If any legacy self-approved adjustment exists (`approved_by_membership_id == requested_by_membership_id`), the migration **fails closed** inside its atomic transaction without deleting or rewriting audit/ledger history; resolve flagged rows via dual-control review before re-running `manage.py migrate`.
2. **Fail-Closed Reverse Guard (`0004 -> 0003`):** `_verify_safe_downgrade_from_0004` runs before touching constraints or indexes during a reverse migration. If any purchase order has multiple partial-receipt `stock_transactions` rows (`COUNT(*) > 1`), the downgrade **fails closed** and aborts the transaction while preserving `labops/0004`, `idx_stock_tx_purchase_record`, `chk_stock_adj_distinct_approver`, and 100% of append-only `stock_transactions` ledger rows (never deleting or coalescing financial ledger history, per `GOV-035`).
3. **Production Recovery When Multi-Receipt POs Exist:**
   - **Application issue with valid data:** Keep schema at `labops/0004` and roll back application containers to the previous release image, or deploy a forward-only corrective migration (`0005+`).
   - **Pre-deploy rollback required (discarding transactions recorded after deployment):** Restore PostgreSQL using the pre-deploy snapshot + WAL Point-in-Time Recovery (PITR §4/§5) to the timestamp immediately before `labops/0004` deployment.
   - **Bad operational receipt recorded after `0004`:** Do **not** delete rows from `stock_transactions`; record an authorized compensating stock adjustment (`GOV-038` dual-control) so the immutable ledger and `inventory_balances` remain reconciled.
   - **Clean empty/single-receipt environment (`<= 1` receipt per PO):** Reverse migration `0004 -> 0003` succeeds automatically and re-establishes `uq_stock_tx_tenant_purchase_record`.

---

## 8. Disaster Recovery Drills (`Pre-Launch Gate` + `Monthly`)

Required verification drills with signed evidence logs:
1. **Full PostgreSQL PITR Restore Drill:** Restore production/staging snapshot + WAL to isolated instance; run automated RLS isolation test suite + `pg_checksums` + booking `EXCLUDE` constraint check; record actual elapsed RTO.
2. **S3 Version Recovery & DB Skew Check:** Recover deleted test objects and run orphan/missing reconciliation check.
3. **Clean Compute Redeploy & Secret Rotation Drill:** Spin up clean Next.js/Django/Celery containers with rotated `JWT_SIGNING_KEY` and `DATABASE_APP_PASSWORD` cleanly.
4. **Celery Outbox Recovery Drill:** Kill Redis/workers mid-load, verify `outbox_events` backlog drains cleanly upon restart without duplicate notifications.

---

## 9. Incident Management & Severity Levels

| Severity | Definition | Target Ack *(Proposed)* | Escalation & Communication |
|---|---|---|---|
| **SEV-1 (Critical)** | Complete platform outage, confirmed cross-tenant leak, active data corruption/security breach | `<= 15 min` (24/7 on-call) | Immediate IC + Engineering Lead + Founder; customer status updates every 30–60 min; DPDP breach protocol if PII exposed |
| **SEV-2 (High)** | Major module down (e.g., all bookings failing or Celery email/outbox halted across tenants) | `<= 30 min` | IC + Backend/SRE owner; hourly updates until mitigated |
| **SEV-3 (Medium)** | Single non-critical feature impaired or single-tenant UI bug with workaround | `<= 4 business hrs` | Triaged in support queue + next patch window |
| **SEV-4 (Low)** | Minor cosmetic/documentation/reporting polish | Next sprint | Standard backlog tracking |
