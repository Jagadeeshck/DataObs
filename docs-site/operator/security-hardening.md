# Security hardening

Status: the security controls below are described by repository documents. Their evidence class matters. Static evidence (`hosted_static`) shows a scanned configuration had no findings. It does not show runtime behavior (`docs/security/evidence-classes.md`).

## Authentication and authorization

- OIDC only in production. Explicit audience, asymmetric algorithms, bounded token size, skew and lifetime, and token-type checks are required. JWKS discovery is same-origin and bounded.
- Authorization uses identity provider claims only. Role-binding records do not change effective authority in v1.0.0. Standing privileged roles are governed by identity provider groups. Just-in-time elevation and break-glass add time-boxed, independently approved access. See [known limitations](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/known-limitations.md) (SEC-PRIV-001, SEC-PRIV-002).
- Service principals are allowlisted `client_id`/`azp` identities. They receive only tenant- and environment-scoped permissions. User groups never elevate them.
- Bootstrap trusts only configured OIDC groups. Disable bootstrap after creating durable administrators.

## Transport and browser

- Elasticsearch TLS verification stays on.
- Exact CORS origins, trusted proxies and HTTPS-authoritative HSTS are required in production. Wildcard credentialed CORS, insecure issuers, symmetric or unsigned algorithms and unauthenticated mode are forbidden.

## Kubernetes

From [`docs/production/kubernetes-security.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/production/kubernetes-security.md): install only through `helm/dataobs`, in a dedicated namespace, with real release digests and allowed registry patterns, external HTTPS Elasticsearch and OIDC, referenced Secrets and an enforcing NetworkPolicy CNI. Production Helm guardrails fail closed. A policy exception needs ownership, approval, expiry, scope and a compensating control, and does not make Restricted compatibility true. Revalidate after Kubernetes, chart, CNI or ingress upgrades.

## Secrets and logging

No secret values in Helm values, repositories, logs or artifacts. Security events go to `logs-dataobs.security-event-*`. Tokens, headers, claims, credentials, secret references and raw IPs are prohibited in them. Retention is an Elasticsearch lifecycle responsibility.

## Credential and recovery actions

v1.0.0 has no API endpoint for credential or recovery actions. They are operator procedures (`docs/operations/credential-rotation.md`, `docs/operations/backup-and-restore.md`, `docs/operations/disaster-recovery.md`) and are not audited as API events.

## Known vulnerabilities

HIGH findings in `kafka-observer` and `pathway-worker` v1.0.0 images are listed in the [known limitations](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/known-limitations.md). The release gate enforces CRITICAL findings only.

## Lockout recovery

For IAM lockout: use reviewed bootstrap configuration, restore an administrator binding, verify audit evidence, then disable bootstrap again (from `docs/production/security-configuration.md`).
