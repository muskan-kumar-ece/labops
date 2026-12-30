# LabOps — Release Management & Operations Lifecycle

**Document Status:** Active (Wave 7 — Implementation Readiness & Project Management)  
**Companion SRE & QA Contracts:** [DEPLOYMENT_ARCHITECTURE.md](../10-deployment/DEPLOYMENT_ARCHITECTURE.md) | [ENVIRONMENT_CONFIGURATION.md](../10-deployment/ENVIRONMENT_CONFIGURATION.md) | [BACKUP_DISASTER_RECOVERY.md](../10-deployment/BACKUP_DISASTER_RECOVERY.md) | [TESTING_STRATEGY.md](../09-quality/TESTING_STRATEGY.md) | [API_VERSIONING.md](../05-api/API_VERSIONING.md)

> **Provider-Neutrality Notice:** Cloud/PaaS host, transactional email provider, and APM/Sentry hosting choices remain **`UNRESOLVED`** / **`REQUIRES INFRASTRUCTURE APPROVAL`**. Processes below define vendor-neutral operational gates that remain invariant across any approved India-region managed infrastructure.

---

## 1. Environments & Promotion Path

| Environment | Purpose | Data Governance | Promotion Rule |
|---|---|---|---|
| **Local Development** | Feature coding, local PG 16 RLS tests, Playwright smoke | Synthetic fixtures only | Runs pre-commit & local test suites |
| **Development Integration** *(Optional Shared)* | Cross-branch UI/API integration & preview builds | Synthetic fixtures only | Auto-deploy on PR/dev integration branch |
| **Staging** | Production-mirrored gate: E2E, `k6`/`Locust` load, DR restore drills, UAT | Synthetic multi-tenant data (**real PII prohibited** unless formally anonymized per `DATA_PRIVACY.md`) | Automated deploy on protected `main` green CI |
| **Production** | Live India-region colleges, universities & active pilots | Real customer data (`FORCE RLS`, encrypted WAL PITR, `BlockAllPublicAccess` S3) | Manual approval gate (`PO` + `Engineering/SRE Lead`) + pre-deploy DB snapshot |

---

## 2. End-to-End Release Workflow

1. **Feature Development & Local Validation:** Developer completes story (`US-*`), runs local `pytest` against real PG 16 (`labops_app`) and `vitest`/`tsc`.
2. **Pull Request & Automated CI Gates (`Stages 1–8` in `TESTING_STRATEGY.md §10`):** PR triggers formatting, linting (`ruff`, `eslint`), type checks (`mypy`/`tsc`), `import-linter` DAG check, unit tests, real PG 16 RLS/concurrency suite, security/CVE scans (`bandit`, `pip-audit`, `npm audit`, `gitleaks`, `check --deploy`), and OpenAPI/TypeScript drift checks.
3. **Peer & Security Code Review:** Mandatory peer review (plus Senior Architect / Security review for RLS, auth, RBAC, billing, presigned S3, or migrations).
4. **Build & Automated Staging Deploy:** Main merge builds immutable Next.js & Django/Celery container artifacts, executes `manage.py migrate` via isolated **`labops_migrator`** job, rolls staging web/worker containers, and runs `manage.py startup_check` + `/health/ready/`.
5. **Staging QA, Acceptance & Security Verification:** Execute 20-journey Playwright suite (`desktop + mobile + @axe-core`), verify applicable `ACCEPTANCE_CRITERIA.md` (`AC-*`), and run baseline `k6`/`Locust` or DR restore drills for major/minor releases.
6. **Formal Release Approval (`Go/No-Go`):** Engineering Lead + Product Owner (+ Security Lead when security/auth/schema impacted) approve Staging release candidate promotion in GitHub Actions Production environment.
7. **Production Deploy Sequence:**
   1. Trigger verified **on-demand pre-deploy PostgreSQL snapshot**.
   2. Run backward-compatible **`expand` schema migration** via `labops_migrator` (never using `labops_app` credentials).
   3. Execute rolling deployment of Django API + Celery worker pools (`outbox,notifications`, `imports_exports,scheduled`) + singleton Celery Beat + Next.js web containers.
   4. Clear ephemeral UI caches if needed without flushing tenant lock/broker keys.
