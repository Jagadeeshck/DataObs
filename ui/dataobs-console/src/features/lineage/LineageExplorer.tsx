import { useCallback, useEffect, useMemo, useState } from "react";
import type cytoscape from "cytoscape";
import { useSearchParams } from "react-router-dom";
import { ApiError } from "../../api";
import { useProductContext } from "../../state/context";
import { useAbortableRequest } from "../../hooks/useAbortableRequest";
import { LoadingSkeleton } from "../../components/Evidence";
import { LineageGraph } from "./LineageGraph";
import { fetchLineage } from "./lineageClient";
import {
  classifyGraph,
  columnLabel,
  computeRanks,
  edgeVisual,
  edgeVisualLabel,
  impactPaths,
  LINEAGE_LIMITS,
  lineageStates,
  staleEdgeCount,
  type LineageDirection,
  type LineageGraphData,
  type LineageMode,
  type LineageState,
} from "./lineageModel";
import "./lineage.css";

type Result =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "data"; data: LineageGraphData }
  | { kind: "state"; state: LineageState; message: string; requestId?: string };

const directions: LineageDirection[] = ["upstream", "downstream", "both"];
const clampDepth = (v: number) =>
  Number.isFinite(v) ? Math.min(10, Math.max(1, Math.trunc(v))) : 3;

export function StateNotice({
  state,
  children,
  requestId,
}: {
  state: LineageState;
  children?: React.ReactNode;
  requestId?: string;
}) {
  const s = lineageStates[state];
  return (
    <div
      className={`lin-state lin-state--${state}`}
      role={state === "error" ? "alert" : "status"}
      data-state={state}
    >
      <span className="lin-state__icon" aria-hidden="true">
        {s.icon}
      </span>
      <strong>{s.label}</strong>
      <span>{children ?? s.description}</span>
      {requestId && <small>Request ID: {requestId}</small>}
    </div>
  );
}

