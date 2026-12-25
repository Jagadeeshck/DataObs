"""Pass/fail probes of specific product routes, kept apart from the signal classifications.

Each probe reads data the harness is known to have created, so an empty answer is a `fail`. `not_determined` means the
harness could not run the check (its request was rejected, or a step it depends on did not happen); it is never a pass.
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone
from functools import partial
from typing import Any, Callable
from urllib.parse import quote

from scripts.demo.lib.classify import Probe, harness_invalid
from scripts.demo.lib.dataobs_client import Client, poll

# Must match scripts/demo/pipeline/common.py and the Kafka settings in docker-compose.demo-pipeline.yml.
PG_NS = "postgres://postgres:5432"
KAFKA_NS = "kafka://kafka-1:9092,kafka-2:9092,kafka-3:9092"
KAFKA_CLUSTER_NAMES = ("MkU3OEVBNTcwNTJENDM2Qk", "demo-kafka")  # KRaft cluster id, observer integration_id
ROOT_ASSET = f"{PG_NS}:orders"  # input of the orders-ingest job
DOWNSTREAM_ASSET = f"{KAFKA_NS}:orders.raw"  # its output
CONSOLE_LINEAGE_KEY = "/lineage?root=demo-asset"  # ui/dataobs-console/e2e-demo/console-demo.demo.ts

STAGING = "staging"  # DATAOBS_DEVELOPMENT_ENVIRONMENT of the api-staging service
ENV_NS = "envprobe://isolation/db"  # contains "/"; names avoid the matrix entity terms
ENV_SOURCE = f"{ENV_NS}:envprobe_source"
ENV_SINK = f"{ENV_NS}:envprobe_sink"


def environment_event(environment: str) -> dict[str, Any]:
    """Source and sink are shared by both environments; `envprobe_<env>_*` datasets exist in one environment only."""

    def dataset(name: str, facets: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"namespace": ENV_NS, "name": name, "facets": facets or {}}

    only = f"envprobe_{environment}_only"
    column = {"fields": {"id": {"inputFields": [{"namespace": ENV_NS, "name": only, "field": "id"}]}}}
    return {
        "eventType": "COMPLETE",
        "eventTime": datetime.now(timezone.utc).isoformat(),
        "producer": "https://github.com/Jagadeeshck/DataObs/scripts/demo/verify",
        "schemaURL": "https://openlineage.io/spec/2-0-2/OpenLineage.json",
        "run": {"runId": str(uuid.uuid4())},
        "job": {"namespace": "dataobs-demo", "name": "envprobe"},
        "inputs": [dataset("envprobe_source"), dataset(only)],
        "outputs": [dataset("envprobe_sink", {"columnLineage": column}), dataset(f"envprobe_{environment}_out")],
    }


def _asset(asset_id: str, encoded: bool = True) -> str:
    return quote(asset_id, safe="") if encoded else asset_id  # `encoded` is what the Console's encodeURIComponent sends


# (probe id, path, asset the answer must name for environment `{env}`)
ISOLATION_ROUTES = (
    ("LP-ENV-DOWNSTREAM", f"/api/v1/lineage/{_asset(ENV_SOURCE)}/downstream", "envprobe_{env}_out"),
    ("LP-ENV-UPSTREAM", f"/api/v1/lineage/{_asset(ENV_SINK)}/upstream", "envprobe_{env}_only"),
    ("LP-ENV-IMPACT", f"/api/v1/lineage/{_asset(ENV_SOURCE)}/impact", "envprobe_{env}_out"),
    ("LP-ENV-COLUMN", f"/api/v1/lineage/{_asset(ENV_SINK)}/columns/id/upstream", "envprobe_{env}_only"),
    ("LP-ENV-ASSET", f"/api/data-observability/assets/{_asset(ENV_SOURCE)}/lineage", "envprobe_{env}_out"),
    ("LP-ENV-GRAPH", f"/api/v1/lineage/assets/{_asset(ENV_SOURCE)}/graph", "envprobe_{env}_out"),
    ("LP-ENV-ASSET-IMPACT", f"/api/v1/lineage/assets/{_asset(ENV_SOURCE)}/impact", "envprobe_{env}_out"),
)


def _entry(probe_id: str, title: str, result: str, note: str) -> dict[str, Any]:
    return {"id": probe_id, "title": title, "result": result, "note": note}


def _could_not_ask(probe: Probe) -> bool:
    return harness_invalid(probe) or probe.text.startswith("request skipped")


def _items(payload: Any, key: str) -> list[dict[str, Any]]:
    items = payload.get(key) if isinstance(payload, dict) else None
    return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []


def _has_edge(payload: Any) -> bool:
    return any(
        e.get("source_asset_id") == ROOT_ASSET and e.get("target_asset_id") == DOWNSTREAM_ASSET
        for e in _items(payload, "edges")
    )


def _names_downstream(payload: Any) -> bool:
    return any(a.get("asset_id") == DOWNSTREAM_ASSET for a in _items(payload, "affected_assets"))


def _checked(
    probe_id: str,
    title: str,
    read: Callable[[], Probe],
    good: Callable[[Any], bool],
    expected: str,
    wait: dict[str, Any],
) -> tuple[dict[str, Any], Probe]:
    probe, ok = poll(read, lambda p: p.ok and good(p.payload), **wait)
    result = "pass" if ok else ("not_determined" if _could_not_ask(probe) else "fail")
    seen = f"HTTP {probe.status}" if probe.ok else probe.text[:120]
    note = f"{seen}; {expected} {'returned' if ok else 'NOT returned'}; {probe.ref}"
    return _entry(probe_id, title, result, note), probe


def lineage_probes(client: Client, wait: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    expected = f"edge {ROOT_ASSET} -> orders.raw"
    for probe_id, encoded, suffix in (
        ("LP-GRAPH", True, "graph"),
        ("LP-IMPACT", True, "impact"),
        ("LP-SLASH-GRAPH", False, "graph"),
        ("LP-SLASH-IMPACT", False, "impact"),
    ):
        path = f"/api/v1/lineage/assets/{_asset(ROOT_ASSET, encoded)}/{suffix}"
        form = "percent-encoded" if encoded else "raw"
        entry, _ = _checked(
            probe_id,
            f"Explorer /{suffix} for an asset ID containing '/', {form}",
            partial(client.get_api, path),
            _has_edge,
            expected,
            wait,
        )
        out.append(entry)

    title_post, title_get = "POST impact analysis", "GET the stored impact analysis"
    key = {"Idempotency-Key": f"demo-{uuid.uuid4()}"}
    posted = client.post_api("/api/v1/lineage/impact-analyses", {"root_asset_id": ROOT_ASSET}, key)
    analysis_id = posted.payload.get("analysis_id") if posted.ok and isinstance(posted.payload, dict) else None
    good = posted.ok and bool(analysis_id) and _names_downstream(posted.payload)
    result = "pass" if good else ("not_determined" if _could_not_ask(posted) else "fail")
    seen = f"HTTP {posted.status}" if posted.ok else posted.text[:120]
    out.append(
        _entry(
            "LP-ANALYSIS-POST",
            title_post,
            result,
            f"{seen}; analysis_id {'present' if analysis_id else 'absent'}; orders.raw "
            f"{'listed' if _names_downstream(posted.payload) else 'NOT listed'} in affected_assets",
        )
    )
    if not analysis_id:
        out.append(_entry("LP-ANALYSIS-GET", title_get, "not_determined", "POST returned no analysis_id to read"))
        return out
    entry, _ = _checked(
        "LP-ANALYSIS-GET",
        title_get,
        lambda: client.get_api(f"/api/v1/lineage/impact-analyses/{_asset(str(analysis_id))}"),
        lambda body: _names_downstream(body) and body.get("analysis_id") == analysis_id,
        f"analysis {analysis_id} listing orders.raw",
        wait,
    )
    out.append(entry)
    return out


def _read_until(read: Callable[[], Probe], marker: str, wait: dict[str, Any]) -> tuple[Probe, bool]:
    return poll(read, lambda p: p.ok and marker in p.text, **wait)


def isolation_probes(client: Client, other: Client, wait: dict[str, Any]) -> list[dict[str, Any]]:
    """Two environments of one tenant. Each must return its own edges (positive control) and none of the other's."""
    sides = (client, other)
    title = "Environment isolation"
    for side in sides:
        posted = side.post_api("/api/v1/openlineage/events", environment_event(side.environment))
        if not posted.ok:
            note = f"setup: ingest for environment {side.environment} not accepted ({posted.text[:120]})"
            return [_entry(i, f"{title} {p}", "not_determined", note) for i, p, _ in ISOLATION_ROUTES]
    out = []
    for probe_id, path, marker in ISOLATION_ROUTES:
        missing: list[str] = []
        leaked: list[str] = []
        unasked: list[str] = []
        for mine, theirs in (sides, sides[::-1]):
            own, foreign = marker.format(env=mine.environment), f"envprobe_{theirs.environment}_"
            probe, ok = _read_until(partial(mine.get_api, path), own, wait)
            if probe.ok and foreign in probe.text:
                leaked.append(f"{mine.environment} returned {theirs.environment} data")
            if not ok:
                seen = f"HTTP {probe.status}" if probe.ok else probe.text[:80]
                (unasked if _could_not_ask(probe) else missing).append(f"{mine.environment}: {own} absent ({seen})")
        result = "fail" if leaked or missing else ("not_determined" if unasked else "pass")
        note = "; ".join(leaked + missing + unasked) or (
            f"{client.environment} and {other.environment} each returned their own edges and none of the other's"
        )
        out.append(_entry(probe_id, f"{title} {path}", result, note))
    return out


