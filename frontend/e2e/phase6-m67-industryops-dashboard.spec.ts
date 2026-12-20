import { randomUUID } from "node:crypto";
import { expect, Page, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  isDynamicProvisioningAvailable,
  provisionIsolatedUser,
  readCsrfCookie,
} from "./helpers/auth";

function trackUnexpectedApiErrors(page: Page): string[] {
  const failures: string[] = [];
  page.on("pageerror", (err) => {
    failures.push(`pageerror: ${err.message}`);
  });
  page.on("response", (res) => {
    const url = res.url();
    if (
      url.includes("/api/v1/industryops/") &&
      (res.status() >= 500 || res.status() === 403)
    ) {
      failures.push(`${res.status()} ${res.request().method()} ${url}`);
    }
  });
  return failures;
}

async function openAppShellLink(page: Page, linkName: RegExp) {
  const menuBtn = page.getByRole("button", { name: /Open navigation menu/i });
  if (await menuBtn.isVisible()) {
    await menuBtn.click();
    const drawer = page.getByRole("dialog");
    await expect(drawer).toBeVisible();
    await drawer.getByRole("link", { name: linkName }).click();
  } else {
    await page.getByRole("link", { name: linkName }).first().click();
  }
}

async function assertAppShellLinkHidden(page: Page, linkName: RegExp) {
  const menuBtn = page.getByRole("button", { name: /Open navigation menu/i });
  if (await menuBtn.isVisible()) {
    await menuBtn.click();
    const drawer = page.getByRole("dialog");
    await expect(drawer).toBeVisible();
    await expect(drawer.getByRole("link", { name: linkName })).toHaveCount(0);
    await page.keyboard.press("Escape");
  } else {
    await expect(page.getByRole("link", { name: linkName })).toHaveCount(0);
  }
}

