"""Backup scope/redaction and restore guards (SEC-BACKUP-001): every rejection, the overwrite path, pass and fail scans."""

import json
from types import SimpleNamespace

import pytest

from scripts.operations import backup_dataobs, restore_dataobs
from scripts.operations.snapshot_common import (
    RestoreRejected,
    SecretScan,
    SnapshotError,
    load_secret_values,
    scan_bytes,
    snapshot_resources,
    validate_restore_selection,
)

CONCRETE = "dataobs-incidents-v1"
STREAM = "logs-dataobs.audit-certification"
MIGRATIONS = "dataobs-system-migrations-v1"
SECRET = b"s3cr3t-value-for-run-0001"


class FakeEs:
    def __init__(self, existing=(), snapshot_indices=None, data_streams=(STREAM,), state="SUCCESS"):
        self.existing = set(existing)
        self.calls = []
        indices = (
            snapshot_indices if snapshot_indices is not None else [CONCRETE, MIGRATIONS, ".ds-" + STREAM + "-000001"]
        )
        self.info = {"state": state, "indices": indices, "data_streams": list(data_streams)}
        self.snapshot = SimpleNamespace(
            create_repository=lambda **kw: self.calls.append(("create_repository", kw)),
            verify_repository=lambda **kw: self.calls.append(("verify_repository", kw)),
            create=self._create,
            get=lambda **kw: {"snapshots": [self.info]},
            restore=self._restore,
        )
        self.indices = SimpleNamespace(
            exists=lambda index, **kw: index in self.existing,
            delete=lambda index, **kw: (self.calls.append(("delete", index)), self.existing.discard(index)),
            delete_data_stream=lambda name, **kw: (
                self.calls.append(("delete_data_stream", name)),
                self.existing.discard(name),
            ),
        )

    def ping(self):
        return True

    def options(self, **kw):
        self.calls.append(("options", kw))
        return self

    def get(self, **kw):
        return {"found": True}

    def exists(self, **kw):
        return True

    def _create(self, **kw):
        self.calls.append(("create", kw))
        return {"snapshot": self.info}

    def _restore(self, **kw):
        self.calls.append(("restore", kw))
        return {"snapshot": {"shards": {"failed": 0}}}

    def restored(self):
        return [c for c in self.calls if c[0] == "restore"]


@pytest.fixture(autouse=True)
def docs(monkeypatch):
    state = {"docs": [{"_index": CONCRETE, "_id": "1", "_source": {"title": "plain"}}]}
    import elasticsearch.helpers as helpers

    monkeypatch.setattr(helpers, "scan", lambda es, index=None, **kw: iter(state["docs"] if index == CONCRETE else []))
    return state


# --- selection guard ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "selection,code",
    [
        (["dataobs-*"], "WILDCARD_SELECTION_REJECTED"),
        (["dataobs-incident?-v1"], "WILDCARD_SELECTION_REJECTED"),
        (["*"], "WILDCARD_SELECTION_REJECTED"),
        (["_all"], "WILDCARD_SELECTION_REJECTED"),
        (["_ALL"], "WILDCARD_SELECTION_REJECTED"),
        ([f"{CONCRETE},{MIGRATIONS}"], "WILDCARD_SELECTION_REJECTED"),
        ([f"{CONCRETE} "], "WILDCARD_SELECTION_REJECTED"),
        (["logs-dataobs.audit-*"], "WILDCARD_SELECTION_REJECTED"),
        ([], "SELECTION_NOT_EXPLICIT"),
        ([""], "SELECTION_NOT_EXPLICIT"),
        (["-dataobs-incidents-v1"], "SELECTION_NOT_EXPLICIT"),
        (["DataObs-Incidents"], "SELECTION_NOT_EXPLICIT"),
        (["some-other-index"], "SELECTION_NOT_REGISTERED"),
        ([".security-7"], "SELECTION_NOT_REGISTERED"),
        (["kibana_sample_data"], "SELECTION_NOT_REGISTERED"),
    ],
)
def test_selection_rejections(selection, code):
    with pytest.raises(RestoreRejected) as rejected:
        validate_restore_selection(selection)
    assert rejected.value.code == code


def test_selection_accepts_registered_concrete_names_and_data_streams_only():
    assert validate_restore_selection([MIGRATIONS, CONCRETE, CONCRETE]) == (CONCRETE, MIGRATIONS)
    assert validate_restore_selection([STREAM]) == (STREAM,)
    with pytest.raises(RestoreRejected):
        validate_restore_selection(CONCRETE)  # a bare string is never a selection


# --- restore -----------------------------------------------------------------------------------------------------------
def test_restore_without_selection_uses_the_explicit_snapshot_listing():
    es = FakeEs()
    report = restore_dataobs.restore(es, "repo", "snap-1")
    (call,) = es.restored()
    assert call[1]["indices"] == sorted([STREAM, CONCRETE, MIGRATIONS]) and "*" not in "".join(call[1]["indices"])
    assert call[1]["include_global_state"] is False
    assert ("options", {"request_timeout": 1800}) in es.calls
    assert report["status"] == "pass" and report["overwrite"] == {"allowed": False, "snapshot": None, "replaced": []}
    assert report["redaction_status"] == "pass"


