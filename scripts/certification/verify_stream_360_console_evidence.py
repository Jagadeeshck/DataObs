"""Independently verify Stream 360 Core exact-commit evidence."""

import json
import subprocess
import sys

evidence = json.load(open(sys.argv[1], encoding="utf-8"))
actual = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
assert evidence["final_sha"] == actual
assert evidence["elasticsearch_version"] == "9.5.5"
# Independent check: compare with the checked-out SHA's executable migration registry,
# never with a value trusted only because the producer wrote it.
expected_terminal = subprocess.check_output(
    [sys.executable, "scripts/release/current_terminal_migration.py"], text=True
).strip()
assert expected_terminal, "repository terminal migration is unavailable"
assert evidence.get("terminal_migration") == expected_terminal
required = (
    "api_contract",
    "filters_and_cursor",
    "topic_360",
    "consumer_group_360",
    "playwright",
    "accessibility",
    "tenant_isolation",
)
assert all(evidence.get(item) is True for item in required)
assert evidence.get("junit_results")
