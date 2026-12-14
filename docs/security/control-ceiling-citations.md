# Control ceiling citations

`implementation_state` in `security-controls.yaml` is a declared ceiling. `scripts/security/evaluate_security_posture.py`
caps every control at the rank of valid evidence for the release SHA. The citations below explain why a ceiling was set.
They are not evidence and do not satisfy any control for a release.

Owner decision: security owner @Jagadeeshck, workflow wf_9ea7a5891558d076. No control is `independently_verified`.

## Controls covered by the new platform phases

The local platform trial ran `team-0-first-supported-platform-release-v1.yml` with `scripts/ci/local_ci.py
--local-platform` on commit `5fcfa7e2aacf982f3a279b4979182993c0e240c2`.

- Run ID: `local-20261214-115549`.
- Class: **local Docker, non-evidence.** It used a local registry and a throwaway signing key, with no GitHub OIDC and
  no transparency log.
- Phases: 16 of 16 passed with 0 skipped.
- The `verify` job refused the local artifacts (`LOCAL-NON-EVIDENCE.json`, `LOCAL_EVIDENCE:LOCAL_REGISTRY_REFERENCE`)
  as designed, and `emit` did not run.

The trial shows that the checks run and can fail. A hosted run on the final release commit must still produce valid
evidence for each source listed below.

| Control | Ceiling | Evidence source (class) | Local trial phase (run `local-20261214-115549`, non-evidence) |
|---|---|---|---|
| SEC-AUTHN-001 | hosted_tested | token-claims-hosted (hosted) | token-claims: pass, 10 executed, 0 skipped |
| SEC-AUTHZ-001 | hosted_tested (raised by #436) | route-authz-hosted (hosted) | route-authz sweep phase over every route policy (#436); needs hosted evidence on the release SHA |
| SEC-AUTHZ-002 | hosted_tested | iam-governance-hosted, tenant-hosted, privileged-test (hosted) | iam-governance 10/0, tenant 36/0, privileged-access 35/0 |
| SEC-AUDIT-001 | hosted_tested (raised by #436) | audit-coverage-hosted (hosted) | audit-coverage phase, now including the approval-bound remediation flow (#436) |
| SEC-AUDIT-002 | hosted_tested | audit-redaction-hosted (hosted) | audit-redaction: pass, 8 executed, 0 skipped |
| SEC-SECRETS-002 | hosted_tested (raised by #436) | audit-redaction-hosted, support-bundle-hosted, telemetry-leak-hosted (hosted) | support-bundle and audit-redaction scans pass; OTLP telemetry-leak phase added (#436) |
| SEC-OPERATIONS-001 | hosted_tested | support-bundle-hosted (hosted) | support-bundle: pass, 7 executed, 0 skipped |

## Controls cited from S2 hosted runs

S2 ran on `dc86df78775179e0f6a29f7878526e495217e626`, attempt 1. The S2 inventory (security compliance run
`49244576668`, artifact `team-0-security-inventory-verified`) recorded each row below as valid. Run `49244576668`
concluded failure as a whole, so only its valid items are cited.

| Control | Evidence source (class) | Run : member |
|---|---|---|
| SEC-AUTHN-002 | oidc-hosted (hosted) | 49174307435 : phase-oidc.json |
| SEC-AUTHN-003 | security-test (hosted) | 49174314081 : evidence.json |
| SEC-TENANCY-001, SEC-TENANCY-002 | tenant-hosted (hosted) | 49174307435 : phase-tenant.json |
| SEC-PRIV-001, SEC-PRIV-002 | privileged-test (hosted) | 49174307435 : phase-privileged-access.json |
| SEC-SECRETS-001 | secret-scan (hosted_static) | 49244576668 : secret-handling-report.json |
| SEC-CRYPTO-001 | hosted-tls (hosted) | 49174307435 : phase-hosted-tls.json |
| SEC-CRYPTO-002 | configuration-review (hosted_static) | 49174320897 : contract-report.json |
| SEC-K8S-001, SEC-K8S-002 | kubernetes-report (hosted) | 49174307435 : phase-k8s.json |
| SEC-SUPPLY-001/002/003, SEC-VULN-001 | sbom, provenance, signature-verification, vulnerability-scan (hosted) | 49174307435 : supply-chain.json |
| SEC-VULN-002 | dependency-report (hosted_static) | 49244576668 : dependency-report.json |
| SEC-DR-001 | dr-hosted (hosted) | 49174307435 : phase-backup-restore.json |
| SEC-DATA-001 | contract-test (hosted_static) | 49174310410 : artifacts-contracts.xml |
| SEC-OPERATIONS-003 | evidence-verification (hosted) | 49244576668 : evidence-inventory.json |

SEC-RELEASE-001 has a design citation only. Its evidence is `release-gate` from the `certify` job of
`.github/workflows/beta-1-release-candidate.yml`, and it is proven only by that gate on the final release commit.
