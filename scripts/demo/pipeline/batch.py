"""Daily aggregate over orders_curated. Modes: ok | fail | late. Emits OpenLineage run events with quality metrics."""

from __future__ import annotations

import argparse
import sys

from common import (
    PG_NS,
    dataset,
    lineage_event,
    log,
    new_run_id,
    pg,
    post_lineage,
    quality_facet,
    schema_facet,
    wait_for,
)

JOB = "orders-daily-aggregate"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["ok", "fail", "late"], default="ok")
    parser.add_argument("--attempt", type=int, default=1)
    parser.add_argument("--nominal-hours-ago", type=float, default=0.0)
    parser.add_argument(
        "--expect-exit", type=int, default=0, help="fault injector: exit 0 although the run is reported FAILED"
    )
    args = parser.parse_args(argv)
    conn = wait_for(pg, "postgres")
    run_id = new_run_id()
    attempt = {"dataobs_attempt": {"_producer": "demo", "_schemaURL": "x", "attempt": args.attempt}}
    nominal = args.nominal_hours_ago if args.mode == "late" else None
    inputs = [
        dataset(
            PG_NS,
            "orders_curated",
            schema_facet([("order_id", "int8"), ("customer_id", "text"), ("amount", "numeric")]),
        )
    ]
    outputs = [dataset(PG_NS, "orders_daily")]
    post_lineage(lineage_event("START", JOB, run_id, inputs, outputs, attempt, nominal))
    if args.mode == "fail":
        log("batch", "injected failure")
        post_lineage(
            lineage_event(
                "FAIL",
                JOB,
                run_id,
                inputs,
                outputs,
                {
                    **attempt,
                    "errorMessage": {
                        "_producer": "demo",
                        "_schemaURL": "x",
                        "message": "injected batch failure",
                        "programmingLanguage": "python",
                    },
                },
                nominal,
            )
        )
        return 0 if args.expect_exit else 1
    rows, total, nulls = conn.execute(
        "SELECT count(*), coalesce(sum(amount),0), count(*) FILTER (WHERE customer_id IS NULL) FROM orders_curated"
    ).fetchone()
    conn.execute("DELETE FROM orders_daily WHERE day = current_date")
    conn.execute("INSERT INTO orders_daily (day, order_count, total) VALUES (current_date, %s, %s)", (rows, total))
    outputs = [dataset(PG_NS, "orders_daily", quality_facet(1, {}))]
    inputs[0]["facets"].update(quality_facet(rows, {"customer_id": nulls}))
    post_lineage(lineage_event("COMPLETE", JOB, run_id, inputs, outputs, attempt, nominal))
    log("batch", f"mode={args.mode} rows={rows} nulls={nulls}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
