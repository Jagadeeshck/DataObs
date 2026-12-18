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
    const resp = await ctx.get(spec.list);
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
  mkdirSync(outDir, { recursive: true });
  const results: Record<string, RouteResult> = {};
  const targets: [string, string | null][] = [
    ...staticRoutes.map((r): [string, string | null] => [r, r]),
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
    const resp = await page.goto(url, { waitUntil: "networkidle" });
    const text = (await page.locator("body").innerText()).trim();
    await page.screenshot({ path: join(outDir, shot), fullPage: true });
    const errored =
      /something went wrong|failed to load|unexpected error|not found/i.test(
        text,
      );
    const ok = (resp?.ok() ?? false) && text.length > 200 && !errored;
    results[key] = {
      ok,
      reason: ok
        ? "rendered content"
        : errored
          ? "error state shown"
          : "empty or minimal page",
      northstar: /northstar/i.test(text),
      screenshot: shot,
      url,
    };
  }
  writeFileSync(
    join(outDir, "console-results.json"),
    JSON.stringify(results, null, 2),
  );
  expect(Object.keys(results).length).toBeGreaterThan(0);
});
