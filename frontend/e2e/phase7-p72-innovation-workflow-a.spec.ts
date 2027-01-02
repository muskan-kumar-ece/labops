import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import path from "node:path";
import { expect, test } from "@playwright/test";

import { assertAccessible } from "./helpers/accessibility";
import {
  completePasswordAndMfaSignIn,
  emitCiSecretMasks,
  isDynamicProvisioningAvailable,
  readCsrfCookie,
} from "./helpers/auth";

interface InnovationActor {
  email: string;
  secret: string;
  membershipId: string;
}

interface InnovationWorkflowAFixture {
  password: string;
  tenant_id: string;
  tenant_slug: string;
  campus_id: string;
  department_id: string;
  lab_id: string;
  asset_id: string;
  asset_name: string;
  company_id: string;
  company_name: string;
  mou_id: string;
  mou_ref: string;
  owner: InnovationActor;
  iro: InnovationActor;
  hod: InnovationActor;
  faculty: InnovationActor;
  lab_mgr: InnovationActor;
}

interface EntitlementUsageItem {
  entitlement_key: string;
  limit_value: number;
  is_unlimited: boolean;
  current_usage: number;
  remaining: number | null;
}

function provisionWorkflowAInnovationFixture(prefix: string): InnovationWorkflowAFixture {
  const scriptPath = path.resolve(
    process.cwd(),
    "e2e",
    "helpers",
    "provision_workflow_a_innovation.py"
  );
  const fallbackScript = path.resolve(
    process.cwd(),
    "frontend",
    "e2e",
    "helpers",
    "provision_workflow_a_innovation.py"
  );
  const targetScript = scriptPath.includes(`${path.sep}frontend${path.sep}`)
    ? scriptPath
    : fallbackScript;
  const pythonBin =
    process.env.PLAYWRIGHT_PYTHON_BIN || process.env.LABOPS_PYTHON_BIN || "python";
  const stdout = execFileSync(
    pythonBin,
    [targetScript, "--prefix", prefix, "--max-innovation-projects", "1"],
    { encoding: "utf-8", env: process.env }
  );
  const parsed = JSON.parse(stdout.trim()) as InnovationWorkflowAFixture;
  emitCiSecretMasks([
    parsed.password,
    parsed.owner.secret,
    parsed.iro.secret,
    parsed.hod.secret,
    parsed.faculty.secret,
    parsed.lab_mgr.secret,
  ]);
  return parsed;
}

