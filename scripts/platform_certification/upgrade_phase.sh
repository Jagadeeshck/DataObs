#!/usr/bin/env bash
# Phase "upgrade": same-version helm upgrade (no previous release is claimed). Pattern from scripts/deployment/kind_smoke_test.sh.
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
for component in api console quality-worker scanner-worker monitor-runtime pathway-worker kafka-observer; do
  run_check "deployment ${component} available after upgrade" "${KCTL[@]}" -n "$ns" wait --for=condition=available deployment -l "app.kubernetes.io/component=${component}" --timeout=300s
done
run_check "running image digests unchanged" test "$(digests)" = "$digests_before"
python3 - "$PHASE_DETAILS" "$rev_before" "$rev_after" <<'PY'
import json, sys
json.dump({"revision_before": int(sys.argv[2]), "revision_after": int(sys.argv[3]), "upgrade_source": None, "scope": "same-version upgrade only"}, open(sys.argv[1], "w"))
PY
phase_end
