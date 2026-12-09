#!/usr/bin/env python3
"""Group failed jobs of GitHub runs by their first meaningful error line.

Usage:
  scripts/ci/run_failure_groups.py --since 2026-12-05T19:28 [--event workflow_dispatch] [--sha 79c9bcd]
Prints one block per distinct error with the workflow/job names that hit it.
"""

import argparse
import collections
import json
import re
import subprocess

ERROR = re.compile(
    r"(ERROR: .*|E +\S*(Error|Exception)\b.*|\S*(Error|Exception): .*|FAILED .*|error: .*|Error: .*|"
    r"fatal: .*|.*(not found|No such file|denied|unhealthy|timed out|Timeout).*)"
)
NOISE = ("##[group]", "##[endgroup]", "##[error]Process completed", "hint:", "DeprecationWarning", "warning")


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], capture_output=True, text=True).stdout


def first_error(job_id: int) -> str:
    log = gh("run", "view", "--job", str(job_id), "--log")
    for line in log.splitlines():
        body = line.split("\t", 2)[-1]
        body = re.sub(r"^\d{4}-\d\d-\d\dT[\d:.]+Z ", "", body)
        if any(n in body for n in NOISE):
            continue
        m = ERROR.search(body)
        if m:
            return m.group(1).strip()[:170]
    return "(no error line found)"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--since", required=True)
    p.add_argument("--event", default="workflow_dispatch")
    p.add_argument("--sha", default="")
    a = p.parse_args()
    runs = json.loads(gh("run", "list", "--event", a.event, "-L", "100",
                         "--json", "databaseId,workflowName,conclusion,createdAt,headSha"))  # fmt: skip
    groups = collections.defaultdict(list)
    for run in runs:
        if run["createdAt"] < a.since or run["conclusion"] != "failure" or not run["headSha"].startswith(a.sha):
            continue
        jobs = json.loads(gh("run", "view", str(run["databaseId"]), "--json", "jobs"))["jobs"]
        for job in jobs:
            if job["conclusion"] == "failure":
                groups[first_error(job["databaseId"])].append(f"{run['workflowName']} / {job['name']}")
    for error, names in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        print(f"[{len(names)}] {error}")
        for name in sorted(names):
            print(f"      - {name}")


if __name__ == "__main__":
    main()
