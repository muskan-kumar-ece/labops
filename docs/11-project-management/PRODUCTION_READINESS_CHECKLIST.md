# LabOps — Production Readiness Checklist

**Document Status:** Active (Wave 7 — Implementation Readiness & Project Management)  
**Primary Authority:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) | [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md) | [BACKUP_DISASTER_RECOVERY.md](../10-deployment/BACKUP_DISASTER_RECOVERY.md) | [SECURITY_SPECIFICATION.md](../03-security/SECURITY_SPECIFICATION.md)

> **Evidence Integrity Rule:** **NO checklist item may be marked `PASSED` without verifiable execution evidence.** Because zero application code or cloud infrastructure has been built yet (Wave 7 documentation stage), every item below accurately reflects **current execution status** (`NOT STARTED` for engineering/deployment tasks, or `BLOCKED` where an explicit external/PO/Security/Legal/Infra approval gate blocks execution)—never falsely claiming implementation or testing has passed. Allowed statuses: `NOT STARTED`, `IN PROGRESS`, `BLOCKED`, `PASSED`, `FAILED`, `NOT APPLICABLE`.

---

## Status Summary & Gate Tracking Legend

- **Specifications (`Waves 0–7` Docs):** Complete across all 24 readiness domains below (`43/43` checklist items traced). **Documentation completion must never be treated as implementation completion or operational approval.**
- **Execution Gate Status (`PHASE-2` Technical Build & Targeted Remediation Complete Locally — `2026-11-29`; see [PHASE_2_PROGRESS_REPORT.md](./PHASE_2_PROGRESS_REPORT.md), [PHASE_2_TARGETED_REMEDIATION_REPORT.md](./PHASE_2_TARGETED_REMEDIATION_REPORT.md), [PHASE_1_GITHUB_CI_EXECUTION_REPORT.md](./PHASE_1_GITHUB_CI_EXECUTION_REPORT.md) & [PHASE_1_LIVE_INFRASTRUCTURE_ACCEPTANCE_REPORT.md](./PHASE_1_LIVE_INFRASTRUCTURE_ACCEPTANCE_REPORT.md)):** **`1 PASSED` | `0 FAILED` | `12 IN PROGRESS` | `22 NOT STARTED` | `8 BLOCKED`**
  - `PASSED`: `PRC-02-01` (modular monolith 5-contract acyclic DAG passed in local Phase-2 checks across 96 files and in Phase-1 GitHub Actions Run `46237235233`).
  - `BLOCKED`: Remaining `8` items blocked on unresolved external specialist (`CA`, `Security`, `Legal`), commercial pricing/vendor procurement, or unvalidated SLA/DR benchmarks (`PRC-01-04`, `PRC-05-01`, `PRC-06-02`, `PRC-06-03`, `PRC-14-01`, `PRC-16-01`, `PRC-17-01`, `PRC-19-01`).
  - `IN PROGRESS`: `PRC-02-03`, `PRC-03-01`, `PRC-03-02`, `PRC-03-03`, `PRC-04-01`, `PRC-04-02`, `PRC-05-02`, `PRC-05-03`, `PRC-06-01`, `PRC-11-01`, `PRC-12-01`, and `PRC-18-01`. Phase-1 CI gates passed in Run `46237235233`; Phase-2 Auth, MFA, RBAC, Organization Admin, and Platform Control Plane completed targeted remediation ([PHASE_2_TARGETED_REMEDIATION_REPORT.md](./PHASE_2_TARGETED_REMEDIATION_REPORT.md)) and passed all offline backend (`110` tests at `92%` Phase-2 coverage, `ruff`, `mypy`, `import-linter` `5/5`, `bandit`, `pip-audit`, `spectacular --validate`) and frontend (`Prettier`, `ESLint`, `tsc`, Vitest `21/21`, `npm audit`, `next build`, `14` Playwright specs listed) checks locally (`2026-11-29`). Real PostgreSQL 16 Stage 7a rollback + `test_phase2_postgres.py` + `test_phase2_postgres_regressions.py` (`@pytest.mark.postgres_rls`) and live Playwright (`smoke.spec.ts` + `phase2-auth-flows.spec.ts`) await GitHub Actions CI run after PO-authorized commit/push, alongside future Phase 3–10 deliverables.
  - `NOT STARTED`: Pending Phase 3–10 build, integration, or release tasks (including `PRC-01-02`, `PRC-01-03`, `PRC-15-01`).

