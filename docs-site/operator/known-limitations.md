---
ledger: [platform.deployment]
---
# Known limitations
This page restates [`docs/release/known-limitations.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/known-limitations.md) for the v1.0.3 release. If the two disagree, the repository file is authoritative. Nothing here declares a release decision.

## Evidence status
--8<-- "docs-site/generated/capability-platform.deployment.md"

## Scope of the release evidence
- One profile: `ephemeral-ci`. A single-node Kind cluster on a hosted runner, an external Elasticsearch with TLS and authentication, and a Keycloak identity provider. It is not a production or customer environment.
- Single node, small capacity, non-HA. No multi-node, multi-zone, HA or cloud-provider behavior is claimed.
- The supported upgrade paths are v1.0.0 -> v1.0.1 (hosted upgrade certification run 50140607914), v1.0.1 -> v1.0.2 (run 50743680735) and v1.0.2 -> v1.0.3 (run 53200439741, forward-only, see below). A path that skips a release, such as v1.0.0 -> v1.0.2 or v1.0.1 -> v1.0.3, has no direct certification, and there is no N-1 guarantee beyond these single steps. For the v1.0.0 platform evidence, rollback is classified `rollback_not_applicable_first_release`. The upgrade phase also records a rolling restart and a `helm rollback` of Kubernetes resources, not Elasticsearch migrations.
- Disaster recovery is a bounded restore-to-clean-environment drill with no RPO or RTO claim.
- `independently_verified: true` means a separate workflow job re-verified the artifacts. It does not mean an outside organization verified them.
- Supported images: `api`, `console`, `quality-worker`, `pathway-worker`, `kafka-observer`.

## Not covered
- Development, `standard-ha` and `production-ha` topologies are unvalidated.
- Capacity profiles other than small have no retained measurements.
- Cloud, multi-zone, cross-cluster and cross-region topologies are unsupported.
- Upgrades other than v1.0.0 -> v1.0.1, v1.0.1 -> v1.0.2 and v1.0.2 -> v1.0.3 are not certified. Rollback from v1.0.3 to v1.0.2 is not certified. <!-- claim: docs/release/upgrade-policy.yaml current_evidence (run 53200439741) -->
- The platform decision does not cover every capability. Capability states are in [Capability status](../status/status-by-area.md).
- Provider-specific and cloud or database connector support is not claimed.

## Forward-only upgrade from v1.0.2: rollback is blocked by migrations
Upgrading from v1.0.2 to v1.0.3 applies migrations 0042 and `0043_lineage_impact_evaluation_mapping_fields`. They are additive and move the stored terminal migration from 0041 to `0043_lineage_impact_evaluation_mapping_fields`. The path is forward-only and its rollback class is `blocked_by_migration`. It is never `application_only_*`.
* Why: the v1.0.2 registry does not know the stored ids 0042 and 0043. Its migration status lists them in `unknown_orphaned_applied_ids` and sets `ready: false`, so `/readyz` returns 503. After `helm rollback` the v1.0.2 pods never become ready until the two records are removed.
* Evidence: the upgrade evidence (run 53200439741 on the v1.0.3 release commit `f0eb0524`) records the rollback and re-upgrade stages of this path as `not_applicable`. They are neither passes nor skips. The upgrade, migration-state, checksum-immutability, terminal-equals-target and post-upgrade readiness checks stay strict. No rollback to v1.0.2 is claimed.
* Manual recovery for an operator who must go back to v1.0.2 (not a supported rollback; run it only in a maintenance window):
  1. Take and validate an Elasticsearch snapshot first. Do not continue without a restorable snapshot.
  2. Run `helm rollback` to the v1.0.2 revision (or `helm upgrade` to the v1.0.2 chart).
  3. In the migration state index `dataobs-system-migrations-v1`, delete exactly the two documents whose ids start with `0042_` and `0043_` (`0043_lineage_impact_evaluation_mapping_fields` and the 0042 record next to it; list the index first and confirm the ids), for example `DELETE /dataobs-system-migrations-v1/_doc/<id>?refresh=true` for each id. Do not delete any other document and do not edit checksums of the remaining records.
  4. Confirm `/readyz` returns 200 with migrations ready on the v1.0.2 pods.
* The 0042 and 0043 mappings and any data written to the new fields remain in the indices and templates. They are additive and are not reversed. A later upgrade to v1.0.3 applies the two migrations again from the removed records.

## Static evidence
Some security controls rest on evidence of class `hosted_static` (contract tests, configuration review, secret scan, workflow and dependency reports). Such evidence shows that the scanned configuration and code had no findings. It does not show runtime behavior, and an empty scan result is not proof of scanner coverage. See [`evidence-classes.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/security/evidence-classes.md).

