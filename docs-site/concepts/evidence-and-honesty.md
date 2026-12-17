---
claims_reviewed: moved
---

# Evidence and honesty

> Moved from the former `docs/wiki/README.md`. The page list and the "Platform at a glance" block now live in the site navigation and in [Overview](../getting-started/overview.md).


Operator- and reviewer-facing guides for running, certifying, and understanding
DataObs. For product capability status and positioning, start from the
[product status index](https://github.com/Jagadeeshck/DataObs/blob/main/docs/product/README.md); the guides in this site cover the *how* (run,
verify, certify, operate).

> **Authoritative sources (do not infer around them):** release readiness and the
> GO/NO_GO decision come from the machine-generated
> [`docs/release/current-production-readiness.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/current-production-readiness.md)
> and the gate ledger
> [`docs/release/team-0-release-gates-v1.yaml`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/team-0-release-gates-v1.yaml).
> Capability support is defined by
> [`docs/product/capability-ledger.yaml`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/product/capability-ledger.yaml). This
> site never restates those as fact — it links to them. "Implemented" or "locally
> tested" does not mean "certified", "supported", or "releasable". <!-- claim: negated -->

## Conventions

- **Honest states.** Missing / unknown / stale / partial are reported separately
  from a measured zero. A gate with no retained exact-SHA evidence is PENDING, not
  PASS.
- **Evidence over assertion.** A capability is "supported" only when its required
  runtime, security, and certification evidence passes on a frozen candidate SHA
  and the protected release authority returns GO.
