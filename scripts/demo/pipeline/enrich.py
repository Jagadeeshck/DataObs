"""Consumer group orders-enricher: orders.raw -> orders.enriched + Elasticsearch sink + Postgres orders_curated."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import requests
from common import (
    ES_NS,
    ES_SINK_INDEX,
    GROUP,
    KAFKA_NS,
    PG_NS,
    TOPIC_DLQ,
    TOPIC_ENRICHED,
    TOPIC_RAW,
    Telemetry,
    control,
    dataset,
    env,
    kafka_conf,
    lineage_event,
    log,
    new_run_id,
    pg,
    post_lineage,
    to_json,
    wait_for,
)
from confluent_kafka import Consumer, Producer

JOB = "orders-enrich"


def tier(amount: float) -> str:
    return "gold" if amount >= 500 else "silver" if amount >= 100 else "bronze"


def main() -> None:
    conn = wait_for(pg, "postgres")
    consumer = Consumer(
        kafka_conf(
            {
                "group.id": GROUP,
                "enable.auto.commit": False,
                "auto.offset.reset": "earliest",
                "client.id": "orders-enricher",
            }
        )
    )
    producer = Producer(kafka_conf({"client.id": "orders-enricher", "enable.idempotence": True}))
    consumer.subscribe([TOPIC_RAW])
    es_url, es_auth = env("ELASTICSEARCH_URL", "http://elasticsearch:9200"), ("elastic", env("ELASTIC_PASSWORD"))
    tel = Telemetry("orders-enrich")
    inputs = [dataset(KAFKA_NS, TOPIC_RAW)]
    outputs = [dataset(KAFKA_NS, TOPIC_ENRICHED), dataset(ES_NS, ES_SINK_INDEX), dataset(PG_NS, "orders_curated")]
    throttle_ms, last_ctl, handled, bad = 0, 0.0, 0, 0
    run_seconds = float(env("ENRICH_RUN_SECONDS", "60"))
    run_id, run_start = new_run_id(), time.monotonic()
    post_lineage(lineage_event("START", JOB, run_id, inputs, outputs))
    while True:
        if time.monotonic() - last_ctl > 5:
            throttle_ms, last_ctl = int(control(conn, "enrich_throttle_ms", "0")), time.monotonic()
        if (
            time.monotonic() - run_start > run_seconds and handled
        ):  # a run per minute so the job has a visible run history
            post_lineage(lineage_event("COMPLETE", JOB, run_id, inputs, outputs))
            run_id, run_start, handled, bad = new_run_id(), time.monotonic(), 0, 0
            post_lineage(lineage_event("START", JOB, run_id, inputs, outputs))
        msg = consumer.poll(1.0)
        if msg is None or msg.error():
            continue
        started = time.monotonic()
        try:
            row = json.loads(msg.value())
            json.loads(row.get("attrs") or "{}")
        except ValueError as exc:
            bad += 1
            producer.produce(
                TOPIC_DLQ,
                key=msg.key(),
                value=msg.value(),
                headers={"error": type(exc).__name__, "source_offset": str(msg.offset())},
            )
            producer.poll(0)
            tel.count("demo.enrich.dlq", 1, topic=TOPIC_DLQ)
            consumer.commit(message=msg, asynchronous=False)
            continue
        event_time = datetime.fromisoformat(row["event_time"])
        enriched = {
            **row,
            "tier": tier(float(row["amount"])) if row.get("customer_id") else "unknown",
            "enriched_at": datetime.now(timezone.utc).isoformat(),
        }
        latency_ms = int((datetime.now(timezone.utc) - event_time).total_seconds() * 1000)
        enriched["latency_ms"] = latency_ms
        with tel.span(
            "orders-enrich.message",
            **{
                "messaging.system": "kafka",
                "messaging.destination.name": TOPIC_ENRICHED,
                "messaging.kafka.consumer.group": GROUP,
            },
        ):
            producer.produce(
                TOPIC_ENRICHED, key=msg.key(), value=to_json(enriched), headers={"event_time": row["event_time"]}
            )
            requests.put(f"{es_url}/{ES_SINK_INDEX}/_doc/{row['order_id']}", json=enriched, auth=es_auth, timeout=10)
            conn.execute(
                "INSERT INTO orders_curated (order_id, customer_id, amount, currency, tier, kafka_partition, kafka_offset, latency_ms) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    row["order_id"],
                    row.get("customer_id"),
                    row["amount"],
                    row.get("currency") or row.get("ccy"),
                    enriched["tier"],
                    msg.partition(),
                    msg.offset(),
                    latency_ms,
                ),
            )
        producer.poll(0)
        consumer.commit(message=msg, asynchronous=False)  # commit after both sinks
        tel.count("demo.enrich.records", 1, topic=TOPIC_ENRICHED)
        handled += 1
        if throttle_ms:
            time.sleep(max(0.0, throttle_ms / 1000 - (time.monotonic() - started)))
        if handled % 200 == 0:
            log("enrich", f"handled={handled} dlq={bad} last_latency_ms={latency_ms}")


if __name__ == "__main__":
    main()