---

## 24-Domain Production Readiness Matrix

### 1. Product Approval
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-01-01` | Core locked decisions confirmed (`1 unified platform`, 3 modules all-in-one, no split purchase, India-wide) | PO architecture & PRD walkthrough | Signed PO Charter confirming Wave 1–7 baselines & `2026-11-27` Governance Resolution *(walkthrough/execution pending)* | Product Owner | `NOT STARTED` | `BLOCKER` | `Master PRD §24` |
| `PRC-01-02` | Implement `FOLLOW_LAB_LOCK` booking conflict default w/ `EXCLUSIVE_INDEPENDENT` overrides (`ADR-011`, `GOV-009` **`APPROVED`** `2026-11-27`) | Booking conflict service & DB lock tests | Passing `TESTING_STRATEGY §5` suite *(Governance approved via `GOV-009`; awaits Phase 4 build)* | Backend / QA | `NOT STARTED` | `BLOCKER` | `ADR-011`, `GOV-009` |
| `PRC-01-03` | Implement separated faculty/student/configurable innovation quotas (`GOV-004` **`APPROVED`**) & exclude `PSC-01`–`PSC-09` from P0 build (`GOV-010` **`APPROVED`**) | ResearchOps quota guard + 81-table P0 diff | Passing `AC-RES-02` quota separation test *(Governance approved via `GOV-004`/`010`; numeric limits remain in `PRC-16-01`)* | Product Owner / Backend | `NOT STARTED` | `BLOCKER` | `SUBSCRIPTION_BILLING §3`, `GOV-004`, `GOV-010` |
| `PRC-01-04` | Design System tokens (`GOV-011` **`APPROVED`** MVP baseline) & LabOps trademark/domain clearance (`GOV-012`) | Brand trademark & domain search | Legal trademark/domain clearance certificate (**Blocked by:** **`REQUIRES LEGAL REVIEW`** per `GOV-012`) | Product Owner / Legal | `BLOCKED` | `NON-BLOCKER` *(Pilot)* / `BLOCKER` *(Public Launch)* | `Master PRD §1`, `GOV-011`, `GOV-012` |

### 2. Architecture Approval
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-02-01` | Modular monolith (`Django/DRF` + `Next.js`) acyclic DAG (`Layer 4 → 0`) enforced | `import-linter` contract run in CI | GitHub Actions Run `46237235233` passed (`Contracts: 5 kept, 0 broken` across 74 files) | Tech Lead / Backend Architect | `PASSED` | `BLOCKER` | `MODULE_DEPENDENCIES §4, §8` |
| `PRC-02-02` | Cross-module writes route exclusively via domain service boundaries & transactional outbox | Code review + integration tests | Passing Workflows A–E & outbox rollback tests | Backend Architect | `NOT STARTED` | `BLOCKER` | `INTEGRATION_ARCHITECTURE §1–10` |
| `PRC-02-03` | Implement `TanStack Query` caching (`GOV-033`) & CI dev/test toolchain (`GOV-032`, `GOV-034` **`APPROVED`** `2026-11-27`) | Phase 0+ toolchain config & CI verification | Phase-0/1 CI toolchain passed in Run `46237235233`; Phase-2 frontend auth/RBAC/org/platform pages with `tenantQueryKey`, CSRF retry rotation, StrictMode refresh recovery & `queryClient.clear()` switch passed Prettier/ESLint/`tsc`/Vitest (`21/21`)/`next build` locally (`2026-11-29`); updated Playwright CI & Phase 3+ screens pending | Tech Lead | `IN PROGRESS` | `BLOCKER` | `FRONTEND_ARCH §4`, `GOV-032`–`034` |

