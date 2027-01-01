"""apply() must recreate template-class resources after a restore that excluded global state."""

from packages.elastic_store.manifest import MIGRATION_STATE_INDEX, migrations
from packages.elastic_store.registry import apply, status


class _Indices:
    def __init__(self, owner):
        self.owner = owner

    def exists(self, index):
        return index in self.owner.indices_set or (index == MIGRATION_STATE_INDEX and bool(self.owner.ledger))

    def refresh(self, index=None):
        return {}

    def put_index_template(self, name, **kwargs):
        self.owner.index_templates[name] = kwargs
        self.owner.calls.append(("put_index_template", name))

    def exists_index_template(self, name):
        return name in self.owner.index_templates

    def rollover(self, alias, **kwargs):
        self.owner.calls.append(("rollover", alias))

    def put_mapping(self, **kwargs):
        self.owner.calls.append(("put_mapping", kwargs.get("index")))


class _Cluster:
    def __init__(self, owner):
        self.owner = owner

    def put_component_template(self, name, **kwargs):
        self.owner.component_templates[name] = kwargs


class _Ilm:
    def __init__(self, owner):
        self.owner = owner

    def put_lifecycle(self, name, **kwargs):
        self.owner.policies[name] = kwargs


class FakeEs:
    """Records ledger and resources. Every index in an applied migration is considered to exist."""

    def __init__(self):
        self.indices_set = set()
        self.ledger = {}
        self.index_templates = {}
        self.component_templates = {}
        self.policies = {}
        self.calls = []
        self.indices = _Indices(self)
        self.cluster = _Cluster(self)
        self.ilm = _Ilm(self)

    def search(self, index, **kwargs):
        return {"hits": {"hits": [{"_source": doc} for doc in self.ledger.values()]}}

    def index(self, index, id, document, **kwargs):
        self.ledger[id] = document

    def delete(self, **kwargs):
        pass


def _install_with_resources(monkeypatch):
    es = FakeEs()
    # Stand-in for the mutable-index/mapping work, which this test does not exercise.
    monkeypatch.setattr("packages.elastic_store.registry._ensure_mutable_index", lambda e, i: e.indices_set.add(i))
    monkeypatch.setattr("packages.elastic_store.registry._ensure_transform", lambda e, d: None)
    monkeypatch.setattr("packages.elastic_store.registry._apply_mapping_update", lambda e, i, p: None)
    monkeypatch.setattr(
        "packages.elastic_store.registry.create_index_idempotent", lambda e, i, **k: e.indices_set.add(i)
    )
    apply(es)
    return es


def _restore_shape(es):
    """Snapshot with include_global_state=False: indices and ledger survive, cluster state does not."""
    es.index_templates.clear()
    es.component_templates.clear()
    es.policies.clear()
    es.calls.clear()


def test_fresh_install_is_ready_and_reaches_terminal_templates(monkeypatch):
    es = _install_with_resources(monkeypatch)
    assert len(es.ledger) == len(migrations())
    assert "dataobs-logs-dataobs-lineage-impact-evaluation-template" in es.index_templates
    assert status(es)["ready"] is True


def test_apply_recreates_templates_after_restore_without_rollover(monkeypatch):
    es = _install_with_resources(monkeypatch)
    expected_templates = set(es.index_templates)
    expected_components = set(es.component_templates)
    expected_policies = set(es.policies)
    _restore_shape(es)
    assert status(es)["ready"] is False
    apply(es)
    assert set(es.index_templates) == expected_templates
    assert set(es.component_templates) == expected_components
    assert set(es.policies) == expected_policies
    assert not [call for call in es.calls if call[0] in {"rollover", "put_mapping"}]
    assert status(es)["ready"] is True


def test_restore_reconcile_matches_fresh_install_definitions(monkeypatch):
    es = _install_with_resources(monkeypatch)
    fresh = {name: repr(body) for name, body in es.index_templates.items()}
    _restore_shape(es)
    apply(es)
    assert {name: repr(body) for name, body in es.index_templates.items()} == fresh


def test_second_apply_is_idempotent_and_ledger_untouched(monkeypatch):
    es = _install_with_resources(monkeypatch)
    _restore_shape(es)
    apply(es)
    templates = {name: repr(body) for name, body in es.index_templates.items()}
    ledger = dict(es.ledger)
    es.calls.clear()
    apply(es)
    assert {name: repr(body) for name, body in es.index_templates.items()} == templates
    assert es.ledger == ledger
    assert not [call for call in es.calls if call[0] == "rollover"]
    assert status(es)["ready"] is True