export function LineageExplorer() {
  const { tenant, environment, refreshGeneration } = useProductContext();
  const [params, setParams] = useSearchParams();
  const root = params.get("root") ?? "";
  const mode: LineageMode =
    params.get("mode") === "column" ? "column" : "dataset";
  const column = params.get("column") ?? "";
  const direction = (directions as string[]).includes(
    params.get("direction") ?? "",
  )
    ? (params.get("direction") as LineageDirection)
    : "both";
  const depth = clampDepth(Number(params.get("depth") ?? 3));
  const includeStale = params.get("stale") === "1";

  const [draft, setDraft] = useState({
    root,
    mode,
    column,
    direction,
    depth,
    includeStale,
  });
  const [result, setResult] = useState<Result>({ kind: "idle" });
  const [selectedNode, setSelectedNode] = useState<string>();
  const [selectedEdge, setSelectedEdge] = useState<string>();
  const [cy, setCy] = useState<cytoscape.Core>();
  const request = useAbortableRequest();

  useEffect(() => {
    if (!root || !tenant || !environment || (mode === "column" && !column)) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- reset belongs to this external request generation
      setResult({ kind: "idle" });
      return;
    }
    setResult({ kind: "loading" });
    setSelectedNode(undefined);
    setSelectedEdge(undefined);
    void request((signal) =>
      fetchLineage(
        {
          tenant,
          environment,
          root,
          mode,
          column,
          direction,
          depth,
          includeStale,
        },
        signal,
      ),
    )
      .then((data) => {
        setResult({ kind: "data", data });
        setSelectedNode(data.rootId || root);
      })
      .catch((reason: unknown) => {
        if ((reason as Error).name === "AbortError") return;
        const status = reason instanceof ApiError ? reason.status : 0;
        const requestId =
          reason instanceof ApiError ? reason.requestId : undefined;
        if (status === 404)
          setResult({
            kind: "state",
            state: "missing",
            message:
              "No lineage evidence was found for this root in the selected tenant and environment.",
            requestId,
          });
        else if (status === 0 || status >= 502)
          setResult({
            kind: "state",
            state: "unavailable",
            message:
              "The lineage source is unavailable. No conclusion can be drawn about this asset.",
            requestId,
          });
        else
          setResult({
            kind: "state",
            state: "error",
            message: "The lineage request failed.",
            requestId,
          });
      });
  }, [
    root,
    mode,
    column,
    direction,
    depth,
    includeStale,
    tenant,
    environment,
    refreshGeneration,
    request,
  ]);

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const next = new URLSearchParams();
    if (draft.root.trim()) next.set("root", draft.root.trim());
    next.set("mode", draft.mode);
    if (draft.mode === "column" && draft.column.trim())
      next.set("column", draft.column.trim());
    next.set("direction", draft.direction);
    next.set("depth", String(clampDepth(draft.depth)));
    if (draft.includeStale && draft.mode === "dataset") next.set("stale", "1");
    setParams(next);
  };
  const reroot = (id: string) => {
    setDraft((d) => ({ ...d, root: id }));
    const next = new URLSearchParams(params);
    next.set("root", id);
    setParams(next);
  };

  const data = result.kind === "data" ? result.data : undefined;
  const state = data ? classifyGraph(data) : undefined;
  const selectNode = useCallback((id: string) => {
    setSelectedNode(id);
    setSelectedEdge(undefined);
  }, []);
  const selectEdge = useCallback((id: string) => {
    setSelectedEdge(id);
    setSelectedNode(undefined);
  }, []);

  return (
    <div className="page lin-page">
      <header>
        <div className="eyebrow">
          DATA OBSERVABILITY <span>/</span> LINEAGE
        </div>
        <h1>Lineage Explorer</h1>
        <p>Bounded, evidence-backed upstream and downstream investigation.</p>
      </header>
      <form className="lin-form" onSubmit={submit} aria-label="Lineage query">
        <label className="lin-field lin-field--wide">
          <span>Root asset</span>
          <input
            type="search"
            required
            value={draft.root}
            list="lineage-roots"
            placeholder="Asset id, for example warehouse.orders"
            onChange={(e) => setDraft({ ...draft, root: e.target.value })}
          />
          <datalist id="lineage-roots">
            {(data?.nodes ?? []).map((n) => (
              <option key={n.id} value={n.id} />
            ))}
          </datalist>
        </label>
        <label className="lin-field">
          <span>Mode</span>
          <select
            value={draft.mode}
            onChange={(e) =>
              setDraft({ ...draft, mode: e.target.value as LineageMode })
            }
          >
            <option value="dataset">Dataset</option>
            <option value="column">Column</option>
          </select>
        </label>
        {draft.mode === "column" && (
          <label className="lin-field">
            <span>Column</span>
            <input
              required
              value={draft.column}
              onChange={(e) => setDraft({ ...draft, column: e.target.value })}
            />
          </label>
        )}
        <label className="lin-field">
          <span>Direction</span>
          <select
            value={draft.direction}
            onChange={(e) =>
              setDraft({
                ...draft,
                direction: e.target.value as LineageDirection,
              })
            }
          >
            <option value="upstream">Upstream</option>
            <option value="downstream">Downstream</option>
            <option value="both">Both</option>
          </select>
        </label>
        <label className="lin-field lin-field--narrow">
          <span>Depth</span>
          <input
            type="number"
            min={1}
            max={10}
            value={draft.depth}
            onChange={(e) =>
              setDraft({ ...draft, depth: Number(e.target.value) })
            }
          />
        </label>
        {draft.mode === "dataset" && (
          <label className="lin-check">
            <input
              type="checkbox"
              checked={draft.includeStale}
              disabled
              onChange={(e) =>
                setDraft({ ...draft, includeStale: e.target.checked })
              }
            />
            <span>
              Include stale edges (unavailable: edge staleness is not evaluated
              yet)
            </span>
          </label>
        )}
        <button type="submit" className="lin-button lin-button--primary">
          Explore
        </button>
      </form>

      {result.kind === "idle" && (
        <div role="status" className="lin-idle">
          <strong>No lineage selected.</strong> Choose a root to render at most{" "}
          {LINEAGE_LIMITS.nodes} nodes and {LINEAGE_LIMITS.edges} edges.
        </div>
      )}
      {result.kind === "loading" && (
        <LoadingSkeleton label="Loading bounded lineage evidence…" />
      )}
      {result.kind === "state" && (
        <StateNotice state={result.state} requestId={result.requestId}>
          {result.message}
        </StateNotice>
      )}
      {data && state && state !== "observed" && (
        <StateNotice state={state} requestId={data.requestId}>
          {state === "partial"
            ? `Truncated: this bounded view (limits ${LINEAGE_LIMITS.nodes} nodes, ${LINEAGE_LIMITS.edges} edges, depth ${data.limits.depth ?? depth}) does not represent the complete blast radius.`
            : state === "measured-zero"
              ? "Lineage evidence was collected and contains 0 edges for this root."
              : state === "missing"
                ? "No lineage evidence has been observed for this root. This is not a measured zero."
                : lineageStates[state].description}
        </StateNotice>
      )}
      {data && state !== "stale" && staleEdgeCount(data) > 0 && (
        <p
          className="lin-warning"
          role="status"
          data-testid="lineage-stale-count"
        >
          ◷ Stale evidence: {staleEdgeCount(data)} of {data.edges.length} edges
          were not observed recently (dotted in the graph).
        </p>
      )}
      {data?.warnings.map((w) => (
        <p key={w} className="lin-warning">
          {w}
        </p>
      ))}

      {data && (
        <LineageResult
          data={data}
          selectedNode={selectedNode}
          selectedEdge={selectedEdge}
          onNode={selectNode}
          onEdge={selectEdge}
          onReroot={reroot}
          cy={cy}
          setCy={setCy}
          mode={mode}
        />
      )}
      {!data && (
        <section aria-labelledby="lin-alt">
          <h2 id="lin-alt">Accessible graph alternative</h2>
          <EdgeTable data={undefined} mode={mode} />
        </section>
      )}
      <Legend />
    </div>
  );
}