8. **Post-Deployment Verification (`Smoke Window`):** Confirm `/health/live/`, `/health/ready/` (`labops_app` + Redis `PING`), Sentry error rate nominal, singleton Beat emitting outbox sweep cleanly, and non-destructive authenticated login + QR read smoke check. Auto-abort / roll back containers immediately if readiness probes fail.

---

## 3. Semantic Versioning (`SemVer` `PROPOSED` Policy)

Adopt **`vMAJOR.MINOR.PATCH`** git tags paired cleanly with `/api/v1/` compatibility (`API_VERSIONING.md`):
- **`MAJOR` (`vX.0.0`):** Breaking API URL version introduction (`/api/v2/`), foundational tenancy model shifts, or generational platform milestones.
- **`MINOR` (`v1.X.0`):** Backward-compatible new module capabilities (e.g., MVP → `Wave 1` `PSC-01`–`09` features), new optional endpoints, analytics expansions.
- **`PATCH` (`v1.0.X`):** Backward-compatible bug fixes, UI polish, query index optimizations, and non-breaking security/dependency patches (`X-App-Release: <git-sha>` surfaced in observability headers).

---

## 4. Database Migration & Rollback Safety Policy (`Strict Rules`)

- **Expand-and-Contract Pattern Mandatory:** Every production schema change spans at least two releases:
  - *Release N (`Expand`):* Add nullable columns, new tables (with `FORCE RLS` + composite FKs in the **same** migration!), additive partial/composite indexes (`CREATE INDEX CONCURRENTLY` where zero lock downtime needed), or new optional endpoints while older containers still function safely.
  - *Release N+1 (`Contract`):* Remove deprecated columns/constraints only after 100% of old containers and queued Celery task payloads referencing them have drained.