### 3. Database Readiness
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-03-01` | All `81` tables migrated cleanly on PostgreSQL 16+ under `labops_migrator` w/ `btree_gist` | Migration dry-run on clean PG 16 | Phase-1 (`15/81` domain tables, `27` rows) passed full apply/rollback-to-zero/re-apply on PG `16.16` in CI Run `46237235233`; Phase-2 added reversible `accounts/0003` & `permissions/0005` (`makemigrations --check`, `MigrationLoader`, 5-col `GRANT UPDATE` & `_unseed_canonical_permissions` RLS policy-cleanup unit-verified in `test_migrations_and_sql.py`); Stage 7a PG16 CI & Phase 3–6 tables pending | DBA / Backend Lead | `IN PROGRESS` | `BLOCKER` | `DATA_DICTIONARY §1–9`, `DEPLOYMENT_ARCH §6` |
| `PRC-03-02` | All constraints active (`EXCLUDE USING gist`, XOR `CHECK`s, composite `(tenant_id, ...)` FKs, `total_paise` check, immutability triggers) | Real PostgreSQL constraint test suite | Phase-1 constraints, composite FKs, and immutable/RBAC triggers passed real PostgreSQL `16.16` suite (`test_postgres_rls.py` in CI Run `46237235233`) + Neon PG `18.7` catalog audit; Phase 3+ `EXCLUDE`/money checks pending | Backend / QA | `IN PROGRESS` | `BLOCKER` | `DATABASE_CONSTRAINTS §1–15`, `TESTING_STRATEGY §4.2` |
| `PRC-03-03` | PgBouncer transaction pooling configured (`DATABASE_CONN_MAX_AGE = 0`, no session `SET`) | Sequential multi-tenant pooled load check | Verified on live Neon `-pooler.` (`CONN_MAX_AGE=0`, `DISABLE_SERVER_SIDE_CURSORS=True`, `prepare_threshold=None`) and PG `16.16` sequential GUC reuse test in Run `46237235233`; staging multi-tenant load test pending | DBA / SRE | `IN PROGRESS` | `BLOCKER` | `DATABASE_DESIGN §17`, `ENV_CONFIG §1.3` |

### 4. Multi-Tenant Isolation
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-04-01` | `labops_app` runtime DB role verified non-superuser and `rolbypassrls = false` | DB catalog assertion + Django startup guard | Passed on PG `16.16` in CI Run `46237235233` (`Stage 7b` + `Stage 8` role catalog test + `e2e-smoke` `/health/ready/` `200`) and live Neon PG `18.7` | SRE / Security Lead | `IN PROGRESS` | `BLOCKER` | `MULTI_TENANCY §10`, `ENV_CONFIG §5` |
| `PRC-04-02` | Every Tier 2/3 table passes `FORCE ROW LEVEL SECURITY` fail-closed & cross-tenant attack simulation | Real PG 16 isolation test suite | Phase-1 Tier 2/3 tables (`11` RLS tables) passed full real PostgreSQL `16.16` `TestPostgresRLSIntegration` suite in CI Run `46237235233` (`76 passed`) + Neon PG `18.7`; Phase 2–6 domain tables pending | QA / Security Lead | `IN PROGRESS` | `BLOCKER` | `TESTING_STRATEGY §4.1`, `AC-PLT-06` |
| `PRC-04-03` | Affiliated college metadata (`institution_relationships`) & Redis cache keys (`labops:v1:t:{tid}:*`) verified isolated | Multi-campus + affiliated college integration test | Passing `AC-XMOD-E` + Redis key namespace audit | Backend / QA | `NOT STARTED` | `BLOCKER` | `ADR-007`, `AC-XMOD-E` |

