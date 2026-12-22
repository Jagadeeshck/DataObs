---
ledger: [monitoring.data_quality_console_v1, monitoring.runtime, monitoring.data_slo, data.quality_drift]
---
# Quality, monitors and data contracts

The Data Quality area shows canonical quality evidence, monitors, findings and data contracts.

## Routes

| Route | What it opens |
|---|---|
| `/quality` | Data Quality overview. |
| `/quality/monitors` | Monitors list. |
| `/quality/monitors/new` | Create monitor. |
| `/quality/monitors/:monitorId` | Monitor 360. |
| `/data-contracts` | Data Contracts. |
| `/data-contracts/new` | New Data Contract. |
| `/data-contracts/:contractId` | One contract. |
| `/data-contracts/:contractId/versions/:version` | One contract version. |

## Reading a card

An unavailable card means the provider or request is unavailable. Unknown means no conclusion exists. Not configured means an optional provider is absent. Zero is shown only when the API measured and returned zero. Check the displayed source and observation timestamp before acting.

## Monitors

- Authoring creates a **draft**. It takes an opaque connection reference, never credentials or unrestricted SQL. Enabling is a separate, confirmed step.
- **Run now** returns an execution identifier and a `queued` status only. Use runtime evidence to see whether it completed.
- Lifecycle changes use the monitor ETag. On HTTP 412 the Console refreshes and you must review before retrying. Archive, enable and disable ask for confirmation.
- Tenant and environment come from the authenticated context, not form fields.
- API paths include `/api/v1/quality/monitors` and `/api/v1/quality/overview`.

## Reading the Monitor 360 chart
Open **Evaluations** to see observed values against the expected range. The shaded band is the range the evaluation reported (`expected_minimum` to `expected_maximum`). Where an evaluation reports no range, for example while the baseline is learning, the band is absent. Nothing is estimated. Breach markers appear only where the evaluation says `breached`. **Observations** shows values only.

Each state has its own icon and text under the chart, so colour is never the only cue: **✖** breach, **0** measured zero (a real reading of zero), **∅** no observation (a gap in the line), **◐** partial coverage (evaluation had missing inputs), **◷** stale (latest evidence is older than two schedule intervals; no claim is made for schedules the Console cannot read) and **⊘** unavailable (the section could not be loaded). An accessible data table lists every point with its evidence state, breach flag and expected range.

## Adaptive baselines

Start with balanced sensitivity, at least 14 eligible observations, a window of up to 60 observations or 90 days, and relevant hourly or weekday seasonality. Breaches, backfills, maintenance, stale or incomplete evidence and exclusions do not train the baseline. Check stale or degraded state before reading a pass. Reset needs the monitor permission, a reason and `If-Match`, and creates a new generation without deleting history. Recommendations are accepted, rejected or deferred by a person. Policy is never changed automatically.

## Findings and incidents

Open Findings in Monitor 360 and follow an incident link only when the backend supplies an incident identity. No identity does not mean no impact.

## Data SLOs

Choose an asset or job, an SLI family and evidence sources, an objective, a bounded window, a missing-evidence policy and exclusions. Review the visible formula, create a draft, optionally run a labelled bounded historical simulation, then activate. A 100% objective is allowed with a zero-budget warning. Material updates need `If-Match`, an actor and a reason, and create a revision.

## Data contracts

Review the effective version fingerprint and evidence timestamps first. Separate direct violations from potential, unknown, unavailable, stale or suppressed evidence. Lineage impact means "potentially affected" or "structurally downstream", not proof of downstream failure.

## Evidence status

The table shows the capability-ledger state and validation for this area. `functional_unvalidated` means the code exists and has not passed the validation the ledger requires. See [Evidence states](../concepts/evidence-states.md). A validation dimension marked `defined_not_run` or `missing` is not a pass.

--8<-- "docs-site/generated/capability-monitoring.data_quality_console_v1.md"

--8<-- "docs-site/generated/capability-monitoring.runtime.md"

--8<-- "docs-site/generated/capability-monitoring.data_slo.md"

--8<-- "docs-site/generated/capability-data.quality_drift.md"

## Evidence gaps

- The automated monitor runtime (`monitor-runtime`) is opt-in, reports not ready until a production observation provider exists, and is not part of the v1.0.0 supported platform ([known limitations](../operator/known-limitations.md)).
- The source states that dedicated Data Contract worker CLIs and the complete Data Contract and adaptive API and Console closure were missing at the time it was written, and that these surfaces must not be advertised as ready for production use. Check the status table for current state.
- The layout of the contract and monitor pages: not documented in source: unverified.

## Sources

[`docs/operations/data-quality-console.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/data-quality-console.md), [`docs/operations/monitor-runtime.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/monitor-runtime.md), [`docs/operations/adaptive-monitor-baselines.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/adaptive-monitor-baselines.md), [`docs/operations/data-contract-investigation.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/data-contract-investigation.md), [`docs/operations/data-slo-authoring.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/data-slo-authoring.md), [`docs/operations/team2-data-intelligence-runtime.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/team2-data-intelligence-runtime.md), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts)
