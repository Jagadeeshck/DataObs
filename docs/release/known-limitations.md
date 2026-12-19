# Known limitations: DataObs v1.0.1
The v1.0.0 limitations are carried forward unless stated otherwise below. This document states what the release evidence covers and what it does not. The GO/NO_GO decision is determined by the hosted certification of the release commit and recorded in the GitHub release. Nothing in this file declares GO. A capability or platform claim is valid only where hosted evidence for the release commit supports it.
## Certified scope (ephemeral-ci)
The supported-platform evidence describes one profile, `ephemeral-ci`, and nothing larger.
* Infrastructure: a single-node Kind 1.30 cluster with Calico on a GitHub-hosted runner, an external Elasticsearch 9.5.7 with TLS and authentication, and a Keycloak identity provider. It is not a production or customer environment.
* Single node, small capacity, non-HA. No multi-node, multi-zone, HA or cloud-provider behavior is claimed.
* The one supported upgrade path is v1.0.0 -> v1.0.1, certified in place by the hosted upgrade certification `team-0-upgrade-certification-v1.yml` run 50140607914 on the v1.0.1 release commit `57252e5d` (install of the released v1.0.0 by its pinned digests, upgrade, rollback and re-upgrade). It covers only the exact digests that run records. The v1.0.0 supported-platform evidence itself is same-version only (`upgrade_source: null`). No N-1 claim exists beyond v1.0.0 -> v1.0.1, and there is no downgrade or rollback guarantee beyond the Kubernetes-resources rollback that run exercises. For the same-version platform evidence, rollback is classified `rollback_not_applicable_first_release`. The supported-platform upgrade phase additionally records a rolling restart and a `helm rollback` to the pre-upgrade revision of the same chart version (Kubernetes resources only; Elasticsearch migrations are not reversed).
* Disaster recovery is a bounded restore-to-clean-environment drill. There is no measured RPO or RTO and no RPO/RTO claim.
* `independently_verified: true` in `supported-platform.json` means a separate workflow job and script (`scripts/release/verify_supported_platform.py`, `verification_scope: separate-job`) re-verified the artifacts. It does not mean verification by a separate organization or person.
* Supported and signed images: `api`, `console`, `quality-worker`, `pathway-worker` and `kafka-observer`. `monitor-runtime` and `scanner-worker` are opt-in, disabled by default and outside the supported set (see below).
## Static evidence (`hosted_static`)
Some security controls rest on evidence of class `hosted_static` (contract tests, configuration review, secret scan, workflow security and dependency reports). Per `docs/security/evidence-classes.md` such evidence may support `hosted_tested` and never a higher state. It shows that the scanned configuration and code had no findings. It does not show runtime behavior, and an empty scan result is not proof of scanner coverage.
## Not covered
* Development, standard-ha and production-ha topologies remain unvalidated.
* Capacity profiles other than small lack retained exact-SHA measurements.
* Cloud, multi-zone, cross-cluster and cross-region topologies are unsupported.
* A supported predecessor exists only when `docs/release/upgrade-policy.yaml` records hosted upgrade evidence. v1.0.0 is that predecessor for v1.0.1 only after that record exists.
* DR procedures contain manual and operator boundaries.
* Functional simulation cannot satisfy hosted HA, recovery, isolation or DR evidence.
* The platform decision does not certify every Team 1 to Team 5 integration or capability. Capability states stay independently governed in `docs/product/capability-ledger.yaml`. Only the capabilities in `docs/release/beta-1-certification-manifest.yaml` were certified, and `team4.aws-collector` is optional and had no qualifying run.
* Provider-specific and cloud/database connector support is not claimed (see `scanner-worker` below).
## OpenLineage cross-tenant isolation (D1-D3 fixed in the next release; D4 open)
Affects v1.0.0 and v1.0.1 in deployments where more than one tenant ingests OpenLineage events into one API instance. Single-tenant installs (request tenant equal to the deployment tenant, `DATAOBS_TENANT_ID`) are not exposed.
* D1: the OpenLineage service used one store bound to the deployment tenant for every request. Assets, columns, job runs, lineage edges and column edges of all tenants shared the `*-v1-<deployment tenant>` indices and were read back without a request-tenant filter. Same-named datasets of two tenants overwrote each other.
* D2: some lineage lookups resolved to unsuffixed indices (`dataobs-lineage-edges-v1`, `dataobs-job-run-current-v1`) that nothing writes to, and id lookups did not check the tenant.
* D3: the OpenLineage event id and content fingerprint did not include tenant or environment, so tenant B's event could be deduplicated or rejected (409) against tenant A's event.
* Fixed in the next release (version not yet assigned): the store is resolved from the authenticated tenant, job-run and lineage-edge lookups use the tenant-suffixed indices the writers use, id lookups reject documents of another tenant, and the event id and fingerprint include tenant and environment.
* Upgrade impact, multi-tenant installs: documents already merged into `*-v1-<deployment tenant>` and the shared job-definition, column-lineage-edge and event indices cannot be safely re-attributed, because asset and column ids carry no tenant and `tenant_id` was overwritten at write time. After the fix a non-deployment tenant does not see its pre-fix lineage until its producers re-send events, and the deployment tenant still sees the merged set, which can include other tenants' data. Treat pre-fix OpenLineage data in such installs as untrusted and re-ingest. There is no automatic fallback read, because it would reopen the leak.
* Upgrade impact, single-tenant installs: existing data keeps reading from the same indices. A producer that replays a pre-fix event after the upgrade is projected once more (its event id changed), which increments the run `event_count` once.
* D4 (known limitation, not fixed): asset, column and column-lineage-edge ids do not include the environment, so two environments of one tenant that ingest the same dataset name merge into one asset. Fixing it needs a reindex or read-through plan and is deferred to a later release.
* Open follow-up, outside OpenLineage: the legacy graph routes `/lineage/nodes`, `/lineage/edges` and `/lineage/impact/{node_id}` read the deployment-tenant index `dataobs-lineage-<deployment tenant>` for every authenticated tenant. OpenLineage ingestion does not write to that index; only `scripts/migrate_to_es.py` does. In a multi-tenant install a non-deployment tenant can read the deployment tenant's legacy graph data through these routes until they are moved to the request-tenant store.

