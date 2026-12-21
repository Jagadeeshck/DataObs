"""Retain full, bounded, secret-scrubbed per-service container logs for the demo run.

python -m scripts.demo.lib.collect_logs --env-file run-output/demo.env --out run-output/logs [--results results.json]

Run 50469502793 kept only the last 200 lines of each service, so the kafka-observer, pathway-worker and
quality-worker root causes stayed "pending". This writes one file per service (`<service>.log`, `--timestamps`) capped
at MAX_BYTES (the newest bytes are kept and a header line says so), plus `decoy-500-windows.json` when the decoy log and
a results.json are present.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from scripts.demo.lib.results import redact

ROOT = Path(__file__).resolve().parents[3]
COMPOSE = ["docker", "compose", "-p", "dataobs-demo", "-f", "docker-compose.demo-pipeline.yml"]
PROFILES = ["--profile", "core", "--profile", "full", "--profile", "faults", "--profile", "jobs"]
MAX_BYTES = 4 * 1024 * 1024
SECRET_KEYS = ("PASSWORD", "TOKEN", "SECRET", "KEY")
MIN_SECRET_LEN = 8  # shorter values (e.g. "true", "1") would be replaced everywhere in the logs
_TS = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})")
_HTTP_5XX = re.compile(r"HTTP 5\d\d")


def secret_values(env_text: str) -> list[str]:
    """Values of secret-looking keys in the generated env file, longest first so overlaps scrub cleanly."""
    values = []
    for line in env_text.splitlines():
        key, _, value = line.partition("=")
        if len(value) >= MIN_SECRET_LEN and any(word in key.upper() for word in SECRET_KEYS):
            values.append(value)
    return sorted(set(values), key=len, reverse=True)


def scrub(text: str, secrets: Iterable[str]) -> str:
    for value in secrets:
        text = text.replace(value, "[REDACTED]")
    return redact(text)


def bound(text: str, max_bytes: int = MAX_BYTES) -> str:
    """Keep the newest max_bytes (a log's end is where a crash is); say so in a first line when truncated."""
    raw = text.encode("utf-8", "replace")
    if len(raw) <= max_bytes:
        return text
    tail = raw[-max_bytes:].decode("utf-8", "replace")
    tail = tail.split("\n", 1)[1] if "\n" in tail else tail  # drop a partial first line
    return f"[truncated: kept the last {max_bytes} of {len(raw)} bytes]\n{tail}"


def parse_ts(line: str) -> datetime | None:
    match = _TS.search(line)
    return datetime.strptime(match.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc) if match else None


def decoy_500_windows(decoy_log: str, faults: list[dict[str, Any]]) -> dict[str, Any]:
    """Place each HTTP 5xx line of the decoy tenant's pipeline against every fault window (injected..restored).

    Reports the first and last 5xx timestamps and, per fault, how many fall inside and outside its window, so the
    report states a measured range instead of an assumed one.
    """
    stamps = sorted(t for line in decoy_log.splitlines() if _HTTP_5XX.search(line) and (t := parse_ts(line)))
    out: dict[str, Any] = {
        "count": len(stamps),
        "first": stamps[0].isoformat() if stamps else None,
        "last": stamps[-1].isoformat() if stamps else None,
        "faults": {},
    }
    for fault in faults:
        if not (fault.get("injected_at") and fault.get("restored_at")):
            continue
        start = datetime.fromisoformat(fault["injected_at"])
        end = datetime.fromisoformat(fault["restored_at"])
        inside = [t for t in stamps if start <= t <= end]
        out["faults"][fault["id"]] = {
            "window": [start.isoformat(), end.isoformat()],
            "inside": len(inside),
            "outside": len(stamps) - len(inside),
            "inside_range": [inside[0].isoformat(), inside[-1].isoformat()] if inside else None,
        }
    return out


_REGISTERED = re.compile(r"Registered (\d+) quality check job")


def quality_worker_facts(log: str) -> dict[str, Any]:
    """Separate facts from the quality-worker log: jobs registered, check executions that errored, check FAILs."""
    registered = [int(n) for n in _REGISTERED.findall(log)]
    return {
        "registered_jobs": registered[-1] if registered else None,
        "registration_line_seen": bool(registered),
        "check_errors": log.count("Error running check"),
        "check_fail_lines": len(re.findall(r"\bFAIL — dataset", log)),
    }


def sh(args: list[str], env_file: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*COMPOSE, "--env-file", str(env_file), *PROFILES, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )


def collect(env_file: Path, out: Path, results: Path | None = None, max_bytes: int = MAX_BYTES) -> dict[str, int]:
    secrets = secret_values(env_file.read_text())
    out.mkdir(parents=True, exist_ok=True)
    listed = sh(["config", "--services"], env_file)
    services = sorted(s for s in listed.stdout.split() if s)
    sizes: dict[str, int] = {}
    for service in services:
        done = sh(["logs", "--no-color", "--timestamps", service], env_file)
        text = scrub(done.stdout + (f"\n[stderr]\n{done.stderr}" if done.stderr.strip() else ""), secrets)
        text = bound(text, max_bytes)
        (out / f"{service}.log").write_text(text)
        sizes[service] = len(text.encode())
    qlog = out / "quality-worker.log"
    if qlog.exists():
        (out / "quality-worker-facts.json").write_text(
            json.dumps(quality_worker_facts(qlog.read_text()), indent=2, sort_keys=True)
        )
    decoy = out / "decoy.log"
    if decoy.exists() and results and results.exists():
        faults = json.loads(results.read_text()).get("faults", [])
        (out / "decoy-500-windows.json").write_text(
            json.dumps(decoy_500_windows(decoy.read_text(), faults), indent=2, sort_keys=True)
        )
    (out / "log-index.json").write_text(json.dumps({"max_bytes_per_service": max_bytes, "sizes": sizes}, indent=2))
    return sizes


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env-file", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--results", type=Path)
    ap.add_argument("--max-bytes", type=int, default=MAX_BYTES)
    args = ap.parse_args(argv)
    sizes = collect(args.env_file, args.out, args.results, args.max_bytes)
    print(f"retained logs for {len(sizes)} services in {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
