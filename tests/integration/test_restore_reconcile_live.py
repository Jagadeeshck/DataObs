"""Live proof that apply() recreates cluster-state resources a global-state-free restore does not carry.

CI's Elasticsearch service has no snapshot repository (path.repo), so the restore is simulated: after a full
install the dataobs-* data streams, index templates, component templates and ILM policies are deleted, which is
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


def _drop_cluster_state(es) -> None:
    es.indices.delete_data_stream(name="logs-dataobs.*", expand_wildcards="all")
    for template in es.indices.get_index_template(name="dataobs-*")["index_templates"]:
        es.indices.delete_index_template(name=template["name"])
    for component in es.cluster.get_component_template(name="dataobs-*")["component_templates"]:
        es.cluster.delete_component_template(name=component["name"])
    for policy in list(es.ilm.get_lifecycle(name="dataobs-*")):
        es.ilm.delete_lifecycle(name=policy)


def test_apply_after_restore_shaped_loss_recreates_templates_and_is_ready():
    from packages.elastic_store.manifest import migrations
    from packages.elastic_store.registry import apply, status

    es = _client()
    apply(es)
    assert status(es)["ready"] is True
    assert es.indices.exists_index_template(name=TERMINAL_TEMPLATE)

    before = {t["name"] for t in es.indices.get_index_template(name="dataobs-*")["index_templates"]}
    assert before
    _drop_cluster_state(es)
    broken = status(es)
    assert broken["ready"] is False
    assert not es.indices.exists_index_template(name=TERMINAL_TEMPLATE)
    assert len(broken["applied"]) == len(migrations())  # the restored ledger is complete

    apply(es)  # what the migration job runs after a restore
    recovered = status(es)
    assert recovered["ready"] is True
    assert es.indices.exists_index_template(name=TERMINAL_TEMPLATE)
    assert es.cluster.get_component_template(name="dataobs-logs-dataobs-lineage-impact-evaluation-mappings")
    assert list(es.ilm.get_lifecycle(name="dataobs-logs-dataobs-lineage-impact-evaluation-*"))
    after = {t["name"] for t in es.indices.get_index_template(name="dataobs-*")["index_templates"]}
    assert after == before
