from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.platform_certification import k8s_report, phases, render

ROOT = Path(__file__).resolve().parents[2]
CHART = ROOT / "helm/dataobs"
WORKFLOW = ROOT / ".github/workflows/team-0-first-supported-platform-release-v1.yml"
REALM = ROOT / "tests/platform/keycloak-realm.json.tmpl"
NO_TENANT = "platform-no-tenant"
SHA = "a" * 40
COMPONENTS = [
    "api",
    "console",
    "quality-worker",
    "pathway-worker",
    "kafka-observer",
]
WORKLOAD_KINDS = {"Deployment", "Job"}
LEGACY_DATAOBS_OIDC = {
    "DATAOBS_OIDC_MAXIMUM_TOKEN_LIFETIME_SECONDS",
    "DATAOBS_OIDC_ALLOWED_AUTHORISED_PARTIES",
    "DATAOBS_OIDC_ALLOWED_TOKEN_TYPES",
    "DATAOBS_OIDC_REQUIRE_JTI_FOR_SERVICE_TOKENS",
}
TRUST_WORKLOADS = {
    "api",
    "quality-worker",
    "pathway-worker",
    "kafka-observer",
    "migration",
}


def _digest(name: str) -> str:
    return "sha256:" + hashlib.sha256(name.encode()).hexdigest()


def _supply_chain() -> dict:
    return {
        "components": [
            {"component": n, "image": f"ghcr.io/jagadeeshck/dataobs-staging/{n}@{_digest(n)}", "digest": _digest(n)}
            for n in COMPONENTS
        ]
    }


def _checks(*states: str) -> list[dict[str, str]]:
    return [{"name": f"c{i}", "state": s, "detail": ""} for i, s in enumerate(states)]


def _phase(*states: str) -> dict:
    return phases.build_phase(
        phase="install",
        checks=_checks(*states),
        started_at="2026-01-01T00:00:00Z",
        finished_at="2026-01-01T00:01:00Z",
        target_sha=SHA,
        run_id="12",
        run_attempt="1",
    )


# --- phase writer -------------------------------------------------------------------------------------------------
def test_phase_passes_only_when_all_executed_and_none_skipped() -> None:
    doc = _phase("pass", "pass")
    assert doc["status"] == "pass" and doc["executed_tests"] == 2 and doc["skipped"] == 0
    assert doc["run_id"] == "12" and doc["run_attempt"] == "1" and doc["target_sha"] == SHA
    assert phases.validate_phase(doc, phase="install", target_sha=SHA) == []


@pytest.mark.parametrize("states", [("pass", "skip"), ("pass", "fail"), ()])
def test_skip_failure_or_zero_executed_fails_phase(states: tuple[str, ...]) -> None:
    doc = _phase(*states)
    assert doc["status"] == "fail"


def test_validate_detects_tampering_and_forged_pass() -> None:
    doc = _phase("pass", "skip")
    doc["status"] = "pass"
    assert phases.validate_phase(doc)  # checksum mismatch and pass-with-skip
    ok = _phase("pass")
    ok["target_sha"] = "b" * 40
    assert "checksum mismatch" in phases.validate_phase(ok)
    assert "phase mismatch" in phases.validate_phase(_phase("pass"), phase="upgrade")
    assert "target_sha mismatch" in phases.validate_phase(_phase("pass"), target_sha="c" * 40)


def test_parse_checks_rejects_unknown_state_and_bad_inputs() -> None:
    assert phases.parse_checks("pass\ta\nfail\tb\tdetail\n")[1]["detail"] == "detail"
    with pytest.raises(ValueError):
        phases.parse_checks("maybe\tx\n")
    with pytest.raises(ValueError):
        phases.build_phase(
            phase="install", checks=[], started_at="", finished_at="", target_sha="short", run_id="1", run_attempt="1"
        )
    with pytest.raises(ValueError):
        phases.build_phase(
            phase="Bad Phase", checks=[], started_at="", finished_at="", target_sha=SHA, run_id="1", run_attempt="1"
        )


def test_cli_exit_code_follows_status(tmp_path: Path) -> None:
    checks = tmp_path / "c.tsv"
    out = tmp_path / "phase-install.json"
    argv = [
        "write",
        "--phase",
        "install",
        "--started-at",
        "t",
        "--target-sha",
        SHA,
        "--run-id",
        "1",
        "--run-attempt",
        "1",
        "--output",
        str(out),
        "--checks",
        str(checks),
    ]
    checks.write_text("pass\tone\n")
    assert phases.main(argv) == 0
    checks.write_text("pass\tone\nskip\ttwo\n")
    assert phases.main(argv) == 1
    assert json.loads(out.read_text())["skipped"] == 1


