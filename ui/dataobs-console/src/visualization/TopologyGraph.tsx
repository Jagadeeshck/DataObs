import { useEffect, useRef, useState } from "react";
import type cytoscape from "cytoscape";
import type { TopologyEdge, TopologyNode } from "./types";
import { stateTokens, visualizationLimits, type StateName } from "./tokens";
const cssToken = (name: string, fallback: string) =>
  (typeof document !== "undefined" &&
    getComputedStyle(document.documentElement).getPropertyValue(name).trim()) ||
  fallback;
const stateLabel = (state?: StateName) =>
  state ? `${stateTokens[state].icon} ${stateTokens[state].label}` : undefined;
/** Left-to-right ranks: a node sits one column right of its deepest source, cycles are bounded. */
function layeredPositions(
  nodes: readonly TopologyNode[],
  edges: readonly TopologyEdge[],
) {
  const rank = new Map(nodes.map((n) => [n.id, 0]));
  for (let pass = 0; pass < nodes.length; pass++) {
    let changed = false;
    for (const e of edges) {
      const from = rank.get(e.source),
        to = rank.get(e.target);
      if (from === undefined || to === undefined || to > from) continue;
      rank.set(e.target, from + 1);
      changed = true;
    }
    if (!changed) break;
  }
  const rows = new Map<number, number>(),
    heights = new Map<number, number>();
  for (const r of rank.values()) heights.set(r, (heights.get(r) ?? 0) + 1);
  return new Map(
    nodes.map((n) => {
      const r = Math.min(rank.get(n.id) ?? 0, nodes.length),
        row = rows.get(r) ?? 0;
      rows.set(r, row + 1);
      return [
        n.id,
        { x: r * 300, y: (row - ((heights.get(r) ?? 1) - 1) / 2) * 70 },
      ];
    }),
  );
}
export function TopologyGraph({
  nodes,
  edges,
  label,
  truncated = false,
  asOf,
  onSelect,
  layout = "breadthfirst",
}: {
  nodes: readonly TopologyNode[];
  edges: readonly TopologyEdge[];
  label: string;
  truncated?: boolean;
  asOf?: number;
  onSelect?: (node: TopologyNode) => void;
  /** "layered" is a deterministic left-to-right layout for source-to-sink flows. */
  layout?: "breadthfirst" | "layered";
}) {
  if (
    nodes.length > visualizationLimits.topologyNodes ||
    edges.length > visualizationLimits.topologyEdges
  )
    throw new Error("Topology exceeds bounded rendering contract");
  const host = useRef<HTMLDivElement>(null),
    [focused, setFocused] = useState(0),
    [themeTick, setThemeTick] = useState(0);
  const richEdges = edges.some((e) => e.state || e.metric);
  useEffect(() => {
    if (typeof MutationObserver === "undefined") return;
    const observer = new MutationObserver(() => setThemeTick((t) => t + 1));
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme"],
    });
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    let disposed = false,
      cy: cytoscape.Core | undefined;
    void import("cytoscape")
      .then(({ default: cytoscape }) => {
        if (disposed || !host.current) return;
        const text = cssToken("--color-text-primary", "#dce7f4"),
          muted = cssToken("--muted", "#8294aa"),
          surface = cssToken("--surface2", "#101f32"),
          positions =
            layout === "layered" ? layeredPositions(nodes, edges) : undefined,
          edgeFallback = cssToken("--state-unknown", "#78909c");
        cy = cytoscape({
          container: host.current,
          elements: [
            ...nodes.map((n) => ({
              data: {
                id: n.id,
                label: n.state
                  ? `${stateTokens[n.state].icon} ${n.label}`
                  : n.label,
                kind: n.kind,
                color: n.state
                  ? cssToken(stateTokens[n.state].token, "#7fa0c9")
                  : edgeFallback,
              },
              ...(positions ? { position: positions.get(n.id) } : {}),
            })),
            ...edges.map((e) => ({
              data: {
                id: e.id,
                source: e.source,
                target: e.target,
                label: e.metric
                  ? `${e.state ? stateTokens[e.state].icon + " " : ""}${e.metric}`
                  : (e.label ?? "relationship"),
                color: e.state
                  ? cssToken(stateTokens[e.state].token, "#78909c")
                  : edgeFallback,
                dash:
                  e.state === "stale" || e.state === "partial"
                    ? "dashed"
                    : e.state === "missing" ||
                        e.state === "unknown" ||
                        e.state === "unavailable"
                      ? "dotted"
                      : "solid",
              },
            })),
          ],
          layout:
            layout === "layered"
              ? { name: "preset" }
              : { name: "breadthfirst", animate: false },
          style: [
            {
              selector: "node",
              style: {
                label: "data(label)",
                "background-color": "data(color)",
                color: text,
                "text-valign": "bottom",
                "text-margin-y": 4,
                "text-background-color": surface,
                "text-background-opacity": 0.85,
                "text-background-padding": "2px",
                "font-size": 10,
              },
            },
            {
              selector: "edge",
              style: {
                label: "data(label)",
                "line-color": "data(color)",
                "target-arrow-shape": "triangle",
                "target-arrow-color": "data(color)",
                "curve-style": "bezier",
                color: muted,
                "font-size": 10,
                "text-background-color": surface,
                "text-background-opacity": 1,
                "text-background-padding": "2px",
              },
            },
          ],
        });
        cy.on("tap", "node", (event: cytoscape.EventObject) => {
          const node = nodes.find((n) => n.id === event.target.id());
          if (node) onSelect?.(node);
        });
      })
      .catch(() => {
        // Canvas unavailable: the accessible table below remains the complete view.
      });
    return () => {
      disposed = true;
      cy?.destroy();
    };
  }, [nodes, edges, onSelect, layout, themeTick]);
  const key = (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp" && e.key !== "Enter")
      return;
    e.preventDefault();
    const next =
      e.key === "ArrowDown"
        ? Math.min(nodes.length - 1, focused + 1)
        : e.key === "ArrowUp"
          ? Math.max(0, focused - 1)
          : focused;
    setFocused(next);
    if (e.key === "Enter" && nodes[next]) onSelect?.(nodes[next]);
  };
  return (
    <figure className="viz-topology">
      <div ref={host} className="viz-topology__canvas" aria-hidden="true" />
      <figcaption>
        <strong>{label}</strong>
        {truncated && (
          <p role="status">
            Truncated graph: this bounded view does not represent full coverage.
          </p>
        )}
        {asOf && <p>Snapshot as of {new Date(asOf).toISOString()}</p>}
        <table onKeyDown={key}>
          <caption>
            Accessible relationship table. Use up/down arrows and Enter to
            select nodes.
          </caption>
          <thead>
            <tr>
              <th>From</th>
              <th>Relationship</th>
              <th>To</th>
              <th>Confidence</th>
              {richEdges && <th>Measurement</th>}
              {richEdges && <th>Evidence state</th>}
            </tr>
          </thead>
          <tbody>
            {edges.map((e) => (
              <tr key={e.id}>
                <td>
                  {nodes.find((n) => n.id === e.source)?.label ?? e.source}
                </td>
                <td>{e.label ?? "related to"}</td>
                <td>
                  {nodes.find((n) => n.id === e.target)?.label ?? e.target}
                </td>
                <td>{e.confidence ?? "Not supplied"}</td>
                {richEdges && (
                  <td>
                    {e.metric ?? "No observation"}
                    {e.detail ? ` (${e.detail})` : ""}
                  </td>
                )}
                {richEdges && <td>{stateLabel(e.state) ?? "Unknown"}</td>}
              </tr>
            ))}
          </tbody>
        </table>
        <ul className="sr-only">
          {nodes.map((n, i) => (
            <li key={n.id}>
              <button
                tabIndex={i === focused ? 0 : -1}
                onClick={() => onSelect?.(n)}
              >
                {n.label}, {n.kind}
              </button>
            </li>
          ))}
        </ul>
      </figcaption>
    </figure>
  );
}
