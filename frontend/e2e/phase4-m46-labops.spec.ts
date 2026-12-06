import { expect, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  computeTotp,
  resolveE2EAdminCredentials,
  waitForStableTotpWindow,
} from "./helpers/auth";

test.describe("M4.6 Bookings & Bulk Asset Imports E2E & Accessibility", () => {
  test("SSR gate preserves /labops/bookings & /labops/assets/import deep links with zero Axe violations", async ({
    page,
  }) => {
    await page.goto("/labops/bookings");
    await page.waitForURL(/\/login\?next=%2Flabops%2Fbookings/);
    await assertAccessible(page);

    await page.goto("/labops/assets/import");
    await page.waitForURL(/\/login\?next=%2Flabops%2Fassets%2Fimport/);
    await assertAccessible(page);
  });

  test("authenticated admin checks Bookings & Bulk Asset Import UI without Axe violations", async ({
    page,
  }, testInfo) => {
    const { email, password, secret } = resolveE2EAdminCredentials("m46", testInfo);
    test.skip(
      !email || !password || !secret,
      "Requires CI/seeded PLAYWRIGHT_E2E_ADMIN_* credentials with live PostgreSQL + Redis backend."
    );

    await page.goto("/labops/bookings");
    await page.waitForURL(/\/login\?next=%2Flabops%2Fbookings/);

    await page.locator("#login-email").fill(email!);
    await page.locator("#login-password").fill(password!);
    await page.getByRole("button", { name: /^Sign In$/i }).click();

    await page.waitForURL(/\/mfa\?next=%2Flabops%2Fbookings/);
    await waitForStableTotpWindow();
    await page.locator("#mfa-code").fill(computeTotp(secret!));
    await page.getByRole("button", { name: /Verify & Continue/i }).click();

    await page.waitForURL(/\/labops\/bookings$/);
    await expect(
      page.getByRole("heading", { level: 1, name: /Bookings & Reservations/i })
    ).toBeVisible();
    await assertAccessible(page);

    await page.goto("/labops/assets/import");
    await expect(
      page.getByRole("heading", { level: 1, name: /Bulk Asset Import Wizard/i })
    ).toBeVisible();
    await assertAccessible(page);
  });
});
