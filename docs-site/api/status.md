# API capability status
The capability ledger links some capabilities to API paths through `implementation.api_paths`. The table below is generated from the ledger. Capabilities with no entry are not listed, so a missing row means the ledger records no API path for it. It does not mean the endpoints are unsupported. Entries marked planned are not implemented endpoints.

--8<-- "docs-site/generated/api-capabilities.md"

An endpoint's presence in the [API reference](reference.md) describes its shape. It is not evidence that the capability behind it is validated. The state of each capability, and the evidence behind it, is on [Capability status](../status/status-by-area.md). Meanings are in [Evidence states](../concepts/evidence-states.md). Check [known limitations](../operator/known-limitations.md) before relying on an area.
