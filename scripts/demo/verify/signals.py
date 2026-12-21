"""One verifier per matrix signal id. Reads DataObs only."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import yaml

from scripts.demo.lib.classify import (
    NOT_DETERMINED,
    Observation,
    Probe,
    classify_signal,
    entity_node,
)
from scripts.demo.lib.dataobs_client import DECOY, TENANT, Client, poll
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
        if path:
            obs.api.append(client.get_api(path))
            continue
        why = client.unresolved.get(template, "unresolved")
        code = re.search(r"http (\d{3})", why)
        obs.api.append(
            Probe(
                "api",
                template,
                False,
                f"unresolved id ({why})",
                status=int(code.group(1)) if code else None,
                state="missing",
            )
        )
    obs.es = [client.es_probe(index) for index in spec["indices"]]
    if console is not None and spec["console_routes"]:
        routes = [console[r] for r in spec["console_routes"] if r in console]
        obs.console_ok = all(r.get("ok") for r in routes) if routes else None
    return obs


def failed_controls_for(spec: dict[str, Any], controls: list[dict[str, Any]] | None) -> list[str]:
    """Names of failed scope controls whose covered path prefixes include one of the signal's API paths."""
    return [
        c["id"]
        for c in controls or []
        if (c["result"] == "fail" or c.get("negative_control") == "environment_not_enforced")
        and any(p.startswith(tuple(c["covers"])) for p in spec["api_paths"])
    ]


def verify_signal(
    client: Client,
    spec: dict[str, Any],
    states: dict[str, str],
    console: dict[str, Any] | None = None,
    controls: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    obs = observe(client, spec, console)
    result = classify_signal(
        obs,
        spec["entity_terms"],
        spec["unsupported_per_ledger"],
        TENANT,
        spec["metric_fields"],
        failed_controls_for(spec, controls),
    )
    found_api = [p.ref for p in obs.api if p.ok]
    found_idx = [p.ref for p in obs.es if p.ok and p.doc_count > 0]
    matched = [evidence("api", p.ref, p.matched) for p in obs.api if p.matched]
    undetermined = result["classification"] == NOT_DETERMINED
    zero_only = result["classification"] == "Partial" and "zero values" in result["reason"]
    null_only = result["classification"] == "Partial" and result["state_observed"] == "missing"
    ev = (
        matched
        + [evidence("api", p.ref, p.text) for p in obs.api[:2] if not p.matched]
        + [evidence("es_query", p.ref, f"docs={p.doc_count} {p.text}") for p in obs.es[:2]]
    )
    if undetermined:
        result["skipped_reason"] = result["reason"]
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
        "smallest_fix": None if undetermined else spec["smallest_fix"],
    }


def verify_scope_controls(
    client: Client,
    matrix: dict[str, Any],
    deadline_s: float = 60.0,
    interval_s: float = 10.0,
    sleep=time.sleep,
) -> list[dict[str, Any]]:
    """Prove the probe scope (tenant + environment) is right before reading 'no data' as a finding.

    Positive control: a probe of data the harness itself created (OpenLineage jobs/runs/datasets, pathways) must return
    it under the explicit scope. Negative control: the same probe under an environment that does not exist must not
    return it, which shows the environment parameter is honored. A control with no harness-created data
    (`positive_control: none`) can only show the scope is accepted (HTTP 2xx).
    """
    out: list[dict[str, Any]] = []
    for spec in matrix.get("scope_controls", []):
        terms = spec.get("terms", [])

        def read(env: str | None = None, spec=spec) -> Probe:
            return client.get_api(spec["path"], env)

        def found(p: Probe, terms=terms) -> bool:
            return p.ok and entity_node(p.payload, terms, client.tenant) is not None

        if not terms:
            probe = read()
            result, note = (
                ("pass", "scope accepted (HTTP 2xx); harness creates no data for this surface")
                if probe.ok
                else ("fail", f"scope probe failed: {probe.text}")
            )
            out.append({**_control_head(spec, client), "result": result, "note": note, "kind": "scope_accepted_only"})
            continue
        probe, ok = poll(read, found, deadline_s, interval_s, sleep)
        negative = read("scope-control-absent-env")
        leaked = found(negative)
        note = (
            f"harness-created entity {terms} {'returned' if ok else 'NOT returned'} under tenant={client.tenant} "
            f"environment={client.environment}; probe {probe.text[:80] if not probe.ok else 'HTTP ' + str(probe.status)}"
        )
        out.append(
            {
                **_control_head(spec, client),
                "kind": "positive",
                "result": "pass" if ok else "fail",
                "negative_control": (
                    "environment_not_enforced" if leaked else ("enforced" if negative.ok else "not_run")
                ),
                "note": note,
                "evidence_excerpt": (probe.matched or "")[:300],
            }
        )
    return out


def _control_head(spec: dict[str, Any], client: Client) -> dict[str, Any]:
    return {
        "id": spec["id"],
        "path": spec["path"],
        "covers": spec["covers"],
        "tenant": client.tenant,
        "environment": client.environment,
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
    base["smallest_fix"] = None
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
        "classification": NOT_DETERMINED,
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
