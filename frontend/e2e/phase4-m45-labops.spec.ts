import { createHmac } from "node:crypto";
import AxeBuilder from "@axe-core/playwright";
import { expect, Page, test } from "@playwright/test";

const BASE32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

function computeTotp(secretBase32: string, forTimeMs = Date.now()): string {
  const clean = secretBase32
    .replace(/=+$/g, "")
    .toUpperCase()
    .replace(/[^A-Z2-7]/g, "");
  let bits = 0;
  let value = 0;
  const bytes: number[] = [];
  for (const ch of clean) {
    const idx = BASE32_ALPHABET.indexOf(ch);
    if (idx === -1) {
      continue;
    }
    value = (value << 5) | idx;
    bits += 5;
    if (bits >= 8) {
      bytes.push((value >>> (bits - 8)) & 0xff);
      bits -= 8;
    }
  }
  const counter = Math.floor(forTimeMs / 1000 / 30);
  const counterBuf = Buffer.alloc(8);
  counterBuf.writeBigUInt64BE(BigInt(counter));
  const hmac = createHmac("sha1", Buffer.from(bytes)).update(counterBuf).digest();
  const offset = (hmac.at(-1) ?? 0) & 0x0f;
  const binary =
    (((hmac.at(offset) ?? 0) & 0x7f) << 24) |
    (((hmac.at(offset + 1) ?? 0) & 0xff) << 16) |
    (((hmac.at(offset + 2) ?? 0) & 0xff) << 8) |
    ((hmac.at(offset + 3) ?? 0) & 0xff);
  return String(binary % 1_000_000).padStart(6, "0");
}

function getAdminCredentials(projectName: string) {
  const isMobile = projectName.includes("mobile");
  return {
    email: isMobile
      ? process.env.PLAYWRIGHT_E2E_ADMIN_MOBILE_EMAIL
      : process.env.PLAYWRIGHT_E2E_ADMIN_DESKTOP_EMAIL,
    password: process.env.PLAYWRIGHT_E2E_ADMIN_PASSWORD,
    secret: isMobile
      ? process.env.PLAYWRIGHT_E2E_ADMIN_MOBILE_SECRET
      : process.env.PLAYWRIGHT_E2E_ADMIN_DESKTOP_SECRET,
  };
}

async function assertAccessible(page: Page) {
  const axe = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag22aa"])
    .analyze();
  const blocking = axe.violations.filter(
    (v) => v.impact === "serious" || v.impact === "critical"
  );
  expect(blocking).toEqual([]);
}

test.describe("M4.5 Inventory Ledger & Procurement Routes & Accessibility", () => {
  for (const route of ["/labops/inventory", "/labops/suppliers"]) {
    test(`SSR auth gate redirects ${route} cleanly to /login with zero Axe violations`, async ({
      page,
    }) => {
      await page.goto(route);
      await page.waitForURL(/\/login\?next=/);
      expect(page.url()).toContain(`next=${encodeURIComponent(route)}`);
      await expect(
        page.getByRole("heading", { level: 1, name: /Sign In/i })
      ).toBeVisible();
      await assertAccessible(page);
    });
  }

  test("authenticated admin navigates M4.5 inventory & suppliers tabs with zero serious WCAG violations", async ({
    page,
  }, testInfo) => {
    const { email, password, secret } = getAdminCredentials(testInfo.project.name);
    test.skip(
      !email || !password || !secret,
      "Requires CI/seeded PLAYWRIGHT_E2E_ADMIN_* credentials with live PostgreSQL + Redis backend."
    );

    await page.goto("/labops/inventory");
    await page.waitForURL(/\/login\?next=%2Flabops%2Finventory/);

    await page.locator("#login-email").fill(email!);
    await page.locator("#login-password").fill(password!);
    await page.getByRole("button", { name: /^Sign In$/i }).click();

    await page.waitForURL(/\/mfa\?next=%2Flabops%2Finventory/);
    await page.locator("#mfa-code").fill(computeTotp(secret!));
    await page
      .getByRole("button", { name: /(Verify & Continue|Activate MFA & Continue)/i })
      .click();

    await page.waitForURL(/\/labops\/inventory$/);
    await expect(
      page.getByRole("heading", {
        level: 1,
        name: /Inventory & Atomic Stock Ledger/i,
      })
    ).toBeVisible();
    await page.waitForLoadState("networkidle");
    await assertAccessible(page);

    for (const tabLabel of [
      /^Store Balances/i,
      /^Stock Ledger/i,
      /^Adjustments/i,
      /^Storage Locations/i,
      /^Categories/i,
    ]) {
      await page.getByRole("tab", { name: tabLabel }).click();
      await page.waitForLoadState("networkidle");
    }

    await page.goto("/labops/suppliers");
    await expect(
      page.getByRole("heading", {
        level: 1,
        name: /Suppliers & Purchase Records/i,
      })
    ).toBeVisible();
    await page.waitForLoadState("networkidle");
    await assertAccessible(page);

    await page.getByRole("tab", { name: /^Suppliers Directory/i }).click();
    await page.waitForLoadState("networkidle");
    await assertAccessible(page);

    await page.getByRole("button", { name: "Sign Out", exact: true }).click();
    await page.waitForURL(/\/login/);
  });
});
