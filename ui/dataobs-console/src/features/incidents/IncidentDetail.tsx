import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import {
  incidentsApi,
  type IncidentDetail as Detail,
  type TimelineEvent,
} from "../../api/incidents";
import { ApiError } from "../../api";
import { useProductContext } from "../../state/context";
import { fetchLineage } from "../lineage/lineageClient";
import {
  classifyGraph,
  impactPaths,
  lineageStates,
  type LineageGraphData,
  type LineageState,
} from "../lineage/lineageModel";
import {
  confidenceText,
  incidentConfidence,
  orderTimeline,
  relatedChanges,
  type EvidenceState,
} from "./incidentModel";
import "./IncidentDetail.css";
const LineageGraph = lazy(() =>
  import("../lineage/LineageGraph").then((m) => ({ default: m.LineageGraph })),
);
type ImpactView =
  | { kind: "loading" }
  | { kind: "none" }
  | { kind: "ready"; data: LineageGraphData }
  | { kind: "failed"; state: LineageState };
function StateBanner({
  state,
  label,
  icon,
  children,
}: {
  state: EvidenceState;
  label: string;
  icon: string;
  children?: React.ReactNode;
}) {
  return (
    <div className={`inv__state inv__state--${state}`}>
      <span className="inv__state-icon" aria-hidden="true">
        {icon}
      </span>
      <strong>{label}</strong>
      {children ? <span>{children}</span> : null}
    </div>
  );
}

