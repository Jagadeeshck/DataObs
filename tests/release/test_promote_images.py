"""Promotion of staged signed digests: every ineligible digest is rejected before any registry write."""

import json
import re
import subprocess
from pathlib import Path

import pytest

from scripts.release.promote_images import (
    OIDC_ISSUER,
    PLATFORM_WORKFLOW,
    PromotionError,
    promote,
    release_tags,
    signer_identity_regexp,
)
from scripts.release.verify_release_authorization import COMPONENTS, staged_images_binding
from tests.release.test_unified_release_authority import CHART_DIGEST, SHA, STAGED, authorization

ROOT = Path(__file__).parents[2]
REPO = "Jagadeeshck/DataObs"
GOOD_SIGNER = f"https://github.com/{REPO}/{PLATFORM_WORKFLOW}@refs/heads/main"
WRITES = ("copy", "create")


WRAPPED = "sha256:" + "e" * 64


class FakeRegistry:
    """Records commands; behaves like cosign/imagetools against an in-memory registry."""

    def __init__(self, *, unsigned=(), signed_as=None, wrong_signer=(), drift_after_copy=(), signer=None, issuer=None):
        self.signer, self.issuer = signer or GOOD_SIGNER, issuer or OIDC_ISSUER
        self.commands = []
        self.unsigned, self.signed_as = set(unsigned), signed_as or {}
        self.wrong_signer, self.drift = set(wrong_signer), set(drift_after_copy)
        self.copied = {}

    def writes(self):
        return [
            c
            for c in self.commands
            if c[0] == "cosign" and c[1] == "copy" or c[:3] == ["docker", "buildx", "imagetools"] and c[3] == "create"
        ]

    def __call__(self, cmd):
        cmd = list(cmd)
        self.commands.append(cmd)
        if cmd[:2] == ["cosign", "verify"]:
            ref = cmd[2]
            component = ref.split("@")[0].split("/")[-1].removeprefix("dataobs-")
            digest = ref.split("@")[1]
            if component in self.unsigned:
                raise subprocess.CalledProcessError(1, cmd)
            regexp = cmd[cmd.index("--certificate-identity-regexp") + 1]
            issuer = cmd[cmd.index("--certificate-oidc-issuer") + 1]
            if component in self.wrong_signer or not re.fullmatch(regexp, self.signer) or issuer != self.issuer:
                raise subprocess.CalledProcessError(1, cmd)
            digest = self.signed_as.get(component, digest)
            return json.dumps([{"critical": {"image": {"docker-manifest-digest": digest}}}])
        if cmd[:2] == ["cosign", "copy"]:
            self.copied[cmd[3]] = cmd[2].split("@")[1]
            return ""
        if cmd[:4] == ["docker", "buildx", "imagetools", "create"]:
            # Real buildx wraps a single source in a new manifest list unless --prefer-index=false is given.
            self.copied[cmd[5]] = None if "--prefer-index=false" in cmd else WRAPPED
            return ""
        if cmd[:4] == ["docker", "buildx", "imagetools", "inspect"]:
            ref = cmd[4]
            component = ref.split(":")[0].split("/")[-1].removeprefix("dataobs-")
            digest = (
                CHART_DIGEST
                if component == "dataobs"
                else next(i["digest"] for i in STAGED if i["component"] == component)
            )
            if self.copied.get(ref) == WRAPPED:
                return json.dumps(WRAPPED)
            return json.dumps("sha256:" + "f" * 64 if component in self.drift else digest)
        raise AssertionError(cmd)


def _run(auth=None, fake=None, **kw):
    fake = fake or FakeRegistry()
    result = promote(auth or authorization(), repository=REPO, sha=SHA, ref_name="v1.0.0", run=fake, **kw)
    return result, fake


def test_authorized_digests_are_verified_then_copied_and_reverified():
    result, fake = _run()
    assert [r["digest"] for r in result] == [i["digest"] for i in STAGED]
    first_write = next(i for i, c in enumerate(fake.commands) if c[1] in WRITES)
    assert (
        all(c[:2] == ["cosign", "verify"] for c in fake.commands[:first_write]) and first_write == len(COMPONENTS) + 1
    )  # images and the chart are all verified first
    assert not any("build" == c[1] or c[:3] == ["docker", "buildx", "build"] for c in fake.commands)
    assert result[0]["tags"] == ["1.0.0", "1.0", "1", f"sha-{SHA}"]


