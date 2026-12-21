import { describe, expect, it } from "vitest";
import { buildStreamTopology, rateEvidence } from "./streamTopologyModel";

const now = Date.parse("2026-11-01T12:00:00Z");
const fresh = "2026-11-01T11:59:00Z";
const ok = <T>(data: T, dataStatus = "complete") => ({
  kind: "ok" as const,
  data,
  dataStatus,
});
const base = {
  topic: "orders",
  now,
  producers: ok([]),
  throughput: ok({
    producer_rate: [{ observed_at: fresh, value: 42 }],
    consumer_rate: [{ observed_at: fresh, value: 0 }],
  }),
};

describe("buildStreamTopology", () => {
  it("keeps measured zero, unknown, stale and error lag distinct on edges", () => {
    const model = buildStreamTopology({
      ...base,
      groups: ok([
        { group_id: "zero", total_lag: 0, observed_at: fresh },
        { group_id: "nolag", total_lag: null, observed_at: fresh },
        { group_id: "old", total_lag: 9, observed_at: "2026-11-01T10:00:00Z" },
        {
          group_id: "risky",
          total_lag: 1204,
          retention_risk: "high",
          observed_at: fresh,
        },
      ]),
    });
    const by = Object.fromEntries(model.edges.map((e) => [e.id, e]));
    expect(by["edge:group:zero"]).toMatchObject({
      state: "measured-zero",
      metric: "lag 0",
    });
    expect(by["edge:group:nolag"]).toMatchObject({
      state: "unknown",
      metric: "lag unknown",
    });
    expect(by["edge:group:old"].state).toBe("stale");
    expect(by["edge:group:risky"]).toMatchObject({
      state: "critical",
      metric: "lag 1,204",
    });
  });

  it("does not judge lag severity when the API gives no risk", () => {
    const model = buildStreamTopology({
      ...base,
      groups: ok([{ group_id: "g", total_lag: 50, observed_at: fresh }]),
    });
    expect(model.edges.find((e) => e.id === "edge:group:g")?.state).toBe(
      "unknown",
    );
  });

  it("marks a partial or unavailable source on every group edge", () => {
    const partial = buildStreamTopology({
      ...base,
      groups: ok(
        [{ group_id: "g", total_lag: 5, observed_at: fresh }],
        "partial",
      ),
    });
    expect(partial.edges.find((e) => e.id === "edge:group:g")?.state).toBe(
      "partial",
    );
  });

  it("shows an error node, not an empty graph, when groups fail", () => {
    const model = buildStreamTopology({
      ...base,
      groups: { kind: "error", message: "boom" },
    });
    const edge = model.edges.find((e) => e.id === "edge:group:unavailable");
    expect(edge).toMatchObject({ state: "error", detail: "boom" });
  });

  it("reports producers as not itemised and never invents a per-producer rate", () => {
    const model = buildStreamTopology({ ...base, groups: ok([]) });
    const node = model.nodes.find((n) => n.id === "producer:aggregate");
    expect(node?.state).toBe("missing");
    expect(
      model.edges.find((e) => e.id === "edge:producer:aggregate"),
    ).toMatchObject({
      metric: "42 rec/s",
      state: "healthy",
    });
    const named = buildStreamTopology({
      ...base,
      groups: ok([]),
      producers: ok([{ id: "checkout", label: "checkout" }]),
    });
    expect(
      named.edges.find((e) => e.id === "edge:producer:checkout")?.state,
    ).toBe("partial");
  });

  it("bounds groups and flags truncation", () => {
    const groups = Array.from({ length: 200 }, (_, i) => ({
      group_id: `g${i}`,
      total_lag: 0,
      observed_at: fresh,
    }));
    const model = buildStreamTopology({ ...base, groups: ok(groups) });
    expect(model.truncated).toBe(true);
    expect(model.nodes.length).toBeLessThan(200);
  });
});

describe("rateEvidence", () => {
  it("separates zero, null, absent and error", () => {
    const at = (value: number | null) =>
      ok({ producer_rate: [{ observed_at: fresh, value }] });
    expect(rateEvidence(at(0), "producer_rate", now).state).toBe(
      "measured-zero",
    );
    expect(rateEvidence(at(null), "producer_rate", now).state).toBe("unknown");
    expect(rateEvidence(ok({}), "producer_rate", now).state).toBe("missing");
    expect(
      rateEvidence({ kind: "error", message: "x" }, "producer_rate", now).state,
    ).toBe("error");
    expect(
      rateEvidence(
        ok({
          producer_rate: [{ observed_at: "2026-11-01T09:00:00Z", value: 3 }],
        }),
        "producer_rate",
        now,
      ).state,
    ).toBe("stale");
  });
});
