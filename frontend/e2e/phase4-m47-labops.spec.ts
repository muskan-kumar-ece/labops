import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  getEnrolledAdminCredentials,
  isDynamicProvisioningAvailable,
  provisionIsolatedUser,
  readCsrfCookie,
  signOutAndAssertRedirect,
} from "./helpers/auth";

test.describe("M4.7 Operational Dashboard E2E, Scope Isolation & Accessibility", () => {
  test("SSR gate preserves /labops/dashboard deep link cleanly with zero Axe violations", async ({
    page,
  }) => {
    await page.goto("/labops/dashboard");
    await page.waitForURL(/\/login\?next=%2Flabops%2Fdashboard/);
    await expect(page.getByRole("heading", { level: 1, name: /Sign In/i })).toBeVisible();
    await assertAccessible(page);
  });

  test("authenticated admin inspects all 11 KPIs, filters by isolated campus/dept, toggles include_retired & verifies Axe compliance", async ({
    page,
  }, testInfo) => {
    const adminCreds = getEnrolledAdminCredentials(testInfo, "m47");
    test.skip(
      !adminCreds,
      "Requires CI/seeded PLAYWRIGHT_E2E_ADMIN_M47_* credentials with live PostgreSQL + Redis backend."
    );

    const tag = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();

    await completePasswordAndMfaSignIn(page, adminCreds!, {
      startPath: "/labops/dashboard",
      expectedMfaUrl: /\/mfa\?next=%2Flabops%2Fdashboard/,
      expectedUrl: /\/labops\/dashboard$/,
    });

    await expect(
      page.getByRole("heading", { level: 1, name: /Operational Dashboard/i })
    ).toBeVisible();
    await page.waitForLoadState("networkidle");
    await assertAccessible(page);

    // GOV-013 & GOV-037 structural checks: all 11 §3.8 cards, central capacity banner, no chart bloat
    await expect(
      page.getByText(/Capacity policy: 8h\/day \(GOV-013 central default\)/i)
    ).toBeVisible();
    for (const label of [
      "Total Assets",
      "Active Assets",
      "Assets Under Maintenance",
      "Maintenance Requests (Open / Pending)",
      "Overdue Calibration",
      "Upcoming Calibration (Next 30 Days)",
      "Low-Stock Inventory",
      "Current / Active Bookings",
      "Pending Booking Approvals",
      "Asset Utilization (%)",
      "Maintenance Expenditure",
    ]) {
      await expect(page.getByText(label, { exact: true })).toBeVisible();
    }
    await expect(page.getByLabel(/bookable hours/i)).toHaveCount(0);
    await expect(page.locator(".recharts-wrapper")).toHaveCount(0);

    // Provision an isolated Campus + Department + Lab + Active & Decommissioned assets
    const csrfToken = await readCsrfCookie(page);

    const campusRes = await page.request.post("/api/v1/organization/campuses/", {
      headers: { "X-CSRFToken": csrfToken },
      data: { code: `C2-${tag}`, name: `E2E Dashboard Campus ${tag}` },
    });
    expect(campusRes.status()).toBe(201);
    const campusId = ((await campusRes.json()) as { id: string }).id;

    const deptRes = await page.request.post("/api/v1/organization/departments/", {
      headers: { "X-CSRFToken": csrfToken },
      data: {
        campus_id: campusId,
        code: `D2-${tag}`,
        name: `E2E Dashboard Dept ${tag}`,
      },
    });
    expect(deptRes.status()).toBe(201);
    const deptId = ((await deptRes.json()) as { id: string }).id;

    const labTypeRes = await page.request.post("/api/v1/labops/laboratory-types/", {
      headers: { "X-CSRFToken": csrfToken },
      data: { code: `DLT-${tag}`, name: `E2E Dash Lab Type ${tag}` },
    });
    expect(labTypeRes.status()).toBe(201);
    const labTypeId = ((await labTypeRes.json()) as { id: string }).id;

    const catRes = await page.request.post("/api/v1/labops/asset-categories/", {
      headers: { "X-CSRFToken": csrfToken },
      data: { code: `DCT-${tag}`, name: `E2E Dash Category ${tag}` },
    });
    expect(catRes.status()).toBe(201);
    const categoryId = ((await catRes.json()) as { id: string }).id;

    const labRes = await page.request.post("/api/v1/labops/laboratories/", {
      headers: { "X-CSRFToken": csrfToken },
      data: {
        campus_id: campusId,
        department_id: deptId,
        laboratory_type_id: labTypeId,
        code: `DLAB-${tag}`,
        name: `E2E Dash Bay ${tag}`,
        is_bookable: true,
      },
    });
    expect(labRes.status()).toBe(201);
    const labId = ((await labRes.json()) as { id: string }).id;

    const actAssetRes = await page.request.post("/api/v1/labops/assets/", {
      headers: { "X-CSRFToken": csrfToken },
      data: {
        laboratory_id: labId,
        category_id: categoryId,
        asset_code: `DACT-${tag}`,
        name: `E2E Active Laser ${tag}`,
        is_bookable: true,
      },
    });
    expect(actAssetRes.status()).toBe(201);

    const retAssetRes = await page.request.post("/api/v1/labops/assets/", {
      headers: { "X-CSRFToken": csrfToken },
      data: {
        laboratory_id: labId,
        category_id: categoryId,
        asset_code: `DRET-${tag}`,
        name: `E2E Retired Oscilloscope ${tag}`,
        is_bookable: false,
      },
    });
    expect(retAssetRes.status()).toBe(201);
    const retAsset = (await retAssetRes.json()) as { id: string; updated_at: string };

    const decomRes = await page.request.post(
      `/api/v1/labops/assets/${retAsset.id}/decommission/`,
      {
        headers: { "X-CSRFToken": csrfToken },
        data: {
          expected_updated_at: retAsset.updated_at,
          target_status: "DECOMMISSIONED",
          reason: "E2E retired toggle verification",
        },
      }
    );
    expect(decomRes.status()).toBe(200);

    // Reload dashboard so campus & department dropdowns pick up the newly created org units
    await page.reload();
    await expect(page.locator(`#dash-campus option[value="${campusId}"]`)).toBeAttached();

    const campusSelect = page.locator("#dash-campus");
    const deptSelect = page.locator("#dash-department");
    await campusSelect.selectOption(campusId);
    await expect(
      page.locator(`#dash-department option[value="${deptId}"]`)
    ).toBeAttached();
    await deptSelect.selectOption(deptId);
    await page.waitForLoadState("networkidle");

    const totalCard = page.getByTestId("kpi-card-total-assets");
    await expect(totalCard.getByText("1", { exact: true })).toBeVisible();

    // Toggle Include retired assets switch -> Total Assets rises from 1 to 2
    const switchBtn = page.getByRole("switch", { name: /Include retired assets/i });
    await switchBtn.click();
    await expect(switchBtn).toHaveAttribute("aria-checked", "true");
    await page.waitForLoadState("networkidle");
    await expect(totalCard.getByText("2", { exact: true })).toBeVisible();

    // Verify single accessible invalid-date alert, Clear dates preservation & full Reset filters
    await page.getByLabel(/From Date/i).fill("2026-12-20");
    await page.getByLabel(/To Date/i).fill("2026-12-01");
    await expect(
      page.getByText(/Start date cannot be later than end date/i)
    ).toBeVisible();
    await expect(page.locator('[role="alert"]')).toHaveCount(1);
    await expect(page.getByRole("button", { name: /^Retry$/i })).toHaveCount(0);

    await page.getByRole("button", { name: /^Clear dates$/i }).click();
    await expect(switchBtn).toHaveAttribute("aria-checked", "true");
    await expect(page.getByText(/Start date cannot be later than end date/i)).toHaveCount(
      0
    );

    await page.getByRole("button", { name: /^Reset filters$/i }).click();
    await expect(switchBtn).toHaveAttribute("aria-checked", "false");
    await expect(page.getByText(/Start date cannot be later than end date/i)).toHaveCount(
      0
    );
    await assertAccessible(page);
  });

  test("provisioned department_head & student_portal_user enforce scope containment, desktop/mobile nav and GOV-015 analytics gate", async ({
    page,
  }) => {
    test.skip(
      !isDynamicProvisioningAvailable(),
      "Dynamic provisioning requires DATABASE_HOST and DATABASE_NAME"
    );

    // 1. department_head navigates via real desktop sidebar or mobile drawer menu
    const hodCreds = provisionIsolatedUser({
      role: "department_head",
      prefix: "e2e-m47-hod",
    });

    await completePasswordAndMfaSignIn(page, hodCreds, {
      expectedUrl: /\/dashboard/,
    });
    const menuBtn = page.getByRole("button", { name: /Open navigation menu/i });
    if (await menuBtn.isVisible()) {
      await menuBtn.click();
      const drawer = page.getByRole("dialog");
      await expect(drawer).toBeVisible();
      await drawer.getByRole("link", { name: /LabOps Dashboard/i }).click();
    } else {
      await page.getByRole("link", { name: /LabOps Dashboard/i }).click();
    }
    await page.waitForURL(/\/labops\/dashboard$/);
    await expect(
      page.getByRole("heading", { level: 1, name: /Operational Dashboard/i })
    ).toBeVisible();
    await expect(page.getByText(/Scope: DEPARTMENT/i)).toBeVisible();
    // Canonical links render for department_head without enabling GOV-015 .view permissions
    await expect(page.getByRole("link", { name: "Maintenance Queue" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Review Calibrations" })).toBeVisible();
    await assertAccessible(page);

    await signOutAndAssertRedirect(page);

    // 2. student_portal_user lacks analytics.dashboard.view -> hidden in desktop/mobile nav & gated cleanly
    const portalCreds = provisionIsolatedUser({
      role: "student_portal_user",
      prefix: "e2e-m47-stu",
    });
    let dashboardApiHits = 0;
    page.on("request", (req) => {
      if (req.url().includes("/api/v1/labops/dashboard")) {
        dashboardApiHits += 1;
      }
    });

    await completePasswordAndMfaSignIn(page, portalCreds, {
      expectedUrl: /\/dashboard/,
    });
    const portalMenuBtn = page.getByRole("button", { name: /Open navigation menu/i });
    if (await portalMenuBtn.isVisible()) {
      await portalMenuBtn.click();
      const drawer = page.getByRole("dialog");
      await expect(drawer).toBeVisible();
      await expect(drawer.getByRole("link", { name: /LabOps Dashboard/i })).toHaveCount(
        0
      );
      await page.getByRole("button", { name: /Close drawer/i }).click();
    } else {
      await expect(page.getByRole("link", { name: /LabOps Dashboard/i })).toHaveCount(0);
    }

    await page.goto("/labops/dashboard");
    await expect(page.getByText(/Operational dashboard access required/i)).toBeVisible();
    expect(dashboardApiHits).toBe(0);
    await assertAccessible(page);
  });
});
