# LabOps — Design System Specification

**Document Status:** Active (Wave 5 — Frontend Design Tokens & Primitives)  
**Primary Source of Truth:** [labops-master-prd-architecture.md](../labops-master-prd-architecture.md) (`Sec 6.2`, `Sec 8.2`)  
**Companion Specs:** [UI_UX_SPECIFICATION.md](./UI_UX_SPECIFICATION.md) | [FRONTEND_ARCHITECTURE.md](./FRONTEND_ARCHITECTURE.md)

> **Provisional Brand & Token Notice (`GOV-011` / `GOV-012`):** Under `GOV-011` (`APPROVED` `2026-11-27`), the CSS variable color palette and module accent tokens below serve as the **approved MVP engineering & pilot Design System baseline** (swappable centrally via CSS variables). Commercial product branding (`LabOps` working name) and trademark/domain clearance remain **`PENDING SPECIALIST REVIEW`** under `GOV-012` ([Master PRD Sec 1](../labops-master-prd-architecture.md)).

---

## 1. Design Direction

LabOps adopts a clean, high-density, modern institutional SaaS aesthetic inspired by Linear, Vercel, and Stripe Dashboard:
- **Unified Product Identity:** One coherent design system shared across `LabOps`, `ResearchOps`, and `IndustryOps`. Modules share identical typography, layout grids, form inputs, tables, and navigation chrome.
- **Clarity Over Decoration:** Crisp `1px` neutral borders, subtle surface elevation, restrained motion, and high-legibility tabular numbers (`tabular-nums`) for budgets (`₹`), stock quantities, counts, and timestamps.

---

## 2. Design Tokens (Tailwind CSS + CSS Variables)

### 2.1 Provisional Color Palette (`PROPOSED` — Light Mode Default + Dark Mode Ready)

| Token Category | Token Name | Provisional Value (Light) | Provisional Value (Dark) | Usage |
|---|---|---|---|---|
| **Brand Primary** *(Provisional)* | `--primary` | `#1E3A8A` (Deep Institutional Indigo/Blue) | `#3B82F6` | Primary CTAs, active nav indicator, key links |
| **Brand Primary Foreground** | `--primary-foreground` | `#FFFFFF` | `#0F172A` | Text/icons on `--primary` |
| **Background / Canvas** | `--background` | `#F8FAFC` (Cool Slate 50) | `#090D16` | Page canvas |
| **Surface / Card** | `--card` | `#FFFFFF` | `#111827` | Cards, tables, drawers, modals |
| **Muted Surface** | `--muted` | `#F1F5F9` | `#1E293B` | Table headers, secondary panels, skeletons |
| **Text Primary** | `--foreground` | `#0F172A` (Slate 900) | `#F8FAFC` | Headings, primary data |
| **Text Muted** | `--muted-foreground` | `#475569` (Slate 600) | `#94A3B8` | Labels, metadata, captions |
| **Border / Divider** | `--border` | `#E2E8F0` (Slate 200) | `#1F2937` | Card outlines, table row dividers |
| **Focus Ring** | `--ring` | `#2563EB` | `#60A5FA` | Keyboard `focus-visible` outlines |
| **Semantic Success** | `--success` / `--success-subtle` | `#15803D` / `#DCFCE7` | `#4ADE80` / `#052E16` | `ACTIVE`, `APPROVED`, `PASS`, `VERIFIED`, `PAID` |
| **Semantic Warning** | `--warning` / `--warning-subtle` | `#B45309` / `#FEF3C7` | `#FBBF24` / `#451A03` | `PENDING`, `GRACE_PERIOD`, `EXPIRING_SOON`, `DUE_SOON`, Low Stock |
| **Semantic Destructive/Error** | `--destructive` / `--destructive-subtle` | `#B91C1C` / `#FEE2E2` | `#F87171` / `#450A0A` | `OVERDUE`, `EXPIRED_RESTRICTED`, `FAIL`, `CRITICAL`, `REJECTED` |
| **Semantic Info** | `--info` / `--info-subtle` | `#0369A1` / `#E0F2FE` | `#38BDF8` / `#082F49` | `IN_PROGRESS`, `PILOT`, `UNDER_REVIEW`, Informational banners |

