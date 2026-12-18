# End-to-end pipeline demo

This harness runs one full data pipeline (Postgres, Kafka, enrichment, batch job, Elasticsearch sink), injects faults, and reports which signals DataObs captured. The same scripts (`scripts/demo/run.sh`) run locally with Docker Compose and in GitHub Actions.

It is dev-auth evidence. The API runs with `DATAOBS_ALLOW_UNAUTHENTICATED_DEV=true`, so the tenant-isolation result does not support the OIDC isolation claim. The report is not a release authorization, not independent verification, and labels nothing "supported". Nothing is sent to pagers, tickets or webhooks, and there is no autonomous remediation.

## Local reduced profile

Needs Docker with at least 6 GB memory and no other `dataobs-*` compose project running.

```bash
scripts/demo/run.sh config                 # validate the compose model, starts nothing
scripts/demo/run.sh all                    # reduced profile: up, verify, always down -v
scripts/demo/run.sh up && scripts/demo/run.sh verify && scripts/demo/run.sh down   # step by step
```

The reduced profile uses 3 partitions, 2 orders/s, and skips faults that need the full stack (F09, F11). `--profile full` locally also needs `--i-know-this-is-heavy`. Credentials are generated per run into `scripts/demo/run-output/demo.env` (mode 600, git-ignored). Output lands in `scripts/demo/run-output/`:

- `results.json` (schema `scripts/demo/schema/results.schema.json`)
- `screenshots/`, `logs/`

Make the report:

```bash
python -m scripts.demo.report --results scripts/demo/run-output/results.json --out scripts/demo/run-output/report.md
```

## Hosted run

`.github/workflows/demo-pipeline.yml` is `workflow_dispatch` only, with `permissions: contents: read`, no caches, no secrets, and images built from the dispatched ref (release GHCR packages are private). Dispatch it yourself:

```bash
gh workflow run demo-pipeline.yml --ref <branch> -f profile=full
```

The job generates credentials, builds, verifies, writes the report into the job summary, tears down in an `if: always()` step, and uploads artifact `demo-pipeline-<sha>-<attempt>` with `results.json`, `report.md`, `logs/` (credentials scrubbed) and `screenshots/`. `demo.env` is never uploaded.

## Reading the report

Each signal (pipeline `P*`, platform `B*`) and fault (`F*`) has one classification:

| Classification | Meaning |
|---|---|
| Captured | Evidence found where expected, within the deadline, with the correct state. |
| Partial | Some evidence appears, for example in an index but not in the API or Console, or with the wrong state. |
| Not captured | No evidence on any checked surface. |
| Skipped | Not run, with a stated reason (profile, dry run, baseline not recovered, harness error). Not a pass. |

- **Where it appears** lists the Console route, API path and Elasticsearch index that held evidence, next to the ones expected.
- **State** separates `measured_zero` (a real 0) from `missing`, `stale`, `unknown` and `unavailable`. "Conflated" means the product showed one for the other.
- **Expected, per ledger** marks signals that `docs/product/capability-ledger.yaml` does not claim. They are listed apart and excluded from the ranked gap list.
- **Ranked gap list** orders real gaps by impact, with the owner team (from `docs/development/team-ownership.md`) and the smallest fix.
- **Evidence** is an API excerpt, an Elasticsearch query result or a log excerpt, redacted and capped at 2 KB. Screenshots are in the artifact.
