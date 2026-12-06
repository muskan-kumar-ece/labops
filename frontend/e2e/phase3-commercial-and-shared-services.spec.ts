import { test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  getEnrolledAdminCredentials,
  signOutAndAssertRedirect,
} from "./helpers/auth";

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
    const adminCreds = getEnrolledAdminCredentials(testInfo, "phase3");
    test.skip(
      !adminCreds,
      "Requires CI/seeded PLAYWRIGHT_E2E_ADMIN_PHASE3_* credentials with live PostgreSQL + Redis backend."
    );

    await completePasswordAndMfaSignIn(page, adminCreds!);

    for (const target of ["/billing", "/notifications", "/organization/exports"]) {
      await page.goto(target);
      await page.waitForLoadState("networkidle");
      await assertAccessible(page);
    }

    await signOutAndAssertRedirect(page);
  });
});
