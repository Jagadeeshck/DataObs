# S5 fixture (test-only)

Read-only copies of hosted artifacts of the frozen S5 commit `0eb9a72744db43363db02e01e3878fd676cd326e`, used only to
exercise the publication-path scripts in `tests/release/test_platform_harness_evidence.py` and
`tests/release/test_publish_path_tag_authorization.py`.

| File | Source |
| --- | --- |
| `supported-platform.json`, `phase-*.json` | run 49529074923 (`team-0-first-supported-platform-release-v1`), artifact `team-0-first-supported-platform-release-v1-evidence` |
| `capability-evidence-report.json` | run 49541644599 (`beta-1-release-candidate`, dry run), artifact `team-0-beta-security-release-certification-v1-evidence` |
| `dataobs-release-authorization.dry-run.json` | run 49541644599, artifact `dataobs-release-authorization` (`dry_run: true`) |

These are NOT release evidence and authorize nothing. The tests derive a `dry_run: false` authorization and augmented
phase documents in memory; nothing here is ever uploaded, downloaded by a workflow, or consumed by a release script
outside the tests. The staged digests named here were deleted from GHCR by the (now removed) cleanup of run 49529074923.