def test_wildcard_restore_is_rejected_before_anything_changes():
    es = FakeEs(existing={CONCRETE})
    with pytest.raises(RestoreRejected) as rejected:
        restore_dataobs.restore(es, "repo", "snap-1", indices=["dataobs-*"], allow_overwrite="snap-1")
    assert rejected.value.code == "WILDCARD_SELECTION_REJECTED"
    assert not [c for c in es.calls if c[0] != "options"]


def test_destructive_restore_is_refused_without_the_flag():
    es = FakeEs(existing={CONCRETE})
    with pytest.raises(RestoreRejected) as rejected:
        restore_dataobs.restore(es, "repo", "snap-1", indices=[CONCRETE])
    assert rejected.value.code == "DESTRUCTIVE_RESTORE_REFUSED" and CONCRETE in str(rejected.value)
    assert "--allow-overwrite snap-1" in str(rejected.value)
    assert not [c for c in es.calls if c[0] != "options"]


def test_overwrite_flag_must_name_the_snapshot_being_restored():
    es = FakeEs(existing={CONCRETE})
    for wrong in ("snap-2", ""):
        with pytest.raises(RestoreRejected) as rejected:
            restore_dataobs.restore(es, "repo", "snap-1", indices=[CONCRETE], allow_overwrite=wrong)
        assert rejected.value.code == "OVERWRITE_FLAG_MISMATCH"
    assert not [c for c in es.calls if c[0] != "options"]


def test_overwrite_with_matching_flag_replaces_only_the_selected_targets_and_reports_it():
    es = FakeEs(existing={CONCRETE, MIGRATIONS, STREAM})
    report = restore_dataobs.restore(es, "repo", "snap-1", indices=[CONCRETE, STREAM], allow_overwrite="snap-1")
    assert ("delete", CONCRETE) in es.calls and ("delete_data_stream", STREAM) in es.calls
    assert ("delete", MIGRATIONS) not in es.calls
    assert [c[0] for c in es.calls].index("restore") > [c[0] for c in es.calls].index("delete")
    assert report["overwrite"] == {"allowed": True, "snapshot": "snap-1", "replaced": sorted([CONCRETE, STREAM])}


def test_overwrite_flag_with_nothing_to_replace_is_harmless():
    es = FakeEs()
    report = restore_dataobs.restore(es, "repo", "snap-1", indices=[CONCRETE], allow_overwrite="snap-1")
    assert report["overwrite"]["replaced"] == [] and not [c for c in es.calls if c[0].startswith("delete")]


def test_selection_must_exist_in_the_snapshot():
    with pytest.raises(RestoreRejected) as rejected:
        restore_dataobs.restore(FakeEs(snapshot_indices=[MIGRATIONS]), "repo", "snap-1", indices=[CONCRETE])
    assert rejected.value.code == "SELECTION_NOT_IN_SNAPSHOT"


def test_unregistered_content_in_a_snapshot_blocks_the_default_selection():
    es = FakeEs(snapshot_indices=[CONCRETE, "customer-data"], data_streams=())
    with pytest.raises(RestoreRejected) as rejected:
        restore_dataobs.restore(es, "repo", "snap-1")
    assert rejected.value.code == "SELECTION_NOT_REGISTERED" and not [c for c in es.calls if c[0] != "options"]


def test_unsuccessful_snapshot_is_refused():
    with pytest.raises(RestoreRejected) as rejected:
        restore_dataobs.restore(FakeEs(state="PARTIAL"), "repo", "snap-1")
    assert rejected.value.code == "SNAPSHOT_NOT_USABLE"


def test_restore_report_redaction_is_measured_not_hard_coded():
    report = restore_dataobs.restore(FakeEs(), "repo", "snap-1", secrets=(b"snap-1",))  # the report names the snapshot
    assert report["redaction_status"] == "fail" and report["status"] == "fail"
    assert report["redaction_scan"]["findings"] == {"report": 1}
    assert "snap-1" not in json.dumps(report["redaction_scan"])


def test_restore_cli_exit_codes(tmp_path, monkeypatch, capsys):
    es = FakeEs(existing={CONCRETE})
    monkeypatch.setattr(restore_dataobs, "build_client", lambda *a, **k: es)
    out = tmp_path / "r.json"
    base = [
        "restore_dataobs.py",
        "--url",
        "http://x",
        "--repository",
        "repo",
        "--snapshot",
        "snap-1",
        "--output",
        str(out),
    ]
    monkeypatch.setattr("sys.argv", base + ["--indices", "dataobs-*"])
    assert restore_dataobs.main() == 2 and not out.exists()
    monkeypatch.setattr("sys.argv", base + ["--indices", CONCRETE])
    assert restore_dataobs.main() == 2 and "DESTRUCTIVE_RESTORE_REFUSED" in capsys.readouterr().err
    monkeypatch.setattr("sys.argv", base + ["--indices", CONCRETE, "--allow-overwrite", "snap-1"])
    assert restore_dataobs.main() == 0 and json.loads(out.read_text())["overwrite"]["allowed"] is True