## Known vulnerabilities (HIGH, no CRITICAL at v1.0.0)
### v1.0.0 findings (fixed in v1.0.1)
The v1.0.0 image policy enforced CRITICAL findings only; HIGH findings were recorded in each image's `trivy-report.json`
and did not fail the gate. A Trivy 0.76.2 scan of the v1.0.0 images (vulnerability DB of 2026-12-16 13:30 UTC,
HIGH/CRITICAL, fixed only) found:
* `api`, `console`, `quality-worker`: no HIGH or CRITICAL findings.
* `kafka-observer`, `pathway-worker`: 11 HIGH findings each in Debian OpenSSL packages (`libssl3t64`, `openssl`,
  `openssl-provider-legacy`; CVE-2026-107494, CVE-2026-124709). Fixed package versions exist.
* `scanner-worker` (not released, see below): HIGH CVE-2026-150246 in `login.defs`/`passwd` (shadow-utils).
v1.0.1 rebuilds `kafka-observer` and `pathway-worker` with `apt-get upgrade` to pick up the fixed OpenSSL packages.
Operators who require zero HIGH findings should not deploy `kafka-observer` or `pathway-worker` from v1.0.0.
### v1.0.1 policy
* The release image gate now fails on CRITICAL findings and on HIGH findings that have a fix (`severity: HIGH,CRITICAL`,
  `ignore-unfixed: true`), in both `beta-1-release-candidate.yml` and `team-0-first-supported-platform-release-v1.yml`
  ("Enforce vulnerability policy (all CRITICAL)" and "Enforce vulnerability policy (fixable HIGH)").
* HIGH findings with no upstream fix are not blocked. They stay recorded in each image's `trivy-report.json`.
* `scanner-worker` CVE-2026-150246 still applies to that unreleased image; it is not addressed in v1.0.1.
* The v1.0.1 image scan results come from the hosted reports of the release commit, not from this file.
## v1.0.0 migration Job cannot pull from a private registry (fixed in v1.0.1)
The v1.0.0 chart's migration hook Job sets no `imagePullSecrets`. With a private registry the Job pulls without credentials and the install fails at the `pre-install` hook. Workaround for installing v1.0.0: before `helm install`, add the pull secret to the namespace's `default` ServiceAccount, which that Job uses:
```
kubectl -n <namespace> patch serviceaccount default --type merge -p '{"imagePullSecrets":[{"name":"<pull-secret>"}]}'
```
v1.0.1 sets `imagePullSecrets` on the migration Job and the OpenTelemetry collector. The hosted v1.0.0 to v1.0.1 upgrade certification applies this workaround when it installs v1.0.0.
## Released chart metadata carries the candidate version
The published chart is the staged, signed package promoted by digest, so its `Chart.yaml` keeps the metadata it was
packaged with during certification. The v1.0.0 chart (`ghcr.io/jagadeeshck/charts/dataobs:1.0.0`, digest
`sha256:9bccb103…`) reports `version: 1.0.0-rc.1-run49811688762` and `appVersion: 1.0.0-rc.1`, so `helm list` shows
those values. The images, digests and behavior are the released ones. v1.0.1 has the same property
(`1.0.1-rc.1-run<platform run>`). Release packaging with the final version in the chart metadata is planned for v1.0.2.
## OpenLineage data is not isolated between tenants in one deployment
OpenLineage data is not isolated between tenants hosted in one deployment (v1.0.0 and v1.0.1). The OpenLineage ingest service stores and reads every request under the deployment tenant (`settings.tenant_id`), not the tenant of the authenticated caller. In a deployment that serves more than one tenant, assets, columns, job runs and lineage edges from all tenants are written to the same indices and returned to any tenant, and the same dataset name from two tenants merges into one document. Event ids also omit the tenant, so one tenant's event can be deduplicated against another's. Single-tenant deployments (one tenant per installation) are not affected. Until a fixed release is available, run one tenant per deployment, or block the OpenLineage ingest endpoints `/api/v1/openlineage/events` and `/api/data-observability/lineage/events` at the ingress where several tenants are hosted. Assets and columns also merge across environments of one tenant; that is planned for a later release. The certified release evidence did not exercise OpenLineage ingest as one tenant and reads as another.
## Credential and recovery actions have no API surface
v1.0.0 exposes no API endpoint that performs credential or recovery actions, and the hosted audit-coverage evidence asserts their absence from the OpenAPI document. These actions are operator procedures (see `docs/operations/credential-rotation.md`, `docs/operations/backup-and-restore.md` and `docs/operations/disaster-recovery.md`). They are not claimed as API features and are not audited through API events.
## monitor-runtime is not part of the v1.0.0 supported platform
* `monitor-runtime` is opt-in (`monitorRuntime.enabled: false` in `values.yaml` and `values-production.yaml`) and is
  not built, staged, signed, verified or promoted in the v1.0.0 platform and release workflows. It is absent from
  `supply_chain.REQUIRED_COMPONENTS`, so `supported-platform.json` and its verifier neither list nor expect it.
