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
kind get clusters | grep -qx "$KIND_CLUSTER" || kind create cluster --name "$KIND_CLUSTER" --config "$PLATFORM_WORK_DIR/kind-config.yaml" --wait 0s
manifest="$PLATFORM_WORK_DIR/calico-${CALICO_VERSION}.yaml"
curl -fsSL "https://raw.githubusercontent.com/projectcalico/calico/${CALICO_VERSION}/manifests/calico.yaml" -o "$manifest"
echo "${CALICO_SHA256}  ${manifest}" | shasum -a 256 -c - >/dev/null || { echo "calico manifest checksum mismatch" >&2; exit 1; }
kubectl --context "kind-${KIND_CLUSTER}" apply -f "$manifest"
kubectl --context "kind-${KIND_CLUSTER}" -n kube-system rollout status daemonset/calico-node --timeout=300s
kubectl --context "kind-${KIND_CLUSTER}" wait --for=condition=Ready node --all --timeout=300s
kubectl --context "kind-${KIND_CLUSTER}" version -o json >"$PLATFORM_WORK_DIR/kubectl-version.json"
echo "kind cluster ${KIND_CLUSTER} ready"
