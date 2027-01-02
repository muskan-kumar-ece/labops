# LabOps — Phase 7 `GOV-024` & `P7.5` Workflow D Formal Deferral Record

**Document Status:** Active (Phase 7 Closure Remediation Governance Record)  
**Repository:** `muskan-kumar-ece/labops`  
**Baseline Commit:** `a2ff0a963cd69779eac5f24009c9fb8e9930cf2d` (`main`)  
**Authoritative Decisions:** `GOV-024` (`PENDING SPECIALIST REVIEW`), `M6-PO-08-A` (`APPROVED`, `2026-12-16`), and Phase 7 Closure Remediation Product Owner Decision #1 (`APPROVED`)  
**Related Documents:** [GOVERNANCE_DECISION_REGISTER.md](./GOVERNANCE_DECISION_REGISTER.md) | [PHASE_7_FINAL_CLOSURE_AUDIT.md](./PHASE_7_FINAL_CLOSURE_AUDIT.md) | [PHASE_7_OUTSTANDING_ISSUES.md](./PHASE_7_OUTSTANDING_ISSUES.md) | [INDUSTRYOPS_SPECIFICATION.md](../04-modules/INDUSTRYOPS_SPECIFICATION.md) | [ACCEPTANCE_CRITERIA.md](../09-quality/ACCEPTANCE_CRITERIA.md)

---

## 1. Purpose

This record formally documents the approved deferral of **Phase 7 Stage `P7.5` — Workflow D (Industry Internship + Student Placement + PPO + Outcome, `AC-XMOD-D`)** pending specialist resolution of governance blocker **`GOV-024`** (*Student Data Minimization & Minor `<18` Adult-Eligibility / Guardian-Consent Provisions*).

Under Product Owner Decision #1 (Phase 7 Closure Remediation authorization), `P7.5` Workflow D is explicitly deferred without weakening runtime safeguards, adding birth-date columns, or permitting self-attestation checkbox bypasses.

---

## 2. Governance Anchor & Legal Constraint (`GOV-024` / `M6-PO-08-A`)

- **`GOV-024` Status:** `PENDING SPECIALIST REVIEW` (*Indian Legal Counsel determination required before enabling student internship nomination or onboarding*).
- **`M6-PO-08-A` Ruling (`APPROVED`):**
  1. Do **not** collect `DOB`, age, or `is_minor` flags on `student_profiles`.
  2. Do **not** treat an institutional self-attestation checkbox as independent legal age verification.
  3. Keep student nomination (`internship_applications`) and internship onboarding (`student_internships` creation and `OFFERED -> IN_PROGRESS`) **blocked fail-closed** until a legally approved non-`DOB` adult-eligibility verification mechanism is established under `GOV-024`.
  4. Introduce **no** minor-consent workflow and make **no** claim that LabOps independently verifies student age.

---

## 3. Verified Fail-Closed Runtime Enforcement in Codebase

Inspection of `main` (`a2ff0a963cd69779eac5f24009c9fb8e9930cf2d`) confirms that `GOV-024` is actively enforced fail-closed at service, API, serializer, and integration layers:

