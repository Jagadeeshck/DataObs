"""Postgres orders -> Kafka orders.raw in micro-runs. Each run emits OpenLineage START and COMPLETE/FAIL plus OTel."""

from __future__ import annotations

import json
import time
from typing import Any

from common import (
    KAFKA_NS,
    PG_NS,
    TOPIC_RAW,
    Telemetry,
    dataset,
    env,
    kafka_conf,
    lineage_event,
    log,
    new_run_id,
    now_iso,
    pg,
    post_lineage,
    quality_facet,
    schema_facet,
    to_json,
    wait_for,
)
from confluent_kafka import Producer

JOB = "orders-ingest"
PG_TYPES = {23: "int4", 20: "int8", 25: "text", 1700: "numeric", 1184: "timestamptz", 1043: "varchar"}


def attrs_valid(value: Any) -> bool:
    if value in (None, ""):
        return True
    try:
        json.loads(value)
        return True
    except ValueError:
        return False


def main() -> None:
    conn = wait_for(pg, "postgres")
    producer = Producer(kafka_conf({"client.id": "orders-ingest", "enable.idempotence": True, "acks": "all"}))
    tel = Telemetry("orders-ingest")
    interval = float(env("INGEST_INTERVAL_S", "5"))
    while True:
        last = conn.execute("SELECT last_order_id FROM ingest_checkpoint WHERE id=1").fetchone()[0]
        cur = conn.execute("SELECT * FROM orders WHERE order_id > %s ORDER BY order_id LIMIT 500", (last,))
        columns = [(d.name, PG_TYPES.get(d.type_code, str(d.type_code))) for d in cur.description]
        rows = [dict(zip([c for c, _ in columns], r)) for r in cur.fetchall()]
        if not rows:
            time.sleep(interval)
            continue
        run_id = new_run_id()
        inputs = [dataset(PG_NS, "orders", schema_facet(columns))]
        outputs = [dataset(KAFKA_NS, TOPIC_RAW)]
        post_lineage(lineage_event("START", JOB, run_id, inputs, outputs))
        bad = 0
        nulls = sum(1 for r in rows if r.get("customer_id") is None)
        with tel.span(
            "orders-ingest.batch",
            **{
                "messaging.system": "kafka",
                "messaging.destination.name": TOPIC_RAW,
                "db.system": "postgresql",
                "batch.size": len(rows),
            },
        ):
            for row in rows:
                if not attrs_valid(row.get("attrs")):
                    bad += 1
                row["event_time"] = now_iso()
                producer.produce(
                    TOPIC_RAW,
                    key=str(row["order_id"]),
                    value=to_json(row),
                    headers={"event_time": row["event_time"], "source": "orders-ingest"},
                )
            producer.flush(30)
        conn.execute("UPDATE ingest_checkpoint SET last_order_id=%s WHERE id=1", (rows[-1]["order_id"],))
        tel.count("demo.ingest.records", len(rows), topic=TOPIC_RAW)
        facets = {"hop": "postgres->orders.raw"}
        done = [dataset(KAFKA_NS, TOPIC_RAW, quality_facet(len(rows), {"customer_id": nulls}))]
        if bad:  # invalid payloads were forwarded; the run is reported FAILED so the failure is visible
            tel.count("demo.ingest.invalid", bad)
            post_lineage(
                lineage_event(
                    "FAIL",
                    JOB,
                    run_id,
                    inputs,
                    done,
                    {
                        "errorMessage": {
                            "_producer": "demo",
                            "_schemaURL": "x",
                            "message": f"{bad} invalid attrs payloads",
                            "programmingLanguage": "python",
                        }
                    },
                )
            )
        else:
            post_lineage(lineage_event("COMPLETE", JOB, run_id, inputs, done))
        log("ingest", f"published {len(rows)} rows (nulls={nulls}, invalid={bad}) {facets}")
        time.sleep(interval)


if __name__ == "__main__":
    main()
