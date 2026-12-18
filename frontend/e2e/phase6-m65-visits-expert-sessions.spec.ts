import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  isDynamicProvisioningAvailable,
  provisionIsolatedUser,
  readCsrfCookie,
  signOutAndAssertRedirect,
} from "./helpers/auth";

test.describe("M6.5 IndustryOps Visits & Expert Sessions E2E", () => {
  test("SSR gate protects /industryops/visits and /industryops/expert-sessions cleanly", async ({
    page,
  }) => {
    await page.goto("/industryops/visits");
    await page.waitForURL(/\/login\?next=%2Findustryops%2Fvisits/);
    await expect(page.getByRole("heading", { level: 1, name: /Sign In/i })).toBeVisible();
    await assertAccessible(page);

    await page.goto("/industryops/expert-sessions");
    await page.waitForURL(/\/login\?next=%2Findustryops%2Fexpert-sessions/);
    await expect(page.getByRole("heading", { level: 1, name: /Sign In/i })).toBeVisible();
    await assertAccessible(page);
  });

  test("Faculty logs COMPLETED backfill visits/sessions + audited corrections across CRM owners while read-only sees read-only", async ({
    page,
  }, testInfo) => {
    test.skip(
      !isDynamicProvisioningAvailable(),
      "Requires live PostgreSQL + Redis backend via DATABASE_HOST/DATABASE_NAME."
    );

    const tag = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();
    const projectTag = testInfo.project.name.toLowerCase().includes("mobile")
      ? "mob"
      : "desk";
    const daysAgoIso = (days: number) =>
      new Date(Date.now() - days * 86_400_000).toISOString().slice(0, 10);
    const pastVisitDate = daysAgoIso(2);
    const pastSessionLocal = `${daysAgoIso(1)}T11:30`;

    const iroCreds = provisionIsolatedUser({
      role: "industry_relations_officer",
      mfaEnrolled: true,
      prefix: `iro-m65-${projectTag}`,
    });
    const facCreds = provisionIsolatedUser({
      role: "faculty_member",
      mfaEnrolled: true,
      prefix: `fac-m65-${projectTag}`,
    });
    const readOnlyCreds = provisionIsolatedUser({
      role: "read_only_user",
      mfaEnrolled: true,
      prefix: `ro-m65-${projectTag}`,
    });

    // 1. IRO creates an ACTIVE partner company owned by IRO (CRM isolated from faculty)
    await completePasswordAndMfaSignIn(page, iroCreds, {
      startPath: "/industryops/companies",
      expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Fcompanies/,
      expectedUrl: /\/industryops\/companies$/,
    });
    const csrfIro = await readCsrfCookie(page);
    const compName = `E2E Visit Robotics ${tag}`;
    const compRes = await page.request.post("/api/v1/industryops/companies/", {
      headers: { "X-CSRFToken": csrfIro },
      data: {
        name: compName,
        status: "ACTIVE",
        industry_sector: "Robotics",
        city: "Pune",
      },
    });
    expect(compRes.status()).toBe(201);
    const compJson = await compRes.json();

    await signOutAndAssertRedirect(page);

    // 2. Faculty logs into /industryops/visits, links IRO company via /companies/options/,
    // records COMPLETED backfill (participant_count = 0), and applies audited correction.
    await completePasswordAndMfaSignIn(page, facCreds, {
      startPath: "/industryops/visits",
      expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Fvisits/,
      expectedUrl: /\/industryops\/visits$/,
    });
    await expect(
      page.getByRole("heading", { level: 1, name: /^Industry Visits$/i })
    ).toBeVisible();
    await assertAccessible(page);

    // CRM non-escalation check for faculty_member
    expect(
      (
        await page.request.post("/api/v1/industryops/companies/", {
          headers: { "X-CSRFToken": await readCsrfCookie(page) },
          data: { name: `Blocked ${tag}`, status: "PROSPECT" },
        })
      ).status()
    ).toBe(403);

    await page.getByRole("button", { name: /Log \/ Schedule Visit/i }).click();
    const visitDlg = page.getByRole("dialog");
    await visitDlg
      .getByRole("button", { name: /Record Historical Visit \(COMPLETED\)/i })
      .click();
    await visitDlg.locator("#visit-company").selectOption(compJson.id);
    await visitDlg.locator("#visit-date").fill(pastVisitDate);
    await visitDlg.locator("#visit-participant-count").fill("0");
    const visitPurpose = `E2E VLSI Facility Review ${tag}`;
    await visitDlg.locator("#visit-purpose").fill(visitPurpose);
    await visitDlg
      .locator("#visit-summary")
      .fill("Completed preliminary lab equipment walkthrough.");
    await visitDlg.getByRole("button", { name: /^Record Completed Visit$/i }).click();
    await expect(visitDlg).toBeHidden();
    await expect(
      page.getByRole("table").getByText(visitPurpose, { exact: true })
    ).toBeVisible();

    // Audited correction on COMPLETED visit
    await page
      .getByRole("row")
      .filter({ hasText: visitPurpose })
      .getByRole("button", { name: /^Correct$/i })
      .click();
    const corrDlg = page.getByRole("dialog");
    await corrDlg.locator("#visit-participant-count").fill("4");
    await corrDlg.getByRole("button", { name: /^Save Audited Correction$/i }).click();
    await expect(corrDlg).toBeHidden();

    // 3. Navigate via sidebar/link to /industryops/expert-sessions & log historical session
    await page.goto("/industryops/expert-sessions");
    await expect(
      page.getByRole("heading", { level: 1, name: /^Industry Expert Sessions$/i })
    ).toBeVisible();
    await assertAccessible(page);

    await page.getByRole("button", { name: /Log \/ Schedule Session/i }).click();
    const sessDlg = page.getByRole("dialog");
    await sessDlg
      .getByRole("button", { name: /Record Historical Session \(COMPLETED\)/i })
      .click();
    await sessDlg.locator("#session-company").selectOption(compJson.id);
    await sessDlg.locator("#session-speaker-name").fill(`Dr. Meera ${tag}`);
    await sessDlg.locator("#session-speaker-designation").fill("Chief Silicon Architect");
    const sessTopic = `E2E Chiplet Fabrics ${tag}`;
    await sessDlg.locator("#session-topic").fill(sessTopic);
    await sessDlg.locator("#session-date").fill(pastSessionLocal);
    await sessDlg.locator("#session-attendee-count").fill("0");
    await sessDlg.getByRole("button", { name: /^Record Completed Session$/i }).click();
    await expect(sessDlg).toBeHidden();
    await expect(
      page.getByRole("table").getByText(sessTopic, { exact: true })
    ).toBeVisible();

    await signOutAndAssertRedirect(page);

    // 4. Read-only user (.companies.view only) sees scoped records read-only with 0 write CTAs
    await completePasswordAndMfaSignIn(page, readOnlyCreds, {
      startPath: "/industryops/visits",
      expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Fvisits/,
      expectedUrl: /\/industryops\/visits$/,
    });
    await expect(
      page.getByRole("table").getByText(visitPurpose, { exact: true })
    ).toBeVisible();
    expect(
      await page.getByRole("button", { name: /Log \/ Schedule Visit/i }).count()
    ).toBe(0);
    expect(await page.getByRole("button", { name: /^Correct$/i }).count()).toBe(0);
    await assertAccessible(page);

    await page.goto("/industryops/expert-sessions");
    await expect(
      page.getByRole("table").getByText(sessTopic, { exact: true })
    ).toBeVisible();
    expect(
      await page.getByRole("button", { name: /Log \/ Schedule Session/i }).count()
    ).toBe(0);
    await assertAccessible(page);
  });
});