# --- overlay renderer ---------------------------------------------------------------------------------------------
def test_overlay_pins_every_image_by_staged_digest_and_keeps_tls() -> None:
    values = render.render_overlay(_supply_chain(), elasticsearch_ip="172.18.0.250", keycloak_ip="172.18.0.251")
    assert values["external"]["elasticsearch"] == {"url": "https://172.18.0.250:9200", "verifyCertificates": True}
    assert values["external"]["trust"] == {"enabled": True}
    assert values["external"]["oidc"]["issuer"].startswith("https://172.18.0.251:8443/")
    assert values["global"]["imagePullSecrets"] == [{"name": "dataobs-registry"}]
    assert values["migrationJob"]["image"]["digest"] == _digest("api")
    assert values["qualityWorker"]["image"]["digest"] == _digest("quality-worker")
    assert "172.18.0.250/32" in values["networkPolicy"]["additionalEgressCIDRs"]
    assert "env" not in values["api"]  # OIDC settings flow through the chart, not an env workaround
    assert values["api"]["oidc"]["exportSettings"] is True


def test_overlay_rejects_missing_component_and_unpinned_image() -> None:
    chain = _supply_chain()
    with pytest.raises(ValueError, match="missing components"):
        render.render_overlay(
            {"components": chain["components"][:-1]}, elasticsearch_ip="172.18.0.250", keycloak_ip="172.18.0.251"
        )
    chain["components"][0]["image"] = "ghcr.io/jagadeeshck/dataobs-staging/api:run-1"
    with pytest.raises(ValueError, match="not digest-pinned"):
        render.render_overlay(chain, elasticsearch_ip="172.18.0.250", keycloak_ip="172.18.0.251")
    with pytest.raises(ValueError):
        render.render_overlay(_supply_chain(), elasticsearch_ip="not-an-ip", keycloak_ip="172.18.0.251")


def _helm_raw(*extra: str, values: list[Path] | None = None) -> subprocess.CompletedProcess[str]:
    assert shutil.which("helm"), "helm is required for chart render tests"
    digest_file = Path(subprocess.run(["mktemp"], capture_output=True, text=True, check=True).stdout.strip())
    subprocess.run(
        ["python3", str(ROOT / "scripts/deployment/write_structural_digest_values.py"), "--output", str(digest_file)],
        check=True,
    )
    args = [
        "helm",
        "template",
        "dataobs",
        str(CHART),
        "--kube-version",
        "1.30.0",
        "-f",
        str(CHART / "values-production.yaml"),
        "-f",
        str(digest_file),
    ]
    for path in values or []:
        args += ["-f", str(path)]
    done = subprocess.run([*args, *extra], capture_output=True, text=True, check=False)
    digest_file.unlink()
    return done


def _helm(*extra: str, values: list[Path] | None = None) -> list[dict]:
    done = _helm_raw(*extra, values=values)
    assert done.returncode == 0, done.stderr
    return [d for d in yaml.safe_load_all(done.stdout) if d]


def test_overlay_renders_with_chart_and_security_guardrails(tmp_path: Path) -> None:
    overlay = tmp_path / "overlay.yaml"
    overlay.write_text(
        yaml.safe_dump(
            render.render_overlay(_supply_chain(), elasticsearch_ip="172.18.0.250", keycloak_ip="172.18.0.251")
        )
    )
    docs = _helm(values=[overlay])
    images = [c["image"] for d in docs if d["kind"] in WORKLOAD_KINDS for c in _containers(d)]
    assert images and all("@sha256:" in i for i in images)
    assert any(d["kind"] == "NetworkPolicy" for d in docs)


# --- chart trust material (defect fix: documented CA/fingerprint values were never consumed) --------------------------
def _containers(doc: dict) -> list[dict]:
    spec = doc["spec"]["template"]["spec"]
    return list(spec["containers"])


def _component(doc: dict) -> str:
    return str(doc["spec"]["template"]["metadata"]["labels"]["app.kubernetes.io/component"])


def test_default_render_has_no_trust_material() -> None:
    text = json.dumps(_helm())
    for needle in (
        "ELASTICSEARCH_CA_CERTS",
        "SSL_CERT_FILE",
        "ELASTICSEARCH_SSL_ASSERT_FINGERPRINT",
        "elasticsearch-ca",
    ):
        assert needle not in text


def test_trust_enabled_mounts_ca_read_only_and_sets_env_on_all_workloads() -> None:
    docs = [d for d in _helm("--set", "external.trust.enabled=true") if d["kind"] in WORKLOAD_KINDS]
    seen = set()
    for doc in docs:
        component = _component(doc)
        if component not in TRUST_WORKLOADS:
            continue
        seen.add(component)
        pod = doc["spec"]["template"]["spec"]
        assert [v["secret"]["secretName"] for v in pod["volumes"] if v["name"] == "elasticsearch-ca"] == [
            "dataobs-elasticsearch-ca"
        ]
        container = pod["containers"][0]
        assert {"name": "elasticsearch-ca", "mountPath": "/etc/dataobs/tls", "readOnly": True} in container[
            "volumeMounts"
        ]
        env = {e["name"]: e for e in container["env"]}
        assert env["ELASTICSEARCH_CA_CERTS"]["value"] == "/etc/dataobs/tls/ca.crt"
        assert env["SSL_CERT_FILE"]["value"] == "/etc/dataobs/tls/ca.crt"
        # CA verification is the default trust mode; the fingerprint is never combined with it (defect 8).
        assert "ELASTICSEARCH_SSL_ASSERT_FINGERPRINT" not in env
    assert seen == TRUST_WORKLOADS