- **Pre-Deploy Snapshot & Lock Awareness:** Always create an on-demand PostgreSQL snapshot immediately before production DDL migrations; reject long blocking `ACCESS EXCLUSIVE` table locks during institutional daytime hours (schedule heavy index builds or maintenance `01:00–04:00 IST`).
- **Prohibition of Unsafe Destructive Rollbacks & Controlled Entitlement Remediation:** **Never execute `manage.py migrate <app> <previous>` (`DOWN` migrations dropping columns/tables)** against live production data if a release misbehaves after an additive migration succeeds. Specifically, `labops/0004_labops_m45_partial_receipts_and_maker_checker` enforces explicit fail-closed forward/reverse guards (`_verify_safe_forward_0004`, `_verify_safe_downgrade_from_0004`) refusing reverse migration whenever multi-partial-receipt `stock_transactions` rows exist so ledger history is never altered or deleted; roll back application containers cleanly or follow PITR / compensating-entry recovery in [BACKUP_DISASTER_RECOVERY.md §7.1](../10-deployment/BACKUP_DISASTER_RECOVERY.md#71-labops-0004-partial-receipt--maker-checker-recovery-procedure). For `subscriptions/0003_subscription_entitlement_provenance` (`P7.2 Stage 1` `G4-Q7`), historical entitlements default to `'LEGACY_UNKNOWN'` without altering `limit_value`/`is_unlimited`; operators must run `--dry-run` before provisioning (`manage.py provision_innovation_entitlements --actor-user-id <UUID> --reason "<text>"`) and require a clean `--verify-only` pass prior to activating `P7.2 Stage 2` / `P7.4` `INNOVATION` quota enforcement.

---

## 5. Release Safety Controls & Post-Deploy Checklist

- **Config-Driven Feature Gates (All-in-One Protected):** Feature flags may gate **technical rollout mechanics** (e.g., `MALWARE_SCAN_ENABLED`, future `P1`/`P2` experimental capabilities) or kill-switches, but **must never disable core `LabOps`, `ResearchOps`, or `IndustryOps` module access** for active commercial tenants (`ADR-012`).
- **Automated Deployment Health & Verification Suite (Executed Every Prod Release):**
  1. `/health/live/` HTTP `200` on Next.js & Django pools.
  2. `/health/ready/` verifying PostgreSQL `SELECT 1` as **`labops_app`** (`rolbypassrls = false`, `rolsuper = false`) and Redis `PING`.
  3. Startup validator confirming `DJANGO_DEBUG=False`, `COOKIE_SECURE=True`, valid `CSRF_TRUSTED_ORIGINS`, and cache/broker Redis separation (`ENVIRONMENT_CONFIGURATION.md §5`).
  4. Celery worker heartbeat & **single** Beat process verifying `outbox_events` backlog drains cleanly (`DEAD_LETTER = 0` spike check).
  5. Authenticated synthetic smoke account login + CSRF mutation check + cross-tenant `404` canary check cleanly confirmed.

---

## 6. Release Classification Matrix

| Class | Scope & Trigger | Testing & Approval Gate | Deployment Window |
|---|---|---|---|
| **Major (`vX.0.0`)** | Breaking API `/api/v2/` or major architectural milestone | Full staging load + security audit + DR drill + `Deprecation`/`Sunset` notices (`>= 90d/180d`) + PO + Tech/Sec Lead sign-off | Scheduled off-peak IST (`01:00–04:00 IST`) |
| **Minor (`v1.X.0`)** | Scheduled feature/epic sprint release or approved `P1` extension | Full CI (`Stages 1–13`) + 20 E2E Playwright + staging verification + PO & Eng Lead approval | Controlled window w/ pre-deploy DB snapshot |
| **Patch (`v1.0.X`)** | Non-breaking bug fix or performance tuning | Regression test added + full CI + staging smoke verification + Eng Lead approval | Standard release window |
| **Emergency Security / Hotfix** | Active `SEV-1` exploit, RLS/auth flaw, or data-corruption fix | Minimal focused patch + mandatory regression + RLS/security suite + Incident Commander + Security Lead approval; Blameless RCA within `72h` | Immediate expedited deploy w/ DB snapshot |

---

## 7. Incident Response & Rollback Authority (`BACKUP_DISASTER_RECOVERY.md`)

- **Authority to Trigger Rollback / Maintenance Mode:** Any on-call **Incident Commander (IC)**, **SRE Lead**, **Security Lead**, or **Engineering Lead** may halt rollout or initiate container rollback immediately on `SEV-1`/`SEV-2` alerts without waiting for commercial committee approval.
- **Subsystem Recovery Playbooks (`BACKUP_DISASTER_RECOVERY.md §4–7`):**
  - *Bad Application Container:* Immediate CI/CD tag rollback to prior immutable container image + `/health/ready/` check.
  - *Cross-Tenant Leakage / Auth Compromise (`SEV-1`):* Enable maintenance isolation, emergency rotate `JWT_SIGNING_KEY` / `DJANGO_SECRET_KEY`, revoke all `user_sessions`, inspect `audit_logs`/`platform_audit_logs`, trigger DPDP breach triage (`DATA_PRIVACY.md §16`).
  - *Database Corruption / Bad Write:* Failover HA standby or PITR restore to clean WAL timestamp (if single-tenant error: **isolated temporary recovery clone extraction scoped to `target_tenant_id`**, **never** full-cluster overwrite!).
  - *Redis / Celery Outage:* Provision healthy Redis cluster; PostgreSQL `outbox_events` preserves queued domain events and Beat drains backlog cleanly upon recovery.
  - *S3 Object Loss / Skew:* Restore object versions via S3 versioning and reconcile post-$T_0$ DB/S3 skew (`BACKUP_DISASTER_RECOVERY.md §3`).
- **Communication & Blameless RCA:** Timely status notices to Institutional Owners (`SEV-1`: every `30–60 min`) and mandatory blameless RCA document completed within `72 hours`.
