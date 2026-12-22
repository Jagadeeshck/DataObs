/** @vitest-environment jsdom */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { StateKey } from "../../visualization/StateKey";
import { buildMonitorChart, intervalMs, isStale } from "./monitorSeries";
const obs = (at: string, value: number | null, missing = false) => ({
  execution_id: "e",
  monitor_id: "m",
  observed_at: at,
  value,
  missing_data: missing,
  provider: "p",
  source_evidence_refs: [],
  collection_duration_ms: 1,
});
const ev = (
  at: string,
  value: number | null,
  extra: Record<string, unknown> = {},
) => ({
  evaluation_id: `ev-${at}`,
  evaluated_at: at,
  observation: obs(at, value, value === null),
  confidence: 1,
  cold_start_state: "ready",
  missing_inputs: [],
  exclusion_reasons: [],
  breached: false,
  ...extra,
});
describe("monitor chart model", () => {
  it("keeps measured zero, missing, partial and breach distinct and never invents a range", () => {
    const chart = buildMonitorChart(
      "evaluations",
      [
        ev("2026-01-01T00:03:00Z", 0),
        ev("2026-01-01T00:00:00Z", 10, {
          expected_minimum: 5,
          expected_maximum: 9,
          breached: true,
        }),
        ev("2026-01-01T00:01:00Z", null),
        ev("2026-01-01T00:02:00Z", 4, { missing_inputs: ["x"] }),
      ],
      "t",
    )!;
    const p = chart.series.points;
    expect(p.map((x) => x.time)).toEqual([...p.map((x) => x.time)].sort());
    expect(p[0]).toMatchObject({
      value: 10,
      expectedLower: 5,
      expectedUpper: 9,
      breached: true,
    });
    expect(p[1]).toMatchObject({ value: null, availability: "missing" });
    expect(p[2]).toMatchObject({ value: 4, availability: "partial" });
    expect(p[3].value).toBe(0);
    expect(p[3].availability).toBeUndefined();
    expect(p[3].expectedLower).toBeUndefined();
  });
  it("ignores a one-sided range and observation rows carry none", () => {
    const one = buildMonitorChart(
      "evaluations",
      [ev("2026-01-01T00:00:00Z", 1, { expected_minimum: 0 })],
      "t",
    )!;
    expect(one.series.points[0].expectedLower).toBeUndefined();
    const o = buildMonitorChart(
      "observations",
      [obs("2026-01-01T00:00:00Z", 1)],
      "t",
    )!;
    expect(o.series.points[0].expectedUpper).toBeUndefined();
  });
  it("returns nothing for the wrong item shape", () => {
    expect(buildMonitorChart("evaluations", [{ id: 1 }], "t")).toBeUndefined();
  });
  it("makes no staleness claim for unknown intervals", () => {
    expect(intervalMs("5m")).toBe(300_000);
    expect(isStale(0, "0 */5 * * *", 10 ** 12)).toBe(false);
    expect(isStale(0, "5m", 10 * 60_000)).toBe(false);
    expect(isStale(0, "5m", 10 * 60_000 + 1)).toBe(true);
  });
});
describe("StateKey", () => {
  it("lists states with text cues and a table row for breach", () => {
    const chart = buildMonitorChart(
      "evaluations",
      [
        ev("2026-01-01T00:00:00Z", 10, {
          expected_minimum: 5,
          expected_maximum: 9,
          breached: true,
        }),
        ev("2026-01-01T00:01:00Z", 0),
        ev("2026-01-01T00:02:00Z", null),
      ],
      "Observed value vs expected range",
    )!;
    render(<StateKey series={[chart.series]} />);
    const key = screen.getByLabelText("Evidence states in this chart");
    expect(key.textContent).toContain("Breach: 1");
    expect(key.textContent).toContain("Measured zero: 1");
    expect(key.textContent).toContain("No observation: 1");
    expect(key.textContent).toContain("Expected range");
  });
});
