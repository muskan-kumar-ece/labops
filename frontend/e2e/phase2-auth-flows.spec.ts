import { expect, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  computeTotp,
  resolveE2EAdminCredentials,
  resolveE2EOwnerCredentials,
} from "./helpers/auth";

test.describe("Phase 2 Authenticated Flows, SSR MFA Gate & Accessibility", () => {
  test("mandatory-MFA pre-enrollment blocks SSR /dashboard, completes TOTP enrollment, renders workspace, and signs out", async ({
    page,
  }, testInfo) => {
    const { email: ownerEmail, password: ownerPassword } =
      resolveE2EOwnerCredentials(testInfo);
    test.skip(
      !ownerEmail || !ownerPassword,
      "Requires CI/seeded PLAYWRIGHT_E2E_OWNER_* credentials with live PostgreSQL + Redis backend."
    );

    await page.goto("/login");
    await expect(
      page.getByRole("heading", { level: 1, name: /Sign in to LabOps/i })
    ).toBeVisible();

    await page.locator("#login-email").fill(ownerEmail!);
    await page.locator("#login-password").fill(ownerPassword!);
    await page.getByRole("button", { name: /^Sign In$/i }).click();

    await page.waitForURL(/\/mfa\?enroll=1/);
    await expect(
      page.getByRole("heading", {
        level: 1,
        name: /Enroll Authenticator App \(TOTP\)/i,
      })
    ).toBeVisible();

    // AUDIT-MED-04: Direct navigation to /dashboard before completing mandatory MFA must redirect SSR back to /mfa?enroll=1
    await page.goto("/dashboard");
    await page.waitForURL(/\/mfa\?enroll=1/);

    const secretLocator = page.locator("code").first();
    await expect(secretLocator).toBeVisible();
    const secretText = (await secretLocator.textContent())?.trim() ?? "";
    expect(secretText.length).toBeGreaterThanOrEqual(16);

    await page.locator("#mfa-code").fill(computeTotp(secretText));
    await page.getByRole("button", { name: /Activate MFA & Continue/i }).click();

    await expect(
      page.getByRole("heading", { level: 1, name: /Save Your Backup Codes/i })
    ).toBeVisible();
    await page.getByRole("button", { name: /I Have Stored My Codes Safely/i }).click();

    await page.waitForURL(/\/dashboard/);
    await expect(
      page.getByRole("heading", { level: 1, name: /E2E Institutional Workspace/i })
    ).toBeVisible();

    await assertAccessible(page);

    await page.getByRole("button", { name: "Sign Out", exact: true }).click();
    await page.waitForURL(/\/login/);

    // Verify revoked session no longer accesses SSR protected /dashboard
    await page.goto("/dashboard");
    await page.waitForURL(/\/login/);
  });

  test("enrolled admin MFA challenge blocks unverified /dashboard, completes TOTP sign-in, inspects settings, and signs out", async ({
    page,
  }, testInfo) => {
    const {
      email: adminEmail,
      password: adminPassword,
      secret: adminSecret,
    } = resolveE2EAdminCredentials("phase2", testInfo);
    test.skip(
      !adminEmail || !adminPassword || !adminSecret,
      "Requires CI/seeded PLAYWRIGHT_E2E_ADMIN_* credentials with live PostgreSQL + Redis backend."
    );

    await page.goto("/login");
    await page.locator("#login-email").fill(adminEmail!);
    await page.locator("#login-password").fill(adminPassword!);
    await page.getByRole("button", { name: /^Sign In$/i }).click();

    await page.waitForURL(/\/mfa$/);
    await expect(
      page.getByRole("heading", { level: 1, name: /Two-Factor Verification/i })
    ).toBeVisible();

    // Unverified pre-challenge session has no cookies; direct navigation to /dashboard must bounce SSR to /login
    await page.goto("/dashboard");
    await page.waitForURL(/\/login/);

    await page.locator("#login-email").fill(adminEmail!);
    await page.locator("#login-password").fill(adminPassword!);
    await page.getByRole("button", { name: /^Sign In$/i }).click();
    await page.waitForURL(/\/mfa$/);

    await page.locator("#mfa-code").fill(computeTotp(adminSecret!));
    await page.getByRole("button", { name: /Verify & Continue/i }).click();

    await page.waitForURL(/\/dashboard/);
    const schemaRes = await page.request.get("/api/v1/schema/");
    expect(schemaRes.status()).toBe(200);
    const schemaText = await schemaRes.text();
    expect(schemaText).toContain("openapi:");
    expect(schemaText).toContain("/health/live/");

    await page.goto("/settings");
    await expect(
      page.getByRole("heading", { level: 1, name: /Security & Active Sessions/i })
    ).toBeVisible();
    await expect(page.getByText(/Current/i).first()).toBeVisible();

    await assertAccessible(page);

    await page.getByRole("button", { name: "Sign Out", exact: true }).click();
    await page.waitForURL(/\/login/);
  });
});
