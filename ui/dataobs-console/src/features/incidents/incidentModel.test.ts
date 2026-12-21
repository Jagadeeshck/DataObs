import { describe, expect, it } from "vitest";
import { parseLineage } from "../lineage/lineageModel";
import {
  incidentConfidence,
  orderTimeline,
  relatedChanges,
  evidenceStates,
} from "./incidentModel";
const base = {
  data_status: "complete",
  evidence_coverage: "complete",
  missing_inputs: [] as string[],
  latest_evidence: [{}] as unknown[],
};
describe("incidentConfidence", () => {
  it("separates all seven states plus observed with distinct icons and labels", () => {
    const cases = [
      { ...base, latest_evidence: [] },
      { ...base, data_status: "missing" },
      { ...base, data_status: "stale" },
      { ...base, data_status: "unavailable" },
      { ...base, missing_inputs: ["job"] },
      { ...base, data_status: "weird", evidence_coverage: "odd" },
      { ...base, data_status: "error" },
      base,
    ].map(incidentConfidence);
    expect(new Set(cases.map((c) => c.state)).size).toBe(8);
    expect(new Set(cases.map((c) => c.icon)).size).toBe(8);
    expect(new Set(cases.map((c) => c.label)).size).toBe(8);
    expect(Object.keys(evidenceStates)).toHaveLength(7);
  });
  it("never reports unrecognised wording as complete", () => {
    expect(
      incidentConfidence({ ...base, data_status: "x", evidence_coverage: "y" })
        .state,
    ).toBe("unknown");
  });
  it("lists missing inputs for partial evidence", () => {
    expect(
      incidentConfidence({ ...base, missing_inputs: ["a", "b"] }).reason,
    ).toContain("a, b");
  });
});
describe("orderTimeline", () => {
  it("sorts oldest first and keeps invalid timestamps last", () => {
    const e = (id: string, timestamp: string) => ({
      event_id: id,
      event_type: "t",
      timestamp,
      actor: "a",
      summary: id,
    });
    const out = orderTimeline([
      e("bad", "nope"),
      e("b", "2026-01-02T00:00:00Z"),
      e("a", "2026-01-01T00:00:00Z"),
    ]);
    expect(out.map((o) => o.event.event_id)).toEqual(["a", "b", "bad"]);
    expect(out[2].valid).toBe(false);
  });
});
describe("relatedChanges", () => {
  it("keeps only edges with job/run/time, newest first, null confidence stays null", () => {
    const g = parseLineage({
      root: { asset_id: "b" },
      nodes: [
        { id: "a", asset_id: "a" },
        { id: "b", asset_id: "b" },
        { id: "c", asset_id: "c" },
      ],
      edges: [
        {
          edge_id: "e1",
          source_asset_id: "a",
          target_asset_id: "b",
          relationship_type: "direct",
          job_id: "j1",
          observed_at: "2026-01-01T00:00:00Z",
        },
        {
          edge_id: "e2",
          source_asset_id: "b",
          target_asset_id: "c",
          relationship_type: "direct",
          run_id: "r2",
          observed_at: "2026-02-01T00:00:00Z",
        },
        {
          edge_id: "e3",
          source_asset_id: "a",
          target_asset_id: "c",
          relationship_type: "direct",
        },
      ],
      data_status: "available",
    });
    const out = relatedChanges(g.edges);
    expect(out.map((c) => c.id)).toEqual(["e2", "e1"]);
    expect(out[0].confidence).toBeNull();
  });
});
