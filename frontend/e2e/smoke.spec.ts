import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test.describe("Phase 0 Shell Smoke, API Connectivity, Error Handling & A11y", () => {
  test("renders institutional entry shell without serious/critical WCAG violations", async ({
    page,
  }) => {
    await page.goto("/");
    await expect(
      page.getByRole("heading", {
        level: 1,
        name: /Every Lab\. Every Project\. Every Partnership\./i,
      })
    ).toBeVisible();
    await expect(page.getByRole("link", { name: "API Health" })).toBeVisible();
    await expect(page.getByRole("link", { name: "OpenAPI v1" })).toBeVisible();

    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag22aa"])
      .analyze();
    expect(results.violations).toEqual([]);
  });

  test("renders frontend 404 error page on unknown UI routes", async ({ page }) => {
    const response = await page.goto("/nonexistent-phase0-page");
    expect(response?.status()).toBe(404);
    await expect(page.getByText("Page not found")).toBeVisible();
    await expect(page.getByRole("link", { name: "Return Home" })).toBeVisible();
  });

  test("verifies backend API connectivity through Next.js proxy", async ({ request }) => {
    const liveRes = await request.get("/health/live/");
    expect(liveRes.status()).toBe(200);
    expect(liveRes.headers()["x-request-id"]).toMatch(/^req_/);
    const liveJson = (await liveRes.json()) as { status: string; service: string };
    expect(liveJson.status).toBe("live");
    expect(liveJson.service).toBe("labops-api");

    const schemaRes = await request.get("/api/v1/schema/");
    expect(schemaRes.status()).toBe(401);
    const schemaErr = (await schemaRes.json()) as {
      error: { code: string; request_id: string };
    };
    expect(schemaErr.error.request_id).toMatch(/^req_/);

    const csrfRes = await request.get("/api/v1/auth/csrf/");
    expect(csrfRes.status()).toBe(200);
  });

  test("verifies backend canonical JSON error envelopes through Next.js proxy", async ({
    request,
  }) => {
    const readyRes = await request.get("/health/ready/");
    expect([200, 503]).toContain(readyRes.status());
    if (readyRes.status() === 503) {
      const errBody = (await readyRes.json()) as {
        error: {
          code: string;
          status: number;
          details: { unhealthy_dependencies: string[] };
        };
      };
      expect(errBody.error.code).toBe("SERVICE_UNAVAILABLE");
      expect(errBody.error.status).toBe(503);
      expect(errBody.error.details.unhealthy_dependencies).toEqual(
        expect.arrayContaining(["postgresql", "redis"])
      );
    }

    const apiNotFoundRes = await request.get("/api/v1/nonexistent-phase0-route/");
    expect(apiNotFoundRes.status()).toBe(404);
    const apiNotFoundJson = (await apiNotFoundRes.json()) as {
      error: { code: string; status: number; request_id: string };
    };
    expect(apiNotFoundJson.error.code).toBe("RESOURCE_NOT_FOUND");
    expect(apiNotFoundJson.error.status).toBe(404);
    expect(apiNotFoundJson.error.request_id).toMatch(/^req_/);
  });

  test("enforces unauthenticated redirect and WCAG 2.2 AA auth routes", async ({
    page,
    request,
  }) => {
    await page.goto("/dashboard");
    await expect(page).toHaveURL(/\/login$/);
    await expect(page.getByRole("heading", { name: /Sign in to LabOps/i })).toBeVisible();

    await page.goto("/organization/members");
    await expect(page).toHaveURL(/\/login$/);

    await page.goto("/platform/tenants");
    await expect(page).toHaveURL(/\/login$/);

    const loginAxe = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag22aa"])
      .analyze();
    expect(loginAxe.violations).toEqual([]);

    await page.goto("/forgot-password");
    await expect(page.getByRole("heading", { name: /^Reset Password$/i })).toBeVisible();
    const forgotAxe = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag22aa"])
      .analyze();
    expect(forgotAxe.violations).toEqual([]);

    const csrfRes = await request.get("/api/v1/auth/csrf/");
    expect(csrfRes.status()).toBe(200);
    const csrfJson = (await csrfRes.json()) as { csrf_token: string };
    expect(csrfJson.csrf_token.length).toBeGreaterThan(10);

    const meUnauth = await request.get("/api/v1/auth/me/");
    expect(meUnauth.status()).toBe(401);
  });
});
