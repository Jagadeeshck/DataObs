# team-0: per-control security evidence inventory for an exact SHA (PR 2 of 8)

**Team owner:** Team 0 (security/release). **Stacked on** `team-0/security-evidence-binding` (PR 1, not yet merged). Merge PR 1 first, then retarget this PR to `main`.

## Root cause
The compliance workflow wrote `{"evidence": []}`, so posture could never reflect real producer runs. This PR builds the inventory from genuine exact-SHA producer runs and re-verifies it in a separate job. It does not mark any control passing.

## Files
- `docs/security/security-evidence-sources.yaml` (new): all 24 evidence types mapped to real workflow, artifact, member, validator and environment class. Platform-produced types are marked `not_yet_produced`.
- `scripts/security/build_evidence_inventory.py` (new): selects by `workflow_dispatch` + `head_sha` + exactly one successful latest attempt (`job_result` kind uses the `certify` job for `release-gate`), safe zip members, member sha256, validator, full PROVENANCE + self checksum. Status is `valid` only if the validator passes; unproduced/ambiguous/expired/pending producers are listed under `missing` with per-control IDs.
- `scripts/security/verify_evidence_inventory.py` (new, separate job): re-fetches run/artifact by recorded id, re-checks sha/event/attempt/conclusion, member digest and validator result; sets `verifier`; emits `evidence-verification` (valid only if every item reproduced).
- `scripts/security/build_dependency_report.py` (new): pip-audit + pnpm audit report (`dependency-report`).
- `.github/workflows/team-0-security-compliance-evidence-v1.yml`: `actions: read`; jobs `validation` -> `inventory` -> `verify-inventory` -> `posture` -> `evidence` -> `verify`; empty inventory literal removed.
- `.github/CODEOWNERS`: `/docs/security/`, `/scripts/security/`, `/scripts/platform_certification/`.
- Tests: `tests/security/test_evidence_inventory.py`, `tests/security/test_dependency_report.py` (mocked client, no network).

## Findings from reading the producers
- `team-0-privileged-access-credential-lifecycle-v1` writes `status: pending` for all hosted reports: `privileged-test` stays missing.
- No existing CI test case name contains "audit": `audit-test` will fail with `NO_MATCHING_TESTCASE` until such a test exists.
- Kubernetes runtime workflow hard-codes Kind as PENDING: `kubernetes-report` is sourced from the future platform run, not the static report.
- `supportability-contracts.json` is used for `support-bundle`; `operational-readiness.json` says `blocked` and is not used.
- Environment class `local` is used for static/unit/render evidence, so a ceiling of `hosted_tested` still blocks on those types (PR 1 binding). Security owner must decide per type in PR 7.

## Tests
`pytest tests/security tests/release`: 342 passed, 2 skipped (pre-existing opt-in real-Elasticsearch tests in `tests/security/data_products`, unrelated and not mandatory for this change). Targeted `-k 'inventory or posture or select'`: 128 passed, 0 skipped. ruff, black -l 120 and mypy clean. No mandatory skips.

## Evidence / hosted
No hosted run yet. After push, with approval: `gh workflow run team-0-security-compliance-evidence-v1.yml --ref team-0/security-evidence-inventory`. Expected: overall INCOMPLETE, each missing type listed with controls; run must be `workflow_dispatch` (pull_request runs correctly find no qualifying self run).

## Shared-path impact / review
`.github/workflows`, `scripts/security`, `docs/security`, CODEOWNERS: Team 0 + security owner. No migration, API or contract change; no gate weakened.

## Merge order
PR 1 (`team-0/security-evidence-binding`) first, then this PR.
