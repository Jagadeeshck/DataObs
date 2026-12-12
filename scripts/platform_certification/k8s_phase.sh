#!/usr/bin/env bash
# Phase "k8s": observed-state report (evidence type kubernetes-report) plus its checks.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
: "${SUPPLY_CHAIN:?}"; : "${TARGET_SHA:?}"
phase_begin k8s
dump="$PLATFORM_WORK_DIR/k8s-dump"; mkdir -p "$dump"; ns="$PLATFORM_NAMESPACE"
"${KCTL[@]}" version -o json >"$dump/version.json"
"${KCTL[@]}" get nodes -o json >"$dump/nodes.json"
"${KCTL[@]}" -n kube-system get pods -o json >"$dump/kube-system-pods.json"
"${KCTL[@]}" -n "$ns" get pods -o json >"$dump/pods.json"
"${KCTL[@]}" -n "$ns" get deployments -o json >"$dump/deployments.json"
"${KCTL[@]}" -n "$ns" get jobs -o json >"$dump/jobs.json"
"${KCTL[@]}" -n "$ns" get networkpolicies -o json >"$dump/networkpolicies.json"
helm --kube-context "kind-${KIND_CLUSTER}" -n "$ns" status "$PLATFORM_RELEASE" -o json >"$dump/helm-status.json"
terminal="$(python3 -c 'import sys,yaml; print(yaml.safe_load(open(sys.argv[1]))["migrationJob"]["terminalMigration"])' "$PHASE_ROOT/helm/dataobs/values-production.yaml")"
if python3 "$PHASE_ROOT/scripts/platform_certification/k8s_report.py" --input-dir "$dump" --supply-chain "$SUPPLY_CHAIN" --terminal-migration "$terminal" \
    --report-output "$PHASE_OUT/kubernetes-report.json" --checks-output "$PHASE_CHECKS"; then :; else printf 'fail\tkubernetes report built\t\n' >>"$PHASE_CHECKS"; fi
python3 -c 'import json,sys; json.dump({"report": "kubernetes-report.json"}, open(sys.argv[1], "w"))' "$PHASE_DETAILS"
phase_end
