import { readFileSync } from "node:fs";

import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "playwright/test";

const evidence = JSON.parse(
  readFileSync(new URL("../../docs/evidence/judge-audit/judge_audit.json", import.meta.url), "utf8"),
) as { reference_audit: unknown };

for (const colorScheme of ["light", "dark"] as const) {
  for (const width of [360, 768, 1280]) {
    test(`judge audit is accessible and fits at ${width}px, ${colorScheme}`, async ({ page }) => {
      await page.emulateMedia({ colorScheme });
      await page.setViewportSize({ width, height: 900 });
      await page.route("**/demo-snapshot/**", (route) => route.fulfill({ status: 404 }));
      await page.route("**/api/v1/judge-audit/reference", (route) =>
        route.fulfill({ json: evidence.reference_audit }),
      );
      await page.goto("/dataqual/");
      await expect(
        page.getByRole("heading", { name: "GPT-4 is about as reliable as a second person, on average." }),
      ).toBeVisible();
      await expect(page.getByRole("row", { name: /Coding.*Keep people/ })).toBeAttached();
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
      );
      expect(overflow).toBe(false);
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    });
  }
}
