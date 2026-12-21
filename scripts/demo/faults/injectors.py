"""Fault injectors. Each has inject() and restore(); restore always runs (see verify/faults.py)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

Sh = Callable[[list[str]], str]
ES = Callable[[str, str, dict[str, Any] | None], dict[str, Any]]
PSQL = ["exec", "-T", "postgres", "psql", "-U", "demo", "-d", "orders", "-v", "ON_ERROR_STOP=1", "-c"]
KAFKA_BIN = "/opt/bitnami/kafka/bin/kafka-consumer-groups.sh"


@dataclass
class Env:
    compose: Sh  # runs `docker compose <args>` for the demo project
    docker: Sh  # runs `docker <args>`
    es: ES
    state: dict[str, Any] = field(default_factory=dict)

    def sql(self, statement: str) -> str:
        return self.compose([*PSQL, statement])

    def control(self, key: str, value: str) -> None:
        self.sql(f"UPDATE demo_control SET value='{value}' WHERE key='{key}'")


class Injector:
    id = ""

    def inject(self, env: Env) -> None:
        raise NotImplementedError

    def restore(self, env: Env) -> None:
        raise NotImplementedError

    def observe(self, env: Env) -> dict[str, Any]:
        """Ground truth read straight from the faulted system (not from DataObs), taken before restore."""
        return {}


class Control(Injector):
    key, bad, good = "", "", ""

    def inject(self, env: Env) -> None:
        env.control(self.key, self.bad)

    def restore(self, env: Env) -> None:
        env.control(self.key, self.good)


class F13(Control):
    id, key, bad, good = "F13", "enrich_throttle_ms", "500", "0"


class F03(Control):
    id, key, bad, good = "F03", "generator_mode", "null_spike", "normal"


class F10(Control):
    id, key, bad, good = "F10", "generator_mode", "malformed", "normal"


class F02(Injector):
    id = "F02"

    def inject(self, env: Env) -> None:
        env.sql("ALTER TABLE orders ADD COLUMN IF NOT EXISTS promo_code text")
        env.sql("ALTER TABLE orders RENAME COLUMN currency TO ccy")

    def restore(self, env: Env) -> None:
        env.sql("ALTER TABLE orders RENAME COLUMN ccy TO currency")
        env.sql("ALTER TABLE orders DROP COLUMN IF EXISTS promo_code")


class F04(Injector):
    id = "F04"

    def inject(self, env: Env) -> None:
        env.compose(["run", "--rm", "--no-deps", "batch", "--mode", "fail", "--attempt", "1", "--expect-exit", "1"])
        env.compose(["run", "--rm", "--no-deps", "batch", "--mode", "ok", "--attempt", "2"])

    def restore(self, env: Env) -> None:
        return None  # the retry attempt leaves the job in its normal state


class F05(Injector):
    id = "F05"

    def inject(self, env: Env) -> None:
        env.compose(["run", "--rm", "--no-deps", "batch", "--mode", "late", "--nominal-hours-ago", "30"])

    def restore(self, env: Env) -> None:
        env.compose(["run", "--rm", "--no-deps", "batch", "--mode", "ok", "--attempt", "1"])


# Restart a stopped service without re-checking its depends_on health: under ingest load the API health probe can time
# out, and `compose start` would then refuse to restart the pipeline service and break every later fault.
START = ["up", "-d", "--no-deps", "--no-recreate"]


class Stop(Injector):
    service = ""

    def inject(self, env: Env) -> None:
        env.compose(["stop", self.service])

    def restore(self, env: Env) -> None:
        env.compose(START + [self.service])


class F01(Stop):
    id, service = "F01", "enrich"


class F06(Stop):
    id, service = "F06", "kafka-3"


class F08(Stop):
    id, service = "F08", "otel-collector"


class F12(Injector):
    id = "F12"

    def inject(self, env: Env) -> None:
        env.compose(["stop", "enrich"])
        env.compose(
            [
                "exec",
                "-T",
                "kafka-1",
                KAFKA_BIN,
                "--bootstrap-server",
                "kafka-1:9092",
                "--group",
                "orders-enricher",
                "--topic",
                "orders.raw",
                "--reset-offsets",
                "--to-earliest",
                "--execute",
            ]
        )
        env.compose(START + ["enrich"])

    def restore(self, env: Env) -> None:
        env.compose(START + ["enrich"])  # duplicates are counted by the sink dedupe query, not removed


class F07(Injector):
    id = "F07"

    def inject(self, env: Env) -> None:
        env.es("PUT", "/demo-yellow-probe", {"settings": {"number_of_shards": 1, "number_of_replicas": 2}})
        alloc = env.es("GET", "/_cat/allocation?format=json&bytes=b", None)
        row = (alloc.get("rows") or [{}])[0]
        pct = float(row.get("disk.percent") or 0)
        if pct:  # lower the watermarks just below current usage; no data is written
            low, high, flood = (f"{max(1, int(pct) - d)}%" for d in (3, 2, 1))
            env.es(
                "PUT",
                "/_cluster/settings",
                {
                    "transient": {
                        "cluster.routing.allocation.disk.watermark.low": low,
                        "cluster.routing.allocation.disk.watermark.high": high,
                        "cluster.routing.allocation.disk.watermark.flood_stage": flood,
                    }
                },
            )

    def observe(self, env: Env) -> dict[str, Any]:
        """Elasticsearch's own view: was the cluster actually yellow, and were write blocks set?"""
        health = env.es("GET", "/_cluster/health", None)
        shards = env.es(
            "GET", "/_cat/shards/demo-yellow-probe?format=json&h=index,shard,prirep,state,unassigned.reason", None
        )
        blocks = env.es("GET", "/_all/_settings/index.blocks*?flat_settings=true&expand_wildcards=all", None)
        blocked = sorted(i for i, v in blocks.items() if isinstance(v, dict) and v.get("settings"))
        return {
            "cluster_status": health.get("status"),
            "unassigned_shards": health.get("unassigned_shards"),
            "probe_index_shards": shards.get("rows", []),
            "indices_with_block_settings": blocked[:20],
            "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

    def restore(self, env: Env) -> None:
        env.es("DELETE", "/demo-yellow-probe", None)
        env.es(
            "PUT",
            "/_cluster/settings",
            {
                "transient": {
                    "cluster.routing.allocation.disk.watermark.low": None,
                    "cluster.routing.allocation.disk.watermark.high": None,
                    "cluster.routing.allocation.disk.watermark.flood_stage": None,
                }
            },
        )


class F09(Injector):
    id = "F09"

    def inject(self, env: Env) -> None:
        env.compose(["run", "-d", "--no-deps", "--name", "dataobs-demo-pgfault", "pgfault"])

    def restore(self, env: Env) -> None:
        env.docker(["rm", "-f", "dataobs-demo-pgfault"])  # removing the container closes its demo-fault sessions


class F11(Injector):
    id = "F11"
    target = "dataobs-demo-quality-worker-1"

    def inject(self, env: Env) -> None:
        env.state["orig_memory"] = env.docker(["inspect", "-f", "{{.HostConfig.Memory}}", self.target]).strip() or "0"
        env.docker(["update", "--memory", "64m", "--memory-swap", "64m", self.target])
        env.docker(["restart", self.target])

    def restore(self, env: Env) -> None:
        orig = env.state.get("orig_memory", "0")
        env.docker(["update", "--memory", orig, "--memory-swap", "-1" if orig == "0" else orig, self.target])
        env.docker(["restart", self.target])


REGISTRY: dict[str, type[Injector]] = {
    c.id: c for c in (F01, F02, F03, F04, F05, F06, F07, F08, F09, F10, F11, F12, F13)
}
