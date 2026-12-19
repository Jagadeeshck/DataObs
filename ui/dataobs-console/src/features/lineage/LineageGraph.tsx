import { useEffect, useRef } from "react";
import type cytoscape from "cytoscape";
import {
  edgeVisual,
  impactPaths,
  layeredPositions,
  LINEAGE_LIMITS,
  type LineageGraphData,
} from "./lineageModel";

const token = (name: string, fallback: string) =>
  (typeof document !== "undefined" &&
    getComputedStyle(document.documentElement).getPropertyValue(name).trim()) ||
  fallback;

export interface LineageGraphProps {
  data: LineageGraphData;
  selectedNode?: string;
  selectedEdge?: string;
  onSelectNode: (id: string) => void;
  onSelectEdge: (id: string) => void;
  onReady?: (cy: cytoscape.Core | undefined) => void;
}

function applyHighlight(
  c: cytoscape.Core,
  data: LineageGraphData,
  selectedNode?: string,
  selectedEdge?: string,
) {
  c.elements().removeClass("dim up down path sel");
  if (selectedNode && c.getElementById(selectedNode).nonempty()) {
    const p = impactPaths(data.edges, selectedNode);
    c.elements().addClass("dim");
    c.getElementById(selectedNode).removeClass("dim").addClass("sel");
    for (const id of p.upstream)
      c.getElementById(id).removeClass("dim").addClass("up");
    for (const id of p.downstream)
      c.getElementById(id).removeClass("dim").addClass("down");
    for (const id of p.edges)
      c.getElementById(id).removeClass("dim").addClass("path");
  } else if (selectedEdge) {
    const e = c.getElementById(selectedEdge);
    if (e.nonempty()) {
      c.elements().addClass("dim");
      e.removeClass("dim").addClass("sel path");
      e.connectedNodes().removeClass("dim");
    }
  }
}

/** Cytoscape canvas with a preset layered left-to-right layout and impact-path highlighting. */
export function LineageGraph({
  data,
  selectedNode,
  selectedEdge,
  onSelectNode,
  onSelectEdge,
  onReady,
}: LineageGraphProps) {
  if (
    data.nodes.length > LINEAGE_LIMITS.nodes ||
    data.edges.length > LINEAGE_LIMITS.edges
  )
    throw new Error("Lineage exceeds the bounded rendering contract");
  const host = useRef<HTMLDivElement>(null);
  const cyRef = useRef<cytoscape.Core>();
  const handlers = useRef({ onSelectNode, onSelectEdge });
  handlers.current = { onSelectNode, onSelectEdge };
  const selection = useRef({ node: selectedNode, edge: selectedEdge });
  selection.current = { node: selectedNode, edge: selectedEdge };

  useEffect(() => {
    let disposed = false;
    void import("cytoscape").then(({ default: cytoscape }) => {
      if (disposed || !host.current) return;
      const positions = layeredPositions(data);
      const accent = token("--blue", "#4b8dff");
      const text = token("--color-text-primary", "#dce7f4");
      const muted = token("--muted", "#8294aa");
      const surface = token("--surface2", "#101f32");
      const edgeColor = token("--state-unknown", "#8492a6");
      const warn = token("--yellow", "#f4bd45");
      const cy = cytoscape({
        container: host.current,
        elements: [
          ...data.nodes.map((n) => ({
            data: {
              id: n.id,
              label: n.label,
              root: n.id === data.rootId ? 1 : 0,
              frontier:
                data.limits.depth !== undefined &&
                n.depth >= data.limits.depth &&
                n.id !== data.rootId
                  ? 1
                  : 0,
            },
            position: positions.get(n.id) ?? { x: 0, y: 0 },
          })),
          ...data.edges.map((e) => ({
            data: {
              id: e.id,
              source: e.source,
              target: e.target,
              visual: edgeVisual(e),
              label: edgeVisual(e) === "observed" ? "" : edgeVisual(e),
            },
          })),
        ],
        layout: { name: "preset" },
        minZoom: 0.15,
        maxZoom: 2.5,
        style: [
          {
            selector: "node",
            style: {
              shape: "round-rectangle",
              width: "label",
              height: 34,
              padding: "12px",
              label: "data(label)",
              "text-valign": "center",
              "font-size": 12,
              color: text,
              "background-color": surface,
              "border-width": 1.5,
              "border-color": muted,
              "text-max-width": "220px",
              "text-wrap": "ellipsis",
            },
          },
          {
            selector: "node[root = 1]",
            style: {
              "border-width": 4,
              "border-color": accent,
              "border-style": "double",
            },
          },
          {
            // Dashed node border = traversal stopped at the depth bound (partial expansion).
            selector: "node[frontier = 1]",
            style: { "border-style": "dashed", "border-color": warn },
          },
          {
            selector: "edge",
            style: {
              width: 2,
              "curve-style": "bezier",
              "line-color": edgeColor,
              "target-arrow-shape": "triangle",
              "target-arrow-color": edgeColor,
              label: "data(label)",
              "font-size": 10,
              color: muted,
              "text-background-color": surface,
              "text-background-opacity": 1,
              "text-background-padding": "2px",
            },
          },
          {
            selector: 'edge[visual = "observed"]',
            style: { "line-style": "solid" },
          },
          {
            selector: 'edge[visual = "inferred"]',
            style: { "line-style": "dashed", "line-dash-pattern": [8, 5] },
          },
          {
            selector: 'edge[visual = "unknown"]',
            style: { "line-style": "dotted", width: 3 },
          },
          {
            selector: 'edge[visual = "stale"]',
            style: { "line-style": "dotted", opacity: 0.55 },
          },
          { selector: ".dim", style: { opacity: 0.32 } },
          {
            selector: "node.up",
            style: {
              "border-color": token("--cyan", "#37c8de"),
              "border-width": 3,
            },
          },
          {
            selector: "node.down",
            style: { "border-color": accent, "border-width": 3 },
          },
          {
            selector: "edge.path",
            style: {
              width: 3.5,
              "line-color": accent,
              "target-arrow-color": accent,
              opacity: 1,
            },
          },
          {
            selector: ".sel",
            style: {
              "overlay-color": accent,
              "overlay-opacity": 0.28,
              "overlay-padding": 8,
            },
          },
        ],
      });
      cy.on("tap", "node", (ev) =>
        handlers.current.onSelectNode(ev.target.id()),
      );
      cy.on("tap", "edge", (ev) =>
        handlers.current.onSelectEdge(ev.target.id()),
      );
      cy.fit(undefined, 40);
      cyRef.current = cy;
      applyHighlight(cy, data, selection.current.node, selection.current.edge);
      onReady?.(cy);
    });
    return () => {
      disposed = true;
      cyRef.current?.destroy();
      cyRef.current = undefined;
      onReady?.(undefined);
    };
    // onReady is intentionally excluded: it is a stable setter owned by the page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);

  useEffect(() => {
    if (cyRef.current)
      applyHighlight(cyRef.current, data, selectedNode, selectedEdge);
  }, [selectedNode, selectedEdge, data]);

  return (
    <div
      ref={host}
      className="lin-canvas"
      aria-hidden="true"
      data-testid="lineage-canvas"
    />
  );
}
