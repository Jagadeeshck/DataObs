import { stateTokens, type StateName } from "./tokens";
import type { TimePoint, TimeSeriesModel } from "./types";
/** Point states that need a non-colour cue in addition to the chart marker. */
export type PointState = Extract<
  StateName,
  "measured-zero" | "missing" | "stale" | "unavailable" | "partial" | "unknown"
>;
const availabilityState: Partial<Record<string, PointState>> = {
  missing: "missing",
  stale: "stale",
  unavailable: "unavailable",
  partial: "partial",
  unknown: "unknown",
};
export function pointState(p: TimePoint): PointState | undefined {
  if (p.availability && p.availability !== "available")
    return availabilityState[p.availability];
  if (p.value === null) return "missing";
  if (p.value === 0) return "measured-zero";
  return undefined;
}
const pointStates: readonly PointState[] = [
  "measured-zero",
  "missing",
  "stale",
  "unavailable",
  "partial",
  "unknown",
];
/** Text and icon key for every evidence state present in a chart, so colour is never the only cue. */
export function StateKey({ series }: { series: readonly TimeSeriesModel[] }) {
  const counts = new Map<PointState, number>();
  let breaches = 0;
  let banded = 0;
  series.forEach((s) =>
    s.points.forEach((p) => {
      const st = pointState(p);
      if (st) counts.set(st, (counts.get(st) ?? 0) + 1);
      if (p.breached) breaches += 1;
      if (p.expectedLower != null && p.expectedUpper != null) banded += 1;
    }),
  );
  if (!counts.size && !breaches && !banded) return null;
  return (
    <ul className="viz-state-key" aria-label="Evidence states in this chart">
      {banded > 0 && (
        <li>
          <span aria-hidden="true">▭</span>{" "}
          {`Expected range reported by evaluations: ${banded}`}
        </li>
      )}
      {breaches > 0 && (
        <li className="viz-state-key__breach">
          <span aria-hidden="true">{stateTokens.critical.icon}</span>{" "}
          {`Breach: ${breaches}`}
        </li>
      )}
      {pointStates
        .filter((n) => counts.has(n))
        .map((n) => (
          <li key={n} style={{ color: `var(${stateTokens[n].token})` }}>
            <span aria-hidden="true">{stateTokens[n].icon}</span>{" "}
            {`${stateTokens[n].label}: ${counts.get(n)}`}
          </li>
        ))}
    </ul>
  );
}
