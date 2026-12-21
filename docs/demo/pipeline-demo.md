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
| Not determined (harness) | The probe could not answer: the API rejected the harness request (HTTP 400/405/422), an id could not be discovered because of that, the scope positive control failed, the fault never took effect, or the item was not run (profile, dry run, baseline not recovered). Never a product gap and never a pass. Replaces the former `Skipped` label. |

- **Where it appears** lists the Console route, API path and Elasticsearch index that held evidence, next to the ones expected.
- **State** separates `measured_zero` (a real 0) from `missing`, `stale`, `unknown` and `unavailable`. "Conflated" means the product showed one for the other.
- **Expected, per ledger** marks signals that `docs/product/capability-ledger.yaml` does not claim. They are listed apart and excluded from the ranked gap list.
- **Ranked gap list** orders real gaps by impact, with the owner team (from `docs/development/team-ownership.md`) and the smallest fix.
- **Evidence** is an API excerpt, an Elasticsearch query result or a log excerpt, redacted and capped at 2 KB. Screenshots are in the artifact.

## Probe scope, controls and retained evidence
- Every API probe sends the demo tenant (`acme-retail`; `northstar` for the second API) and environment (`development`) explicitly, as `X-DataObs-Tenant` / `X-DataObs-Environment` headers and an `environment` query parameter.
- **Scope positive controls** (`scope_controls` in `results.json`, matrix section `scope_controls`): data the harness created (OpenLineage jobs/runs/datasets, pathways) must come back from the same probe under that scope. A negative control repeats it under a non-existent environment. A failed control makes an empty answer for that surface `Not determined (harness)`. Incidents and Kafka clusters have no harness-created data, so their control only shows the scope is accepted.
- Any remaining HTTP 422 is `Not determined (harness)`. HTTP 404/500 stay product answers.
- **Self-telemetry**: the demo sets `OTEL_SDK_DISABLED=false` and a gRPC exporter to the collector (the product SDK defaults to disabled and exports over gRPC only). If S01, S02, R01 or F08 still show unknown, that is the product finding.
- **Quality**: the quality-worker is given `scripts/demo/config/quality-demo.yaml`; the image default has no `quality_rules`, so earlier runs registered 0 jobs.
- **Logs**: `scripts/demo/lib/collect_logs.py` keeps one file per service (newest 4 MiB, `--timestamps`, generated secrets scrubbed) plus `decoy-500-windows.json`, which places each decoy HTTP 5xx against every fault window.
- **Re-tests** (`retests`): F-API-INGEST (signal S03, ingest profile stated), cross-tenant fix #472 (isolation and collision probe), Command Center false healthy, lineage 500 under Elasticsearch blocks, Elasticsearch platform signals, self-telemetry. Each restates this run's own results.
- F07 records Elasticsearch's own cluster status, unassigned shards and index blocks during the fault, so the yellow half is reported from Elasticsearch, apart from what DataObs shows.

## Quality worker and scope-control limits (review follow-up)

- `quality-demo.yaml` registers `row_count` jobs only. The engine runs checks with `connection=None`, and `row_count` and `null_check` read SQL tables through that connection, so results may be error results. `quality-worker-facts.json` (from `collect_logs`) reports jobs registered, `Error running check` count and check FAIL lines as separate facts.
- A scope control whose negative probe (non-existent environment) still returns the harness entity (`environment_not_enforced`) gates the covered signals to Not determined (harness), the same as a failed positive control.
- SC-incidents and SC-kafka are scope-accepted-only (HTTP 2xx). The report states this; an empty answer there is not proven in scope.
- Log scrubbing ignores secret values shorter than 8 characters.