function Legend() {
  return (
    <section className="lin-legend" aria-label="Evidence legend">
      <h2>Evidence legend</h2>
      <ul>
        <li>
          <i className="lin-swatch lin-swatch--solid" aria-hidden="true" />{" "}
          Observed (solid edge)
        </li>
        <li>
          <i className="lin-swatch lin-swatch--dashed" aria-hidden="true" />{" "}
          Inferred (dashed edge, labelled)
        </li>
        <li>
          <i className="lin-swatch lin-swatch--dotted" aria-hidden="true" />{" "}
          Unknown or stale (dotted edge, labelled)
        </li>
        <li>
          <i className="lin-swatch lin-swatch--frontier" aria-hidden="true" />{" "}
          Dashed node border: traversal stopped at the depth bound
        </li>
      </ul>
      <ul className="lin-state-legend">
        {(Object.keys(lineageStates) as LineageState[]).map((k) => (
          <li key={k} className={`lin-state-chip lin-state--${k}`}>
            <span aria-hidden="true">{lineageStates[k].icon}</span>{" "}
            {lineageStates[k].label}
          </li>
        ))}
      </ul>
    </section>
  );
}

function LineageResult({
  data,
  selectedNode,
  selectedEdge,
  onNode,
  onEdge,
  onReroot,
  cy,
  setCy,
  mode,
}: {
  data: LineageGraphData;
  selectedNode?: string;
  selectedEdge?: string;
  onNode: (id: string) => void;
  onEdge: (id: string) => void;
  onReroot: (id: string) => void;
  cy?: cytoscape.Core;
  setCy: (cy: cytoscape.Core | undefined) => void;
  mode: LineageMode;
}) {
  const [filter, setFilter] = useState("");
  return (
    <>
      <div className="lin-meta">
        <b>
          {data.nodes.length} / {LINEAGE_LIMITS.nodes} nodes
        </b>
        <b>
          {data.edges.length} / {LINEAGE_LIMITS.edges} edges
        </b>
        {data.cycles > 0 && <span>{data.cycles} cycle(s) not traversed</span>}
        <span>
          {data.observedAt
            ? `Observed ${new Date(data.observedAt).toISOString()}`
            : "Observation time unknown"}
        </span>
        <span className="lin-spacer" />
        <label className="lin-find">
          <span className="sr-only">Find node in graph</span>
          <input
            type="search"
            placeholder="Find in graph…"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
        </label>
        <button
          type="button"
          className="lin-button"
          onClick={() => cy?.fit(undefined, 40)}
        >
          Fit
        </button>
        <button
          type="button"
          className="lin-button"
          onClick={() => cy?.zoom(cy.zoom() * 1.25)}
          aria-label="Zoom in"
        >
          +
        </button>
        <button
          type="button"
          className="lin-button"
          onClick={() => cy?.zoom(cy.zoom() * 0.8)}
          aria-label="Zoom out"
        >
          −
        </button>
      </div>
      <div className="lin-workspace">
        <div
          className="lin-graph"
          role="group"
          aria-label={`Lineage graph, ${data.nodes.length} nodes and ${data.edges.length} edges, upstream on the left`}
        >
          <LineageGraph
            data={data}
            selectedNode={selectedNode}
            selectedEdge={selectedEdge}
            onSelectNode={onNode}
            onSelectEdge={onEdge}
            onReady={setCy}
          />
          {data.nodes.length === 0 && (
            <p className="lin-empty">No nodes to draw.</p>
          )}
        </div>
        <SidePanel
          data={data}
          selectedNode={selectedNode}
          selectedEdge={selectedEdge}
          onReroot={onReroot}
        />
      </div>
      <div className="lin-alt-grid">
        <NodeList
          data={data}
          filter={filter}
          selected={selectedNode}
          onSelect={onNode}
        />
        <section aria-labelledby="lin-alt">
          <h2 id="lin-alt">Accessible graph alternative</h2>
          <EdgeTable
            data={data}
            mode={mode}
            selectedEdge={selectedEdge}
            onEdge={onEdge}
          />
        </section>
      </div>
    </>
  );
}

