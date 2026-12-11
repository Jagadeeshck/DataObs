# PR 6: platform verifier and producer (Team 0)

**Team:** 0. **Branch:** `team-0/platform-producer`, stacked on `team-0/platform-security-tenant-browser` (PR 5), which is stacked on PR 4 and PR 3.

## Files
- `scripts/release/verify_supported_platform.py` (new): separate-job verifier.
- `scripts/release/build_supported_platform.py` (new): emits `supported-platform.json`.
- `.github/workflows/team-0-first-supported-platform-release-v1.yml`: adds `verify` and `emit` jobs; `cleanup` now also waits for them. No `decide` job exists in this workflow.
- `tests/release/test_first_supported_platform.py`: producer/consumer contract and negative tests.
- `docs/release/known-limitations.md`: ephemeral-ci scope section.

## Behavior
- `verify` re-downloads the supply-chain, identity and install-evidence artifacts, recomputes phase checksums, checks all 11 mandatory phases (executed, none skipped, pass, same SHA and run), re-runs `cosign verify` and `verify-attestation` against the registry, compares running pod digests with staged digests, and checks SHA and terminal migration. It writes `verification.json`.
- `emit` runs only after `verify` succeeds. It re-checks that verification is bound to the same SHA and run, that input checksums are unchanged, and that every phase passed. Otherwise it writes `status: fail` with reasons and exits non-zero. It never writes `pass` otherwise.
- Artifact name `team-0-first-supported-platform-release-v1-evidence` and file `supported-platform.json` are unchanged. Extra fields: `infrastructure_class: ephemeral-ci`, image and chart digests, versions, phase summary, `known_limits`.
- `independently_verified` means a separate job and script verified the artifacts. It is not a separate organization.
- `docs/release/supported-platform-matrix.yaml` is untouched (`supported: []`). A post-evidence docs PR updates it.

## Tests
- `pytest tests/release/test_first_supported_platform.py tests/release/test_select_producer_evidence.py tests/release/test_platform_supply_chain.py tests/release/test_platform_install_phases.py`: 135 passed.
- `pytest tests/release tests/workflows`: 390 passed, 3 failed (pre-existing `test_resolve_ci_base`, unrelated).
- ruff, black (120), mypy on the new scripts: clean. `scripts/security/validate_workflow_security.py`: pass.
- No mandatory test skipped. Not run locally: the hosted workflow (needs `release-candidate` approval).

## Evidence required before merge claims anything
A hosted dispatch on this branch, then `select_producer_evidence.py --only platform` against that run. No status is asserted from local tests.

## Shared-path impact
`.github/workflows/` and `docs/release/` (Team 0 owned). No changes to `src/api`, migrations or the capability ledger.

## Merge order
After PR 3, PR 4 and PR 5. Dispatching PR 5's open finding SEC-AUDIT-001 (audit-redaction durable-event check) may still make the audit-redaction phase fail until API audit persistence lands; the producer will then correctly emit no pass.

## monitor-runtime removed from the supported set (defect 12)
`REQUIRED_COMPONENTS` (used by `verify_supported_platform.py` and the emitted `images[]`) no longer contains monitor-runtime, so the producer and verifier expect 6 staged images and 6 running component digests. Recorded in `docs/release/known-limitations.md`. The capability ledger is unchanged (`monitoring.runtime` stays `release_readiness: blocked`). Also merged here: defect 8 (single Elasticsearch trust mode) and defect 13 (secrets in captured output, Team 0 review) fixes from #411-#413.

## scanner-worker removed from the supported set (defect 15)
`REQUIRED_COMPONENTS` no longer contains scanner-worker (changed in the stage-sign branch; the chart mounts no scanner config, so the pod crash-looped), so the producer and verifier expect 5 staged images and 5 running component digests. Recorded in `docs/release/known-limitations.md`. Also merged here: defect 14 (`team-0/prod-auth-env-fix`, #421, including the fail-closed `DATAOBS_ENVIRONMENT` alias), the anonymous `/api/v1/auth/me` 401 live check, the API OIDC env de-duplication and the defect 16 `--kube-version 1.30.0` fix from #411-#413.