def _trust_env(*extra: str) -> dict[str, dict[str, dict]]:
    docs = [d for d in _helm("--set", "external.trust.enabled=true", *extra) if d["kind"] in WORKLOAD_KINDS]
    out: dict[str, dict[str, dict]] = {}
    for doc in docs:
        if _component(doc) in TRUST_WORKLOADS:
            pod = doc["spec"]["template"]["spec"]
            out[_component(doc)] = {
                "env": {e["name"]: e for e in pod["containers"][0]["env"]},
                "volumes": {v["name"] for v in pod.get("volumes", [])},
            }
    assert set(out) == TRUST_WORKLOADS
    return out


def test_ca_only_trust_emits_the_ca_and_never_the_fingerprint() -> None:
    for component, found in _trust_env().items():
        assert "ELASTICSEARCH_CA_CERTS" in found["env"], component
        assert "ELASTICSEARCH_SSL_ASSERT_FINGERPRINT" not in found["env"], component
        assert "elasticsearch-ca" in found["volumes"], component


def test_fingerprint_only_trust_pins_from_a_secret_without_the_ca() -> None:
    extra = (
        "--set", "external.elasticsearch.caSecretName=",
        "--set", "external.elasticsearch.fingerprintSecretName=dataobs-elasticsearch-fingerprint",
    )  # fmt: skip
    for component, found in _trust_env(*extra).items():
        ref = found["env"]["ELASTICSEARCH_SSL_ASSERT_FINGERPRINT"]["valueFrom"]["secretKeyRef"]
        assert ref == {"name": "dataobs-elasticsearch-fingerprint", "key": "fingerprint", "optional": False}, component
        assert "ELASTICSEARCH_CA_CERTS" not in found["env"] and "SSL_CERT_FILE" not in found["env"], component
        assert "elasticsearch-ca" not in found["volumes"], component


@pytest.mark.parametrize("trust_enabled", ["true", "false"])
def test_ca_and_fingerprint_together_fail_the_render(trust_enabled: str) -> None:
    done = _helm_raw(
        "--set", f"external.trust.enabled={trust_enabled}",
        "--set", "external.elasticsearch.fingerprintSecretName=dataobs-elasticsearch-fingerprint",
    )  # fmt: skip
    assert done.returncode != 0
    assert "exactly one Elasticsearch trust mode" in done.stderr


def test_trust_enabled_without_any_trust_material_fails_the_render() -> None:
    done = _helm_raw("--set", "external.trust.enabled=true", "--set", "external.elasticsearch.caSecretName=")
    assert done.returncode != 0 and "requires external.elasticsearch.caSecretName" in done.stderr


def test_chart_never_allows_disabling_certificate_verification_via_trust() -> None:
    values = yaml.safe_load((CHART / "values.yaml").read_text())
    assert values["external"]["trust"]["enabled"] is False
    assert values["external"]["elasticsearch"]["verifyCertificates"] is True


# --- chart OIDC settings export (defect fix: chart exported OIDC_ISSUER/OIDC_AUDIENCE, settings.py reads DATAOBS_OIDC_*) ---
def _api_env(*extra: str) -> dict[str, str]:
    api = next(d for d in _helm(*extra) if d["kind"] == "Deployment" and _component(d) == "api")
    return {e["name"]: e.get("value", "") for e in api["spec"]["template"]["spec"]["containers"][0]["env"]}


_ALWAYS_EXPORTED_OIDC = {"DATAOBS_OIDC_ISSUER", "DATAOBS_OIDC_AUDIENCE", "DATAOBS_OIDC_CLIENT_ID"}


def test_oidc_settings_always_exported_without_group_env_by_default() -> None:
    # Defect 14: the API always runs with provider oidc, so the issuer/audience/client id must always reach settings.
    env = _api_env()
    assert "OIDC_ISSUER" in env and "OIDC_AUDIENCE" in env
    assert env["DATAOBS_OIDC_ISSUER"] == env["OIDC_ISSUER"]
    assert env["DATAOBS_OIDC_AUDIENCE"] == env["OIDC_AUDIENCE"]
    assert not [
        n for n in env if n.startswith("DATAOBS_OIDC_") and n not in LEGACY_DATAOBS_OIDC | _ALWAYS_EXPORTED_OIDC
    ]