* Reason: the runtime reports not ready ("no production observation provider is configured") until a production
  observation provider exists. The readiness rule is unchanged and must not be weakened to make it pass.
* The capability ledger keeps `monitoring.runtime` at `release_readiness: blocked`. Automated monitors are not a
  v1.0.0 platform claim.

## scanner-worker is not part of the v1.0.0 supported platform
* `scanner-worker` is opt-in (`scannerWorker.enabled: false` in `values.yaml` and `values-production.yaml`) and is not
  built, staged, signed, verified or promoted in the v1.0.0 platform and release workflows. It is absent from
  `supply_chain.REQUIRED_COMPONENTS`, so `supported-platform.json` and its verifier neither list nor expect it.
* Reason (defect 15): the worker runs `python -m services.scanner_worker.cli --config /etc/dataobs-scanner/config.yaml run`,
  and the chart mounts no scanner source configuration, so it exits with `FileNotFoundError` and crash-loops. Mounting
  a scanner config needs a Team 4 source/credential contract and is out of scope for v1.0.0.
* The packaged-provider and PostgreSQL scanner capabilities keep their existing ledger status. No scanner or
  database-connector support claim is made for v1.0.0.
## Identity provider must issue the `dataobs` scope and `dataobs_access` claim
* The API requires scope `dataobs` (`auth.oidc.required_scopes`) and reads tenant access from the `dataobs_access` claim.
  A deployment whose identity provider does not issue them gets HTTP 401 for every request, and the Console sign-in can fail
  with `invalid_scope`. Configure the provider as described in `docs/security/oidc-configuration.md`.
* The API also requires `sub`, `exp`, `iat`, `iss` and `aud` in the access token (a token without `sub` gets 401 `mandatory_claim_missing`;
  the denial log names the missing claim). The Keycloak test realm defines the `basic` scope for `sub`.
* Strong authentication for privileged actions needs the `acr` and `auth_time` claims, which the identity provider must issue.
* Only the Keycloak test realm used by platform certification is exercised. No identity-provider compatibility claim is made.

## Authorization uses IdP claims only; role bindings are inert (SEC-PRIV-001, SEC-PRIV-002)

Authorization uses IdP claims only and role bindings are inert; standing privileged roles are governed by the IdP; v1.0.0 adds just-in-time elevation on top.

* `require_auth` derives permissions from validated token claims only. `AuthorizationResolver` and the
  role-binding lookup are not called from the request path, so `/api/v1/iam/role-bindings` CRUD stores data that
  does not change effective authority. `DATAOBS_AUTHORIZATION_SOURCE` is validated at startup but not read at runtime.
* Standing privileged roles (`platform_admin`, `tenant_admin`, `privileged_access_approver`,
  `credential_approver`, `security_auditor`) are therefore governed by IdP group membership.
* v1.0.0 adds time-boxed, independently approved just-in-time elevation (`/api/v1/iam/privileged-access/requests`)
  and break-glass (`/api/v1/iam/break-glass/requests`) on top. Role-binding POST/PATCH reject the privileged role set
  with 403 `privileged_role_requires_grant` unless an active covering grant exists.
* Wiring `AuthorizationResolver` into the request path is a v1.1 item. `tests/security/test_privileged_access_controls.py`
  fails if it becomes reachable from `require_auth` without this section and the control text being updated.
* Hosted evidence for SEC-PRIV-001/002 is recorded in the security compliance evidence of the certification run on S4 (see `docs/security/security-evidence-sources.yaml`). The `dataobs_access`-claim model is what that evidence tests. Strong-authentication actions additionally need the `acr` and `auth_time` claims from the identity provider.
