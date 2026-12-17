---
ledger: [platform.deployment]
---
# Configuration reference
This page lists where each kind of configuration lives. It does not list every value. The Helm chart validates values against `values.schema.json`, and `helm/dataobs/README.md` is the chart reference.

## Evidence status
--8<-- "docs-site/generated/capability-platform.deployment.md"

## Where to configure what
| Concern | Where | Rules |
|---|---|---|
| Elasticsearch connection | Kubernetes Secret referenced by the chart | See [External Elasticsearch](external-elasticsearch.md). Secret values never go in values files. |
| OIDC | API settings and the Console runtime ConfigMap (public settings only) | The provider must issue the `dataobs` scope and the `dataobs_access` claim. See [OIDC and Keycloak](oidc-keycloak.md). |
| Console runtime | ConfigMap holding the API URL and public OIDC settings | Set the API origin at the reverse proxy, the authentication mode at the API, and an optional Kibana allowlisted base URL server-side. Never inject Elasticsearch credentials, Kibana credentials or long-lived bearer tokens into the bundle. Source: [`console-configuration.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/console-configuration.md) |
| Images | Chart values | Pin by digest. Digests take precedence over tags. See [Install with Helm](helm-install.md). |
| Network egress | NetworkPolicy CIDRs | Add explicit CIDRs for every external dependency. |
| Kafka observer | Observer YAML | See [Kafka observer](kafka-observer.md). |
| Pathway worker | CLI with tenant, environment and source-stream configuration | See [Pathway worker](pathway-worker.md). |
| Monitor runtime (opt-in, outside the supported platform) | Environment variables | `ELASTICSEARCH_URL`, credentials or API key, `DATAOBS_TENANT_ID`, `DATAOBS_ENVIRONMENT`, a secret-injected `DATAOBS_MONITOR_POSTGRES_DSN` and `DATAOBS_MONITOR_POSTGRES_ALLOWLIST` mapping `schema.table` to permitted columns. Production TLS defaults to `require`. Source: [`monitor-runtime.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/monitor-runtime.md) |
| Telemetry export | Opt-in, bounded, fail-open | See [Monitoring, SLOs and alerting](monitoring-and-slos.md). |
| Privileged-access strong authentication | `DATAOBS_PRIVILEGED_AMR_REQUIRED` | When `true`, `amr` (`mfa` or `otp`) is also required. See [Privileged access](privileged-access.md). |

## Evidence gaps
Sizing, capacity and tuning guidance: default resources are starting points, not sizing evidence. Only the small capacity profile has a release record.
