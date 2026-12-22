import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { mockReleaseAuth } from "./fixtures/release";

const key = "dataobs.console.preferences.v1";
const observed = new Date(Date.now() - 60_000).toISOString();
const envelope = (data: unknown, data_status = "complete") => ({
  data,
  data_status,
  warnings: [],
  missing_inputs: [],
  observed_at: observed,
  source_coverage: ["kafka_observer"],
});
const samples = (value: number | null) => [
  { observed_at: new Date(Date.now() - 120_000).toISOString(), value },
  { observed_at: observed, value },
];
const groups = [
  { group_id: "billing", total_lag: 0, observed_at: observed, state: "Stable" },
  {
    group_id: "search-indexer",
    total_lag: 1204,
    retention_risk: "high",
    observed_at: observed,
    state: "Stable",
  },
  {
    group_id: "fraud-scoring",
    total_lag: null,
    observed_at: observed,
    state: "Rebalancing",
  },
  {
    group_id: "audit-archive",
    total_lag: 87,
    observed_at: "2020-01-01T00:00:00Z",
    state: "Stable",
  },
];

async function mockTopic(page: Page) {
  await mockReleaseAuth(page, ["console:read", "streams:read"]);
  const body = (name: string) =>
    name === "consumer-groups"
      ? envelope(groups)
      : name === "throughput"
        ? envelope({ producer_rate: samples(420), consumer_rate: samples(0) })
        : name === "applications"
          ? envelope([
              { role: "producer", client_id: "checkout-service" },
              { role: "producer", client_id: "mobile-gateway" },
              { role: "consumer", client_id: "billing" },
            ])
          : envelope({}, "partial");
  await page.route("**/api/v1/streams/orders.events/*?**", (route) => {
    const name = new URL(route.request().url()).pathname.split("/").pop() ?? "";
    return route.fulfill({ json: body(name) });
  });
}

for (const theme of ["dark", "light"] as const) {
  test(`streams topology (${theme}): graph, table alternative, states, axe`, async ({
    page,
  }) => {
    await mockTopic(page);
    await page.addInitScript(
      ([k, t]) => localStorage.setItem(k, JSON.stringify({ theme: t })),
      [key, theme],
    );
    await page.goto("/streams/topics/orders.events?tab=pathways");
    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
    await expect(
      page.getByRole("heading", {
        name: "Producers, topic and consumer groups",
      }),
    ).toBeVisible();
    const table = page.getByRole("table", {
      name: /Accessible relationship table/,
    });
    await expect(table.getByRole("cell", { name: "lag 0" })).toBeVisible();
    await expect(table.getByRole("cell", { name: "lag 1,204" })).toBeVisible();
    await expect(
      table.getByRole("cell", { name: "lag unknown" }),
    ).toBeVisible();
    await expect(
      table.getByRole("cell", { name: "◷ Stale" }).first(),
    ).toBeVisible();
    await expect(
      table.getByRole("cell", { name: "0 Measured zero" }).first(),
    ).toBeVisible();
    await expect(
      page.locator(".viz-topology__canvas canvas").first(),
    ).toBeAttached();
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    if (process.env.DATAOBS_SHOT_DIR)
      await page.screenshot({
        path: `${process.env.DATAOBS_SHOT_DIR}/streams-topology-${theme}.png`,
        fullPage: true,
      });
  });
}
