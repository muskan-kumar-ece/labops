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

test.describe("M4.5 Inventory Ledger & Procurement Real Workflows & Accessibility", () => {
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

  test("executes real catalog, supplier, purchase order & multi-partial receipt workflow with Axe compliance", async ({
    page,
  }, testInfo) => {
    const adminCreds = getEnrolledAdminCredentials(testInfo, "m45");
    test.skip(
      !adminCreds,
      "Requires CI/seeded PLAYWRIGHT_E2E_ADMIN_M45_* credentials with live PostgreSQL + Redis backend."
    );

    const tag = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();

    await completePasswordAndMfaSignIn(page, adminCreds!, {
      startPath: "/labops/inventory",
      expectedMfaUrl: /\/mfa\?next=%2Flabops%2Finventory/,
      expectedUrl: /\/labops\/inventory$/,
    });

    await expect(
      page.getByRole("heading", {
        level: 1,
        name: /Inventory & Atomic Stock Ledger/i,
      })
    ).toBeVisible();
    await page.waitForLoadState("networkidle");
    await assertAccessible(page);

    // Navigate all Inventory tabs to verify SSR/CSR rendering without errors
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

    // 1. Create Category via UI
    await page.getByRole("button", { name: /Add Category/i }).click();
    await page.locator("#inv-cat-code").fill(`CAT${tag}`);
    await page.locator("#inv-cat-name").fill(`E2E Reagents ${tag}`);
    await page.getByRole("button", { name: /Create Category/i }).click();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(page.getByText(`E2E Reagents ${tag}`, { exact: true })).toBeVisible();

    // 2. Create Storage Location via UI
    await page.getByRole("tab", { name: /^Storage Locations/i }).click();
    await page.waitForLoadState("networkidle");
    await page.getByRole("button", { name: /Add Location/i }).click();
    await page.locator("#inv-loc-code").fill(`LOC-${tag}`);
    await page.locator("#inv-loc-name").fill(`E2E Solvent Store ${tag}`);
    await expect(page.locator("#inv-loc-campus option").nth(1)).toBeAttached();
    const selectedCampusVal = await page.locator("#inv-loc-campus").inputValue();
    if (!selectedCampusVal) {
      await page.locator("#inv-loc-campus").selectOption({ index: 1 });
    }
    await page.getByRole("button", { name: /Create Location/i }).click();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(
      page.getByText(`E2E Solvent Store ${tag}`, { exact: true })
    ).toBeVisible();

    // 3. Create Consumable via UI
    await page.getByRole("tab", { name: /^Consumables Register/i }).click();
    await page.waitForLoadState("networkidle");
    await page.getByRole("button", { name: /Register Consumable/i }).click();
    await page.locator("#cons-sku").fill(`SKU-${tag}`);
    const catOption = page.locator(`#cons-cat option`, { hasText: `CAT${tag}` });
    await expect(catOption).toBeAttached();
    const catVal = await catOption.getAttribute("value");
    await page.locator("#cons-cat").selectOption(catVal!);
    await page.locator("#cons-name").fill(`HPLC Methanol ${tag}`);
    await page.locator("#cons-uom").fill("LITRE");
    await page.locator("#cons-threshold").fill("2.000");
    await page.getByRole("button", { name: /Create Consumable/i }).click();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(page.getByText(`SKU-${tag}`, { exact: true })).toBeVisible();

    // 4. Create Supplier & Unreceived PO on /labops/suppliers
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
    await expect(page.getByRole("status", { name: "Loading table data" })).toHaveCount(0);
    await page.waitForLoadState("networkidle");
    await assertAccessible(page);

    await page.getByRole("button", { name: /Add Supplier/i }).click();
    await page.locator("#sup-name").fill(`E2E Vendor ${tag}`);
    await page.getByRole("button", { name: /Create Supplier/i }).click();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(page.getByText(`E2E Vendor ${tag}`, { exact: true })).toBeVisible();

    // Record Consumable PO (qty=10.000, receive later)
    await page.getByRole("tab", { name: /^Purchase History/i }).click();
    await page.waitForLoadState("networkidle");
    await page.getByRole("button", { name: /Record Purchase/i }).click();
    const supOption = page.locator("#po-supplier option", {
      hasText: `E2E Vendor ${tag}`,
    });
    await expect(supOption).toBeAttached();
    await page
      .locator("#po-supplier")
      .selectOption((await supOption.getAttribute("value"))!);

    const consOption = page.locator("#po-consumable option", {
      hasText: `SKU-${tag}`,
    });
    await expect(consOption).toBeAttached();
    const consumableId = (await consOption.getAttribute("value"))!;
    await page.locator("#po-consumable").selectOption(consumableId);

    await page.locator("#po-location").selectOption("");
    await page.locator("#po-qty").fill("10.000");
    await page.locator("#po-cost").fill("2500.00");
    await page.locator("#po-ref").fill(`INV-${tag}`);
    await page.getByRole("button", { name: /Save Purchase Record/i }).click();
    await expect(page.getByRole("dialog")).toBeHidden();

    await page.getByLabel("Search purchase records").fill(`INV-${tag}`);
    const poRow = page.locator("tr", { hasText: `INV-${tag}` });
    await expect(poRow).toBeVisible();
    await expect(poRow.getByText("Receipt Pending")).toBeVisible();

    // 5. Post 1st partial receipt (4.000 / 10.000) via inline Receive Stock button
    await poRow.getByRole("button", { name: /^Receive Stock$/i }).click();
    const mvLocOpt = page.locator("#stock-mv-location option", {
      hasText: `LOC-${tag}`,
    });
    await expect(mvLocOpt).toBeAttached();
    const locationId = (await mvLocOpt.getAttribute("value"))!;
    await page.locator("#stock-mv-location").selectOption(locationId);
    await page.locator("#stock-mv-qty").fill("4.000");
    await page.getByRole("button", { name: /Commit Transaction/i }).click();
    await expect(page.getByRole("dialog")).toBeHidden();

    await expect(poRow.getByText("Partial (4.000/10.000)")).toBeVisible();
    await expect(
      poRow.getByRole("button", { name: /^Receive Remaining$/i })
    ).toBeVisible();

    // 6. Post 2nd partial receipt (auto-prefilled remaining 6.000)
    await poRow.getByRole("button", { name: /^Receive Remaining$/i }).click();
    await expect(page.locator("#stock-mv-qty")).toHaveValue("6.000");
    await page.locator("#stock-mv-location").selectOption(locationId);
    await page.getByRole("button", { name: /Commit Transaction/i }).click();
    await expect(page.getByRole("dialog")).toBeHidden();

    await expect(poRow.getByText(/Received \(2 batches\)/i)).toBeVisible();

    // 7. Verify persisted PO API contract, unsupported filter rejection (400), and missing Idempotency-Key (400)
    const poVerifyRes = await page.request.get(
      `/api/v1/labops/purchase-records/?search=INV-${tag}`
    );
    expect(poVerifyRes.status()).toBe(200);
    const poVerifyJson = (await poVerifyRes.json()) as {
      results: Array<{
        received_quantity: string;
        remaining_quantity: string;
        receipt_status: string;
        linked_receipt_count: number;
      }>;
    };
    const persistedPo = poVerifyJson.results[0];
    expect(persistedPo?.received_quantity).toBe("10.000");
    expect(persistedPo?.remaining_quantity).toBe("0.000");
    expect(persistedPo?.receipt_status).toBe("RECEIVED");
    expect(persistedPo?.linked_receipt_count).toBe(2);

    const bogusFilterRes = await page.request.get(
      "/api/v1/labops/consumables/?bogus_filter=true"
    );
    expect(bogusFilterRes.status()).toBe(400);

    const csrf = await readCsrfCookie(page);
    const missingIdemRes = await page.request.post("/api/v1/labops/stock-transactions/", {
      headers: { "X-CSRFToken": csrf },
      data: {
        consumable_id: consumableId,
        location_id: locationId,
        transaction_type: "RECEIPT",
        delta_quantity: "1.000",
      },
    });
    expect(missingIdemRes.status()).toBe(400);

    // Confirm updated 10.000 balance in UI
    await page.goto(
      `/labops/inventory?tab=balances&consumable_id=${encodeURIComponent(consumableId)}`
    );
    await page.getByLabel("Search store balances").fill(`LOC-${tag}`);
    await expect(
      page.locator("tr", { hasText: `LOC-${tag}` }).getByText("10.000")
    ).toBeVisible();

    await signOutAndAssertRedirect(page);
  });

  test("enforces mandatory dual-actor maker-checker on stock adjustments and blocks self-decision & unauthorized users", async ({
    browser,
  }, testInfo) => {
    test.skip(
      !isDynamicProvisioningAvailable(),
      "Requires live PostgreSQL + Redis backend provisioning to test distinct Maker & Checker identities."
    );

    const tag = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();
    const maker = provisionIsolatedUser({
      role: "inventory_manager",
      mfaEnrolled: true,
      prefix: `m45-maker-${testInfo.repeatEachIndex}-${testInfo.retry}`,
    });
    const checker = provisionIsolatedUser({
      role: "inventory_manager",
      mfaEnrolled: true,
      prefix: `m45-checker-${testInfo.repeatEachIndex}-${testInfo.retry}`,
    });
    const techUser = provisionIsolatedUser({
      role: "lab_technician",
      mfaEnrolled: true,
      prefix: `m45-tech-${testInfo.repeatEachIndex}-${testInfo.retry}`,
    });

    const makerCtx = await browser.newContext();
    const techCtx = await browser.newContext();
    const checkerCtx = await browser.newContext();

    try {
      const makerPage = await makerCtx.newPage();
      await completePasswordAndMfaSignIn(makerPage, maker, {
        startPath: "/labops/inventory",
        expectedUrl: /\/labops\/inventory$/,
      });

      const makerCsrf = await readCsrfCookie(makerPage);
      const authMeRes = await makerPage.request.get("/api/v1/auth/me/");
      expect(authMeRes.status()).toBe(200);
      const authMe = (await authMeRes.json()) as {
        membership: { primary_campus_id: string; primary_department_id: string | null };
      };

      // Seed isolated Category, Location, Consumable & Opening balance=10.000 via Maker authenticated session
      const catRes = await makerPage.request.post(
        "/api/v1/labops/inventory-categories/",
        {
          headers: { "X-CSRFToken": makerCsrf },
          data: { code: `MC${tag}`, name: `MakerChecker Cat ${tag}` },
        }
      );
      expect(catRes.status()).toBe(201);
      const catId = ((await catRes.json()) as { id: string }).id;

      const locRes = await makerPage.request.post("/api/v1/labops/inventory-locations/", {
        headers: { "X-CSRFToken": makerCsrf },
        data: {
          campus_id: authMe.membership.primary_campus_id,
          department_id: authMe.membership.primary_department_id,
          code: `MCLOC-${tag}`,
          name: `MakerChecker Store ${tag}`,
        },
      });
      expect(locRes.status()).toBe(201);
      const locId = ((await locRes.json()) as { id: string }).id;

      const consRes = await makerPage.request.post("/api/v1/labops/consumables/", {
        headers: { "X-CSRFToken": makerCsrf },
        data: {
          category_id: catId,
          sku: `MCSKU-${tag}`,
          name: `MakerChecker Reagent ${tag}`,
          unit_of_measure: "LITRE",
          minimum_threshold: "3.000",
        },
      });
      expect(consRes.status()).toBe(201);
      const consId = ((await consRes.json()) as { id: string }).id;

      const openRes = await makerPage.request.post("/api/v1/labops/stock-transactions/", {
        headers: {
          "X-CSRFToken": makerCsrf,
          "Idempotency-Key": `e2e-mc-open-${tag}`,
        },
        data: {
          consumable_id: consId,
          location_id: locId,
          transaction_type: "OPENING",
          delta_quantity: "10.000",
          reference_note: `Initial stock ${tag}`,
        },
      });
      expect(openRes.status()).toBe(201);

      // 1. Maker opens UI Request Adjustment modal and creates PENDING request (-3.000)
      await makerPage.goto(`/labops/inventory?tab=adjustments&consumable_id=${consId}`);
      await makerPage.getByRole("button", { name: /Request Adjustment/i }).click();
      await expect(
        makerPage.locator("#adj-consumable option", { hasText: `MCSKU-${tag}` })
      ).toBeAttached();
      await makerPage.locator("#adj-consumable").selectOption(consId);
      await expect(
        makerPage.locator("#adj-location option", { hasText: `MCLOC-${tag}` })
      ).toBeAttached();
      await makerPage.locator("#adj-location").selectOption(locId);
      await makerPage.locator("#adj-qty").fill("-3.000");
      await makerPage
        .locator("#adj-justification")
        .fill(`Physical cycle variance ${tag}`);
      await makerPage.getByRole("button", { name: /Submit Adjustment Request/i }).click();
      await expect(makerPage.getByRole("dialog")).toBeHidden();

      const makerAdjRow = makerPage.locator("tr", {
        hasText: `Physical cycle variance ${tag}`,
      });
      await expect(makerAdjRow).toBeVisible();
      await expect(makerAdjRow.getByText(/Awaiting Peer Review/i)).toBeVisible();
      await expect(
        makerAdjRow.getByRole("button", { name: /^Approve$/i })
      ).toBeDisabled();

      // Verify Maker self-decision is also strictly denied (403) at the API boundary
      const adjListRes = await makerPage.request.get(
        `/api/v1/labops/stock-adjustments/?search=${encodeURIComponent(tag)}`
      );
      expect(adjListRes.status()).toBe(200);
      const adjId = ((await adjListRes.json()) as { results: Array<{ id: string }> })
        .results[0]!.id;

      const selfApproveRes = await makerPage.request.post(
        `/api/v1/labops/stock-adjustments/${adjId}/decide/`,
        {
          headers: {
            "X-CSRFToken": makerCsrf,
            "Idempotency-Key": `e2e-self-deny-${tag}`,
          },
          data: { decision: "APPROVED", review_note: "Attempt self-approval" },
        }
      );
      expect(selfApproveRes.status()).toBe(403);

      // 2. Unauthorized user (lab_technician without labops.inventory.adjust) is blocked in UI & API
      const techPage = await techCtx.newPage();
      await completePasswordAndMfaSignIn(techPage, techUser, {
        startPath: `/labops/inventory?tab=adjustments&consumable_id=${consId}`,
        expectedUrl: /\/labops\/inventory/,
      });
      const techRow = techPage.locator("tr", {
        hasText: `Physical cycle variance ${tag}`,
      });
      await expect(techRow).toBeVisible();
      await expect(techRow.getByRole("button", { name: /^Approve$/i })).toHaveCount(0);

      const techCsrf = await readCsrfCookie(techPage);
      const unauthDecideRes = await techPage.request.post(
        `/api/v1/labops/stock-adjustments/${adjId}/decide/`,
        {
          headers: {
            "X-CSRFToken": techCsrf,
            "Idempotency-Key": `e2e-unauth-deny-${tag}`,
          },
          data: { decision: "APPROVED" },
        }
      );
      expect(unauthDecideRes.status()).toBe(403);

      // 3. Distinct Peer Checker (inventory_manager #2) approves via UI -> ledger updates balance & audit records distinct actors
      const checkerPage = await checkerCtx.newPage();
      await completePasswordAndMfaSignIn(checkerPage, checker, {
        startPath: `/labops/inventory?tab=adjustments&consumable_id=${consId}`,
        expectedUrl: /\/labops\/inventory/,
      });
      const checkerRow = checkerPage.locator("tr", {
        hasText: `Physical cycle variance ${tag}`,
      });
      await expect(checkerRow).toBeVisible();
      await checkerRow.getByRole("button", { name: /^Approve$/i }).click();
      await checkerPage.locator("#adj-decision-note").fill(`Peer verified ${tag}`);
      await checkerPage
        .getByRole("button", { name: /Confirm Approval & Post Ledger/i })
        .click();
      await expect(checkerPage.getByRole("dialog")).toBeHidden();

      await expect(checkerRow.getByText(/APPROVED/i)).toBeVisible();

      const verifiedAdjRes = await checkerPage.request.get(
        `/api/v1/labops/stock-adjustments/${adjId}/`
      );
      expect(verifiedAdjRes.status()).toBe(200);
      const verifiedAdj = (await verifiedAdjRes.json()) as {
        status: string;
        requested_by_membership_id: string;
        approved_by_membership_id: string | null;
        stock_transaction_id: string | null;
      };
      expect(verifiedAdj.status).toBe("APPROVED");
      expect(verifiedAdj.requested_by_membership_id).toBe(maker.membershipId);
      expect(verifiedAdj.approved_by_membership_id).toBe(checker.membershipId);
      expect(verifiedAdj.requested_by_membership_id).not.toBe(
        verifiedAdj.approved_by_membership_id
      );
      expect(verifiedAdj.stock_transaction_id).toBeTruthy();

      // Confirm resulting balance is 7.000
      await checkerPage.getByRole("tab", { name: /^Store Balances/i }).click();
      await checkerPage.getByLabel("Search store balances").fill(`MCLOC-${tag}`);
      await expect(
        checkerPage.locator("tr", { hasText: `MCLOC-${tag}` }).getByText("7.000")
      ).toBeVisible();
    } finally {
      await makerCtx.close();
      await techCtx.close();
      await checkerCtx.close();
    }
  });
});