### 2.2 Typography Scale

- **UI Sans (`--font-sans`):** `Inter` (loaded via `next/font/google`), fallback `system-ui, sans-serif`.
- **Monospace (`--font-mono`):** `JetBrains Mono` (for `asset_code`, `project_code`, `ticket_number`, `qr_identifier`, `request_id`, `invoice_number`, and tabular codes).

| Role | Size / Line Height | Weight | Tracking |
|---|---|---|---|
| **Page Title (`H1`)** | `1.5rem` (`24px`) / `2rem` | `600` (Semibold) | `-0.02em` |
| **Section Heading (`H2`)** | `1.125rem` (`18px`) / `1.5rem` | `600` | `-0.01em` |
| **Card / Drawer Title (`H3`)** | `0.9375rem` (`15px`) / `1.375rem` | `600` | `0` |
| **Body Default** | `0.875rem` (`14px`) / `1.25rem` | `400` / `500` | `0` |
| **Table Cell / Form Label** | `0.8125rem` (`13px`) / `1.125rem` | `500` (Labels) / `400` | `0` |
| **Caption / Badge / Meta** | `0.75rem` (`12px`) / `1rem` | `500` | `+0.01em` |

### 2.3 Spacing, Radius, Elevation, Borders & Breakpoints
- **Spacing Scale (`4px` base unit):** `4px` (`1`), `8px` (`2`), `12px` (`3`), `16px` (`4`), `24px` (`6`), `32px` (`8`), `48px` (`12`). Dense operational tables use `12px` cell padding (`py-2.5 px-3`); cards use `20px–24px` padding.
- **Border Radius:** `--radius-sm: 4px` (badges), `--radius-md: 6px` (inputs, buttons), `--radius-lg: 8px` (cards, tables), `--radius-xl: 12px` (modals, drawers).
- **Elevation & Borders:** Flat border-driven hierarchy (`1px solid var(--border)`) on cards/tables (`shadow-none` or `shadow-xs`); shadows reserved strictly for floating overlays (`Dropdown`, `Popover`, `Modal`, `Toast`).
- **Focus States:** `2px solid var(--ring)` with `2px` offset (`focus-visible:outline-2 focus-visible:outline-offset-2`), never `outline: none` without replacement.
- **Breakpoints:** `sm: 640px`, `md: 768px` (tablet / mobile table switch), `lg: 1024px` (desktop sidebar fixed), `xl: 1280px` (multi-column dashboards), `2xl: 1536px` (max content container `1440px`).
- **Iconography:** Single library (`lucide-react`), `16px` (`size-4`) in buttons/tables, `18px–20px` in nav/headers, `1.75px` stroke width.
- **Motion Principles:** Restrained functional transitions (`150ms–200ms ease-out` for drawers/modals/dropdowns); zero gratuitous dashboard animations; obeys `prefers-reduced-motion: reduce`.

---

## 3. Reusable Component System (`shadcn/ui` + Recharts Primitives)

All **28 documented component entries** in the catalog below build atop Radix UI / `shadcn/ui` primitives in `frontend/components/ui/` and `frontend/components/shared/` *(counting convention: `27` individual UI/layout/domain component rows plus `1` grouped **`Chart Containers`** row encapsulating `3` Recharts chart components — `barChart`, `trendLine`, and `donutSummary` — representing `30` distinct component/chart primitives total)*:

