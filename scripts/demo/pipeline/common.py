"""Shared helpers for the demo pipeline roles. Runs inside the pipeline image (flat imports)."""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg
import requests

PRODUCER = "https://github.com/Jagadeeshck/DataObs/scripts/demo/pipeline"
SCHEMA_URL = "https://openlineage.io/spec/2-0-2/OpenLineage.json"
JOB_NAMESPACE = "dataobs-demo"
PG_NS = "postgres://postgres:5432"
KAFKA_NS = "kafka://kafka-1:9092,kafka-2:9092,kafka-3:9092"
ES_NS = "elasticsearch://elasticsearch:9200"
TOPIC_RAW, TOPIC_ENRICHED, TOPIC_DLQ = "orders.raw", "orders.enriched", "orders.dlq"
GROUP = "orders-enricher"
ES_SINK_INDEX = "demo-orders-enriched"


def env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None:
        sys.exit(f"missing environment variable {name}")
    return value


def log(role: str, message: str) -> None:
    print(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} [{role}] {message}", flush=True)


def pg() -> psycopg.Connection:
    return psycopg.connect(
        host=env("PGHOST", "postgres"),
        dbname=env("PGDATABASE", "orders"),
        user=env("PGUSER", "demo"),
        password=env("PGPASSWORD"),
        autocommit=True,
        application_name=env("PGAPPNAME", "demo-pipeline"),
    )


def wait_for(fn: Any, what: str, attempts: int = 60, delay: float = 2.0) -> Any:
    for _ in range(attempts):
        try:
            return fn()
        except Exception:  # noqa: BLE001 - startup races are expected
            time.sleep(delay)
    sys.exit(f"timed out waiting for {what}")


def control(conn: psycopg.Connection, key: str, default: str) -> str:
    row = conn.execute("SELECT value FROM demo_control WHERE key=%s", (key,)).fetchone()
    return row[0] if row else default


def kafka_conf(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"bootstrap.servers": env("KAFKA_BOOTSTRAP", "kafka-1:9092,kafka-2:9092,kafka-3:9092"), **(extra or {})}


def now_iso(offset_hours: float = 0.0) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=offset_hours)).isoformat()


def schema_facet(fields: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "schema": {
            "_producer": PRODUCER,
            "_schemaURL": SCHEMA_URL + "#/$defs/SchemaDatasetFacet",
            "fields": [{"name": n, "type": t} for n, t in fields],
        }
    }


def quality_facet(rows: int, null_counts: dict[str, int]) -> dict[str, Any]:
    return {
        "dataQualityMetrics": {
            "_producer": PRODUCER,
            "_schemaURL": SCHEMA_URL + "#/$defs/DataQualityMetricsInputDatasetFacet",
            "rowCount": rows,
            "columnMetrics": {c: {"nullCount": n} for c, n in null_counts.items()},
        }
    }


def dataset(namespace: str, name: str, facets: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"namespace": namespace, "name": name, "facets": facets or {}}


def lineage_event(
    event_type: str,
    job: str,
    run_id: str,
    inputs: list[dict[str, Any]],
    outputs: list[dict[str, Any]],
    run_facets: dict[str, Any] | None = None,
    nominal_hours_ago: float | None = None,
) -> dict[str, Any]:
    facets = dict(run_facets or {})
    if nominal_hours_ago is not None:
        facets["nominalTime"] = {
            "_producer": PRODUCER,
            "_schemaURL": SCHEMA_URL + "#/$defs/NominalTimeRunFacet",
            "nominalStartTime": now_iso(nominal_hours_ago),
        }
    return {
        "eventType": event_type,
        "eventTime": now_iso(),
        "producer": PRODUCER,
        "schemaURL": SCHEMA_URL,
        "run": {"runId": run_id, "facets": facets},
        "job": {"namespace": JOB_NAMESPACE, "name": job, "facets": {}},
        "inputs": inputs,
        "outputs": outputs,
    }


def post_lineage(event: dict[str, Any], api_url: str | None = None) -> bool:
    """POST to the DataObs OpenLineage ingest. Failure is logged and returned, never raised: it is a finding."""
    url = (api_url or env("DATAOBS_API_URL", "http://api:8080")) + "/api/v1/openlineage/events"
    try:
        resp = requests.post(url, json=event, timeout=10)
        if resp.status_code // 100 != 2:
            log(
                "lineage",
                f"POST {event['job']['name']} {event['eventType']} -> HTTP {resp.status_code}: {resp.text[:200]}",
            )
            return False
        return True
    except requests.RequestException as exc:
        log("lineage", f"POST failed: {type(exc).__name__}")
        return False


def new_run_id() -> str:
    return str(uuid.uuid4())


def to_json(value: Any) -> str:
    return json.dumps(value, default=str, separators=(",", ":"))


class Telemetry:
    """OTLP metrics + spans. Disabled (with a log line) when the SDK or endpoint is unavailable."""

    def __init__(self, service: str) -> None:
        self.counters: dict[str, Any] = {}
        self.tracer: Any = None
        self.meter: Any = None
        try:
            from opentelemetry import metrics, trace
            from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            from opentelemetry.sdk.metrics import MeterProvider
            from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            endpoint = env("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel-collector:4318")
            resource = Resource.create({"service.name": service, "dataobs.tenant_id": "acme-retail"})
            provider = TracerProvider(resource=resource)
            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint + "/v1/traces")))
            trace.set_tracer_provider(provider)
            reader = PeriodicExportingMetricReader(
                OTLPMetricExporter(endpoint=endpoint + "/v1/metrics"), export_interval_millis=10000
            )
            metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[reader]))
            self.tracer, self.meter = trace.get_tracer(service), metrics.get_meter(service)
        except Exception as exc:  # noqa: BLE001
            log(service, f"telemetry disabled: {type(exc).__name__}")

    def count(self, name: str, value: int = 1, **attrs: str) -> None:
        if self.meter is None:
            return
        if name not in self.counters:
            self.counters[name] = self.meter.create_counter(name)
        self.counters[name].add(value, attrs)

    def span(self, name: str, **attrs: Any) -> Any:
        if self.tracer is None:
            from contextlib import nullcontext

            return nullcontext()
        return self.tracer.start_as_current_span(name, attributes=attrs)
