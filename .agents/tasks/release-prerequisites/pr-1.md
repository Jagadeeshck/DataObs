# fix(security): bind declared control state to evidence class and retain the evidence inventory

**Team owner:** Team 0 (scripts/security, scripts/release, .github/workflows). Merge order: first; independent of other FEATs.

## Root cause
A control declared `hosted_tested` or `independently_verified` blocked only when evidence was not `valid`. Valid *local* evidence, or self-verified evidence, satisfied the declared state. The retained bundle also did not carry the inventory, so the posture could not be re-derived by the selector.

## Changes
- `scripts/security/evaluate_security_posture.py`: `effective_rank = min(declared rank, evidence rank)`. Evidence rank is 3 only if every required item has `environment_class: hosted`, 2 if local, 4 only if verifier != producer, 0 if missing/invalid. Blocker uses the effective rank. Rows report `state` (declared) and `effective_state`. No waiver path; `not_applicable` unchanged.
- `build_security_evidence.py`, `verify_security_evidence.py`: `evidence-inventory.json` is the 7th required member.
- `scripts/release/select_producer_evidence.py`: `load_security` re-runs the evaluator on the retained inventory and requires equal `overall_state` and per-control `state`, `effective_state`, `evidence_state`, `blocker`. 6-member legacy bundles are rejected.
- `.github/workflows/team-0-security-compliance-evidence-v1.yml`: inventory file is SHA-bound; an empty inventory still yields INCOMPLETE.

## Files
scripts/security/{evaluate_security_posture,build_security_evidence,verify_security_evidence}.py, scripts/release/select_producer_evidence.py, the compliance workflow, tests/security/test_security_posture_v1.py, tests/security/test_security_evidence_orchestration.py, tests/release/test_select_producer_evidence.py.

## Tests
- `pytest` of the three target files: 93 passed, 0 skipped, 0 deselected (needs `python` on PATH because the builder shells out to `python`).
- `ruff check` and `black --check -l 120` on scripts/security, scripts/release: clean.
- Local emulation of the workflow steps (inventory, evaluate, gate, build, verify): posture INCOMPLETE, bundle verified with 7 members.
- `scripts/ci/local_ci.py` could not run: runner image lacks Python 3.13 (setup-python UNSUPPORTED) and it checks out the committed SHA, not the working tree.

## Evidence / release impact
No mandatory skips. No hosted evidence yet; no PASS/supported claim is made. Merging invalidates SHA-bound evidence for earlier SHAs; re-run the compliance workflow on the final SHA.

## Shared-path impact
Workflow file (Team 0 owned). Selector consumers (release authorization) now require 7-member bundles, so older producer runs are not selectable.

## Hosted verification (user to dispatch after push)
`gh workflow run team-0-security-compliance-evidence-v1.yml --ref team-0/security-evidence-binding` (expected: INCOMPLETE, bundle valid).
