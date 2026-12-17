# Glossary

| Term | Meaning |
|---|---|
| Capability | A unit of product functionality tracked in `docs/product/capability-ledger.yaml`. |
| Ledger | The machine-readable record of each capability's state, release readiness and validation. |
| Implementation state | `validated`, `functional_unvalidated`, `foundation`, `scaffold`, `not_started`, `deprecated` or `optional_integration`. |
| Release readiness | `blocked`, `internal_alpha`, `design_partner` or `production_candidate`. |
| Validation dimension | One of ten independent evidence categories (for example `unit`, `real_stack`, `hosted_ci`). |
| Measured zero | A value observed and found to be zero. Not the same as missing, stale or unknown. |
| Tenant / environment | The scope boundary of all data and access. |
| `dataobs_access` | The access token claim that lists permitted tenants and environments. |
| Profile | A described platform configuration. Only `ephemeral-ci` has release evidence. |
| Exact-SHA evidence | Evidence tied to the specific commit it certifies. A later commit does not inherit it. |
| Stream 360, Pathway | Console and API views of Kafka streams and of end-to-end data paths. |
| OpenLineage | Standard for run and dataset lineage events, ingested by DataObs. |
| OTLP | OpenTelemetry protocol for telemetry ingestion. |
