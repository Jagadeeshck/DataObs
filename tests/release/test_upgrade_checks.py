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


def test_terminating_pods_are_not_the_running_workload():
    """Regression for upgrade run 50057881875: old pods still shutting down after `helm rollback --wait`."""
    old = "sha256:" + "e" * 64
    leaving = _pod("api", old)
    leaving["metadata"]["deletionTimestamp"] = "2026-12-17T13:00:00Z"
    pods = {"items": [_pod(c, d) for c, d in D.items()] + [leaving]}
    assert uc.digest_mismatches(uc.running_digests(pods), _chain(**D)) == []


def test_a_live_pod_with_a_wrong_digest_is_still_a_mismatch_next_to_terminating_pods():
    leaving = _pod("api", D["api"])
    leaving["metadata"]["deletionTimestamp"] = "2026-12-17T13:00:00Z"
    pods = {"items": [_pod(c, d) for c, d in D.items() if c != "api"] + [leaving, _pod("api", "sha256:" + "e" * 64)]}
    assert uc.digest_mismatches(uc.running_digests(pods), _chain(**D)) == ["api"]


def test_only_terminating_pods_for_a_component_is_a_mismatch():
    leaving = _pod("api", D["api"])
    leaving["metadata"]["deletionTimestamp"] = "2026-12-17T13:00:00Z"
    pods = {"items": [_pod(c, d) for c, d in D.items() if c != "api"] + [leaving]}
    assert uc.digest_mismatches(uc.running_digests(pods), _chain(**D)) == ["api"]


REG = ["0040_a", "0041_b", "0042_c", "0043_d"]


def _applied(*ids, **override):
    return {i: override.get(i, f"sum-{i}") for i in ids}


def test_additive_upgrade_0041_to_0043_passes():
    assert uc.additive_forward_violations(_applied(*REG[:2]), _applied(*REG), REG) == []


def test_same_terminal_upgrade_still_passes():
    assert uc.additive_forward_violations(_applied(*REG), _applied(*REG), REG) == []


def test_changed_prior_checksum_fails():
    after = _applied(*REG, **{"0041_b": "other"})
    assert any("0041_b" in p for p in uc.additive_forward_violations(_applied(*REG[:2]), after, REG))


def test_removed_prior_migration_fails():
    after = _applied("0040_a", "0042_c", "0043_d")
    assert any("0041_b" in p for p in uc.additive_forward_violations(_applied(*REG[:2]), after, REG))


def test_target_terminal_not_reached_fails():
    assert any("not applied" in p for p in uc.additive_forward_violations(_applied(*REG[:2]), _applied(*REG[:3]), REG))


def test_unknown_migration_fails():
    extra = _applied(*REG, **{})
    extra["0044_x"] = "z"
    assert any("0044_x" in p for p in uc.additive_forward_violations(_applied(*REG[:2]), extra, REG))
    assert any("0099_y" in p for p in uc.additive_forward_violations(_applied(*REG[:2], "0099_y"), _applied(*REG), REG))


def test_a_gap_or_reordered_before_set_fails():
    gap = _applied("0040_a", "0042_c")
    assert any("leading run" in p for p in uc.additive_forward_violations(gap, _applied(*REG), REG))


def test_empty_registry_fails():
    assert uc.additive_forward_violations({}, {}, [])


REGISTRY = ["0040_a", "0041_privileged_access_grants", "0042_b", "0043_c"]


def test_forward_only_path_is_detected_from_the_seeded_source_state():
    assert uc.is_forward_only_path({m: "x" for m in REGISTRY[:2]}, REGISTRY) is True
    assert uc.is_forward_only_path({m: "x" for m in REGISTRY}, REGISTRY) is False
    assert uc.is_forward_only_path({}, []) is False


def test_forward_only_and_not_applicable_cli(tmp_path):
    from packages.elastic_store.manifest import migrations
    from scripts.release import verify_upgrade_certification as vuc

    ids = [m.migration_id for m in migrations()]
    (tmp_path / uc.SEED_FILE).write_text(json.dumps({"migrations": {m: "x" for m in ids[:41]}}))
    assert uc.main(["forward-only", "--work-dir", str(tmp_path)]) == 0
    seed_file = tmp_path / uc.SEED_FILE
    seed_file.write_text(json.dumps({"migrations": {m: "x" for m in ids}}))
    assert uc.main(["forward-only", "--work-dir", str(tmp_path)]) == 1
    (tmp_path / uc.SEED_FILE).unlink()
    assert uc.main(["forward-only", "--work-dir", str(tmp_path)]) == 1  # unreadable seed is never forward-only
    checks = tmp_path / "checks.tsv"
    assert uc.main(["not-applicable", "--checks", str(checks)]) == 0
    lines = [line.split("\t") for line in checks.read_text().splitlines()]
    assert {line[0] for line in lines} == {"not_applicable"}
    assert [line[1] for line in lines] == vuc.forward_only_not_applicable_checks()
    assert all(line[2] for line in lines)
