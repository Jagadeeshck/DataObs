"""Second tenant (northstar): posts OpenLineage runs to the decoy API instance. Acme must never see them."""

from __future__ import annotations

import time

import requests
from common import PG_NS, dataset, env, lineage_event, log, new_run_id, post_lineage, wait_for

# Tenant-collision probe (D3). Both tenants' API processes write to the shared raw-event index, so one explicit
# eventId and dataset name posted for both must be accepted for both. Dev-auth pins one tenant per API process, so this
# does not exercise D1 (request-tenant store); that is covered by the platform certification tenant phase.
# The log line is informational; the gate is scripts/demo/verify/signals.verify_isolation, which fails isolation when
# the probe job is not readable from both tenants' APIs.
COLLISION_EVENT_ID = "demo-tenant-collision-probe-0001"
COLLISION_JOB = "tenant-collision-probe"
COLLISION_DATASET = "shared_collision_probe"


def collision_probe_event() -> dict:
    event = lineage_event(
        "COMPLETE",
        COLLISION_JOB,
        "tenant-collision-probe-run",
        [dataset(PG_NS, COLLISION_DATASET)],
        [dataset(PG_NS, COLLISION_DATASET + "_out")],
    )
    event["eventId"] = COLLISION_EVENT_ID
    event["eventTime"] = "2026-01-01T00:00:00Z"  # fixed so the same payload is identical for both tenants
    return event


def _post_probe(event: dict, api_url: str) -> dict | None:
    """POST and return the JSON body (None on any failure); post_lineage drops the body, so dedup is invisible there."""
    try:
        resp = requests.post(api_url + "/api/v1/openlineage/events", json=event, timeout=10)
        return resp.json() if resp.status_code // 100 == 2 else None
    except (requests.RequestException, ValueError):
        return None


def post_collision_probe(acme_api: str, decoy_api: str) -> bool:
    """Post the same event to acme, then to northstar. Pre-fix the second post was deduplicated or rejected (409)."""
    event = collision_probe_event()
    first, second = _post_probe(event, acme_api), _post_probe(event, decoy_api)
    ok = first is not None and second is not None and not second.get("deduplicated")
    log("decoy", f"collision probe accepted_for_both_tenants={ok}")
    return ok


def main() -> None:
    api = env("DECOY_API_URL", "http://api-northstar:8080")
    inputs, outputs = [dataset(PG_NS, "northstar_ledger")], [dataset(PG_NS, "northstar_ledger_daily")]
    wait_for(
        lambda: post_lineage(lineage_event("START", "northstar-ledger-load", new_run_id(), inputs, outputs), api)
        or 1 / 0,
        "decoy api",
    )
    post_collision_probe(env("DATAOBS_API_URL", "http://api:8080"), api)
    while True:
        run = new_run_id()
        post_lineage(lineage_event("START", "northstar-ledger-load", run, inputs, outputs), api)
        post_lineage(lineage_event("COMPLETE", "northstar-ledger-load", run, inputs, outputs), api)
        time.sleep(15)


if __name__ == "__main__":
    main()
