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

test.describe("M6.2 IndustryOps Company Portfolio E2E & Accessibility", () => {
  test("SSR gate preserves /industryops/companies deep link cleanly with zero Axe violations", async ({
    page,
  }) => {
    await page.goto("/industryops/companies");
    await page.waitForURL(/\/login\?next=%2Findustryops%2Fcompanies/);
    await expect(page.getByRole("heading", { level: 1, name: /Sign In/i })).toBeVisible();
    await assertAccessible(page);
  });

  test("officer manages partner company lifecycle, contacts (409 RESOURCE_IN_USE), create-only interactions & documents under Axe", async ({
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

    const officerCreds = provisionIsolatedUser({
      role: "industry_relations_officer",
      mfaEnrolled: true,
      prefix: `iro-m62-${projectTag}`,
    });
    const facultyCreds = provisionIsolatedUser({
      role: "faculty_member",
      mfaEnrolled: true,
      prefix: `fac-m62-${projectTag}`,
    });

    await completePasswordAndMfaSignIn(page, officerCreds, {
      startPath: "/industryops/companies",
      expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Fcompanies/,
      expectedUrl: /\/industryops\/companies$/,
    });

    await expect(
      page.getByRole("heading", { level: 1, name: /Partner Companies/i })
    ).toBeVisible();
    await expect(page.getByText(/Company Portfolio Quota/i)).toBeVisible();
    await assertAccessible(page);

    // 1. Register a PROSPECT company cleanly via modal
    const companyName = `Quantum E2E Labs ${tag}`;
    await page.getByRole("button", { name: /Register Company/i }).click();
    const createDialog = page.getByRole("dialog");
    await createDialog.locator("#comp-name").fill(companyName);
    await createDialog.locator("#comp-status").selectOption("PROSPECT");
    await createDialog.locator("#comp-sector").fill("Quantum Computing");
    await createDialog.locator("#comp-city").fill("Bengaluru");
    await createDialog.locator("#comp-website").fill("https://quantum-e2e.example.com");
    await createDialog.getByRole("button", { name: /Register Partner/i }).click();
    await expect(createDialog).toBeHidden();

    // Normalized case/whitespace collision triggers 409 DUPLICATE_RESOURCE cleanly
    await page.getByRole("button", { name: /Register Company/i }).click();
    const dupDialog = page.getByRole("dialog");
    await dupDialog.locator("#comp-name").fill(`  ${companyName.toLowerCase()}  `);
    await dupDialog.getByRole("button", { name: /Register Partner/i }).click();
    await expect(dupDialog.getByRole("alert")).toHaveCount(1);
    await dupDialog.getByRole("button", { name: /Cancel/i }).click();
    await expect(dupDialog).toBeHidden();

    // Open created company detail workspace
    await page.locator("#comp-search").fill(companyName);
    await page.getByRole("link", { name: companyName }).first().click();
    await page.waitForURL(/\/industryops\/companies\/[0-9a-f-]+$/);
    await expect(
      page.getByRole("heading", { level: 1, name: companyName })
    ).toBeVisible();
    await assertAccessible(page);

    // 2. Add Primary & Secondary B2B contacts (zero login/password fields)
    await page.getByRole("tab", { name: /Contacts/i }).click();
    await page.getByRole("button", { name: /Add Contact/i }).click();
    let drawer = page.getByRole("dialog");
    await expect(drawer.locator('input[type="password"]')).toHaveCount(0);
    await drawer.locator("#contact-full-name").fill(`Priya Contact ${tag}`);
    await drawer.locator("#contact-designation").fill("University Relations Lead");
    await drawer
      .locator("#contact-email")
      .fill(`priya.${tag.toLowerCase()}@quantum.test`);
    await drawer.locator("#contact-phone").fill("+91 9845012345");
    await drawer.locator("#contact-primary").check();
    await drawer.getByRole("button", { name: /^Add Contact$/i }).click();
    await expect(drawer).toBeHidden();
    await expect(
      page.locator("article", { hasText: `Priya Contact ${tag}` })
    ).toBeVisible();

    await page.getByRole("button", { name: /Add Contact/i }).click();
    drawer = page.getByRole("dialog");
    await drawer.locator("#contact-full-name").fill(`Vikram Second ${tag}`);
    await drawer.locator("#contact-designation").fill("HR Partner");
    await drawer.getByRole("button", { name: /^Add Contact$/i }).click();
    await expect(drawer).toBeHidden();
    await expect(
      page.locator("article", { hasText: `Vikram Second ${tag}` })
    ).toBeVisible();

    // 3. Log create-only interaction referencing Priya Contact -> blocks Priya deactivation (409)
    await page.getByRole("tab", { name: /Interactions/i }).click();
    await page.getByRole("button", { name: /Log Interaction/i }).click();
    const intDrawer = page.getByRole("dialog");
    await intDrawer.locator("#int-type").selectOption("MEETING");
    await intDrawer.locator("#int-subject").fill(`Sponsored Lab Roadmap ${tag}`);
    await intDrawer.locator("#int-notes").fill("Agreed to host winter internships.");
    const priyaOption = intDrawer
      .locator("#int-contact option")
      .filter({ hasText: `Priya Contact ${tag}` });
    await expect(priyaOption).toHaveCount(1);
    const priyaId = await priyaOption.getAttribute("value");
    await intDrawer.locator("#int-contact").selectOption(priyaId!);
    await intDrawer.getByRole("button", { name: /^Log Interaction$/i }).click();
    await expect(intDrawer).toBeHidden();
    await expect(
      page.getByRole("heading", { name: `Sponsored Lab Roadmap ${tag}` })
    ).toBeVisible();

    // Attempt deactivating Priya -> 409 RESOURCE_IN_USE; deactivate Vikram cleanly
    await page.getByRole("tab", { name: /Contacts/i }).click();
    const priyaCard = page.locator("article", { hasText: `Priya Contact ${tag}` });
    await priyaCard.getByRole("button", { name: /^Deactivate$/i }).click();
    let confirmDlg = page.getByRole("dialog");
    await confirmDlg.getByRole("button", { name: /Deactivate Contact/i }).click();
    await expect(confirmDlg.getByRole("alert")).toHaveCount(1);
    await confirmDlg.getByRole("button", { name: /Cancel/i }).click();
    await expect(confirmDlg).toBeHidden();

    const vikramCard = page.locator("article", { hasText: `Vikram Second ${tag}` });
    await vikramCard.getByRole("button", { name: /^Deactivate$/i }).click();
    confirmDlg = page.getByRole("dialog");
    await confirmDlg.getByRole("button", { name: /Deactivate Contact/i }).click();
    await expect(confirmDlg).toBeHidden();
    await expect(vikramCard.getByText(/Historical record preserved/i)).toBeVisible();

    // Check D-04 + M6-PO-10-A5 upload-url isolation directly with session cookies
    const csrf = await readCsrfCookie(page);
    const blockedSowGenericCheck = await page.request.post(
      "/api/v1/documents/upload-url/",
      {
        headers: { "X-CSRFToken": csrf },
        data: {
          module: "industryops",
          resource_type: "sponsored_project",
          original_filename: "sow.pdf",
          mime_type: "application/pdf",
          size_bytes: 512,
        },
      }
    );
    // Generic /documents/upload-url/ MUST reject SOW/sponsored_project fail-closed (400)
    expect(blockedSowGenericCheck.status()).toBe(400);

    const companyUploadCheck = await page.request.post("/api/v1/documents/upload-url/", {
      headers: { "X-CSRFToken": csrf },
      data: {
        module: "industryops",
        resource_type: "company",
        original_filename: "profile.pdf",
        mime_type: "application/pdf",
        size_bytes: 512,
      },
    });
    // Expect either 201 (when S3 configured) or clean non-403 RBAC pass if local mock S3 absent
    expect([201, 503]).toContain(companyUploadCheck.status());

    // Transition company PROSPECT -> INACTIVE
    await page
      .locator("header")
      .getByRole("button", { name: /^Deactivate$/i })
      .click();
    const statusDlg = page.getByRole("dialog");
    await statusDlg.getByRole("button", { name: /Confirm Transition/i }).click();
    await expect(statusDlg).toBeHidden();
    await expect(
      page.locator("header").getByText("Inactive", { exact: true })
    ).toBeVisible();
    await assertAccessible(page);

    await signOutAndAssertRedirect(page);

    // 4. Verify read-only faculty member sees no manage buttons
    await completePasswordAndMfaSignIn(page, facultyCreds, {
      startPath: "/industryops/companies",
      expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Fcompanies/,
      expectedUrl: /\/industryops\/companies$/,
    });
    await expect(page.getByRole("button", { name: /Register Company/i })).toHaveCount(0);
    await assertAccessible(page);
  });
});
