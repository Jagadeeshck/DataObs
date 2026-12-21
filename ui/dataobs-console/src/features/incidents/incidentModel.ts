/** Pure incident investigation model: evidence confidence, timeline ordering and related changes. */
import {
  lineageStates,
  type LineageEdge,
  type LineageState,
} from "../lineage/lineageModel";
export { lineageStates as evidenceStates };
export type EvidenceState = LineageState | "observed";
export interface ConfidenceInput {
  data_status: string;
  evidence_coverage: string;
  missing_inputs: string[];
  latest_evidence: unknown[];
}
export interface Confidence {
  state: EvidenceState;
  label: string;
  icon: string;
  reason: string;
}
const observedCue = {
  icon: "✓",
  label: "Complete",
  reason: "Evidence coverage is complete.",
};
/** Maps incident evidence fields onto the seven distinct states. Unknown wording stays "unknown", never healthy. */
export function incidentConfidence(i: ConfidenceInput): Confidence {
  const status = i.data_status.toLowerCase();
  const coverage = i.evidence_coverage.toLowerCase();
  const pick = (state: LineageState): Confidence => ({
    state,
    ...lineageStates[state],
    reason: lineageStates[state].description,
  });
  if (status === "error") return pick("error");
  if (status === "unavailable") return pick("unavailable");
  if (status === "stale" || coverage === "stale") return pick("stale");
  if (status === "missing" || status === "not_configured")
    return pick("missing");
  if (status === "partial" || coverage === "partial" || i.missing_inputs.length)
    return {
      ...pick("partial"),
      reason: i.missing_inputs.length
        ? `Missing inputs: ${i.missing_inputs.join(", ")}.`
        : lineageStates.partial.description,
    };
  if (coverage === "none" || coverage === "missing") return pick("missing");
  if (coverage === "complete")
    return i.latest_evidence.length
      ? { state: "observed", ...observedCue }
      : {
          ...pick("measured-zero"),
          reason: "Coverage is complete and no evidence items were measured.",
        };
  return pick("unknown");
}
export interface TimelineLike {
  event_id: string;
  event_type: string;
  timestamp: string;
  actor: string;
  summary: string;
}
/** Oldest first. Events with an unparseable timestamp sort last and are flagged, never dropped. */
export function orderTimeline<T extends TimelineLike>(events: T[]) {
  const t = (e: T) => {
    const n = Date.parse(e.timestamp);
    return Number.isNaN(n) ? Infinity : n;
  };
  return [...events]
    .sort((a, b) => t(a) - t(b))
    .map((event) => ({
      event,
      valid: !Number.isNaN(Date.parse(event.timestamp)),
    }));
}
export interface RelatedChange {
  id: string;
  source: string;
  target: string;
  jobId?: string;
  runId?: string;
  observedAt?: string;
  stale: boolean;
  confidence: number | null;
  provider?: string;
}
/** Lineage edges that carry a job, run or observation time are the change evidence. Most recent first. */
export function relatedChanges(edges: readonly LineageEdge[]): RelatedChange[] {
  return edges
    .filter((e) => e.jobId || e.runId || e.observedAt)
    .map((e) => ({
      id: e.id,
      source: e.source,
      target: e.target,
      jobId: e.jobId,
      runId: e.runId,
      observedAt: e.observedAt,
      stale: e.stale,
      confidence: e.confidence,
      provider: e.provider,
    }))
    .sort(
      (a, b) =>
        (Date.parse(b.observedAt ?? "") || 0) -
        (Date.parse(a.observedAt ?? "") || 0),
    );
}
export const confidenceText = (c: number | null) =>
  c === null ? "Confidence unknown" : `${Math.round(c * 100)}% confidence`;
