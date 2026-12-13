"""Docker Engine rejects `docker run --ip` on a network without a user-configured IPv4 subnet (hosted run 49102813803).

Docker Desktop accepts it, so these tests pin the contract instead: any script that pins an address must run after
bootstrap_kind.sh created the kind network with an explicit subnet that contains every pinned address.
"""

import ipaddress
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts/platform_certification"
WORKFLOW = ROOT / ".github/workflows/team-0-first-supported-platform-release-v1.yml"


def _scripts_using(pattern: str) -> list[Path]:
    def code(path: Path) -> str:
        return "\n".join(line for line in path.read_text().splitlines() if not line.lstrip().startswith("#"))

    return [p for p in sorted(SCRIPTS.glob("*.sh")) if re.search(pattern, code(p))]


def _subnet_default() -> ipaddress.IPv4Network:
    match = re.search(r'KIND_SUBNET="\$\{KIND_SUBNET:-([0-9./]+)\}"', (SCRIPTS / "bootstrap_kind.sh").read_text())
    assert match, "bootstrap_kind.sh must define a default KIND_SUBNET"
    return ipaddress.ip_network(match.group(1))


def test_scripts_pin_addresses_only_on_the_kind_network():
    users = {p.name for p in _scripts_using(r"--ip\b")}
    assert users == {"start_elasticsearch.sh", "start_keycloak.sh", "restore_drill.sh"}
    for name in users:
        for line in (SCRIPTS / name).read_text().splitlines():
            if "--ip" in line and not line.lstrip().startswith("#"):
                assert '--network "$KIND_NETWORK"' in line, (name, line)


def test_bootstrap_creates_the_network_with_an_explicit_ipv4_subnet_before_kind():
    text = (SCRIPTS / "bootstrap_kind.sh").read_text()
    create = re.search(r'docker network create\b[^\n]*--subnet "\$KIND_SUBNET"[^\n]*"\$KIND_NETWORK"', text)
    assert create, "the kind network must be created with --subnet"
    assert "ensure_kind_network\n" in text
    assert text.index("ensure_kind_network\n") < text.index("kind create cluster")
    assert 'KIND_EXPERIMENTAL_DOCKER_NETWORK="$KIND_NETWORK"' in text
    network = _subnet_default()
    assert network.version == 4 and network.prefixlen <= 29


def test_every_pinned_address_lies_inside_the_explicit_subnet():
    network = _subnet_default()
    offsets = {}
    for path in _scripts_using(r"kind_address\s+\d+"):
        for match in re.finditer(r"kind_address\s+(\d+)", path.read_text()):
            offsets[path.name] = int(match.group(1))
    assert offsets == {"start_elasticsearch.sh": 250, "start_keycloak.sh": 251, "restore_drill.sh": 252}
    assert len(set(offsets.values())) == 3
    for name, offset in offsets.items():
        address = network.network_address + offset
        assert address in network and address not in (network.network_address, network.broadcast_address), name


def test_subnet_does_not_overlap_kubernetes_pod_or_service_ranges():
    network = _subnet_default()
    kind_config = (SCRIPTS / "bootstrap_kind.sh").read_text()
    pod = ipaddress.ip_network(re.search(r"podSubnet: ([0-9./]+)", kind_config).group(1))
    assert not network.overlaps(pod) and not network.overlaps(ipaddress.ip_network("10.96.0.0/16"))


def test_network_policy_allow_lists_follow_the_pinned_addresses_not_a_wide_range():
    # render.py builds /32 allow-lists from the addresses the scripts actually used; the network change must not widen them.
    text = (SCRIPTS / "render.py").read_text()
    assert '"additionalEgressCIDRs": [f"{elasticsearch_ip}/32", f"{keycloak_ip}/32"]' in text
    assert "KIND_SUBNET" not in text and "/24" not in text


def test_kind_address_reads_the_subnet_of_the_network_and_ignores_ipv6():
    text = (SCRIPTS / "common.sh").read_text()
    assert 'docker network inspect "$KIND_NETWORK"' in text and 'if ":" not in line' in text
    assert 'KIND_NETWORK="${KIND_NETWORK:-${KIND_EXPERIMENTAL_DOCKER_NETWORK:-kind}}"' in text


def test_workflow_runs_bootstrap_before_any_step_that_pins_an_address():
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["install-and-certify"]["steps"]
    runs = [str(s.get("run", "")) for s in steps]
    index = lambda needle: next(i for i, r in enumerate(runs) if needle in r)  # noqa: E731
    assert index("bootstrap_kind.sh") < index("start_elasticsearch.sh") < index("start_keycloak.sh")


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker CLI not available")
def test_bootstrap_function_is_idempotent_against_a_stub_docker(tmp_path):
    """Run ensure_kind_network against a fake docker to cover: create, reuse, recreate-empty, refuse-attached."""
    log = tmp_path / "calls.log"
    state = tmp_path / "state"
    stub = tmp_path / "bin" / "docker"
    stub.parent.mkdir()
    stub.write_text(f"""#!/usr/bin/env bash
echo "$*" >>{log}
state=$(cat {state} 2>/dev/null || echo none)
case "$1 $2" in
  "network inspect")
    [[ "$state" == none ]] && exit 1
    if [[ "$*" == *"len .Containers"* ]]; then [[ "$state" == attached* ]] && echo 1 || echo 0; exit 0; fi
    case "$state" in same|attached) printf '172.29.250.0/24\\nfc00::/64\\n';; *) printf '172.18.0.0/16\\n';; esac ;;
  "network rm") echo none >{state} ;;
  "network create") echo same >{state} ;;
esac
""")
    stub.chmod(0o755)
    body = (SCRIPTS / "bootstrap_kind.sh").read_text()
    function = body[body.index("KIND_SUBNET=") : body.index("ensure_kind_network\n")]

    def run(initial: str) -> subprocess.CompletedProcess:
        state.write_text(initial)
        log.write_text("")
        script = f"KIND_NETWORK=kind\n{function}\nensure_kind_network"
        return subprocess.run(
            ["bash", "-c", script], env={"PATH": f"{stub.parent}:/usr/bin:/bin"}, capture_output=True, text=True
        )

    assert (
        run("none").returncode == 0
        and "network create" in log.read_text()
        and "--subnet 172.29.250.0/24" in log.read_text()
    )
    assert run("same").returncode == 0 and "network create" not in log.read_text()
    assert (
        run("other").returncode == 0
        and "network rm kind" in log.read_text()
        and "--subnet 172.29.250.0/24" in log.read_text()
    )
    refused = run("attached-other")
    assert refused.returncode != 0 and "network create" not in log.read_text() and "network rm" not in log.read_text()
    assert "attached container" in refused.stderr
