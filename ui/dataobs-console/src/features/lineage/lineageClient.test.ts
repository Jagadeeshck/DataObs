import { beforeEach, describe, expect, it, vi } from "vitest";

const instrumentedFetch = vi.fn();
vi.mock("../../observability", () => ({
  instrumentedFetch: (...a: unknown[]) => instrumentedFetch(...a),
}));
vi.mock("../../auth/oidc", () => ({ accessToken: async () => undefined }));

import { fetchLineage } from "./lineageClient";

const query = (environment: string) => ({
  tenant: "tenant-a",
  environment,
  root: "wh:a",
  mode: "dataset" as const,
  column: "",
  direction: "downstream" as const,
  depth: 2,
  includeStale: false,
});

describe("lineage client environment scope", () => {
  beforeEach(() => {
    instrumentedFetch.mockReset();
    instrumentedFetch.mockImplementation(
      async () =>
        new Response(
          JSON.stringify({ root: { asset_id: "wh:a" }, nodes: [], edges: [] }),
          { status: 200 },
        ),
    );
  });

  it.each(["prod", "eu-prod"])(
    "sends X-DataObs-Environment for a principal authorised for several environments (%s)",
    async (environment) => {
      await fetchLineage(query(environment));
      const [url, init] = instrumentedFetch.mock.calls[0];
      expect(String(url)).toContain(`environment=${environment}`);
      expect(init.headers["X-DataObs-Environment"]).toBe(environment);
      expect(init.headers["X-DataObs-Tenant"]).toBe("tenant-a");
    },
  );
});
