"""Promotion of staged signed digests: every ineligible digest is rejected before any registry write."""

import io
import json
import re
import subprocess
import tarfile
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
    """Stateful in-memory registry behaving like cosign/imagetools: tags resolve only after they are written."""

    def __init__(
        self,
        *,
        unsigned=(),
        signed_as=None,
        wrong_signer=(),
        drift_after_copy=(),
        signer=None,
        issuer=None,
        existing=None,
        fail_writes=None,
        git_tags=("v1.0.0",),
        chart_meta=None,
    ):
        self.signer, self.issuer = signer or GOOD_SIGNER, issuer or OIDC_ISSUER
        self.commands = []
        self.unsigned, self.signed_as = set(unsigned), signed_as or {}
        self.wrong_signer, self.drift = set(wrong_signer), set(drift_after_copy)
        self.copied = dict(existing or {})  # destination ref -> digest
        self.fail_writes = dict(fail_writes or {})  # substring of command -> remaining failures
        self.git_tags = list(git_tags)
        self.chart_meta = chart_meta or {"version": "1.0.0", "appVersion": "1.0.0"}

    def writes(self):
        return [
            c
            for c in self.commands
            if c[0] == "cosign" and c[1] == "copy" or c[:3] == ["docker", "buildx", "imagetools"] and c[3] == "create"
        ]

    def _maybe_fail(self, cmd):
        joined = " ".join(cmd)
        for needle, remaining in self.fail_writes.items():
            if needle in joined and remaining > 0:
                self.fail_writes[needle] = remaining - 1
                raise subprocess.CalledProcessError(1, cmd, stderr="denied: transient registry error")

    def __call__(self, cmd):
        cmd = list(cmd)
        self.commands.append(cmd)
        if cmd[:3] == ["git", "ls-remote", "--tags"]:
            return "".join(f"{'0' * 40}\trefs/tags/{t}\n" for t in self.git_tags)
        if cmd[:2] == ["helm", "pull"]:
            assert cmd[2].startswith("oci://") and "@sha256:" in cmd[2]  # by digest, never by tag
            body = "".join(f"{k}: {v}\n" for k, v in {"name": "dataobs", **self.chart_meta}.items()).encode()
            info = tarfile.TarInfo("dataobs/Chart.yaml")
            info.size = len(body)
            with tarfile.open(Path(cmd[cmd.index("--destination") + 1]) / "dataobs.tgz", "w:gz") as tar:
                tar.addfile(info, io.BytesIO(body))
            return ""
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
            self._maybe_fail(cmd)
            assert "--only=sig,att" in cmd and "-f" not in cmd and "--force" not in cmd
            source, destination = cmd[-2], cmd[-1]
            assert ":" not in destination.split("/")[-1]  # repository only: cosign never writes a release tag
            self.copied[f"{destination}:sha256-{source.split('@sha256:')[1]}"] = source.split("@")[1]
            return ""
        if cmd[:4] == ["docker", "buildx", "imagetools", "create"]:
            self._maybe_fail(cmd)
            target = cmd[cmd.index("--tag") + 1]
            # Real buildx wraps a single source in a new manifest list unless --prefer-index=false is given.
            self.copied[target] = cmd[-1].split("@")[1] if "--prefer-index=false" in cmd else WRAPPED
            return ""
        if cmd[:4] == ["docker", "buildx", "imagetools", "inspect"]:
            ref = cmd[4]
            if ref not in self.copied:
                raise subprocess.CalledProcessError(1, cmd, stderr=f"ERROR: {ref}: not found")
            component = ref.split(":")[0].split("/")[-1].removeprefix("dataobs-")
            return json.dumps("sha256:" + "f" * 64 if component in self.drift else self.copied[ref])
        raise AssertionError(cmd)


def _run(auth=None, fake=None, **kw):
    fake = fake or FakeRegistry()
    kw.setdefault("sleep", lambda _seconds: None)
    result = promote(auth or authorization(), repository=REPO, sha=SHA, ref_name="v1.0.0", run=fake, **kw)
    return result, fake