test.describe("M6.7 IndustryOps Operational Dashboard E2E & Accessibility (AC-IND-06)", () => {
  test("SSR auth gate redirects /industryops to /login?next=%2Findustryops with zero Axe violations", async ({
    page,
  }) => {
    await page.goto("/industryops");
    await page.waitForURL(/\/login\?next=%2Findustryops/);
    await expect(page.getByRole("heading", { level: 1, name: /Sign In/i })).toBeVisible();
    await assertAccessible(page);
  });

  test("enforces composite RBAC, M6-PO-10-A4 sponsorship redaction, filtering & WCAG AA across desktop/mobile", async ({
    browser,
    page,
  }, testInfo) => {
    test.setTimeout(150_000);
    test.skip(
      !isDynamicProvisioningAvailable(),
      "Requires live PostgreSQL + Redis backend via DATABASE_HOST and DATABASE_NAME."
    );

    const tag = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();
    const projectTag = testInfo.project.name.toLowerCase().includes("mobile")
      ? "mob"
      : "desk";

    const iroCreds = provisionIsolatedUser({
      role: "industry_relations_officer",
      mfaEnrolled: true,
      prefix: `iro-m67-${projectTag}`,
    });
    const placementCreds = provisionIsolatedUser({
      role: "placement_officer",
      mfaEnrolled: true,
      prefix: `plc-m67-${projectTag}`,
    });
    const labTechCreds = provisionIsolatedUser({
      role: "lab_technician",
      mfaEnrolled: true,
      prefix: `lt-m67-${projectTag}`,
    });

    // 1. Lab Technician (analytics.dashboard.view ONLY, no industryops.*): hidden nav, restricted UI, 403 API
    const ltCtx = await browser.newContext();
    try {
      const ltPage = await ltCtx.newPage();
      await completePasswordAndMfaSignIn(ltPage, labTechCreds, {
        startPath: "/dashboard",
        expectedMfaUrl: /\/mfa\?next=%2Fdashboard/,
        expectedUrl: /\/dashboard$/,
      });
      await assertAppShellLinkHidden(ltPage, /^IndustryOps Dashboard$/i);

      await ltPage.goto("/industryops");
      await expect(
        ltPage.getByText(/IndustryOps dashboard access restricted/i)
      ).toBeVisible();
      await assertAccessible(ltPage);

      const apiDenied = await ltPage.request.get("/api/v1/industryops/dashboard/");
      expect(apiDenied.status()).toBe(403);
    } finally {
      await ltCtx.close();
    }

    // 2. IRO seeds Company, Visit, Outcome & SponsoredProject then navigates via AppShell -> /industryops
    const failures = trackUnexpectedApiErrors(page);
    await completePasswordAndMfaSignIn(page, iroCreds, {
      startPath: "/dashboard",
      expectedMfaUrl: /\/mfa\?next=%2Fdashboard/,
      expectedUrl: /\/dashboard$/,
    });
    const iroCsrf = await readCsrfCookie(page);

    const deptsRes = await page.request.get("/api/v1/organization/departments/");
    expect(deptsRes.status()).toBe(200);
    const depts = await deptsRes.json();
    const firstDept = Array.isArray(depts) ? depts[0] : depts.results?.[0];
    expect(firstDept).toBeTruthy();

    const compRes = await page.request.post("/api/v1/industryops/companies/", {
      headers: { "X-CSRFToken": iroCsrf },
      data: {
        name: `M67 E2E Silicon ${tag}`,
        status: "ACTIVE",
        industry_sector: "Semiconductors",
        city: "Bengaluru",
      },
    });
    expect(compRes.status()).toBe(201);
    const compJson = await compRes.json();

    const visitRes = await page.request.post("/api/v1/industryops/visits/", {
      headers: { "X-CSRFToken": iroCsrf },
      data: {
        company_id: compJson.id,
        department_id: firstDept.id,
        lead_faculty_membership_id: iroCreds.membershipId,
        visit_date: "2026-03-10",
        purpose: `E2E M67 Audit Visit ${tag}`,
        participant_count: 14,
        summary: "Verified fab collaboration tour.",
        status: "COMPLETED",
      },
    });
    expect(visitRes.status()).toBe(201);

    const outcomeRes = await page.request.post("/api/v1/industryops/outcomes/", {
      headers: { "X-CSRFToken": iroCsrf },
      data: {
        company_id: compJson.id,
        campus_id: firstDept.campus_id,
        department_id: firstDept.id,
        outcome_type: "LAB_SETUP",
        title: `E2E Edge VLSI Bench ${tag}`,
        achieved_date: "2026-03-12",
      },
    });
    expect(outcomeRes.status()).toBe(201);

    const spRes = await page.request.post("/api/v1/industryops/sponsored-projects/", {
      headers: {
        "X-CSRFToken": iroCsrf,
        "Idempotency-Key": `e2e-m67-sp-${tag}`,
      },
      data: {
        company_id: compJson.id,
        campus_id: firstDept.campus_id,
        department_id: firstDept.id,
        title: `E2E Fab Sponsorship ${tag}`,
        sponsorship_amount_paise: 12500000,
        status: "PROPOSED",
        create_research_project: {
          department_id: firstDept.id,
          project_code: `RP-M67-${tag}`,
          title: `E2E Sponsored Innovation ${tag}`,
          project_type: "INNOVATION",
          initial_status: "DRAFT",
          innovation: {
            problem_statement: "Low-power silicon telemetry testbench.",
            trl_level: 3,
            incubation_stage: "IDEATION",
            target_sector: "Semiconductors",
          },
        },
      },
    });
    expect(spRes.status()).toBe(201);

    await openAppShellLink(page, /^IndustryOps Dashboard$/i);
    await page.waitForURL(/\/industryops$/);
    await expect(
      page.getByRole("heading", {
        level: 1,
        name: /IndustryOps Partnerships & Engagement KPIs/i,
      })
    ).toBeVisible();
    await page.waitForLoadState("networkidle");

    // All 11 presentation cards rendered; authorized IRO sees ₹1,25,000+ formatted funding total
    for (const tid of [
      "ind-kpi-total-companies",
      "ind-kpi-active-partners",
      "ind-kpi-active-mous",
      "ind-kpi-expiring-mous",
      "ind-kpi-open-opportunities",
      "ind-kpi-internship-applications",
      "ind-kpi-active-internships",
      "ind-kpi-industry-visits",
      "ind-kpi-sponsored-projects",
      "ind-kpi-expert-sessions",
      "ind-kpi-collaboration-outcomes",
    ]) {
      await expect(page.getByTestId(tid)).toBeVisible();
    }
    await expect(page.getByTestId("ind-sponsorship-amount-total")).toContainText(/₹/);
    await assertAccessible(page);

    // Zero Phase-8 Recharts / exports / PII
    await expect(page.locator(".recharts-wrapper")).toHaveCount(0);
    await expect(page.getByRole("button", { name: /Export|CSV|XLSX|PDF/i })).toHaveCount(
      0
    );

    // Test interactive filters & reset cleanly
    await page.locator("#ind-dash-sector").fill("Semiconductors");
    await expect(page.getByTestId("ind-kpi-total-companies")).toBeVisible();
    await page.getByRole("button", { name: /Reset filters/i }).click();
    await expect(page.locator("#ind-dash-sector")).toHaveValue("");
    expect(failures).toEqual([]);

    // 3. Placement Officer (lacks .sponsored_projects.manage) views dashboard with amounts withheld
    const plcCtx = await browser.newContext();
    try {
      const plcPage = await plcCtx.newPage();
      await completePasswordAndMfaSignIn(plcPage, placementCreds, {
        startPath: "/industryops",
        expectedMfaUrl: /\/mfa\?next=%2Findustryops/,
        expectedUrl: /\/industryops$/,
      });
      await expect(plcPage.getByTestId("ind-kpi-sponsored-projects")).toBeVisible();
      await expect(
        plcPage.getByTestId("ind-sponsorship-amount-restricted")
      ).toBeVisible();
      await expect(plcPage.getByTestId("ind-sponsorship-amount-total")).toHaveCount(0);
      await assertAccessible(plcPage);
    } finally {
      await plcCtx.close();
    }
  });
});
