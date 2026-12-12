"""Single source of truth for how a DataObs Elasticsearch client establishes TLS trust.

Exactly one trust mode may be configured: a CA bundle (the default and the mode the Helm chart emits) or a pinned
certificate fingerprint. elasticsearch-py raises ``ValueError`` when both are passed, which crashed pods at start-up.
Combining them is rejected here with an explicit configuration error. Verification is never disabled by this module.
"""

from __future__ import annotations

import os
from typing import Any


class ElasticsearchTrustConfigurationError(ValueError):
    """Raised when the Elasticsearch TLS trust configuration is ambiguous."""


def elasticsearch_trust_kwargs(ca_certs: str | None, ssl_assert_fingerprint: str | None) -> dict[str, Any]:
    """Return client kwargs for exactly one trust mode, or none when neither is configured (system trust)."""
    ca = (ca_certs or "").strip()
    fingerprint = (ssl_assert_fingerprint or "").strip()
    if ca and fingerprint:
        raise ElasticsearchTrustConfigurationError(
            "Elasticsearch TLS trust is ambiguous: ELASTICSEARCH_CA_CERTS and ELASTICSEARCH_SSL_ASSERT_FINGERPRINT "
            "are both set. Configure exactly one: a CA bundle (default) or a pinned fingerprint."
        )
    if ca:
        return {"ca_certs": ca}
    if fingerprint:
        return {"ssl_assert_fingerprint": fingerprint}
    return {}


def elasticsearch_trust_kwargs_from_env() -> dict[str, Any]:
    """Resolve the trust mode from ELASTICSEARCH_CA_CERTS / ELASTICSEARCH_SSL_ASSERT_FINGERPRINT."""
    return elasticsearch_trust_kwargs(
        os.environ.get("ELASTICSEARCH_CA_CERTS"), os.environ.get("ELASTICSEARCH_SSL_ASSERT_FINGERPRINT")
    )