### 5. Authentication & Authorization
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-05-01` | Approve JWT TTL defaults (`15m` / `7d`), rate limits (`SEC §12`), and 5 proposed `.view`/support RBAC keys | Security & RBAC formal review | Signed Security approval record (**Blocked by:** **`REQUIRES SECURITY APPROVAL`**) | Security Lead | `BLOCKED` | `BLOCKER` | `AUTH §4`, `SEC §12`, `API_SPEC §10` |
| `PRC-05-02` | Invite-only onboarding, Argon2id hashing, `HttpOnly` cookies, CSRF, refresh rotation & family revocation verified | Auth integration & replay test suite | Implemented in `auth_crypto.py`, `auth_services.py`, `auth_views.py`, `password_reset.py`; offline unit & security regression tests (`110/110` BE tests at `92%` Phase-2 cov incl. `test_phase2_auth_unit.py` + `test_phase2_targeted_remediation_unit.py`) pass locally (`2026-11-29`); full HTTP PG16 `test_phase2_postgres*.py` + live Playwright `phase2-auth-flows.spec.ts` pending CI run | Backend / QA | `IN PROGRESS` | `BLOCKER` | `AUTH §1–13`, `AC-PLT-07` |
| `PRC-05-03` | Mandatory TOTP MFA for `platform_super_admin`, `institution_owner`, `institution_admin`/`university_admin` & full 15-role matrix + `DENY`-wins overrides verified | Automated role × endpoint matrix tests | Implemented in `catalog.py`, `evaluator.py`, `role_services.py`, `platform_admin/services.py` (protected-admin overrides/invites/campus MFA reset & SSR MFA gate enforced); offline RBAC/MFA/ScopeResolver unit tests (`110/110`) + Vitest (`21/21`) pass locally (`2026-11-29`); full PG16 role matrix `test_phase2_postgres*.py` pending CI run | Security / QA | `IN PROGRESS` | `BLOCKER` | `AUTH §10, §14, §30`, `AC-PLT-05` |

### 6. Security
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-06-01` | OWASP ASVS/Top 10 test matrix passed (IDOR, QR opacity, SQLi/XSS, CSRF, SSRF, log scrubbing, `pip-audit`/`npm audit`/`bandit`/`gitleaks`) | CI security scans + automated pentest scripts | `bandit`, `pip-audit`, `npm audit`, and `gitleaks` (full 6-commit history) passed `0` issues/leaks in CI Run `46237235233` + log scrubbing unit-tested; full Phase 2–9 OWASP pentest suite pending | Security Engineer | `IN PROGRESS` | `BLOCKER` | `TESTING_STRATEGY §7`, `SECURITY_SPEC §5–31` |
| `PRC-06-02` | Two-step S3 upload magic-byte rejection (`.svg`/`.exe` blocked) + ClamAV decision (`CLEAN` vs staging `SKIPPED` documented) signed | File upload integration tests + Security review | Passing spoofed-`.exe` `415` test + signed AV deployment policy (**Blocked by:** **`REQUIRES SECURITY APPROVAL`**) | Security Lead / SRE | `BLOCKED` | `BLOCKER` | `SEC §16–17`, `ENV_CONFIG §1.4` |
| `PRC-06-03` | India DPDP legal pack finalized (Privacy Policy, Terms, B2B DPA, minor `<18` clause, breach SLAs, tax retention) | Qualified Indian Legal Counsel review | Signed Legal Counsel clearance & published policies (**Blocked by:** **`REQUIRES LEGAL REVIEW`**) | Legal Counsel / PO | `BLOCKED` | `BLOCKER` | `DATA_PRIVACY §16–20` |

### 7. LabOps Readiness
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-07-01` | Labs, QR asset lifecycle, maintenance, calibration, stock ledger, suppliers/purchases, `btree_gist` bookings & bulk `.xlsx` import pass | Automated unit/integration/concurrency + E2E tests | Passing `AC-LAB-01`–`09` + 10-thread stock & parallel booking concurrency logs | Backend / Frontend / QA | `NOT STARTED` | `BLOCKER` | `LABOPS_SPEC §3`, `AC-LAB-01`–`09` |
| `PRC-07-02` | Asset deletion blocked (`409 ASSET_HAS_OPERATIONAL_HISTORY`) once operational records exist; formula-escaped error CSV verified | Negative API & export tests | Passing `AC-LAB-03` & `AC-LAB-09` test runs | QA Engineer | `NOT STARTED` | `BLOCKER` | `ADR-011`, `AC-LAB-03`, `09` |

### 8. ResearchOps Readiness
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-08-01` | Faculty/student profiles (0 staff seats), unified 3-type projects, guides, XOR team members, milestones/Beat alerts, funding ledger & pub/patent verification pass | API/DB constraint + `freezegun` Beat tests | Passing `AC-RES-01`–`06` & Playwright `Journey #13–14` | Backend / Frontend / QA | `NOT STARTED` | `BLOCKER` | `RESEARCHOPS_SPEC §4`, `AC-RES-01`–`06` |