@pytest.mark.parametrize("export_settings", ["true", "false"])
def test_api_env_has_no_duplicate_names(export_settings: str) -> None:
    api = next(
        d
        for d in _helm(
            "--set",
            f"api.oidc.exportSettings={export_settings}",
            "--set-json",
            'api.oidc.groupRoleMappings={"g1":["viewer"]}',
        )
        if d["kind"] == "Deployment" and _component(d) == "api"
    )
    names = [e["name"] for e in api["spec"]["template"]["spec"]["containers"][0]["env"]]
    assert len(names) == len(set(names)), sorted(n for n in names if names.count(n) > 1)


def test_group_mappings_are_exported_without_export_settings() -> None:
    env = _api_env(
        "--set-json", 'api.oidc.groupRoleMappings={"g1":["viewer"]}', "--set-json", 'api.oidc.platformAdminGroups=["a"]'
    )  # fmt: skip
    assert json.loads(env["DATAOBS_OIDC_GROUP_ROLE_MAPPINGS"]) == {"g1": ["viewer"]}
    assert json.loads(env["DATAOBS_OIDC_PLATFORM_ADMIN_GROUPS"]) == ["a"]


def test_certification_overlay_exports_group_mappings_in_production_render(tmp_path: Path) -> None:
    overlay = tmp_path / "overlay.yaml"
    overlay.write_text(
        yaml.safe_dump(
            render.render_overlay(_supply_chain(), elasticsearch_ip="172.18.0.250", keycloak_ip="172.18.0.251")
        )
    )
    api = next(d for d in _helm(values=[overlay]) if d["kind"] == "Deployment" and _component(d) == "api")
    env = {e["name"]: e.get("value", "") for e in api["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert env["DATAOBS_ENV"] == "production" and env["DATAOBS_AUTH_PROVIDER"] == "oidc"
    assert env["DATAOBS_ALLOW_UNAUTHENTICATED_DEV"] == "false"
    assert env["DATAOBS_OIDC_ISSUER"].startswith("https://172.18.0.251:8443/")
    assert json.loads(env["DATAOBS_OIDC_GROUP_ROLE_MAPPINGS"]) == render.GROUP_ROLE_MAPPINGS
    assert json.loads(env["DATAOBS_OIDC_PLATFORM_ADMIN_GROUPS"]) == render.PLATFORM_ADMIN_GROUPS


def test_oidc_configured_maps_values_to_settings_names() -> None:
    env = _api_env(
        "--set",
        "api.oidc.exportSettings=true",
        "--set",
        "external.oidc.issuer=https://idp.example.invalid/realms/x",
        "--set",
        "external.oidc.audience=aud-x",
        "--set",
        "external.oidc.clientId=client-x",
        "--set-json",
        'api.oidc.groupRoleMappings={"g1":["viewer"]}',
        "--set-json",
        'api.oidc.platformAdminGroups=["admins"]',
    )
    assert env["DATAOBS_OIDC_ISSUER"] == env["OIDC_ISSUER"] == "https://idp.example.invalid/realms/x"
    assert env["DATAOBS_OIDC_AUDIENCE"] == env["OIDC_AUDIENCE"] == "aud-x"
    assert env["DATAOBS_OIDC_CLIENT_ID"] == "client-x"
    assert json.loads(env["DATAOBS_OIDC_GROUP_ROLE_MAPPINGS"]) == {"g1": ["viewer"]}
    assert json.loads(env["DATAOBS_OIDC_PLATFORM_ADMIN_GROUPS"]) == ["admins"]


def test_oidc_export_without_group_values_omits_group_env() -> None:
    env = _api_env("--set", "api.oidc.exportSettings=true")
    assert "DATAOBS_OIDC_ISSUER" in env
    assert "DATAOBS_OIDC_GROUP_ROLE_MAPPINGS" not in env and "DATAOBS_OIDC_PLATFORM_ADMIN_GROUPS" not in env


# --- Keycloak realm template -----------------------------------------------------------------------------------------
_STEP_UP_USERS = ("TENANT_A_REQUESTER", "TENANT_A_APPROVER_1", "TENANT_A_APPROVER_2", "TENANT_B_APPROVER")


def _realm() -> dict:
    values = {
        "CONSOLE_ORIGIN": "https://console.example.invalid",
        "PASSWORD_PLATFORM_ADMIN": "p1",
        "PASSWORD_TENANT_A": "p2",
        "PASSWORD_TENANT_B": "p3",
        "PASSWORD_TENANT_C": "p4",
        "PASSWORD_NO_ROLE": "p5",
        "PASSWORD_WORKFLOW_APPROVER": "p6",
        "SIGNING_KEY": "test-signing-key-placeholder",
        "SIGNING_CERT": "test-signing-cert-placeholder",
        **{f"PASSWORD_{u}": "pw-step-up" for u in _STEP_UP_USERS},
        **{f"OTP_SECRET_{u}": "otp-step-up-secret" for u in _STEP_UP_USERS},
    }
    return json.loads(render.render_template(REALM.read_text(), values))  # type: ignore[no-any-return]


def test_realm_has_pkce_public_client_and_claim_mappers_matching_settings() -> None:
    realm = _realm()
    client = realm["clients"][0]
    assert client["publicClient"] is True and client["attributes"]["pkce.code.challenge.method"] == "S256"
    assert client["implicitFlowEnabled"] is False and client["directAccessGrantsEnabled"] is False
    scope = realm["clientScopes"][0]
    claims = {m["config"].get("claim.name") for m in scope["protocolMappers"]}
    assert {
        "groups",
        "dataobs_access",
    } <= claims  # defaults of DATAOBS_OIDC_GROUPS_CLAIM / TENANTS_CLAIM in src/config/settings.py
    assert any(m["config"].get("included.custom.audience") == "dataobs-api" for m in scope["protocolMappers"])


def test_realm_has_tenants_a_b_c_and_groups_map_to_roles() -> None:
    realm = _realm()
    tenants = set()
    for user in realm["users"]:
        assert user["attributes"]["dataobs_access"], "an empty attribute makes Keycloak omit the claim"
        for raw in user["attributes"]["dataobs_access"]:
            entry = json.loads(raw)
            if entry["tenant_id"] == NO_TENANT:
                continue  # platform-admin placeholder, see test_platform_admin_claim_is_present_and_grants_no_tenant
            assert entry["environments"] == ["production"]
            tenants.add(entry["tenant_id"])
    assert tenants == {"tenant-a", "tenant-b", "tenant-c"}
    groups = {g["name"] for g in realm["groups"]}
    assert set(render.GROUP_ROLE_MAPPINGS) | set(render.PLATFORM_ADMIN_GROUPS) == groups
    assert "@@" not in json.dumps(realm)


def _token_scope_claim(realm: dict, client: dict) -> str:
    """The scope claim Keycloak emits: openid plus default client scopes whose include.in.token.scope is not false."""
    defined = {scope["name"]: scope for scope in realm["clientScopes"]}
    names = ["openid"]
    for name in client["defaultClientScopes"]:
        attributes = defined.get(name, {}).get("attributes", {})  # built-in scopes default to included
        if attributes.get("include.in.token.scope", "true") != "false":
            names.append(name)
    return " ".join(names)


def _api_oidc_settings():  # type: ignore[no-untyped-def]
    from src.config.settings import load_settings

    return load_settings().auth.oidc


def test_console_token_scope_carries_every_scope_the_api_requires_and_advertises() -> None:
    realm = _realm()
    client = realm["clients"][0]
    required = set(_api_oidc_settings().required_scopes)
    assert required, "config/dataobs.yaml must keep requiring a scope; the realm adapts to it"
    assert required <= set(_token_scope_claim(realm, client).split())
    # Every scope the Console requests (/api/v1/auth/config) must be a defined or default scope, else invalid_scope.
    known = {scope["name"] for scope in realm["clientScopes"]} | set(client["defaultClientScopes"]) | {"openid"}
    assert {"openid", *required} <= known
    assert all(scope["protocol"] == "openid-connect" for scope in realm["clientScopes"])


def test_every_default_client_scope_is_defined_in_the_realm() -> None:
    """Keycloak ignores a referenced scope that the realm's own clientScopes array does not define (Defect 21)."""
    realm = _realm()
    defined = {scope["name"] for scope in realm["clientScopes"]}
    for client in realm["clients"]:
        for name in (*client["defaultClientScopes"], *client.get("optionalClientScopes", [])):
            assert name in defined, f"client scope {name!r} is referenced but not defined; Keycloak would ignore it"


def _access_token_claims_issued(realm: dict, client: dict) -> set[str]:
    """Claim names an access token carries: Keycloak always sets exp/iat/iss; the rest come from default-scope mappers."""
    claims = {"exp", "iat", "iss"}
    defined = {scope["name"]: scope for scope in realm["clientScopes"]}
    for name in client["defaultClientScopes"]:
        for mapper in defined[name].get("protocolMappers", []):
            config = mapper["config"]
            if config.get("access.token.claim") != "true":
                continue
            if mapper["protocolMapper"] == "oidc-sub-mapper":
                claims.add("sub")
            elif mapper["protocolMapper"] == "oidc-audience-mapper":
                claims.add("aud")
            elif config.get("claim.name"):
                claims.add(config["claim.name"])
    return claims


def test_realm_access_token_carries_every_claim_the_api_requires() -> None:
    realm = _realm()
    client = realm["clients"][0]
    oidc = _api_oidc_settings()
    required = {"exp", "iat", "iss", "aud", oidc.subject_claim}
    issued = _access_token_claims_issued(realm, client)
    assert required <= issued, f"realm would issue tokens missing {sorted(required - issued)}"
    assert {oidc.groups_claim, oidc.tenants_claim, oidc.username_claim} <= issued
    # auth_time feeds Principal.authentication_time.
    assert "auth_time" in issued
    # Dropping the `basic` scope reproduces Defect 21: the API would answer 401 mandatory_claim_missing.
    without_basic = {**client, "defaultClientScopes": [n for n in client["defaultClientScopes"] if n != "basic"]}
    assert oidc.subject_claim not in _access_token_claims_issued(realm, without_basic)


def test_api_validator_accepts_realm_scope_and_rejects_the_pre_fix_scope_claim(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import time
    from dataclasses import replace

    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    from src.security.errors import SecurityError
    from src.security.oidc import OIDCValidator

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    issuer = "https://keycloak.invalid/realms/dataobs"
    settings = replace(_api_oidc_settings(), issuer=issuer, audience="dataobs-api", jwks_url=issuer + "/certs")
    validator = OIDCValidator(settings)
    jwk = {"kid": "k1", **json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))}
    monkeypatch.setattr(validator.jwks, "get", lambda kid: jwk)
    realm = _realm()

    def token(scope: str) -> str:
        now = int(time.time())
        claims = {"iss": issuer, "aud": "dataobs-api", "sub": "u", "iat": now, "exp": now + 300, "scope": scope}
        return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k1", "typ": "at+jwt"})

    assert validator.validate(token(_token_scope_claim(realm, realm["clients"][0])))["sub"] == "u"
    # Root cause of D-C: the scope claim of the pre-fix realm (no `dataobs` scope) is refused with this reason code.
    pre_fix = "openid profile roles basic web-origins"
    with pytest.raises(SecurityError) as error:
        validator.validate(token(pre_fix))
    assert error.value.reason_code == "required_scope_missing"


def test_platform_admin_claim_is_present_and_grants_no_tenant() -> None:
    from src.config.settings import load_settings
    from src.security.authentication import principal_from_claims
    from src.security.errors import SecurityError
    from src.security.tenant_context import resolve_tenant_context

    realm = _realm()
    admin = next(user for user in realm["users"] if user["username"] == "platform-admin")
    # Keycloak's multivalued mapper emits a JSON array of the parsed values; mirror that.
    claim = [json.loads(raw) for raw in admin["attributes"]["dataobs_access"]]
    assert claim, "claim must be non-empty or Keycloak omits it"
    auth = load_settings().auth
    principal = principal_from_claims(
        {"sub": "admin", "groups": ["dataobs-platform-admins"], auth.oidc.tenants_claim: claim}, auth
    )
    assert {a.tenant_id for a in principal.tenant_access} == {NO_TENANT}
    assert all(not a.environments for a in principal.tenant_access)
    for tenant in ("tenant-a", "tenant-b", "tenant-c", "acme"):
        for environment in (None, "production"):
            with pytest.raises(SecurityError) as error:
                resolve_tenant_context(principal, tenant, environment, "r", None)
            assert error.value.status_code == 403
            assert error.value.reason_code == "tenant_access_denied"
    # With no selector the only reachable context is the placeholder, which holds no data and no environment.
    _, context = resolve_tenant_context(principal, None, None, "r", None)
    assert context.tenant_id == NO_TENANT and context.environment is None
    with pytest.raises(SecurityError) as error:
        resolve_tenant_context(principal, NO_TENANT, "production", "r", None)
    assert error.value.reason_code == "environment_access_denied"


def test_template_rejects_unresolved_and_unused_values() -> None:
    with pytest.raises(ValueError, match="unresolved"):
        render.render_template('{"a": "@@X@@"}', {})
    with pytest.raises(ValueError, match="unused"):
        render.render_template("{}", {"X": "1"})
    for user in json.loads(REALM.read_text().replace("@@", "TOKEN_"))["users"]:
        assert user["credentials"][0]["value"].startswith("TOKEN_PASSWORD_")  # no literal credential in the template


# --- k8s observed-state report ----------------------------------------------------------------------------------------
def _pod(component: str, digest: str, ready: bool = True) -> dict:
    return {
        "metadata": {"name": f"{component}-1", "labels": {"app.kubernetes.io/component": component}},
        "spec": {
            "containers": [
                {
                    "name": component,
                    "image": "x",
                    "securityContext": {"runAsNonRoot": True, "readOnlyRootFilesystem": True},
                    "resources": {"requests": {"cpu": "1m"}},
                }
            ]
        },
        "status": {
            "phase": "Running",
            "containerStatuses": [
                {"name": component, "ready": ready, "restartCount": 0, "imageID": f"ghcr.io/x@{digest}"}
            ],
        },
    }


def _report(mutate=None) -> dict:  # type: ignore[no-untyped-def]
    pods = [_pod(n, _digest(n)) for n in COMPONENTS]
    if mutate:
        mutate(pods)
    return k8s_report.build_report(
        version={"serverVersion": {"major": "1", "minor": "30", "gitVersion": "v1.30.13", "platform": "linux/amd64"}},
        nodes={
            "items": [
                {
                    "metadata": {"name": "n"},
                    "status": {
                        "nodeInfo": {
                            "kubeletVersion": "v1.30.13",
                            "osImage": "x",
                            "containerRuntimeVersion": "containerd",
                        }
                    },
                }
            ]
        },
        system_pods={"items": [{"metadata": {"name": "calico-node-abc"}, "status": {"phase": "Running"}}]},
        pods={"items": pods},
        deployments={
            "items": [{"metadata": {"name": "d"}, "spec": {"replicas": 1}, "status": {"availableReplicas": 1}}]
        },
        jobs={"items": [{"metadata": {"name": "dataobs-migration-1"}, "status": {"succeeded": 1}}]},
        network_policies={"items": [{"metadata": {"name": "default-deny"}}]},
        helm_status={"name": "dataobs", "version": 1, "info": {"status": "deployed"}},
        expected_digests={n: _digest(n) for n in COMPONENTS},
        terminal_migration="0039_x",
    )


def test_k8s_report_passes_when_observed_state_matches() -> None:
    result = _report()
    assert all(c["state"] == "pass" for c in result["checks"]), result["checks"]
    assert result["report"]["evidence_type"] == "kubernetes-report"


def test_k8s_report_fails_on_digest_drift_and_missing_component() -> None:
    drift = _report(lambda pods: pods[0]["status"]["containerStatuses"][0].update(imageID="x@" + _digest("other")))
    assert {c["name"] for c in drift["checks"] if c["state"] == "fail"} == {
        "running image digests equal staged digests"
    }
    missing = _report(lambda pods: pods.pop())
    assert "every expected component has a running pod" in {
        c["name"] for c in missing["checks"] if c["state"] == "fail"
    }


# --- workflow wiring ----------------------------------------------------------------------------------------------------
def test_install_and_certify_job_is_wired_and_fails_closed() -> None:
    text = WORKFLOW.read_text()
    doc = yaml.safe_load(text)
    job = doc["jobs"]["install-and-certify"]
    assert set(job["needs"]) == {"identity", "build-stage-sign"}
    assert not any("continue-on-error" in step for step in job["steps"])
    assert "install-and-certify" in doc["jobs"]["cleanup"]["needs"]
    for needle in (
        "bootstrap_kind.sh",
        "start_elasticsearch.sh",
        "start_keycloak.sh",
        "install_phase.sh",
        "upgrade_phase.sh",
        "k8s_phase.sh",
        "phases.py validate",
    ):
        assert needle in text
    uploads = [s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/upload-artifact")]
    assert uploads and uploads[-1]["if"] == "always()"


@pytest.mark.parametrize(
    "script",
    [
        "bootstrap_kind.sh",
        "start_elasticsearch.sh",
        "start_keycloak.sh",
        "install_phase.sh",
        "upgrade_phase.sh",
        "k8s_phase.sh",
        "common.sh",
    ],
)
def test_shell_scripts_parse_and_pin_inputs(script: str) -> None:
    path = ROOT / "scripts/platform_certification" / script
    subprocess.run(["bash", "-n", str(path)], check=True)
    text = path.read_text()
    assert "curl -k" not in text and "--insecure" not in text and "verifyCertificates=false" not in text
    if script == "bootstrap_kind.sh":
        assert "@sha256:" in text and "disableDefaultCNI: true" in text and "v1.30" in text
    if script == "start_elasticsearch.sh":
        assert "add-mask" in text or "mask " in text
        assert "xpack.security.http.ssl.enabled=true" in text and "9.5.7" in text


# --- Console CSP connect-src for the OIDC issuer (defect fix: browser could not reach the issuer under connect-src 'self') ---
def _connect_src(*extra: str) -> str:
    config = next(
        d for d in _helm(*extra) if d["kind"] == "ConfigMap" and "console-nginx.conf" in (d.get("data") or {})
    )
    match = re.search(r"connect-src ([^\"]*)\"", config["data"]["console-nginx.conf"])
    assert match
    return match.group(1)


def test_csp_connect_src_defaults_to_self_only() -> None:
    assert _connect_src() == "'self'"


def test_csp_connect_src_adds_only_the_exact_issuer_origin() -> None:
    value = _connect_src(
        "--set",
        "console.oidcConnect.enabled=true",
        "--set",
        "external.oidc.issuer=https://10.1.2.3:8443/realms/dataobs",
    )
    assert value == "'self' https://10.1.2.3:8443"
    assert "*" not in value and "realms" not in value


@pytest.mark.parametrize(
    "issuer", ["http://idp.example.test/realms/x", "https://idp.example.test;script-src *", "idp.example.test"]
)
def test_csp_connect_src_rejects_unsafe_issuers(issuer: str) -> None:
    with pytest.raises(AssertionError):
        _helm("--set", "console.oidcConnect.enabled=true", "--set-string", f"external.oidc.issuer={issuer}")


def test_platform_overlay_enables_issuer_connect_for_the_console_only() -> None:
    overlay = render.render_overlay(_supply_chain(), elasticsearch_ip="172.18.0.250", keycloak_ip="172.18.0.251")
    assert overlay["console"]["oidcConnect"] == {"enabled": True} and "oidcConnect" not in overlay["api"]


# --- secrets never reach phase evidence (defect 13) -----------------------------------------------------------------
SECRET = "Zx9Qw3Rt7Yu1Io5Pa8Sd2Fg6Hj4Kl0Vb"
CERT_SCRIPTS = sorted((ROOT / "scripts/platform_certification").glob("*.sh"))


def _leak_phase(checks_text: str, tmp_path: Path, details: dict | None = None, **kwargs) -> dict:
    return phases.build_phase(
        phase="restore-drill",
        checks=phases.parse_checks(checks_text),
        started_at="2026-01-01T00:00:00Z",
        finished_at="2026-01-01T00:01:00Z",
        target_sha=SHA,
        run_id="1",
        run_attempt="1",
        details=details,
        **kwargs,
    )


def test_captured_add_mask_line_and_its_secret_never_reach_the_phase_json(tmp_path: Path) -> None:
    line = f"fail\treinstall\t::add-mask::{SECRET} ::add-mask::{SECRET}2 error: helm failed with {SECRET}2\n"
    document = _leak_phase(line, tmp_path)
    text = json.dumps(document)
    assert "::add-mask::" not in text and SECRET not in text
    assert phases.validate_phase(document) == []


def test_known_run_secrets_and_credential_pairs_are_redacted_from_checks_and_details(tmp_path: Path) -> None:
    other = "Mn3Bv6Cx9Za2Sd5Fg8Hj1Kl4Qw7Er0Ty"
    (tmp_path / "keycloak-users.env").write_text(f"PASSWORD_TENANT_A={other}\n")
    (tmp_path / "es-restore-password").write_text(SECRET)
    secrets = phases.known_secret_values(tmp_path)
    line = f"fail\tx\tlogin {other} and {SECRET}; --from-literal=cursor-secret=abcdefgh12 password=hunter2hunter2\n"
    document = _leak_phase(
        line, tmp_path, details={"note": f"echoed {SECRET}", "nested": [{"v": f"::error::{other}"}]}, secrets=secrets
    )
    text = json.dumps(document)
    for leaked in (SECRET, other, "abcdefgh12", "hunter2hunter2", "::error::"):
        assert leaked not in text, leaked


def test_validate_phase_rejects_any_document_containing_add_mask(tmp_path: Path) -> None:
    document = _leak_phase("pass\tok\t\n", tmp_path)
    document["checks"][0]["detail"] = f"::add-mask::{SECRET}"
    document["checksum"] = phases._digest(document)
    assert any("workflow command" in e for e in phases.validate_phase(document))


def test_phase_writer_cli_redacts_a_failing_check_that_printed_the_secret(tmp_path: Path) -> None:
    checks = tmp_path / "checks.tsv"
    checks.write_text(f"pass\tgood\t\nfail\treinstall\t::add-mask::{SECRET} boom {SECRET}\n")
    out = tmp_path / "phase.json"
    rc = phases.main(
        ["write", "--phase", "restore-drill", "--checks", str(checks), "--started-at", "2026-01-01T00:00:00Z",
         "--target-sha", SHA, "--run-id", "1", "--run-attempt", "1", "--output", str(out)]
    )  # fmt: skip
    assert rc == 1 and "::add-mask::" not in out.read_text() and SECRET not in out.read_text()


def test_no_phase_script_emits_a_mask_inside_a_captured_context() -> None:
    """A mask printed inside $(...) or a function run by run_check is captured instead of reaching the runner."""
    assert CERT_SCRIPTS
    for script in CERT_SCRIPTS:
        in_function = False
        for number, line in enumerate(script.read_text().splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if re.match(r"^(function\s+)?[A-Za-z_][\w]*\s*\(\)\s*\{", line) and not line.startswith("mask()"):
                in_function = not stripped.endswith("}")
            elif line.startswith("}"):
                in_function = False
            if "mask()" in line and script.name == "common.sh":
                continue
            calls_mask = re.search(r"(^|[;&|(]\s*|\s)mask\s+\"", line) is not None
            if calls_mask:
                assert not in_function, f"{script.name}:{number}: mask inside a function (captured by run_check)"
                prefix = re.split(r"(^|[;&|]\s*|\s)mask\s+\"", line, maxsplit=1)[0]
                assert prefix.count("$(") <= prefix.count(")"), f"{script.name}:{number}: mask inside $(...)"
            assert "$(api_secret" not in line, f"{script.name}:{number}: secret printed through command substitution"


def test_no_committed_phase_json_contains_a_workflow_command() -> None:
    for path in (ROOT / "evidence").rglob("phase-*.json") if (ROOT / "evidence").is_dir() else []:
        assert "::add-mask::" not in path.read_text(), path
