from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from src.quality import runner as runner_module
from src.quality.checks.base import BaseCheck, CheckResult
from src.quality.checks.in_memory_null_check import InMemoryNullCheck
from src.quality.checks.ml_anomaly_check import MLAnomalyCheck
from src.quality.checks.registry import CHECK_REGISTRY
from src.quality.runner import QualityRunner

SQL_TYPES = {"null_check", "row_count", "schema_change", "uniqueness", "value_range", "referential_integrity"}


class _SqlCheck(BaseCheck):
    check_type = "null_check"
    requires_connection = True

    def __init__(self) -> None:
        self.run_calls = 0

    def run(self, config: dict, connection: Any) -> CheckResult:
        self.run_calls += 1
        return self._pass(config["dataset"], "ok")


class _FailCheck(BaseCheck):
    check_type = "fail_check"

    def run(self, config: dict, connection: Any) -> CheckResult:
        return self._fail(config["dataset"], "bad", "high")


@pytest.fixture()
def harness(monkeypatch: pytest.MonkeyPatch) -> dict[str, MagicMock]:
    store = MagicMock()
    ingest = MagicMock(
        return_value={"finding": {"id": "f"}, "incident": {"id": "i"}, "ingestion": {"status": "created"}}
    )
    monkeypatch.setattr(runner_module, "ElasticsearchStore", MagicMock(return_value=store))
    monkeypatch.setattr(runner_module, "ElasticsearchIncidentRepository", MagicMock())
    monkeypatch.setattr(runner_module, "IncidentManagerService", MagicMock(return_value=MagicMock(ingest=ingest)))
    return {"store": store, "ingest": ingest}


def _execute(check: BaseCheck, connection: Any = None, **cfg: Any):
    return QualityRunner(MagicMock()).execute(
        check, {"dataset": "orders", **cfg}, connection, tenant_id="t1", environment="dev"
    )


def test_registry_marks_sql_checks_only() -> None:
    flagged = {name for name, cls in CHECK_REGISTRY.items() if cls.requires_connection}
    assert flagged == SQL_TYPES
    assert not InMemoryNullCheck.requires_connection


def test_sql_check_without_connection_is_not_configured(harness: dict[str, MagicMock]) -> None:
    check = _SqlCheck()
    execution = _execute(check)
    assert check.run_calls == 0
    assert execution.result.status == "NOT_CONFIGURED"
    assert execution.result.status not in {"ERROR", "FAIL", "PASS"}
    assert execution.result.metric_value is None
    assert "connection" in execution.result.details["reason"]
    assert execution.finding is None and execution.incident is None
    harness["ingest"].assert_not_called()
    doc = harness["store"].save_quality_result.call_args.args[0]
    assert doc["status"] == "NOT_CONFIGURED" and doc["environment"] == "dev"


def test_sql_check_with_connection_still_runs(harness: dict[str, MagicMock]) -> None:
    check = _SqlCheck()
    assert _execute(check, connection=object()).result.status == "PASS"
    assert check.run_calls == 1


def test_connection_free_checks_still_run_with_none(harness: dict[str, MagicMock]) -> None:
    rows = [{"c": None}]
    result = _execute(InMemoryNullCheck(), column="c", rows=rows, max_null_pct=0).result
    assert result.status == "FAIL"
    ml = _execute(MLAnomalyCheck(None)).result
    assert ml.status == "ERROR"  # ran (client missing), not short-circuited as NOT_CONFIGURED
    assert "Elasticsearch client" in ml.message


def test_fail_still_creates_finding_and_not_configured_does_not(harness: dict[str, MagicMock]) -> None:
    failed = _execute(_FailCheck())
    assert failed.finding == {"id": "f"} and failed.incident == {"id": "i"}
    harness["ingest"].assert_called_once()
    harness["ingest"].reset_mock()
    _execute(_SqlCheck())
    harness["ingest"].assert_not_called()


def test_not_configured_status_is_accepted_by_quality_mapping_and_schema() -> None:
    from src.api.app import QualityResultRequest
    from src.api.es_store import _quality_mapping

    assert _quality_mapping()["properties"]["status"] == {"type": "keyword"}
    assert QualityResultRequest(status="NOT_CONFIGURED").status == "NOT_CONFIGURED"
