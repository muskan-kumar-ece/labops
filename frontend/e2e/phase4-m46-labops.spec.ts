import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  getEnrolledAdminCredentials,
  readCsrfCookie,
} from "./helpers/auth";

function futureIsoOffset(hoursFromNow: number): { iso: string; localInput: string } {
  const target = new Date(Date.now() + hoursFromNow * 60 * 60 * 1000);
  target.setSeconds(0, 0);
  const pad = (n: number) => String(n).padStart(2, "0");
  const localInput = `${target.getFullYear()}-${pad(target.getMonth() + 1)}-${pad(target.getDate())}T${pad(target.getHours())}:${pad(target.getMinutes())}`;
  return { iso: target.toISOString(), localInput };
}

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

  test("authenticated admin executes Bookings lifecycle & inspects Bulk Asset Import Wizard cleanly", async ({
    page,
  }, testInfo) => {
    const adminCreds = getEnrolledAdminCredentials(testInfo, "m46");
    test.skip(
      !adminCreds,
      "Requires CI/seeded PLAYWRIGHT_E2E_ADMIN_* credentials with live PostgreSQL + Redis backend."
    );

    const tag = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();

    await completePasswordAndMfaSignIn(page, adminCreds!, {
      startPath: "/labops/bookings",
      expectedMfaUrl: /\/mfa\?next=%2Flabops%2Fbookings/,
      expectedUrl: /\/labops\/bookings$/,
    });

    await expect(
      page.getByRole("heading", { level: 1, name: /Bookings & Reservations/i })
    ).toBeVisible();
    await page.waitForLoadState("networkidle");
    await assertAccessible(page);

    // Provision an isolated Laboratory via authenticated API so --repeat-each=3 never collides
    const csrfToken = await readCsrfCookie(page);
    const meRes = await page.request.get("/api/v1/auth/me/");
    expect(meRes.status()).toBe(200);
    const meData = (await meRes.json()) as {
      membership: { primary_campus_id: string; primary_department_id: string };
    };

    const labTypeRes = await page.request.post("/api/v1/labops/laboratory-types/", {
      headers: { "X-CSRFToken": csrfToken },
      data: { code: `BKL-${tag}`, name: `E2E Booking Type ${tag}` },
    });
    expect(labTypeRes.status()).toBe(201);
    const labTypeId = ((await labTypeRes.json()) as { id: string }).id;

    const labRes = await page.request.post("/api/v1/labops/laboratories/", {
      headers: { "X-CSRFToken": csrfToken },
      data: {
        campus_id: meData.membership.primary_campus_id,
        department_id: meData.membership.primary_department_id,
        laboratory_type_id: labTypeId,
        code: `LAB-${tag}`,
        name: `E2E Booking Bay ${tag}`,
        is_bookable: true,
        lock_contained_assets: true,
      },
    });
    expect(labRes.status()).toBe(201);
    const labId = ((await labRes.json()) as { id: string }).id;

    // 1. Open Request Booking dialog, check availability, and submit request
    await page.getByRole("button", { name: /Request Booking/i }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    await expect(dialog.locator("option", { hasText: `LAB-${tag}` })).toBeAttached();
    await dialog.getByLabel(/^Laboratory$/i).selectOption(labId);

    const startWin = futureIsoOffset(48);
    const endWin = futureIsoOffset(50);
    await dialog.getByLabel(/Start Time/i).fill(startWin.localInput);
    await dialog.getByLabel(/End Time/i).fill(endWin.localInput);
    await dialog.getByLabel(/Purpose/i).fill(`E2E Optical Bench ${tag}`);

    await dialog.getByRole("button", { name: /Check Availability/i }).click();
    await expect(dialog.getByText(/Slot available for approval/i)).toBeVisible();

    await dialog.getByRole("button", { name: /Submit Booking Request/i }).click();
    await expect(dialog).toBeHidden();

    // 2. Approve, Check In, and Complete via BookingActionDialog + verify Detail Timeline
    const bookingRow = page.locator("tr", { hasText: `E2E Optical Bench ${tag}` });
    await expect(bookingRow).toBeVisible();
    const actionDialog = page.getByRole("dialog");

    await bookingRow.getByRole("button", { name: /^Approve$/i }).click();
    await actionDialog.getByRole("button", { name: /^Confirm Approval$/i }).click();
    await expect(actionDialog).toBeHidden();

    await expect(bookingRow.getByRole("button", { name: /^Check In$/i })).toBeVisible();
    await bookingRow.getByRole("button", { name: /^Check In$/i }).click();
    await actionDialog.getByRole("button", { name: /^Check In$/i }).click();
    await expect(actionDialog).toBeHidden();

    await expect(bookingRow.getByRole("button", { name: /^Complete$/i })).toBeVisible();
    await bookingRow.getByRole("button", { name: /^Complete$/i }).click();
    await actionDialog.getByRole("button", { name: /^Mark Completed$/i }).click();
    await expect(actionDialog).toBeHidden();

    await bookingRow.getByRole("link", { name: /Details/i }).click();
    await page.waitForURL(/\/labops\/bookings\/[^/]+$/);
    await expect(
      page.getByText(`E2E Optical Bench ${tag}`, { exact: true })
    ).toBeVisible();
    await expect(page.getByText("APPROVED", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("COMPLETED", { exact: true }).first()).toBeVisible();
    await assertAccessible(page);

    // 3. Bulk Asset Import Wizard UI & live starter CSV template endpoint check
    await page.goto("/labops/assets/import");
    await expect(
      page.getByRole("heading", { level: 1, name: /Bulk Asset Import Wizard/i })
    ).toBeVisible();
    await expect(page.getByLabel("Spreadsheet File")).toBeVisible();
    const tplRes = await page.request.get(
      "/api/v1/labops/assets/imports/template/?file_format=csv"
    );
    expect(tplRes.status()).toBe(200);
    const tplText = await tplRes.text();
    expect(tplText).toContain("asset_code");
    expect(tplText).toContain("laboratory_code");
    await assertAccessible(page);
  });
});
