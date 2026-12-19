import { describe, expect, it } from "vitest";
import {
  classifyGraph,
  staleEdgeCount,
  computeRanks,
  edgeVisual,
  impactPaths,
  layeredPositions,
  LINEAGE_LIMITS,
  lineageStates,
  parseLineage,
} from "./lineageModel";

const edge = (id: string, s: string, t: string, extra = {}) => ({
  edge_id: id,
  source_asset_id: s,
  target_asset_id: t,
  relationship_type: "direct",
  confidence: 0.9,
  evidence_refs: ["ev-1"],
  stale: false,
  ...extra,
});
const body = (edges: unknown[], extra = {}) => ({
  root: { asset_id: "b" },
  direction: "both",
  nodes: [
    { id: "a", asset_id: "a", depth: 1 },
    { id: "b", asset_id: "b", depth: 0 },
    { id: "c", asset_id: "c", depth: 1 },
    { id: "d", asset_id: "d", depth: 2 },
  ],
  edges,
  truncated: false,
  truncation: { occurred: false, limits: { depth: 3, nodes: 200, edges: 500 } },
  data_status: "available",
  warnings: [],
  cycles: [],
  ...extra,
});
const chain = [
  edge("e1", "a", "b"),
  edge("e2", "b", "c"),
  edge("e3", "c", "d"),
];

describe("lineage model", () => {
  it("layers upstream left (negative) and downstream right (positive)", () => {
    const data = parseLineage(body(chain));
    const ranks = computeRanks(data);
    expect([
      ranks.get("a"),
      ranks.get("b"),
      ranks.get("c"),
      ranks.get("d"),
    ]).toEqual([-1, 0, 1, 2]);
    const pos = layeredPositions(data);
    expect(pos.get("a")!.x).toBeLessThan(pos.get("b")!.x);
    expect(pos.get("c")!.x).toBeLessThan(pos.get("d")!.x);
  });

  it("highlights upstream and downstream impact of a selected node", () => {
    const { edges } = parseLineage(body(chain));
    const p = impactPaths(edges, "c");
    expect([...p.upstream].sort()).toEqual(["a", "b"]);
    expect([...p.downstream]).toEqual(["d"]);
    expect([...p.edges].sort()).toEqual(["e1", "e2", "e3"]);
  });

  it("terminates on cycles", () => {
    const { edges } = parseLineage(body([...chain, edge("e4", "d", "a")]));
    expect(impactPaths(edges, "b").downstream.size).toBe(3);
  });

  it("separates observed, inferred, unknown and stale edges", () => {
    const d = parseLineage(
      body([
        edge("o", "a", "b"),
        edge("i", "a", "b", { relationship_type: "inferred" }),
        edge("u", "a", "b", { relationship_type: "weird" }),
        edge("s", "a", "b", { stale: true }),
      ]),
    );
    expect(d.edges.map(edgeVisual)).toEqual([
      "observed",
      "inferred",
      "unknown",
      "stale",
    ]);
  });

  it("classifies the evidence states distinctly", () => {
    const c = (b: object) => classifyGraph(parseLineage(b));
    expect(c(body(chain))).toBe("observed");
    expect(c(body([], { data_status: "available" }))).toBe("measured-zero");
    expect(c(body([], { data_status: "missing" }))).toBe("missing");
    expect(c(body(chain, { data_status: "unavailable" }))).toBe("unavailable");
    expect(c(body(chain, { truncated: true, data_status: "partial" }))).toBe(
      "partial",
    );
    expect(c(body([edge("s", "a", "b", { stale: true })]))).toBe("stale");
    expect(c(body(chain, { data_status: undefined }))).toBe("unknown");
  });

  it("gives every state a distinct icon and label", () => {
    const s = Object.values(lineageStates);
    expect(s).toHaveLength(7);
    expect(new Set(s.map((x) => x.icon)).size).toBe(7);
    expect(new Set(s.map((x) => x.label)).size).toBe(7);
  });

  it("enforces the 200 node / 500 edge bounds and reports truncation", () => {
    const nodes = Array.from({ length: 250 }, (_, i) => ({
      id: `n${i}`,
      asset_id: `n${i}`,
      depth: 1,
    }));
    const edges = Array.from({ length: 600 }, (_, i) =>
      edge(`x${i}`, "n0", `n${(i % 249) + 1}`),
    );
    const d = parseLineage(body(edges, { nodes }));
    expect(d.nodes.length).toBeLessThanOrEqual(LINEAGE_LIMITS.nodes);
    expect(d.edges.length).toBeLessThanOrEqual(LINEAGE_LIMITS.edges);
    const kept = new Set(d.nodes.map((n) => n.id));
    expect(d.edges.every((e) => kept.has(e.source) && kept.has(e.target))).toBe(
      true,
    );
    expect(d.truncated).toBe(true);
    expect(classifyGraph(d)).toBe("partial");
  });

  it("drops edges whose endpoints were clipped and flags truncation", () => {
    const nodes = Array.from({ length: 205 }, (_, i) => ({
      id: `n${i}`,
      asset_id: `n${i}`,
      depth: i === 0 ? 0 : 1,
    }));
    const d = parseLineage({
      ...body([edge("in", "n0", "n1"), edge("out", "n0", "n204")], { nodes }),
      root: { asset_id: "n0" },
    });
    expect(d.nodes).toHaveLength(LINEAGE_LIMITS.nodes);
    expect(d.edges.map((e) => e.id)).toEqual(["in"]);
    expect(d.truncated).toBe(true);
  });

  it("counts stale edges in a mixed graph", () => {
    const d = parseLineage(
      body([edge("f", "a", "b"), edge("s", "b", "c", { stale: true })]),
    );
    expect(staleEdgeCount(d)).toBe(1);
    expect(classifyGraph(d)).toBe("observed");
  });

  it("keeps unsupplied confidence distinct from zero", () => {
    const d = parseLineage(
      body([
        edge("z", "a", "b", { confidence: 0 }),
        edge("n", "a", "b", { confidence: undefined }),
      ]),
    );
    expect(d.edges.map((e) => e.confidence)).toEqual([0, null]);
  });
});
