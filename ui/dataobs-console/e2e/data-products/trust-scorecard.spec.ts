import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { mockDataProductRelease } from "../fixtures/release";

const key = "dataobs.console.preferences.v1";
const shots = process.env.DATAOBS_SCREENSHOT_DIR;

for (const theme of ["dark", "light"] as const) {
  test(`trust scorecard keeps evidence states honest and passes axe (${theme})`, async ({
    page,
  }) => {
    await mockDataProductRelease(page);
    await page.route(/\/api\/v1\/data-products\/seed-product\/impact\?/, (r) =>
      r.fulfill({
        json: {
          outputs: [],
          active_members: ["orders_fact"],
          direct_upstream_products: [],
          truncated: false,
          missing_evidence: ["lineage", "pathways"],
          source_coverage: 0.5,
          data_status: "partial",
          observed_at: "2026-10-28T12:00:00Z",
        },
      }),
    );
    await page.addInitScript(
      ([k, t]) => localStorage.setItem(k, JSON.stringify({ theme: t })),
      [key, theme],
    );
    await page.goto("/data-products/seed-product");
    await expect(page.getByText("No trust score computed")).toBeVisible();
    await expect(page.getByText("No burn rate available")).toBeVisible();
    await expect(
      page.getByText("Downstream consumers not reported"),
    ).toBeVisible();
    const v = (await new AxeBuilder({ page }).analyze()).violations;
    expect(
      v.map((x) => [x.id, x.nodes.map((n) => n.html.slice(0, 110))]),
    ).toEqual([]);
    if (shots)
      await page.screenshot({ path: `${shots}/t4-scorecard-${theme}.png` });
  });
}
