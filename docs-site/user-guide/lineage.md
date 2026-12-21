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

## Using the Lineage Explorer
The `/lineage` page draws a bounded, interactive graph with Cytoscape. It reads the tenant-scoped `/api/v1/lineage/assets/{asset_id}/graph` route in dataset mode and `/api/v1/lineage/assets/{asset_id}/columns/{column}` in column mode.
- Enter a root asset, choose dataset or column mode, a direction (upstream, downstream or both) and a depth from 1 to 10. The query is kept in the page URL.
- The layout is layered left to right: upstream assets on the left, the root in the centre, downstream assets on the right.
- Selecting a node highlights everything upstream and downstream of it and the connecting edges. The side panel shows upstream and downstream counts. When the graph is truncated the counts read "at least".
- Solid edges are observed (`direct`). Dashed edges are inferred or correlated. Dotted edges are unknown or stale. Non-observed edges also carry a text label. Selecting an edge shows its confidence, evidence references, job, run, provider and observation time.
- The page renders at most 200 nodes and 500 edges. A truncated response shows an explicit "Partial" notice that the view is not the complete blast radius.
- Measured zero, missing, stale, unavailable, partial, unknown and error each have their own icon and label, so colour is never the only cue. A response with zero edges is shown as measured zero only when the API reports the evidence as available.
- The node list and the edge table are an equivalent alternative to the canvas. In the node list, up and down arrows move between nodes and left and right arrows follow an upstream or downstream edge.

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
- Graph rendering on the lineage page is covered by Console unit tests and a Playwright/axe spec with mocked API fixtures only. It has not been validated against a live lineage store.

## Sources

[`docs/operations/lineage-impact-investigation.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/lineage-impact-investigation.md), [`docs/operations/lineage-intelligence-runtime.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/lineage-intelligence-runtime.md), [`docs/security/openlineage-ingestion.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/security/openlineage-ingestion.md), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts), [`ui/dataobs-console/src/features/lineage/LineageExplorer.tsx`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/features/lineage/LineageExplorer.tsx)
