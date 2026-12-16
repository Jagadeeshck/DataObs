---
ledger: [platform.iam]
---
# Credential rotation
Credential rotation is an operator procedure. v1.0.0 exposes no API endpoint that performs credential actions, and these actions are not audited through API events ([known limitations](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/known-limitations.md)).

## Evidence status
--8<-- "docs-site/generated/capability-platform.iam.md"

The repository records hosted rotation evidence as pending until the exact-commit workflow succeeds. Treat each runbook as written procedure, not as validated behavior.

## Common rules
Every rotation runbook uses the same frame (source: [`credential-rotation.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/credential-rotation.md)):

- **Before:** valid OIDC authentication, healthy append-only audit persistence, a change reference, and confirmed tenant and environment. Stop when evidence is missing.
- **Approval:** a distinct authorized approver (two for policy-classified critical operations). The requester never self-approves.
- **Order:** stage the new reference, verify, promote, then retire the old one only after an overlap and verification.
- **Evidence:** metadata only. Never capture secret values or raw claims.
- **Audit failure is a stop condition.**
- **Never:** a password backdoor, local superuser, OIDC/JWT/tenant/route-policy bypass, wildcard scope, self-approval, or secret logging.

## By credential type
| Credential | Method | Rollback | Runbook |
|---|---|---|---|
| Elasticsearch | Stage externally, test least privileges, roll workloads, retire old | Restore old reference before retirement | [elasticsearch-credential-rotation](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/elasticsearch-credential-rotation.md) |
| OIDC client secret | Stage the provider-managed client secret reference and roll | Restore the previous accepted client reference | [oidc-client-secret-rotation](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/oidc-client-secret-rotation.md) |
| JWKS | Refresh provider JWKS and test new and retired keys | Restore provider trust under the identity runbook | [jwks-rotation](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/jwks-rotation.md) |
| TLS certificate | Verify chain, hostname, expiry and usage; roll if no hot reload | Restore the prior certificate reference | [tls-certificate-rotation](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/tls-certificate-rotation.md) |
| Application key | Decrypt-only overlap and bounded re-encryption | Keep the old decrypt key until usage is zero | [application-key-rotation](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/application-key-rotation.md) |
| Service principal expiry | Notify owner, suspend or renew metadata with approval | Reactivate only through approval | [service-principal-expiry](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/service-principal-expiry.md) |
| Rollback of a rotation | Promote the retained prior reference and verify | Escalate if prior material is unavailable | [credential-rotation-rollback](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/credential-rotation-rollback.md) |

## Evidence gaps
- Hosted exact-commit rotation evidence is described as pending in each runbook.
- Only the Keycloak test realm was exercised for OIDC. No identity-provider compatibility claim is made.