| Component | Purpose | Variants | Required States | Accessibility Requirements |
|---|---|---|---|---|
| **Button** | Primary actions & triggers | `primary`, `secondary`, `outline`, `ghost`, `destructive`, `icon` | `default`, `hover`, `active`, `focus-visible`, `disabled`, `loading` (spinner + `aria-busy`) | Native `<button>`, `aria-label` on icon-only buttons, min `36px–40px` touch target |
| **Input** | Single-line text, number, email | `default`, `withLeadingIcon`, `monospace` | `default`, `focus`, `error` (`--destructive` border), `disabled`, `readOnly` | Explicit `<label htmlFor>`, `aria-invalid`, `aria-describedby` linking error text |
| **Select** | Single-choice dropdown (categories, status) | `default`, `searchable` (Combobox) | `closed`, `open`, `disabled`, `error` | Radix keyboard arrow/escape navigation, `role="combobox"`/`listbox` |
| **Textarea** | Descriptions, fault reports, remarks | `default`, `autoResize` | `default`, `focus`, `error`, `disabled` | Associated `<label>` + character counter announced politely if capped |
| **Checkbox** | Bulk selection, boolean consents | `default` | `unchecked`, `checked`, `indeterminate`, `disabled` | Space-key toggle, `aria-checked="mixed"` when indeterminate |
| **Radio** | Mutually exclusive small option sets (`LABORATORY` vs `ASSET`) | `default`, `cardRadio` | `selected`, `unselected`, `disabled` | `<fieldset>` + `<legend>` grouping, arrow-key navigation |
| **Switch** | Immediate boolean settings (notification prefs, `is_bookable`) | `default` | `on`, `off`, `disabled`, `loading` | `role="switch"`, explicit `aria-checked` & label |
| **Date Picker** | Single dates & date-time booking ranges | `singleDate`, `dateRange`, `dateTimeSlot` | `default`, `open`, `disabled`, `error` | Keyboard calendar navigation + direct text input fallback (`YYYY-MM-DD`) |
| **Search Input** | Debounced list filtering & QR lookup | `toolbarSearch`, `globalCommand` | `empty`, `typing` (`300ms` debounce), `clearable` | `type="search"`, clear button `aria-label="Clear search"` |
| **Data Table** | Dense tabular records across all 3 modules | `standard`, `compact`, `selectable` | `loading` (skeleton rows), `populated`, `empty`, `error` | Semantic `<table>`/`<thead>`/`<th scope="col">`, `aria-sort` on sortable headers |
| **Pagination** | Server-side list navigation | `numbered`, `cursor` | `firstPage`, `middle`, `lastPage`, `disabled` | `<nav aria-label="Pagination">`, `aria-current="page"` |
| **Card** | Content & section container | `default`, `interactive`, `borderedSection` | `default`, `hover` (if clickable) | Proper heading hierarchy (`H2`/`H3`) inside card header |
| **Stat Card** | Dashboard KPI display | `default`, `alertHighlighted` | `loading` (skeleton), `populated`, `clickableLink` | Clear label + `tabular-nums` value + optional trend delta text (not color-only) |
| **Badge** | Entity status, priority, module tags | `neutral`, `success`, `warning`, `destructive`, `info`, `outline` | Static / removable filter chip | Never convey meaning by color alone—always include concise text label + optional icon |
| **Avatar** | User/faculty/company initials or photo | `sm (24px)`, `md (32px)`, `lg (48px)` | `initialsFallback` (default), `image` | Decorative `aria-hidden` when adjacent to full name; explicit `alt` otherwise |
| **Breadcrumb** | Deep entity hierarchy trail (`LabOps > Labs > IoT Lab > Oscilloscope`) | `default` | Active link + current page `aria-current="page"` | `<nav aria-label="Breadcrumb">` `<ol>` |
| **Tabs** | Workspace sub-views (`Asset Detail`, `Project Workspace`) | `underline`, `segmented` | `active`, `inactive`, `disabled`, `withCountBadge` | `role="tablist"`, `role="tab"`, `aria-selected`, arrow-key switching |
| **Dialog** | Confirmations, focused creation/approval | `sm`, `md`, `lg`, `destructiveConfirm` | `open`, `submitting`, `closed` | Focus trapped inside dialog, `Escape` closes, returns focus to trigger on close |
| **Drawer** | Contextual inspection & side forms (`Sheet`) | `right (480px–640px)` | `open`, `submitting`, `closed` | `role="dialog"`, `aria-modal="true"`, focus trap + `Escape` |
| **Dropdown** | Row action menus, workspace switcher, profile menu | `actionMenu`, `multiSelectFilter` | `open`, `closed`, `disabledItem` | Arrow-key roving focus, `aria-haspopup` |
| **Tooltip** | Short clarifications on truncated labels or icon buttons | `default` | `hover`, `focus` | Triggered on keyboard focus too; never hide essential error text solely in tooltips |
| **Toast** | Non-blocking feedback (`Asset saved`, `Booking approved`) | `success`, `info`, `warning`, `error` | Timed auto-dismiss (`4s`, errors sticky/longer) | `aria-live="polite"` (`assertive` for critical errors), dismissible via keyboard |
| **Skeleton** | Progressive loading placeholder | `textLine`, `statCard`, `tableRows` | Animated pulse (static if reduced motion) | `aria-hidden="true"` paired with `aria-busy="true"` container |
| **Empty State** | Zero-record / filtered-zero guidance | `firstTimeSetup`, `noFilterMatches`, `permissionRestricted` | Icon + heading + explanation + single primary CTA | Clear heading and actionable button |
| **Error State** | Recoverable API/network failure display | `inlineBanner`, `fullPageError`, `readOnlySubscriptionBanner` | Includes safe message + `request_id` + Retry button | `role="alert"` on urgent inline errors |
| **File Uploader** | Two-step presigned S3 upload (`PDF`, `PNG/JPG`, `CSV/XLSX`) | `dropzone`, `compactButton` | `idle`, `validating`, `uploading (%)`, `uploaded`, `error` | Keyboard-activatable file picker, explicit accepted formats & MB limit text |
| **Calendar** | Lab & Asset booking schedule view | `weekGrid`, `dayTimeline`, `monthOverview` | `available`, `pending`, `approved`, `maintenanceBlocked` | List-view toggle always available for keyboard/screen-reader parity |
| **Chart Containers** | Recharts analytics wrappers (`Bar`, `Line`, `Pie/Donut`) | `barChart`, `trendLine`, `donutSummary` | `loading`, `populated`, `emptyData` | High-contrast palette + accessible data table summary toggle / tooltip |

