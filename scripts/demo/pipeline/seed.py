"""Create the Postgres source/sink tables, control rows and Kafka topics (RF=3)."""

from __future__ import annotations

from common import TOPIC_DLQ, TOPIC_ENRICHED, TOPIC_RAW, env, kafka_conf, log, pg, wait_for
from confluent_kafka.admin import AdminClient, NewTopic

DDL = [
    """CREATE TABLE IF NOT EXISTS orders (
        order_id bigserial PRIMARY KEY, customer_id text, amount numeric(12,2) NOT NULL, currency text NOT NULL,
        status text NOT NULL DEFAULT 'new', attrs text, created_at timestamptz NOT NULL DEFAULT now())""",
    """CREATE TABLE IF NOT EXISTS orders_curated (
        order_id bigint NOT NULL, customer_id text, amount numeric(12,2), currency text, tier text,
        kafka_partition int, kafka_offset bigint, latency_ms bigint, enriched_at timestamptz NOT NULL DEFAULT now())""",
    "CREATE TABLE IF NOT EXISTS orders_daily (day date NOT NULL, order_count bigint, total numeric(14,2), computed_at timestamptz NOT NULL DEFAULT now())",
    "CREATE TABLE IF NOT EXISTS ingest_checkpoint (id int PRIMARY KEY, last_order_id bigint NOT NULL)",
    "INSERT INTO ingest_checkpoint VALUES (1, 0) ON CONFLICT DO NOTHING",
    "CREATE TABLE IF NOT EXISTS demo_control (key text PRIMARY KEY, value text NOT NULL)",
    "INSERT INTO demo_control VALUES ('generator_mode','normal'),('enrich_throttle_ms','0') ON CONFLICT DO NOTHING",
]


def main() -> None:
    conn = wait_for(pg, "postgres")
    for statement in DDL:
        conn.execute(statement)
    admin = AdminClient(kafka_conf())
    partitions = int(env("TOPIC_PARTITIONS", "3"))
    wait_for(lambda: admin.list_topics(timeout=5), "kafka")
    config = {"min.insync.replicas": "2"}
    topics = [NewTopic(t, partitions, 3, config=config) for t in (TOPIC_RAW, TOPIC_ENRICHED, TOPIC_DLQ)]
    for name, future in admin.create_topics(topics).items():
        try:
            future.result()
            log("seed", f"created topic {name}")
        except Exception as exc:  # noqa: BLE001 - already exists is fine
            log("seed", f"topic {name}: {exc}")
    log("seed", "done")


if __name__ == "__main__":
    main()
