"""Inject -> poll -> classify -> restore. restore() runs in `finally`, whatever happens."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from typing import Any, Callable

from scripts.demo.faults.injectors import REGISTRY, Env
from scripts.demo.lib.classify import NOT_DETERMINED, classify_fault, is_harness_invalid_text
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
            out[f"api:{template}"] = (
                client.get_api(path).text if path else f"unresolved ({client.unresolved.get(template, 'unresolved')})"
            )
        for index in spec["indices"]:
            probe = client.es_probe(index)
            out[f"es:{index}"] = json.dumps({"docs": probe.doc_count, "text": probe.text})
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
        "classification": NOT_DETERMINED,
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
    entities = spec.get("entity_terms", ["orders"])
    entry["injected_at"] = _now()
    started = clock()
    failure = ""
    after: dict[str, str] = before
    restore_error: Exception | None = None
    observations: dict[str, Any] = {}
    try:
        injector.inject(env)
        after, hit = poll(
            lambda: snapshot(client, matrix, spec["signal_ids"]),
            lambda snap: classify_fault(before, snap, spec["detect"], True, entities, spec.get("expects_gap", False))[
                "classification"
            ]
            == "Captured",
            detect_deadline,
            interval,
            sleep,
            clock,
        )
        try:
            observations = injector.observe(env)  # ground truth from the system under fault, before restore
        except Exception as exc:  # noqa: BLE001 - an observation failure never hides the fault result
            observations = {"observation_error": f"{type(exc).__name__}"}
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
        # The fault never took effect: a harness problem, not a product miss.
        verdict: dict[str, Any] = {
            "classification": NOT_DETERMINED,
            "reason": "harness_error: " + failure,
            "surfaces": [],
        }
        entry["skipped_reason"] = verdict["reason"]
    else:
        verdict = classify_fault(
            before, after, spec["detect"], entry["recovered"], entities, spec.get("expects_gap", False)
        )
    if verdict["classification"] in ("Partial", "Not captured") and not any(
        not is_harness_invalid_text(v) and not v.startswith("unresolved")
        for k, v in before.items()
        if k.startswith("api:")
    ):
        # Every API surface for this fault was a rejected request or an unresolved id before injection: no baseline.
        verdict = {
            "classification": NOT_DETERMINED,
            "reason": "Not determined: no API surface answered before injection (HTTP 4xx request errors or "
            "unresolved ids), so the before/after comparison is invalid",
            "surfaces": [],
            "measured_zero_vs_missing": "n/a",
        }
        entry["skipped_reason"] = verdict["reason"]
    if restore_error is not None:
        verdict["reason"] += f"; RESTORE FAILED: {type(restore_error).__name__}"
    gap = verdict["classification"] in ("Partial", "Not captured")
    by_id = {x["id"]: x for x in matrix["signals"]}
    affected = [by_id[i] for i in spec["signal_ids"] if i in by_id]
    owners = sorted({a["owner_team"] for a in affected})
    fixes = list(dict.fromkeys(a["smallest_fix"] for a in affected))
    entry.update(
        {
            "classification": verdict["classification"],
            "reason": verdict["reason"],
            "measured_zero_vs_missing": verdict.get("measured_zero_vs_missing", "n/a"),
            "owner_team": ", ".join(owners) if gap and owners else None,
            "smallest_fix": "; ".join(fixes) if gap and fixes else None,
        }
    )
    entry["evidence"] = [evidence("api", k, after[k]) for k in verdict.get("surfaces", [])[:3]]
    if observations:
        entry["evidence"].append(
            evidence("es_query", f"{spec['id']} ground truth during fault", json.dumps(observations, sort_keys=True))
        )
    if not entry["evidence"]:
        # No surface moved: record what was probed, so a probe failure can be told from a real capture gap.
        for key in list(after)[:8]:
            was, now = before.get(key, ""), after[key]
            kind = "es_query" if key.startswith("es:") else "api"
            body = f"unchanged={was == now} before_sha256={hashlib.sha256(was.encode()).hexdigest()[:16]} after={now}"
            entry["evidence"].append(evidence(kind, f"probe {key}", body))
    return entry
