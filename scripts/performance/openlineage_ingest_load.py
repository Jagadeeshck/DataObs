"""Replay deterministic OpenLineage events against a DataObs API while probing health/auth latency.

Usage:
  DATAOBS_API_TOKEN=... python scripts/performance/openlineage_ingest_load.py \
      --api-url http://localhost:18080 --rate 4 --duration 60 --out /tmp/ol.json \
      [--verify --es-url http://localhost:9200]

``--rate`` is events/s. The reduced demo profile emits START+COMPLETE per micro-run, so 2 runs/s = 4 events/s.
Run verification against a fresh Elasticsearch/tenant: counts are tenant-wide, not per-run.
Standard library only.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

PRODUCER = "https://dataobs.example/load-test"
COLUMNS = ("order_id", "customer_id", "amount")


def percentile(values: List[float], pct: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return ordered[rank - 1]


def summarize(samples: List[float], timeouts: int = 0) -> Dict[str, Any]:
    return {
        "count": len(samples),
        "p50": percentile(samples, 50),
        "p95": percentile(samples, 95),
        "max": max(samples) if samples else None,
        "timeouts": timeouts,
    }


def _schema(columns) -> Dict[str, Any]:
    return {"schema": {"fields": [{"name": c, "type": "string"} for c in columns]}}


def make_events(pair_index: int, datasets: int, event_time: str, namespace: str = "loadtest") -> List[Dict[str, Any]]:
    """START + COMPLETE for one run. Datasets/jobs repeat every ``datasets`` pairs, runIds are unique."""
    k = pair_index % datasets
    src = {"namespace": namespace, "name": f"in_{k}", "facets": _schema(COLUMNS)}
    lineage = {
        "fields": {c: {"inputFields": [{"namespace": namespace, "name": f"in_{k}", "field": c}]} for c in COLUMNS[:2]}
    }
    dst = {"namespace": namespace, "name": f"out_{k}", "facets": {**_schema(COLUMNS), "columnLineage": lineage}}
    run_id = f"00000000-0000-4000-8000-{pair_index:012d}"
    events = []
    for event_type in ("START", "COMPLETE"):
        events.append(
            {
                "eventType": event_type,
                "eventTime": event_time,
                "producer": PRODUCER,
                "schemaURL": "https://openlineage.io/spec/2-0-2/OpenLineage.json",
                "run": {"runId": run_id, "facets": {}},
                "job": {"namespace": namespace, "name": f"job_{k}", "facets": {}},
                "inputs": [src],
                "outputs": [dst],
            }
        )
    return events


def expected_counts(pairs: int, datasets: int) -> Dict[str, int]:
    distinct = min(pairs, datasets)
    return {
        "raw_events": pairs * 2,
        "assets": distinct * 2,
        "columns": distinct * 2 * len(COLUMNS),
        "lineage_edges": distinct,
        "column_edges": distinct * 2,
    }


def _request(url: str, headers: Dict[str, str], body: Optional[bytes], timeout: float):
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body is not None else "GET")
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (operator-supplied URL)
            resp.read()
            return resp.status, time.perf_counter() - start
    except urllib.error.HTTPError as exc:
        return exc.code, time.perf_counter() - start
    except Exception:  # timeout / connection reset
        return None, time.perf_counter() - start


def run_load(args: argparse.Namespace) -> Dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    if args.token:
        headers["Authorization"] = f"Bearer {args.token}"
    if args.tenant:
        headers["X-DataObs-Tenant"] = args.tenant
    if args.environment:
        headers["X-DataObs-Environment"] = args.environment
    stop = threading.Event()
    probes: Dict[str, Dict[str, Any]] = {p: {"ok": [], "timeouts": 0, "non200": 0} for p in args.probe_paths}

    def prober() -> None:
        while not stop.is_set():
            for path in args.probe_paths:
                status, elapsed = _request(args.api_url + path, headers, None, 5.0)
                if status is None:
                    probes[path]["timeouts"] += 1
                else:
                    probes[path]["ok"].append(elapsed)
                    if status != 200:
                        probes[path]["non200"] += 1
            stop.wait(0.25)

    ingest_lat: List[float] = []
    statuses: Dict[str, int] = {}
    lock = threading.Lock()

    def send(event: Dict[str, Any]) -> None:
        status, elapsed = _request(
            args.api_url + "/api/v1/openlineage/events", headers, json.dumps(event).encode(), 120
        )
        with lock:
            ingest_lat.append(elapsed)
            key = str(status)
            statuses[key] = statuses.get(key, 0) + 1

    probe_thread = threading.Thread(target=prober, daemon=True)
    probe_thread.start()
    interval = 1.0 / args.rate
    total = int(args.rate * args.duration)
    event_time = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    pending: List[Dict[str, Any]] = []
    pair = 0
    started = time.perf_counter()
    pool = ThreadPoolExecutor(max_workers=args.workers)
    futures = []
    for i in range(total):
        if not pending:
            pending = make_events(pair, args.datasets, event_time)
            pair += 1
        futures.append(pool.submit(send, pending.pop(0)))
        delay = started + (i + 1) * interval - time.perf_counter()
        if delay > 0:
            time.sleep(delay)
    drain_deadline = time.perf_counter() + args.max_drain
    for fut in futures:
        try:
            fut.result(timeout=max(0.0, drain_deadline - time.perf_counter()))
        except Exception:  # still in flight after the drain budget (or failed): reported via counts below
            pass
    pool.shutdown(wait=False, cancel_futures=True)
    stop.set()
    probe_thread.join(timeout=10)
    pairs = math.ceil(total / 2)
    return {
        "config": {k: v for k, v in vars(args).items() if k not in {"token", "es_password"}},
        "events_sent": total,
        "events_completed": len(ingest_lat),
        "ingest": {"status_counts": statuses, **summarize(ingest_lat)},
        "probes": {p: {**summarize(v["ok"], v["timeouts"]), "non200": v["non200"]} for p, v in probes.items()},
        "expected": expected_counts(pairs, args.datasets) if total % 2 == 0 else None,
    }


def verify(args: argparse.Namespace, expected: Dict[str, int]) -> Dict[str, Any]:
    auth: Dict[str, str] = {"Content-Type": "application/json"}
    if args.es_password:
        import base64

        auth["Authorization"] = "Basic " + base64.b64encode(f"{args.es_user}:{args.es_password}".encode()).decode()
    tenant = args.tenant or "default"

    def es(method: str, path: str, body: Optional[dict] = None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(args.es_url + path, data=data, headers=auth, method=method)
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            return json.loads(resp.read())

    es("POST", "/_refresh")
    flt = {"query": {"term": {"tenant_id": tenant}}}
    targets = {
        "raw_events": "logs-dataobs.openlineage-default",
        "assets": f"dataobs-assets-v1-{tenant}",
        "columns": f"dataobs-columns-v1-{tenant}",
        "lineage_edges": f"dataobs-lineage-edges-v1-{tenant}",
        "column_edges": "dataobs-column-lineage-edges-v1",
    }

    def count(index: str) -> int:
        try:
            return int(es("POST", f"/{index}/_count", flt)["count"])
        except urllib.error.HTTPError as exc:
            if exc.code == 404:  # index never created: nothing landed
                return 0
            raise

    actual = {name: count(index) for name, index in targets.items()}
    return {"actual": actual, "expected": expected, "match": actual == expected}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api-url", default="http://localhost:8080")
    ap.add_argument("--token", default=os.environ.get("DATAOBS_API_TOKEN", ""))
    ap.add_argument("--tenant", default="")
    ap.add_argument("--environment", default="")
    ap.add_argument("--rate", type=float, default=4.0, help="events/s (reduced demo profile: 2 runs/s = 4 events/s)")
    ap.add_argument("--duration", type=float, default=60.0)
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--datasets", type=int, default=20, help="distinct input/output dataset pairs and jobs")
    ap.add_argument("--probe-paths", nargs="+", default=["/health", "/readyz", "/api/v1/auth/config"])
    ap.add_argument("--max-drain", type=float, default=300.0, help="seconds to wait for in-flight events after sending")
    ap.add_argument("--out", default="")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--es-url", default="http://localhost:9200")
    ap.add_argument("--es-user", default=os.environ.get("ELASTICSEARCH_USERNAME", "elastic"))
    ap.add_argument("--es-password", default=os.environ.get("ELASTICSEARCH_PASSWORD", ""))
    args = ap.parse_args()
    result = run_load(args)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2, default=str)
    if args.verify and result["expected"]:
        time.sleep(1)
        result["verify"] = verify(args, result["expected"])
    text = json.dumps(result, indent=2, default=str)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
