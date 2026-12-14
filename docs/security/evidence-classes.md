# Security evidence classes

Each evidence item carries an `environment_class`. The class is fixed per evidence type in
`security-evidence-sources.yaml`, and `scripts/security/evaluate_security_posture.py` turns it into a rank. A control's
effective state is the lower of its declared state and the rank its valid same-SHA evidence supports.

| Class | Meaning | Rank |
|---|---|---|
| `local` | Unit, render-only or static checks, local runs, or any run the builder cannot attest as hosted. | 2 (`local_tested`) |
| `hosted` | Behaviour of a running stack proved by a GitHub-hosted `workflow_dispatch` run on the exact SHA. | 3, or 4 when the verifier differs from the producer |
| `hosted_static` | Static verification of the exact release SHA by a GitHub-hosted `workflow_dispatch` run. | 3 (`hosted_tested`), never 4 |

## `hosted_static` policy

Approved by the security owner (@Jagadeeshck) on 2026-12-13. Required ranks and the production profile are unchanged.

Evidence ranks as `hosted_tested` only when all of the following hold:

1. The producer is a GitHub-hosted `workflow_dispatch` run whose head SHA is the exact release SHA. The inventory builder
   records `run_event` and `run_head_sha` on each item, and the verifier re-checks them against the run.
2. The evidence type is one of `route-security`, `secret-scan`, `workflow-security`, `dependency-report`,
   `configuration-review` or `contract-test`.
3. The control's `verification_method` is one of those static types and its category is not a behaviour category.
4. The item carries a verifier. The class never reaches `independently_verified`.

Behaviour controls can never use the class. The evaluator blocks the categories `authentication`, `authorization`,
`tenancy`, `privileged-access`, `audit`, `backup` and `disaster-recovery`. TLS, OIDC, tenant, backup and DR evidence
types are not static types, so `hosted-tls`, `oidc-hosted`, `tenant-hosted`, `backup-hosted` and `dr-hosted` keep
requiring live platform phases.

Outcomes the evaluator produces:

| Case | Result |
|---|---|
| Qualifying evidence | rank 3 |
| Local run, `pull_request` run, run on another SHA, or no verifier | counted as `local` (rank 2), remediation `HOSTED_STATIC_NOT_QUALIFIED:<reason>` |
| Item for a SHA other than the target | `failed`, `WRONG_SHA` |
| Non-static evidence type, non-static `verification_method`, or behaviour control | `failed`, `HOSTED_STATIC_REJECTED:<reason>` |

`route-security` is eligible for the class, but its only consumer was `SEC-AUTHZ-001`, an authorization control that
cannot use the class. That control is now evidenced by the hosted `route-authz-hosted` phase, so `route-security` has no
registry entry; the CI route-coverage gate still runs.

No independence is claimed. The producer and the verifier are both DataObs repository scripts operated by the same team.
This policy changes a CI gate and needs Team 0 and security-owner review for every edit.
