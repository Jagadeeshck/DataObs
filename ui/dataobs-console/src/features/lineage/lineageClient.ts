import { read } from "../../api/transport";
import {
  parseLineage,
  type LineageDirection,
  type LineageGraphData,
  type LineageMode,
} from "./lineageModel";

export interface LineageQuery {
  tenant: string;
  environment: string;
  root: string;
  mode: LineageMode;
  column: string;
  direction: LineageDirection;
  depth: number;
  includeStale: boolean;
}

/** Feature-local client for the tenant-scoped GET /api/v1/lineage/assets/{id}/graph and /columns/{column} contract (no shared client change). */
export async function fetchLineage(
  q: LineageQuery,
  signal?: AbortSignal,
): Promise<LineageGraphData> {
  const params = new URLSearchParams({
    environment: q.environment,
    direction: q.direction,
    depth: String(q.depth),
  });
  let path = `/api/v1/lineage/assets/${encodeURIComponent(q.root)}`;
  // Both routes are tenant-scoped (PR #472); legacy /lineage/nodes|edges are not used.
  if (q.mode === "column") path += `/columns/${encodeURIComponent(q.column)}`;
  else {
    path += "/graph";
    params.set("max_nodes", "200");
    params.set("max_edges", "500");
    if (q.includeStale) params.set("include_stale", "true");
  }
  return parseLineage(
    await read<unknown>(`${path}?${params}`, q.tenant, signal, q.environment),
  );
}
