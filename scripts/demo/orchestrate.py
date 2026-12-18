"""Run signal verification and fault injection, write results.json. DataObs is only read; the harness changes its own pipeline.

python -m scripts.demo.orchestrate --profile reduced --out scripts/demo/run-output/results.json [--dry-run]
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from scripts.demo.faults.injectors import Env
from scripts.demo.lib import results
from scripts.demo.lib.dataobs_client import Client, poll
from scripts.demo.verify.faults import run_fault, skipped_fault
from scripts.demo.verify.signals import (
    ROOT,
    ledger_states,
    load_console_results,
    load_matrix,
    skipped_signal,
    verify_isolation,
    verify_responsiveness,
    verify_signal,
)

COMPOSE = ["docker", "compose", "-p", "dataobs-demo", "-f", "docker-compose.demo-pipeline.yml"]
REDUCED_SKIPS = {"F09": "reduced_profile", "F11": "reduced_profile"}


def sh(cmd: list[str], timeout: int = 300) -> str:
    done = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"{cmd[:3]} exited {done.returncode}: {done.stderr[-300:]}")
    return done.stdout


def make_env(es_url: str, es_auth: tuple[str, str], env_file: Path) -> Env:
    def compose(args: list[str]) -> str:
        return sh([*COMPOSE, "--env-file", str(env_file), *args])

    def es(method: str, path: str, body: dict[str, Any] | None) -> dict[str, Any]:
        resp = requests.request(method, es_url + path, json=body, auth=es_auth, timeout=30)
        data = resp.json() if resp.content else {}
        return {"rows": data} if isinstance(data, list) else data

    return Env(compose=compose, docker=lambda args: sh(["docker", *args]), es=es)


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", choices=["reduced", "full"], default="reduced")
    ap.add_argument("--out", type=Path, default=ROOT / "scripts/demo/run-output/results.json")
    ap.add_argument("--console-dir", type=Path, default=ROOT / "scripts/demo/run-output/screenshots")
    ap.add_argument("--env-file", type=Path, default=ROOT / "scripts/demo/run-output/demo.env")
    ap.add_argument("--dry-run", action="store_true", help="walk the orchestration with no network and no containers")
    ap.add_argument("--detect-deadline", type=float, default=180.0)
    args = ap.parse_args(argv)

    matrix, states = load_matrix(), ledger_states()
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    es_auth = ("elastic", os.environ.get("ELASTIC_PASSWORD", ""))
    api_url, es_url = os.environ.get("DATAOBS_API_URL", "http://127.0.0.1:8080"), os.environ.get(
        "ELASTICSEARCH_URL", "http://127.0.0.1:9200"
    )
    client = Client(api_url, es_url, es_auth)
    decoy = (
        Client(os.environ.get("DECOY_API_URL", "http://127.0.0.1:8081"), es_url, es_auth)
        if args.profile == "full"
        else None
    )
    console = load_console_results(args.console_dir)

    if args.dry_run:
        signals = [skipped_signal(s, "dry_run") for s in matrix["signals"]]
        faults = [skipped_fault(f, "dry_run") for f in matrix["faults"]]
        isolation = {"checked_surfaces": 0, "northstar_leaks": 0, "result": "skipped"}
    else:
        env = make_env(es_url, es_auth, args.env_file)
        signals = [
            (
                verify_responsiveness(client, s, states)
                if s.get("check") == "api_responsiveness"
                else verify_signal(client, s, states, console)
            )
            for s in matrix["signals"]
        ]
        by_fault = {f["id"]: f for f in matrix["faults"]}

        def sink_count() -> int:
            return int(
                requests.get(f"{es_url}/demo-orders-enriched/_count", auth=es_auth, timeout=10).json().get("count", 0)
            )

        def recovered() -> bool:
            base = sink_count()
            _, ok = poll(sink_count, lambda n: n > base, 120, 10)
            return ok

        faults, healthy = [], True
        for fid in matrix["fault_order"]:
            spec = by_fault[fid]
            if args.profile == "reduced" and not spec["in_reduced_profile"]:
                faults.append(skipped_fault(spec, REDUCED_SKIPS.get(fid, "reduced_profile")))
            elif not healthy:
                faults.append(skipped_fault(spec, "baseline_not_recovered"))
            else:
                entry = run_fault(spec, env, client, matrix, recovered, args.detect_deadline)
                faults.append(entry)
                healthy = entry["recovered"]
        isolation = verify_isolation(client, decoy, console)

    sha = git("rev-parse", "HEAD")
    run = {
        "run_id": str(uuid.uuid4()),
        "profile": args.profile,
        "mode": "hosted" if os.environ.get("GITHUB_ACTIONS") else "local",
        "commit_sha": sha if len(sha) == 40 else "0" * 40,
        "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "workflow_run_id": os.environ.get("GITHUB_RUN_ID"),
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "dataobs_version": os.environ.get("DATAOBS_VERSION", "1.0.1"),
        "elasticsearch_version": os.environ.get("ELASTICSEARCH_VERSION", "9.5.7"),
        "terminal_migration": "unknown",
        "started_at": started,
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tenants": ["acme-retail", "northstar"],
    }
    doc = results.build(
        run,
        signals,
        faults,
        isolation,
        {"screenshots_dir": str(args.console_dir), "logs_dir": str(args.out.parent / "logs")},
    )
    results.write_atomic(args.out, doc)
    print(f"wrote {args.out}: signals={doc['summary']['signals']} faults={doc['summary']['faults']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
