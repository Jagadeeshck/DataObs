---
ledger: [data.pathways, pathways.pathway_time_travel_v1, pathways.pathway_blast_radius_v1, pathways.pathway_before_after_compare_v1, pathways.pathway_bottleneck_analysis_v1, pathways.pathway_investigation_evidence_v1]
---
# Pathways

A pathway is a tracked route for data through streams and jobs. The Pathway Explorer lists pathways and opens one for investigation.

## Routes

| Route | What it opens |
|---|---|
| `/pathways` | Pathway inventory. |
| `/pathways/:pathwayId` | One pathway. |

## Inventory

Use **Refresh evidence** to repeat the current bounded, URL-backed query. Changing a filter clears its cursor. Partial, stale, empty, unavailable and error states need investigation. None of them imply healthy operation.

## Investigating one pathway

The investigation read endpoints are snapshot, history, blast radius, compare, investigation timeline and investigation evidence. The API paths are `/api/v1/pathways/{pathway_id}/snapshot`, `/api/v1/pathways/{pathway_id}/history`, `/api/v1/pathways/{pathway_id}/blast-radius`, `/api/v1/pathways/{pathway_id}/compare`, `/api/v1/pathways/{pathway_id}/investigation-timeline` and `/api/v1/pathways/{pathway_id}/investigation-evidence`.

- Comparisons use only the bounded projection windows supplied and are non-causal.
- There is no synthetic backfill of history. Topology from before history projection was enabled cannot be proven complete.
- Impact destinations are plain evidence unless a Console route is known.
- Older projections may hold topology identifiers without embedded edge evidence. Those edges show as unavailable until the pathway worker refreshes them.

## Pathway SLOs

SLO definitions use revision ETags. Updates and deletes need `If-Match`, and HTTP 412 means another writer changed the definition, so reload before review. Creation has an explicit review step and creates a disabled draft. The source does not claim runtime evaluation without monitor-result evidence. Changes need the deployment's pathway write capability. No automatic remediation exists.

## Replay

Replay is an operator action (see [Pathway worker](../operator/pathway-worker.md)). It re-reads a bounded window and does not duplicate observations.

## Evidence status

The table shows the capability-ledger state and validation for this area. `functional_unvalidated` means the code exists and has not passed the validation the ledger requires. See [Evidence states](../concepts/evidence-states.md). A validation dimension marked `defined_not_run` or `missing` is not a pass.

--8<-- "docs-site/generated/capability-data.pathways.md"

--8<-- "docs-site/generated/capability-pathways.pathway_time_travel_v1.md"

--8<-- "docs-site/generated/capability-pathways.pathway_blast_radius_v1.md"

--8<-- "docs-site/generated/capability-pathways.pathway_before_after_compare_v1.md"

--8<-- "docs-site/generated/capability-pathways.pathway_bottleneck_analysis_v1.md"

--8<-- "docs-site/generated/capability-pathways.pathway_investigation_evidence_v1.md"

## Evidence gaps

- Change, deployment and rebalance coverage is partial, and the data and incident providers are optional.
- Hosted exact-commit evidence per sub-capability: read the status tables.
- How the topology graph is drawn on the pathway page: not documented in source: unverified.

## Sources

[`docs/operations/pathway-explorer.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/pathway-explorer.md), [`docs/operations/pathway-investigation.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/pathway-investigation.md), [`docs/operations/pathway-replay.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/pathway-replay.md), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts)
