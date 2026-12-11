# PR 4: platform install-and-certify basics (Kind 1.30 + Calico, external TLS+auth ES 9.5.5, Keycloak)

Team owner: Team 0. Branch `team-0/platform-kind-es-oidc`, stacked on `team-0/platform-stage-sign` (PR 3). Merge PR 3 first.

## What changes
- `scripts/platform_certification/`: `bootstrap_kind.sh` (kindest/node v1.30.13 pinned by digest, Calico v3.28.2 manifest checked against a pinned sha256), `start_elasticsearch.sh` (ES 9.5.5 pinned by digest, outside the cluster on the kind docker network, run-generated CA and passwords masked with `::add-mask::`, creates the secrets named in `values-production.yaml`), `start_keycloak.sh` (Keycloak 26.0.7 pinned by digest, TLS from the run CA), `install_phase.sh`, `upgrade_phase.sh`, `k8s_phase.sh`, `common.sh`, and Python helpers `phases.py`, `render.py`, `k8s_report.py`.
- `tests/platform/keycloak-realm.json.tmpl`: realm `dataobs`, tenants A/B/C, groups mapped to roles, `groups` and `dataobs_access` claim mappers matching `src/config/settings.py` defaults, `dataobs-api` audience, PKCE S256 public client, no literal credentials.
- `.github/workflows/team-0-first-supported-platform-release-v1.yml`: new `install-and-certify` job (needs `identity`, `build-stage-sign`), always-uploaded diagnostics, a final step that fails on any missing, failed or skipped phase. `cleanup` now also waits for it.
- Each phase writes `phase-<name>.json` with status, executed/passed/failed/skipped counts, run id and attempt, target SHA, timestamps and a self checksum. Any skip, failure or zero executed checks makes the phase `fail`. `k8s` also writes `kubernetes-report.json` (evidence type `kubernetes-report`).
- Defect fix in `helm/dataobs` (see below).

## Defect fix: chart never consumed the documented Elasticsearch trust values
`external.elasticsearch.caSecretName`, `caKey`, `fingerprintSecretName` and `fingerprintKey` were documented in `values.yaml` and `values-production.yaml` but no template used them. No pod received `ELASTICSEARCH_CA_CERTS` or `ELASTICSEARCH_SSL_ASSERT_FINGERPRINT`, so the chart could not reach a TLS Elasticsearch with a private CA while `verifyCertificates: true`. The migration job had no way to receive them at all.