### 9. IndustryOps Readiness
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-09-01` | Companies, non-login contacts, MoUs + expiry sweeps, officer internships + PPOs, visits, expert sessions, sponsorships & outcomes pass | API/Beat integration + non-login check | Passing `AC-IND-01`–`05` & Playwright `Journey #15, 17` | Backend / Frontend / QA | `NOT STARTED` | `BLOCKER` | `INDUSTRYOPS_SPEC §5`, `AC-IND-01`–`05` |

### 10. Cross-Module Workflows
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-10-01` | Workflows `A`, `B`, `C`, `D`, `E` verified end-to-end with transactional outbox crash/rollback & duplicate delivery fault injection | Cross-module integration & Playwright suite | Passing `AC-XMOD-A`–`E` + `TESTING_STRATEGY §8` fault-injection pass | Full-Stack / QA Lead | `NOT STARTED` | `BLOCKER` | `BUSINESS_LOGIC §4`, `AC-XMOD-A`–`E` |

### 11. API Readiness
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-11-01` | All `/api/v1/` endpoints match `API_SPECIFICATION.md`, uniform error envelope, pagination (`25/100`), allowlisted ordering & `Idempotency-Key` | `spectacular --validate --fail-on-warn` + API contract suite | Phase-2 `/api/v1/auth/*`, `/api/v1/organization/*`, `/api/v1/platform/*` exported cleanly (`openapi-v1.yaml` + `v1.ts` with 0 warnings); Phase 3–6 domain modules & PG16 API tests pending | Backend / API Owner | `IN PROGRESS` | `BLOCKER` | `API_SPEC`, `API_ERR`, `API_VER` |

### 12. Frontend Readiness
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-12-01` | All canonical App Router screens, SSR cookie auth redirects, CSRF/single-flight refresh, `TanStack Query` tenant keys, loading/empty/error states & PWA shell pass | Vitest + Playwright `Journey #1–20` (`desktop + 390x844 mobile`) | Phase-2 App Router screens (`(auth)`, `(platform)`, `(platform-admin)`), SSR mandatory-MFA layout guards, `Dialog`/`Sheet` focus trap, `h1` landmarks, Vitest (`21/21`), and `next build` passed locally (`2026-11-29`); `14` Playwright desktop/mobile specs ready for CI & Phase 3–8 domain modules pending | Frontend Lead / QA | `IN PROGRESS` | `BLOCKER` | `FRONTEND_ARCH §1–6`, `UI_UX §1–5` |

### 13. Accessibility
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-13-01` | Target WCAG 2.2 AA compliance (contrast, keyboard Dialog/Drawer focus trap, `aria-sort`, form error associations) verified across core routes *(note: no false external certification claimed)* | `@axe-core/playwright` automated scan + manual keyboard audit | Zero Critical/Serious `axe` violations across core journeys | Frontend / QA | `NOT STARTED` | `BLOCKER` | `DESIGN_SYSTEM §5`, `TESTING_STRATEGY §3` |

### 14. Performance
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-14-01` | Approve proposed API/dashboard latency & query thresholds (`PERFORMANCE_REQUIREMENTS §2`) | PO & Tech Lead gate sign-off | Approved `Mandatory Release Thresholds` document (**Blocked by:** **`REQUIRES PRODUCT OWNER APPROVAL`**) | Product Owner / Tech Lead | `BLOCKED` | `BLOCKER` | `PERFORMANCE_REQ §2` (`PROPOSED`) |
| `PRC-14-02` | `k6`/`Locust` baseline, peak burst, contention, saturation & soak suites executed across `>=10` synthetic multi-campus tenants; `pg_stat_statements` clean; 38 analytics KPIs verified | Staging load test & CI N+1 assertions (`<= 15` queries) | Signed load test benchmark report + passing `AC-LAB-10`, `AC-RES-07`, `AC-IND-06` | SRE / QA Lead | `NOT STARTED` | `BLOCKER` | `PERFORMANCE_REQ §7–8`, `ANALYTICS §4` |

