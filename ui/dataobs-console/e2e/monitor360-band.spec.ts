import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { mockReleaseAuth } from "./fixtures/release";
const monitor = {
  id: "monitor-1",
  name: "Orders volume",
  tenant_id: "verified-tenant",
  environment: "prod",
  monitor_type: "volume",
  target: { asset_id: "asset-orders" },
  schedule: { interval: "1h", timezone: "UTC" },
  threshold: { mode: "adaptive" },
  alert: {},
  managed_by: "console",
  revision: 3,
  etag: "e1",
  state: "enabled",
};
const base = Date.UTC(2026, 0, 1);
const row = (
  i: number,
  value: number | null,
  extra: Record<string, unknown> = {},
) => {
  const at = new Date(base + i * 3_600_000).toISOString();
  return {
    evaluation_id: `ev-${i}`,
    evaluated_at: at,
    observation: {
      execution_id: `ex-${i}`,
      monitor_id: "monitor-1",
      observed_at: at,
      value,
      missing_data: value === null,
      provider: "fixture",
      source_evidence_refs: [],
      collection_duration_ms: 5,
    },
    confidence: 0.9,
    cold_start_state: "ready",
    missing_inputs: [],
    exclusion_reasons: [],
    breached: false,
    ...extra,
  };
};
const band = { expected_minimum: 80, expected_maximum: 120 };
const items = [
  row(0, 100, band),
  row(1, 104, band),
  row(2, 98, band),
  row(3, 0, band),
  row(4, null, band),
  row(5, 101, { ...band, missing_inputs: ["partition"] }),
  row(6, 160, { ...band, breached: true }),
  row(7, 99, band),
];
test.beforeEach(async ({ page }) => {
  await mockReleaseAuth(page, ["console:read"]);
  await page.route("**/api/v1/quality/monitors/monitor-1?**", (route) =>
    route.fulfill({ headers: { ETag: '"e1"' }, json: monitor }),
  );
  await page.route(
    "**/api/v1/quality/monitors/monitor-1/evaluations?**",
    (route) => route.fulfill({ json: { items, next_cursor: null } }),
  );
});
for (const theme of ["dark", "light"] as const) {
  test(`Monitor 360 band chart is accessible in the ${theme} theme`, async ({
    page,
  }) => {
    await page.goto("/quality/monitors/monitor-1");
    await page.evaluate((t) => {
      document.documentElement.dataset.theme = t;
    }, theme);
    await page.getByRole("tab", { name: "evaluations" }).click();
    const key = page.getByRole("list", {
      name: "Evidence states in this chart",
    });
    await expect(key).toContainText("Breach: 1");
    await expect(key).toContainText("Measured zero: 1");
    await expect(key).toContainText("No observation: 1");
    await expect(key).toContainText("Partial coverage: 1");
    await page.getByText("Accessible data table").click();
    await expect(page.getByText(/Breach · Expected 80–120/)).toBeVisible();
    const violations = (await new AxeBuilder({ page }).analyze()).violations;
    expect(
      violations.filter((v) =>
        ["serious", "critical"].includes(v.impact ?? ""),
      ),
    ).toEqual([]);
    if (process.env.DATAOBS_SHOTS)
      await page.locator(".monitor-band").screenshot({
        path: `${process.env.DATAOBS_SHOTS}/monitor360-band-${theme}.png`,
      });
  });
}
