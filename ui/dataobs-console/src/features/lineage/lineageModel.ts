/** Pure lineage model: response parsing, evidence states, layering and impact paths. */
export const LINEAGE_LIMITS = { nodes: 200, edges: 500 } as const;

export type LineageDirection = "upstream" | "downstream" | "both";
export type LineageMode = "dataset" | "column";

/** The seven distinct evidence states. Each has an icon and a label, so colour is never the only cue. */
export const lineageStates = {
  "measured-zero": {
    icon: "0",
    label: "Measured zero",
    description: "Evidence was collected and shows no lineage edges.",
  },
  missing: {
    icon: "∅",
    label: "Missing",
    description: "No lineage evidence has been observed for this root.",
  },
  stale: {
    icon: "◷",
    label: "Stale",
    description: "Edges were not observed recently.",
  },
  unavailable: {
    icon: "⊘",
    label: "Unavailable",
    description: "The lineage source could not be reached.",
  },
  partial: {
    icon: "◐",
    label: "Partial",
    description: "The bounded graph is incomplete.",
  },
  unknown: {
    icon: "?",
    label: "Unknown",
    description: "The response does not state its evidence status.",
  },
  error: {
    icon: "✕",
    label: "Error",
    description: "The request failed.",
  },
} as const;
export type LineageState = keyof typeof lineageStates;

export interface LineageNode {
  id: string;
  label: string;
  depth: number;
}
export interface LineageEdge {
  id: string;
  source: string;
  target: string;
  level: "dataset" | "column";
  sourceColumn?: string;
  targetColumn?: string;
  relationship: "direct" | "correlated" | "inferred" | "unknown";
  observed: boolean;
  stale: boolean;
  confidence: number | null;
  evidenceRefs: string[];
  jobId?: string;
  runId?: string;
  observedAt?: string;
  provider?: string;
}
export interface LineageGraphData {
  rootId: string;
  column?: string;
  direction: LineageDirection;
  nodes: LineageNode[];
  edges: LineageEdge[];
  truncated: boolean;
  dataStatus: string;
  warnings: string[];
  observedAt?: string;
  requestId?: string;
  limits: { depth?: number; nodes: number; edges: number };
  cycles: number;
}

const str = (v: unknown): string | undefined =>
  typeof v === "string" && v ? v : undefined;
const obj = (v: unknown): Record<string, unknown> =>
  v && typeof v === "object" ? (v as Record<string, unknown>) : {};

/** Parse the /api/v1/lineage/assets response. Enforces the 200/500 render bounds. */
export function parseLineage(raw: unknown): LineageGraphData {
  const body = obj(raw);
  const root = obj(body.root);
  const limits = obj(obj(body.truncation).limits);
  const nodes = (Array.isArray(body.nodes) ? body.nodes : [])
    .map((n) => obj(n))
    .filter((n) => str(n.id))
    .map((n) => ({
      id: String(n.id),
      label: str(n.asset_id) ?? String(n.id),
      depth: typeof n.depth === "number" ? n.depth : 0,
    }));
  const edges = (Array.isArray(body.edges) ? body.edges : [])
    .map((e) => obj(e))
    .filter(
      (e) => str(e.edge_id) && str(e.source_asset_id) && str(e.target_asset_id),
    )
    .map((e): LineageEdge => {
      const relationship = ["direct", "correlated", "inferred"].includes(
        String(e.relationship_type),
      )
        ? (e.relationship_type as LineageEdge["relationship"])
        : "unknown";
      return {
        id: String(e.edge_id),
        source: String(e.source_asset_id),
        target: String(e.target_asset_id),
        level: e.level === "column" ? "column" : "dataset",
        sourceColumn: str(e.source_column),
        targetColumn: str(e.target_column),
        relationship,
        observed: relationship === "direct",
        stale: e.stale === true,
        confidence: typeof e.confidence === "number" ? e.confidence : null,
        evidenceRefs: Array.isArray(e.evidence_refs)
          ? e.evidence_refs.map(String)
          : [],
        jobId: str(e.job_id),
        runId: str(e.run_id),
        observedAt: str(e.observed_at),
        provider: str(e.source_provider),
      };
    });
  // Keep the nearest nodes (stable by depth) so the root and its neighbourhood survive clipping.
  const byDepth = [...nodes].sort((x, y) => x.depth - y.depth);
  const clippedNodes = byDepth.slice(0, LINEAGE_LIMITS.nodes);
  const ids = new Set(clippedNodes.map((n) => n.id));
  // Back-fill unlisted endpoints while there is room, then drop any edge whose endpoints are not both
  // kept, so Cytoscape never receives a dangling edge.
  for (const e of edges)
    for (const id of [e.source, e.target])
      if (!ids.has(id) && ids.size < LINEAGE_LIMITS.nodes) {
        ids.add(id);
        clippedNodes.push({ id, label: id, depth: 0 });
      }
  const connected = edges.filter((e) => ids.has(e.source) && ids.has(e.target));
  const clippedEdges = connected.slice(0, LINEAGE_LIMITS.edges);
  const clipped =
    nodes.length > LINEAGE_LIMITS.nodes ||
    connected.length < edges.length ||
    clippedEdges.length < connected.length;
  const truncation = obj(body.truncation);
  return {
    rootId: str(root.asset_id) ?? "",
    column: str(root.column),
    direction: (["upstream", "downstream", "both"].includes(
      String(body.direction),
    )
      ? body.direction
      : "both") as LineageDirection,
    nodes: clippedNodes,
    edges: clippedEdges,
    truncated:
      body.truncated === true || truncation.occurred === true || clipped,
    dataStatus: str(body.data_status) ?? "",
    warnings: Array.isArray(body.warnings) ? body.warnings.map(String) : [],
    observedAt: str(body.observed_at),
    requestId: str(body.request_id),
    limits: {
      depth: typeof limits.depth === "number" ? limits.depth : undefined,
      nodes: LINEAGE_LIMITS.nodes,
      edges: LINEAGE_LIMITS.edges,
    },
    cycles: Array.isArray(body.cycles) ? body.cycles.length : 0,
  };
}

