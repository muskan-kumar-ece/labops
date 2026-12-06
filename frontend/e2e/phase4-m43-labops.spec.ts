import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  getEnrolledAdminCredentials,
} from "./helpers/auth";

test.describe("M4.3 LabOps Navigation, Deep-Link Preservation & Accessibility", () => {
  test("SSR auth gate preserves /labops/* deep link into /login?next=... with zero Axe violations", async ({
    page,
  }) => {
    await page.goto("/labops/assets/scan?code=QR-E2E-TEST");
    await page.waitForURL(/\/login\?next=/);
    expect(page.url()).toContain("next=%2Flabops%2Fassets%2Fscan%3Fcode%3DQR-E2E-TEST");
    await expect(page.getByRole("heading", { level: 1, name: /Sign In/i })).toBeVisible();
    await assertAccessible(page);
  });

  test("seeded admin authenticates via ?next=, navigates LabOps routes & verifies accessibility", async ({
    page,
  }, testInfo) => {
    const adminCreds = getEnrolledAdminCredentials(testInfo, "m43");
    test.skip(
      !adminCreds,
      "Requires CI/seeded PLAYWRIGHT_E2E_ADMIN_M43_* credentials with live PostgreSQL + Redis backend."
    );

    const uniqueSuffix = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();
    const runTag = `${testInfo.project.name.toUpperCase().slice(0, 3)}-${testInfo.repeatEachIndex}-${uniqueSuffix}`;

    // Deep-link redirect preservation across login -> MFA -> LabOps route
    await completePasswordAndMfaSignIn(page, adminCreds!, {
      startPath: "/labops/assets/scan",
      expectedMfaUrl: /\/mfa\?next=%2Flabops%2Fassets%2Fscan/,
      expectedUrl: /\/labops\/assets\/scan$/,
    });

    await expect(
      page.getByRole("heading", { level: 1, name: /QR Sticker Verification/i })
    ).toBeVisible();
    await assertAccessible(page);

    // Taxonomy Workbench & A11y
    await page.goto("/labops/taxonomy");
    await expect(
      page.getByRole("heading", {
        level: 1,
        name: /Laboratory Types & Equipment Categories/i,
      })
    ).toBeVisible();
    await assertAccessible(page);

    // Create a Laboratory Type & Asset Category cleanly
    await page.getByRole("button", { name: /New Laboratory Type/i }).click();
    await page.locator("#lt-code").fill(`E2EL-${uniqueSuffix}`);
    await page.locator("#lt-name").fill(`E2E Optics ${runTag}`);
    await page.getByRole("button", { name: /Save Laboratory Type/i }).click();
    await expect(page.getByText(`E2E Optics ${runTag}`)).toBeVisible();

    // Laboratories Registry & A11y
    await page.goto("/labops/laboratories");
    await expect(
      page.getByRole("heading", { level: 1, name: /Laboratories Registry/i })
    ).toBeVisible();
    await assertAccessible(page);

    // Equipment Assets Registry & A11y
    await page.goto("/labops/assets");
    await expect(
      page.getByRole("heading", { level: 1, name: /Equipment & Capital Assets/i })
    ).toBeVisible();
    await assertAccessible(page);
  });
});
