"""One verifier per matrix signal id. Reads DataObs only."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from scripts.demo.lib.classify import SKIPPED, Observation, Probe, classify_signal
from scripts.demo.lib.dataobs_client import DECOY, TENANT, Client
from scripts.demo.lib.results import evidence

ROOT = Path(__file__).resolve().parents[3]
MATRIX = Path(__file__).resolve().parents[1] / "matrix.yaml"
LEDGER = ROOT / "docs" / "product" / "capability-ledger.yaml"


def load_matrix() -> dict[str, Any]:
    return yaml.safe_load(MATRIX.read_text())


def ledger_states() -> dict[str, str]:
    data = yaml.safe_load(LEDGER.read_text())
    return {c["id"]: c.get("state", "unknown") for c in data.get("capabilities", [])}


def observe(client: Client, spec: dict[str, Any], console: dict[str, Any] | None = None) -> Observation:
    obs = Observation()
    for template in spec["api_paths"]:
        path = client.resolve(template)
        obs.api.append(
            client.get_api(path) if path else Probe("api", template, False, "unresolved id", state="missing")
        )
    obs.es = [client.es_probe(index) for index in spec["indices"]]
    if console is not None and spec["console_routes"]:
        routes = [console[r] for r in spec["console_routes"] if r in console]
        obs.console_ok = all(r.get("ok") for r in routes) if routes else None
    return obs


def verify_signal(
    client: Client, spec: dict[str, Any], states: dict[str, str], console: dict[str, Any] | None = None
) -> dict[str, Any]:
    obs = observe(client, spec, console)
    result = classify_signal(obs, spec["entity_terms"], spec["unsupported_per_ledger"], TENANT, spec["metric_fields"])
    found_api = [p.ref for p in obs.api if p.ok]
    found_idx = [p.ref for p in obs.es if p.ok and p.doc_count > 0]
    matched = [evidence("api", p.ref, p.matched) for p in obs.api if p.matched]
    zero_only = result["classification"] == "Partial" and "zero values" in result["reason"]
    null_only = result["classification"] == "Partial" and result["state_observed"] == "missing"
    ev = (
        matched
        + [evidence("api", p.ref, p.text) for p in obs.api[:2] if not p.matched]
        + [evidence("es_query", p.ref, f"docs={p.doc_count} {p.text}") for p in obs.es[:2]]
    )
    return {
        "id": spec["id"],
        "group": spec["group"],
        "name": spec["name"],
        **result,
        "measured_zero_vs_missing": "conflated" if zero_only else ("distinct" if null_only else "n/a"),
        "unsupported_per_ledger": spec["unsupported_per_ledger"],
        "ledger_ids": spec["ledger_ids"],
        "ledger_states": [states.get(i, "unknown") for i in spec["ledger_ids"]],
        "expected_where": {
            "console_routes": spec["console_routes"],
            "api_paths": spec["api_paths"],
            "indices": spec["indices"],
        },
        "found_where": {
            "console_routes": [r for r in spec["console_routes"] if (console or {}).get(r, {}).get("ok")],
            "api_paths": found_api,
            "indices": found_idx,
        },
        "evidence": ev,
        "owner_team": spec["owner_team"],
        "smallest_fix": spec["smallest_fix"],
    }


def verify_responsiveness(client: Client, spec: dict[str, Any], states: dict[str, str]) -> dict[str, Any]:
    """S03: can the API answer cheap requests within budget while the pipeline is ingesting? Timeouts are a finding."""
    budget, samples = float(spec["latency_budget_s"]), int(spec["samples"])
    ok, latencies, ev = 0, [], []
    for i in range(samples):
        path = spec["api_paths"][i % len(spec["api_paths"])]
        status, seconds = client.timed_get(path, timeout=max(budget * 3, 5.0))
        latencies.append(seconds)
        within = status is not None and status // 100 == 2 and seconds <= budget
        ok += within
        if len(ev) < 5 and not within:
            ev.append(evidence("api", path, f"status={status} seconds={seconds:.2f} budget={budget}"))
    worst = max(latencies) if latencies else 0.0
    summary = f"{ok}/{samples} requests answered 2xx within {budget}s; worst {worst:.2f}s"
    ev.insert(0, evidence("api", ",".join(spec["api_paths"]), summary))
    if ok == samples:
        classification, state = "Captured", "measured"
    elif ok:
        classification, state = "Partial", "partial"
    else:
        classification, state = "Not captured", "unavailable"
    base = skipped_signal(spec, "")
    base.pop("skipped_reason")
    base.update(
        classification=classification,
        state_observed=state,
        reason=summary,
        ledger_states=[states.get(i, "unknown") for i in spec["ledger_ids"]],
        found_where={"console_routes": [], "api_paths": list(spec["api_paths"]) if ok else [], "indices": []},
        evidence=ev,
        smallest_fix=spec["smallest_fix"],
    )
    return base


def skipped_signal(spec: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        "id": spec["id"],
        "group": spec["group"],
        "name": spec["name"],
        "classification": SKIPPED,
        "state_observed": "unknown",
        "measured_zero_vs_missing": "n/a",
        "unsupported_per_ledger": spec["unsupported_per_ledger"],
        "ledger_ids": spec["ledger_ids"],
        "expected_where": {
            "console_routes": spec["console_routes"],
            "api_paths": spec["api_paths"],
            "indices": spec["indices"],
        },
        "found_where": {"console_routes": [], "api_paths": [], "indices": []},
        "evidence": [],
        "reason": reason,
        "skipped_reason": reason,
        "owner_team": spec["owner_team"],
        "smallest_fix": None,
    }


# Job posted with one explicit eventId to both tenants by scripts/demo/pipeline/decoy.py (D3 collision probe).
COLLISION_PROBE_JOB_PATH = "/api/v1/jobs/dataobs-demo/tenant-collision-probe"


def verify_isolation(
    client: Client, decoy_client: Client | None, console: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Every acme response must be free of the decoy tenant. Dev-auth pins one tenant per API process, so this is
    not evidence for the OIDC isolation claim.

    With the decoy API, the D3 collision probe is also gated: the probe job must be readable from both tenants. If
    the second tenant's ingest were deduplicated against the first (shared event id), its job would be missing.
    """
    probe_missing: list[str] = []
    if decoy_client is not None:
        probe_missing = [
            f"collision_probe:{tenant}"
            for tenant, c in ((TENANT, client), (DECOY, decoy_client))
            if not c.get_api(COLLISION_PROBE_JOB_PATH).ok
        ]
    leaks = [ref for ref, text in client.seen_text if DECOY in text]
    checked = len(client.seen_text)
    for route, info in (console or {}).items():
        checked += 1
        if info.get("northstar"):
            leaks.append(f"console:{route}")
    if decoy_client is not None:
        leaks += [ref for ref, text in decoy_client.seen_text if TENANT in text]
        checked += len(decoy_client.seen_text)
    result = "skipped" if checked == 0 else ("fail" if leaks or probe_missing else "pass")
    out: dict[str, Any] = {
        "checked_surfaces": checked,
        "northstar_leaks": len(leaks),
        "result": result,
        "decoy_api_checked": decoy_client is not None,
    }
    if decoy_client is not None:
        out["collision_probe"] = "fail" if probe_missing else "pass"
    if leaks:
        out["leaking_surfaces"] = leaks
    if probe_missing:
        out["collision_probe_missing"] = probe_missing
    return out


def load_console_results(directory: Path) -> dict[str, Any] | None:
    path = directory / "console-results.json"
    return json.loads(path.read_text()) if path.exists() else None