---

## 4. Subtle Module Visual Distinction

All three modules share identical typography, layout chrome, and component primitives. Subtle module accent strips/badges aid fast cognitive orientation without creating separate design systems *(provisional tokens)*:
- **LabOps:** Slate-Blue / Teal indicator badge (`#0F766E` / `#CCFBF1` subtle chip)
- **ResearchOps:** Deep Indigo / Violet indicator badge (`#4338CA` / `#E0E7FF` subtle chip)
- **IndustryOps:** Warm Amber / Copper indicator badge (`#B45309` / `#FEF3C7` subtle chip)

*(Modules never alter navigation structure, font families, button styles, or table layouts.)*

---

## 5. Accessibility (Target: WCAG 2.2 AA)

LabOps targets **WCAG 2.2 Level AA** practices across all engineering deliverables (without claiming external accessibility audit certification prior to formal testing):
1. **Color Contrast:** Normal text `>= 4.5:1`; large text & UI borders/icons `>= 3:1` across both light and dark tokens.
2. **Keyboard Operability:** 100% of navigation, table actions, dropdowns, tabs, modals, drawers, and booking list alternatives operable without a mouse.
3. **Semantic Landmarks & Headings:** Single `<h1>` per route, `<header>`, `<nav>`, `<main>`, `<aside>`, and descriptive `<title>` per page.
4. **Forms & Live Announcements:** Associated `<label>`, descriptive error messages via `aria-describedby`, `aria-live` announcements for async imports, filters, and toast notifications.
5. **Motion & Zoom:** Functional layout up to `200%` browser zoom without horizontal page scroll; obeys `prefers-reduced-motion`.
