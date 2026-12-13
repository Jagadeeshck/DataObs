"""Repository contract proof: OCC, idempotent replay vs conflict, tenant filter, query shape, wait_for."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from packages.elastic_store.manifest import PRIVILEGED_ACCESS_GRANT_PROPERTIES
from services.security.elasticsearch_privileged_access_repository import (
    PRIVILEGED_ACCESS_ALIAS,
    ElasticsearchPrivilegedAccessRepository,
)
from services.security.memory_privileged_access_repository import InMemoryPrivilegedAccessRepository
from services.security.privileged_access_repository import GrantConflict, GrantNotFound
from src.security.permissions import Permission
from src.security.privileged_access import BreakGlassGrant, BreakGlassState, StrongAuthEvidence

NOW = datetime(2030, 1, 1, 12, tzinfo=timezone.utc)


def make(tenant="t1", environment="prod", change="INC-1", justification="Restore administrative access", key=""):
    return BreakGlassGrant.request(
        requester="alice",
        requester_issuer="idp",
        tenant_id=tenant,
        environment=environment,
        permissions={Permission.IAM_WRITE},
        justification=justification,
        change_reference=change,
        starts_at=NOW,
        duration=timedelta(hours=1),
        idempotency_key=key,
    )


class NotFound(Exception):
    status_code = 404


class AlreadyExists(Exception):
    status_code = 409


class FakeClient:
    """Minimal in-process Elasticsearch fake recording call kwargs."""

    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.calls: list[tuple[str, dict]] = []

    def create(self, **kwargs):
        self.calls.append(("create", kwargs))
        if kwargs["id"] in self.docs:
            raise AlreadyExists()
        self.docs[kwargs["id"]] = kwargs["document"]

    def get(self, **kwargs):
        self.calls.append(("get", kwargs))
        if kwargs["id"] not in self.docs:
            raise NotFound()
        return {"_source": self.docs[kwargs["id"]]}

    def update(self, **kwargs):
        self.calls.append(("update", kwargs))
        script = kwargs["script"]
        current = self.docs[kwargs["id"]]
        if current["etag"] != script["params"]["expected"]:
            return {"result": "noop"}
        self.docs[kwargs["id"]] = script["params"]["doc"]
        return {"result": "updated"}

    def search(self, **kwargs):
        self.calls.append(("search", kwargs))
        return {"hits": {"hits": [{"_source": d} for d in self.docs.values()]}}


@pytest.fixture(params=["memory", "elasticsearch"])
def repo(request):
    if request.param == "memory":
        return InMemoryPrivilegedAccessRepository()
    return ElasticsearchPrivilegedAccessRepository(FakeClient())


def test_create_is_idempotent_and_conflicts_on_different_content(repo):
    grant = make()
    stored, created = repo.create(grant)
    assert created is True and stored == grant
    again, created_again = repo.create(grant)
    assert created_again is False and again.grant_id == grant.grant_id
    with pytest.raises(GrantConflict):
        repo.create(make(justification="A completely different justification"))


def test_get_is_tenant_scoped_and_locate_classifies_other_tenant(repo):
    grant = make()
    repo.create(grant)
    assert repo.get(grant.grant_id, "t1").grant_id == grant.grant_id
    with pytest.raises(GrantNotFound):
        repo.get(grant.grant_id, "t2")
    with pytest.raises(GrantNotFound):
        repo.get("missing", "t1")
    assert repo.locate(grant.grant_id) == "t1"
    assert repo.locate("missing") is None


def test_update_is_compare_and_set_on_etag(repo):
    grant = make()
    repo.create(grant)
    approved = grant.approve("bob", NOW, approver_issuer="idp")
    revoked = grant.revoke(NOW)
    repo.update(approved, grant.etag)
    with pytest.raises(GrantConflict):
        repo.update(revoked, grant.etag)
    assert repo.get(grant.grant_id, "t1").state == BreakGlassState.APPROVED
    with pytest.raises(GrantNotFound):
        repo.update(make(change="INC-2"), "x")


def test_find_active_filters_exact_identity_scope_state_and_expiry():
    repo = InMemoryPrivilegedAccessRepository()
    base = make()
    repo.create(base)
    approved = base.approve("bob", NOW, approver_issuer="idp")
    active = approved.activate(
        "alice",
        StrongAuthEvidence(NOW, "aal2", frozenset(), True),
        NOW,
        actor_issuer="idp",
    )
    repo.update(approved, base.etag)
    repo.update(active, approved.etag)
    args = dict(issuer="idp", subject="alice", tenant_id="t1", environment="prod", now=NOW)
    assert [g.grant_id for g in repo.find_active(**args)] == [base.grant_id]
    for key, value in (("issuer", "x"), ("subject", "bob"), ("tenant_id", "t2"), ("environment", "staging")):
        assert repo.find_active(**{**args, key: value}) == []
    assert repo.find_active(**{**args, "now": active.expires_at}) == []


def test_list_filters_tenant_environment_state_requester_and_paginates():
    repo = InMemoryPrivilegedAccessRepository()
    grants = [make(change=f"INC-{i}") for i in range(3)] + [make(tenant="t2"), make(environment="staging", change="S")]
    for grant in grants:
        repo.create(grant)
    items, cursor = repo.list("t1", environment="prod", limit=2)
    assert len(items) == 2 and cursor == items[-1].grant_id
    rest, final = repo.list("t1", environment="prod", limit=2, after=cursor)
    assert len(rest) == 1 and final is None
    assert {g.tenant_id for g in repo.list("t1")[0]} == {"t1"}
    assert repo.list("t1", states=frozenset({"active"}))[0] == []
    assert repo.list("t1", requester=("idp", "nobody"))[0] == []
    assert len(repo.list("t1", requester=("idp", "alice"))[0]) == 4


def test_elasticsearch_writes_use_fixed_alias_wait_for_refresh_and_script_occ():
    client = FakeClient()
    repo = ElasticsearchPrivilegedAccessRepository(client, request_timeout=3)
    grant = make()
    repo.create(grant)
    op, kwargs = client.calls[0]
    assert (op, kwargs["index"], kwargs["refresh"], kwargs["id"]) == (
        "create",
        PRIVILEGED_ACCESS_ALIAS,
        "wait_for",
        grant.grant_id,
    )
    assert PRIVILEGED_ACCESS_ALIAS == "dataobs-privileged-access-grants-v1"
    assert set(kwargs["document"]) <= set(PRIVILEGED_ACCESS_GRANT_PROPERTIES["properties"])
    repo.update(grant.revoke(NOW), grant.etag)
    update = [kw for op, kw in client.calls if op == "update"][0]
    assert update["refresh"] == "wait_for" and update["script"]["lang"] == "painless"
    assert "ctx._source.etag != params.expected" in update["script"]["source"]
    assert update["script"]["params"]["expected"] == grant.etag


def test_elasticsearch_find_active_query_shape_and_list_tenant_filter():
    client = FakeClient()
    repo = ElasticsearchPrivilegedAccessRepository(client)
    repo.find_active(issuer="idp", subject="alice", tenant_id="t1", environment="prod", now=NOW)
    filters = client.calls[-1][1]["query"]["bool"]["filter"]
    assert {"term": {"tenant_id": "t1"}} in filters and {"term": {"environment": "prod"}} in filters
    assert {"term": {"requester_issuer": "idp"}} in filters and {"term": {"requester": "alice"}} in filters
    assert {"term": {"state": "active"}} in filters
    assert {"range": {"expires_at": {"gt": "2030-01-01T12:00:00Z"}}} in filters
    assert client.calls[-1][1]["index"] == PRIVILEGED_ACCESS_ALIAS and client.calls[-1][1]["size"] == 10
    repo.list("t1", environment="prod", states=frozenset({"active"}), requester=("idp", "alice"), limit=5000)
    body = client.calls[-1][1]["body"]
    assert body["size"] == 201 and {"term": {"tenant_id": "t1"}} in body["query"]["bool"]["filter"]
