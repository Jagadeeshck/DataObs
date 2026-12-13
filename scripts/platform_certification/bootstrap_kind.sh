#!/usr/bin/env bash
# Create a Kind cluster (Kubernetes 1.30, node image pinned by digest) with Calico so NetworkPolicy is enforced.
set -Eeuo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
# kindest/node v1.30.13 multi-arch index digest.
KIND_NODE_IMAGE="${KIND_NODE_IMAGE:-kindest/node:v1.30.13@sha256:397209b3d947d154f6641f2d0ce8d473732bd91c87d9575ade99049aa33cd648}"
CALICO_VERSION="${CALICO_VERSION:-v3.28.2}"
CALICO_SHA256="${CALICO_SHA256:-be59408bf990e96276f631d2f9285c2a0f9802194c0ad1cecdb6d9c52623a1c8}"
[[ "$KIND_NODE_IMAGE" =~ @sha256:[0-9a-f]{64}$ ]] || { echo "KIND_NODE_IMAGE must be pinned by digest" >&2; exit 2; }
for tool in kind kubectl docker curl; do command -v "$tool" >/dev/null || { echo "missing $tool" >&2; exit 2; }; done
cat >"$PLATFORM_WORK_DIR/kind-config.yaml" <<YAML
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
networking:
  disableDefaultCNI: true
  podSubnet: 192.168.0.0/16
nodes:
  - role: control-plane
    image: ${KIND_NODE_IMAGE}
YAML
# Elasticsearch, Keycloak and the restore Elasticsearch are started with `docker run --ip` on this network. Docker Engine
# (the ubuntu-24.04 runner, 28.x) rejects `--ip` unless the network has a user-configured IPv4 subnet, and the network that
# kind creates itself only pins an IPv6 subnet. Create it first with an explicit IPv4 subnet that holds the pinned
# addresses (kind_address offsets 250, 251 and 252). kind reuses an existing network of this name.
KIND_SUBNET="${KIND_SUBNET:-172.29.250.0/24}"
ensure_kind_network() {
  local have attached
  if docker network inspect "$KIND_NETWORK" >/dev/null 2>&1; then
    have="$(docker network inspect "$KIND_NETWORK" -f '{{range .IPAM.Config}}{{println .Subnet}}{{end}}' | grep -vx '.*:.*' || true)"
    [[ "$have" == "$KIND_SUBNET" ]] && return 0
    attached="$(docker network inspect "$KIND_NETWORK" -f '{{len .Containers}}')"
    if [[ "$attached" != 0 ]]; then
      echo "docker network $KIND_NETWORK exists with subnet '${have:-none}' and $attached attached container(s); expected $KIND_SUBNET" >&2
      return 1
    fi
    docker network rm "$KIND_NETWORK" >/dev/null
  fi
  docker network create --driver bridge --subnet "$KIND_SUBNET" -o com.docker.network.bridge.enable_ip_masquerade=true "$KIND_NETWORK" >/dev/null
}
ensure_kind_network
export KIND_EXPERIMENTAL_DOCKER_NETWORK="$KIND_NETWORK"
kind get clusters | grep -qx "$KIND_CLUSTER" || kind create cluster --name "$KIND_CLUSTER" --config "$PLATFORM_WORK_DIR/kind-config.yaml" --wait 0s
manifest="$PLATFORM_WORK_DIR/calico-${CALICO_VERSION}.yaml"
curl -fsSL "https://raw.githubusercontent.com/projectcalico/calico/${CALICO_VERSION}/manifests/calico.yaml" -o "$manifest"
echo "${CALICO_SHA256}  ${manifest}" | shasum -a 256 -c - >/dev/null || { echo "calico manifest checksum mismatch" >&2; exit 1; }
kubectl --context "kind-${KIND_CLUSTER}" apply -f "$manifest"
kubectl --context "kind-${KIND_CLUSTER}" -n kube-system rollout status daemonset/calico-node --timeout=300s
kubectl --context "kind-${KIND_CLUSTER}" wait --for=condition=Ready node --all --timeout=300s
kubectl --context "kind-${KIND_CLUSTER}" version -o json >"$PLATFORM_WORK_DIR/kubectl-version.json"
echo "kind cluster ${KIND_CLUSTER} ready"
