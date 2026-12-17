---
ledger: [streams.detail]
---
# Cluster 360

Cluster 360 shows one Kafka cluster. It is read-only and needs the `streams:read` permission.

## Routes

| Route | What it opens |
|---|---|
| `/streams/clusters/:clusterId` | Kafka cluster page. |

## Tabs

Overview, Brokers, Topics, Consumer Groups, Connectors, Health, Changes and Incidents. Topic, group, connector and incident identifiers link to their own detail pages. Topic filters and the selected tab are kept in the URL.

## How health is calculated

Health is computed from bounded current broker, topic, partition, consumer-group and connector evidence.

- A measured leaderless partition, an offline replica or a failed connector is critical.
- Under-replication is degraded. A measured broker set without a controller is degraded.
- Missing partition evidence gives `unknown`, not healthy and not zero. A measured zero is shown as zero.
- Observations older than five minutes lower confidence and add `stale_observations`.
- `complete`, `partial`, `stale`, `unknown`, `not_configured` and `unavailable` describe the availability of evidence. They are not Kafka guarantees. Reason codes explain evidence, not root cause.

## Changes and Incidents tabs

These tabs show `Not configured` until a cluster-scoped provider exists. That is not proof that no change or incident occurred.

## Refresh

Refresh is manual by default. You can enable 30-second polling, which pauses while the page is hidden. Changing tenant or environment cancels obsolete requests. There are no write, restart, inspection or remediation controls.

## Evidence status

The table shows the capability-ledger state and validation for this area. `functional_unvalidated` means the code exists and has not passed the validation the ledger requires. See [Evidence states](../concepts/evidence-states.md). A validation dimension marked `defined_not_run` or `missing` is not a pass.

--8<-- "docs-site/generated/capability-streams.detail.md"

## Evidence gaps

- The health query reads at most 200 resources of each projection class. It is a bounded operational view, not a complete census.
- Connect evidence depends on optional collection.
- Hosted Elasticsearch, Playwright and axe evidence needs the retained exact-commit artifact.

## Sources

[`docs/operations/cluster-360-console.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/cluster-360-console.md), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts)
