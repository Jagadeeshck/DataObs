"""Second tenant (northstar): posts OpenLineage runs to the decoy API instance. Acme must never see them."""

from __future__ import annotations

import time

from common import PG_NS, dataset, env, lineage_event, new_run_id, post_lineage, wait_for


def main() -> None:
    api = env("DECOY_API_URL", "http://api-northstar:8080")
    inputs, outputs = [dataset(PG_NS, "northstar_ledger")], [dataset(PG_NS, "northstar_ledger_daily")]
    wait_for(
        lambda: post_lineage(lineage_event("START", "northstar-ledger-load", new_run_id(), inputs, outputs), api)
        or 1 / 0,
        "decoy api",
    )
    while True:
        run = new_run_id()
        post_lineage(lineage_event("START", "northstar-ledger-load", run, inputs, outputs), api)
        post_lineage(lineage_event("COMPLETE", "northstar-ledger-load", run, inputs, outputs), api)
        time.sleep(15)


if __name__ == "__main__":
    main()
