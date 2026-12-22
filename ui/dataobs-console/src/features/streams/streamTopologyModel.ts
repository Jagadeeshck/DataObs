import type {
  ConsumerGroup,
  MetricSample,
  ThroughputSeries,
} from "../../api/client";
import type {
  StateName,
  TopologyEdge,
  TopologyNode,
} from "../../visualization";

/** A source that was requested for the topology and what came back. */
export type Section<T> =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "ok"; data: T; dataStatus?: string; observedAt?: string };

export interface ProducerApplication {
  id: string;
  label: string;
}

export interface TopologyInput {
  topic: string;
  groups: Section<ConsumerGroup[]>;
  throughput: Section<ThroughputSeries>;
  producers: Section<ProducerApplication[]>;
  now: number;
  staleAfterMs?: number;
}

export interface TopologyModel {
  nodes: TopologyNode[];
  edges: TopologyEdge[];
  truncated: boolean;
  /** Aggregate topic rates. Per-producer and per-group throughput are not in the API contract. */
  producerRate: { state: StateName; text: string };
  consumerRate: { state: StateName; text: string };
  notes: string[];
}

export const MAX_GROUPS = 150;
export const MAX_PRODUCERS = 40;
const DEFAULT_STALE_MS = 15 * 60 * 1000;

const number = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });

/** Map an API data_status to a non-ok evidence state, or undefined when the data is usable. */
export function statusState(status?: string): StateName | undefined {
  switch (status) {
    case "stale":
      return "stale";
    case "partial":
      return "partial";
    case "unavailable":
      return "unavailable";
    case "not_configured":
      return "missing";
    case "unknown":
      return "unknown";
    default:
      return undefined;
  }
}

function isStale(observedAt: string | undefined, now: number, after: number) {
  if (!observedAt) return false;
  const t = Date.parse(observedAt);
  return Number.isFinite(t) && now - t > after;
}

/** Latest sample. A null value is Unknown, never zero. */
function latest(samples?: MetricSample[]) {
  if (!samples || samples.length === 0) return undefined;
  return [...samples].sort((a, b) =>
    a.observed_at < b.observed_at ? 1 : -1,
  )[0];
}

export function rateEvidence(
  section: Section<ThroughputSeries>,
  key: "producer_rate" | "consumer_rate",
  now: number,
  staleAfter = DEFAULT_STALE_MS,
): { state: StateName; text: string } {
  if (section.kind === "loading") return { state: "unknown", text: "Loading" };
  if (section.kind === "error")
    return { state: "error", text: "Could not load" };
  const sample = latest(section.data?.[key]);
  if (!sample) return { state: "missing", text: "No samples" };
  if (sample.value === null || sample.value === undefined)
    return { state: "unknown", text: "Unknown" };
  const text = `${number.format(sample.value)} rec/s`;
  const bad = statusState(section.dataStatus);
  if (bad && bad !== "partial" && bad !== "stale") return { state: bad, text };
  if (isStale(sample.observed_at, now, staleAfter) || bad === "stale")
    return { state: "stale", text };
  if (bad === "partial") return { state: "partial", text };
  return { state: sample.value === 0 ? "measured-zero" : "healthy", text };
}

/** Severity colour comes from the API's retention_risk only; lag size alone is never judged. */
function riskState(risk?: string): StateName | undefined {
  const r = risk?.toLowerCase();
  if (!r) return undefined;
  if (["critical", "high", "at_risk", "breached"].includes(r))
    return "critical";
  if (["warning", "medium", "elevated"].includes(r)) return "warning";
  if (["low", "none", "ok", "healthy"].includes(r)) return "healthy";
  return undefined;
}

export function lagEvidence(
  group: ConsumerGroup,
  now: number,
  staleAfter = DEFAULT_STALE_MS,
  sectionState?: StateName,
): { state: StateName; text: string; detail?: string } {
  const lag = group.total_lag;
  if (lag === null || lag === undefined)
    return { state: "unknown", text: "lag unknown" };
  const text = `lag ${number.format(lag)}`;
  if (isStale(group.observed_at, now, staleAfter))
    return {
      state: "stale",
      text,
      detail: "observation is older than the stale window",
    };
  if (sectionState)
    return {
      state: sectionState,
      text,
      detail: `source reported ${sectionState}`,
    };
  if (lag === 0) return { state: "measured-zero", text };
  const risk = riskState(group.retention_risk);
  return risk
    ? { state: risk, text, detail: `retention risk ${group.retention_risk}` }
    : { state: "unknown", text, detail: "severity not reported" };
}

