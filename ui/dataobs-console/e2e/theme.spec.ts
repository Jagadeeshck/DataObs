import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { mockReleaseAuth } from "./fixtures/release";
const key = "dataobs.console.preferences.v1";
const status = {
  complete: false,
  warnings: ["Cost evidence is not configured"],
  sources: ["pathways"],
  observed_at: "2026-08-01T00:00:00Z",
  missing_inputs: ["finops"],
};
async function mockConsole(page: Page) {
  await mockReleaseAuth(page, ["console:read", "integrations:read"]);
  await page.route("**/api/v1/command-center?**", (route) =>
    route.fulfill({
      json: {
        overall_health: "unknown",
        pillars: ["platform", "data_pipeline", "data"].map((id) => ({
          id,
          name: id,
          health: "unknown",
          metric: "Unknown",
        })),
        priority_items: [],
        recent_changes: [],
        data_status: status,
      },
    }),
  );
  await page.route("**/api/v1/topology?**", (route) =>
    route.fulfill({
      json: {
        nodes: [
          { id: "dataset", name: "orders", type: "dataset", health: "unknown" },
        ],
        edges: [],
        truncated: true,
        data_status: status,
      },
    }),
  );
  await page.route("**/api/v1/integrations/metadata?**", (route) =>
    route.fulfill({ json: { items: [] } }),
  );
}
test.beforeEach(async ({ page }) => mockConsole(page));
for (const theme of ["dark", "light"] as const) {
  test(`${theme} theme has no axe violations (including 4.5:1 contrast)`, async ({
    page,
  }) => {
    await page.addInitScript(
      ([k, t]) => localStorage.setItem(k, JSON.stringify({ theme: t })),
      [key, theme],
    );
    await page.goto("/");
    await expect(
      page.getByRole("heading", { name: "Command Center" }),
    ).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    await page.goto("/flow");
    await page.getByRole("button", { name: /Accessible list/ }).click();
    await expect(page.getByRole("cell", { name: "orders" })).toBeVisible();
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
    await page.goto("/integrations");
    await expect(
      page.getByText(/No supported integration metadata/),
    ).toBeVisible();
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  });
}
test("theme toggle switches, persists in the preferences key and keeps other fields", async ({
  page,
}) => {
  await page.addInitScript(
    ([k]) => {
      if (!localStorage.getItem(k))
        localStorage.setItem(k, JSON.stringify({ density: "compact" }));
    },
    [key],
  );
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator("html")).toHaveAttribute("data-density", "compact");
  await page.getByRole("button", { name: "Switch to light theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  expect(
    await page.evaluate(
      (k) => JSON.parse(localStorage.getItem(k) ?? "{}"),
      key,
    ),
  ).toMatchObject({ theme: "light", density: "compact" });
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await expect(
    page.getByRole("button", { name: "Switch to dark theme" }),
  ).toBeVisible();
});
test.describe("prefers-color-scheme default", () => {
  test.use({ colorScheme: "light" });
  test("follows the OS when nothing is stored", async ({ page }) => {
    await page.goto("/");
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  });
});
