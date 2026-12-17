---
ledger: [platform.self_observability]
---
# Monitoring, SLOs and alerting
This page covers observing the DataObs platform itself. For data-quality SLOs that users author in the Console, see [Quality and monitors](../user-guide/quality-and-monitors.md).

## Evidence status
--8<-- "docs-site/generated/capability-platform.self_observability.md"

Per the source, the telemetry runtime is locally testable. Hosted exact-commit capture and operational certification are pending.

## Health endpoints
`/livez` only proves the process can answer. `/startupz` reports local initialization. `/readyz` gates serving dependencies and returns bounded reason codes. Operator detail is authenticated, for example `/api/v1/platform/fleet`. Never treat missing evidence as healthy. Source: [`platform-health.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/platform-health.md).

## Telemetry
The backend runtime is `src/telemetry.py`. Export is opt-in, bounded, TLS-oriented and fail-open. Loss of telemetry may reduce operator visibility but must not fail product traffic. Metric dimensions are allowlisted. The catalogue is [`platform-metrics.yaml`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/platform-metrics.yaml). Source: [`platform-self-observability.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/platform-self-observability.md).

## SLO targets
The SLO file defines targets, not achievement ([`platform-slos.yaml`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/platform-slos.yaml)). Missing or empty windows are `insufficient_data`.

| SLO | Objective | Window |
|---|---|---|
| `api-serving-availability` | 0.995 | 30d |
| `api-read-latency` (below 500 ms) | 0.99 | 30d |
| `api-mutation-latency` (below 1000 ms) | 0.99 | 30d |
| `worker-execution-reliability` | 0.99 | 30d |
| `worker-freshness` | 0.99 | 30d |
| `security-control-availability` | 0.999 | 30d |
| `backup-protection` | no objective set | 30d |
| `release-integrity` | 1.0 | per release |

Do not delete failing events, exclude 429 or 5xx ad hoc, or claim an RPO/RTO from an unmeasured target. Source: [`platform-slos.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/platform-slos.md).

## Alerts
Catalogue alerts (for example `api-readiness-unavailable`, `worker-checkpoint-stale`, `backup-stale`, `migration-mismatch`) use sustained thresholds and portable signals. Do not silence broadly, add tenant labels, or install optional monitoring CRDs without operator approval. Catalogue: [`platform-alerts.yaml`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/platform-alerts.yaml). Source: [`platform-alerting.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/platform-alerting.md).

## Evidence gaps
- SLO targets have no recorded achievement in the sources used for this page.
- Alert delivery to a paging system is not described here: unverified.