@pytest.mark.parametrize(
    "fake",
    [
        FakeRegistry(unsigned=["console"]),  # unsigned digest
        FakeRegistry(signed_as={"api": "sha256:" + "e" * 64}),  # rebuilt: signature covers another digest
        FakeRegistry(wrong_signer=["pathway-worker"]),  # signer identity/issuer mismatch
    ],
    ids=["unsigned", "rebuilt", "wrong-signer"],
)
def test_unsigned_rebuilt_or_wrong_signer_digest_rejected_before_any_write(fake):
    with pytest.raises(PromotionError):
        _run(fake=fake)
    assert fake.writes() == []


def test_digest_not_in_authorization_rejected_before_any_registry_call():
    requested = {i["component"]: i["digest"] for i in STAGED}
    requested["api"] = "sha256:" + "9" * 64
    fake = FakeRegistry()
    with pytest.raises(PromotionError, match="authorized"):
        _run(fake=fake, requested=requested)
    assert fake.commands == []


@pytest.mark.parametrize("drop", [0, 2, len(COMPONENTS) - 1])
def test_missing_component_rejected_before_any_registry_call(drop):
    auth = authorization(staged_images=[i for n, i in enumerate(STAGED) if n != drop])
    fake = FakeRegistry()
    with pytest.raises(ValueError, match="missing components"):
        _run(auth=auth, fake=fake)
    assert fake.commands == []
    requested = {i["component"]: i["digest"] for i in STAGED}
    del requested["console"]
    with pytest.raises(PromotionError, match="requested components"):
        _run(fake=fake, requested=requested)
    assert fake.commands == []


@pytest.mark.parametrize(
    "images",
    [
        None,
        "x",
        [*STAGED, {"component": "extra", "digest": STAGED[0]["digest"]}],
        [*STAGED, STAGED[0]],
        [{**STAGED[0], "digest": "sha256:short"}, *STAGED[1:]],
        [{**STAGED[0], "digest": "latest"}, *STAGED[1:]],
        [{"component": "api"}, *STAGED[1:]],
    ],
)
def test_malformed_staged_images_never_bind(images):
    with pytest.raises(ValueError):
        staged_images_binding(images)


def _chart_cmds(fake, name):
    return [c for c in fake.commands if c[:2] == name and "charts/dataobs" in " ".join(c)]


def test_staged_chart_is_verified_then_copied_by_digest_and_reverified():
    chart = {}
    _, fake = _run(chart_result=chart)
    staged = f"ghcr.io/jagadeeshck/dataobs-staging/charts/dataobs@{CHART_DIGEST}"
    assert fake.copied["ghcr.io/jagadeeshck/charts/dataobs:1.0.0"] == CHART_DIGEST
    assert any(c[:3] == ["cosign", "verify", staged] for c in fake.commands)
    assert any(
        c[:3] == ["cosign", "verify", f"ghcr.io/jagadeeshck/charts/dataobs@{CHART_DIGEST}"] for c in fake.commands
    )
    assert chart == {
        "component": "chart",
        "image": "ghcr.io/jagadeeshck/charts/dataobs",
        "digest": CHART_DIGEST,
        "tags": ["1.0.0", "1.0", "1", f"sha-{SHA}"],
    }
    assert not any("helm" in c[0] for c in fake.commands)  # no repackage or push


@pytest.mark.parametrize(
    "fake",
    [
        FakeRegistry(unsigned=["dataobs"]),
        FakeRegistry(signed_as={"dataobs": "sha256:" + "e" * 64}),
        FakeRegistry(wrong_signer=["dataobs"]),
    ],
    ids=["chart-unsigned", "chart-digest-mismatch", "chart-wrong-signer"],
)
def test_chart_unsigned_mismatched_or_wrong_signer_writes_nothing(fake):
    with pytest.raises(PromotionError):
        _run(fake=fake)
    assert fake.writes() == []


def test_chart_drift_after_copy_is_detected():
    with pytest.raises(PromotionError, match="after copy"):
        _run(fake=FakeRegistry(drift_after_copy=["dataobs"]))


@pytest.mark.parametrize(
    "chart", [None, "", {}, {"digest": "latest"}, {"digest": "sha256:short"}, {"digest": CHART_DIGEST, "x": 1}, 7]
)
def test_authorization_with_missing_or_malformed_chart_is_rejected_before_any_registry_call(chart):
    from scripts.release.verify_release_authorization import validate

    doc = authorization(staged_chart=chart)
    fake = FakeRegistry()
    with pytest.raises(ValueError):
        _run(auth=doc, fake=fake)
    assert fake.commands == []
    with pytest.raises(ValueError, match="staged chart"):
        validate(doc, repository=REPO, sha=SHA, tag="v0.2.0", run_id="42")