function futureLocalDatetime(hoursFromNow: number): string {
  const dt = new Date(Date.now() + hoursFromNow * 3600_000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}T${pad(
    dt.getHours()
  )}:${pad(dt.getMinutes())}`;
}

function findEntitlement(
  entitlements: EntitlementUsageItem[],
  key: string
): EntitlementUsageItem {
  const found = entitlements.find((item) => item.entitlement_key === key);
  if (!found) {
    throw new Error(`Missing entitlement key in subscription overview: ${key}`);
  }
  return found;
}

test.describe("Phase 7 P7.2 — Workflow A (INNOVATION Sponsored IoT Project)", () => {
  test("executes INNOVATION SponsoredProject, max_innovation_projects quota, Prototype/Booking/Stock/Patent, Outcome & GOV-024 block", async ({
    browser,
    page,
  }, testInfo) => {
    test.skip(
      !isDynamicProvisioningAvailable(),
      "Requires live PostgreSQL + Redis backend via DATABASE_HOST/DATABASE_NAME."
    );
    test.setTimeout(180_000);

    const projectTag = testInfo.project.name.toLowerCase().includes("mobile")
      ? "mob"
      : "desk";
    const tag = randomUUID().replace(/-/g, "").slice(0, 6).toUpperCase();
    const fx = provisionWorkflowAInnovationFixture(`wfa-inn-${projectTag}`);

    // 1. Institution Owner verifies baseline max_innovation_projects=1, usage=0 across all project quotas
    const ownerCtx = await browser.newContext();
    const ownerPage = await ownerCtx.newPage();
    try {
      await completePasswordAndMfaSignIn(
        ownerPage,
        {
          email: fx.owner.email,
          password: fx.password,
          secret: fx.owner.secret,
        },
        { expectedUrl: /\/dashboard/ }
      );
      const subBeforeRes = await ownerPage.request.get("/api/v1/billing/subscription/");
      expect(subBeforeRes.status()).toBe(200);
      const subBefore = (await subBeforeRes.json()) as {
        entitlements: EntitlementUsageItem[];
      };
      const innBefore = findEntitlement(
        subBefore.entitlements,
        "max_innovation_projects"
      );
      expect(innBefore.limit_value).toBe(1);
      expect(innBefore.current_usage).toBe(0);
      expect(innBefore.remaining).toBe(1);
      expect(
        findEntitlement(subBefore.entitlements, "max_research_projects").current_usage
      ).toBe(0);
      expect(
        findEntitlement(subBefore.entitlements, "max_student_projects").current_usage
      ).toBe(0);

      // 2. Faculty creates FacultyProfile (PI eligibility) & verifies IndustryOps sponsorship financials are blocked (403)
      const facCtx = await browser.newContext();
      const facPage = await facCtx.newPage();
      let rpId = "";
      let spId = "";
      let patId = "";
      const spTitle = `IndusSense Edge Vibration Sponsorship ${tag}`;
      const rpTitle = `IoT Vibration Node ${tag}`;
      const protoName = `Vibration Node PCB ${tag}`;

      try {
        await completePasswordAndMfaSignIn(
          facPage,
          {
            email: fx.faculty.email,
            password: fx.password,
            secret: fx.faculty.secret,
          },
          {
            startPath: "/researchops/projects",
            expectedMfaUrl: /\/mfa\?next=%2Fresearchops%2Fprojects/,
            expectedUrl: /\/researchops\/projects$/,
          }
        );
        const facCsrf = await readCsrfCookie(facPage);
        const facProfileRes = await facPage.request.post(
          "/api/v1/researchops/faculty-profiles/",
          {
            headers: { "X-CSRFToken": facCsrf },
            data: {
              membership_id: fx.faculty.membershipId,
              campus_id: fx.campus_id,
              department_id: fx.department_id,
              designation: "Associate Professor",
              highest_qualification: "Ph.D.",
              research_areas: ["Industrial IoT", "Edge Signal Processing"],
              orcid_id: "",
              scopus_id: "",
              google_scholar_url: "",
              bio: "",
            },
          }
        );
        expect([200, 201]).toContain(facProfileRes.status());

        // Faculty lacks industryops.sponsored_projects.manage -> API & UI deny access
        const deniedSpRes = await facPage.request.get(
          "/api/v1/industryops/sponsored-projects/"
        );
        expect(deniedSpRes.status()).toBe(403);
        await facPage.goto("/industryops/sponsored-projects");
        await expect(
          facPage.getByRole("heading", {
            level: 1,
            name: /Access Restricted — Sponsored Projects/i,
          })
        ).toBeVisible();

        // 3. IRO creates INNOVATION-typed SponsoredProject linked to Company + active MoU -> activates Sponsorship
        await completePasswordAndMfaSignIn(
          page,
          {
            email: fx.iro.email,
            password: fx.password,
            secret: fx.iro.secret,
          },
          {
            startPath: "/industryops/sponsored-projects",
            expectedMfaUrl: /\/mfa\?next=%2Findustryops%2Fsponsored-projects/,
            expectedUrl: /\/industryops\/sponsored-projects$/,
          }
        );
        await assertAccessible(page);
        const iroCsrf = await readCsrfCookie(page);

        await page.getByRole("button", { name: /Create Sponsored Project/i }).click();
        const spDialog = page.getByRole("dialog");
        await spDialog.locator("#sp-create-title").fill(spTitle);
        await expect(
          spDialog.locator(`#sp-create-company option[value="${fx.company_id}"]`)
        ).toBeAttached({ timeout: 15_000 });
        await spDialog.locator("#sp-create-company").selectOption(fx.company_id);
        await spDialog.locator("#sp-create-amount-inr").fill("250000");
        await spDialog.locator("#sp-create-campus").selectOption(fx.campus_id);
        await spDialog.locator("#sp-create-department").selectOption(fx.department_id);
        await expect(
          spDialog.locator(`#sp-create-mou option[value="${fx.mou_id}"]`)
        ).toBeAttached({ timeout: 15_000 });
        await spDialog.locator("#sp-create-mou").selectOption(fx.mou_id);

        await spDialog.getByRole("button", { name: /^Create Inline Project$/i }).click();
        await spDialog.locator("#sp-create-rp-code").fill(`INN-WFA-${tag}`);
        await spDialog.locator("#sp-create-rp-department").selectOption(fx.department_id);
        await spDialog.locator("#sp-create-rp-title").fill(rpTitle);
        // Select INNOVATION first so the type-change reset does not overwrite PROPOSED
        await spDialog.locator("#sp-create-rp-type").selectOption("INNOVATION");
        await expect(spDialog.locator("#sp-create-rp-status")).toBeEnabled();
        await spDialog.locator("#sp-create-rp-status").selectOption("PROPOSED");
        await expect(spDialog.locator("#sp-create-rp-status")).toHaveValue("PROPOSED");
        await expect(
          spDialog.locator(`#sp-create-rp-pi option[value="${fx.faculty.membershipId}"]`)
        ).toBeAttached({ timeout: 15_000 });
        await spDialog.locator("#sp-create-rp-pi").selectOption(fx.faculty.membershipId);
        await spDialog.locator("#sp-create-rp-trl").selectOption("4");
        await spDialog.locator("#sp-create-rp-stage").selectOption("PROTOTYPING");
        await spDialog.locator("#sp-create-rp-sector").fill("Industrial IoT");
        await spDialog
          .locator("#sp-create-rp-problem")
          .fill("Ultra-low-power vibration sensing node for rotating machinery.");

        await spDialog
          .getByRole("button", { name: /^Create Sponsored Project$/i })
          .click();
        await expect(spDialog).toBeHidden();

        await page.getByRole("link", { name: spTitle }).click();
        await page.waitForURL(/\/industryops\/sponsored-projects\/([0-9a-f-]+)$/);
        spId = page.url().split("/").pop() ?? "";
        expect(spId).not.toBe("");

        await page.getByRole("button", { name: /Edit \/ Transition/i }).click();
        const editSpDlg = page.getByRole("dialog");
        await editSpDlg.locator("#sp-edit-status").selectOption("ACTIVE");
        await editSpDlg.getByRole("button", { name: /Save Changes/i }).click();
        await expect(editSpDlg).toBeHidden();

        await page.getByRole("link", { name: /Open Linked Research Project/i }).click();
        await page.waitForURL(/\/researchops\/projects\/([0-9a-f-]+)$/);
        rpId = page.url().split("/").pop() ?? "";
        expect(rpId).not.toBe("");

        // Non-financial Sponsored By indicator renders once with zero financial amounts
        await expect(page.getByTestId("researchops-sponsored-by-badge")).toHaveText(
          new RegExp(`Sponsored By:\\s*${fx.company_name}`)
        );
        await expect(
          page.getByText(new RegExp(`Sponsored By:\\s*${fx.company_name}`))
        ).toHaveCount(1);
        await expect(page.getByText(/2,50,000/)).toHaveCount(0);
        await assertAccessible(page);

        const summaryRes = await page.request.get(
          `/api/v1/integrations/research-projects/${rpId}/summary/`
        );
        expect(summaryRes.status()).toBe(200);
        const summaryJson = (await summaryRes.json()) as {
          sponsorship: Record<string, unknown>;
        };
        expect(summaryJson.sponsorship.is_sponsored).toBe(true);
        expect(summaryJson.sponsorship.company_name).toBe(fx.company_name);
        expect("sponsorship_amount_paise" in summaryJson.sponsorship).toBe(false);

        // 4. Verify max_innovation_projects incremented (1/1) & quota exhaustion fails atomically
        const subAfterCreateRes = await ownerPage.request.get(
          "/api/v1/billing/subscription/"
        );
        expect(subAfterCreateRes.status()).toBe(200);
        const subAfterCreate = (await subAfterCreateRes.json()) as {
          entitlements: EntitlementUsageItem[];
        };
        const innAfter = findEntitlement(
          subAfterCreate.entitlements,
          "max_innovation_projects"
        );
        expect(innAfter.current_usage).toBe(1);
        expect(innAfter.remaining).toBe(0);
        expect(
          findEntitlement(subAfterCreate.entitlements, "max_research_projects")
            .current_usage
        ).toBe(0);
        expect(
          findEntitlement(subAfterCreate.entitlements, "max_student_projects")
            .current_usage
        ).toBe(0);

        const overQuotaRes = await page.request.post(
          "/api/v1/industryops/sponsored-projects/",
          {
            headers: {
              "X-CSRFToken": iroCsrf,
              "Idempotency-Key": `e2e-inn-quota-${tag}`,
            },
            data: {
              company_id: fx.company_id,
              mou_id: fx.mou_id,
              campus_id: fx.campus_id,
              department_id: fx.department_id,
              title: `Over Quota Innovation ${tag}`,
              sponsorship_amount_paise: 100000,
              status: "PROPOSED",
              inline_project: {
                campus_id: fx.campus_id,
                department_id: fx.department_id,
                project_code: `INN-OVER-${tag}`,
                title: `Over Quota Project ${tag}`,
                project_type: "INNOVATION",
                status: "PROPOSED",
                principal_investigator_id: fx.faculty.membershipId,
                innovation_profile: {
                  trl_level: 3,
                  incubation_stage: "IDEATION",
                  target_sector: "Industrial IoT",
                  problem_statement: "Should roll back on quota exhaustion.",
                },
              },
            },
          }
        );
        expect(overQuotaRes.status()).toBe(403);
        const overQuotaJson = await overQuotaRes.json();
        expect(overQuotaJson.code ?? overQuotaJson.error?.code).toBe("QUOTA_EXCEEDED");

        const spListRes = await page.request.get(
          "/api/v1/industryops/sponsored-projects/"
        );
        expect(spListRes.status()).toBe(200);
        const spListJson = (await spListRes.json()) as { count?: number };
        expect(spListJson.count).toBe(1);

        // 5. HOD approves and starts INNOVATION project (PROPOSED -> APPROVED -> IN_PROGRESS)
        const hodCtx = await browser.newContext();
        const hodPage = await hodCtx.newPage();
        try {
          await completePasswordAndMfaSignIn(
            hodPage,
            {
              email: fx.hod.email,
              password: fx.password,
              secret: fx.hod.secret,
            },
            {
              startPath: `/researchops/projects/${rpId}`,
              expectedMfaUrl: new RegExp(
                `/mfa\\?next=%2Fresearchops%2Fprojects%2F${rpId}`
              ),
              expectedUrl: new RegExp(`/researchops/projects/${rpId}$`),
            }
          );

          await hodPage.getByRole("button", { name: /Transition Status/i }).click();
          await hodPage.locator("#proj-trans-target").selectOption("APPROVED");
          await hodPage
            .locator("#proj-trans-remarks")
            .fill("HOD approved INNOVATION sponsorship project");
          await hodPage.getByRole("button", { name: /Apply Status Change/i }).click();
          await expect(hodPage.getByRole("dialog")).toBeHidden();
          await expect(
            hodPage.locator("main header").getByText("APPROVED", { exact: true })
          ).toBeVisible();

          await hodPage.getByRole("button", { name: /Transition Status/i }).click();
          await hodPage.locator("#proj-trans-target").selectOption("IN_PROGRESS");
          await hodPage
            .locator("#proj-trans-remarks")
            .fill("Starting IoT prototype fabrication");
          await hodPage.getByRole("button", { name: /Apply Status Change/i }).click();
          await expect(hodPage.getByRole("dialog")).toBeHidden();
          await expect(
            hodPage.locator("main header").getByText("IN PROGRESS", { exact: true })
          ).toBeVisible();
          await assertAccessible(hodPage);

          // 6. Faculty logs Prototype build (IN_BUILD -> TESTED), creates Patent, & requests Asset Booking
          await facPage.goto(`/researchops/projects/${rpId}`);
          await expect(facPage.getByTestId("researchops-sponsored-by-badge")).toHaveText(
            new RegExp(`Sponsored By:\\s*${fx.company_name}`)
          );
          await expect(facPage.getByText(/2,50,000/)).toHaveCount(0);

          await facPage.getByRole("tab", { name: /Innovation & Prototypes/i }).click();
          await facPage.getByRole("button", { name: /Add Prototype/i }).click();
          const protoDlg = facPage.getByRole("dialog");
          await protoDlg.locator("#proto-form-name").fill(protoName);
          await protoDlg.locator("#proto-form-status").selectOption("IN_BUILD");
          await protoDlg
            .locator("#proto-form-desc")
            .fill("First triaxial accelerometer sensor PCB assembly.");
          await protoDlg.getByRole("button", { name: /Create Prototype/i }).click();
          await expect(protoDlg).toBeHidden();
          const protoRow = facPage.locator("tr", { hasText: protoName });
          await expect(protoRow).toBeVisible();

          await protoRow.getByRole("button", { name: /^Edit$/i }).click();
          const protoEditDlg = facPage.getByRole("dialog");
          await protoEditDlg.locator("#proto-form-status").selectOption("TESTED");
          await protoEditDlg.getByRole("button", { name: /Update Prototype/i }).click();
          await expect(protoEditDlg).toBeHidden();
          await expect(protoRow.getByText("TESTED", { exact: true })).toBeVisible();

          // Faculty files linked GRANTED Patent -> HOD verifies it
          const patRes = await facPage.request.post("/api/v1/researchops/patents/", {
            headers: { "X-CSRFToken": facCsrf },
            data: {
              campus_id: fx.campus_id,
              department_id: fx.department_id,
              research_project_id: rpId,
              title: `IoT Sensor Signal Patent ${tag}`,
              application_number: `IN2027P72${tag}`,
              jurisdiction: "IN",
              filing_date: "2026-06-15",
              status: "GRANTED",
              lead_inventor_membership_id: fx.faculty.membershipId,
            },
          });
          expect(patRes.status()).toBe(201);
          patId = ((await patRes.json()) as { id: string }).id;

          const hodCsrf = await readCsrfCookie(hodPage);
          const verifyPatRes = await hodPage.request.post(
            `/api/v1/researchops/patents/${patId}/verify/`,
            {
              headers: { "X-CSRFToken": hodCsrf },
              data: {
                decision: "VERIFIED",
                remarks: "Verified for INNOVATION Workflow A",
              },
            }
          );
          expect(verifyPatRes.status()).toBe(200);

          // Faculty requests Asset Booking through Lab Resources tab -> BookingRequestDialog
          await facPage.getByRole("tab", { name: /Lab Resources/i }).click();
          await facPage.getByRole("link", { name: /Request Asset Booking/i }).click();
          await facPage.waitForURL(
            new RegExp(
              `/labops/bookings\\?new=1&resource_type=ASSET&research_project_id=${rpId}`
            )
          );
          const bkDlg = facPage.getByRole("dialog");
          await expect(bkDlg).toBeVisible();
          const projSelect = bkDlg.getByLabel(/Linked Research Project \(Optional\)/i);
          await expect(projSelect).toHaveValue(rpId, { timeout: 15_000 });

          const assetSelect = bkDlg.getByLabel(/Equipment Asset/i);
          await expect(
            assetSelect.locator(`option[value="${fx.asset_id}"]`)
          ).toBeAttached({ timeout: 15_000 });
          await assetSelect.selectOption(fx.asset_id);
          await bkDlg.getByLabel(/Start Time/i).fill(futureLocalDatetime(24));
          await bkDlg.getByLabel(/End Time/i).fill(futureLocalDatetime(26));
          await bkDlg
            .getByLabel(/Purpose \/ Session Objective/i)
            .fill(`IoT prototype RF calibration ${tag}`);
          await bkDlg.getByRole("button", { name: /Check Availability/i }).click();
          await expect(bkDlg.getByText(/Slot available for approval/i)).toBeVisible();
          await bkDlg.getByRole("button", { name: /Submit Booking Request/i }).click();
          await expect(bkDlg).toBeHidden();

          // 7. Lab Manager approves booking + records OPENING and attributed ISSUE stock transaction
          const labCtx = await browser.newContext();
          const labPage = await labCtx.newPage();
          try {
            await completePasswordAndMfaSignIn(
              labPage,
              {
                email: fx.lab_mgr.email,
                password: fx.password,
                secret: fx.lab_mgr.secret,
              },
              {
                startPath: "/labops/bookings",
                expectedMfaUrl: /\/mfa\?next=%2Flabops%2Fbookings/,
                expectedUrl: /\/labops\/bookings$/,
              }
            );
            const labCsrf = await readCsrfCookie(labPage);

            const bkListRes = await labPage.request.get(
              `/api/v1/labops/bookings/?research_project_id=${rpId}`
            );
            expect(bkListRes.status()).toBe(200);
            const bkList = (await bkListRes.json()) as {
              results: Array<{ id: string }>;
            };
            expect(bkList.results.length).toBeGreaterThanOrEqual(1);
            const firstBooking = bkList.results[0];
            if (!firstBooking) {
              throw new Error(
                "Expected at least one LabOps booking linked to the INNOVATION project."
              );
            }
            const bookingId = firstBooking.id;

            const appRes = await labPage.request.post(
              `/api/v1/labops/bookings/${bookingId}/approve/`,
              {
                headers: { "X-CSRFToken": labCsrf },
                data: { remarks: "Approved for INNOVATION prototype calibration" },
              }
            );
            expect(appRes.status()).toBe(200);

            const catRes = await labPage.request.post(
              "/api/v1/labops/inventory-categories/",
              {
                headers: { "X-CSRFToken": labCsrf },
                data: { code: `ICAT${tag}`, name: `IoT Consumables ${tag}` },
              }
            );
            expect(catRes.status()).toBe(201);
            const catId = ((await catRes.json()) as { id: string }).id;

            const locRes = await labPage.request.post(
              "/api/v1/labops/inventory-locations/",
              {
                headers: { "X-CSRFToken": labCsrf },
                data: {
                  campus_id: fx.campus_id,
                  department_id: fx.department_id,
                  code: `ILOC-${tag}`,
                  name: `IoT bench Store ${tag}`,
                },
              }
            );
            expect(locRes.status()).toBe(201);
            const locId = ((await locRes.json()) as { id: string }).id;

            const consRes = await labPage.request.post("/api/v1/labops/consumables/", {
              headers: { "X-CSRFToken": labCsrf },
              data: {
                category_id: catId,
                sku: `IOT-SKU-${tag}`,
                name: `Sensor Solder Paste ${tag}`,
                unit_of_measure: "GRAM",
                minimum_threshold: "1.000",
              },
            });
            expect(consRes.status()).toBe(201);
            const consId = ((await consRes.json()) as { id: string }).id;

            const openTxRes = await labPage.request.post(
              "/api/v1/labops/stock-transactions/",
              {
                headers: {
                  "X-CSRFToken": labCsrf,
                  "Idempotency-Key": `e2e-wfa-open-${tag}`,
                },
                data: {
                  consumable_id: consId,
                  location_id: locId,
                  transaction_type: "OPENING",
                  delta_quantity: "10.000",
                  reference_note: `Initial lot ${tag}`,
                },
              }
            );
            expect(openTxRes.status()).toBe(201);

            const issueTxRes = await labPage.request.post(
              "/api/v1/labops/stock-transactions/",
              {
                headers: {
                  "X-CSRFToken": labCsrf,
                  "Idempotency-Key": `e2e-wfa-issue-${tag}`,
                },
                data: {
                  consumable_id: consId,
                  location_id: locId,
                  transaction_type: "ISSUE",
                  delta_quantity: "-2.000",
                  research_project_id: rpId,
                  reference_note: `Prototype batch ${tag}`,
                },
              }
            );
            expect(issueTxRes.status()).toBe(201);
          } finally {
            await labCtx.close();
          }

          // Faculty reloads ResearchOps workspace & verifies linked Booking + Stock ISSUE appear
          await facPage.goto(`/researchops/projects/${rpId}`);
          await facPage.getByRole("tab", { name: /Lab Resources/i }).click();
          await expect(
            facPage.getByText(new RegExp(`IoT prototype RF calibration ${tag}`))
          ).toBeVisible();
          await expect(
            facPage.getByText(new RegExp(`Sensor Solder Paste ${tag}`))
          ).toBeVisible();

          // 8. HOD completes INNOVATION project & verifies COMPLETED retains quota (G4-Q2)
          await hodPage.reload({ waitUntil: "networkidle" });
          await hodPage.getByRole("button", { name: /Transition Status/i }).click();
          await hodPage.locator("#proj-trans-target").selectOption("COMPLETED");
          await hodPage
            .locator("#proj-trans-outcome")
            .fill("Prototype tested and patent verified under IndusSense sponsorship.");
          await hodPage.getByRole("button", { name: /Apply Status Change/i }).click();
          await expect(hodPage.getByRole("dialog")).toBeHidden();
          await expect(
            hodPage.locator("main header").getByText("COMPLETED", { exact: true })
          ).toBeVisible();

          const subAfterCompleteRes = await ownerPage.request.get(
            "/api/v1/billing/subscription/"
          );
          expect(subAfterCompleteRes.status()).toBe(200);
          const subAfterComplete = (await subAfterCompleteRes.json()) as {
            entitlements: EntitlementUsageItem[];
          };
          expect(
            findEntitlement(subAfterComplete.entitlements, "max_innovation_projects")
              .current_usage
          ).toBe(1);
        } finally {
          await hodCtx.close();
        }

        // 9. IRO records linked CollaborationOutcome (PROTOTYPE_DELIVERED) & confirms GOV-024 remains 403
        await page.goto("/industryops/outcomes");
        await assertAccessible(page);
        const outcomeTitle = `Edge IoT Prototype Delivered ${tag}`;
        await page.getByRole("button", { name: /Record Collaboration Outcome/i }).click();
        const outDlg = page.getByRole("dialog");
        await expect(
          outDlg.locator(`#outcome-company option[value="${fx.company_id}"]`)
        ).toBeAttached({ timeout: 15_000 });
        await outDlg.locator("#outcome-company").selectOption(fx.company_id);
        await outDlg.locator("#outcome-type").selectOption("PROTOTYPE_DELIVERED");
        await outDlg.locator("#outcome-title").fill(outcomeTitle);
        await outDlg
          .locator("#outcome-description")
          .fill("Completed hardware prototype tested and verified with joint patent.");
        await expect(
          outDlg.locator(`#outcome-sponsored-project option[value="${spId}"]`)
        ).toBeAttached({ timeout: 15_000 });
        await outDlg.locator("#outcome-sponsored-project").selectOption(spId);
        await expect(
          outDlg.locator(`#outcome-mou option[value="${fx.mou_id}"]`)
        ).toBeAttached({ timeout: 15_000 });
        await outDlg.locator("#outcome-mou").selectOption(fx.mou_id);
        await expect(
          outDlg.locator(`#outcome-research-project option[value="${rpId}"]`)
        ).toBeAttached({ timeout: 15_000 });
        await outDlg.locator("#outcome-research-project").selectOption(rpId);
        await expect(
          outDlg.locator(`#outcome-patent option[value="${patId}"]`)
        ).toBeAttached({ timeout: 15_000 });
        await outDlg.locator("#outcome-patent").selectOption(patId);
        await outDlg
          .getByRole("button", { name: /^Record Collaboration Outcome$/i })
          .click();
        await expect(outDlg).toBeHidden();
        await expect(page.getByRole("link", { name: outcomeTitle })).toBeVisible();

        const gov024Res = await page.request.post(
          "/api/v1/industryops/internship-applications/",
          {
            headers: { "X-CSRFToken": iroCsrf },
            data: {
              opportunity_id: randomUUID(),
              student_profile_id: randomUUID(),
              notes: "Should fail closed under GOV-024",
            },
          }
        );
        expect(gov024Res.status()).toBe(403);
        const gov024Json = await gov024Res.json();
        expect(gov024Json.code ?? gov024Json.error?.code).toBe(
          "GOVERNANCE_POLICY_PENDING"
        );
      } finally {
        await facCtx.close();
      }
    } finally {
      await ownerCtx.close();
    }
  });
});
