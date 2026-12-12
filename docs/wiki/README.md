# DataObs Wiki

Operator- and reviewer-facing guides for running, certifying, and understanding
DataObs. For product capability status and positioning, start from the
[product status index](../product/README.md); this wiki covers the *how* (run,
verify, certify, operate).

> **Authoritative sources (do not infer around them):** release readiness and the
> GO/NO_GO decision come from the machine-generated
> [`docs/release/current-production-readiness.md`](../release/current-production-readiness.md)
> and the gate ledger
> [`docs/release/team-0-release-gates-v1.yaml`](../release/team-0-release-gates-v1.yaml).
> Capability support is defined by
> [`docs/product/capability-ledger.yaml`](../product/capability-ledger.yaml). This
> wiki never restates those as fact — it links to them. "Implemented" or "locally
> tested" does not mean "certified", "supported", or "releasable".

## Pages

- **[Release candidate — DataObs v1.0.0-rc.1](release-candidate-v1.0.0.md)** —
  what the candidate is, the exact frozen SHA, the honest certification status,
  scope and explicit exclusions, and how to install and verify it locally.
- **[Certification and the local pipeline runner](certification-and-local-pipeline.md)**
  — how DataObs is certified (the 29 mandatory exact-SHA gates and why hosted
  evidence is required), and how to reproduce the certification pipeline locally
  against a real Elasticsearch 9.5.7 stack.
- **[Operations wiki](operations-wiki.md)** — daily operator tasks, standard
  runbooks, and the weekly governance review.

## Platform at a glance

DataObs is an Elasticsearch-native Data Observability and Data Streams Monitoring
platform. Target stack: **Elasticsearch / Kibana 9.5.7**, Python client
`elasticsearch[async]==9.5.0`, DataObs API and Console **1.0.0**. OpenTelemetry
and OpenLineage are the primary ingestion standards.

## Conventions

- **Honest states.** Missing / unknown / stale / partial are reported separately
  from a measured zero. A gate with no retained exact-SHA evidence is PENDING, not
  PASS.
- **Evidence over assertion.** A capability is "supported" only when its required
  runtime, security, and certification evidence passes on a frozen candidate SHA
  and the protected release authority returns GO.
