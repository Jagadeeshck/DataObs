---
ledger: [incidents.core, incidents.replay, incidents.workbench, incidents.recurrence_similarity_intelligence]
---
# Incidents

Incidents group findings into trackable events with a timeline, evidence and responses. The Incident Workbench adds cases, workflows, approvals and actions. Automation is approval-bound. No autonomous or destructive remediation is enabled.

## Routes

| Route | What it opens |
|---|---|
| `/incidents` | Incident list. Needs `incidents:read`. |
| `/incidents/:incidentId` | One incident. |
| `/incidents/event-storms` | Event Storms. |
| `/incidents/event-storms/:floodId` | One event storm. |
| `/incidents/correlation-groups/:groupId` | One correlation group. |

## Pipeline

Findings are normalized into versioned contracts, deterministically deduplicated and correlated into incidents. Incidents link to Kibana workflows, Elastic Cases, notifications, approval records and safe DataObs actions. Observability Streams enrichment and event-driven workflow triggers are optional technical-preview features. Critical detection, persistence, deduplication, notifications and recovery use stable documented APIs.

## Provider states

`not_configured` means a provider is absent, and a preview in that state is informational, not an execution. `unsupported` means the API does not support it. `unlicensed` and `unavailable` stay distinct from each other. `unknown` evidence is not a measured zero.

## Errors you may see

- HTTP 400 on a cursor: filters, sorting or page size changed. Restart paging. Page cursors live 15 minutes, and the point-in-time view lives two minutes.
- HTTP 404 is scope-safe. The incident may be absent or in another tenant or environment.
- HTTP 409: the incident changed after you read it. Refresh, review the new revision and retry on purpose.
- HTTP 400 on a mutation with no `Idempotency-Key` is intended. Use one key for every retry of the same operation.

## Incident detail investigation layout
`/incidents/:incidentId` opens a dense investigation view. A summary strip shows occurrences, affected assets, evidence confidence and last observation. The main column holds the overview, the impact graph, the timeline and collaboration. The side column holds evidence confidence, findings, affected assets, related changes and automation.
- **Evidence confidence** maps the incident's data status and coverage onto the seven states: measured zero, missing, stale, unavailable, partial, unknown and error. A complete result with evidence items shows as Complete. Each state has its own icon and label, so colour is never the only cue. Wording the Console does not recognise shows as Unknown, never as Complete.
- **Impact graph** reads the tenant-scoped lineage graph (`/api/v1/lineage/assets/{asset_id}/graph`) for the first affected asset, bounded to 200 nodes and 500 edges. The downstream list below the graph is the accessible alternative, and selecting an item highlights it in the graph. A 404 shows Missing, any other failure shows Unavailable, and neither is shown as zero impact.
- **Related changes** lists lineage edges that carry a job, run or observation time, newest first. A missing confidence reads "Confidence unknown", not 0%.
- **Timeline** is ordered oldest first. An event without a valid time is kept and marked "Time unknown".
- **Automation** stays preview-only. The Console cannot execute an action, and approval is required before any execution elsewhere.
## Event storms

`/incidents/event-storms` shows state, a representative incident, rates and counts, affected topology, suppression count and the current notification intent. Read the timeline and bypass reason codes before responding. Correlation is associative, not causal, and the member list can be a bounded sample. Flood control never rejects findings or incidents. A coalesced decision changes notification intent only. Critical and impact bypasses stay visible. Delivery by a provider is outside this runtime.

## Actions and approval

Use a fresh deterministic preview and check its exact target, risk and provider state. Request an independent approval only when required. Preview, approval, queueing and provider acceptance are not recovery. Do not reuse an approval, bypass `not_configured`, paste credentials or requeue an uncertain operation by hand. Safe actions cannot alter a database schema, change business data, run arbitrary SQL or shell, change credentials or kill arbitrary sessions.

## Demo

The incident automation demo runs under Docker Compose and checks duplicate-finding deduplication, workflow validation and the absence of a sentinel secret. It is a demo, not a deployment profile.

## Evidence status

The table shows the capability-ledger state and validation for this area. `functional_unvalidated` means the code exists and has not passed the validation the ledger requires. See [Evidence states](../concepts/evidence-states.md). A validation dimension marked `defined_not_run` or `missing` is not a pass.

--8<-- "docs-site/generated/capability-incidents.core.md"

--8<-- "docs-site/generated/capability-incidents.replay.md"

--8<-- "docs-site/generated/capability-incidents.workbench.md"

--8<-- "docs-site/generated/capability-incidents.recurrence_similarity_intelligence.md"

## Evidence gaps

- Strict Elasticsearch template execution for the workbench was not available in the source's closure environment, so it is stated as needing the opt-in environment.
- Delivery to external pagers or ticket systems is not claimed. Any such send is outside this runtime.
- Watchers, tasks, approvals and executions appear only when backed by durable services. No external connector is fabricated.
- Page layout and controls of the incident page: not documented in source: unverified.

## Sources

[`docs/operations/incident-workbench.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/incident-workbench.md), [`docs/operations/incident-response.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/incident-response.md), [`docs/operations/event-storm-response.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/event-storm-response.md), [`docs/operations/approval-and-remediation.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/approval-and-remediation.md), [`docs/demo/incident-automation.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/demo/incident-automation.md), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts)
