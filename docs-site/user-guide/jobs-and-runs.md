---
ledger: [pipeline.jobs, pipeline.adapters]
---
# Jobs and runs

The Jobs area lists scheduled and observed jobs, their runs and run comparisons. Job and run evidence arrives through OpenLineage and the Airflow, dbt and Spark adapters.

## Routes

| Route | What it opens |
|---|---|
| `/jobs` | Jobs list. |
| `/jobs/:jobId` | One job. |
| `/runs/:runId` | One run. |
| `/runs/compare` | Run comparison. |

## Investigating a job or run

Start with the policy revision and evidence timestamp. Then look at the expected-to-actual association, schedule confidence, start delay, completion deadline, duration, attempts, quality and dependency evidence. Treat direct identifiers as direct, time overlap as correlated, lineage hypotheses as inferred and absent evidence as unknown. Correlation is not root cause. Do not copy raw payloads, SQL, rows, credentials or stack traces into notes.

## Missing runs

A run is missing only when interval, cron, external or event-driven schedule evidence has enough confidence and the grace period has passed. Ad-hoc and unknown schedules stay `unknown`. Before escalating, check `expected_at`, schedule source and confidence, paused state, maintenance windows, the last observed run, clock alignment and scheduler health. Attach direct scheduler evidence to any incident.

## Access

Job and run browsing needs the `jobs:read` permission. Collectors need `collection:ingest`. Authentication selects the tenant and environment, and request bodies cannot override them.

## Evidence status

The table shows the capability-ledger state and validation for this area. `functional_unvalidated` means the code exists and has not passed the validation the ledger requires. See [Evidence states](../concepts/evidence-states.md). A validation dimension marked `defined_not_run` or `missing` is not a pass.

--8<-- "docs-site/generated/capability-pipeline.jobs.md"

--8<-- "docs-site/generated/capability-pipeline.adapters.md"

## Evidence gaps

- The demo for this area has not executed the real Airflow, dbt, Spark, Elasticsearch, browser or approval scenarios according to its own text. Its draft status is stated there.
- Do not infer support for specific Airflow, dbt or Spark versions. The ledger row for the adapters is the evidence.
- Job and run page layout: not documented in source: unverified.

## Sources

[`docs/operations/job-run-investigation.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/job-run-investigation.md), [`docs/operations/missing-run-investigation.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/missing-run-investigation.md), [`docs/demo/job-run-explorer.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/demo/job-run-explorer.md), [`docs/security/openlineage-ingestion.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/security/openlineage-ingestion.md), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts)
