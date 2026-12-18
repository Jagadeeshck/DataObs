from integrations.bigquery.authentication import _is_iam_audience as bq_ok
from integrations.gcp.authentication import _is_iam_audience as gcp_ok
from src.poc import datasets


def test_iam_audience_requires_exact_host():
    for check in (bq_ok, gcp_ok):
        assert check("//iam.googleapis.com/projects/1/locations/global/workloadIdentityPools/p/providers/x")
        assert not check("//iam.googleapis.com.evil.example/projects/1")
        assert not check("https://iam.googleapis.com/projects/1")
        assert not check("//evil.example/?//iam.googleapis.com/")
        assert not check(None)


def test_archived_url_rejected_by_host_only(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("network")

    monkeypatch.setattr(datasets.requests, "head", boom, raising=False)
    monkeypatch.setattr(datasets.requests, "get", boom, raising=False)
    assert datasets._url_is_reachable("https://webarchive.nationalarchives.gov.uk/x") is False
