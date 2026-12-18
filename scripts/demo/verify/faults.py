"""Inject -> poll -> classify -> restore. restore() runs in `finally`, whatever happens."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Callable

from scripts.demo.faults.injectors import REGISTRY, Env
from scripts.demo.lib.classify import SKIPPED, classify_fault
from scripts.demo.lib.dataobs_client import Client, poll
from scripts.demo.lib.results import evidence

RESTORE_RETRIES = 3


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def snapshot(client: Client, matrix: dict[str, Any], signal_ids: list[str]) -> dict[str, str]:
    """Surface text per API path / index for the fault's signals."""
    by_id = {s["id"]: s for s in matrix["signals"]}
    out: dict[str, str] = {}
    for sid in signal_ids:
        spec = by_id[sid]
        for template in spec["api_paths"]:
            path = client.resolve(template)
            out[f"api:{template}"] = client.get_api(path).text if path else "unresolved"
        for index in spec["indices"]:
            probe = client.es_probe(index)
            out[f"es:{index}"] = f"docs={probe.doc_count} {probe.text}"
    return out


def skipped_fault(spec: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        "id": spec["id"],
        "name": spec["name"],
        "injected_at": None,
        "detected_at": None,
        "detection_latency_s": None,
        "restored_at": None,
        "recovered": False,
        "classification": SKIPPED,
        "signal_ids": spec["signal_ids"],
        "evidence": [],
        "reason": reason,
        "skipped_reason": reason,
        "owner_team": None,
        "smallest_fix": None,
    }


def run_fault(
    spec: dict[str, Any],
    env: Env,
    client: Client,
    matrix: dict[str, Any],
    recovered: Callable[[], bool],
    detect_deadline: float = 180.0,
    interval: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    injector = REGISTRY[spec["id"]]()
    before = snapshot(client, matrix, spec["signal_ids"])
    entry = skipped_fault(spec, "")
    entry.pop("skipped_reason")
    entry["injected_at"] = _now()
    started = clock()
    failure = ""
    after: dict[str, str] = before
    restore_error: Exception | None = None
    try:
        injector.inject(env)
        after, hit = poll(
            lambda: snapshot(client, matrix, spec["signal_ids"]),
            lambda snap: classify_fault(
                before, snap, spec["detect_terms"], True, expects_gap=spec.get("expects_gap", False)
            )["classification"]
            == "Captured",
            detect_deadline,
            interval,
            sleep,
            clock,
        )
        if hit:
            entry["detected_at"] = _now()
            entry["detection_latency_s"] = round(clock() - started, 1)
    except Exception as exc:  # an injection failure is reported, never hidden
        failure = f"injection failed: {type(exc).__name__}: {exc}"
    finally:
        for _ in range(RESTORE_RETRIES):
            try:
                injector.restore(env)
                restore_error = None
                break
            except Exception as exc:
                restore_error = exc
                sleep(interval)
        entry["restored_at"] = _now() if restore_error is None else None
    entry["recovered"] = restore_error is None and recovered()
    if failure:
        verdict: dict[str, Any] = {"classification": "Not captured", "reason": failure, "surfaces": []}
    else:
        verdict = classify_fault(
            before, after, spec["detect_terms"], entry["recovered"], expects_gap=spec.get("expects_gap", False)
        )
    if restore_error is not None:
        verdict["reason"] += f"; RESTORE FAILED: {type(restore_error).__name__}"
    captured = verdict["classification"] == "Captured"
    entry.update(
        {
            "classification": verdict["classification"],
            "reason": verdict["reason"],
            "measured_zero_vs_missing": verdict.get("measured_zero_vs_missing", "n/a"),
            "owner_team": None if captured else "team-0",
            "smallest_fix": None if captured else "see the findings for the affected signal ids",
        }
    )
    entry["evidence"] = [evidence("api", k, after[k]) for k in verdict.get("surfaces", [])[:3]]
    return entry