def test_authorization_without_chart_key_is_rejected():
    from scripts.release.verify_release_authorization import validate

    doc = authorization()
    del doc["staged_chart"]
    with pytest.raises(ValueError, match="staged chart"):
        validate(doc, repository=REPO, sha=SHA, tag="v0.2.0", run_id="42")


def test_authorization_without_staged_images_is_rejected():
    from scripts.release.verify_release_authorization import validate

    doc = authorization()
    del doc["staged_images"]
    with pytest.raises(ValueError, match="staged images"):
        validate(doc, repository=REPO, sha=SHA, tag="v0.2.0", run_id="42")


def test_digest_drift_after_copy_is_detected():
    with pytest.raises(PromotionError, match="after copy"):
        _run(fake=FakeRegistry(drift_after_copy=["api"]))


def test_prerelease_tags_do_not_move_floating_tags():
    assert release_tags("v1.0.0-rc.1", SHA) == ["1.0.0-rc.1", f"sha-{SHA}"]
    with pytest.raises(PromotionError):
        release_tags("latest", SHA)


def test_release_workflow_promotes_and_never_builds():
    text = (ROOT / ".github/workflows/release.yml").read_text()
    for banned in ("build-push-action", "docker build", "buildx build", "build-scan-push", "docker push"):
        assert banned not in text
    assert "promote_images.py" in text and "sigstore/cosign-installer" in text
    assert (
        text.index("Validate immutable authorization")
        < text.index("docker/login-action")
        < text.index("promote_images.py")
    )
    assert "needs: [certification-gate, promote]" in text


def test_candidate_records_staged_images_from_platform_evidence():
    text = (ROOT / ".github/workflows/beta-1-release-candidate.yml").read_text()
    assert "staged_images_binding(platform.get('images'))" in text and "'staged_images':staged" in text
    assert "staged_chart_binding(platform.get('chart_digest'))" in text and "'staged_chart':staged_chart" in text
    assert text.index("staged_images_binding(platform") < text.index("release_authorized':True")


def test_copy_without_secrets_in_source():
    source = (ROOT / "scripts/release/promote_images.py").read_text()
    assert "password" not in source.lower() and "secrets." not in source and "GH_TOKEN" not in source


@pytest.mark.parametrize(
    "kwargs",
    [
        {"signer": f"https://github.com/{REPO}/{PLATFORM_WORKFLOW}@refs/heads/team-0/feature"},
        {"signer": f"https://github.com/{REPO}/{PLATFORM_WORKFLOW}@refs/tags/v1.0.0"},
        {"signer": f"https://github.com/{REPO}/{PLATFORM_WORKFLOW}@refs/heads/main-evil"},
        {"signer": f"https://github.com/{REPO}/.github/workflows/other.yml@refs/heads/main"},
        {"signer": f"https://github.com/{REPO}/{PLATFORM_WORKFLOW}x@refs/heads/main"},
        {"signer": f"https://github.com/{REPO}/sub/{PLATFORM_WORKFLOW}@refs/heads/main"},
        {"signer": f"https://github.com/other/{REPO}/{PLATFORM_WORKFLOW}@refs/heads/main"},
        {"issuer": "https://issuer.example.com"},
    ],
    ids=[
        "feature-branch",
        "tag",
        "branch-suffix",
        "other-workflow",
        "path-suffix",
        "path-prefix",
        "other-repo",
        "issuer",
    ],
)
def test_signer_identity_pinned_to_platform_workflow_on_main(kwargs):
    fake = FakeRegistry(**kwargs)
    with pytest.raises(PromotionError):
        _run(fake=fake)
    assert fake.writes() == []


def test_signer_regexp_is_anchored_and_main_only():
    regexp = signer_identity_regexp(REPO)
    assert regexp.startswith("^") and regexp.endswith("refs/heads/main$")
    assert "tags" not in regexp and "(heads" not in regexp


def test_additional_tags_preserve_the_authorized_digest():
    """Regression for release run 49659266386: buildx must carbon-copy, never wrap, the signed manifest."""
    _, fake = _run()
    creates = [c for c in fake.commands if c[:4] == ["docker", "buildx", "imagetools", "create"]]
    assert creates
    assert all("--prefer-index=false" in c for c in creates)
