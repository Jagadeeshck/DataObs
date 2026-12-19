import importlib.util
import pathlib

_spec = importlib.util.spec_from_file_location(
    "openlineage_ingest_load", pathlib.Path(__file__).parents[2] / "scripts/performance/openlineage_ingest_load.py"
)
load = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(load)


def test_percentile():
    assert load.percentile([], 95) is None
    assert load.percentile([1.0], 95) == 1.0
    assert load.percentile(list(map(float, range(1, 101))), 95) == 95.0
    assert load.percentile([3.0, 1.0, 2.0], 50) == 2.0


def test_summarize_counts_timeouts():
    s = load.summarize([0.1, 0.2], timeouts=2)
    assert (s["count"], s["max"], s["timeouts"]) == (2, 0.2, 2)


def test_generator_is_deterministic_and_unique_runs():
    a = load.make_events(3, 5, "2026-01-01T00:00:00Z")
    assert a == load.make_events(3, 5, "2026-01-01T00:00:00Z")
    assert [e["eventType"] for e in a] == ["START", "COMPLETE"]
    assert a[0]["run"]["runId"] != load.make_events(4, 5, "2026-01-01T00:00:00Z")[0]["run"]["runId"]
    assert load.make_events(8, 5, "t")[0]["job"] == a[0]["job"]  # datasets repeat every `datasets` pairs


def test_expected_counts():
    assert load.expected_counts(10, 20) == {
        "raw_events": 20,
        "assets": 20,
        "columns": 60,
        "lineage_edges": 10,
        "column_edges": 20,
    }
    assert load.expected_counts(100, 20)["assets"] == 40


def test_secrets_not_in_output_config():
    import inspect

    assert '{"token", "es_password"}' in inspect.getsource(load.run_load)
