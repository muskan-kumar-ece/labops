# LabOps — Phase 7 Outstanding Issues & Closure Tracker

**Document Status:** Active Closure Register (`main` @ `a2ff0a963cd69779eac5f24009c9fb8e9930cf2d`)  
**Audit Date:** 2027-01-02  
**Parent Audit:** [PHASE_7_FINAL_CLOSURE_AUDIT.md](./PHASE_7_FINAL_CLOSURE_AUDIT.md)  
**Latest Verified CI Run:** [`53331054872`](https://github.com/muskan-kumar-ece/labops/actions/runs/53331054872) (`4/4` Success)

---

## Summary Table

| Issue ID | Severity | Status / Type | Workstream | Short Description | Blocking Phase 7 Closure? | Blocking Phase 8 Implementation? |
|---|---|---|---|---|---|---|
| `ISS-P7-01` | **High** | `FORMALLY DEFERRED` (`VERIFIED`) | `P7.5` Workflow D | Student nomination & onboarding gated fail-closed (`403 GOVERNANCE_POLICY_PENDING`) by unresolved `GOV-024` / `M6-PO-08-A`; formally deferred per PO Decision #1 (`PHASE_7_GOV024_DEFERRAL_RECORD.md`) | **No (Formally Deferred by PO)** | **No** (Future Phase 8 restricted to safe non-PII aggregates per PO Decision #5) |
| `ISS-P7-02` | **High** | `REMEDIATED (PENDING PR CI)` (`VERIFIED`) | `P7.2` / `P7.7` | Added dedicated `INNOVATION`-typed `SponsoredProject` Workflow A Playwright E2E spec (`frontend/e2e/phase7-p72-innovation-workflow-a.spec.ts` + `provision_workflow_a_innovation.py`) | **Resolved on branch** | **No** |
| `ISS-P7-03` | **High** | `AUDITED — STAGING BLOCKER DOCUMENTED` | `P7.2` (`G4-Q7`) | Verified `provision_innovation_entitlements --verify-only` performs zero DB writes (`services.py:1455-1705`); live staging DB inaccessible (no staging `DATABASE_URL`/GitHub env configured); pre-rollout runbook recorded | **Documented operational gate** | **No** (CI/local seed entitlements cleanly) |
| `ISS-P7-04` | **Medium** | `REMEDIATED (PENDING PR CI)` (`VERIFIED`) | `P7.4 Stage B` | Updated `provision_e2e_user.py`, `auth.ts`, and `phase7-p74-workflow-c.spec.ts` to run genuine `ScopeLevel.OWNED_ONLY` tests (owned allowed, unowned denied, blocked prefill, campus/tenant isolation) | **Resolved on branch** | **No** |
| `ISS-P7-05` | **Medium** | `OPEN — KNOWN CI LIMITATION` | CI / All E2E | CI Playwright job runs `runserver` without Celery worker/Beat, requiring synchronous `drain_outbox.py` | **No** (documented limitation; fix needed for future Phase 8 async export E2E) | **Important for Phase 8 `P8.4`/`P8.5`** (async `data_exports` & cache invalidation E2E) |
| `ISS-P7-06` | **Medium** | `REMEDIATED (VERIFIED)` | Docs / Governance | Reconciled all 17 active canonical specs against `main` (`a2ff0a96`) & remediation branch, plus fixed `auditor` export matrix/prose (`catalog.py` preserved view-only per PO Decision #2) | **Resolved on branch** | **No** |
| `ISS-P7-07` | **Low** | `AUDITED — CLOSE RECOMMENDED` (`VERIFIED`) | Git / PR Hygiene | Audited open conflicting `PR #27` (`99fae2a9`, 20 files, 100% superseded by `PR #30`/`#35`–`#38`, zero unique diff); left open pending PO instruction; local dirty M4.5 `C:\workflow\procamp` untouched | **No** | **No** |
| `ISS-P7-08` | **Low** | `OPEN — PHASE 8 SCOPE` | CI / Coverage | `6` `cloud_live` tests deselected; `# pragma: no cover` on locked `_create_internship_application_unlocked`; Phase 8 `apps/analytics` per-app CI step stays deferred (Phase 8 ON HOLD) | **No** | Must add `apps/analytics` CI gate when Phase 8 begins |
| `ISS-P7-09` | **Low** | `BLOCKED` (`VERIFIED`) | Commercial / RBAC Governance | Unresolved `GOV-003` (`G4-Q4`/`Q5` limits/pricing), `GOV-005` post-grace policy, & `GOV-015` disabled view perms (all preserved untouched) | **No** (Commercial launch / future Phase 8 boundary) | Preserved in Phase 8 future design (`composite RBAC` per PO Decision #3) |

---

## Detailed Findings & Remediation Actions

### `ISS-P7-01` — `P7.5` Workflow D Blocked by Unresolved `GOV-024` (`M6-PO-08-A`)
- **Severity / Classification:** **High** | **`VERIFIED` (`BLOCKED`)**
- **Workstream:** `P7.5` — Industry Internship -> PPO -> CollaborationOutcome (`AC-XMOD-D`)
- **Evidence:**
  - `backend/apps/industryops/services/access.py` (`assert_gov024_internship_onboarding_cleared` & `PROHIBITED_GOV024_INPUT_FIELDS`, lines `147–166`, `1212–1223`)
  - `backend/apps/industryops/services/internships.py` (`_create_internship_application_unlocked` marked `# pragma: no cover`; `apply_to_internship`, `update_internship_application`, `create_student_internship`, and `OFFERED -> IN_PROGRESS` blocked `403 GOVERNANCE_POLICY_PENDING`)
  - `frontend/app/(platform)/industryops/internships/page.tsx`
  - `docs/11-project-management/GOVERNANCE_DECISION_REGISTER.md` (`GOV-024`, `M6-PO-08-A`)
- **Exact Reason:** Legal/DPDP policy on institutional adult-eligibility / minor guardian consent verification remains unresolved (`GOV-024` `PENDING SPECIALIST REVIEW`), so all personal student nomination, selection, and placement activation mutations fail closed.
- **Recommended Action:** Request explicit Product Owner + Legal decision on `GOV-024` (approve compliant adult/guardian verification contract OR formally authorize Phase 7 closure with `P7.5` deferred to a post-`GOV-024` compliance milestone while keeping `industryops` student PII zeroed in Phase 8 reports).

### `ISS-P7-02` — Missing `INNOVATION` Workflow A End-to-End Playwright Acceptance Test
- **Severity / Classification:** **High** | **`VERIFIED`**
- **Workstream:** `P7.2` / `P7.7` (`AC-XMOD-A`)
- **Evidence:**
  - `frontend/e2e/phase7-p77-workflow-a.spec.ts:30, 143` (exercises `project_type: "FACULTY_RESEARCH"` only)
  - `backend/tests/test_phase7_p72_stage2_postgres.py` (`PR #36`, `12d1da53`) unlocked `INNOVATION` `PROPOSED -> COMPLETED` & `max_innovation_projects` in backend PG16 & Vitest, but no corresponding Playwright full-stack E2E spec exists.
- **Exact Reason:** `P7.2` (`PR #36`) unlocked full `INNOVATION` lifecycle & sponsorship inline creation after `P7.7` (`PR #34`) merged `phase7-p77-workflow-a.spec.ts` using `FACULTY_RESEARCH`. Thus the browser E2E journey for `Company -> MoU -> SponsoredProject (INNOVATION, PROPOSED/APPROVED) -> Prototype -> LabOps Booking/Stock -> VERIFIED Patent -> CollaborationOutcome` is unverified end-to-end.
- **Recommended Action:** Add a dedicated Playwright desktop + mobile test case extending `phase7-p77-workflow-a.spec.ts` (or a new `phase7-p72-innovation-workflow-a.spec.ts`) covering inline `INNOVATION` sponsored project creation, `PROPOSED -> COMPLETED` progression, prototype recording, LabOps linkage, and WCAG compliance.

### `ISS-P7-03` — `G4-Q7` Production/Staging `max_innovation_projects` Backfill Gate Unverified
- **Severity / Classification:** **High** | **`NOT VERIFIED`**
- **Workstream:** `P7.2` Stage 1 (`G4-Q7`)
- **Evidence:**
  - `backend/apps/subscriptions/migrations/0003_subscription_entitlement_provenance.py`
  - `backend/apps/subscriptions/management/commands/provision_innovation_entitlements.py`
  - `backend/apps/subscriptions/services.py` (`assert_subscription_has_valid_innovation_entitlement`, line `163`)
  - `backend/tests/test_phase3_g4q7_postgres.py`
- **Exact Reason:** While CI PG16 Stage 7a & Stage 8 tests verify migration rollback/reapply and CLI idempotency against synthetic CI fixtures, any existing staging or production `ACTIVE`/`PILOT`/`PENDING_ACTIVATION`/`GRACE_PERIOD` tenant provisioned before `0003` could fail innovation project activation or payment verification if `max_innovation_projects` has not been verified/backfilled by an authorized Platform Super Admin (`--verify-only` / audited run).
- **Recommended Action:** Execute `python manage.py provision_innovation_entitlements --verify-only` (and controlled `--actor-email` backfill if missing entitlements are reported) in staging prior to Phase 7 sign-off and capture command logs as deployment proof.

### `ISS-P7-04` — P7.4 Workflow C Playwright E2E Provisions `DEPARTMENT` Scope Instead of True `OWNED_ONLY`
- **Severity / Classification:** **Medium** | **`VERIFIED`**
- **Workstream:** `P7.4 Stage B` (`AC-XMOD-C`)
- **Evidence:**
  - `frontend/e2e/phase7-p74-workflow-c.spec.ts:63` (`"executes OWNED_ONLY Innovation project booking via /bookings/bookable-assets/..."`)
  - `frontend/e2e/helpers/provision_e2e_user.py:160–174` (hardcodes `scope_level = ScopeLevel.DEPARTMENT` when `role_slug == "faculty_member"`, omitting `scope_level` override support)
- **Exact Reason:** Although `backend/tests/test_phase7_p74_workflow_c_postgres.py` and Vitest (`phase7-p74-workflow-c.test.tsx`) rigorously verify `ScopeLevel.OWNED_ONLY` creator/PI/guide/member rules, the Playwright E2E browser spec actually logs in as a `DEPARTMENT`-scoped `faculty_member`, overstating what the E2E run validates.
- **Recommended Action:** Extend `provision_e2e_user.py` to accept an optional `--scope-level OWNED_ONLY` flag (used only by explicit E2E tests) and run `phase7-p74-workflow-c.spec.ts` with a genuine `OWNED_ONLY` assigned guide + negative out-of-project peer check.

### `ISS-P7-05` — CI Playwright E2E Runs Without Live Celery Worker / Beat Process
- **Severity / Classification:** **Medium** | **`VERIFIED` / `NOT VERIFIED` Async E2E**
- **Workstream:** Cross-Cutting CI Infrastructure (impacts `P7.3`, `P7.4`, and upcoming Phase 8 async exports & cache invalidation)
- **Evidence:**
  - `.github/workflows/ci.yml:1910–1940` (starts `python manage.py runserver` + `npm run start`, zero `celery -A config worker` or `celery -A config beat` processes)
  - `frontend/e2e/phase7-p74-workflow-c.spec.ts:14–34` (`drainOutboxForProject()` shells out to `drain_outbox.py`)
- **Exact Reason:** Outbox dispatch reliability is proven in backend PG16 integration tests (`test_phase7_p77_outbox_hardening_postgres.py`), but full-stack Playwright browser runs bypass real brokered Redis -> Celery -> DB execution via synchronous Python helpers. In Phase 8, `data_exports` (`imports_exports` queue) and Redis cache invalidation (`analytics.invalidate_cache`) also depend on Celery worker execution.
- **Recommended Action:** Keep explicit synchronous drain helpers clearly labeled in smoke E2E OR add a lightweight Celery worker subprocess in the Playwright E2E CI job (`celery -A config worker -Q outbox,notifications,imports_exports`) with strict `--concurrency=1` for true async E2E validation in Phase 8.

### `ISS-P7-06` — Widespread Canonical Documentation Drift Relative to `origin/main` (`a2ff0a96`)
- **Severity / Classification:** **Medium** | **`VERIFIED`**
- **Workstream:** Documentation Governance
- **Evidence:**
  - `docs/00-project-foundation/DOCUMENTATION_INDEX.md:6`
  - `docs/11-project-management/GOVERNANCE_DECISION_REGISTER.md:5, 9, 1176`
  - `docs/11-project-management/IMPLEMENTATION_ROADMAP.md` (Phase 7 status)
  - `docs/09-quality/ACCEPTANCE_CRITERIA.md` (`AC-XMOD-A`, `AC-XMOD-C`, missing `AC-ANA-*`/`AC-REP-*`)
  - `docs/09-quality/TESTING_STRATEGY.md:3, 129–131`
  - `docs/11-project-management/PRODUCTION_READINESS_CHECKLIST.md:13, 85–100`
  - `docs/11-project-management/SPRINT_PLAN.md:112`
  - `docs/11-project-management/EPICS_USER_STORIES.md:360, 516`
  - `docs/05-api/API_SPECIFICATION.md:259`
  - Also mismatch between `docs/03-security/AUTHENTICATION_AUTHORIZATION.md:250` (claiming Auditor holds `V` on `analytics.reports.export` & `organization.exports.manage`) vs actual `backend/apps/permissions/catalog.py` (where `auditor` holds neither export permission).
- **Exact Reason:** Existing canonical documents still describe `main` as `623510fc`, claim `P7.2` is on an unmerged feature branch, claim `P7.4` is pending/next, and miss `PR #36`/`PR #37`/`PR #38` merges and CI runs.
- **Recommended Action:** Issue a bounded documentation reconciliation PR after resolving/closing `PR #27` to synchronize all 9 canonical docs with `a2ff0a96` and fix the `AUTHENTICATION_AUTHORIZATION.md` Auditor export table discrepancy once PO confirms `auditor` export intent.

### `ISS-P7-07` — Open Conflicting PR #27 and Uncleaned Legacy Branches
- **Severity / Classification:** **Low** | **`VERIFIED`**
- **Workstream:** Git / Release Hygiene
- **Evidence:**
  - GitHub `PR #27` (`docs/m66-stage2ab-reconciliation`, opened `2026-12-19`, `state: OPEN`, `mergeStateStatus: DIRTY`, superseded by M6.8 `PR #30` and subsequent Phase 7 merges)
  - Local `C:\workflow\procamp` `refs/heads/main` still at `e4a70106`; `13` unmerged remote branches returned by `git branch -r --no-merged origin/main`.
- **Exact Reason:** Historical docs & squash-merged feature branches were never pruned or closed.
- **Recommended Action:** Close superseded `PR #27` with a note referencing `PR #30` (`f6d9492f`) and clean obsolete remote squash-merged branches after PO confirmation (never modify `C:\workflow\procamp` M4.5 dirty working tree).

### `ISS-P7-08` — CI Coverage Scoping & Excluded `cloud_live` / Locked Branch Annotations
- **Severity / Classification:** **Low** | **`VERIFIED` / `NOT VERIFIED`**
- **Workstream:** QA / CI Gate Engineering
- **Evidence:**
  - `.github/workflows/ci.yml:1670–1674`: `Stage 8` enforces per-app branch coverage via `test_phase3..test_phase7`, targeting `--cov=apps/integrations` on `test_phase7_*.py` and omitting `apps/analytics` until Phase 8 tests exist.
  - CI `Stage 8` excludes `cloud_live` (`6` tests deselected in Run `53331054872`).
  - `backend/apps/industryops/services/internships.py` carries `# pragma: no cover` on `# _create_internship_application_unlocked`.
- **Exact Reason:** Normal while `P7.5` (`GOV-024`) is locked and live S3/ClamAV credentials are externalized; however, Phase 8 will add `apps/analytics` and `apps/reports` enhancements that MUST be wired explicitly into `ci.yml` `Stage 8` (`--cov=apps/analytics --cov=apps/reports --cov-fail-under=85`).
- **Remediation Resolution (`feat/phase7-closure-remediation`):**
  1. Formally deferred `P7.5` Workflow D (`AC-XMOD-D`) pending `GOV-024` per PO Decision #1; created [PHASE_7_GOV024_DEFERRAL_RECORD.md](./PHASE_7_GOV024_DEFERRAL_RECORD.md) preserving `403 GOVERNANCE_POLICY_PENDING`.
  2. Added [phase7-p72-innovation-workflow-a.spec.ts](../../frontend/e2e/phase7-p72-innovation-workflow-a.spec.ts) + isolated fixture [provision_workflow_a_innovation.py](../../frontend/e2e/helpers/provision_workflow_a_innovation.py) covering the end-to-end `INNOVATION` SponsoredProject Workflow A journey (`ISS-P7-02`).
  3. Remediated [provision_e2e_user.py](../../frontend/e2e/helpers/provision_e2e_user.py), [auth.ts](../../frontend/e2e/helpers/auth.ts), and [phase7-p74-workflow-c.spec.ts](../../frontend/e2e/phase7-p74-workflow-c.spec.ts) for genuine `ScopeLevel.OWNED_ONLY` verification (`ISS-P7-04`).
  4. Reconciled all 17 active specs + `auditor` read-only permissions across security, business, frontend, and PM docs (`ISS-P7-06`), audited `provision_innovation_entitlements --verify-only` & staging blocker (`ISS-P7-03`), and audited superseded `PR #27` (`ISS-P7-07`); see [PHASE_7_REMEDIATION_EVIDENCE.md](./PHASE_7_REMEDIATION_EVIDENCE.md) & [PHASE_7_CLOSURE_DECISION.md](./PHASE_7_CLOSURE_DECISION.md).

### `ISS-P7-09` — Open Pre-Existing Governance Dependencies (`GOV-003` / `GOV-005` / `GOV-015`)
- **Severity / Classification:** **Low** for Phase 7 engineering; **High Impact** on Phase 8 design / Commercial ops | **`VERIFIED`**
- **Workstream:** Cross-Cutting Governance
- **Evidence:**
  - `docs/11-project-management/GOVERNANCE_DECISION_REGISTER.md` (`GOV-003` `G4-Q4`/`G4-Q5`, `GOV-005` post-grace archival retention/deletion, `GOV-015` disabled `PROPOSED_PERMISSIONS_GOV_015` & `base.py:194` `LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`)
- **Exact Reason:** `GOV-015` remaining `False` means **all `15` active non-portal roles hold `analytics.dashboard.view`**, requiring careful section-level composite RBAC gating on Phase 8 Unified Dashboard widgets rather than relying on granular `.view` permissions.
- **Recommended Action:** Carry forward composite existing-permission gating (`M5.7`/`M6.7`/`P7.1` pattern) in Phase 8 UNLESS PO explicitly approves activating `GOV-015` and/or granting `auditor` read-only analytics export access.
