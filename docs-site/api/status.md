# API capability status
The capability ledger has an `api_paths` field per capability. In v1.0.0 every entry is empty, so the ledger does not link any capability to a specific API path. That is a documentation gap, not a statement that the endpoints are unsupported.

An endpoint's presence in the [API reference](reference.md) describes its shape. It is not evidence that the capability behind it is validated. The state of each capability, and the evidence behind it, is on [Capability status](../status/status-by-area.md). Meanings are in [Evidence states](../concepts/evidence-states.md). Check [known limitations](../operator/known-limitations.md) before relying on an area.
