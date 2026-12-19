import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { mockCriticalJourneys } from "./fixtures/release";

const seriousOrCritical = async (page: Page) =>
  (await new AxeBuilder({ page }).analyze()).violations.filter((v) =>
    ["serious", "critical"].includes(v.impact ?? ""),
  );
const shots = process.env.LINEAGE_SHOT_DIR;
const shot = async (page: Page, name: string) => {
  if (shots)
    await page.screenshot({
      path: `${shots}/track1-${name}.png`,
      fullPage: false,
    });
};

const edge = (
  id: string,
  s: string,
  t: string,
  extra: Record<string, unknown> = {},
) => ({
  edge_id: id,
  source_asset_id: s,
  target_asset_id: t,
  level: "dataset",
  relationship_type: "direct",
  confidence: 0.95,
  evidence_refs: [`openlineage:${id}`],
  job_id: "orders.daily",
  run_id: "run-orders-1",
  observed_at: "2026-10-31T10:00:00Z",
  source_provider: "openlineage",
  stale: false,
  ...extra,
});
const populated = {
  request_id: "req-lineage-1",
  root: { asset_id: "warehouse.orders", column: null },
  direction: "both",
  nodes: [
    { id: "warehouse.orders", asset_id: "warehouse.orders", depth: 0 },
    { id: "raw.orders", asset_id: "raw.orders", depth: 1 },
    { id: "raw.customers", asset_id: "raw.customers", depth: 1 },
    { id: "source.crm", asset_id: "source.crm", depth: 2 },
    { id: "mart.revenue", asset_id: "mart.revenue", depth: 1 },
    { id: "mart.churn", asset_id: "mart.churn", depth: 1 },
    { id: "dash.exec", asset_id: "dash.exec", depth: 2 },
  ],
  edges: [
    edge("e1", "raw.orders", "warehouse.orders"),
    edge("e2", "raw.customers", "warehouse.orders", {
      relationship_type: "inferred",
      confidence: 0.62,
    }),
    edge("e3", "source.crm", "raw.customers"),
    edge("e4", "warehouse.orders", "mart.revenue"),
    edge("e5", "warehouse.orders", "mart.churn", {
      relationship_type: "unknown",
      confidence: 0.4,
      evidence_refs: [],
    }),
    edge("e6", "mart.revenue", "dash.exec", { stale: true }),
  ],
  paths: [],
  cycles: [],
  truncated: false,
  truncation: { occurred: false, limits: { depth: 3, nodes: 200, edges: 500 } },
  data_status: "available",
  confidence: 0.4,
  warnings: [],
  evidence_references: [],
  observed_at: "2026-10-31T10:05:00Z",
};

async function mockLineage(page: Page, body: unknown, status = 200) {
  await page.route("**/api/v1/lineage/assets/**", (route) =>
    route.fulfill({
      status,
      contentType: "application/json",
      body: JSON.stringify(body),
    }),
  );
}
const open = async (page: Page, root = "warehouse.orders") => {
  await page.goto(`/lineage?root=${encodeURIComponent(root)}&depth=3&stale=1`);
  await expect(
    page.getByRole("heading", { name: "Lineage Explorer" }),
  ).toBeVisible();
};

