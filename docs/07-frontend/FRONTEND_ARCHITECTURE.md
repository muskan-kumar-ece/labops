# LabOps — Frontend Architecture Specification

**Document Status:** Active (Wave 5 — Frontend Engineering)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 8.2`, `Sec 8.5`)  
**Companion Specs:** [UI_UX_SPECIFICATION.md](./UI_UX_SPECIFICATION.md) | [DESIGN_SYSTEM.md](./DESIGN_SYSTEM.md) | [API_SPECIFICATION.md](../05-api/API_SPECIFICATION.md)

---

## 1. Stack & Modular Monolith Alignment

- **Core Stack:** Next.js (App Router), React, TypeScript (strict mode), Tailwind CSS, `shadcn/ui`, `Recharts` (deferred to Phase 8 analytics per `GOV-037`; zero Recharts in Phase 4/5 M5.7), `lucide-react` (icons), PWA Web App Manifest + Service Worker shell.
- **No Micro-Frontends:** One unified Next.js repository/application serves the public/auth entry, Platform Control Plane, and all three integrated modules (`LabOps`, `ResearchOps`, `IndustryOps`), mirroring the Django modular monolith cleanly.

---

## 2. App Router Organization & Canonical Routes

Route segments strictly match canonical namespaces from `ADR-002`:

```text
frontend/
  app/
    (auth)/
      login/page.tsx
      mfa/page.tsx
      accept-invite/page.tsx
      forgot-password/page.tsx
      reset-password/page.tsx
    q/[qrIdentifier]/page.tsx          # Authenticated QR redirect/lookup resolver

    (platform)/                         # Authenticated Institutional Workspace Shell
      layout.tsx                        # Verifies session via SSR /api/v1/auth/me/
      dashboard/page.tsx                # Unified Cross-Module Dashboard
      notifications/page.tsx
      reports/page.tsx
      billing/page.tsx
      settings/page.tsx

      organization/
        profile/page.tsx
        campuses/page.tsx
        departments/page.tsx
        members/page.tsx
        roles/page.tsx
        audit-logs/page.tsx
        exports/page.tsx

      labops/
        dashboard/page.tsx              # LabOps Dashboard (M4.7 AC-LAB-10 / GOV-037)
        laboratories/page.tsx
        laboratories/[id]/page.tsx
        assets/page.tsx                 # UI label: "Equipment & Assets"
        assets/[id]/page.tsx
        assets/import/page.tsx          # CSV/XLSX bulk import stepper
        scan/page.tsx                   # Mobile camera QR scanner
        maintenance/page.tsx
        maintenance/[id]/page.tsx
        calibration/page.tsx
        inventory/page.tsx
        suppliers/page.tsx
        bookings/page.tsx
        bookings/[id]/page.tsx

      researchops/
        page.tsx                        # ResearchOps Dashboard (11 KPIs / 13 Cards, analytics.dashboard.view + researchops.projects.view, PO-M57-01/02)
        faculty/page.tsx
        faculty/[id]/page.tsx
        students/page.tsx
        students/[id]/page.tsx          # Scoped student detail (no contact inputs/display until GOV-024, zero DELETE, PO-M57-03/04)
        projects/page.tsx               # Filterable: All / Faculty / Student / Innovation (uses GET /researchops/members/)
        projects/[id]/page.tsx          # Workspace tabs (?tab=milestones|funding|innovation|lab..., PO-M57-05 gated reads)
        publications/page.tsx           # Scoped publications & verification queue
        patents/page.tsx                # Scoped patents & verification queue
        # Project milestones, funding ledger & innovation/prototypes compose inside projects/[id] tabs in M5.7

      industryops/
        page.tsx                        # IndustryOps Dashboard
        companies/page.tsx
        companies/[id]/page.tsx
        mous/page.tsx
        internships/page.tsx
        sponsored-projects/page.tsx     # M6.6 Stage 2C Sponsored Projects (`M6-PO-10`: `.sponsored_projects.manage` ONLY; SOW PDF & financial isolation; Merged `PR #28`)
        sponsored-projects/[id]/page.tsx # M6.6 Stage 2C Sponsored Project detail workspace & SOW manager (Merged `PR #28`)
        visits/page.tsx                 # M6.5 Faculty Industrial Visits (`M6-PO-09`; reads `.visits.manage || .companies.view`; Merged `PR #21`)
        expert-sessions/page.tsx        # M6.5 Industry Expert Sessions (`M6-PO-09`; reads `.visits.manage || .companies.manage || .companies.view`; Merged `PR #21`)
        outcomes/page.tsx               # M6.6 Stage 2C Collaboration Outcomes (`M6-PO-10`: `.outcomes.manage` writes; `A3` scoped non-fin verifier/audit reads; Merged `PR #28`)
        outcomes/[id]/page.tsx          # M6.6 Stage 2C Collaboration Outcome detail workspace (Merged `PR #28`)

    (platform-admin)/platform/          # Isolated Super Admin Control Plane
      layout.tsx                        # Verifies is_platform_admin + mfa=true
      tenants/page.tsx
      tenants/[id]/page.tsx
      plans/page.tsx
      billing/page.tsx
      support-tickets/page.tsx
      audit-logs/page.tsx

  components/
    ui/                                 # shadcn/ui primitives (atomic, reusable)
    layout/                             # AppShell, Sidebar, Topbar, WorkspaceSwitcher, Banners
    forms/                              # Zod-backed form wrappers, FileUploader, DateRangePicker
    tables/                             # DataTable, FilterToolbar, ServerPagination
    charts/                             # Recharts wrappers with loading/empty/a11y wrappers
    shared/                             # StatusBadge, ConfirmDialog, EmptyState, ErrorBoundary

  features/                             # Domain feature modules (hooks, schemas, components)
    auth/
    organization/
    billing/
    labops/
    researchops/
    industryops/
    analytics/
    notifications/
    platform-admin/

  lib/
    api/
      generated/                        # Auto-generated OpenAPI TypeScript types from drf-spectacular
      client.ts                         # Typed fetch wrapper (CSRF, retry, AbortSignal, error parsing)
      server-fetch.ts                   # SSR cookie-forwarding helper (never leaks cookies/tokens to client)
    auth/                               # Permission helpers (can(), hasScope())
    formatting/                         # INR paise -> ₹ formatter, UTC -> tenant timezone formatter
    validation/                         # Shared Zod schemas
