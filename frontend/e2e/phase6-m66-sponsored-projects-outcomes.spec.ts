import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  isDynamicProvisioningAvailable,
  provisionIsolatedUser,
  readCsrfCookie,
} from "./helpers/auth";

test.describe("M6.6 IndustryOps Sponsored Projects & Collaboration Outcomes E2E (Journey #16)", () => {
  test("SSR gate protects /industryops/sponsored-projects and /industryops/outcomes cleanly", async ({
    page,
  }) => {
    await page.goto("/industryops/sponsored-projects");
    await page.waitForURL(/\/login\?next=%2Findustryops%2Fsponsored-projects/);
    await expect(page.getByRole("heading", { level: 1, name: /Sign In/i })).toBeVisible();
    await assertAccessible(page);

    await page.goto("/industryops/outcomes");
    await page.waitForURL(/\/login\?next=%2Findustryops%2Foutcomes/);
    await expect(page.getByRole("heading", { level: 1, name: /Sign In/i })).toBeVisible();
    await assertAccessible(page);
  });

  test("Journey #16: IRO inline Sponsorship + ACTIVE amendment + isolated SOW PDF + Outcomes + non-financial Research Director/Placement RBAC", async ({
    browser,
    page,
  }, testInfo) => {
    test.setTimeout(150_000);
    test.skip(
      !isDynamicProvisioningAvailable(),
      "Requires live PostgreSQL + Redis backend via DATABASE_HOST/DATABASE_NAME."
    );

    const tag = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();
    const projectTag = testInfo.project.name.toLowerCase().includes("mobile")
      ? "mob"
      : "desk";

    const iroCreds = provisionIsolatedUser({
      role: "industry_relations_officer",
      mfaEnrolled: true,
      prefix: `iro-m66-${projectTag}`,
    });
    const coordCreds = provisionIsolatedUser({
      role: "research_coordinator",
      mfaEnrolled: true,
      prefix: `crd-m66-${projectTag}`,
    });
    const directorCreds = provisionIsolatedUser({
      role: "research_director",
      mfaEnrolled: true,
      prefix: `dir-m66-${projectTag}`,
    });
    const placementCreds = provisionIsolatedUser({
      role: "placement_officer",
      mfaEnrolled: true,
      prefix: `plc-m66-${projectTag}`,
    });
    const readOnlyCreds = provisionIsolatedUser({
      role: "read_only_user",
      mfaEnrolled: true,
      prefix: `ro-m66-${projectTag}`,
    });
    const auditorCreds = provisionIsolatedUser({
      role: "auditor",
      mfaEnrolled: true,
      prefix: `aud-m66-${projectTag}`,
    });

    let firstDept: { id: string; campus_id: string };
    let pubJson: { id: string };

    // 1a. Research Coordinator submits a department publication (author = coordinator)
    const coordCtx = await browser.newContext();
    try {
      const coordPage = await coordCtx.newPage();
      await completePasswordAndMfaSignIn(coordPage, coordCreds, {
        startPath: "/researchops/publications",
        expectedMfaUrl: /\/mfa\?next=%2Fresearchops%2Fpublications/,
        expectedUrl: /\/researchops\/publications$/,
      });
      const coordCsrf = await readCsrfCookie(coordPage);

      const deptsRes = await coordPage.request.get("/api/v1/organization/departments/");
      expect(deptsRes.status()).toBe(200);
      const depts = await deptsRes.json();
      firstDept = Array.isArray(depts) ? depts[0] : depts.results?.[0];
      expect(firstDept).toBeTruthy();

      const pubRes = await coordPage.request.post("/api/v1/researchops/publications/", {
        headers: { "X-CSRFToken": coordCsrf },
        data: {
          campus_id: firstDept.campus_id,
          department_id: firstDept.id,
          title: `E2E Verified Sensor Paper ${tag}`,
          publication_type: "JOURNAL",
          venue_name: "IEEE Sensors Journal",
          indexing: "SCOPUS",
          doi: `10.5555/e2e-m66-${tag.toLowerCase()}`,
          publication_year: 2026,
          authors: [
            {
              membership_id: coordCreds.membershipId,
              external_author_name: "",
              author_order: 1,
              is_corresponding: true,
            },
          ],
        },
      });
      expect(pubRes.status()).toBe(201);
      pubJson = await pubRes.json();
    } finally {
      await coordCtx.close();
    }

    // 1b. Independent Research Director creates FacultyProfile (for PI selector) & verifies Publication
    const outcomeTitle = `E2E Joint Sensor Publication Outcome ${tag}`;
    const spTitle = `E2E Cryo Sensor Sponsorship ${tag}`;
    let spId = "";

    // Keep dirCtx open (1 login per user -> zero same-window TOTP replay) and reuse in step 5
    const dirCtx = await browser.newContext();
    const dirPage = await dirCtx.newPage();
    try {
      await completePasswordAndMfaSignIn(dirPage, directorCreds, {
        startPath: "/industryops/outcomes",
        expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Foutcomes/,
        expectedUrl: /\/industryops\/outcomes$/,
      });
      const directorCsrf = await readCsrfCookie(dirPage);
      await expect(
        dirPage.getByRole("heading", { level: 1, name: /^Collaboration Outcomes$/i })
      ).toBeVisible();
      await assertAccessible(dirPage);

      const facRes = await dirPage.request.post("/api/v1/researchops/faculty-profiles/", {
        headers: { "X-CSRFToken": directorCsrf },
        data: {
          membership_id: directorCreds.membershipId,
          campus_id: firstDept.campus_id,
          department_id: firstDept.id,
          designation: "Research Director",
          highest_qualification: "Ph.D.",
          research_areas: ["Autonomous Industrial Systems"],
          orcid_id: "",
          scopus_id: "",
          google_scholar_url: "",
          bio: "",
        },
      });
      expect([200, 201]).toContain(facRes.status());

      const verifyPubRes = await dirPage.request.post(
        `/api/v1/researchops/publications/${pubJson.id}/verify/`,
        {
          headers: { "X-CSRFToken": directorCsrf },
          data: { decision: "VERIFIED", remarks: "Verified for M6.6 E2E" },
        }
      );
      expect(verifyPubRes.status()).toBe(200);

      // 2. IRO creates ACTIVE Partner Company + inline Sponsored Project + SOW PDF + Collaboration Outcome
      await completePasswordAndMfaSignIn(page, iroCreds, {
        startPath: "/industryops/sponsored-projects",
        expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Fsponsored-projects/,
        expectedUrl: /\/industryops\/sponsored-projects$/,
      });
      await expect(
        page.getByRole("heading", { level: 1, name: /^Sponsored Projects$/i })
      ).toBeVisible();
      await assertAccessible(page);

      const iroCsrf = await readCsrfCookie(page);
      const compName = `E2E Sponsor Tech ${tag}`;
      const compRes = await page.request.post("/api/v1/industryops/companies/", {
        headers: { "X-CSRFToken": iroCsrf },
        data: {
          name: compName,
          status: "ACTIVE",
          industry_sector: "Semiconductors",
          city: "Hyderabad",
        },
      });
      expect(compRes.status()).toBe(201);
      const compJson = await compRes.json();

      // Generic /documents/upload-url/ MUST reject sponsored_project fail-closed (400)
      const blockedGenericDoc = await page.request.post("/api/v1/documents/upload-url/", {
        headers: { "X-CSRFToken": iroCsrf },
        data: {
          module: "industryops",
          resource_type: "sponsored_project",
          original_filename: "sow.pdf",
          mime_type: "application/pdf",
          size_bytes: 128,
        },
      });
      expect(blockedGenericDoc.status()).toBe(400);

      // Open Create Sponsored Project dialog & inline INNOVATION DRAFT project creation
      await page.getByRole("button", { name: /Create Sponsored Project/i }).click();
      const spDialog = page.getByRole("dialog");
      await spDialog.locator("#sp-create-title").fill(spTitle);
      await expect(
        spDialog.locator(`#sp-create-company option[value="${compJson.id}"]`)
      ).toBeAttached({ timeout: 15_000 });
      await spDialog.locator("#sp-create-company").selectOption(compJson.id);
      await spDialog.locator("#sp-create-amount-inr").fill("125000");
      await spDialog.locator("#sp-create-campus").selectOption(firstDept.campus_id);
      await spDialog.locator("#sp-create-department").selectOption(firstDept.id);

      await spDialog.getByRole("button", { name: /^Create Inline Project$/i }).click();
      await spDialog.locator("#sp-create-rp-code").fill(`RP-M66-${tag}`);
      await spDialog.locator("#sp-create-rp-department").selectOption(firstDept.id);
      await spDialog.locator("#sp-create-rp-title").fill(`E2E Cryo Bench ${tag}`);
      await spDialog.locator("#sp-create-rp-type").selectOption("INNOVATION");
      await expect(spDialog.locator("#sp-create-rp-status")).toBeEnabled();
      await spDialog.locator("#sp-create-rp-status").selectOption("PROPOSED");
      await expect(spDialog.locator("#sp-create-rp-status")).toHaveValue("PROPOSED");
      await expect(
        spDialog.locator(`#sp-create-rp-pi option[value="${directorCreds.membershipId}"]`)
      ).toBeAttached({ timeout: 15_000 });
      await spDialog
        .locator("#sp-create-rp-pi")
        .selectOption(directorCreds.membershipId!);
      await spDialog
        .locator("#sp-create-rp-problem")
        .fill("Cryogenic noise reduction for superconducting sensors.");

      await spDialog.getByRole("button", { name: /^Create Sponsored Project$/i }).click();
      await expect(spDialog).toBeHidden();

      // Navigate to Sponsored Project detail workspace
      await page.getByRole("link", { name: spTitle }).click();
      await page.waitForURL(/\/industryops\/sponsored-projects\/([0-9a-f-]+)$/);
      const spMatch = page
        .url()
        .match(/\/industryops\/sponsored-projects\/([0-9a-f-]+)$/);
      spId = spMatch?.[1] ?? "";
      expect(spId).not.toBe("");
      await assertAccessible(page);
      await expect(page.getByRole("button", { name: /Delete/i })).toHaveCount(0);

      // Transition PROPOSED -> ACTIVE via Edit / Transition modal
      await page.getByRole("button", { name: /Edit \/ Transition/i }).click();
      const editSpDlg = page.getByRole("dialog");
      await editSpDlg.locator("#sp-edit-status").selectOption("ACTIVE");
      await editSpDlg.getByRole("button", { name: /Save Changes/i }).click();
      await expect(editSpDlg).toBeHidden();
      await expect(
        page.getByRole("button", { name: /Amend \/ Transition/i })
      ).toBeVisible();

      // Verify SOW endpoint rejects non-PDF cleanly (415) & UI client check rejects .txt
      await page
        .getByRole("button", { name: /Upload SOW PDF/i })
        .first()
        .click();
      const sowDlg = page.getByRole("dialog");
      await sowDlg.locator("#sow-upload-file").setInputFiles({
        name: "invalid-sow.txt",
        mimeType: "text/plain",
        buffer: Buffer.from("not-a-pdf"),
      });
      await expect(
        sowDlg.getByText(/Statement of Work documents must be PDF files/i)
      ).toBeVisible();
      await sowDlg.getByRole("button", { name: /Cancel/i }).click();
      await expect(sowDlg).toBeHidden();

      const badSowMime = await page.request.post(
        `/api/v1/industryops/sponsored-projects/${spId}/sow/upload-url/`,
        {
          headers: { "X-CSRFToken": iroCsrf },
          data: {
            original_filename: "notes.docx",
            mime_type:
              "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            size_bytes: 512,
          },
        }
      );
      expect(badSowMime.status()).toBe(415);

      const pdfPayload = Buffer.from(
        "%PDF-1.4\n1 0 obj\n<< /Title (E2E SOW Contract) >>\nendobj\ntrailer\n<<>>\n%%EOF\n"
      );
      const sowPresign = await page.request.post(
        `/api/v1/industryops/sponsored-projects/${spId}/sow/upload-url/`,
        {
          headers: { "X-CSRFToken": iroCsrf },
          data: {
            original_filename: "e2e-sow.pdf",
            mime_type: "application/pdf",
            size_bytes: pdfPayload.byteLength,
          },
        }
      );
      expect([201, 503]).toContain(sowPresign.status());
      if (sowPresign.status() === 201) {
        const presignJson = await sowPresign.json();
        const s3Put = await page.request.put(presignJson.upload_url, {
          headers: { "Content-Type": "application/pdf" },
          data: pdfPayload,
        });
        if (s3Put.ok()) {
          const sowConfirm = await page.request.post(
            `/api/v1/industryops/sponsored-projects/${spId}/sow/confirm/`,
            {
              headers: { "X-CSRFToken": iroCsrf },
              data: {
                file_record_id: presignJson.file_record_id,
                title: "Signed SOW E2E",
              },
            }
          );
          expect(sowConfirm.status()).toBe(200);
          await page.reload();
          await expect(
            page.getByRole("button", { name: /Download SOW PDF/i })
          ).toBeVisible();
        }
      }

      // Verify linked ResearchOps project detail page renders read-only M6-PO-10-A6 indicator with zero financial amounts
      await page.getByRole("link", { name: /Open Linked Research Project/i }).click();
      await page.waitForURL(/\/researchops\/projects\/[0-9a-f-]+$/);
      await expect(page.getByTestId("researchops-sponsored-by-badge")).toHaveText(
        new RegExp(`Sponsored By:\\s*${compName}`)
      );
      await expect(
        page.getByText(new RegExp(`Sponsored By:\\s*${compName}`))
      ).toHaveCount(1);
      await expect(page.getByText(/1,25,000/)).toHaveCount(0);

      // 3. IRO (TENANT scope) creates linked Collaboration Outcome on /industryops/outcomes
      // WITHOUT manually selecting #outcome-campus or #outcome-department -> backend inherits org scope.
      await page.goto("/industryops/outcomes");
      await expect(
        page.getByRole("heading", { level: 1, name: /^Collaboration Outcomes$/i })
      ).toBeVisible();
      await assertAccessible(page);

      await page.getByRole("button", { name: /Record Collaboration Outcome/i }).click();
      const outDlg = page.getByRole("dialog");
      await expect(
        outDlg.locator(`#outcome-company option[value="${compJson.id}"]`)
      ).toBeAttached({ timeout: 15_000 });
      await outDlg.locator("#outcome-company").selectOption(compJson.id);
      await outDlg.locator("#outcome-type").selectOption("JOINT_PUBLICATION");
      await outDlg.locator("#outcome-title").fill(outcomeTitle);
      await outDlg
        .locator("#outcome-description")
        .fill("Verified peer-reviewed collaboration outcome.");
      await expect(
        outDlg.locator(`#outcome-sponsored-project option[value="${spId}"]`)
      ).toBeAttached({ timeout: 15_000 });
      await outDlg.locator("#outcome-sponsored-project").selectOption(spId);
      await expect(
        outDlg.locator(`#outcome-publication option[value="${pubJson.id}"]`)
      ).toBeAttached({ timeout: 15_000 });
      await outDlg.locator("#outcome-publication").selectOption(pubJson.id);
      await expect(outDlg.locator("#outcome-campus")).toHaveValue("");
      await expect(outDlg.locator("#outcome-department")).toHaveValue("");
      const createOutcomeReqPromise = page.waitForRequest(
        (req) =>
          req.method() === "POST" && req.url().endsWith("/api/v1/industryops/outcomes/")
      );
      const createOutcomeResPromise = page.waitForResponse(
        (res) =>
          res.request().method() === "POST" &&
          res.url().endsWith("/api/v1/industryops/outcomes/")
      );
      await outDlg
        .getByRole("button", { name: /^Record Collaboration Outcome$/i })
        .click();
      const [createOutcomeReq, createOutcomeRes] = await Promise.all([
        createOutcomeReqPromise,
        createOutcomeResPromise,
      ]);
      expect(createOutcomeRes.status()).toBe(201);
      const sentOutcomeBody = createOutcomeReq.postDataJSON() as Record<string, unknown>;
      expect("campus_id" in sentOutcomeBody).toBe(false);
      expect("department_id" in sentOutcomeBody).toBe(false);
      const createdOutcomeJson = await createOutcomeRes.json();
      expect(createdOutcomeJson.campus_id).toBe(firstDept.campus_id);
      expect(createdOutcomeJson.department_id).toBe(firstDept.id);
      await expect(outDlg).toBeHidden();
      await expect(page.getByRole("link", { name: outcomeTitle })).toBeVisible();
      await expect(page.locator("tr", { hasText: outcomeTitle })).not.toContainText(
        /Institution-wide \(Tenant\)/i
      );

      // 4. Placement Officer records manual aggregate PLACEMENT_CONVERSION outcome cleanly
      const plcCtx = await browser.newContext();
      try {
        const plcPage = await plcCtx.newPage();
        await completePasswordAndMfaSignIn(plcPage, placementCreds, {
          startPath: "/industryops/outcomes",
          expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Foutcomes/,
          expectedUrl: /\/industryops\/outcomes$/,
        });
        await plcPage
          .getByRole("button", { name: /Record Collaboration Outcome/i })
          .click();
        const plcDlg = plcPage.getByRole("dialog");
        await expect(
          plcDlg.locator(`#outcome-company option[value="${compJson.id}"]`)
        ).toBeAttached({ timeout: 15_000 });
        await plcDlg.locator("#outcome-company").selectOption(compJson.id);
        await plcDlg.locator("#outcome-type").selectOption("PLACEMENT_CONVERSION");
        await expect(
          plcDlg.getByText(/Aggregate Outcomes Only \(GOV-024\)/i)
        ).toBeVisible();
        const plcTitle = `E2E Placement Cohort Aggregate ${tag}`;
        await plcDlg.locator("#outcome-title").fill(plcTitle);
        await plcDlg.locator("#outcome-campus").selectOption(firstDept.campus_id);
        await plcDlg.locator("#outcome-department").selectOption(firstDept.id);
        await plcDlg
          .getByRole("button", { name: /^Record Collaboration Outcome$/i })
          .click();
        await expect(plcDlg).toBeHidden();
        await expect(plcPage.getByRole("link", { name: plcTitle })).toBeVisible();

        // Placement Officer must NOT access /industryops/sponsored-projects
        await plcPage.goto("/industryops/sponsored-projects");
        await expect(
          plcPage.getByRole("heading", {
            level: 1,
            name: /Access Restricted — Sponsored Projects/i,
          })
        ).toBeVisible();
      } finally {
        await plcCtx.close();
      }

      // 5. Research Director & Auditor view outcomes read-only with zero amounts and zero write CTAs
      await dirPage.reload();
      await expect(dirPage.getByRole("link", { name: outcomeTitle })).toBeVisible();
      await expect(
        dirPage.getByRole("button", { name: /Record Collaboration Outcome/i })
      ).toHaveCount(0);
      await expect(dirPage.getByText(/1,25,000/)).toHaveCount(0);
      await dirPage.getByRole("link", { name: outcomeTitle }).click();
      await dirPage.waitForURL(/\/industryops\/outcomes\/[0-9a-f-]+$/);
      await assertAccessible(dirPage);
      await expect(dirPage.getByRole("button", { name: /Edit Outcome/i })).toHaveCount(0);
      await expect(dirPage.getByText(/1,25,000/)).toHaveCount(0);

      const audCtx = await browser.newContext();
      try {
        const audPage = await audCtx.newPage();
        await completePasswordAndMfaSignIn(audPage, auditorCreds, {
          startPath: "/industryops/outcomes",
          expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Foutcomes/,
          expectedUrl: /\/industryops\/outcomes$/,
        });
        await expect(audPage.getByRole("link", { name: outcomeTitle })).toBeVisible();
        await expect(
          audPage.getByRole("button", { name: /Record Collaboration Outcome/i })
        ).toHaveCount(0);
        await expect(audPage.getByText(/1,25,000/)).toHaveCount(0);
      } finally {
        await audCtx.close();
      }
    } finally {
      await dirCtx.close();
    }

    // 6. Read-only user (.companies.view only) denied on both M6.6 routes
    const roCtx = await browser.newContext();
    try {
      const roPage = await roCtx.newPage();
      await completePasswordAndMfaSignIn(roPage, readOnlyCreds, {
        startPath: "/industryops/outcomes",
        expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Foutcomes/,
        expectedUrl: /\/industryops\/outcomes$/,
      });
      await expect(
        roPage.getByRole("heading", {
          level: 1,
          name: /Access Restricted — Collaboration Outcomes/i,
        })
      ).toBeVisible();
      await roPage.goto("/industryops/sponsored-projects");
      await expect(
        roPage.getByRole("heading", {
          level: 1,
          name: /Access Restricted — Sponsored Projects/i,
        })
      ).toBeVisible();
    } finally {
      await roCtx.close();
    }
  });
});