test.describe("Lineage graph explorer", () => {
  test.beforeEach(async ({ page }) => mockCriticalJourneys(page));

  test("renders a populated graph with evidence, equivalent table and no serious a11y violations", async ({
    page,
  }) => {
    await mockLineage(page, populated);
    await open(page);
    await expect(page.getByTestId("lineage-canvas")).toBeAttached();
    await expect(page.getByText("7 / 200 nodes")).toBeVisible();
    await expect(page.getByText("6 / 500 edges")).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "Accessible graph alternative" }),
    ).toBeVisible();
    await expect(page.getByRole("table")).toContainText("raw.customers");
    await page.getByRole("button", { name: /Inferred \(inferred\)/ }).click();
    const panel = page.getByRole("complementary", { name: "Lineage evidence" });
    await expect(panel).toContainText("62%");
    await expect(panel).toContainText("openlineage:e2");
    await expect(panel).toContainText("run-orders-1");
    await expect(page.getByTestId("lineage-stale-count")).toContainText(
      "1 of 6 edges",
    );
    await shot(page, "lineage-populated");
    expect(await seriousOrCritical(page)).toEqual([]);
  });

  test("keyboard traversal selects nodes and shows impact counts", async ({
    page,
  }) => {
    await mockLineage(page, populated);
    await open(page);
    const list = page.getByRole("list", { name: "Lineage nodes by layer" });
    await list.getByRole("button", { name: /^warehouse\.orders/ }).focus();
    await page.keyboard.press("ArrowRight");
    const panel = page.getByRole("complementary", { name: "Lineage evidence" });
    await expect(panel).toContainText(/mart\.(revenue|churn)/);
    await page.keyboard.press("ArrowLeft");
    await expect(panel).toContainText("warehouse.orders");
    await expect(panel).toContainText("Upstream assets");
    await expect(panel).toContainText("3");
    await page.keyboard.press("Home");
    await expect(list.getByRole("button").first()).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await shot(page, "lineage-keyboard-selection");
  });

  test("shows an explicit partial notice when the bounded graph is truncated", async ({
    page,
  }) => {
    await mockLineage(page, {
      ...populated,
      truncated: true,
      truncation: {
        occurred: true,
        limits: { depth: 3, nodes: 200, edges: 500 },
      },
      data_status: "partial",
      warnings: [
        "bounded graph is partial; do not interpret it as a complete blast radius",
      ],
    });
    await open(page);
    await expect(
      page
        .getByRole("status")
        .filter({ hasText: "does not represent the complete blast radius" }),
    ).toBeVisible();
    await shot(page, "lineage-partial");
    expect(await seriousOrCritical(page)).toEqual([]);
  });

  test("renders a clipped >200 node graph with no dangling edges and a partial notice", async ({
    page,
  }) => {
    const nodes = Array.from({ length: 230 }, (_, i) => ({
      id: `n${i}`,
      asset_id: `n${i}`,
      depth: i === 0 ? 0 : 1,
    }));
    await mockLineage(page, {
      ...populated,
      root: { asset_id: "n0", column: null },
      nodes,
      edges: [edge("in", "n0", "n1"), edge("out", "n0", "n229")],
    });
    await open(page, "n0");
    await expect(page.getByText("200 / 200 nodes")).toBeVisible();
    await expect(page.getByText("1 / 500 edges")).toBeVisible();
    await expect(
      page
        .getByRole("status")
        .filter({ hasText: "does not represent the complete blast radius" }),
    ).toBeVisible();
    await expect(page.getByTestId("lineage-canvas")).toBeAttached();
    expect(await seriousOrCritical(page)).toEqual([]);
  });
  test("keeps missing, unavailable and error states distinct and accessible", async ({
    page,
  }) => {
    await mockLineage(page, {
      ...populated,
      nodes: [populated.nodes[0]],
      edges: [],
      data_status: "missing",
    });
    await open(page);
    await expect(page.getByText(/not a measured zero/)).toBeVisible();
    await shot(page, "lineage-missing");
    expect(await seriousOrCritical(page)).toEqual([]);

    await page.unroute("**/api/v1/lineage/assets/**");
    await mockLineage(page, { error: { message: "down" } }, 503);
    await open(page);
    await expect(
      page.getByText("Unavailable", { exact: true }).first(),
    ).toBeVisible();
    await shot(page, "lineage-unavailable");

    await page.unroute("**/api/v1/lineage/assets/**");
    await mockLineage(page, { error: { message: "boom" } }, 500);
    await open(page);
    await expect(page.getByRole("alert")).toContainText("Error");
    await shot(page, "lineage-error");
    expect(await seriousOrCritical(page)).toEqual([]);
  });
});
