# LabOps M4.7 — Playwright CI Failure Investigation & Remediation Report

**Report Date:** 2026-12-07  
**Repository & Branch:** `muskan-kumar-ece/labops` — `feat/labops-m4.7-operational-dashboard`  
**Pre-Remediation Baseline Commit (CI Run `#97`):** `7b5663892ed07cdac66a2fb3e1cc80d7bbed2243` (atop `15e563d8a51ddbdc399d6af0abdc268cf34d3da2` and `origin/main` `3aebd24533e9117905a1e2169b08c9a581a6d74b`)  
**Status Breakdown:**
- **Remediation:** **Complete (Local Targeted E2E Fixes Applied & Committed Atop `7b56638`)**
- **Local Verification:** **Passed (Static, Unit, Build & Test Collection Suites; Real PG16 & Live Playwright Execution Blocked Locally by Missing Infra)**
- **Remote CI Verification:** **Pending (Awaiting Owner Push Authorization; No Push, PR, Merge, Deploy, or Phase-4 Closure Claimed)**

---

## 1. CI Run `#97` Evidence Summary

- **GitHub Actions Run:** `#97` (`47810435972`), URL `https://github.com/muskan-kumar-ece/labops/actions/runs/47810435972`
- **Artifacts Uploaded:** `gitleaks-results.sarif` (`16054169502`, `6756` bytes); full Playwright job logs (`146601357494`) retained for diagnostics (no separate Playwright ZIP artifact uploaded by workflow).
- **Job Outcomes at `7b5663892ed07cdac66a2fb3e1cc80d7bbed2243`:**
  1. `Secret Detection (Gitleaks)` (`146599128684`): **`success`**
  2. `Frontend Format, Lint, Typecheck, Vitest & Next Build` (`146599129167`): **`success`**
  3. `Backend Lint, Typecheck, DAG, OpenAPI & Real PG 16 Tests` (`146599129392`): **`success`** (`276 passed, 6 deselected, 11 warnings in 41.81s`, `87.34%` branch coverage; Phase-3 `52 passed` at `87.95%`; Phase-4 `105 passed` at `86.28%`; [dashboard.py](../../backend/apps/labops/services/dashboard.py) `98%`)
  4. `Phase 0-3 Full-Stack Playwright Smoke & Accessibility (PG 16 + Redis)` (`146601357494`): **`failure`** (`48 passed, 2 failed` across `50` tests)
     - Passed M4.7 E2E tests (`4`): SSR deep-link gate and `department_head` / `student_portal_user` scope containment across both `desktop-chromium` and `mobile-chromium`.
     - Failed M4.7 E2E tests (`2`): `authenticated admin inspects all 11 KPIs, filters by isolated campus/dept, toggles include_retired & verifies Axe compliance` (`desktop-chromium` and `mobile-chromium`) in [phase4-m47-labops.spec.ts](../../frontend/e2e/phase4-m47-labops.spec.ts#L24).

---

## 2. Root Cause Analysis — Failure A (`[role="alert"]` Count `2` Instead of `1`)

- **Observed Error (`desktop-chromium` attempts `#0` & `#1` at [phase4-m47-labops.spec.ts:185](../../frontend/e2e/phase4-m47-labops.spec.ts#L185)):**
  `Error: expect(locator).toHaveCount(expected) failed` — `Locator: locator('[role="alert"]')`, `Expected: 1`, `Received: 2`.
- **UI & DOM Component Inspection:**
  1. Application components on `/labops/dashboard`:
     - [AppShell.tsx](../../frontend/components/layout/AppShell.tsx#L333) (`role="alert"`) renders only when `!auth.mfa_verified` (inactive after MFA sign-in).
     - [SubscriptionBanner.tsx](../../frontend/components/layout/SubscriptionBanner.tsx#L104) renders `null` while subscription is `ACTIVE` and writable.
     - [LabOpsDashboardPage](../../frontend/app/(platform)/labops/dashboard/page.tsx#L226-L238) intentionally renders the paused-metric warning callout without `role="alert"`; [ErrorState.tsx](../../frontend/components/shared/ErrorState.tsx#L20) was unmounted (prior API requests returned HTTP `200`).
     - Only [DateRangePicker.tsx](../../frontend/components/shared/DateRangePicker.tsx#L79-L80) renders an application validation alert (`<p role="alert">Start date cannot be later than end date.</p>`), verified in isolation by [phase4-m47-labops.test.tsx](../../frontend/tests/phase4-m47-labops.test.tsx#L431-L433) (`expect(await screen.findAllByRole("alert")).toHaveLength(1)`).
  2. Framework live region (`frontend/node_modules/next/dist/client/components/app-router-announcer.js:13-25`):
     Next.js 16 App Router injects an off-screen Shadow DOM element `announcer.id = '__next-route-announcer__'; announcer.role = 'alert';`. Playwright CSS locators pierce Shadow DOM automatically, so `page.locator('[role="alert"]')` matched both Next.js's route announcer (`1`) and `DateRangePicker`'s validation `<p role="alert">` (`1`), yielding `2`.
  3. Precedent in repo: Sibling [phase4-m46-labops.spec.ts](../../frontend/e2e/phase4-m46-labops.spec.ts#L158-L160) already handles this via `page.locator('[role="alert"]:not(#__next-route-announcer__)')`.
- **Why Original Test Failed & Why UI Should Not Be Altered:**
  The UI produces zero duplicate application alerts and preserves proper single-alert WCAG validation semantics (`role="alert"` on invalid date order only). The E2E selector omitted Next.js's `:not(#__next-route-announcer__)` filter.

---

## 3. Root Cause Analysis — Failure B (`POST /api/v1/organization/campuses/` Returned HTTP `403`)

- **Observed Error ([phase4-m47-labops.spec.ts:76](../../frontend/e2e/phase4-m47-labops.spec.ts#L76)):**
  `POST /api/v1/organization/campuses/` returned `403` (`403 377` bytes in Django access log) on `desktop-chromium` `Retry #2` and all `mobile-chromium` attempts (`#0`, `#1`, `#2`).
- **Role, Permission, Tenant & Quota Trace:**
  1. Seeded & dynamically provisioned M4.7 admin credentials ([auth.ts](../../frontend/e2e/helpers/auth.ts#L276-L298), [provision_e2e_user.py](../../frontend/e2e/helpers/provision_e2e_user.py#L148-L176)) hold role `institution_admin` with `ScopeLevel.TENANT` inside tenant `e2e-ci-workspace`.
  2. Verified in [catalog.py](../../backend/apps/permissions/catalog.py#L189-L195) (`DEFAULT_ROLE_DEFINITIONS`): `institution_admin` receives `ALL_TENANT_CANONICAL_CODES`, including `organization.campuses.manage` and `organization.departments.manage` (`ADMIN_HAS_CAMPUS_MANAGE=True`, `ADMIN_HAS_DEPT_MANAGE=True`).
  3. Proof it was NOT a missing permission: In the **exact same CI run**, `POST /api/v1/organization/campuses/` succeeded with **`201 Created`** (`288` bytes) on `desktop-chromium` attempt `#0` (`11:34:34`) and `Retry #1` (`11:34:45`), before returning `403` (`377` bytes) on every subsequent attempt (`11:35:14`, `11:35:18`, `11:35:22`).
  4. Underlying capacity rule:
     - [.github/workflows/ci.yml](../../.github/workflows/ci.yml#L935-L946) provisions `e2e-ci-workspace` via `provision_subscription_for_tenant(tenant_id=t.id, initial_status=SubscriptionStatus.ACTIVE)` and creates `Main Campus` (`1/3`).
     - [services.py](../../backend/apps/subscriptions/services.py#L73-L75) sets `_DEV_FALLBACK_LIMITS[EntitlementKey.MAX_CAMPUSES] = 3`.
     - [`create_campus`](../../backend/apps/organizations/org_services.py#L183-L188) calls `assert_entitlement_quota(tenant_id=tenant_id, entitlement_key="max_campuses", requested_delta=1)`, which raises `QuotaExceededError` (`HTTP 403`, `QUOTA_EXCEEDED`, matching `375`–`377` byte DRF envelope) once `current_usage == 3`.
     - Even without retries, CI executes `npm run test:e2e && npx playwright test --repeat-each=3 --retries=0` (`8` runs per spec), which would require `1 + 8 = 9` campuses inside `e2e-ci-workspace` against `max_campuses = 3`.
  5. Sibling comparison: [phase4-m46-labops.spec.ts](../../frontend/e2e/phase4-m46-labops.spec.ts#L59-L86) already reads `GET /api/v1/auth/me/` to reuse `membership.primary_campus_id`, avoiding exhausting `MAX_CAMPUSES`. Meanwhile, `create_department` has no department count cap (`MAX_LABORATORIES = 25`, `MAX_ASSETS = 500` have ample headroom for `16` labs and `16` assets across `8` CI iterations).
- **Governance & Backend Decision:**
  Zero backend permission or quota defects exist. `assert_entitlement_quota`, `_DEV_FALLBACK_LIMITS` (`GOV-003` boundary), `GOV-015` (`LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False`), `GOV-013`, `GOV-038`, and `.github/workflows/ci.yml` were all left completely unchanged.

---

## 4. Exact Code Changes

Only [phase4-m47-labops.spec.ts](../../frontend/e2e/phase4-m47-labops.spec.ts) (`+15/-19` lines) plus this remediation report & index registration changed:

1. **Failure B Fix ([phase4-m47-labops.spec.ts#L69-L78](../../frontend/e2e/phase4-m47-labops.spec.ts#L69-L78)):**
   Replaced `POST /api/v1/organization/campuses/` with `GET /api/v1/auth/me/` to obtain `meData.membership.primary_campus_id` (`campusId`) matching sibling `phase4-m46-labops.spec.ts`, while still creating a fresh run-isolated `Department` (`D2-${tag}` via `POST /api/v1/organization/departments/`), `LaboratoryType`, `AssetCategory`, `Laboratory`, active asset, and decommissioned asset—keeping campus filter selection, department cascading, isolated `1 -> 2` retired-toggle counts, and unlimited-repeat safety intact.
2. **Failure A Fix ([phase4-m47-labops.spec.ts#L179-L195](../../frontend/e2e/phase4-m47-labops.spec.ts#L179-L195)):**
   Updated the Playwright alert locator to `page.locator('[role="alert"]:not(#__next-route-announcer__)')`, strictly asserting `toHaveCount(1)` and `toContainText(/Start date cannot be later than end date/i)` while invalid, and `toHaveCount(0)` after `Clear dates` and `Reset filters`.

*(Zero edits to backend source, migrations, frontend application source, `.github/workflows/ci.yml`, `GOVERNANCE_DECISION_REGISTER.md`, or `c:/workflow/procamp`.)*

---

## 5. Verification Results & Infrastructure Limitations

### Backend Verification
- `ruff format --check .` -> **Passed** (`252 files already formatted`)
- `ruff check . ..\frontend\e2e\helpers\provision_e2e_user.py` -> **Passed** (`All checks passed!`)
- `mypy config apps` -> **Passed** (`Success: no issues found in 206 source files`)
- `pytest tests/test_phase2_org_api_and_security_unit.py tests/test_phase2_rbac_and_platform_unit.py tests/test_phase4_m47_unit.py -v` -> **Passed** (`21 passed in 3.51s`: `4` org/security, `8` RBAC/platform, `9` M4.7 unit tests)
- `pytest -m "not postgres_rls and not cloud_live" --cov=apps --cov-branch` -> **Passed (Offline Filtered Subset)** (`250 passed, 32 deselected, 11 warnings in 56.27s`; `79%` offline branch coverage)

### Frontend Verification
- `npx prettier --check e2e/phase4-m47-labops.spec.ts` -> **Passed** (`All matched files use Prettier code style!`)
- `npm run lint` (`eslint .`) -> **Passed** (`exit 0`)
- `npm run typecheck` (`next typegen && tsc --noEmit`) -> **Passed** (`exit 0`)
- `npm run test` (`vitest run`) -> **Passed** (`11 passed (11)` files, `75 passed (75)` tests in `18.07s`, including `7` M4.7 dashboard tests)
- `npm run build` (`next build`) -> **Passed** (`Next.js 16.4.6 (Turbopack)`, `/labops/dashboard` dynamic route `ƒ`)
- Playwright collection only (`npx playwright test e2e/phase4-m47-labops.spec.ts --list` & `npx playwright test --list`) -> **Passed Collection Only** (`Total: 6 tests in 1 file` for M4.7; `Total: 50 tests in 7 files` overall — **NOT** execution)

### Integration & E2E Infrastructure Limitations (Local Host)
- Local workstation audit confirmed **`docker=MISSING`**, **`psql=MISSING`**, **`pg_isready=MISSING`**, **`redis-server=MISSING`**, no installed WSL2 Linux distributions, no local Postgres/Redis services, and unset `DATABASE_HOST` (`tests/db_safety.py` blocks Neon).
- Consequently, the following integration checks could **not** execute locally after edits and remain **pending remote GitHub Actions CI**:
  - Live full-stack Playwright execution (`desktop-chromium`, `mobile-chromium`, `--repeat-each=3 --retries=0`, and browser Axe accessibility verification against running PG16 + Redis + Django + Next.js)
  - Real PostgreSQL 16 workflow job re-execution (note: unchanged backend PG16 suite already passed at `7b56638` in Run `#97` `146599129392` with `276 passed, 6 deselected` at `87.34%`)

---

## 6. Git State, Protected WIP & Remaining Risks

- **Branch:** `feat/labops-m4.7-operational-dashboard`
- **Baseline Pre-Commit HEAD:** `7b5663892ed07cdac66a2fb3e1cc80d7bbed2243` (remediation commit authored locally atop this SHA)
- **Protected WIP Worktree (`c:/workflow/procamp`):** Verified **untouched** at `e4a701065c7e144d56c8763bedabe79284521c3f` (`25` uncommitted/untracked entries preserved)
- **Remote Operations:** None performed (`git push`, PR creation, merge, deployment, and Phase-4 closure await explicit owner authorization).
- **Remaining Risks:**
  1. Multi-campus switching between two distinct seeded campuses inside Playwright E2E itself is not exercised in `phase4-m47-labops.spec.ts` because `e2e-ci-workspace` caps `max_campuses = 3` across `8` parallel/repeated E2E executions; multi-campus isolation remains verified by real PG16 `test_phase4_m47_postgres.py` (`labops_app` `FORCE RLS`) and Vitest unit tests (`camp-1` vs `camp-2`).
  2. Live CI verification of `phase4-m47-labops.spec.ts` under `--repeat-each=3 --retries=0` (`desktop-chromium` + `mobile-chromium` + Axe) still requires pushing this remediation commit to GitHub Actions after owner authorization.
