"""Unit proof that API security events are durably written, scoped, redacted, bounded and fail closed."""

from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from services.security.audit_repository import MAX_FIELD_LENGTH, AuditEvent, AuditEventInvalid
from services.security.elasticsearch_audit_repository import SECURITY_EVENT_DATA_STREAM, ElasticsearchAuditRepository
from src.api.app import create_app
from src.security.models import Principal, TenantAccess
from src.security.permissions import Permission


def _event(**overrides):
    values = dict(
        event_action="role_binding_created",
        event_outcome="success",
        reason_code="binding_created",
        request_id="req-1",
        tenant_id="t1",
        environment="test",
    )
    values.update(overrides)
    return AuditEvent(**values)


def test_repository_writes_scoped_redacted_bounded_document_to_security_stream(monkeypatch):
    # Token redaction rules are proven in test_beta_security_hardening.py. Here prove the write path
    # routes every document through redact() and persists only its output.
    import services.security.elasticsearch_audit_repository as module

    seen = []
    real_redact = module.redact

    def spy(value):
        seen.append(value)
        return {**real_redact(value), "reason_code": "redacted-marker"}

    monkeypatch.setattr(module, "redact", spy)
    client = Mock()
    ElasticsearchAuditRepository(client, request_timeout=3).append(
        _event(reason_code="raw-reason-marker", principal_subject="u" * 1000)
    )
    client.options.assert_called_once_with(request_timeout=3)
    kwargs = client.options.return_value.index.call_args.kwargs
    assert kwargs["op_type"] == "create"
    doc = kwargs["document"]
    assert kwargs["index"] == SECURITY_EVENT_DATA_STREAM == "logs-dataobs.security-event-default"
    assert (doc["tenant_id"], doc["environment"]) == ("t1", "test")
    assert len(seen) == 1 and seen[0]["reason_code"] == "raw-reason-marker"
    assert doc["reason_code"] == "redacted-marker"
    assert len(doc["principal_subject"]) == MAX_FIELD_LENGTH
    assert "@timestamp" in doc and "timestamp" not in doc


@pytest.mark.parametrize("scope", [{"tenant_id": None}, {"environment": None}, {"tenant_id": ""}])
def test_repository_rejects_events_without_tenant_or_environment_scope(scope):
    client = Mock()
    with pytest.raises(AuditEventInvalid):
        ElasticsearchAuditRepository(client).append(_event(**scope))
    client.options.return_value.index.assert_not_called()


def test_repository_rejects_unknown_action_and_propagates_write_failure():
    client = Mock()
    with pytest.raises(AuditEventInvalid):
        ElasticsearchAuditRepository(client).append(_event(event_action="made_up"))
    client.options.return_value.index.side_effect = RuntimeError("es down")
    with pytest.raises(RuntimeError):
        ElasticsearchAuditRepository(client).append(_event())


def _app(repository):
    app = create_app()
    app.state.audit_repository = repository
    app.state.authenticator = Mock()
    app.state.authenticator.authenticate.return_value = Principal(
        subject="admin-1",
        issuer="https://identity.example.test",
        principal_type="user",
        permissions=frozenset({Permission.IAM_WRITE, Permission.IAM_READ}),
        tenant_access=frozenset({TenantAccess("t1", frozenset({"test"}))}),
    )
    return app


_BINDING = {
    "issuer": "https://identity.example.test",
    "principal_type": "user",
    "principal_id": "someone",
    "tenant_id": "t1",
    "environments": ["test"],
    "roles": ["viewer"],
    "description": "description-should-not-leak",
}
_HEADERS = {"X-DataObs-Tenant": "t1", "Idempotency-Key": "k1"}


def test_role_binding_create_persists_scoped_event_without_description():
    repository = Mock()
    client = TestClient(_app(repository))
    response = client.post("/api/v1/iam/role-bindings", json=_BINDING, headers=_HEADERS)
    assert response.status_code == 201, response.text
    event = repository.append.call_args.args[0]
    assert event.event_action == "role_binding_created"
    assert (event.tenant_id, event.environment) == ("t1", "test")
    assert event.binding_id == response.json()["binding_id"]
    assert "should-not-leak" not in str(event.document())


def test_security_mutation_fails_closed_with_error_signal_when_audit_write_fails(caplog):
    repository = Mock()
    repository.append.side_effect = RuntimeError("es down")
    app = _app(repository)
    response = TestClient(app, raise_server_exceptions=False).post(
        "/api/v1/iam/role-bindings", json=_BINDING, headers=_HEADERS
    )
    assert response.status_code == 503
    assert "audit_unavailable" in response.text
    assert app.state.security_audit_write_failures == 1
    assert len(app.state.security_audit_unpersisted) == 1
    assert "security audit write failed" in caplog.text


def test_read_only_event_failure_is_counted_and_retained_not_dropped():
    repository = Mock()
    repository.append.side_effect = RuntimeError("es down")
    app = _app(repository)
    app.state.authenticator.authenticate.return_value = Principal(
        subject="admin-1",
        issuer="https://identity.example.test",
        principal_type="user",
        roles=frozenset({"platform_admin"}),
        permissions=frozenset(set(Permission)),
        tenant_access=frozenset({TenantAccess("t1", frozenset({"test"}))}),
    )
    response = TestClient(app).get("/api/v1/platform/health", headers={"X-DataObs-Tenant": "t1"})
    assert response.status_code == 200, response.text
    assert repository.append.call_args.args[0].event_action == "platform_operations_viewed"
    assert app.state.security_audit_write_failures == len(app.state.security_audit_unpersisted) == 1
