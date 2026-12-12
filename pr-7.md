# PR 7: release.yml promotes staged signed digests instead of rebuilding

**Team:** 0. **Branch:** `team-0/release-promote-digests` (base origin/main 8b2fc49).

## Root cause
`release.yml` rebuilt all seven images at tag time, so the digests staged, tested and signed by the platform run were not the digests released.

## Changes
- `scripts/release/verify_release_authorization.py`: `staged_images_binding` validates `images[] {component,digest}` (all 7 components once, `sha256:<64 hex>`); `validate` requires `staged_images`.
- `.github/workflows/beta-1-release-candidate.yml` (assemble-candidate): authorization records `staged_images` from the selected `supported-platform.json`.
- `scripts/release/promote_images.py` (new): cosign verify (identity = platform workflow path, issuer GitHub OIDC) of every digest, signed digest must equal the authorized digest, all checks before any write, `cosign copy` + imagetools tags preserving the digest, post-copy digest and signature re-verification.
- `.github/workflows/release.yml`: `build-scan-push` replaced by `promote`; no image build step; manifest uses promoted digests (`image_provenance` field). Release-time SBOM files are no longer attached (SBOMs belong to the platform run evidence).
- Tests: `tests/release/test_promote_images.py` (unsigned, rebuilt, wrong signer, digest not in authorization, missing component, digest drift, workflow structure); `test_unified_release_authority.py` fixture/order assertions updated.
- `docs/release/team-0-release-process.md`: known-limitation paragraph updated.

## Tests
- `pytest tests/release -k 'authority or authorization or promote'`: 85 passed.
- `pytest tests/release tests/security`: 307 passed, 2 skipped (pre-existing opt-in real-Elasticsearch tests in `tests/security/data_products`, unrelated to this change).
- `validate_workflow_security.py`: pass. ruff, black (120), mypy on touched scripts: clean.
- `release.yml` is tag-triggered only and reads GitHub run artifacts, so `local_ci` of `certification-gate` cannot exercise it; no hosted run exists for this SHA. Nothing is marked PASS/supported.

## Shared-path impact / review
Touches `.github/workflows/` and `scripts/release/` (Team 0 owned). Depends on FEAT-006 emitting `images[]` in `supported-platform.json`; until then authorization creation fails closed. Merge after the platform PR (PR 3/6); mandatory gates re-run on the new SHA. No mandatory skips introduced.
## Signer pin and post-1.0 follow-up
- Promotion verifies the signer as exactly `<repo>/.github/workflows/team-0-first-supported-platform-release-v1.yml@refs/heads/main` (anchored, escaped) with issuer `https://token.actions.githubusercontent.com`. The platform workflow is workflow_dispatch-only and the final run is dispatched with `--ref main`. Feature-branch, tag, other-workflow, path-extended and wrong-issuer signers are rejected before any write (`tests/release/test_promote_images.py`).
- Post-1.0 hardening follow-up (not done here): carry the exact signing identity and platform run id from `supported-platform.json` through the authorization and verify with an exact `--certificate-identity` bound to that run (needs a FEAT-006 producer change plus an authorization field).
