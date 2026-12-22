import { useEffect, useMemo, useState } from "react";
import {
  api,
  type ConsumerGroup,
  type StreamResponse,
  type ThroughputSeries,
} from "../../api/client";
import {
  TopologyGraph,
  stateTokens,
  type StateName,
  type TopologyNode,
} from "../../visualization";
import {
  buildStreamTopology,
  type ProducerApplication,
  type Section,
} from "./streamTopologyModel";
import "./streamTopology.css";

const legendOrder: StateName[] = [
  "healthy",
  "warning",
  "critical",
  "measured-zero",
  "missing",
  "stale",
  "unavailable",
  "partial",
  "unknown",
  "error",
];

const asRecord = (value: unknown) =>
  value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;

/** Applications are untyped in the API: keep only rows that explicitly say they produce. */
export function parseProducers(data: unknown): ProducerApplication[] {
  if (!Array.isArray(data)) return [];
  const seen = new Set<string>();
  const out: ProducerApplication[] = [];
  for (const row of data) {
    const r = asRecord(row);
    if (!r) continue;
    const role = String(r.role ?? r.type ?? "").toLowerCase();
    if (!role.includes("producer")) continue;
    const id = [r.application_id, r.client_id, r.name, r.id].find(
      (v) => typeof v === "string" && v,
    ) as string | undefined;
    if (!id || seen.has(id)) continue;
    seen.add(id);
    out.push({ id, label: id });
  }
  return out;
}

function section<T>(
  response: StreamResponse,
  pick: (r: StreamResponse) => T,
): Section<T> {
  return {
    kind: "ok",
    data: pick(response),
    dataStatus: response.data_status,
    observedAt: response.observed_at,
  };
}

const failure = (cause: unknown): Section<never> => ({
  kind: "error",
  message: cause instanceof Error ? cause.message : "Unable to load evidence",
});

/** Producers → topic → consumer groups, with lag and throughput on the edges. */
export function StreamTopology({
  tenant,
  environment,
  topic,
  now = () => Date.now(),
}: {
  tenant: string;
  environment: string;
  topic: string;
  now?: () => number;
}) {
  const [groups, setGroups] = useState<Section<ConsumerGroup[]>>({
    kind: "loading",
  });
  const [throughput, setThroughput] = useState<Section<ThroughputSeries>>({
    kind: "loading",
  });
  const [producers, setProducers] = useState<Section<ProducerApplication[]>>({
    kind: "loading",
  });
  const [selected, setSelected] = useState<TopologyNode>();
  useEffect(() => {
    const controller = new AbortController();
    const read = (name: string) =>
      api.streamSection(
        tenant,
        environment,
        "streams",
        topic,
        name,
        controller.signal,
      );
    setGroups({ kind: "loading" });
    setThroughput({ kind: "loading" });
    setProducers({ kind: "loading" });
    const guard =
      <T,>(set: (v: Section<T>) => void) =>
      (cause: unknown) => {
        if (!controller.signal.aborted) set(failure(cause));
      };
    read("consumer-groups")
      .then((r) =>
        setGroups(
          section(r, (x) =>
            Array.isArray(x.data) ? (x.data as ConsumerGroup[]) : [],
          ),
        ),
      )
      .catch(guard(setGroups));
    read("throughput")
      .then((r) =>
        setThroughput(
          section(r, (x) => (asRecord(x.data) ?? {}) as ThroughputSeries),
        ),
      )
      .catch(guard(setThroughput));
    read("applications")
      .then((r) => setProducers(section(r, (x) => parseProducers(x.data))))
      .catch(guard(setProducers));
    return () => controller.abort();
  }, [tenant, environment, topic]);

  const model = useMemo(
    () =>
      buildStreamTopology({
        topic,
        groups,
        throughput,
        producers,
        now: now(),
      }),
    // `now` is read once per data change so the graph does not re-layout on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [topic, groups, throughput, producers],
  );
  const loading = [groups, throughput, producers].some(
    (s) => s.kind === "loading",
  );
  return (
    <section
      className="stream-topology"
      aria-labelledby="stream-topology-title"
      aria-busy={loading}
    >
      <h3 id="stream-topology-title">Producers, topic and consumer groups</h3>
      <dl className="stream-topology__rates">
        {(
          [
            ["Producer rate (topic total)", model.producerRate],
            ["Consumer rate (topic total)", model.consumerRate],
          ] as const
        ).map(([name, value]) => (
          <div key={name} data-state={value.state}>
            <dt>{name}</dt>
            <dd>
              <span
                className="stream-topology__state"
                data-state={value.state}
                aria-hidden="true"
              >
                {stateTokens[value.state].icon}
              </span>{" "}
              {value.text} <small>({stateTokens[value.state].label})</small>
            </dd>
          </div>
        ))}
      </dl>
      <TopologyGraph
        label={`Data flow for topic ${topic}`}
        nodes={model.nodes}
        edges={model.edges}
        truncated={model.truncated}
        layout="layered"
        onSelect={setSelected}
      />
      {selected && (
        <p role="status" className="stream-topology__selected">
          Selected: <strong>{selected.label}</strong> ({selected.kind}
          {selected.state ? `, ${stateTokens[selected.state].label}` : ""})
        </p>
      )}
      {model.notes.map((note) => (
        <p key={note} className="stream-topology__note">
          {note}
        </p>
      ))}
      <ul
        className="stream-topology__legend"
        aria-label="Evidence state legend"
      >
        {legendOrder.map((state) => (
          <li key={state} data-state={state}>
            <span aria-hidden="true">{stateTokens[state].icon}</span>{" "}
            {stateTokens[state].label}
          </li>
        ))}
      </ul>
    </section>
  );
}