| Layer / Operation | Location | Fail-Closed Behavior |
|---|---|---|
| Central Governance Guard | `backend/apps/industryops/services/access.py:1212-1223` (`assert_gov024_internship_onboarding_cleared`) | Unconditionally raises `GovernanceBlockerError` (HTTP `403`, error code `GOVERNANCE_POLICY_PENDING`, `details={"governance_id": "GOV-024", "decision": "M6-PO-08-A", "status": "PENDING SPECIALIST REVIEW"}`) |
| Student Nomination (`POST`) | `backend/apps/industryops/services/internships.py:695-719` (`create_internship_application`) / `POST /api/v1/industryops/internship-applications/` | Enforces `.internships.manage`, writable subscription, and non-`OWNED_ONLY`, then fails closed with `403 GOVERNANCE_POLICY_PENDING` before any row write |
| Nomination Update (`PATCH`) | `backend/apps/industryops/services/internships.py:898` (`update_internship_application`) / `PATCH /api/v1/industryops/internship-applications/{id}/` | Fails closed with `403 GOVERNANCE_POLICY_PENDING` |
| Placement Creation (`POST`) | `backend/apps/industryops/services/internships.py:1166-1201` (`create_student_internship`) / `POST /api/v1/industryops/student-internships/` | Enforces `.internships.manage`, writable subscription, non-`OWNED_ONLY`, `OFFERED` initial state, then fails closed with `403 GOVERNANCE_POLICY_PENDING` |
| Placement Activation (`PATCH`) | `backend/apps/industryops/services/internships.py:1405-1431` (`update_student_internship`) / `PATCH /api/v1/industryops/student-internships/{id}/` | Fails closed with `403 GOVERNANCE_POLICY_PENDING` whenever transitioning to `status == "IN_PROGRESS"` (`OFFERED -> IN_PROGRESS`) |
| Student PII Minimization | `backend/apps/industryops/serializers.py:584` & `backend/apps/researchops/services/profiles.py:420-430` | Rejects `email`, `phone`, `DOB`, and age/eligibility fields (`400 VALIDATION_ERROR`) across student profile and IndustryOps APIs (`PO-M57-03` / `M6-PO-06`) |
| Decoupled Outcome Metrics | `M6-PO-08-D` & `M6-PO-10-E3` | Manual/aggregate non-PII `CollaborationOutcome` (`PLACEMENT_CONVERSION`) remains strictly separate from `StudentInternship.converted_to_full_time` |

### What Remains Operational (Approved `M6.4` Non-Blocked Scope)

- Officer-managed internship openings (`GET` / `POST` / `PATCH /api/v1/industryops/internships/`)
- Narrow internal read-only student lookup (`GET /api/v1/industryops/students/`, strictly `industryops.internships.manage` + tenant/campus/dept scope + `9` non-contact fields)
- Daily Celery Beat opportunity deadline notifications (`M6-PO-02`, zero student PII)
- End-to-end E2E assertion in `frontend/e2e/phase6-m64-internships.spec.ts` and `frontend/e2e/phase7-p77-workflow-a.spec.ts` verifying that nomination/onboarding stays blocked with HTTP `403 GOVERNANCE_POLICY_PENDING`

---

## 4. Deferral Conditions & Reopening Criteria

`P7.5` (`AC-XMOD-D`: `company -> open opportunity -> student nomination -> SELECTED placement -> OFFERED -> IN_PROGRESS -> COMPLETED -> PDF certificate -> PPO converted_to_full_time`) **MUST NOT** be implemented or enabled until **all** of the following exit gates are satisfied:

1. **Specialist Legal Sign-Off (`GOV-024` / `PRC-06-03`):** Written determination by qualified Indian Legal Counsel defining compliant India DPDP adult-eligibility / verifiable guardian-consent rules and contractual B2B institutional warranties.
2. **Governance Update:** Product Owner records a formal superseding decision updating `GOV-024` status in `GOVERNANCE_DECISION_REGISTER.md` from `PENDING SPECIALIST REVIEW` to `APPROVED` with exact product/API/database requirements.
3. **Explicit Implementation Authorization:** Separate Product Owner authorization for `P7.5` implementation (updating `assert_gov024_internship_onboarding_cleared` only per approved mechanism, without introducing unauthorized `DOB` storage or unverified checkboxes).
4. **Full Stack Verification:** Passing unit, PostgreSQL 16 `FORCE RLS`, concurrency (`capacity` locking), PDF certificate security, Playwright E2E (`desktop` & `mobile`), and `@axe-core/playwright` checks on GitHub Actions CI.

---

## 5. Impact on Phase 7 Closure & Future Phase 8 Boundary

- **Phase 7 Closure Boundary:** Because `P7.5` is formally deferred by Product Owner Decision #1 rather than silently skipped, Phase 7 closes all active authorized cross-module workflows (`P7.1`, `P7.2`, `P7.3`, `P7.4`, `P7.6`, `P7.7`) while keeping `P7.5` (`AC-XMOD-D`) explicitly open as a documented governance-gated deferral.
- **Future Phase 8 Boundary (Strictly On Hold Here):** Per Product Owner Decision #5, any future authorized Phase 8 analytics implementation may expose only safe, non-PII institutional aggregates for internship opportunities/placements while `GOV-024` remains unresolved, and must never bypass the `403 GOVERNANCE_POLICY_PENDING` onboarding block or expose student-identifying personal data.
