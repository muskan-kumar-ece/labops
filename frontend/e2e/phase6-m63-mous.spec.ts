import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  isDynamicProvisioningAvailable,
  provisionIsolatedUser,
  readCsrfCookie,
  signOutAndAssertRedirect,
} from "./helpers/auth";

test.describe("M6.3 IndustryOps MoU Lifecycle & Alerts E2E & Accessibility", () => {
  test("SSR gate protects /industryops/mous deep link cleanly with zero Axe violations", async ({
    page,
  }) => {
    await page.goto("/industryops/mous");
    await page.waitForURL(/\/login\?next=%2Findustryops%2Fmous/);
    await expect(page.getByRole("heading", { level: 1, name: /Sign In/i })).toBeVisible();
    await assertAccessible(page);
  });

  test("IRO creates Draft MoU, enforces PDF-only, renews atomically, while faculty sees D-02 metadata only", async ({
    page,
  }, testInfo) => {
    test.skip(
      !isDynamicProvisioningAvailable(),
      "Requires live PostgreSQL + Redis backend via DATABASE_HOST/DATABASE_NAME."
    );

    const tag = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();
    const projectTag = testInfo.project.name.toLowerCase().includes("mobile")
      ? "mob"
      : "desk";

    const officerCreds = provisionIsolatedUser({
      role: "industry_relations_officer",
      mfaEnrolled: true,
      prefix: `iro-m63-${projectTag}`,
    });
    const facultyCreds = provisionIsolatedUser({
      role: "faculty_member",
      mfaEnrolled: true,
      prefix: `fac-m63-${projectTag}`,
    });

    await completePasswordAndMfaSignIn(page, officerCreds, {
      startPath: "/industryops/mous",
      expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Fmous/,
      expectedUrl: /\/industryops\/mous$/,
    });

    await expect(
      page.getByRole("heading", { level: 1, name: /MoU Agreements/i })
    ).toBeVisible();
    await assertAccessible(page);

    // Seed an eligible ACTIVE partner company via CSRF-protected API call
    const csrf = await readCsrfCookie(page);
    const compRes = await page.request.post("/api/v1/industryops/companies/", {
      headers: { "X-CSRFToken": csrf },
      data: {
        name: `MoU E2E Robotics ${tag}`,
        status: "ACTIVE",
        industry_sector: "Robotics",
      },
    });
    expect(compRes.status()).toBe(201);
    const compJson = await compRes.json();

    // 1. Create Draft MoU via dialog & exercise Expiring & Overdue tab
    await page.getByRole("button", { name: /Create Draft MoU/i }).click();
    const createDlg = page.getByRole("dialog");
    await createDlg.locator("#mou-create-company").selectOption(compJson.id);
    const refOne = `MOU-E2E-${tag}-1`;
    await createDlg.locator("#mou-create-ref").fill(refOne);
    await createDlg.locator("#mou-create-title").fill(`E2E Lab Collaboration ${tag}`);
    // Scope MoU to Chemistry Department so DEPARTMENT-scoped faculty read access works under D-07
    const deptOpt = createDlg
      .locator("#mou-create-department option")
      .filter({ hasText: /CHEM/i });
    await expect(deptOpt).toHaveCount(1);
    const deptVal = await deptOpt.getAttribute("value");
    await createDlg.locator("#mou-create-department").selectOption(deptVal!);
    await createDlg.locator("#mou-create-start").fill("2026-01-01");
    await createDlg.locator("#mou-create-end").fill("2026-12-31");
    await createDlg.getByRole("button", { name: /^Create Draft MoU$/i }).click();
    await expect(createDlg).toBeHidden();

    await page.getByRole("button", { name: /Expiring & Overdue/i }).click();
    await expect(page.locator("#mou-expiring-days")).toBeVisible();
    await page.getByRole("button", { name: /All Agreements/i }).click();

    // Navigate into newly created MoU workspace
    const refLink = page.getByRole("link", { name: refOne }).first();
    await expect(refLink).toBeVisible();
    await refLink.click();
    await page.waitForURL(/\/industryops\/mous\/[0-9a-f-]+$/);
    const mouUrl = page.url();
    const mouId = mouUrl.split("/").pop()!;
    await expect(
      page.getByRole("heading", { level: 1, name: `E2E Lab Collaboration ${tag}` })
    ).toBeVisible();
    await assertAccessible(page);

    // 2. Verify DRAFT -> ACTIVE without PDF fails closed in dialog
    await page.getByRole("button", { name: /Activate MoU/i }).click();
    const actDlg = page.getByRole("dialog");
    await actDlg.getByRole("button", { name: /^Activate MoU$/i }).click();
    await expect(actDlg.getByRole("alert")).toHaveCount(1);
    await actDlg.getByRole("button", { name: /Cancel/i }).click();
    await expect(actDlg).toBeHidden();

    // Verify backend signed-document upload-url rejects non-PDF cleanly (415)
    const badMimeRes = await page.request.post(
      `/api/v1/industryops/mous/${mouId}/signed-document/upload-url/`,
      {
        headers: { "X-CSRFToken": csrf },
        data: {
          original_filename: "notes.docx",
          mime_type:
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
          size_bytes: 512,
        },
      }
    );
    expect(badMimeRes.status()).toBe(415);

    // Exercise valid PDF upload -> confirm -> activate -> renew -> predecessor/successor nav when S3 is configured
    const pdfPayload = Buffer.from(
      "%PDF-1.4\n1 0 obj\n<< /Title (E2E Signed MoU) >>\nendobj\ntrailer\n<<>>\n%%EOF\n"
    );
    const presignRes = await page.request.post(
      `/api/v1/industryops/mous/${mouId}/signed-document/upload-url/`,
      {
        headers: { "X-CSRFToken": csrf },
        data: {
          original_filename: "e2e-signed-mou.pdf",
          mime_type: "application/pdf",
          size_bytes: pdfPayload.byteLength,
        },
      }
    );
    expect([201, 503]).toContain(presignRes.status());
    if (presignRes.status() === 201) {
      const presignJson = await presignRes.json();
      const s3PutRes = await page.request.put(presignJson.upload_url, {
        headers: { "Content-Type": "application/pdf" },
        data: pdfPayload,
      });
      if (s3PutRes.ok()) {
        const confirmRes = await page.request.post(
          `/api/v1/documents/${presignJson.file_record_id}/confirm/`,
          { headers: { "X-CSRFToken": csrf }, data: {} }
        );
        expect(confirmRes.status()).toBe(200);
        const attachRes = await page.request.patch(`/api/v1/industryops/mous/${mouId}/`, {
          headers: { "X-CSRFToken": csrf },
          data: { signed_document_id: presignJson.file_record_id },
        });
        expect(attachRes.status()).toBe(200);
        await page.reload();

        await page.getByRole("button", { name: /Activate MoU/i }).click();
        const activateWithPdf = page.getByRole("dialog");
        await activateWithPdf.getByRole("button", { name: /^Activate MoU$/i }).click();
        await expect(activateWithPdf).toBeHidden();
        await expect(page.getByRole("button", { name: /Renew MoU/i })).toBeVisible();

        const refTwo = `MOU-E2E-${tag}-R1`;
        await page.getByRole("button", { name: /Renew MoU/i }).click();
        const renewDlg = page.getByRole("dialog");
        await renewDlg.locator("#mou-renew-ref").fill(refTwo);
        await renewDlg.locator("#mou-renew-start").fill("2027-01-01");
        await renewDlg.locator("#mou-renew-end").fill("2027-12-31");
        await renewDlg.getByRole("button", { name: /Renew & Create Successor/i }).click();
        await page.waitForURL(new RegExp(`/industryops/mous/(?!${mouId}$)[0-9a-f-]+$`));

        // Navigate Successor -> Predecessor -> Successor cleanly
        await page.getByRole("link", { name: refOne }).click();
        await page.waitForURL(new RegExp(`/industryops/mous/${mouId}$`));
        await expect(page.getByText(/Renewed/i).first()).toBeVisible();
        await page.getByRole("link", { name: refTwo }).click();
        await page.waitForURL(new RegExp(`/industryops/mous/(?!${mouId}$)[0-9a-f-]+$`));
        await page.goto(mouUrl);
      }
    }

    await signOutAndAssertRedirect(page);

    // 3. Verify companies.view faculty user sees MoU metadata but ZERO signed-PDF download / writes
    await completePasswordAndMfaSignIn(page, facultyCreds, {
      startPath: `/industryops/mous/${mouId}`,
      expectedMfaUrl: /\/mfa\?next=/,
      expectedUrl: new RegExp(`/industryops/mous/${mouId}$`),
    });
    await expect(
      page.getByRole("heading", { level: 1, name: `E2E Lab Collaboration ${tag}` })
    ).toBeVisible();
    await expect(page.getByRole("button", { name: /Download Signed PDF/i })).toHaveCount(
      0
    );
    await expect(page.getByRole("button", { name: /Upload Signed PDF/i })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /Renew MoU/i })).toHaveCount(0);
    const dlForbidden = await page.request.get(
      `/api/v1/industryops/mous/${mouId}/signed-document/download-url/`
    );
    expect(dlForbidden.status()).toBe(403);
    await assertAccessible(page);
  });
});