```

---

## 3. Authentication, Tenant Context & SSR Boundaries

1. **Zero Unsafe Token Storage:** `localStorage`, `sessionStorage`, and `NEXT_PUBLIC_*` variables **never** hold JWTs or secrets. Authentication relies strictly on `HttpOnly; Secure; SameSite=Lax` cookies (`labops_access`, `labops_refresh`).
2. **Server Component Data Loading (`server-fetch.ts`):**
   - `(platform)/layout.tsx` reads incoming `cookies()` on the Next.js server and executes `GET /api/v1/auth/me/` against the Django backend over the internal/same-site API origin forwarding the `Cookie` header.
   - If `401`, Next.js server layout redirects cleanly to `/login` (or triggers safe refresh flow); if `MFA_ENROLLMENT_REQUIRED`, redirects to `/mfa`.
   - Passes strictly non-secret session metadata (`user`, `active_tenant`, `permissions`, `subscription`) into an in-memory client `AuthContext`.
3. **Tenant Switching Integrity:** When the user picks another institution in `WorkspaceSwitcher`, frontend calls `POST /api/v1/auth/switch-tenant/`, which sets fresh `HttpOnly` cookies server-side, then triggers full query cache reset (`queryClient.clear()`) and `router.refresh()` so zero stale data from Tenant A remains in memory.
4. **UI Permission Gating vs. Server Enforcement:** Helper `<PermissionGate permission="...">` and `can(permission)` / `canAll(...)` control sidebar visibility and disabled buttons for UX clarity (e.g., `/researchops` navigation requires `can("analytics.dashboard.view") && can("researchops.projects.view")` per Gate #3; Lab workspace links check caller LabOps read permissions per `PO-M57-05`; `/industryops/visits` nav/view gates on `industryops.visits.manage || industryops.companies.view` and `/industryops/expert-sessions` gates on `industryops.visits.manage || industryops.companies.manage || industryops.companies.view`, hiding create/edit/correction actions when write permissions or `GOV-005` writable subscription are absent per `M6-PO-09-A`/`H`); backend DRF permission classes + PostgreSQL RLS remain the sole security authority.

---

## 4. Data Fetching, Caching, CSRF & Error Integration

| Concern | Architectural Choice | Rules & Behavior |
|---|---|---|
| **Server State Library** | **TanStack Query (React Query)** *(`APPROVED` implementation choice per `GOV-033`, `2026-11-27`)* paired with typed `fetch` client | Dedupes concurrent component reads, handles loading/error states, supports `AbortController` cancellation on filter/route changes |
| **API Client & CSRF** | Same-origin `/api/v1/*` requests with `credentials: 'include'` | Automatically reads `csrftoken` cookie and injects `X-CSRFToken` header on all `POST`, `PUT`, `PATCH`, `DELETE` calls |
| **Silent Token Refresh** | Single-flight refresh lock in `client.ts` | On `401 TOKEN_EXPIRED`, pauses concurrent mutations, executes one `POST /api/v1/auth/refresh/`, and replays failed `GET` or safe request once; on failure, redirects to `/login` |
| **Cache Key Namespacing** | Query keys always start with `active_tenant.id`: `['t', tenantId, 'labops', 'assets', filters]` | Prevents cross-tenant UI cache flicker even before `queryClient.clear()` finishes |
| **Cache Invalidation** | Explicit invalidation per mutation (`assets` list + `labops.dashboard` + `analytics.dashboard`) | Keeps KPIs accurate after writes |
| **Optimistic Updates** | Restricted strictly to low-risk UI toggles (`notifications.markRead`, `notification_preferences`) | **Forbidden** on quota-checked creates, `bookings`, `stock_transactions`, `billing`, or status state machines—wait for server `2xx` |
| **Idempotency** | Generates UUIDv4 `Idempotency-Key` per form submit attempt for financial/stock/import/sponsorship mutations | Resets key only when form fields change or submission succeeds |
| **Error Mapping** | Parses standard `API_ERROR_HANDLING.md` envelope | Maps `field_errors` into React Hook Form (`setError`), surfaces `BOOKING_CONFLICT`/`QUOTA_EXCEEDED`/`SUBSCRIPTION_EXPIRED` banners, shows `request_id` on `500` |

---

## 5. State Management Classification

| State Type | Mechanism | Examples |
|---|---|---|
| **Server State** | TanStack Query (plus SSR initial fetch where useful) | Assets, projects, companies, bookings, dashboard KPIs, notifications |
| **Auth & Tenant Workspace State** | Server-hydrated React Context from `/api/v1/auth/me/` | `user`, `active_tenant`, `roles`, `permissions`, `subscription` status |
| **URL & Filter State** | Next.js `useSearchParams` / typed URL state | `?page=2&status=ACTIVE&department_id=...&project_type=STUDENT_PROJECT` (shareable & back-button safe) |
| **Form State** | `react-hook-form` + `zod` | Multi-field asset/project/MoU forms with dirty-state warning |
| **Ephemeral UI State** | Local component `useState` (or tiny shell context for sidebar) | Drawer open/close, active modal, selected table row checkboxes |
| **Global Client Store** | **Avoided** (no Redux/complex global store needed) | Zero duplicated server entities in client stores |

---

## 6. Performance, Code Splitting & Reliability

- **Route & Bundle Splitting:** Next.js App Router splits every route automatically; heavy modules (`Recharts`, Excel previewers, QR camera scanner `html5-qrcode`/`zxing`) load via `next/dynamic` (`ssr: false` where browser camera APIs apply) so initial shell bundle stays lean.
- **Large Tables & Virtualization:** Server-side pagination (`25`–`100` rows) keeps DOM size bounded; `DataTable` avoids rendering 1,000+ rows simultaneously.
- **Images & Media:** Next.js `<Image>` optimization for static brand assets; user-uploaded document thumbnails/previews load lazily via authenticated short-lived signed S3 URLs (never cached publicly).
- **Error Boundaries & Telemetry:** Route-level `error.tsx` and `loading.tsx` skeletons isolate failures to individual module panels; client Sentry captures unhandled runtime errors with `request_id` context and scrubbed cookies/PII.
- **PWA Strategy:** Installable manifest + static asset shell caching for fast mobile QR scanning; authenticated tenant API JSON payloads are **never** persisted in offline browser CacheStorage/IndexedDB in MVP to avoid shared-device PII leakage.
