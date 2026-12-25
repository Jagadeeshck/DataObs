"""Tag-path scripts (release.yml) against a TEST-ONLY dry_run=false authorization derived from the S5 artifacts.

The S5 authorization (run 49541644599) is a dry run and authorizes nothing. This module flips ``dry_run`` in memory to
prove that `verify_release_authorization.py` and `promote_images.py` accept a valid non-dry authorization for the exact
SHA and tag, and reject every wrong binding. No registry, secret or network is touched.
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import yaml

from scripts.release import verify_release_authorization as vra
from scripts.release.promote_images import PromotionError, promote

ROOT = Path(__file__).parents[2]
FIXTURE = ROOT / "tests/release/fixtures/s5_0eb9a727"
SHA = "0eb9a72744db43363db02e01e3878fd676cd326e"
REPO = "Jagadeeshck/DataObs"
AUTH_RUN = "49541644599"
TAG = "v1.0.0-rc.1"


def non_dry_fixture() -> dict:
    """TEST-ONLY: the real S5 dry-run authorization with dry_run flipped to false."""
    document = json.loads((FIXTURE / "dataobs-release-authorization.dry-run.json").read_text())
    assert document["dry_run"] is True  # the committed artifact is the real dry run
    platform = json.loads((FIXTURE / "supported-platform.json").read_text())
    # The real S5 authorization predates the chart binding; add the digest the S5 platform run staged.
    # The frozen S5 evidence records the terminal migration of that run; bind the test document to the current
    # registry terminal so the evidence files stay untouched when a forward migration is added.
    return {
        **document,
        "dry_run": False,
        "staged_chart": {"digest": platform["chart_digest"]},
        "terminal_migration": vra.terminal_migration(),
    }


def accept(document: dict, *, sha: str = SHA, tag: str = TAG, run_id: str = AUTH_RUN) -> None:
    vra.validate(document, repository=REPO, sha=sha, tag=tag, run_id=run_id)


@pytest.mark.parametrize("tag", ["v1.0.0-rc.1", "v1.0.0"])
def test_valid_non_dry_authorization_is_accepted_for_its_rc_and_ga_tag(tag: str) -> None:
    accept(non_dry_fixture(), tag=tag)
    assert vra.select({AUTH_RUN: non_dry_fixture()}, repository=REPO, sha=SHA, tag=tag) == AUTH_RUN


def test_real_dry_run_authorization_never_authorizes_a_tag() -> None:
    dry = json.loads((FIXTURE / "dataobs-release-authorization.dry-run.json").read_text())
    with pytest.raises(ValueError, match="dry_run must be false"):
        accept(dry)
    with pytest.raises(ValueError, match="exactly one"):
        vra.select({AUTH_RUN: dry}, repository=REPO, sha=SHA, tag=TAG)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"producer_sha": "b" * 40}, "producer_sha"),
        ({"repository": "someone/else"}, "repository"),
        ({"workflow_run_id": "1"}, "workflow_run_id"),
        ({"terminal_migration": "0001_other"}, "terminal_migration"),
        ({"security_gate": "INCOMPLETE"}, "security_gate"),
        ({"beta_certification": "FAIL"}, "beta_certification"),
        ({"release_authorized": False}, "release_authorized"),
        (
            {"capability_gate": {"release_decision": "assemble", "target_sha": "b" * 40, "capabilities": 18}},
            "capability",
        ),
        ({"supported_platform": ""}, "supported platform"),
        ({"staged_images": []}, "staged images"),
        ({"environment_class": "local_docker"}, "local"),
        ({"evidence_class": "local_docker"}, "local"),
        ({"non_evidence": True}, "local"),
    ],
)
def test_authorization_with_a_wrong_binding_is_rejected(change: dict, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        accept({**non_dry_fixture(), **change})


def test_wrong_sha_and_wrong_tag_are_rejected() -> None:
    with pytest.raises(ValueError, match="producer_sha"):
        accept(non_dry_fixture(), sha="c" * 40)
    for tag in ("v1.0.1", "v2.0.0", "v1.0.0-rc.2", "v1.0.0-beta.1", "1.0.0", "v1.0", "v1.0.0-rc.1+x"):
        with pytest.raises(ValueError):
            accept(non_dry_fixture(), tag=tag)


def test_one_authorization_rule_rejects_zero_and_two_qualifying_runs() -> None:
    good = non_dry_fixture()
    second = {**good, "workflow_run_id": "7"}
    with pytest.raises(ValueError, match="found 2"):
        vra.select({AUTH_RUN: good, "7": second}, repository=REPO, sha=SHA, tag=TAG)
    with pytest.raises(ValueError, match="found 0"):
        vra.select({}, repository=REPO, sha=SHA, tag=TAG)


def test_select_cli_reads_downloaded_artifact_layout(tmp_path: Path) -> None:
    run_dir = tmp_path / "authorization" / AUTH_RUN
    run_dir.mkdir(parents=True)
    (run_dir / vra.AUTHORIZATION_FILE).write_text(json.dumps(non_dry_fixture()))
    other = tmp_path / "authorization" / "7"
    other.mkdir()
    (other / vra.AUTHORIZATION_FILE).write_text(
        json.dumps(json.loads((FIXTURE / "dataobs-release-authorization.dry-run.json").read_text()))
    )
    done = subprocess.run(  # noqa: S603
        [
            sys.executable,
            str(ROOT / "scripts/release/verify_release_authorization.py"),
            "select",
            str(tmp_path / "authorization"),
            "--repository",
            REPO,
            "--sha",
            SHA,
            "--tag",
            TAG,
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == AUTH_RUN


class Registry:
    """Stateful in-memory cosign/imagetools stand-in keyed by the S5 staged digests."""

    def __init__(self, *, signed_as: dict | None = None, drift: set | None = None, unsigned: set | None = None):
        self.signed_as, self.drift, self.unsigned = signed_as or {}, drift or set(), unsigned or set()
        self.commands: list[list[str]] = []
        self.tags: dict[str, str] = {}
        self.staged = {i["component"]: i["digest"] for i in non_dry_fixture()["staged_images"]}
        self.chart = non_dry_fixture()["staged_chart"]["digest"]

    def writes(self) -> list[list[str]]:
        return [c for c in self.commands if c[:2] == ["cosign", "copy"] or c[3:4] == ["create"]]

    def __call__(self, cmd):
        cmd = list(cmd)
        self.commands.append(cmd)
        if cmd[:3] == ["git", "ls-remote", "--tags"]:
            return f"{'0' * 40}\trefs/tags/{TAG}\n"
        if cmd[:2] == ["helm", "pull"]:
            body = b"name: dataobs\nversion: 1.0.0\nappVersion: 1.0.0\n"  # staged chart carries the final metadata
            info = tarfile.TarInfo("dataobs/Chart.yaml")
            info.size = len(body)
            with tarfile.open(Path(cmd[cmd.index("--destination") + 1]) / "dataobs.tgz", "w:gz") as tar:
                tar.addfile(info, io.BytesIO(body))
            return ""
        if cmd[:2] == ["cosign", "verify"]:
            component = cmd[2].split("@")[0].split("/")[-1].removeprefix("dataobs-")
            if component in self.unsigned:
                raise subprocess.CalledProcessError(1, cmd)
            regexp = cmd[cmd.index("--certificate-identity-regexp") + 1]
            signer = f"https://github.com/{REPO}/.github/workflows/team-0-first-supported-platform-release-v1.yml@refs/heads/main"
            assert re.fullmatch(regexp, signer)
            assert not re.fullmatch(regexp, signer.replace("refs/heads/main", "refs/heads/feature"))
            digest = self.signed_as.get(component, cmd[2].split("@")[1])
            return json.dumps([{"critical": {"image": {"docker-manifest-digest": digest}}}])
        if cmd[:2] == ["cosign", "copy"]:
            return ""
        if cmd[3:4] == ["create"]:
            # Real buildx wraps a single source in a new manifest list unless --prefer-index=false is given.
            wrapped = "sha256:" + "e" * 64
            self.tags[cmd[cmd.index("--tag") + 1]] = cmd[-1].split("@")[1] if "--prefer-index=false" in cmd else wrapped
            return ""
        if cmd[3:4] == ["inspect"]:
            if cmd[4] not in self.tags:
                raise subprocess.CalledProcessError(1, cmd, stderr=f"ERROR: {cmd[4]}: not found")
            component = cmd[4].split(":")[0].split("/")[-1].removeprefix("dataobs-")
            return json.dumps("sha256:" + "f" * 64 if component in self.drift else self.tags[cmd[4]])
        raise AssertionError(cmd)


def do_promote(registry: Registry, document: dict | None = None, **kw):
    return promote(document or non_dry_fixture(), repository=REPO, sha=SHA, ref_name=TAG, run=registry, **kw)


def test_promotion_copies_exactly_the_s5_staged_digests() -> None:
    registry = Registry()
    results = do_promote(registry)
    assert {r["component"]: r["digest"] for r in results} == registry.staged
    assert len(registry.writes()) >= len(registry.staged)
    for r in results:
        assert r["tags"] == ["1.0.0-rc.1", f"sha-{SHA}"] and r["image"].startswith("ghcr.io/jagadeeshck/dataobs-")
    for command in registry.commands:
        if command[:2] == ["cosign", "copy"]:
            assert "/dataobs-staging/" in command[-2] and "@sha256:" in command[-2]


def test_digest_mismatch_unsigned_or_requested_drift_writes_nothing() -> None:
    other = "sha256:" + "e" * 64
    cases = [
        Registry(signed_as={"api": other}),
        Registry(unsigned={"console"}),
    ]
    for registry in cases:
        with pytest.raises(PromotionError):
            do_promote(registry)
        assert registry.writes() == []
    registry = Registry()
    with pytest.raises(PromotionError, match="not the authorized staged digest"):
        do_promote(registry, requested={**registry.staged, "api": other})
    assert registry.writes() == []
    # Drift after the copy is detected by re-resolving every destination tag.
    with pytest.raises(PromotionError, match="digest after copy differs"):
        do_promote(Registry(drift={"quality-worker"}))


def test_authorization_missing_a_component_or_with_a_foreign_one_cannot_be_promoted() -> None:
    for staged in (
        non_dry_fixture()["staged_images"][:-1],
        [*non_dry_fixture()["staged_images"], {"component": "scanner-worker", "digest": "sha256:" + "a" * 64}],
    ):
        registry = Registry()
        with pytest.raises(ValueError):
            do_promote(registry, {**non_dry_fixture(), "staged_images": staged})
        assert registry.writes() == []


def test_release_manifest_step_accepts_promotion_results_and_rejects_an_incomplete_inventory(tmp_path: Path) -> None:
    """Runs the literal `Generate machine-readable release manifest` step of release.yml against promoted results."""
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    step = next(
        s
        for s in workflow["jobs"]["release-manifest"]["steps"]
        if s.get("name") == "Generate machine-readable release manifest"
    )
    code = re.search(r"python3 - <<'PY'\n(.*?)\n\s*PY\s*$", step["run"], re.S).group(1)
    code = "\n".join(line[10:] if line.startswith(" " * 10) else line for line in code.splitlines())
    images = tmp_path / "release-images/release-image-promoted"
    chart: dict = {}
    for item in do_promote(Registry(), chart_result=chart):
        (images / item["component"]).mkdir(parents=True)
        (images / item["component"] / "image.json").write_text(json.dumps(item))
    (images / "chart.json").write_text(json.dumps(chart))
    out = tmp_path / "manifest.json"
    auth_file = tmp_path / "release-authorization/dataobs-release-authorization.json"
    auth_file.parent.mkdir(parents=True)
    authorization = {**non_dry_fixture(), "producer_sha": SHA}
    auth_file.write_text(json.dumps(authorization))
    code = (
        code.replace('"release-images/**/image.json"', repr(str(tmp_path / "release-images/**/image.json")))
        .replace('"release-images/**/chart.json"', repr(str(tmp_path / "release-images/**/chart.json")))
        .replace('"release-authorization/dataobs-release-authorization.json"', repr(str(auth_file)))
        .replace('open("dataobs-release-manifest.json", "w")', f"open({str(out)!r}, 'w')")
    )
    env = {**os.environ, "GITHUB_REF_NAME": TAG, "GITHUB_SHA": SHA, "AUTHORIZATION_RUN_ID": AUTH_RUN}

    def run_step():
        return subprocess.run(
            [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, check=False
        )  # noqa: S603

    done = run_step()
    assert done.returncode == 0, done.stderr
    manifest = json.loads(out.read_text())
    assert manifest["git_commit_sha"] == SHA and manifest["product_version"] == "1.0.0-rc.1"
    assert manifest["certification_workflow_runs"] == [AUTH_RUN] and len(manifest["component_images"]) == 5
    assert manifest["helm_chart"]["digest"] == non_dry_fixture()["staged_chart"]["digest"]
    # Truthful fields: derived from the validated authorization and the limitations document, never constants.
    assert manifest["security_release_status"] == "PASS"
    assert manifest["certification_artifacts"] == ["dataobs-release-authorization"]
    assert manifest["known_limitations_document"] == "docs/release/known-limitations.md"
    documented = [
        line[3:].strip()
        for line in (ROOT / "docs/release/known-limitations.md").read_text().splitlines()
        if line.startswith("## ")
    ]
    assert manifest["known_limitations"] == documented and documented
    for bad in ({"dry_run": True}, {"security_gate": "INCOMPLETE"}, {"producer_sha": "0" * 40}):
        auth_file.write_text(json.dumps({**authorization, **bad}))
        done = run_step()
        assert done.returncode != 0, bad
    auth_file.write_text(json.dumps(authorization))
    registry_digest = Registry().staged["api"]
    # Missing component: the step fails closed.
    (images / "api" / "image.json").unlink()
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, check=False
    )  # noqa: S603
    assert done.returncode != 0 and "every component exactly once" in done.stderr
    (images / "api").mkdir(exist_ok=True)
    (images / "api" / "image.json").write_text(json.dumps({"component": "api", "digest": registry_digest}))
    (images / "chart.json").unlink()
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, check=False
    )  # noqa: S603
    assert done.returncode != 0 and "exactly one promoted chart" in done.stderr