function NodeList({
  data,
  filter,
  selected,
  onSelect,
}: {
  data: LineageGraphData;
  filter: string;
  selected?: string;
  onSelect: (id: string) => void;
}) {
  const ranks = useMemo(() => computeRanks(data), [data]);
  const ordered = useMemo(
    () =>
      [...data.nodes]
        .filter((n) =>
          n.label.toLowerCase().includes(filter.trim().toLowerCase()),
        )
        .sort(
          (a, b) =>
            (ranks.get(a.id) ?? 0) - (ranks.get(b.id) ?? 0) ||
            a.label.localeCompare(b.label),
        ),
    [data.nodes, filter, ranks],
  );
  const [focus, setFocus] = useState(0);
  const move = (i: number) => {
    const next = Math.min(ordered.length - 1, Math.max(0, i));
    setFocus(next);
    if (ordered[next]) onSelect(ordered[next].id);
    requestAnimationFrame(() =>
      document
        .querySelector<HTMLButtonElement>(`[data-node-index="${next}"]`)
        ?.focus(),
    );
  };
  const onKey = (e: React.KeyboardEvent) => {
    const current = ordered[focus];
    if (!current) return;
    const neighbour = (forward: boolean) => {
      const edge = data.edges.find(
        (x) => (forward ? x.source : x.target) === current.id,
      );
      const id = edge ? (forward ? edge.target : edge.source) : undefined;
      const idx = ordered.findIndex((n) => n.id === id);
      if (idx >= 0) move(idx);
    };
    const handlers: Record<string, () => void> = {
      ArrowDown: () => move(focus + 1),
      ArrowUp: () => move(focus - 1),
      Home: () => move(0),
      End: () => move(ordered.length - 1),
      ArrowRight: () => neighbour(true),
      ArrowLeft: () => neighbour(false),
    };
    if (handlers[e.key]) {
      e.preventDefault();
      handlers[e.key]();
    }
  };
  return (
    <section aria-labelledby="lin-nodes">
      <h2 id="lin-nodes">Nodes</h2>
      <p className="lin-hint">
        Up and down arrows move between nodes. Left and right arrows follow an
        upstream or downstream edge. Enter selects.
      </p>
      {ordered.length === 0 ? (
        <p>No nodes match.</p>
      ) : (
        <ul
          className="lin-nodes"
          onKeyDown={onKey}
          aria-label="Lineage nodes by layer"
        >
          {ordered.map((n, i) => (
            <li key={n.id}>
              <button
                type="button"
                data-node-index={i}
                tabIndex={i === Math.min(focus, ordered.length - 1) ? 0 : -1}
                aria-pressed={selected === n.id}
                onFocus={() => setFocus(i)}
                onClick={() => onSelect(n.id)}
              >
                <span>{n.label}</span>
                <small>
                  {n.id === data.rootId
                    ? "root"
                    : (ranks.get(n.id) ?? 0) < 0
                      ? `upstream ${Math.abs(ranks.get(n.id) ?? 0)}`
                      : `downstream ${ranks.get(n.id) ?? 0}`}
                </small>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function EdgeTable({
  data,
  mode,
  selectedEdge,
  onEdge,
}: {
  data?: LineageGraphData;
  mode: LineageMode;
  selectedEdge?: string;
  onEdge?: (id: string) => void;
}) {
  return (
    <table className="lin-table">
      <caption>{mode} lineage edges</caption>
      <thead>
        <tr>
          <th scope="col">Source</th>
          <th scope="col">Relationship</th>
          <th scope="col">Target</th>
          <th scope="col">Confidence</th>
          <th scope="col">Evidence</th>
        </tr>
      </thead>
      <tbody>
        {!data || data.edges.length === 0 ? (
          <tr>
            <td colSpan={5}>
              {data && classifyGraph(data) === "measured-zero"
                ? "0 edges measured"
                : "No observed edges"}
            </td>
          </tr>
        ) : (
          data.edges.map((e) => (
            <tr
              key={e.id}
              className={selectedEdge === e.id ? "is-selected" : undefined}
            >
              <td>{columnLabel(e, "source")}</td>
              <td>
                <button
                  type="button"
                  className="lin-link"
                  onClick={() => onEdge?.(e.id)}
                >
                  {edgeVisualLabel[edgeVisual(e)]} ({e.relationship})
                </button>
              </td>
              <td>{columnLabel(e, "target")}</td>
              <td>
                {e.confidence === null
                  ? "Not supplied"
                  : `${Math.round(e.confidence * 100)}%`}
              </td>
              <td>
                {e.evidenceRefs.length
                  ? `${e.evidenceRefs.length} reference(s)`
                  : "None recorded"}
              </td>
            </tr>
          ))
        )}
      </tbody>
    </table>
  );
}

function SidePanel({
  data,
  selectedNode,
  selectedEdge,
  onReroot,
}: {
  data: LineageGraphData;
  selectedNode?: string;
  selectedEdge?: string;
  onReroot: (id: string) => void;
}) {
  const edge = data.edges.find((e) => e.id === selectedEdge);
  const node = data.nodes.find((n) => n.id === selectedNode);
  const impact = useMemo(
    () => (node ? impactPaths(data.edges, node.id) : undefined),
    [data.edges, node],
  );
  const bound = data.truncated ? "at least " : "";
  return (
    <aside className="lin-panel" aria-label="Lineage evidence">
      {edge ? (
        <>
          <h2>Edge evidence</h2>
          <dl>
            <dt>Type</dt>
            <dd>
              <span
                className={`lin-edge-chip lin-edge-chip--${edgeVisual(edge)}`}
              >
                {edgeVisualLabel[edgeVisual(edge)]}
              </span>{" "}
              ({edge.relationship})
            </dd>
            <dt>Source</dt>
            <dd>{columnLabel(edge, "source")}</dd>
            <dt>Target</dt>
            <dd>{columnLabel(edge, "target")}</dd>
            <dt>Confidence</dt>
            <dd>
              {edge.confidence === null
                ? "Not supplied"
                : `${Math.round(edge.confidence * 100)}%`}
              {edge.confidence !== null && (
                <span className="lin-bar" aria-hidden="true">
                  <i
                    style={{ width: `${Math.round(edge.confidence * 100)}%` }}
                  />
                </span>
              )}
            </dd>
            <dt>Evidence references</dt>
            <dd>
              {edge.evidenceRefs.length ? (
                <ul>
                  {edge.evidenceRefs.map((r) => (
                    <li key={r}>
                      <code>{r}</code>
                    </li>
                  ))}
                </ul>
              ) : (
                "None recorded"
              )}
            </dd>
            <dt>Job</dt>
            <dd>{edge.jobId ?? "Not recorded"}</dd>
            <dt>Run</dt>
            <dd>{edge.runId ?? "Not recorded"}</dd>
            <dt>Provider</dt>
            <dd>{edge.provider ?? "Not recorded"}</dd>
            <dt>Observed</dt>
            <dd>{edge.observedAt ?? "Observation time unknown"}</dd>
          </dl>
        </>
      ) : node && impact ? (
        <>
          <h2>Asset</h2>
          <p className="lin-asset">{node.label}</p>
          <dl>
            <dt>Upstream assets</dt>
            <dd>
              {bound}
              {impact.upstream.size}
            </dd>
            <dt>Downstream assets</dt>
            <dd>
              {bound}
              {impact.downstream.size}
            </dd>
            <dt>Layer</dt>
            <dd>{node.id === data.rootId ? "Root" : `Depth ${node.depth}`}</dd>
          </dl>
          <p className="lin-hint">
            Highlighted: upstream sources (cyan border), downstream impact (blue
            border) and the connecting paths.
          </p>
          {node.id !== data.rootId && (
            <button
              type="button"
              className="lin-button"
              onClick={() => onReroot(node.id)}
            >
              Re-root here
            </button>
          )}
        </>
      ) : (
        <>
          <h2>Evidence</h2>
          <p>Select a node or an edge to see confidence and evidence.</p>
        </>
      )}
    </aside>
  );
}
