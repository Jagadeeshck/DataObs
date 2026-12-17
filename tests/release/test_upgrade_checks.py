from __future__ import annotations

import json

import pytest

from scripts.platform_certification import upgrade_checks as uc


def test_body_hash_is_order_independent_and_sensitive():
    assert uc.body_hash({"a": 1, "b": 2}) == uc.body_hash({"b": 2, "a": 1})
    assert uc.body_hash({"a": 1}) != uc.body_hash({"a": 2})


def test_terminal_uses_numeric_prefix():
    applied = {"0002_b": "x", "0041_privileged_access_grants": "y", "0010_c": "z"}
    assert uc.terminal_migration(applied) == "0041_privileged_access_grants"
    with pytest.raises(ValueError):
        uc.terminal_migration({})


def test_count_regressions():
    assert uc.count_regressions({"i1": 3, "i2": 0}, {"i1": 3, "i2": 5, "i3": 1}) == []
    assert uc.count_regressions({"i1": 3, "i2": 1}, {"i1": 2, "i2": 1}) == ["i1"]
    assert uc.count_regressions({"i1": 3}, {}) == ["i1"]  # a vanished index is a regression
    with pytest.raises(ValueError):
        uc.count_regressions({}, {"i1": 1})


def test_migration_drift():
    assert uc.migration_drift({"a": "1"}, {"a": "1", "b": "2"}) == []
    assert uc.migration_drift({"a": "1"}, {"a": "9"}) == ["a"]
    assert uc.migration_drift({"a": "1"}, {}) == ["a"]


def test_cross_tenant_expectation():
    denied = json.dumps({"detail": {"code": "tenant_access_denied"}})
    assert uc.cross_tenant_denied(403, denied)
    assert not uc.cross_tenant_denied(200, denied)
    assert not uc.cross_tenant_denied(403, json.dumps({"detail": {"code": "permission_denied"}}))
    assert not uc.cross_tenant_denied(404, denied)


def _chain(**digests):
    return {"components": [{"component": c, "image": f"ghcr.io/x/{c}@{d}", "digest": d} for c, d in digests.items()]}


def _pod(component, digest, phase="Running"):
    return {
        "metadata": {"labels": {"app.kubernetes.io/component": component}},
        "status": {"phase": phase, "containerStatuses": [{"imageID": f"ghcr.io/x/{component}@{digest}"}]},
    }


D = {c: "sha256:" + str(i) * 64 for i, c in enumerate(uc.WORKLOADS)}


def test_running_digests_and_mismatches():
    pods = {"items": [_pod(c, d) for c, d in D.items()] + [_pod("migration", "sha256:" + "f" * 64)]}
    observed = uc.running_digests(pods)
    assert uc.digest_mismatches(observed, _chain(**D)) == []
    wrong = dict(D, api="sha256:" + "e" * 64)
    assert uc.digest_mismatches(observed, _chain(**wrong)) == ["api"]
    # a component with no running pod, or with a non-running pod only, never passes
    pods["items"][0] = _pod("api", D["api"], phase="Pending")
    assert uc.digest_mismatches(uc.running_digests(pods), _chain(**D)) == ["api"]
    # two digests at once (rollout in progress) is a mismatch
    pods["items"].append(_pod("api", D["api"]))
    pods["items"].append(_pod("api", "sha256:" + "d" * 64))
    assert uc.digest_mismatches(uc.running_digests(pods), _chain(**D)) == ["api"]


def test_changed_components():
    new = dict(D, **{"kafka-observer": "sha256:" + "9" * 64})
    assert uc.changed_components(_chain(**D), _chain(**new)) == ["kafka-observer"]
    assert uc.changed_components(_chain(**D), _chain(**D)) == []
