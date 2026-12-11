# Known limitations — first supported platform closure v1

The `0.2.0-rc.1` evaluation is **NO_GO** and there is currently no supported
platform profile.

* Development, standard-ha and production-ha topologies remain unvalidated.
* Small, medium and large capacity profiles lack retained exact-SHA measurements.
* Cloud, multi-zone, cross-cluster and cross-region topologies are unsupported.
* Secured Elasticsearch 9.5.5 and OIDC PKCE/JWKS behavior lack hosted evidence.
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
* Only the Keycloak test realm used by platform certification is exercised. No identity-provider compatibility claim is made.