## v1.0.3 limits
These are limits of v1.0.3.
* Quality SQL checks need a configured connection. Real connection resolution is not implemented, so SQL-backed checks report `NOT_CONFIGURED`. `NOT_CONFIGURED` results do not yet reach the Command Center, and the Console does not render the status.
* The legacy `/lineage/*` routes and the Asset 360 lineage tab remain empty, and the Command Center lineage count is not fed.
* Elasticsearch heap, watermark, latency and rejected-write metrics, DataObs self-telemetry and PostgreSQL metrics remain `unknown`. Only the Elasticsearch cluster component state is measured, from `_cluster/health`.
* The jobs and runs lists read at most 1000 documents per tenant, unsorted.
* A retry after a partial OpenLineage write is deduplicated and may leave projections missing.
* A persisted impact analysis is returned for an identical request until its retention ends.
* Assets whose ids end in `/graph`, `/impact` or `/columns/<x>` are not reachable through the bare asset route.
* Incident suppression and correlation data that v1.0.2 wrote to the non-bootstrapped names `dataobs-incident-suppressions-write` and `dataobs-incident-correlations-write` is orphaned, because v1.0.3 uses the bootstrapped `-v1` aliases. Check with `GET _cat/indices/dataobs-incident-*-write?v` and look for indices named exactly those two names (the bootstrapped `-v1-write` aliases can match the pattern and are not orphans). Take a snapshot first, then remove only those indices.
* The Elasticsearch rollover privilege that migration 0043 needs on a secured cluster has not been proven on a hosted secured run.
* The fixable-HIGH base-image CVE list for v1.0.3 comes from the certification scan of the release commit, not from the v1.0.2 list in the repository file.
## OpenLineage cross-tenant isolation (fixed in v1.0.2)
In v1.0.0 and v1.0.1, deployments where several tenants ingest OpenLineage events into one API instance could expose one tenant's lineage assets, columns, runs and edges to another tenant, and could drop or merge events of tenants that share an event id or dataset name (defects D1 to D3). These are fixed in v1.0.2. Single-tenant installs were not exposed.
- Until a multi-tenant deployment is upgraded to v1.0.2, run one tenant per deployment, or block `/api/v1/openlineage/events` and `/api/data-observability/lineage/events` at the ingress. The v1.0.0 and v1.0.1 release evidence did not exercise OpenLineage ingest as one tenant and reads as another. <!-- claim: .agents finding D1-D3; source src/api/app.py OpenLineage service wiring -->
- Multi-tenant installs: data ingested before the fix cannot be safely re-attributed to a tenant. Treat it as untrusted and re-ingest. After the upgrade, a non-deployment tenant sees its lineage again only after its producers re-send events.
- Single-tenant installs keep reading their existing data. A replayed pre-fix event is projected once more.
- D4 remains a known limitation: asset, column and column-lineage-edge ids do not include the environment, so environments of one tenant that ingest the same dataset name merge. The fix needs a reindex or read-through plan and is deferred.
- The legacy graph routes `/lineage/nodes`, `/lineage/edges` and `/lineage/impact/{node_id}` read the request-tenant store since v1.0.2, so other tenants get an empty result instead of the deployment tenant's legacy graph. They are not scoped to the environment.
- Lineage environment isolation (fixed in v1.0.3): in v1.0.0 through v1.0.2 the lineage edge reads did not filter by environment (in v1.0.2 they filtered by tenant; v1.0.0 and v1.0.1 had the tenant defect D1 to D3), so a request for one environment returned the edges of every environment of that tenant. v1.0.3 filters on the environment as well. The v1.0.2 tenant filter is unchanged. D4 is unchanged.
The repository file is authoritative for the full description.
## Released chart metadata
The v1.0.0 and v1.0.1 charts carry candidate metadata (`1.0.0-rc.1-run...`, `1.0.1-rc.1-run...`), so `helm list` shows those values. From v1.0.2 the chart is packaged with the final `X.Y.Z` version and appVersion.
## Known image vulnerabilities
A scan of the v1.0.0 images found no HIGH or CRITICAL findings in `api`, `console` and `quality-worker`. `kafka-observer` and `pathway-worker` each had 11 HIGH findings in Debian OpenSSL packages. The release gate enforces CRITICAL findings only. Operators who require zero HIGH findings should not deploy `kafka-observer` or `pathway-worker` from this release. The repository file names the CVE identifiers and says a later patch release is intended. That release is not published, and this documentation does not describe it as released.

## No API surface for credential and recovery actions
v1.0.0 has no API endpoint for credential or recovery actions. They are operator procedures: [Credential rotation](credential-rotation.md), [Backup and restore](backup-restore.md), [Disaster recovery](disaster-recovery.md).

## Opt-in components outside the supported platform
- `monitor-runtime`: disabled by default (`monitorRuntime.enabled: false`). It reports not ready until a production observation provider exists. The ledger keeps `monitoring.runtime` at release readiness `blocked`. Automated monitors are not a v1.0.0 platform claim.
- `scanner-worker`: disabled by default (`scannerWorker.enabled: false`). The chart mounts no scanner configuration, so the worker exits with `FileNotFoundError` and crash-loops. No scanner or database-connector support claim is made.

## Identity provider requirements
- The API requires the `dataobs` scope and reads tenant access from the `dataobs_access` claim. Without them every request returns 401 and Console sign-in can fail with `invalid_scope`.
- The access token needs `sub`, `exp`, `iat`, `iss` and `aud`.
- Strong authentication for privileged actions needs the `acr` and `auth_time` claims.
- Only the Keycloak test realm was exercised. No identity-provider compatibility claim is made.

## Authorization model
Authorization uses identity-provider claims only. Role bindings are stored but inert. See [Privileged access](privileged-access.md).