# --- backup ------------------------------------------------------------------------------------------------------------
def test_backup_writes_a_manifest_with_the_exact_indices_and_a_measured_redaction_status(tmp_path):
    es = FakeEs()
    manifest = tmp_path / "m.json"
    report = backup_dataobs.backup(es, "repo", "snap-1", manifest_path=manifest, secrets=(SECRET,))
    written = json.loads(manifest.read_text())
    assert written["indices"] == sorted(es.info["indices"]) and written["data_streams"] == [STREAM]
    assert written["snapshot"] == "snap-1" and written["requested_resources"] == list(snapshot_resources())
    assert report["status"] == "pass" and report["redaction_status"] == "pass"
    assert report["redaction_scan"]["secret_values_checked"] == 1 and report["manifest_indices"] == 3
    assert report["manifest_sha256"]
    create = next(c for c in es.calls if c[0] == "create")[1]
    assert create["include_global_state"] is False and create["indices"] == ",".join(snapshot_resources())


def test_backup_with_a_secret_in_scope_fails_before_any_snapshot(docs):
    docs["docs"].append({"_index": CONCRETE, "_id": "2", "_source": {"title": SECRET.decode()}})
    es = FakeEs()
    report = backup_dataobs.backup(es, "repo", "snap-1", secrets=(SECRET,))
    assert report["status"] == "fail" and report["redaction_status"] == "fail"
    assert report["failure_reason"] == "SECRET_BYTES_IN_BACKUP_SCOPE" and report["redaction_scan"]["findings"] == {
        CONCRETE: 1
    }
    assert not [c for c in es.calls if c[0] == "create"]
    assert SECRET.decode() not in json.dumps(report)


def test_backup_detects_a_secret_pattern_without_a_known_value(docs):
    docs["docs"].append({"_index": CONCRETE, "_id": "2", "_source": {"note": "-----BEGIN RSA PRIVATE KEY-----"}})
    assert backup_dataobs.backup(FakeEs(), "repo", "s").get("redaction_status") == "fail"


def test_backup_scan_that_is_capped_or_skipped_is_unknown_not_pass(docs):
    docs["docs"] += [{"_index": CONCRETE, "_id": str(i), "_source": {"n": i}} for i in range(5)]
    capped = backup_dataobs.backup(FakeEs(), "repo", "s", max_documents=2)
    assert capped["redaction_status"] == "unknown" and capped["redaction_scan"]["truncated"] is True
    skipped = backup_dataobs.backup(FakeEs(), "repo", "s", scan_documents=False)
    assert skipped["redaction_status"] == "unknown" and skipped["status"] == "pass"


def test_backup_manifest_containing_a_secret_fails_the_report(monkeypatch):
    monkeypatch.setattr(backup_dataobs, "build_manifest", lambda *a, **k: {"indices": ["x"], "leak": SECRET.decode()})
    report = backup_dataobs.backup(FakeEs(), "repo", "s", secrets=(SECRET,))
    assert report["status"] == "fail" and report["redaction_status"] == "fail"


def test_secret_bearing_index_names_in_scope_are_refused(monkeypatch):
    monkeypatch.setattr(backup_dataobs, "snapshot_resources", lambda: (CONCRETE, "dataobs-api-keys-v1"))
    with pytest.raises(SnapshotError, match="secret-bearing"):
        backup_dataobs.backup(FakeEs(), "repo", "s")


def test_real_backup_scope_has_no_secret_bearing_index_names():
    from scripts.operations.snapshot_common import SECRET_BEARING_INDEX_NAME

    assert not [n for n in snapshot_resources() if SECRET_BEARING_INDEX_NAME.search(n)]


def test_repository_registration_still_requires_a_location():
    with pytest.raises(ValueError):
        backup_dataobs.backup(FakeEs(), "repo", "s", register_repository=True)


# --- scanner -----------------------------------------------------------------------------------------------------------
def test_scanner_pass_fail_unknown_and_never_keeps_the_matched_bytes():
    assert scan_bytes("a", b"nothing here", (SECRET,)).status == "pass"
    failed = scan_bytes("a", b"x" + SECRET + b"y", (SECRET,))
    assert failed.status == "fail" and SECRET.decode() not in json.dumps(failed.summary())
    assert SecretScan(secret_values=0).status == "unknown"
    assert scan_bytes("a", b"AKIAABCDEFGHIJKLMNOP", ()).status == "fail"
    assert scan_bytes("a", b"ghp_" + b"a" * 36, ()).status == "fail"


def test_secret_values_load_from_a_file_and_ignore_short_lines(tmp_path, monkeypatch):
    path = tmp_path / "s.txt"
    path.write_bytes(b"short\n" + SECRET + b"\n\n" + SECRET + b"\n")
    assert load_secret_values(path) == (SECRET,)
    monkeypatch.setenv("DATAOBS_SCAN_SECRETS_FILE", str(path))
    assert load_secret_values() == (SECRET,)
    monkeypatch.delenv("DATAOBS_SCAN_SECRETS_FILE")
    assert load_secret_values() == ()