### 15. Testing and Acceptance
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-15-01` | Implement automated coverage gate (`>= 85%` core backend services, `100%` endpoint RBAC/RLS tests — `GOV-014` **`APPROVED`** `2026-11-27`) | Full CI coverage & RBAC/RLS matrix run | Verified CI coverage report meeting `>= 85%` / `100%` baseline *(Governance approved `GOV-014`; Phase 9 execution pending)* | QA Lead / Backend | `NOT STARTED` | `BLOCKER` | `TESTING_STRATEGY §10`, `GOV-014` |
| `PRC-15-02` | All `13` CI stages & all `38` `AC-*` acceptance tests pass in Staging release candidate | Full CI run + QA sign-off matrix | Green CI build artifact + signed `AC-*` pass matrix | QA Lead | `NOT STARTED` | `BLOCKER` | `ACCEPTANCE_CRITERIA`, `TESTING_STRATEGY §10` |

### 16. Subscription and Billing
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-16-01` | Approve final annual tier prices, add-on unit rates, numeric plan quotas, `max_companies`/`max_assets`/`INNOVATION` rules, post-grace policy (`GOV-001`–`005` sub-items), CA verification of `tax_inclusive=false`/`gst_rate_bps`/`sac_code` & invoice retention (`GOV-006`–`008`) | PO commercial lock + Chartered Accountant review | Signed Commercial & CA Tax Memo (**Blocked by:** **`REQUIRES PRODUCT OWNER APPROVAL`** + **`REQUIRES LEGAL REVIEW`** / CA Tax) | Product Owner / CA | `BLOCKED` | `BLOCKER` *(Paid Billing)* | `SUBSCRIPTION_BILLING §1–4`, `GOV-001`–`008` |
| `PRC-16-02` | All-in-one enforcement (`includes_all_modules = true`), manual UTR settlement, grace transition, `EXPIRED_RESTRICTED` read/export preservation verified | Automated billing & Beat sweep tests | Passing `AC-SUB-01`–`03` + Playwright `Journey #18–19` | Backend / QA | `NOT STARTED` | `BLOCKER` | `AC-SUB-01`–`03` |

### 17. Infrastructure
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-17-01` | Select & approve India-region managed cloud/PaaS vendor, email provider (`SPF/DKIM/DMARC`), and monitoring/APM vendor | Budget, SLA, PITR & India residency evaluation | Signed Infrastructure Vendor Decision & DPAs (**Blocked by:** **`REQUIRES INFRASTRUCTURE APPROVAL`**) | Infra / Founder / PO | `BLOCKED` | `BLOCKER` | `DEPLOYMENT_ARCH §4` (`UNRESOLVED`) |
| `PRC-17-02` | Staging & Production topologies provisioned in private VPC/subnets with TLS 1.2/1.3 reverse proxy, PgBouncer, isolated Celery pools & singleton Beat | Infra audit & `/health/ready/` checks | Network topology audit + clean `health/ready` probe logs | SRE / DevOps | `NOT STARTED` | `BLOCKER` | `DEPLOYMENT_ARCH §3, §5–8` |

### 18. Environment Configuration
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-18-01` | All production secrets injected from managed secret vault (zero `.env` in Git, `labops_migrator` absent from web/worker containers, separate Redis broker `noeviction` DB) | Env var audit + CI `gitleaks` + fail-fast boot check | `backend/.env` git-ignored, CI `gitleaks` passed full 6-commit history (`0` leaks) in Run `46237235233`, `env_validation.py` guards tested; production secret vault and separate prod Redis instance pending | SRE / Security | `IN PROGRESS` | `BLOCKER` | `ENV_CONFIG §1–5` |

