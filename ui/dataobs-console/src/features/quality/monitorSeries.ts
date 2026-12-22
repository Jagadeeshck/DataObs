import { visualizationLimits } from "../../visualization/tokens";
import type { TimePoint, TimeSeriesModel } from "../../visualization/types";
import type { Evaluation, Observation } from "../../api/quality";
const unitMs: Record<string, number> = {
  s: 1_000,
  m: 60_000,
  h: 3_600_000,
  d: 86_400_000,
};
/** Parses simple intervals such as "5m" or "1h"; returns undefined when the format is not understood. */
export function intervalMs(interval: string | undefined): number | undefined {
  const m = /^\s*(\d+)\s*([smhd])\s*$/i.exec(interval ?? "");
  return m ? Number(m[1]) * unitMs[m[2].toLowerCase()] : undefined;
}
const isNum = (v: unknown): v is number =>
  typeof v === "number" && Number.isFinite(v);
const time = (iso: string | undefined) => (iso ? Date.parse(iso) : NaN);
export function isEvaluation(x: unknown): x is Evaluation {
  const e = x as Partial<Evaluation> | null;
  return !!e && typeof e === "object" && typeof e.observation === "object";
}
export function isObservation(x: unknown): x is Observation {
  const o = x as Partial<Observation> | null;
  return !!o && typeof o === "object" && typeof o.observed_at === "string";
}
function toPoint(
  observation: Observation | undefined,
  evaluation?: Evaluation,
): TimePoint | undefined {
  const t = time(observation?.observed_at ?? evaluation?.evaluated_at);
  if (!Number.isFinite(t) || !observation) return undefined;
  const missing =
    observation.missing_data === true || !isNum(observation.value);
  const partial = (evaluation?.missing_inputs?.length ?? 0) > 0;
  const lower = evaluation?.expected_minimum;
  const upper = evaluation?.expected_maximum;
  const bounded = isNum(lower) && isNum(upper) && lower <= upper;
  return {
    time: t,
    value: missing ? null : observation.value,
    kind: "measured",
    availability: missing ? "missing" : partial ? "partial" : undefined,
    // Bounds exist only when the evaluation reported both; nothing is inferred.
    ...(bounded ? { expectedLower: lower, expectedUpper: upper } : {}),
    ...(evaluation ? { breached: evaluation.breached === true } : {}),
  };
}
export interface MonitorChart {
  series: TimeSeriesModel;
  truncated: boolean;
  latestTime: number | undefined;
}
/** Builds a chart model from section items. Evaluations carry the expected range; observations never do. */
export function buildMonitorChart(
  section: "observations" | "evaluations",
  items: readonly unknown[],
  label: string,
): MonitorChart | undefined {
  const points = items
    .map((x) =>
      section === "evaluations"
        ? isEvaluation(x)
          ? toPoint(x.observation, x)
          : undefined
        : isObservation(x)
          ? toPoint(x)
          : undefined,
    )
    .filter((p): p is TimePoint => p !== undefined)
    .sort((a, b) => a.time - b.time);
  if (!points.length) return undefined;
  const limit = visualizationLimits.timeSeriesPointsPerSeries;
  const truncated = points.length > limit;
  const kept = truncated ? points.slice(-limit) : points;
  return {
    series: { id: `monitor-${section}`, label, unit: "count", points: kept },
    truncated,
    latestTime: kept[kept.length - 1].time,
  };
}
/** Stale only when the latest evidence is older than two schedule intervals; unknown schedules make no claim. */
export function isStale(
  latest: number | undefined,
  interval: string | undefined,
  now = Date.now(),
): boolean {
  const ms = intervalMs(interval);
  return latest !== undefined && ms !== undefined && now - latest > 2 * ms;
}
