#!/usr/bin/env bash
# Phase "install": render overlay, helm install (migration pre-install hook included), wait for readiness.
# Requires bootstrap_kind.sh, start_elasticsearch.sh and start_keycloak.sh to have run, and SUPPLY_CHAIN=<supply-chain.json>.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
: "${SUPPLY_CHAIN:?path to supply-chain.json}"; : "${TARGET_SHA:?}"
phase_begin install
terminal="$(python3 - "$PHASE_ROOT/helm/dataobs/values-production.yaml" <<'PY'
import sys, yaml
print(yaml.safe_load(open(sys.argv[1]))["migrationJob"]["terminalMigration"])
PY
)"
es_ip="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["address"])' "$PLATFORM_WORK_DIR/elasticsearch.json")"
kc_ip="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["address"])' "$PLATFORM_WORK_DIR/keycloak.json")"
run_check "overlay renders from staged digests" python3 "$PHASE_ROOT/scripts/platform_certification/render.py" overlay \
  --supply-chain "$SUPPLY_CHAIN" --elasticsearch-ip "$es_ip" --keycloak-ip "$kc_ip" --output "$PLATFORM_WORK_DIR/overlay.yaml"
if [[ -n "${REGISTRY_PASSWORD:-}" ]]; then
  mask "$REGISTRY_PASSWORD"
  "${KCTL[@]}" -n "$PLATFORM_NAMESPACE" create secret docker-registry dataobs-registry --docker-server=ghcr.io \
    --docker-username="${REGISTRY_USERNAME:?}" --docker-password="$REGISTRY_PASSWORD" --dry-run=client -o yaml | "${KCTL[@]}" apply -f - >/dev/null
else # local runs use images preloaded into the node; the secret object must still exist for the chart reference
  "${KCTL[@]}" -n "$PLATFORM_NAMESPACE" create secret generic dataobs-registry --dry-run=client -o yaml | "${KCTL[@]}" apply -f - >/dev/null
fi
run_check "helm install with migration hook reaches ready" helm upgrade --install "$PLATFORM_RELEASE" "$PHASE_ROOT/helm/dataobs" \
  --kube-context "kind-${KIND_CLUSTER}" -n "$PLATFORM_NAMESPACE" -f "$PHASE_ROOT/helm/dataobs/values-production.yaml" -f "$PLATFORM_WORK_DIR/overlay.yaml" \
  --set-string "telemetry.releaseSha=${TARGET_SHA}" --wait --timeout 12m
run_check "migration job succeeded" "${KCTL[@]}" -n "$PLATFORM_NAMESPACE" wait --for=condition=complete job -l app.kubernetes.io/component=migration --timeout=120s
for component in api console quality-worker scanner-worker monitor-runtime pathway-worker kafka-observer; do
  run_check "deployment ${component} available" "${KCTL[@]}" -n "$PLATFORM_NAMESPACE" wait --for=condition=available deployment -l "app.kubernetes.io/component=${component}" --timeout=300s
done
run_check "api readyz via service proxy" "${KCTL[@]}" -n "$PLATFORM_NAMESPACE" get --raw "/api/v1/namespaces/${PLATFORM_NAMESPACE}/services/http:${PLATFORM_RELEASE}-dataobs-api:8080/proxy/readyz"
python3 - "$PHASE_DETAILS" "$terminal" "$(helm --kube-context "kind-${KIND_CLUSTER}" -n "$PLATFORM_NAMESPACE" list -o json)" <<'PY'
import json, sys
releases = json.loads(sys.argv[3])
json.dump({"terminal_migration": sys.argv[2], "helm": releases[0] if releases else None, "elasticsearch": "9.5.5 TLS+auth external", "identity_provider": "keycloak realm dataobs"}, open(sys.argv[1], "w"))
PY
phase_end
