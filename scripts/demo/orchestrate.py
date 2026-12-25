"""Run signal verification and fault injection, write results.json. The harness changes its own pipeline; in DataObs it
only reads, apart from the route probes' own lineage events and impact analysis (verify/routes.py).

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
from scripts.demo.lib.dataobs_client import DECOY, Client, poll
from scripts.demo.verify.faults import run_fault, skipped_fault
from scripts.demo.verify.routes import STAGING, run_route_probes
from scripts.demo.verify.signals import (
    ROOT,
    ledger_states,
    load_console_results,
    load_matrix,
    skipped_signal,
    verify_isolation,
    verify_responsiveness,
    verify_scope_controls,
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


def build_retests(
    matrix: dict[str, Any],
    signals: list[dict[str, Any]],
    faults: list[dict[str, Any]],
    isolation: dict[str, Any],
    ingest_profile: str,
) -> list[dict[str, Any]]:
    """Re-test of each known finding, restated from this run's own signal/fault results (never inferred)."""
    by_s, by_f = {x["id"]: x for x in signals}, {x["id"]: x for x in faults}
    out = []
    for finding in matrix.get("known_findings", []):
        parts = []
        for sid in finding.get("signal_ids", []):
            if sid in by_s:
                parts.append(f"{sid}={by_s[sid]['classification']} ({by_s[sid]['state_observed']})")
        for fid in finding.get("fault_ids", []):
            if fid in by_f:
                parts.append(f"{fid}={by_f[fid]['classification']}")
        result = "not run"
        if finding["id"] == "XT-472":
            result = (
                f"isolation {isolation.get('result')}, collision probe {isolation.get('collision_probe', 'not run')}"
            )
        elif parts:
            result = "see detail"
        detail = "; ".join(parts)
        if finding["id"] == "F-API-INGEST":
            result = by_s["S03"]["classification"] if "S03" in by_s else "not run"
            detail = (
                f"ingest profile {ingest_profile}; "
                + (by_s["S03"]["reason"] if "S03" in by_s else "")
                + ("" if ingest_profile == "normal" else " (reduced profile: not a re-test of the fix)")
            )
        out.append({"id": finding["id"], "owner_teams": finding["owner_teams"], "result": result, "detail": detail})
    return out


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
        Client(os.environ.get("DECOY_API_URL", "http://127.0.0.1:8081"), es_url, es_auth, tenant=DECOY)
        if args.profile == "full"
        else None
    )
    console = load_console_results(args.console_dir)

    run_id = str(uuid.uuid4())

    scope_controls: list[dict[str, Any]] = []
    product_probes: list[dict[str, Any]] = []
    head_sha, head_branch = git("rev-parse", "HEAD"), git(
        "rev-parse", "--abbrev-ref", "HEAD"
    )  # once: each call forks git

    def write(sigs: list[dict[str, Any]], fl: list[dict[str, Any]], iso: dict[str, Any]) -> dict[str, Any]:
        sha = head_sha
        run = {
            "run_id": run_id,
            "profile": args.profile,
            "ingest_profile": os.environ.get("DEMO_INGEST_PROFILE", "normal"),
            "mode": "hosted" if os.environ.get("GITHUB_ACTIONS") else "local",
            "commit_sha": sha if len(sha) == 40 else "0" * 40,
            "branch": head_branch,
            "workflow_run_id": os.environ.get("GITHUB_RUN_ID"),
            "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
            "dataobs_version": os.environ.get("DATAOBS_VERSION", "1.0.2"),
            "elasticsearch_version": os.environ.get("ELASTICSEARCH_VERSION", "9.5.7"),
            "terminal_migration": "unknown",
            "started_at": started,
            "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "tenants": ["acme-retail", "northstar"],
        }
        doc = results.build(
            run,
            sigs,
            fl,
            iso,
            {"screenshots_dir": str(args.console_dir), "logs_dir": str(args.out.parent / "logs")},
            scope_controls,
            build_retests(matrix, sigs, fl, iso, run["ingest_profile"]),
            product_probes,
        )
        results.write_atomic(args.out, doc)
        return doc

    if args.dry_run:
        signals = [skipped_signal(s, "dry_run") for s in matrix["signals"]]
        faults = [skipped_fault(f, "dry_run") for f in matrix["faults"]]
        isolation = {"checked_surfaces": 0, "northstar_leaks": 0, "result": "skipped"}
    else:
        env = make_env(es_url, es_auth, args.env_file)

        def progress(message: str) -> None:
            print(f"[{datetime.now(timezone.utc).isoformat(timespec='seconds')}] {message}", flush=True)

        def checkpoint(done_faults: list[dict[str, Any]]) -> None:
            # Interim results: every fault not yet run is listed as Not determined (not_reached), so a job timeout still leaves
            # a results.json that shows exactly how far the run got. The final write replaces it.
            seen = {f["id"] for f in done_faults}
            pending = [skipped_fault(by_fault[i], "not_reached") for i in matrix["fault_order"] if i not in seen]
            write(signals, done_faults + pending, {"checked_surfaces": 0, "northstar_leaks": 0, "result": "skipped"})

        progress("scope controls: start")
        scope_controls.extend(verify_scope_controls(client, matrix))
        progress("scope controls: " + ", ".join(f"{c['id']}={c['result']}" for c in scope_controls))
        progress("signals: start")
        signals = [
            (
                verify_responsiveness(client, s, states)
                if s.get("check") == "api_responsiveness"
                else verify_signal(client, s, states, console, scope_controls)
            )
            for s in matrix["signals"]
        ]
        by_fault = {f["id"]: f for f in matrix["faults"]}
        progress(f"signals: done ({len(signals)})")
        # After the signals, so the probes' own lineage events cannot feed signal evidence.
        staging = Client(
            os.environ.get("STAGING_API_URL", "http://127.0.0.1:8082"), es_url, es_auth, environment=STAGING
        )
        product_probes.extend(run_route_probes(client, staging, console))
        progress("route probes: " + ", ".join(f"{p['id']}={p['result']}" for p in product_probes))

        def sink_count() -> int:
            return int(
                requests.get(f"{es_url}/demo-orders-enriched/_count", auth=es_auth, timeout=10).json().get("count", 0)
            )

        def recovered() -> bool:
            base = sink_count()
            _, ok = poll(sink_count, lambda n: n > base, 120, 10)
            return ok

        faults, healthy = [], True
        checkpoint([])
        for fid in matrix["fault_order"]:
            spec = by_fault[fid]
            t0 = datetime.now(timezone.utc)
            if args.profile == "reduced" and not spec["in_reduced_profile"]:
                faults.append(skipped_fault(spec, REDUCED_SKIPS.get(fid, "reduced_profile")))
            elif not healthy:
                faults.append(skipped_fault(spec, "baseline_not_recovered"))
            else:
                entry = run_fault(spec, env, client, matrix, recovered, args.detect_deadline)
                faults.append(entry)
                healthy = entry["recovered"]
            secs = (datetime.now(timezone.utc) - t0).total_seconds()
            progress(f"fault {fid}: {faults[-1]['classification']} recovered={faults[-1]['recovered']} in {secs:.0f}s")
            checkpoint(faults)
        isolation = verify_isolation(client, decoy, console)

    doc = write(signals, faults, isolation)
    print(f"wrote {args.out}: signals={doc['summary']['signals']} faults={doc['summary']['faults']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