def test_authorized_digests_are_verified_then_copied_and_reverified():
    result, fake = _run()
    assert [r["digest"] for r in result] == [i["digest"] for i in STAGED]
    first_write = next(i for i, c in enumerate(fake.commands) if c[1] in WRITES or c[3:4] == ["create"])
    before = fake.commands[:first_write]
    verifies = [c for c in before if c[:2] == ["cosign", "verify"]]
    assert len(verifies) == len(COMPONENTS) + 1  # images and the chart are all verified first
    assert all(
        c[:2] in (["cosign", "verify"], ["helm", "pull"])
        or c[3:4] == ["inspect"]
        or c[:3] == ["git", "ls-remote", "--tags"]
        for c in before
    )  # then read-only release-tag and destination-tag checks
    assert not any("build" == c[1] or c[:3] == ["docker", "buildx", "build"] for c in fake.commands)
    assert result[0]["tags"] == ["1.0.0", "1.0", "1", f"sha-{SHA}"]


@pytest.mark.parametrize(
    "meta",
    [
        {"version": "1.0.0-rc.1-run9", "appVersion": "1.0.0-rc.1"},
        {"version": "1.0.0", "appVersion": "1.0.0-rc.1"},
        {"version": "1.0.1", "appVersion": "1.0.1"},
    ],
    ids=["candidate-run", "candidate-app", "other-release"],
)
def test_staged_chart_without_final_metadata_is_refused_before_any_write(meta):
    fake = FakeRegistry(chart_meta=meta)
    with pytest.raises(PromotionError, match="final-release metadata"):
        _run(fake=fake)
    assert fake.writes() == []


def test_prerelease_tag_expects_the_core_version_in_the_chart():
    fake = FakeRegistry(chart_meta={"version": "1.0.2", "appVersion": "1.0.2"}, git_tags=())
    promote(authorization(), repository=REPO, sha=SHA, ref_name="v1.0.2-rc.1", run=fake, sleep=lambda _s: None)
    assert fake.writes()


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
    assert not any(c[0] == "helm" and c[1] != "pull" for c in fake.commands)  # read-only pull; no repackage or push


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


TAGS = ["1.0.0", "1.0", "1", f"sha-{SHA}"]


def _dest(component):
    return "ghcr.io/jagadeeshck/charts/dataobs" if component == "chart" else f"ghcr.io/jagadeeshck/dataobs-{component}"


def test_first_write_into_each_repository_is_one_carbon_copy_manifest_push():
    """Regression for release run 49801157270: the package is created by one push, never by parallel cosign pushes."""
    _, fake = _run()
    for component in [*COMPONENTS, "chart"]:
        dest = _dest(component)
        writes = [c for c in fake.writes() if any(a == dest or a.startswith(dest + ":") for a in c)]
        assert writes[0][:4] == ["docker", "buildx", "imagetools", "create"]
        assert writes[0][writes[0].index("--tag") + 1] == f"{dest}:1.0.0"
        assert writes[1][:3] == ["cosign", "copy", "--only=sig,att"] and writes[1][-1] == dest
        assert all(fake.copied[f"{dest}:{tag}"] for tag in TAGS)


def test_promotion_is_idempotent_on_rerun():
    first, fake = _run()
    creates = len([c for c in fake.writes() if c[3:4] == ["create"]])
    second, _ = _run(fake=fake)
    assert first == second
    assert len([c for c in fake.writes() if c[3:4] == ["create"]]) == creates  # nothing re-tagged


def test_partial_previous_attempt_is_completed_without_overwrite():
    api = next(i["digest"] for i in STAGED if i["component"] == "api")
    fake = FakeRegistry(existing={f"{_dest('api')}:1.0.0": api})
    _run(fake=fake)
    assert not any(c[3:4] == ["create"] and c[c.index("--tag") + 1] == f"{_dest('api')}:1.0.0" for c in fake.writes())
    assert all(fake.copied[f"{_dest('api')}:{tag}"] == api for tag in TAGS)


@pytest.mark.parametrize("component", ["api", "chart"])
@pytest.mark.parametrize("tag", ["1.0.0", f"sha-{SHA}"])
def test_tag_published_with_another_digest_stops_before_any_write(component, tag):
    """Immutable tags (X.Y.Z, sha-*) are never overwritten; floating tags are covered by the forward-move tests."""
    fake = FakeRegistry(existing={f"{_dest(component)}:{tag}": "sha256:" + "d" * 64})
    with pytest.raises(PromotionError, match="refusing to overwrite"):
        _run(fake=fake)
    assert fake.writes() == []


def test_transient_write_failures_are_retried():
    fake = FakeRegistry(fail_writes={"cosign copy --only=sig,att": 2, "dataobs-console:1.0.0": 1})
    sleeps = []
    _run(fake=fake, sleep=sleeps.append)
    assert len(sleeps) == 3


