# Supported platform profile and prerequisites

## What the release evidence covers

DataObs v1.0.0 has hosted release evidence for one profile, `ephemeral-ci`, and nothing larger. The GitHub release `v1.0.0` recorded decision `GO` for commit `d3e7ed4935b549e91957e793ca776e059bbc1f60`. The evidence certifies that commit only.

--8<-- "docs-site/includes/versions.md"

--8<-- "docs-site/generated/platform-profile.md"

## What this means for your deployment

The profile is an ephemeral CI environment: a single-node Kind cluster on a hosted runner with an external Elasticsearch and Keycloak. It is not a production or customer environment.

- Not covered: development, `standard-ha` and `production-ha` topologies. They remain unvalidated.
- Not covered: capacity profiles other than small.
- Not covered: cloud, multi-zone, cross-cluster and cross-region topologies.
- The supported upgrade paths are v1.0.0 -> v1.0.1 (hosted upgrade certification run 50140607914), v1.0.1 -> v1.0.2 (run 50743680735) and v1.0.2 -> v1.0.3 (run 53200439741). v1.0.2 -> v1.0.3 is forward-only: rollback to v1.0.2 is blocked by migrations 0042 and 0043. There is no other N-1 guarantee.
- Disaster recovery is a bounded restore-to-clean-environment drill. There is no measured RPO or RTO, and no RPO/RTO claim.
- Only Keycloak 26.0.7 as a test realm was exercised. No identity-provider compatibility claim is made.
- Provider-specific and cloud or database connector support is not claimed.

The values files such as `helm/dataobs/values-production.yaml` are configurations. They are not a validated production profile.

Full list: [known limitations](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/known-limitations.md) and [`docs/release/compatibility-matrix.yaml`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/compatibility-matrix.yaml).

## Prerequisites

From [`docs/production/kubernetes-installation.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/production/kubernetes-installation.md) and the chart README:

- Kubernetes 1.30 (the version exercised in the profile).
- Helm. The profile used Helm 4.3.x; the older installation guide says Helm 3. Which Helm majors work is not settled by the sources: unverified outside the profile.
- A CNI that enforces NetworkPolicy.
- An externally managed Elasticsearch with TLS and authentication. See [External Elasticsearch](external-elasticsearch.md).
- An OIDC provider. See [OIDC and Keycloak](oidc-keycloak.md).
- Signed, digest-pinned images and pre-created Kubernetes Secrets.

The chart does not install Elasticsearch, Kibana, identity, certificates or an ingress controller.

## Known HIGH vulnerabilities in v1.0.0 images

Per the known limitations, a scan of the v1.0.0 images found no HIGH or CRITICAL findings in `api`, `console` and `quality-worker`. `kafka-observer` and `pathway-worker` each had 11 HIGH findings in Debian OpenSSL packages. Read the [known limitations](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/known-limitations.md) before deploying those two images.