Fix (additive, default off), approved by the parent session:
- New `external.trust.enabled` (default `false`, in `values.schema.json`).
- When true, the api, quality-worker, scanner-worker, monitor-runtime, pathway-worker, kafka-observer and migration job mount `caSecretName` read-only at `/etc/dataobs/tls`, set `ELASTICSEARCH_CA_CERTS` and `SSL_CERT_FILE` (the same CA also trusts the OIDC issuer in this topology), and set `ELASTICSEARCH_SSL_ASSERT_FINGERPRINT` from a `secretKeyRef` (`optional: false`) only when `fingerprintSecretName` is set.
- Deviation from the approval conditions, for review: the fingerprint gate is `trust.enabled` AND `fingerprintSecretName`, not `fingerprintSecretName` alone, because the shipped defaults already set `fingerprintSecretName`; gating on it alone would change every default render, which condition 1 forbids.
- **Defect 8 follow-up (trust mode).** The first version set both `ELASTICSEARCH_CA_CERTS` and `ELASTICSEARCH_SSL_ASSERT_FINGERPRINT`, which the Elasticsearch client rejects, so the api crash-looped. CA verification is now the default and the chart emits only `ELASTICSEARCH_CA_CERTS` and `SSL_CERT_FILE`. Fingerprint pinning is an explicit alternative (clear `caSecretName`, set `fingerprintSecretName`; no CA mount, no `SSL_CERT_FILE`). `dataobs.trustMode` fails the render when both are set (also when `trust.enabled=false`, via `templates/validate-trust.yaml`) and when `trust.enabled=true` has neither. Shipped defaults changed: `fingerprintSecretName` is `''` in `values.yaml` and `values-production.yaml` (schema no longer requires non-empty); trust-disabled renders are unchanged. The earlier deviation note (fingerprint gated on `trust.enabled`) no longer applies.
- **Defect 12 follow-up.** monitor-runtime is removed from `render.CHART_KEYS`, `install_phase.sh`, `upgrade_phase.sh` and the trust-workload test list (opt-in and disabled by default in #411).
- `verifyCertificates` is never set to false and no TLS verification is skipped anywhere (a test asserts the scripts contain no `-k`/`--insecure`).
- The otel-collector config checksum now hashes `external` without `trust`, so the default render is byte-identical.

Proof of unchanged defaults: `helm template` with structural digests, before vs after, for `values.yaml`, `values-production.yaml`, `values-development.yaml` and `values-minimal.yaml`: all four outputs are byte-identical (`diff` clean).

Shared-path impact: `helm/dataobs/` and `.github/workflows/` are Team 0 paths. **Flag for Team 0 helm review.** No `src/api`, `packages/domain_model`, ledger or migration changes.

## Second chart defect fix: OIDC values never reached the settings the API reads
The chart exported `OIDC_ISSUER` and `OIDC_AUDIENCE`, but `src/config/settings.py` reads `DATAOBS_OIDC_ISSUER`, `DATAOBS_OIDC_AUDIENCE` and `DATAOBS_OIDC_CLIENT_ID`, and the group mappings from `DATAOBS_OIDC_GROUP_ROLE_MAPPINGS` and `DATAOBS_OIDC_PLATFORM_ADMIN_GROUPS`. Production validation requires an HTTPS issuer, an audience and a group mapping, so a real install had no way to satisfy it through chart values. The platform overlay no longer sets these through `api.env`; the run exercises the chart path.

Fix (additive, default off, separate commit): new `api.oidc.exportSettings` (default `false`), `api.oidc.groupRoleMappings` (default `{}`) and `api.oidc.platformAdminGroups` (default `[]`). When `exportSettings` is true the api Deployment also gets `DATAOBS_OIDC_ISSUER`, `DATAOBS_OIDC_AUDIENCE` and `DATAOBS_OIDC_CLIENT_ID` from `external.oidc.*`, plus the two group variables only when non-empty. `OIDC_ISSUER` and `OIDC_AUDIENCE` stay for compatibility. Deviation to review: the gate is an explicit flag, not "issuer is set", because the shipped defaults already set `external.oidc.issuer`, so gating on it would change every default render. Default renders for `values.yaml`, `values-production.yaml`, `values-development.yaml` and `values-minimal.yaml` stay byte-identical (`diff` clean). Render tests cover OIDC unset, configured, and exported without group values. **Needs Team 0 helm review.** Shared-path impact: `helm/dataobs/` only.

Note: `values.yaml` already contains duplicate `api.security` and `api.oidc` blocks; the new keys were added to both so either wins. The duplicate was not cleaned up here.

## Pre-existing failures on main (unrelated)
These three fail on untouched main (git environment issue in the test setup) and are not caused by this PR:
- `tests/workflows/test_resolve_ci_base.py::test_dispatch_falls_back_to_verified_first_parent`
- `tests/workflows/test_resolve_ci_base.py::test_dispatch_with_null_inputs_falls_back_like_missing_inputs`
- `tests/workflows/test_resolve_ci_base.py::test_zero_push_falls_back_to_parent_but_bootstrap_is_explicit`

## Tests and results (local)
- After the second fix, `pytest tests/release tests/workflows`: 349 passed, 3 failed (the pre-existing ones listed above). Before it, `tests/release tests/workflows tests/security`: 421 passed, 3 failed, 2 skipped. The 2 skips are the existing real-Elasticsearch opt-in tests in `tests/security/data_products/`, not part of this change and not part of the platform gate.
- New `tests/release/test_platform_install_phases.py`: 30 tests (27 before the second fix), all passing. Covers phase writer (skip/fail/zero => fail, tamper detection, CLI exit code), overlay renderer (digest pinning, TLS kept, rejects missing component/unpinned image, renders through the chart guardrails), chart trust render with secrets set and unset for all seven workloads, default render without trust material, realm template, k8s report (digest drift, missing component), and workflow wiring.
- `ruff`, `black --check`, `mypy scripts/platform_certification`: clean. `helm lint --kube-version 1.30.0` and `chart_assertions.sh`: pass. `validate_workflow_security.py`: pass.
- Local Docker run (Docker Desktop, macOS): `bootstrap_kind.sh` created Kubernetes 1.30 with Calico (calico-node rolled out, node Ready). `start_elasticsearch.sh` started ES 9.5.5 with TLS and auth: reports version 9.5.5, anonymous request returns 401. This caught a real bug (certificates must sit under the ES config directory), fixed. `start_keycloak.sh` imported the realm; discovery issuer matches and S256 is advertised. Keycloak "generate example access token" for `tenant-a-admin` returned `aud: dataobs-api`, `groups: [dataobs-tenant-admins]` and `dataobs_access: [{tenant_id: tenant-a, environments: [production]}]` as objects. `helm upgrade --install --dry-run=server` of the rendered overlay was accepted by the 1.30 API server.
- **Not run locally:** the install, upgrade and k8s phases end to end. They need the staged, signed images from `build-stage-sign`, which exist only in a hosted run. An in-cluster TLS probe pod was started but not completed (image pull). No result here claims the platform is supported.

## Known limits and assumptions
- ES and Keycloak use static addresses on the kind docker network (offset 250 and 251) rather than the network gateway: the gateway is not reachable from Kind pods on Docker Desktop, and a static IP gives a stable certificate SAN. Behaviour is the same on the Linux runner.
- The OpenTelemetry collector is disabled in this profile (telemetry is off); its image block carries the upstream 0.139.0 digest only because the chart guardrails ask for real digests.
- Same-version upgrade only; `upgrade_source` is null. Single node, small profile, not HA.
- Hosted-only risks I could not verify: runner fit for ES (1 GB heap) + Keycloak + Kind + 7 services; production-mode API start validation (`authorizationSource: bindings`, trusted proxy settings). The hosted install phase (api `/readyz` via service proxy) shows whether the API starts through the chart OIDC path.

## Evidence and release impact
No `evidence/` edits, no migration changes, no waivers, no gate changes. No `supported-platform.json` is produced by this PR; `docs/release/supported-platform-matrix.yaml` stays `supported: []`. Skipped mandatory checks are failures. Hosted evidence for this PR does not exist yet.

## Dependencies and merge order
After PR 3 (`team-0/platform-stage-sign`). Before PR 5 (security/tenant/browser phases). Merge invalidates SHA-based evidence; re-run mandatory gates on the new SHA.

## Hosted verification (needs approval of `release-candidate`; not dispatched)
`gh workflow run team-0-first-supported-platform-release-v1.yml --ref team-0/platform-kind-es-oidc -f target_sha=<branch head sha> -f candidate_version=1.0.0-rc.1`
Expected: build-stage-sign and install-and-certify pass phases install, upgrade and k8s; artifact `team-0-first-supported-platform-install-evidence`.

## Security fix: secrets in captured output (defect 13; Team 0 review required)
- `start_elasticsearch.sh` built the `dataobs-api` secret from `$(api_secret "$(random_secret)")`, where `api_secret` printed `::add-mask::<value>` and then the value. The command substitution captured both lines, so the stored secret value began with the mask command and the runner never masked anything. Values are now generated and masked at top level.
- `phases.py` (defence in depth): `build_phase` drops GitHub workflow commands (`::add-mask::`, `::error::`), redacts values seen in `::add-mask::` lines, run secrets from `keycloak-users.env` and `es-restore-password`, `--from-literal=name=value`, `--docker-password=` and credential-like `key=value` pairs from check names, details and the details object. `validate_phase` fails any document that contains a workflow command.
- Tests: captured `::add-mask::X` and X are absent from the phase JSON, known secrets and credential pairs are redacted, `validate_phase` rejects `::add-mask::`, the CLI writer redacts, and a static test fails if any phase script calls `mask` inside a function or `$(...)`. The restore drill fix is in #413.

## Defect 14/15 merge follow-ups
- Defect 14 (`team-0/prod-auth-env-fix`, #421) makes the API always run provider `oidc` and always exports `DATAOBS_OIDC_ISSUER/AUDIENCE/CLIENT_ID`. The `api.oidc.exportSettings` block emitted the same three names again, so `exportSettings: true` (the certification overlay) rendered duplicate env names. The block now emits only the group variables, whenever non-empty; `exportSettings` is kept for compatibility. Tests: no duplicate API env names, group mappings exported with and without `exportSettings`, and the certification overlay renders production + oidc + group mappings.
- Defect 15: scanner-worker is opt-in; install/upgrade phases and `render.CHART_KEYS` no longer expect it.