export function IncidentDetail() {
  const { incidentId = "" } = useParams();
  const { tenant, environment } = useProductContext();
  const [item, setItem] = useState<Detail>();
  const [events, setEvents] = useState<TimelineEvent[]>([]);
  const [status, setStatus] = useState("Loading incident…");
  const [comment, setComment] = useState("");
  const [preview, setPreview] = useState<Record<string, unknown>>();
  const [mutation, setMutation] = useState<{
    fingerprint: string;
    key: string;
  }>();
  const [submitting, setSubmitting] = useState(false);
  const [impact, setImpact] = useState<ImpactView>({ kind: "loading" });
  const [selected, setSelected] = useState<string>();
  const root = item?.affected_assets[0];
  useEffect(() => {
    if (!item) return;
    if (!root) {
      setImpact({ kind: "none" });
      return;
    }
    const ctl = new AbortController();
    setImpact({ kind: "loading" });
    // Tenant-scoped GET /api/v1/lineage/assets/{id}/graph; legacy un-scoped routes are not used.
    fetchLineage(
      {
        tenant,
        environment,
        root,
        mode: "dataset",
        column: "",
        direction: "both",
        depth: 3,
        includeStale: true,
      },
      ctl.signal,
    )
      .then((data) => setImpact({ kind: "ready", data }))
      .catch((e: unknown) => {
        if (ctl.signal.aborted) return;
        setImpact({
          kind: "failed",
          state:
            e instanceof ApiError && e.status === 404
              ? "missing"
              : "unavailable",
        });
      });
    return () => ctl.abort();
    // revision change reloads the incident, not the graph
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tenant, environment, root, item?.id]);
  const graph = impact.kind === "ready" ? impact.data : undefined;
  const downstream = useMemo(
    () =>
      graph
        ? [...impactPaths(graph.edges, graph.rootId).downstream].sort()
        : [],
    [graph],
  );
  const changes = useMemo(
    () => (graph ? relatedChanges(graph.edges) : []),
    [graph],
  );
  const ordered = useMemo(() => orderTimeline(events), [events]);
  const load = () => {
    setStatus("Loading incident…");
    Promise.all([
      incidentsApi.detail(tenant, environment, incidentId),
      incidentsApi.timeline(tenant, environment, incidentId),
    ])
      .then(([detail, timeline]) => {
        setItem(detail);
        setEvents(timeline.items);
        setStatus("");
      })
      .catch(() =>
        setStatus("Incident data is unavailable or permission was denied."),
      );
  };
  useEffect(() => {
    Promise.all([
      incidentsApi.detail(tenant, environment, incidentId),
      incidentsApi.timeline(tenant, environment, incidentId),
    ])
      .then(([detail, timeline]) => {
        setItem(detail);
        setEvents(timeline.items);
        setStatus("");
      })
      .catch(() =>
        setStatus("Incident data is unavailable or permission was denied."),
      );
  }, [tenant, environment, incidentId]);
  const mutate = (body: Record<string, unknown>) => {
    if (!item || submitting) return;
    const payload = { revision: item.revision, ...body };
    const fingerprint = JSON.stringify([
      tenant,
      environment,
      incidentId,
      payload,
    ]);
    const operation =
      mutation?.fingerprint === fingerprint
        ? mutation
        : { fingerprint, key: crypto.randomUUID() };
    setMutation(operation);
    setSubmitting(true);
    return incidentsApi
      .mutate(tenant, environment, incidentId, payload, operation.key)
      .then(() => {
        setMutation(undefined);
        return load();
      })
      .catch((error: { status?: number }) => {
        setStatus(
          error.status === 409
            ? "This incident changed. Refreshed; review it before trying again."
            : "The change could not be saved.",
        );
        load();
      })
      .finally(() => setSubmitting(false));
  };
  const confidence = item ? incidentConfidence(item) : undefined;
  const graphState = graph ? classifyGraph(graph) : undefined;
  const stateView = (s: LineageState | "observed") =>
    s === "observed"
      ? { label: "Observed", icon: "✓" }
      : { label: lineageStates[s].label, icon: lineageStates[s].icon };
  return (
    <main className="page incident-page inv" aria-labelledby="incident-title">
      <p role="status" aria-live="polite">
        {status}
      </p>
      {item && confidence ? (
        <>
          <div className="eyebrow">INCIDENTS / {item.id}</div>
          <div className="inv__head">
            <h1 id="incident-title">{item.title}</h1>
            <span className="inv__chip inv__chip--sev">{item.severity}</span>
            <span className="inv__chip">{item.state}</span>
            <span className="inv__chip">{item.owner || "Unassigned"}</span>
          </div>
          <nav aria-label="Workbench sections">
            <ul className="inv__nav">
              {[
                ["overview", "Overview"],
                ["findings", "Findings"],
                ["evidence", "Evidence"],
                ["impact", "Impact graph"],
                ["assets", "Affected Assets"],
                ["changes", "Related changes"],
                ["timeline", "Timeline"],
                ["collaboration", "Collaboration"],
                ["actions", "Automation"],
              ].map(([id, label]) => (
                <li key={id}>
                  <a href={`#${id}`}>{label}</a>
                </li>
              ))}
            </ul>
          </nav>
          <dl className="inv__kpis" aria-label="Incident summary">
            <div className="inv__kpi">
              <dt>Occurrences</dt>
              <dd>{item.occurrence_count}</dd>
            </div>
            <div className="inv__kpi">
              <dt>Affected assets</dt>
              <dd>{item.affected_asset_count}</dd>
            </div>
            <div className="inv__kpi">
              <dt>Evidence confidence</dt>
              <dd>
                <span aria-hidden="true">{confidence.icon} </span>
                {confidence.label}
              </dd>
            </div>
            <div className="inv__kpi">
              <dt>Last observed</dt>
              <dd>
                {item.last_observed_at ? (
                  <time
                    dateTime={item.last_observed_at}
                    title={item.last_observed_at}
                  >
                    {new Date(item.last_observed_at).toLocaleString()}
                  </time>
                ) : (
                  "Not observed"
                )}
              </dd>
            </div>
          </dl>
          <div className="inv__grid">
            <div className="inv__col">
              <section id="overview" className="panel">
                <h2>Overview</h2>
                <p>{item.impact_summary || "Impact is unknown."}</p>
                <h3>Severity factors</h3>
                <pre>{JSON.stringify(item.severity_factors, null, 2)}</pre>
                <p>
                  Occurrences: {item.occurrence_count}. Evidence coverage:{" "}
                  {item.evidence_coverage}.
                </p>
                {item.warnings.map((w) => (
                  <p key={w}>{w}</p>
                ))}
                <button
                  disabled={submitting}
                  onClick={() => mutate({ state: "acknowledged" })}
                >
                  Acknowledge
                </button>
              </section>
              <section id="impact" className="panel">
                <h2>Impact graph</h2>
                {impact.kind === "loading" ? (
                  <StateBanner state="unknown" label="Loading" icon="…">
                    Reading tenant-scoped lineage for {root}.
                  </StateBanner>
                ) : null}
                {impact.kind === "none" ? (
                  <StateBanner state="missing" {...stateView("missing")}>
                    No affected asset is linked, so lineage impact was not
                    evaluated.
                  </StateBanner>
                ) : null}
                {impact.kind === "failed" ? (
                  <StateBanner
                    state={impact.state}
                    {...stateView(impact.state)}
                  >
                    {impact.state === "missing"
                      ? "No lineage has been observed for this asset."
                      : "Lineage could not be read. Impact is not a measured zero."}
                  </StateBanner>
                ) : null}
                {graph && graphState ? (
                  <>
                    <StateBanner state={graphState} {...stateView(graphState)}>
                      {graph.nodes.length} nodes, {graph.edges.length} edges
                      {graph.truncated ? " (bounded sample)" : ""}.{" "}
                      {graph.warnings.join(" ")}
                    </StateBanner>
                    {graph.edges.length ? (
                      <div className="inv__graph">
                        <Suspense fallback={<p>Loading graph…</p>}>
                          <LineageGraph
                            data={graph}
                            selectedNode={selected ?? graph.rootId}
                            onSelectNode={setSelected}
                            onSelectEdge={() => undefined}
                          />
                        </Suspense>
                      </div>
                    ) : null}
                    <h3>Downstream impacted assets (accessible list)</h3>
                    {downstream.length ? (
                      <ul className="inv__list">
                        {downstream.map((id) => (
                          <li key={id}>
                            <button onClick={() => setSelected(id)}>
                              {id}
                            </button>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p>
                        {graphState === "measured-zero"
                          ? "Measured zero: no downstream consumers were observed."
                          : "No downstream assets are known from this evidence."}
                      </p>
                    )}
                  </>
                ) : null}
              </section>
              <section id="timeline" className="panel">
                <h2>Timeline</h2>
                {ordered.length ? (
                  <ol className="inv__tl">
                    {ordered.map(({ event, valid }) => (
                      <li key={event.event_id}>
                        <div className="inv__tl-meta">
                          {valid ? (
                            <time dateTime={event.timestamp}>
                              {new Date(event.timestamp).toLocaleString()}
                            </time>
                          ) : (
                            <span>Time unknown</span>
                          )}{" "}
                          · {event.event_type} · {event.actor}
                        </div>
                        <div>{event.summary}</div>
                      </li>
                    ))}
                  </ol>
                ) : (
                  <p>
                    No timeline events were recorded (missing, not a measured
                    zero).
                  </p>
                )}
              </section>
              <section id="collaboration" className="panel">
                <h2>Collaboration</h2>
                <label>
                  Add comment{" "}
                  <textarea
                    value={comment}
                    onChange={(e) => setComment(e.target.value)}
                  />
                </label>
                <button
                  disabled={!comment.trim() || submitting}
                  onClick={() => {
                    mutate({ comment });
                    setComment("");
                  }}
                >
                  Add comment
                </button>
              </section>
            </div>
            <div className="inv__col">
              <section id="evidence" className="panel">
                <h2>Evidence confidence</h2>
                <StateBanner
                  state={confidence.state}
                  label={confidence.label}
                  icon={confidence.icon}
                >
                  {confidence.reason}
                </StateBanner>
                <h3>Latest safe evidence</h3>
                {item.latest_evidence.length ? (
                  <pre>{JSON.stringify(item.latest_evidence, null, 2)}</pre>
                ) : (
                  <p>Evidence is unknown; no value has been measured.</p>
                )}
              </section>
              <section id="findings" className="panel">
                <h2>Findings</h2>
                {item.finding_references.length ? (
                  <ul className="inv__list">
                    {item.finding_references.map((id) => (
                      <li key={id}>{id}</li>
                    ))}
                  </ul>
                ) : (
                  <p>No findings are linked.</p>
                )}
              </section>
              <section id="assets" className="panel">
                <h2>Affected Assets</h2>
                {item.affected_assets.length ? (
                  <ul className="inv__list">
                    {item.affected_assets.map((asset) => (
                      <li key={asset}>{asset}</li>
                    ))}
                  </ul>
                ) : (
                  <p>No affected assets are linked.</p>
                )}
              </section>
              <section id="changes" className="panel">
                <h2>Related changes</h2>
                {impact.kind !== "ready" ? (
                  <p>
                    Change evidence comes from lineage and is not available (
                    {impact.kind === "failed" ? impact.state : impact.kind}).
                  </p>
                ) : changes.length ? (
                  <ul className="inv__list">
                    {changes.map((c) => (
                      <li key={c.id}>
                        <strong>
                          {c.source} → {c.target}
                        </strong>
                        <div className="inv__tl-meta">
                          {c.jobId ? `Job ${c.jobId}` : "Job unknown"}
                          {c.runId ? ` · Run ${c.runId}` : ""}
                          {c.provider ? ` · ${c.provider}` : ""}
                        </div>
                        <div className="inv__tl-meta">
                          {c.observedAt ? (
                            <time dateTime={c.observedAt}>
                              {new Date(c.observedAt).toLocaleString()}
                            </time>
                          ) : (
                            "Observation time unknown"
                          )}{" "}
                          · {confidenceText(c.confidence)}
                          {c.stale ? " · ◷ Stale" : ""}
                        </div>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p>No related job or run changes were observed (missing).</p>
                )}
              </section>
              <section id="actions" className="panel">
                <h2>Automation</h2>
                <p>
                  Actions are previewed only. Provider acceptance is not proof
                  of recovery, and automation never resolves this incident.
                </p>
                <p className="inv__approval">
                  Any execution needs a fresh preview and an independent human
                  approval. Execution is unavailable in this Console.
                </p>
                <button
                  disabled={!item.affected_assets[0]}
                  aria-describedby="automation-disabled-reason"
                  onClick={() =>
                    incidentsApi
                      .preview(
                        tenant,
                        environment,
                        incidentId,
                        "rerun_scan",
                        item.revision,
                        item.affected_assets[0],
                      )
                      .then(setPreview)
                  }
                >
                  Preview rerun scan
                </button>
                <p id="automation-disabled-reason">
                  {!item.affected_assets[0]
                    ? "A target is required before preview is available."
                    : "Preview has no side effects."}
                </p>
                {preview ? (
                  <div role="status" aria-live="polite">
                    <h3>Deterministic action preview</h3>
                    <p>
                      Target:{" "}
                      {String((preview.target as { type?: string }).type)} /{" "}
                      {String((preview.target as { id?: string }).id)} @{" "}
                      {String(
                        (preview.target as { revision?: string }).revision,
                      )}
                    </p>
                    <p>Affected assets: {item.affected_asset_count}</p>
                    <p>
                      Preview generation: {String(preview.preview_generation)}
                    </p>
                    <p>Expires: {String(preview.expires_at)}</p>
                    <p>Risk: {String(preview.risk)}</p>
                    <p>Provider: {String(preview.provider_state)}</p>
                    <p>Policy: {String(preview.policy_decision)}</p>
                    <p>
                      Approval required: {String(preview.approval_required)}
                    </p>
                    <p>Timeout: {String(preview.timeout_seconds)} seconds</p>
                    <p>Verification: {String(preview.verification_plan)}</p>
                    <p>Rollback: {String(preview.rollback_description)}</p>
                    <p>{String((preview.warnings as string[])[0])}</p>
                    <button disabled title="The executor is not configured.">
                      Execute unavailable
                    </button>
                  </div>
                ) : null}
              </section>
            </div>
          </div>
        </>
      ) : null}
    </main>
  );
}
