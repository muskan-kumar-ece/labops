import { test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import { computeTotp, resolveE2EAdminCredentials } from "./helpers/auth";

test.describe("Phase 3 Shared Services, Commercial Routes & Accessibility", () => {
  const protectedRoutes = [
    "/billing",
    "/notifications",
    "/organization/exports",
    "/platform/plans",
    "/platform/support-tickets",
  ];

  for (const route of protectedRoutes) {
    test(`redirects unauthenticated SSR visitor on ${route} cleanly to /login`, async ({
      page,
    }) => {
      await page.goto(route);
      await page.waitForURL(/\/login/);
      await assertAccessible(page);
    });
  }

  test("authenticated admin navigates billing, notifications & exports routes with zero serious WCAG violations", async ({
    page,
  }, testInfo) => {
    const {
      email: adminEmail,
      password: adminPassword,
      secret: adminSecret,
    } = resolveE2EAdminCredentials("phase3", testInfo);
    test.skip(
      !adminEmail || !adminPassword || !adminSecret,
      "Requires CI/seeded PLAYWRIGHT_E2E_ADMIN_* credentials with live PostgreSQL + Redis backend."
    );

    await page.goto("/login");
    await page.locator("#login-email").fill(adminEmail!);
    await page.locator("#login-password").fill(adminPassword!);
    await page.getByRole("button", { name: /^Sign In$/i }).click();

    await page.waitForURL(/\/mfa$/);
    await page.locator("#mfa-code").fill(computeTotp(adminSecret!));
    await page
      .getByRole("button", { name: /(Verify & Continue|Activate MFA & Continue)/i })
      .click();
    await page.waitForURL(/\/dashboard/);

    for (const target of ["/billing", "/notifications", "/organization/exports"]) {
      await page.goto(target);
      await page.waitForLoadState("networkidle");
      await assertAccessible(page);
    }

    await page.getByRole("button", { name: "Sign Out", exact: true }).click();
    await page.waitForURL(/\/login/);
  });
});
