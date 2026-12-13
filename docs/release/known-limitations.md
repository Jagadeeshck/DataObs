# Known limitations — first supported platform closure v1

The `0.2.0-rc.1` evaluation is **NO_GO** and there is currently no supported
platform profile.

* Development, standard-ha and production-ha topologies remain unvalidated.
* Small, medium and large capacity profiles lack retained exact-SHA measurements.
* Cloud, multi-zone, cross-cluster and cross-region topologies are unsupported.
* Secured Elasticsearch 9.5.7 and OIDC PKCE/JWKS behavior lack hosted evidence.
* Backup/restore and dependency recovery require protected disposable execution;
  DR procedures contain manual/operator boundaries and have no measured RPO/RTO.
* There is no supported predecessor. N-1 guarantees can begin only after a first
  supported release; rollback is classified `rollback_not_applicable_first_release`.
* Browser/accessibility and provider-specific capability certification have gaps.
* Functional simulation cannot satisfy hosted HA, recovery, isolation, or DR.
* Candidate images/chart, SBOM, scan/license reports, provenance, signatures and
  install-from-artifact evidence do not exist because eligibility failed before
  the protected build/publication boundary.
* A platform support decision, when one exists, will not certify every Team 1–5
  integration or capability. Capability states remain independently governed.

## Scope of the first supported-platform evidence (ephemeral-ci)

If the first supported-platform workflow passes, the evidence describes only this
scope. `docs/release/supported-platform-matrix.yaml` stays `supported: []` until a
hosted passing run exists and a separate docs change cites its run ID.

* Infrastructure class is `ephemeral-ci`: a single-node Kind cluster on a GitHub-hosted
  runner with a disposable external Elasticsearch 9.5.7 and a disposable Keycloak.
  It is not a production or customer environment.
* Single node, small capacity, non-HA. No multi-node, multi-zone or HA behavior is claimed.
* Upgrade evidence is same-version only (`upgrade_source: null`); no N-1 upgrade or rollback.
* Disaster recovery is bounded to a restore-to-clean-environment drill. No measured RPO/RTO.
* `independently_verified` means a separate workflow job and script re-verified the
  artifacts. It does not mean verification by a separate organization.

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
* A principal that holds only `privileged_access_approver` and not `break_glass:request` cannot list or read requests
  (the GET route policy permission); it can still approve, reject, revoke, review and close by request id.
* Hosted evidence for SEC-PRIV-001/002 is pending; these controls are not marked PASS by source changes or local tests.
