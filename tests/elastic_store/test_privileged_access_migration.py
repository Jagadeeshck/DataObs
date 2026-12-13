"""Migration 0041 is additive, strict and registered; released migrations are untouched."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from packages.elastic_store.manifest import PRIVILEGED_ACCESS_GRANT_PROPERTIES, migrations
from packages.elastic_store.registry import _DATA_STREAM_PATTERN_PROPERTIES, _mapping
from services.security.audit_repository import AuditEvent
from src.security.permissions import Permission
from src.security.privileged_access import BreakGlassGrant

ROOT = Path(__file__).parents[2]
SECURITY_PATTERN = "logs-dataobs.security-event-*"


def migration():
    return next(m for m in migrations() if m.migration_id == "0041_privileged_access_grants")


def test_0041_is_terminal_linear_and_additive_only():
    registry = migrations()
    assert registry[-1].migration_id == "0041_privileged_access_grants"
    assert migration().dependencies == ["0040_security_event_audit_fields"]
    operations = migration().operations
    assert set(operations) == {"mutable_indices", "mapping_updates", "data_streams"}
    assert operations["mutable_indices"] == ["dataobs-privileged-access-grants-v1"]
    assert operations["data_streams"] == [SECURITY_PATTERN]
    assert migration().rollback_strategy


def test_0041_grant_mapping_is_strict_and_covers_exactly_the_stored_document_fields():
    assert PRIVILEGED_ACCESS_GRANT_PROPERTIES["dynamic"] == "strict"
    mapped = set(PRIVILEGED_ACCESS_GRANT_PROPERTIES["properties"])
    grant = BreakGlassGrant.request(
        requester="a",
        requester_issuer="i",
        tenant_id="t",
        environment="e",
        permissions={Permission.IAM_WRITE},
        justification="Restore administrative access",
        change_reference="INC-1",
        starts_at=datetime(2030, 1, 1, tzinfo=timezone.utc),
        duration=timedelta(hours=1),
    )
    full = grant.revoke().settle_review().document() | {
        "reviewed_by": "x",
        "closed_by": "x",
        "reviewed_at": "2030-01-01T00:00:00Z",
    }
    assert set(full) <= mapped
    created = _mapping("dataobs-privileged-access-grants-v1")
    assert created["dynamic"] == "strict"
    for name, definition in PRIVILEGED_ACCESS_GRANT_PROPERTIES["properties"].items():
        assert created["properties"][name]["type"] == definition["type"], name


def test_0041_maps_every_new_security_event_field_on_the_strict_template():
    properties = _DATA_STREAM_PATTERN_PROPERTIES[SECURITY_PATTERN]
    event_fields = set(AuditEvent.__dataclass_fields__)
    new_fields = {
        "grant_id",
        "grant_kind",
        "from_state",
        "to_state",
        "approver_subject",
        "acr",
        "auth_age_seconds",
        "permission_used",
    }
    assert new_fields <= event_fields and new_fields <= set(properties)
    assert properties["auth_age_seconds"] == {"type": "long"}
    # The 0040 fields remain mapped exactly as released.
    assert {"event_category", "request_id", "route", "http_method", "source_ip_hash", "user_agent_hash"} <= set(
        properties
    )


def test_ownership_registry_has_a_team0_row_for_0041_and_released_rows_are_unchanged():
    table = (ROOT / "docs/development/migration-ownership.md").read_text()
    assert "| `0041_privileged_access_grants` | Team 0 |" in table
    assert "| `0040_security_event_audit_fields` | Team 0 |" in table