def kafka_probe(client: Client, wait: dict[str, Any]) -> list[dict[str, Any]]:
    """Positive control: the demo's own Kafka cluster, which the harness's kafka-observer collects."""

    def has_cluster(body: Any) -> bool:
        return any(
            item.get("tenant_id", client.tenant) == client.tenant
            and any(item.get(k) in KAFKA_CLUSTER_NAMES for k in ("id", "cluster_id", "name", "integration_id"))
            for item in _items(body, "items")
        )

    entry, _ = _checked(
        "KP-CLUSTERS",
        "Kafka cluster list returns the demo cluster",
        lambda: client.get_api("/api/v1/kafka/clusters"),
        has_cluster,
        "demo cluster",
        wait,
    )
    stored = client.es_probe("dataobs-kafka-clusters-v1")
    entry[
        "note"
    ] += f"; observer documents in dataobs-kafka-clusters-v1: {stored.doc_count if stored.ok else stored.text}"
    return [entry]


def console_probe(console: dict[str, Any] | None) -> list[dict[str, Any]]:
    title = "Console lineage explorer with a root asset selected"
    route = (console or {}).get(CONSOLE_LINEAGE_KEY)
    if route is None:
        return [_entry("LP-CONSOLE", title, "not_determined", "Playwright recorded no result for this view")]
    note = f"{route.get('reason')}; screenshot {route.get('screenshot') or 'none'}"
    return [_entry("LP-CONSOLE", title, "pass" if route.get("ok") else "fail", note)]


def run_route_probes(
    client: Client,
    other: Client,
    console: dict[str, Any] | None = None,
    deadline_s: float = 30.0,
    interval_s: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    wait: dict[str, Any] = {"deadline_s": deadline_s, "interval_s": interval_s, "sleep": sleep}
    groups: tuple[tuple[str, Callable[[], list[dict[str, Any]]]], ...] = (
        ("LP-LINEAGE", lambda: lineage_probes(client, wait)),
        ("LP-ENV", lambda: isolation_probes(client, other, wait)),
        ("KP-CLUSTERS", lambda: kafka_probe(client, wait)),
        ("LP-CONSOLE", lambda: console_probe(console)),
    )
    out: list[dict[str, Any]] = []
    for name, run in groups:
        try:
            out.extend(run())
        except Exception as exc:  # noqa: BLE001 - a harness defect must not lose the run's other evidence
            out.append(_entry(name, "Probe group", "not_determined", f"harness error: {type(exc).__name__}"))
    return out
