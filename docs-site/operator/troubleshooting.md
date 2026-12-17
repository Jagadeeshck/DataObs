---
ledger: [platform.migrations]
---
# Troubleshooting
Start with the runbook that matches the reason code or alert. The registry [`runbook-registry.yaml`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/runbook-registry.yaml) maps each reason code to its runbook. `known-issues.yaml` currently lists no entries.

## Evidence status
--8<-- "docs-site/generated/capability-platform.migrations.md"

## First checks on Kubernetes
Inspect `helm status`, events, Deployment conditions, migration Job logs and container logs. Probe API `/livez` and `/readyz`, Console `/healthz` and Collector port 13133. Check Secret names and keys, the Elasticsearch TLS CA and permissions, OIDC reachability, NetworkPolicy CIDRs and DNS, image pull authorization and resource pressure. A missing worker may be an intentional disabled value. Workers have no Service. Uninstall does not delete external Elasticsearch data. Source: [`kubernetes-troubleshooting.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/production/kubernetes-troubleshooting.md).

## Runbooks by reason code
| Reason code | Runbook |
|---|---|
| `ELASTICSEARCH_UNAVAILABLE` | [elasticsearch-dependency-outage](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/elasticsearch-dependency-outage.md), [elasticsearch-outage](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/elasticsearch-outage.md) |
| `ELASTICSEARCH_OVERLOAD` | [elasticsearch-overload](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/elasticsearch-overload.md) |
| `AUTHENTICATION_FAILURE` | [oidc-outage](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/oidc-outage.md), [identity-provider-outage](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/identity-provider-outage.md) |
| `TELEMETRY_UNAVAILABLE` | [telemetry-exporter-outage](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/telemetry-exporter-outage.md) |
| `MIGRATION_FAILURE` | [migration-failure](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/migration-failure.md) |
| `BACKUP_FAILURE` | [backup-stale](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/backup-stale.md) |
| `RESTORE_FAILURE` | [restore-verification-failure](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/restore-verification-failure.md) |
| `KUBERNETES_SECURITY_FAILURE` | [kubernetes-policy-failure](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/kubernetes-policy-failure.md) |
| `RELEASE_VERIFICATION_FAILURE` | [release-integrity-failure](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/release-integrity-failure.md) |
| `WORKER_STALLED` | [worker-stall](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/worker-stall.md) |
| `PRIVILEGED_ACCESS_FAILURE` | [break-glass-access](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/break-glass-access.md) |

## Common cases
- **Every request returns 401, or sign-in fails with `invalid_scope`.** The identity provider must issue the `dataobs` scope and the `dataobs_access` claim, and the access token must carry `sub`, `exp`, `iat`, `iss` and `aud`. See [OIDC and Keycloak](oidc-keycloak.md).
- **Elasticsearch outage.** Readiness fails, the API returns bounded 503 responses and workers back off. Restore routing or the approved service and let probes pass before resuming.
- **Migration failure.** Stop promotion, retain Job logs, restart safely under the migration lock or follow a compatible application rollback. Never edit a released migration. See [Rollback](rollback.md).
- **Worker stall.** Check heartbeat and checkpoint age. Do not infer health from missing telemetry.
- **Console route or navigation problems.** See [Console overview](../user-guide/console-overview.md).

For any case, retain timestamps, reason codes, checksums and the exact release identity. Never bypass security or migrations, delete evidence, expose credentials or declare an unsupported combination healthy. Escalation targets are in [`platform-escalation-matrix.yaml`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/platform-escalation-matrix.yaml).

## Evidence gaps
Most runbooks follow a common template. Runbook execution on a real deployment is not evidenced by the sources used here: unverified.