export function buildStreamTopology(input: TopologyInput): TopologyModel {
  const stale = input.staleAfterMs ?? DEFAULT_STALE_MS;
  const notes: string[] = [];
  const topicId = `topic:${input.topic}`;
  const nodes: TopologyNode[] = [];
  const edges: TopologyEdge[] = [];

  const producerRate = rateEvidence(
    input.throughput,
    "producer_rate",
    input.now,
    stale,
  );
  const consumerRate = rateEvidence(
    input.throughput,
    "consumer_rate",
    input.now,
    stale,
  );

  nodes.push({
    id: topicId,
    label: input.topic,
    kind: "stream",
    provider: "kafka",
  });

  // Producers
  let truncated = false;
  if (input.producers.kind === "ok" && input.producers.data.length > 0) {
    const list = input.producers.data;
    if (list.length > MAX_PRODUCERS) truncated = true;
    for (const p of list.slice(0, MAX_PRODUCERS)) {
      nodes.push({ id: `producer:${p.id}`, label: p.label, kind: "producer" });
      edges.push({
        id: `edge:producer:${p.id}`,
        source: `producer:${p.id}`,
        target: topicId,
        label: "produces",
        state: "partial",
        metric: "rate not per producer",
        detail: `topic total ${producerRate.text}; per-producer throughput is not in the API`,
      });
    }
    notes.push(
      "Per-producer throughput is not provided by the API; the topic total is shown instead.",
    );
  } else {
    const state: StateName =
      input.producers.kind === "error"
        ? "error"
        : input.producers.kind === "loading"
          ? "unknown"
          : "missing";
    nodes.push({
      id: "producer:aggregate",
      label: "Producers (not itemised)",
      kind: "producer",
      state,
    });
    edges.push({
      id: "edge:producer:aggregate",
      source: "producer:aggregate",
      target: topicId,
      label: "produces",
      state: producerRate.state,
      metric: producerRate.text,
      detail: "topic-level producer rate",
    });
    if (input.producers.kind === "ok")
      notes.push("No producer applications were reported for this topic.");
    if (input.producers.kind === "error")
      notes.push(
        `Producer applications could not be loaded: ${input.producers.message}.`,
      );
  }

  // Consumer groups
  if (input.groups.kind === "ok") {
    const list = input.groups.data;
    if (list.length > MAX_GROUPS) truncated = true;
    const sectionState = statusState(input.groups.dataStatus);
    for (const g of list.slice(0, MAX_GROUPS)) {
      const lag = lagEvidence(g, input.now, stale, sectionState);
      nodes.push({
        id: `group:${g.group_id}`,
        label: g.group_id,
        kind: "consumer",
        state: lag.state,
      });
      edges.push({
        id: `edge:group:${g.group_id}`,
        source: topicId,
        target: `group:${g.group_id}`,
        label: "consumed by",
        state: lag.state,
        metric: lag.text,
        detail: [g.state && `group ${g.state}`, lag.detail]
          .filter(Boolean)
          .join("; "),
      });
    }
    if (list.length === 0)
      notes.push("No consumer groups were reported for this topic.");
    if (list.length > 0)
      notes.push(
        "Per-group throughput is not provided by the API; lag is the per-edge measurement.",
      );
  } else {
    const state: StateName =
      input.groups.kind === "error" ? "error" : "unknown";
    nodes.push({
      id: "group:unavailable",
      label:
        input.groups.kind === "error"
          ? "Consumer groups (could not load)"
          : "Consumer groups (loading)",
      kind: "consumer",
      state,
    });
    edges.push({
      id: "edge:group:unavailable",
      source: topicId,
      target: "group:unavailable",
      label: "consumed by",
      state,
      metric: input.groups.kind === "error" ? "Error" : "Loading",
      detail: input.groups.kind === "error" ? input.groups.message : undefined,
    });
  }
  return { nodes, edges, truncated, producerRate, consumerRate, notes };
}