### 19. Backup and Disaster Recovery
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-19-01` | Approve target production RPO (`5–15m`), RTO (`2–4h`), and snapshot retention windows | Infrastructure/leadership SLA approval | Signed SRE SLA decision (**Blocked by:** **`REQUIRES INFRASTRUCTURE APPROVAL`**) | Infra Lead / PO | `BLOCKED` | `BLOCKER` | `BACKUP_DR §1` (`PROPOSED`) |
| `PRC-19-02` | Encrypted PG WAL PITR + S3 versioning + DB/S3 skew reconciliation + isolated single-tenant extraction tested via staging full restore drill | Execute DR Drills #1–4 (`BACKUP_DR §8`) in Staging | Signed DR drill report recording actual measured RTO + `labops_app` RLS check pass | SRE / DBA | `NOT STARTED` | `BLOCKER` | `BACKUP_DR §2–8`, `AC §8` |

### 20. Monitoring and Alerting
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-20-01` | Uptime monitors (`/health/live/`, `/health/ready/`), Sentry PII-scrubbed alerts, outbox `DEAD_LETTER` alerts, replication lag & `SEV-1`–`SEV-4` on-call paging verified | Synthetic error + alert fire drill in Staging | Confirmed alert delivery verifying zero leaked cookies/JWTs/emails | SRE Engineer | `NOT STARTED` | `BLOCKER` | `DEPLOYMENT_ARCH §3`, `BACKUP_DR §9` |

### 21. Support Operations
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-21-01` | Support ticket triage runbook (`support_tickets`), single-tenant recovery SOP, admin MFA reset procedure & training guides ready | Support dry-run & documentation inspection | Published SOPs & training pack | Pilot Coordinator / Support | `NOT STARTED` | `BLOCKER` | `ACCEPTANCE_CRITERIA §8`, `PILOT_ROLLOUT_PLAN` |

### 22. Pilot Readiness
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-22-01` | At least `2` committed Indian pilot institutions pass pre-launch readiness gates (`>=80%` assets dry-run clean, `>=70%` staff activated, 3-module real workflows complete) | Pilot exit criteria verification (`Master PRD §20`) | Signed `PILOT_ROLLOUT_PLAN` Go decision per pilot campus | Pilot Coordinator / PO | `NOT STARTED` | `BLOCKER` *(Commercial Launch)* | `Master PRD §20, §25`, `PILOT_ROLLOUT_PLAN` |

### 23. Production Go-Live
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-23-01` | Pre-deploy production snapshot taken, `labops_migrator` schema migration runs cleanly, containers deploy, `/health/ready/` + synthetic canary checks pass | Deployment runbook execution | Signed Prod Deploy Log & Release Tag (`v1.0.0`) | SRE / Engineering Lead | `NOT STARTED` | `BLOCKER` | `RELEASE_MANAGEMENT §2, §5` |

### 24. Post-Launch Verification
| ID | Requirement | Verification Method | Evidence Required | Responsible Role | Status | Blocking? | Source Ref |
|---|---|---|---|---|---|---|---|
| `PRC-24-01` | 72-hour post-launch stabilization review: Sentry errors, `pg_stat_statements` slow queries, outbox `DEAD_LETTER = 0`, backup schedule firing, first monthly DR drill scheduled | Production telemetry inspection | Post-Launch Health Review & monthly DR calendar confirmation | SRE / Product Owner | `NOT STARTED` | `NON-BLOCKER` *(Launch)* / `BLOCKER` *(Broad Scaling)* | `RELEASE_MANAGEMENT §2`, `BACKUP_DR §8` |

---

## Final Product Owner & Executive Production Approval Gate

Commercial production launch is **prohibited** until every `BLOCKER` row above transitions cleanly from `NOT STARTED` / `BLOCKED` to `PASSED` with attached evidence and all four authorities sign below:

| Sign-Off Authority | Scope Attested | Decision (`APPROVED` / `HOLD`) | Signature & Date |
|---|---|---|---|
| **Product Owner / Founder** | MVP scope (`P0`), commercial plans/quotas/grace, pilot validation (`Master PRD §20, §25`) | *`PENDING`* | `__________________` |
| **Engineering & Architecture Lead** | All 38 `AC-*`, `import-linter` DAG, `81`-table PG 16 migration, CI quality gates, load benchmarks | *`PENDING`* | `__________________` |
| **Security & Privacy Lead / Legal Counsel** | Real PG `FORCE RLS` suite, OWASP checks, MFA/TTL/RBAC sign-off, DPDP Privacy/Terms/DPA & CA GST review | *`PENDING`* | `__________________` |
| **Infrastructure / SRE Lead** | India cloud/email/APM provisioning, startup fail-fast guards, verified PG PITR + S3 staging DR restore drill | *`PENDING`* | `__________________` |
