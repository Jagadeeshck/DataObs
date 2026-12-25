from pathlib import Path

import yaml

from scripts.demo.faults.injectors import REGISTRY
from scripts.demo.verify.signals import ledger_states, load_matrix

ROOT = Path(__file__).parents[2]
SIGNAL_IDS = {f"P{i:02d}" for i in range(1, 17)} | {
    "K01",
    "K02",
    "K03",
    "K04",
    "K05",
    "E01",
    "E02",
    "E03",
    "E04",
    "E05",
    "D01",
    "D02",
    "D03",
    "D04",
    "D05",
    "S01",
    "S02",
    "S03",
    "R01",
}
FAULT_IDS = {f"F{i:02d}" for i in range(1, 14)}


def test_matrix_has_exactly_the_planned_ids():
    m = load_matrix()
    ids = [s["id"] for s in m["signals"]]
    assert len(ids) == len(set(ids)) and set(ids) == SIGNAL_IDS
    assert {f["id"] for f in m["faults"]} == FAULT_IDS and set(m["fault_order"]) == FAULT_IDS
    assert m["fault_order"][0] == "F13" and m["fault_order"][-1] == "F11"


def test_matrix_references_known_ledger_ids_faults_and_signals():
    m, states = load_matrix(), ledger_states()
    for s in m["signals"]:
        assert set(s["ledger_ids"]) <= set(states), s["id"]
        assert s["owner_team"] and s["entity_terms"]
    for f in m["faults"]:
        assert f["id"] in REGISTRY and f["detect"]
        assert set(f["signal_ids"]) <= SIGNAL_IDS


def test_expected_gaps_are_the_unsupported_surfaces():
    m = load_matrix()
    flagged = {s["id"] for s in m["signals"] if s["unsupported_per_ledger"]}
    assert flagged == {"K04", "K05", "D01", "D02", "D03", "D04", "D05"}


def test_compose_model():
    text = (ROOT / "docker-compose.demo-pipeline.yml").read_text()
    c = yaml.safe_load(text)
    svc = c["services"]
    assert c["name"] == "dataobs-demo"
    assert {"kafka-1", "kafka-2", "kafka-3"} <= set(svc)
    assert "latest" not in text.replace("x-", "").lower().replace(":local", "")
    assert svc["elasticsearch"]["image"].endswith("${ELASTICSEARCH_VERSION:-9.5.7}")
    for name in ("scanner-worker", "monitor-runtime"):
        assert name not in svc  # unsupported per known-limitations
    for name in (
        "api",
        "api-northstar",
        "api-staging",
        "command-center-projector",
        "kafka-observer",
        "pathway-worker",
        "quality-worker",
        "seed",
        "ingest",
        "enrich",
        "generator",
    ):
        assert "no-new-privileges:true" in svc[name]["security_opt"], name
        assert svc[name].get("read_only") is True, name
    assert svc["api-northstar"]["profiles"] == ["full"] and svc["decoy"]["profiles"] == ["full"]
    assert svc["api-northstar"]["environment"]["DATAOBS_DEVELOPMENT_TENANT_ID"] == "northstar"
    assert svc["api"]["environment"]["DATAOBS_DEVELOPMENT_TENANT_ID"] == "acme-retail"


def test_compose_has_no_literal_secrets_and_ports_are_loopback():
    c = yaml.safe_load((ROOT / "docker-compose.demo-pipeline.yml").read_text())
    for name, s in c["services"].items():
        for port in s.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), (name, port)
        env = s.get("environment") or {}
        for key, value in (env.items() if isinstance(env, dict) else []):
            if any(w in key.upper() for w in ("PASSWORD", "TOKEN")):
                assert str(value).startswith("${"), (name, key)


def test_core_profile_budget():
    c = yaml.safe_load((ROOT / "docker-compose.demo-pipeline.yml").read_text())
    core = [n for n, s in c["services"].items() if "core" in s.get("profiles", [])]
    assert len(core) <= 20
    assert "api-northstar" not in core and "decoy" not in core


def test_every_signal_names_metric_fields_and_every_fault_names_signal_fields():
    m = load_matrix()
    assert all(s["metric_fields"] for s in m["signals"])
    assert all(
        r["field"] and r["direction"] in ("up", "down", "change", "to") for f in m["faults"] for r in f["detect"]
    )
