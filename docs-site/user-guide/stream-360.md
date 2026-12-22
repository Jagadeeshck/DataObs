---
ledger: [streams.detail]
---
# Stream 360 (topics and consumer groups)

Stream 360 pages show one topic or one consumer group with partition, lag and health evidence.

## Routes

| Route | What it opens |
|---|---|
| `/streams/topics/:streamId` | Topic 360. |
| `/streams/consumer-groups/:groupId` | Consumer Group 360. |

## What the pages do

- Detail requests are cancelled when you leave the view or change tenant or environment.
- Polling, when the host enables it, refreshes every 30 seconds. It is not live streaming and is not described as such.
- Partition health and lag heatmaps have keyboard-focusable labelled cells and a table alternative. Charts include a text summary of the latest value and sample count.
- The topic **Data Flow** tab draws producers, the topic and its consumer groups as a left-to-right graph. Each group edge shows its total lag. The producer edge shows the topic's producer rate. An accessible relationship table lists every edge with its measurement and evidence state, and works without the canvas.
- Edge and node states use an icon and a label as well as colour: healthy, warning, critical, measured zero, no observation, stale, unavailable, partial coverage, unknown and error. A lag of 0 is a measured zero. A null lag is Unknown. Lag size alone is never rated, only the severity the API reports (retention risk) is shown.
- Per-producer and per-group throughput are not provided by the API. Producers are listed only when the application list marks them as producers; otherwise one "Producers (not itemised)" node carries the topic total.
- Only safe topic configuration keys are displayed. Credentials, JAAS configuration, arbitrary client metadata, message inspection and write actions are excluded.

## Reading values

A measured zero is zero. Unknown, `not_configured`, `unavailable` and `stale` are separate states. Missing offsets are Unknown.

## Evidence status

The table shows the capability-ledger state and validation for this area. `functional_unvalidated` means the code exists and has not passed the validation the ledger requires. See [Evidence states](../concepts/evidence-states.md). A validation dimension marked `defined_not_run` or `missing` is not a pass.

--8<-- "docs-site/generated/capability-streams.detail.md"

## Evidence gaps

- Hosted Elasticsearch, browser and accessibility evidence is not retained (ledger blockers).
- Cluster, Connector, Schema and Pathway page redesigns were deferred in the source for this page.
- Per-tab contents of the topic and group pages: unverified.

## Sources

[`docs/operations/stream-360-console.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/stream-360-console.md), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts)