def test_persistent_write_failure_reports_stderr():
    fake = FakeRegistry(fail_writes={"dataobs-quality-worker:1.0.0": 5})
    with pytest.raises(PromotionError, match="after 3 attempts.*denied: transient registry error"):
        _run(fake=fake)


def test_unexpected_inspect_error_is_not_treated_as_missing():
    class Broken(FakeRegistry):
        def __call__(self, cmd):
            if list(cmd)[3:4] == ["inspect"]:
                self.commands.append(list(cmd))
                raise subprocess.CalledProcessError(1, cmd, stderr="connection reset by peer")
            return super().__call__(cmd)

    fake = Broken()
    with pytest.raises(PromotionError, match="cannot resolve"):
        _run(fake=fake)
    assert fake.writes() == []


def _run_as(ref_name, fake):
    core = ref_name.removeprefix("v").split("-")[0]
    fake.chart_meta = {"version": core, "appVersion": core}  # the staged chart carries the final X.Y.Z
    return promote(authorization(), repository=REPO, sha=SHA, ref_name=ref_name, run=fake, sleep=lambda _s: None)


OLD = "sha256:" + "a" * 64


def _published(series_digest, *tags):
    return {f"{_dest(c)}:{t}": series_digest for c in [*COMPONENTS, "chart"] for t in tags}


def test_patch_release_moves_floating_tags_forward():
    """Regression for release run 50090933606: v1.0.1 must move 1.0 and 1 off v1.0.0, never touch 1.0.0."""
    fake = FakeRegistry(existing=_published(OLD, "1.0.0", "1.0", "1"), git_tags=("v1.0.0", "v1.0.1"))
    result = _run_as("v1.0.1", fake)
    api = next(i["digest"] for i in STAGED if i["component"] == "api")
    assert result[0]["tags"] == ["1.0.1", "1.0", "1", f"sha-{SHA}"]
    assert fake.copied[f"{_dest('api')}:1.0"] == api and fake.copied[f"{_dest('api')}:1"] == api
    assert fake.copied[f"{_dest('api')}:1.0.0"] == OLD  # the previous release's immutable tag is untouched
    assert not any(c[3:4] == ["create"] and c[c.index("--tag") + 1].endswith(":1.0.0") for c in fake.writes())


def test_older_release_never_moves_floating_tags_back():
    fake = FakeRegistry(existing=_published(OLD, "1.0.1", "1.0", "1"), git_tags=("v1.0.0", "v1.0.1"))
    result = _run_as("v1.0.0", fake)
    assert result[0]["tags"] == ["1.0.0", f"sha-{SHA}"]
    assert fake.copied[f"{_dest('api')}:1.0"] == OLD and fake.copied[f"{_dest('api')}:1"] == OLD


def test_minor_series_floating_tag_moves_only_within_its_own_series():
    # v1.0.2 is the newest 1.0.x but v1.1.0 exists: 1.0 moves, 1 stays on the 1.1 line.
    fake = FakeRegistry(existing=_published(OLD, "1.0", "1"), git_tags=("v1.0.0", "v1.0.2", "v1.1.0"))
    result = _run_as("v1.0.2", fake)
    assert result[0]["tags"] == ["1.0.2", "1.0", f"sha-{SHA}"]
    assert fake.copied[f"{_dest('api')}:1"] == OLD


def test_immutable_tags_are_still_never_overwritten_in_a_patch_release():
    fake = FakeRegistry(existing=_published(OLD, "1.0.1"), git_tags=("v1.0.0", "v1.0.1"))
    with pytest.raises(PromotionError, match="refusing to overwrite"):
        _run_as("v1.0.1", fake)
    assert fake.writes() == []


def test_release_must_be_a_repository_tag_to_move_floating_tags():
    with pytest.raises(PromotionError, match="not among the repository's release tags"):
        _run_as("v1.0.1", FakeRegistry(git_tags=("v1.0.0",)))


def test_prerelease_reads_no_git_tags_and_sets_no_floating_tags():
    fake = FakeRegistry(git_tags=())
    result = _run_as("v1.0.1-rc.1", fake)
    assert result[0]["tags"] == ["1.0.1-rc.1", f"sha-{SHA}"]
    assert not any(c[:2] == ["git", "ls-remote"] for c in fake.commands)
