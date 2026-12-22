import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  getEnrolledAdminCredentials,
  readCsrfCookie,
} from "./helpers/auth";

function futureIsoOffset(hoursFromNow: number): string {
  const target = new Date(Date.now() + hoursFromNow * 60 * 60 * 1000);
  target.setSeconds(0, 0);
  return target.toISOString();
}

test.describe("Phase 7 P7.3 — Workflow B (QR -> Maintenance -> Booking Impact -> Restoration)", () => {
  test("SSR gate preserves /q/[qrIdentifier] deep link on redirect to /login with zero Axe violations", async ({
    page,
  }) => {
    await page.goto("/q/LABOPS-QR-E2E-GATE");
    await page.waitForURL(/\/login\?next=%2Fq%2FLABOPS-QR-E2E-GATE/);
    await expect(page.getByRole("heading", { level: 1, name: /Sign In/i })).toBeVisible();
    await assertAccessible(page);
  });

  test("executes complete QR -> Outage -> Non-Cancellable Booking Impact -> Repair -> Safe Restoration lifecycle", async ({
    page,
  }, testInfo) => {
    test.setTimeout(90_000);
    const adminCreds = getEnrolledAdminCredentials(testInfo, "m46");
    test.skip(
      !adminCreds,
      "Requires CI/seeded PLAYWRIGHT_E2E_ADMIN_* credentials with live PostgreSQL + Redis backend."
    );

    const tag = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();

    await completePasswordAndMfaSignIn(page, adminCreds!, {
      startPath: "/labops/assets/scan",
      expectedMfaUrl: /\/mfa\?next=%2Flabops%2Fassets%2Fscan/,
      expectedUrl: /\/labops\/assets\/scan$/,
    });

    await expect(
      page.getByRole("heading", { level: 1, name: /QR Sticker Verification & Scanner/i })
    ).toBeVisible();
    await page.waitForLoadState("networkidle");
    await assertAccessible(page);

    // Provision isolated lab, category, asset, and upcoming APPROVED + PENDING bookings via API
    const csrfToken = await readCsrfCookie(page);
    const meRes = await page.request.get("/api/v1/auth/me/");
    expect(meRes.status()).toBe(200);
    const meData = (await meRes.json()) as {
      membership: { primary_campus_id: string; primary_department_id: string };
    };

    const labTypeRes = await page.request.post("/api/v1/labops/laboratory-types/", {
      headers: { "X-CSRFToken": csrfToken },
      data: { code: `WFB-${tag}`, name: `E2E Workflow B Type ${tag}` },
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
        name: `E2E Photonics Bay ${tag}`,
        is_bookable: true,
        lock_contained_assets: true,
      },
    });
    expect(labRes.status()).toBe(201);
    const labId = ((await labRes.json()) as { id: string }).id;

    const catRes = await page.request.post("/api/v1/labops/asset-categories/", {
      headers: { "X-CSRFToken": csrfToken },
      data: {
        code: `CAT-${tag}`,
        name: `Optical Spectroscopy ${tag}`,
        requires_calibration: false,
      },
    });
    expect(catRes.status()).toBe(201);
    const catId = ((await catRes.json()) as { id: string }).id;

    const assetRes = await page.request.post("/api/v1/labops/assets/", {
      headers: { "X-CSRFToken": csrfToken },
      data: {
        laboratory_id: labId,
        category_id: catId,
        asset_code: `AST-${tag}`,
        name: `E2E Confocal Microscope ${tag}`,
        booking_mode: "FOLLOW_LAB_LOCK",
      },
    });
    expect(assetRes.status()).toBe(201);
    const assetJson = (await assetRes.json()) as {
      id: string;
      qr_identifier: string;
      qr_url: string;
    };
    expect(assetJson.qr_url).toMatch(new RegExp(`/q/${assetJson.qr_identifier}$`));

    // Verify QR SVG payload contains /q/<identifier> route and resolve endpoint handles full URL
    const assetSvgRes = await page.request.get(
      `/api/v1/labops/assets/${assetJson.id}/?include_qr_svg=1`
    );
    expect(assetSvgRes.status()).toBe(200);
    const assetSvgJson = (await assetSvgRes.json()) as { qr_svg: string };
    expect(assetSvgJson.qr_svg).toContain("<svg");

    const urlLookupRes = await page.request.get(
      `/api/v1/labops/assets/resolve-qr/?code=${encodeURIComponent(assetJson.qr_url)}`
    );
    expect(urlLookupRes.status()).toBe(200);
    expect(((await urlLookupRes.json()) as { id: string }).id).toBe(assetJson.id);

    // Opaque unknown/out-of-scope QR handling (fail closed without leaking metadata)
    await page.goto(`/q/LABOPS-UNKNOWN-${tag}`);
    await expect(
      page.getByRole("heading", { level: 1, name: /Equipment QR Not Accessible/i })
    ).toBeVisible();
    await expect(page.getByRole("link", { name: /Open QR Scanner/i })).toBeVisible();
    await assertAccessible(page);

    // Create APPROVED and PENDING future ASSET bookings before outage
    const bApprovedRes = await page.request.post("/api/v1/labops/bookings/", {
      headers: {
        "X-CSRFToken": csrfToken,
        "Idempotency-Key": `wfb-approved-${tag}`,
      },
      data: {
        resource_type: "ASSET",
        asset_id: assetJson.id,
        starts_at: futureIsoOffset(48),
        ends_at: futureIsoOffset(50),
        purpose: `WFB Approved Run ${tag}`,
      },
    });
    expect(bApprovedRes.status()).toBe(201);
    const bApproved = (await bApprovedRes.json()) as {
      id: string;
      updated_at: string;
    };

    const approveB1Res = await page.request.post(
      `/api/v1/labops/bookings/${bApproved.id}/approve/`,
      {
        headers: {
          "X-CSRFToken": csrfToken,
          "Idempotency-Key": `wfb-b1-approve-${tag}`,
        },
        data: {
          expected_updated_at: bApproved.updated_at,
          remarks: "Pre-outage approval",
        },
      }
    );
    expect(approveB1Res.status()).toBe(200);

    const bPendingRes = await page.request.post("/api/v1/labops/bookings/", {
      headers: {
        "X-CSRFToken": csrfToken,
        "Idempotency-Key": `wfb-pending-${tag}`,
      },
      data: {
        resource_type: "ASSET",
        asset_id: assetJson.id,
        starts_at: futureIsoOffset(72),
        ends_at: futureIsoOffset(74),
        purpose: `WFB Pending Run ${tag}`,
      },
    });
    expect(bPendingRes.status()).toBe(201);

    // 1. Scan/visit canonical /q/<qr_identifier> workbench & report maintenance
    await page.goto(`/q/${assetJson.qr_identifier}`);
    await expect(
      page.getByRole("heading", {
        level: 1,
        name: new RegExp(`AST-${tag}.*E2E Confocal Microscope ${tag}`),
      })
    ).toBeVisible();
    await expect(page.getByText("Bookable", { exact: true })).toBeVisible();
    await assertAccessible(page);

    await page.getByRole("link", { name: /Report Maintenance \/ Fault/i }).click();
    await page.waitForURL(
      new RegExp(`/labops/maintenance\\?asset_id=${assetJson.id}&new=1`)
    );

    const createDialog = page.getByRole("dialog");
    await expect(createDialog).toBeVisible();
    await expect(
      createDialog.locator(`#mnt-create-asset option[value="${assetJson.id}"]`)
    ).toBeAttached();
    await expect(createDialog.locator("#mnt-create-asset")).toHaveValue(assetJson.id);
    await createDialog.locator("#mnt-create-title").fill(`Laser interlock fault ${tag}`);
    await createDialog.locator("#mnt-create-priority").selectOption("HIGH");
    await createDialog
      .locator("#mnt-create-description")
      .fill("Zero emission detected during warm-up inspection.");
    await createDialog
      .getByRole("button", { name: /Create Maintenance Ticket/i })
      .click();

    await page.waitForURL(/\/labops\/maintenance\/[^/]+$/);
    const ticketUrl = page.url();
    await expect(
      page.getByRole("heading", { level: 1, name: /Laser interlock fault/i })
    ).toBeVisible();

    // 2. Triage ticket -> place UNDER_MAINTENANCE -> verify impact count notice
    await page.getByRole("button", { name: /^Triage$/i }).click();
    const triageDialog = page.getByRole("dialog");
    const outageCheckbox = triageDialog.locator('input[type="checkbox"]');
    if (!(await outageCheckbox.isChecked())) {
      await outageCheckbox.check();
    }
    await triageDialog
      .locator("#mnt-triage-reason")
      .fill("Safety interlock verified offline");
    await triageDialog.getByRole("button", { name: /Confirm Triage/i }).click();
    await expect(triageDialog).toBeHidden();

    await expect(
      page.getByText(/Equipment placed UNDER_MAINTENANCE\. Flagged 2 upcoming/i)
    ).toBeVisible();

    // 3. Re-visit /q/<qr_identifier> during outage -> unavailable alert shown cleanly
    await page.goto(`/q/${assetJson.qr_identifier}`);
    await expect(
      page.getByText("Unavailable for Booking", { exact: true })
    ).toBeVisible();
    await expect(
      page.getByText("Equipment Currently Under Maintenance", { exact: true })
    ).toBeVisible();
    await assertAccessible(page);

    // 4. Verify Bookings UI shows impacted non-cancelled reservations & blocked PENDING approval
    await page.goto("/labops/bookings");
    const searchBookings = page.getByLabel("Search bookings");
    await searchBookings.fill(tag);
    await expect(
      page.getByText(/Impacted reservations remain active \(not cancelled\)/i)
    ).toBeVisible();

    const approvedRow = page.locator("tr", { hasText: `WFB Approved Run ${tag}` });
    const pendingRow = page.locator("tr", { hasText: `WFB Pending Run ${tag}` });
    await expect(approvedRow).toBeVisible();
    await expect(pendingRow).toBeVisible();
    await expect(approvedRow.getByText("Approved", { exact: true })).toBeVisible();
    await expect(approvedRow.getByText("Outage Impact", { exact: true })).toBeVisible();
    await expect(approvedRow.getByText(/Active \(not cancelled\)/i)).toBeVisible();
    await expect(pendingRow.getByText("Pending Approval", { exact: true })).toBeVisible();
    await expect(pendingRow.getByText("Outage Impact", { exact: true })).toBeVisible();

    // Attempting approval during outage must fail closed cleanly with alert
    await pendingRow.getByRole("button", { name: /^Approve$/i }).click();
    const blockedApproveDialog = page.getByRole("dialog");
    await blockedApproveDialog
      .getByRole("button", { name: /^Confirm Approval$/i })
      .click();
    await expect(blockedApproveDialog.getByRole("alert")).toBeVisible();
    await blockedApproveDialog.getByRole("button", { name: /^Close$/i }).click();
    await expect(blockedApproveDialog).toBeHidden();

    // Booking Detail shows Outage Impact callout + Inspect Maintenance link + zero Axe issues
    await approvedRow.getByRole("link", { name: /Details/i }).click();
    await page.waitForURL(new RegExp(`/labops/bookings/${bApproved.id}$`));
    await expect(
      page.getByText("Resource Outage or Status Impact Flagged", { exact: true })
    ).toBeVisible();
    await expect(
      page.getByText(/Your reservation has NOT been cancelled/i)
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: /Inspect Maintenance Status/i })
    ).toBeVisible();
    await assertAccessible(page);

    // Mobile viewport check on booking detail page
    const prevViewport = page.viewportSize();
    await page.setViewportSize({ width: 390, height: 844 });
    const detailOverflow = await page.evaluate(
      () =>
        document.documentElement.scrollWidth <= document.documentElement.clientWidth + 2
    );
    expect(detailOverflow).toBe(true);
    await assertAccessible(page);
    if (prevViewport) {
      await page.setViewportSize(prevViewport);
    }

    // 5. Assign, Start Repair, Log Work, Resolve, Verify & Close + Restore ACTIVE
    await page.goto(ticketUrl);
    await page.getByRole("button", { name: /^Assign$/i }).click();
    const assignDialog = page.getByRole("dialog");
    await expect(assignDialog.locator("#mnt-assign-tech option").nth(1)).toBeAttached();
    await assignDialog.locator("#mnt-assign-tech").selectOption({ index: 1 });
    await assignDialog.getByRole("button", { name: /Save Assignment/i }).click();
    await expect(assignDialog).toBeHidden();
    await expect(page.getByText(/Technician assigned to/i)).toBeVisible();

    await page.getByRole("button", { name: /^Start Repair$/i }).click();
    await expect(page.getByText("Repair execution marked IN_PROGRESS.")).toBeVisible();

    await page.getByRole("button", { name: /^Log Repair Work$/i }).click();
    const recordDialog = page.getByRole("dialog");
    await recordDialog
      .locator("#mnt-rec-summary")
      .fill("Replaced laser interlock relay & aligned optical beam path.");
    await recordDialog.locator("#mnt-rec-downtime").fill("45");
    await recordDialog.getByRole("button", { name: /Append Repair Record/i }).click();
    await expect(recordDialog).toBeHidden();
    await expect(page.getByText(/Repair worklog and expense recorded/i)).toBeVisible();
    await expect(
      page.getByText("Replaced laser interlock relay & aligned optical beam path.")
    ).toBeVisible();

    const markResolvedBtn = page.getByRole("button", { name: /^Mark Resolved$/i });
    await expect(markResolvedBtn).toBeEnabled();
    await markResolvedBtn.click();
    await expect(
      page.getByText("Ticket marked RESOLVED and queued for manager closure.")
    ).toBeVisible();

    await page.getByRole("button", { name: /Verify & Close/i }).click();
    const closeDialog = page.getByRole("dialog");
    const restoreCheckbox = closeDialog.locator('input[type="checkbox"]');
    await expect(restoreCheckbox).toBeChecked();
    await closeDialog.getByRole("button", { name: /Verify & Close Ticket/i }).click();
    await expect(closeDialog).toBeHidden();
    await expect(page.getByText("Maintenance ticket verified and CLOSED.")).toBeVisible();

    // 6. Verify /q/ route and bookings reflect restoration and cleared impact cleanly
    await page.goto(`/q/${assetJson.qr_identifier}`);
    await expect(page.getByText("Bookable", { exact: true })).toBeVisible();
    await expect(
      page.getByText("Equipment Currently Under Maintenance", { exact: true })
    ).toHaveCount(0);

    await page.goto("/labops/bookings");
    await page.getByLabel("Search bookings").fill(tag);
    const restoredApprovedRow = page.locator("tr", {
      hasText: `WFB Approved Run ${tag}`,
    });
    const restoredPendingRow = page.locator("tr", {
      hasText: `WFB Pending Run ${tag}`,
    });
    await expect(
      restoredApprovedRow.getByText("Restored", { exact: true })
    ).toBeVisible();
    await expect(
      restoredApprovedRow.getByText(/Outage cleared after restoration/i)
    ).toBeVisible();

    // Pending booking now approves cleanly after asset restoration!
    await restoredPendingRow.getByRole("button", { name: /^Approve$/i }).click();
    const finalApproveDialog = page.getByRole("dialog");
    await finalApproveDialog.getByRole("button", { name: /^Confirm Approval$/i }).click();
    await expect(finalApproveDialog).toBeHidden();
    await expect(restoredPendingRow.getByText("Approved", { exact: true })).toBeVisible();

    await restoredApprovedRow.getByRole("link", { name: /Details/i }).click();
    await page.waitForURL(new RegExp(`/labops/bookings/${bApproved.id}$`));
    await expect(
      page.getByText(/Equipment Restored — Outage Impact Cleared/i)
    ).toBeVisible();
    await assertAccessible(page);
  });
});
