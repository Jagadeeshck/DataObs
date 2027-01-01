"""Live proof that apply() recreates cluster-state resources a global-state-free restore does not carry.

CI's Elasticsearch service has no snapshot repository (path.repo), so the restore is simulated: after a full
install the registry's data streams, index templates, component templates and ILM policies are deleted, which is
the cluster state that ``include_global_state=False`` snapshots omit. The ledger and the dataobs-* indices stay,
as they do after a restore. A real snapshot/restore is exercised by the hosted restore drill.

    DATAOBS_OL_ES_URL=http://localhost:9200 pytest tests/integration/test_restore_reconcile_live.py -m integration
"""

from __future__ import annotations

import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.getenv("DATAOBS_OL_ES_URL"), reason="requires a live Elasticsearch (DATAOBS_OL_ES_URL)"),
]

TERMINAL_TEMPLATE = "dataobs-logs-dataobs-lineage-impact-evaluation-template"


def _client():
    from elasticsearch import Elasticsearch

    user, password = os.getenv("DATAOBS_OL_ES_USER"), os.getenv("DATAOBS_OL_ES_PASSWORD")
    kwargs = {"basic_auth": (user, password)} if user and password else {}
    return Elasticsearch(os.environ["DATAOBS_OL_ES_URL"], **kwargs)


def _registry_cluster_state():
    """Names of the cluster-state resources the migration registry puts (what a global-state-free restore loses)."""
    from packages.elastic_store.manifest import migrations

    templates, components, policies, streams = set(), set(), set(), set()
    for migration in migrations():
        for pattern in migration.operations.get("data_streams", []):
            templates.add(f"dataobs-{pattern.replace('*', 'template').replace('.', '-')}")
            streams.add(pattern)
        for pattern, contract in migration.operations.get("data_stream_contracts", {}).items():
            stem = pattern.replace("-*", "").replace(".", "-")
            templates.add(f"dataobs-{stem}-template")
            components.add(f"dataobs-{stem}-mappings")
            policies.add(f"dataobs-{stem}-{contract['retention']}")
            streams.add(pattern)
    return templates, components, policies, streams


def _drop_cluster_state(es) -> None:
    templates, components, policies, streams = _registry_cluster_state()
    # ES refuses to delete an index template that backs a live data stream, so the streams go first.
    for pattern in sorted(streams):
        es.options(ignore_status=404).indices.delete_data_stream(name=pattern, expand_wildcards="all")
    for name in sorted(templates):
        es.indices.delete_index_template(name=name)
    for name in sorted(components):
        es.cluster.delete_component_template(name=name)
    for name in sorted(policies):
        es.ilm.delete_lifecycle(name=name)


def test_apply_after_restore_shaped_loss_recreates_templates_and_is_ready():
    from packages.elastic_store.manifest import migrations
    from packages.elastic_store.registry import apply, status

    es = _client()
    apply(es)
    assert status(es)["ready"] is True
    assert es.indices.exists_index_template(name=TERMINAL_TEMPLATE)

    templates, components, policies, _ = _registry_cluster_state()
    assert TERMINAL_TEMPLATE in templates
    _drop_cluster_state(es)
    broken = status(es)
    assert broken["ready"] is False
    assert not es.indices.exists_index_template(name=TERMINAL_TEMPLATE)
    assert len(broken["applied"]) == len(migrations())  # the restored ledger is complete

    apply(es)  # what the migration job runs after a restore
    recovered = status(es)
    assert recovered["ready"] is True
    assert es.indices.exists_index_template(name=TERMINAL_TEMPLATE)
    assert all(es.indices.exists_index_template(name=name) for name in templates)
    assert all(es.cluster.exists_component_template(name=name) for name in components)
    assert set(policies) <= set(es.ilm.get_lifecycle())
