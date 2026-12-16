---
ledger: [pipeline.openlineage, data.asset360]
---
# Lineage and assets

Lineage shows how assets, jobs and runs connect. Asset 360 is the page for one asset. Lineage evidence is ingested through OpenLineage.

## Routes

| Route | What it opens |
|---|---|
| `/lineage` | Lineage. |
| `/assets` | Assets. |
| `/assets/:assetId` | Asset 360. |

## Investigating lineage impact

1. Confirm status, freshness, warnings, cycles and truncation before reading counts.
2. Start with direct column paths, then direct dataset paths, then transitive paths.
3. Read the returned formula, component values and missing evidence.
4. Use quality findings, reliability state and incidents as context only. Temporal correlation is not causation.
5. Open Asset 360, Job, Quality and Data Product pages for authoritative detail.

No observed downstream entity is not proof that no dependency exists. Structural exposure is not confirmed breakage.

## Runtime

The v1 lineage analysis is a deterministic, replay-safe evaluation that writes append-only evidence. A continuously scheduled lineage worker is not enabled in the source change, so runtime health must read `not_configured`, not healthy.

## OpenLineage ingestion

Collectors need `collection:ingest`. Requests are size- and shape-bounded. Credential, token, connection-string, SQL, environment and stack-trace keys are redacted. Raw requests, bearer tokens, SQL and exception bodies are not stored.

## Evidence status

The table shows the capability-ledger state and validation for this area. `functional_unvalidated` means the code exists and has not passed the validation the ledger requires. See [Evidence states](../concepts/evidence-states.md). A validation dimension marked `defined_not_run` or `missing` is not a pass.

--8<-- "docs-site/generated/capability-pipeline.openlineage.md"

--8<-- "docs-site/generated/capability-data.asset360.md"

## Evidence gaps

- The ledger blocker for Asset 360 names missing final-head browser and accessibility evidence.
- No column-lineage coverage claim exists for any source system.
- Graph rendering on the lineage page: not documented in source: unverified.

## Sources

[`docs/operations/lineage-impact-investigation.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/lineage-impact-investigation.md), [`docs/operations/lineage-intelligence-runtime.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/lineage-intelligence-runtime.md), [`docs/security/openlineage-ingestion.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/security/openlineage-ingestion.md), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts)
