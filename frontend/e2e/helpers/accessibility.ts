import AxeBuilder from "@axe-core/playwright";
import { expect, Page } from "@playwright/test";

export async function assertAccessible(page: Page): Promise<void> {
  const axeResults = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag22aa"])
    .analyze();
  const blocking = axeResults.violations.filter(
    (violation) => violation.impact === "serious" || violation.impact === "critical"
  );
  expect(blocking).toEqual([]);
}
