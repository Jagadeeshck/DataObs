"""Environment isolation of the edge-index lineage reads, on the memory store and the Elasticsearch store.

The Elasticsearch double applies `term` semantics to a dynamically mapped `environment` field: the analysed field
matches on tokens (so `prod` would match `eu-prod`), the `.keyword` subfield matches the whole value.
"""

import dataclasses
import re
from unittest.mock import MagicMock

import pytest
from elasticsearch import ConflictError, NotFoundError
from fastapi.testclient import TestClient

from src.api.app import StoreBundle, create_app
from src.api.es_store import ElasticsearchStore
from src.api.store import InMemoryStore
from src.security.errors import SecurityError
from src.security.models import Principal, TenantAccess
from src.security.roles import permissions_for_roles
from tests.test_data_observability import event, settings

ENVS = ("prod", "eu-prod", "prod-eu")
SOURCE = "warehouse:raw.orders"
TARGET = "warehouse:analytics.orders"


class TokenAuthenticator:
    def authenticate(self, token):
        environments = {"scoped": frozenset(ENVS), "unscoped": frozenset()}.get(token or "")
        if environments is None:
            raise SecurityError("token_missing", "Valid authentication is required")
        roles = frozenset({"platform_admin"})
        return Principal(
            token,
            "test:local",
            "user",
            roles=roles,
            permissions=permissions_for_roles(roles),
            tenant_access=frozenset({TenantAccess("default", environments)}),
        )


def _matches(document, clause):
    if "bool" in clause:
        return all(_matches(document, item) for item in clause["bool"].get("must", [])) and not any(
            _matches(document, item) for item in clause["bool"].get("must_not", [])
        )
    if "exists" in clause:
        return document.get(clause["exists"]["field"]) is not None
    kind = "terms" if "terms" in clause else "term"
    (field, wanted), *_ = clause[kind].items()
    value = document.get(field.removesuffix(".keyword"))
    values = re.split(r"[^a-z0-9]+", value) if field == "environment" and value else [value]
    return any(item in (wanted if kind == "terms" else [wanted]) for item in values)


def _fake_es():
    indices = {}

    def not_found():
        return NotFoundError("not found", MagicMock(status=404), {})

    def index(index, id, document, **_):
        indices.setdefault(index, {})[id] = dict(document)

    def create(index, id, document, **_):
        if id in indices.get(index, {}):
            raise ConflictError("conflict", MagicMock(status=409), {})
        indices.setdefault(index, {})[id] = dict(document)

    def get(index, id, **_):
        if id not in indices.get(index, {}):
            raise not_found()
        return {"_source": indices[index][id]}

    def search(index, query=None, size=100, **_):
        if index not in indices:
            raise not_found()
        hits = [{"_source": d} for d in indices[index].values() if not query or _matches(d, query)]
        return {"hits": {"hits": hits[:size]}}

    es = MagicMock()
    es.ilm.get_lifecycle.return_value = {"dataobs-api-ilm": {}}
    es.indices.exists.return_value = False
    es.index.side_effect, es.create.side_effect = index, create
    es.get.side_effect, es.search.side_effect = get, search
    return es


@pytest.fixture(params=["memory", "elasticsearch"])
def client(request):
    app_settings, store = settings(), InMemoryStore()
    if request.param == "elasticsearch":
        app_settings = dataclasses.replace(app_settings, store_backend="elasticsearch")
        store = ElasticsearchStore(_fake_es(), tenant_id="default")
    app = create_app(settings=app_settings, store_bundle=StoreBundle(store=store))
    app.state.authenticator = TokenAuthenticator()
    return TestClient(app)


def headers(environment=None, token="scoped"):
    selected = {"X-DataObs-Environment": environment} if environment else {}
    return {"Authorization": f"Bearer {token}", **selected}


def ingest(client, environment):
    response = client.post("/api/v1/openlineage/events", json=event(), headers=headers(environment))
    assert response.status_code == 202, response.text


def edges(client, path, **kwargs):
    response = client.get(path, headers=headers(**kwargs))
    assert response.status_code == 200, (path, response.text)
    body = response.json()
    return body["edges"] if "edges" in body else body["upstream"] + body["downstream"]


ROUTES = (
    f"/api/v1/lineage/{TARGET}/upstream",
    f"/api/v1/lineage/{SOURCE}/downstream",
    f"/api/v1/lineage/{SOURCE}/impact",
    f"/api/v1/lineage/{TARGET}/columns/amount/upstream",
    f"/api/data-observability/assets/{TARGET}/lineage",
    f"/api/data-observability/assets/{SOURCE}/lineage",
)


@pytest.mark.parametrize("path", ROUTES)
def test_each_environment_reads_only_its_own_edges(client, path):
    for environment in ENVS:
        ingest(client, environment)
    for environment in ENVS:
        found = edges(client, path, environment=environment)
        assert [edge["environment"] for edge in found] == [environment]


@pytest.mark.parametrize("path", ROUTES)
def test_context_without_environment_reads_no_environment_scoped_edges(client, path):
    ingest(client, "prod")
    assert edges(client, path, token="unscoped") == []
