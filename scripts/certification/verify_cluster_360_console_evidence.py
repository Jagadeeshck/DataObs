"""Independently verify Kafka Cluster 360 exact-commit evidence."""

import json
import subprocess
import sys

evidence = json.load(open(sys.argv[1], encoding="utf-8"))
assert evidence["final_sha"] == subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
assert evidence["elasticsearch_version"] == "9.6.0"
# Independent check: compare with the checked-out SHA's executable migration registry,
# never with a value trusted only because the producer wrote it.
expected_terminal = subprocess.check_output(
    [sys.executable, "scripts/release/current_terminal_migration.py"], text=True
).strip()
assert expected_terminal, "repository terminal migration is unavailable"
assert evidence.get("terminal_migration") == expected_terminal
required = (
    "cluster_overview",
    "broker_result",
    "topic_result",
    "consumer_group_result",
    "connector_result",
    "health_aggregation",
    "cursor_result",
    "tenant_isolation",
    "playwright",
    "accessibility",
)
assert all(evidence.get(key) is True for key in required)
assert evidence.get("junit_results")
