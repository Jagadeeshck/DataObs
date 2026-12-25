import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, request, test } from "@playwright/test";

// Live-stack check, no mocks. For each Console route it saves a screenshot and records whether the page rendered
// content. The Python verifier combines this with API evidence; an empty page is a finding, never a pass.
const outDir =
  process.env.DEMO_SCREENSHOT_DIR ?? "test-results/demo-screenshots";
const apiUrl = process.env.DATAOBS_API_URL ?? "http://127.0.0.1:8080";

const staticRoutes = [
  "/",
  "/pathways",
  "/jobs",
  "/lineage",
  "/quality",
  "/quality/monitors",
  "/incidents",
  "/administration/platform",
  "/administration/system",
];
// Lineage explorer with a root selected: the harness's own `orders` table and the topic its ingest job writes.
const lineageKey = "/lineage?root=demo-asset";
const lineageRoot = "postgres://postgres:5432:orders";
const lineageDownstream =
  "kafka://kafka-1:9092,kafka-2:9092,kafka-3:9092:orders.raw";
const templates: Record<string, { list: string; keys: string[] }> = {
  "/pathways/{pathway_id}": {
    list: "/api/v1/pathways",
    keys: ["pathway_id", "id"],
  },
  "/jobs/{job_id}": { list: "/api/v1/jobs", keys: ["job_id", "id"] },
  "/runs/{run_id}": { list: "/api/v1/runs", keys: ["run_id", "id"] },
  "/streams/topics/{stream_id}": {
    list: "/api/v1/streams",
    keys: ["stream_id", "id"],
  },
  "/streams/consumer-groups/{group_id}": { list: "", keys: [] },
  "/streams/clusters/{cluster_id}": { list: "", keys: [] },
};
const fixed: Record<string, string> = {
  "{group_id}": "orders-enricher",
  "{cluster_id}": "demo-kafka",
};

type RouteResult = {
  ok: boolean;
  reason: string;
  northstar: boolean;
  screenshot: string;
  url: string;
};

async function discover(template: string): Promise<string | null> {
  const spec = templates[template];
  for (const [token, value] of Object.entries(fixed)) {
    if (template.includes(token)) return template.replace(token, value);
  }
  const ctx = await request.newContext({ baseURL: apiUrl });
  try {
    const resp = await ctx
      .get(spec.list, { timeout: 30_000 })
      .catch(() => null);
    if (!resp) return null;
    if (!resp.ok()) return null;
    const body = await resp.json();
    const items: unknown[] = Array.isArray(body)
      ? body
      : ((Object.values(body).find(Array.isArray) as unknown[]) ?? []);
    for (const item of items) {
      for (const key of spec.keys) {
        const value = (item as Record<string, unknown>)?.[key];
        if (typeof value === "string" && value)
          return template.replace(/\{.*\}/, encodeURIComponent(value));
      }
    }
    return null;
  } finally {
    await ctx.dispose();
  }
}

test("console routes render demo evidence and never leak the decoy tenant", async ({
  page,
}) => {
  // Each route has its own navigation bound; the whole walk gets enough time for every route on a loaded runner.
  test.setTimeout(20 * 60_000);
  mkdirSync(outDir, { recursive: true });
  const results: Record<string, RouteResult> = {};
  try {
    const targets: [string, string | null][] = [
      ...staticRoutes.map((r): [string, string | null] => [r, r]),
      [lineageKey, `/lineage?root=${encodeURIComponent(lineageRoot)}`],
      ...(await Promise.all(
        Object.keys(templates).map(
          async (t): Promise<[string, string | null]> => [t, await discover(t)],
        ),
      )),
    ];
    for (const [key, url] of targets) {
      const shot = `${key.replace(/[^a-z0-9]+/gi, "_").replace(/^_|_$/g, "") || "root"}.png`;
      if (!url) {
        results[key] = {
          ok: false,
          reason: "no id discoverable from API list endpoint",
          northstar: false,
          screenshot: "",
          url: "",
        };
        continue;
      }
      // The Console polls, so "networkidle" may never fire; wait for load, then let data requests settle briefly.
      let resp: Awaited<ReturnType<typeof page.goto>> = null;
      try {
        resp = await page.goto(url, { waitUntil: "load", timeout: 60_000 });
        await page
          .waitForLoadState("networkidle", { timeout: 15_000 })
          .catch(() => undefined);
        if (key === lineageKey)
          await page
            .getByRole("cell", { name: lineageDownstream })
            .first()
            .waitFor({ timeout: 30_000 })
            .catch(() => undefined);
      } catch (err) {
        await page
          .screenshot({ path: join(outDir, shot), fullPage: true })
          .catch(() => undefined);
        results[key] = {
          ok: false,
          reason: `navigation failed: ${String(err).slice(0, 160)}`,
          northstar: false,
          screenshot: shot,
          url,
        };
        continue;
      }
      const text = (await page.locator("body").innerText()).trim();
      await page.screenshot({ path: join(outDir, shot), fullPage: true });
      const errored =
        /something went wrong|failed to load|unexpected error|not found/i.test(
          text,
        );
      // The explorer form alone is over 200 characters, so the rooted view must also show the downstream asset.
      const noEvidence =
        key === lineageKey && !text.includes(lineageDownstream);
      const ok =
        (resp?.ok() ?? false) && text.length > 200 && !errored && !noEvidence;
      results[key] = {
        ok,
        reason: ok
          ? "rendered content"
          : errored
            ? "error state shown"
            : noEvidence
              ? "lineage for the selected root does not show the downstream asset"
              : "empty or minimal page",
        northstar: /northstar/i.test(text),
        screenshot: shot,
        url,
      };
    }
  } finally {
    // Write whatever was collected, even if a later route threw, so the verifier never loses earlier evidence.
    writeFileSync(
      join(outDir, "console-results.json"),
      JSON.stringify(results, null, 2),
    );
  }
  expect(Object.keys(results).length).toBeGreaterThan(0);
});
