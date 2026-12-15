#!/usr/bin/env bash
# Phase "upgrade": same-version helm upgrade, a rolling restart of every workload and a helm rollback to the pre-upgrade
# revision (no previous release is claimed). Pattern from scripts/deployment/kind_smoke_test.sh and helm_upgrade_test.sh.
# The check names below are a contract with scripts/release/platform_harness_evidence.py; change both together.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
: "${TARGET_SHA:?}"
phase_begin upgrade
ns="$PLATFORM_NAMESPACE"
rev_before="$(helm --kube-context "kind-${KIND_CLUSTER}" -n "$ns" list -o json | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["revision"])')"
digests() { "${KCTL[@]}" -n "$ns" get pods -l "app.kubernetes.io/instance=${PLATFORM_RELEASE}" -o json | python3 -c '
import json, re, sys
out = sorted({c["name"] + "=" + (re.search(r"sha256:[0-9a-f]{64}", c.get("imageID", "")) or [""])[0] for p in json.load(sys.stdin)["items"] if p["status"].get("phase") == "Running" for c in p["status"].get("containerStatuses", [])})
print("\n".join(out))'; }
digests_before="$(digests)"
old_pod="$("${KCTL[@]}" -n "$ns" get pod -l app.kubernetes.io/component=api -o jsonpath='{.items[0].metadata.name}')"
run_check "helm upgrade to the same chart version rolls out" helm upgrade "$PLATFORM_RELEASE" "$PHASE_ROOT/helm/dataobs" \
  --kube-context "kind-${KIND_CLUSTER}" -n "$ns" -f "$PHASE_ROOT/helm/dataobs/values-production.yaml" -f "$PLATFORM_WORK_DIR/overlay.yaml" \
  --set-string "telemetry.releaseSha=${TARGET_SHA}" --set-string "api.podAnnotations.upgrade-run=${GITHUB_RUN_ID:-0}-${GITHUB_RUN_ATTEMPT:-0}" --wait --timeout 12m
rev_after="$(helm --kube-context "kind-${KIND_CLUSTER}" -n "$ns" list -o json | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["revision"])')"
run_check "helm revision advanced by one" test "$rev_after" -eq "$((rev_before + 1))"
run_check "migration job for the new revision succeeded" "${KCTL[@]}" -n "$ns" wait --for=condition=complete job -l app.kubernetes.io/component=migration --timeout=120s
run_check "old api pod replaced" pod_gone "$ns" "$old_pod"
for component in api console quality-worker pathway-worker kafka-observer; do
  run_check "deployment ${component} available after upgrade" "${KCTL[@]}" -n "$ns" wait --for=condition=available deployment -l "app.kubernetes.io/component=${component}" --timeout=300s
done
run_check "running image digests unchanged" test "$(digests)" = "$digests_before"
workload_selector='app.kubernetes.io/component in (api,console,quality-worker,pathway-worker,kafka-observer)'
workload_pods() { "${KCTL[@]}" -n "$ns" get pods -l "$workload_selector" -o name | sort; }
all_gone() { # namespace pod...: every named pod is gone (covers the graceful termination window)
  local n="$1" p; shift
  [[ $# -gt 0 ]] || return 1 # an empty set means nothing was observed, never a pass
  for p in "$@"; do pod_gone "$n" "${p#pod/}" || return 1; done
}
restart_all() {
  "${KCTL[@]}" -n "$ns" rollout restart deployment -l "$workload_selector" || return 1
  for component in api console quality-worker pathway-worker kafka-observer; do
    "${KCTL[@]}" -n "$ns" rollout status deployment -l "app.kubernetes.io/component=${component}" --timeout=300s || return 1
  done
}
pods_before_restart="$(workload_pods)"
# shellcheck disable=SC2086
run_check "rolling restart of every workload completes" restart_all
# shellcheck disable=SC2086
run_check "pre-restart workload pods replaced" all_gone "$ns" $pods_before_restart
for component in api console quality-worker pathway-worker kafka-observer; do
  run_check "deployment ${component} available after restart" "${KCTL[@]}" -n "$ns" wait --for=condition=available deployment -l "app.kubernetes.io/component=${component}" --timeout=300s
done
run_check "running image digests unchanged after restart" test "$(digests)" = "$digests_before"
run_check "helm rollback to the pre-upgrade revision succeeds" helm rollback "$PLATFORM_RELEASE" "$rev_before" \
  --kube-context "kind-${KIND_CLUSTER}" -n "$ns" --wait --timeout 12m
rev_rollback="$(helm --kube-context "kind-${KIND_CLUSTER}" -n "$ns" list -o json | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["revision"])')"
run_check "helm revision advanced by one after rollback" test "$rev_rollback" -eq "$((rev_after + 1))"
run_check "helm release deployed after rollback" test "$(helm --kube-context "kind-${KIND_CLUSTER}" -n "$ns" list -o json | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["status"])')" = deployed
for component in api console quality-worker pathway-worker kafka-observer; do
  run_check "deployment ${component} available after rollback" "${KCTL[@]}" -n "$ns" wait --for=condition=available deployment -l "app.kubernetes.io/component=${component}" --timeout=300s
done
run_check "running image digests unchanged after rollback" test "$(digests)" = "$digests_before"
python3 - "$PHASE_DETAILS" "$rev_before" "$rev_after" "$rev_rollback" <<'PY'
import json, sys
json.dump({"revision_before": int(sys.argv[2]), "revision_after": int(sys.argv[3]), "revision_after_rollback": int(sys.argv[4]), "upgrade_source": None, "scope": "same-version upgrade, rolling restart and Kubernetes-resource rollback only; Elasticsearch migrations are not reversed"}, open(sys.argv[1], "w"))
PY
phase_end
