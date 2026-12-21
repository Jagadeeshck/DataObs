from __future__ import annotations

from datetime import datetime, timezone

import pytest

from scripts.release import cleanup_staging_versions as cs

TAG = "run-77-1"
START = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
DIGEST = "sha256:" + "b" * 64
AFTER = "2026-12-12T10:05:00Z"
BEFORE = "2026-11-01T09:00:00Z"


def ver(vid, *, name=DIGEST, tags=(TAG,), created=AFTER):
    return {"id": vid, "name": name, "created_at": created, "metadata": {"container": {"tags": list(tags)}}}


class FakeApi:
    def __init__(self, versions, fail_list=(), fail_delete=()):
        self.versions, self.fail_list, self.fail_delete = versions, set(fail_list), set(fail_delete)
        self.deleted: list[str] = []

    def __call__(self, method, path):
        if method == "GET":
            if any(f in path for f in self.fail_list):
                raise cs.ApiError("boom")
            return self.versions
        if any(path.endswith(f"/{i}") for i in self.fail_delete):
            raise cs.ApiError("HTTP 400 Publicly visible package versions with more than 5000 downloads")
        self.deleted.append(path)
        return None


def run(api, packages=("api",)):
    logs: list[str] = []
    out = cs.cleanup(api, "o", packages, TAG, {DIGEST}, START, log=logs.append)
    return out, logs


def test_run_owned_version_is_deleted():
    api = FakeApi([ver(1)])
    (deleted, errors), _ = run(api)
    assert deleted == ["api/1"] and errors == 0
    assert api.deleted == ["/users/o/packages/container/dataobs-staging%2Fapi/versions/1"]


@pytest.mark.parametrize(
    "version,reason",
    [
        (ver(2, tags=("latest",)), "does not carry"),
        (ver(3, tags=()), "does not carry"),
        (ver(4, tags=(TAG, "v1.0.0")), "other tags"),
        (ver(5, created=BEFORE), "before run start"),
        (ver(6, name="sha256:" + "c" * 64), "digest is not"),
        (ver(7, created=None), "created_at missing"),
        (ver(8, created="garbage"), "unparsable"),
    ],
)
def test_non_qualifying_versions_are_skipped_with_reason(version, reason):
    api = FakeApi([version])
    (deleted, errors), logs = run(api)
    assert deleted == [] and errors == 0 and api.deleted == []
    assert any(reason in line for line in logs)


def test_staged_chart_tagged_with_its_version_and_run_tag_is_never_deleted():
    api = FakeApi([ver(10, tags=("1.0.2", TAG))])
    (deleted, errors), logs = run(api, packages=("charts%2Fdataobs",))
    assert deleted == [] and errors == 0 and api.deleted == []
    assert any("other tags" in line for line in logs)


def test_same_digest_older_published_version_is_never_deleted():
    api = FakeApi([ver(9, tags=("1.0.0", "latest"), created=BEFORE), ver(1)])
    (deleted, _), _ = run(api)
    assert deleted == ["api/1"]


def test_delete_error_is_reported_and_other_versions_untouched():
    api = FakeApi([ver(1), ver(2, tags=("latest",)), ver(3)], fail_delete=(1,))
    (deleted, errors), logs = run(api)
    assert errors == 1 and deleted == ["api/3"] and len(api.deleted) == 1
    assert any("::error::" in line and "1" in line for line in logs)


def test_list_error_is_reported_and_deletes_nothing_for_that_package():
    api = FakeApi([ver(1)], fail_list=("dataobs-staging%2Fapi",))
    (deleted, errors), logs = run(api, packages=("api",))
    assert deleted == [] and errors == 1 and api.deleted == []
    assert any("::error::" in line for line in logs)


def test_empty_run_tag_is_rejected():
    with pytest.raises(ValueError):
        cs.cleanup(FakeApi([]), "o", ("api",), "", {DIGEST}, START)


def test_main_deletes_nothing_without_run_digests(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "gh_api", lambda *a: pytest.fail("no API call expected"))
    args = ["--owner", "O", "--run-tag", TAG, "--run-start", "2026-12-12T10:00:00Z"]
    assert cs.main(args + ["--supply-chain", str(tmp_path / "missing.json")]) == 0


def test_main_returns_nonzero_on_api_error(tmp_path, monkeypatch):
    path = tmp_path / "sc.json"
    path.write_text('{"components": [{"digest": "%s"}], "chart": {"digest": "%s"}}' % (DIGEST, DIGEST))

    def failing(method, p):
        raise cs.ApiError("down")

    monkeypatch.setattr(cs, "gh_api", failing)
    args = ["--owner", "O", "--run-tag", TAG, "--run-start", "2026-12-12T10:00:00Z", "--supply-chain", str(path)]
    assert cs.main(args) == 1