/**
 * Classify the whole response in precedence order. "observed" means complete evidence with edges
 * and needs no banner; every other value is one of the seven distinct states.
 */
export function classifyGraph(
  data: LineageGraphData,
): LineageState | "observed" {
  if (data.dataStatus === "missing" || data.dataStatus === "not_configured")
    return "missing";
  if (data.dataStatus === "unavailable") return "unavailable";
  if (data.truncated || data.dataStatus === "partial") return "partial";
  if (data.edges.length > 0 && data.edges.every((e) => e.stale)) return "stale";
  if (data.dataStatus === "available" || data.dataStatus === "complete")
    return data.edges.length === 0 ? "measured-zero" : "observed";
  return "unknown";
}

/** Number of stale edges, shown next to any other state so mixed evidence is never presented as plain observed. */
export const staleEdgeCount = (data: Pick<LineageGraphData, "edges">) =>
  data.edges.filter((e) => e.stale).length;

export type EdgeVisual = "observed" | "inferred" | "unknown" | "stale";
export function edgeVisual(edge: LineageEdge): EdgeVisual {
  if (edge.stale) return "stale";
  if (edge.relationship === "direct") return "observed";
  if (edge.relationship === "unknown") return "unknown";
  return "inferred";
}
export const edgeVisualLabel: Record<EdgeVisual, string> = {
  observed: "Observed",
  inferred: "Inferred",
  unknown: "Unknown relationship",
  stale: "Stale",
};

/** Layer index: negative for upstream, positive for downstream, 0 for the root. */
export function computeRanks(
  data: Pick<LineageGraphData, "rootId" | "nodes" | "edges">,
): Map<string, number> {
  const rank = new Map<string, number>([[data.rootId, 0]]);
  const walk = (sign: 1 | -1) => {
    const queue = [data.rootId];
    const seen = new Set(queue);
    for (let i = 0; i < queue.length; i += 1) {
      const current = queue[i];
      const base = rank.get(current) ?? 0;
      for (const e of data.edges) {
        const next =
          sign === 1
            ? e.source === current
              ? e.target
              : undefined
            : e.target === current
              ? e.source
              : undefined;
        if (next && !seen.has(next)) {
          seen.add(next);
          if (!rank.has(next)) rank.set(next, base + sign);
          queue.push(next);
        }
      }
    }
  };
  walk(1);
  walk(-1);
  for (const n of data.nodes) if (!rank.has(n.id)) rank.set(n.id, 0);
  return rank;
}

export const LAYER_GAP = 220;
export const ROW_GAP = 76;
/** Left-to-right layered positions: upstream on the left, downstream on the right. */
export function layeredPositions(
  data: Pick<LineageGraphData, "rootId" | "nodes" | "edges">,
): Map<string, { x: number; y: number }> {
  const ranks = computeRanks(data);
  const layers = new Map<number, string[]>();
  for (const n of data.nodes) {
    const r = ranks.get(n.id) ?? 0;
    layers.set(r, [...(layers.get(r) ?? []), n.id]);
  }
  const positions = new Map<string, { x: number; y: number }>();
  for (const [r, ids] of layers)
    ids.sort().forEach((id, i) =>
      positions.set(id, {
        x: r * LAYER_GAP,
        y: (i - (ids.length - 1) / 2) * ROW_GAP,
      }),
    );
  return positions;
}

export interface ImpactPaths {
  upstream: Set<string>;
  downstream: Set<string>;
  edges: Set<string>;
}
/** Everything that feeds the node (upstream) and everything it feeds (downstream). */
export function impactPaths(
  edges: readonly LineageEdge[],
  nodeId: string,
): ImpactPaths {
  const result: ImpactPaths = {
    upstream: new Set(),
    downstream: new Set(),
    edges: new Set(),
  };
  const walk = (forward: boolean, into: Set<string>) => {
    const queue = [nodeId];
    const seen = new Set(queue);
    for (let i = 0; i < queue.length; i += 1)
      for (const e of edges) {
        const from = forward ? e.source : e.target;
        const to = forward ? e.target : e.source;
        if (from !== queue[i]) continue;
        result.edges.add(e.id);
        if (!seen.has(to)) {
          seen.add(to);
          into.add(to);
          queue.push(to);
        }
      }
  };
  walk(true, result.downstream);
  walk(false, result.upstream);
  return result;
}

export const columnLabel = (e: LineageEdge, end: "source" | "target") => {
  const column = end === "source" ? e.sourceColumn : e.targetColumn;
  const asset = end === "source" ? e.source : e.target;
  return column ? `${asset}.${column}` : asset;
};
