from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from scripts.platform_certification import render
from scripts.release import upgrade_source as us

ROOT = Path(__file__).resolve().parents[2]
PINNED = ROOT / "docs/release/upgrade-sources/v1.0.0.json"


def _pinned() -> dict:
    return json.loads(PINNED.read_text())


def _manifest(source: dict) -> dict:
    return {
        "product_version": source["version"],
        "git_commit_sha": source["source_commit"],
        "component_images": [
            {"component": i["component"], "image": i["image"], "digest": i["digest"]} for i in source["images"]
        ],
        "helm_chart": {"image": source["chart"]["repository"], "digest": source["chart"]["digest"]},
    }


def test_pinned_file_loads():
    source = us.load(PINNED)
    assert source["version"] == "1.0.0" and source["release_tag"] == "v1.0.0"
    assert source["source_commit"] == "d3e7ed4935b549e91957e793ca776e059bbc1f60"


def test_v1_0_1_pin_loads_with_its_candidate_chart_metadata():
    source = us.load(ROOT / "docs/release/upgrade-sources/v1.0.1.json")
    assert source["version"] == "1.0.1" and source["source_commit"] == "57252e5d0a291d501a890c856bbb72985b88d08e"
    assert source["chart"]["package_version"] == "1.0.1-rc.1-run50133773192"
    assert source["chart"]["package_app_version"] == "1.0.1-rc.1"


def test_v1_0_2_pin_loads_with_its_final_chart_metadata():
    source = us.load(ROOT / "docs/release/upgrade-sources/v1.0.2.json")
    assert source["version"] == "1.0.2" and source["source_commit"] == "5cf59e95c5b788d1627c79791ada6da46af35258"
    assert source["chart"]["package_version"] == "1.0.2" and source["chart"]["package_app_version"] == "1.0.2"
    assert {i["tag"] for i in source["images"]} == {"1.0.2"}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s.update(extra=1),
        lambda s: s.update(version="1.0"),
        lambda s: s.update(release_tag="v9.9.9"),
        lambda s: s.update(source_commit="abc"),
        lambda s: s.update(release_manifest_asset_sha256="zz"),
        lambda s: s["images"].pop(),
        lambda s: s["images"].append(copy.deepcopy(s["images"][0])),
        lambda s: s["images"][0].update(digest="sha256:abc"),
        lambda s: s["images"][0].update(image="docker.io/evil/dataobs-api"),
        lambda s: s["images"][0].update(tag="latest"),
        lambda s: s["chart"].update(digest="nope"),
        lambda s: s["chart"].update(repository="ghcr.io/other/chart"),
        lambda s: s["chart"].update(version="2.0.0"),
    ],
)
def test_malformed_source_is_rejected(mutate):
    source = _pinned()
    mutate(source)
    with pytest.raises(us.SourceError):
        us.validate(source)


def test_conversion_feeds_render_overlay_digest_pinned():
    chain = us.to_supply_chain(us.load(PINNED))
    overlay = render.render_overlay(chain, elasticsearch_ip="172.18.0.10", keycloak_ip="172.18.0.11", tag="1.0.0")
    api = overlay["api"]["image"]
    assert api["tag"] == "1.0.0" and api["digest"].startswith("sha256:")
    assert overlay["global"]["imageRegistry"] == "ghcr.io"


def test_release_asset_check(tmp_path):
    source = _pinned()
    asset = tmp_path / "m.json"
    asset.write_text(json.dumps(_manifest(source)))
    # a self-consistent asset still fails when its sha256 is not the pinned one
    assert "release asset sha256 differs from the pinned value" in us.check_release_asset(source, asset)
    source["release_manifest_asset_sha256"] = hashlib.sha256(asset.read_bytes()).hexdigest()
    assert us.check_release_asset(source, asset) == []
    tampered = _manifest(source)
    tampered["component_images"][0]["digest"] = "sha256:" + "0" * 64
    asset.write_text(json.dumps(tampered))
    errors = us.check_release_asset(source, asset)
    assert any("differs" in e for e in errors)


def test_cli_rejects_mismatch(tmp_path):
    asset = tmp_path / "m.json"
    asset.write_text("{}")
    assert us.main(["check-release-asset", "--manifest", str(asset)]) == 1
    assert us.main(["load"]) == 0


def test_verify_registry_detects_moved_tag_and_bad_signature():
    source = _pinned()
    pinned = {f"{i['image']}:1.0.0": i["digest"] for i in source["images"]}
    pinned[f"{source['chart']['repository']}:1.0.0"] = source["chart"]["digest"]
    calls: list[list[str]] = []

    def runner(moved: str | None = None, unsigned: bool = False):
        def run(cmd):
            calls.append(list(cmd))
            if cmd[0] == "docker":
                ref = cmd[4]
                return json.dumps("sha256:" + "1" * 64 if ref == moved else pinned[ref]) + "\n"
            ref_digest = cmd[2].split("@", 1)[1]
            if unsigned:
                import subprocess

                raise subprocess.CalledProcessError(1, cmd)
            return json.dumps([{"critical": {"image": {"docker-manifest-digest": ref_digest}}}])

        return run

    assert us.verify_registry(source, "Jagadeeshck/DataObs", signatures=True, run=runner()) == []
    cosign = [c for c in calls if c[0] == "cosign"]
    assert len(cosign) == 6 and all("platform" in " ".join(c) and "refs/heads/main" in " ".join(c) for c in cosign)
    moved = f"{source['images'][0]['image']}:1.0.0"
    assert any(
        "resolves to" in e
        for e in us.verify_registry(source, "Jagadeeshck/DataObs", signatures=False, run=runner(moved=moved))
    )
    assert any(
        "signature" in e
        for e in us.verify_registry(source, "Jagadeeshck/DataObs", signatures=True, run=runner(unsigned=True))
    )
