# Sourced by live_phase.sh (phase restore-drill). Bounded restore-to-clean-environment drill:
#   1. start a NEW single-node Elasticsearch 9.5.7 (TLS + auth, run CA) holding no DataObs data,
#   2. restore the snapshot taken by the backup-restore phase into it and verify marker data and migration ledger,
#   3. reinstall DataObs from the staged digests into a new namespace against the new Elasticsearch and check readiness.
# Scope is dataobs-* concrete indices on one node. Nothing here claims multi-node, data-stream or cross-version recovery.
RESTORE_NS="${RESTORE_NAMESPACE:-dataobs-restore}"
ES2_CONTAINER="${ES2_CONTAINER:-dataobs-platform-es-restore}"
ES_IMAGE_PINNED="${ES_IMAGE:-docker.elastic.co/elasticsearch/elasticsearch:9.5.7@sha256:8aa3b18f6a26880f4c2fa1ffb37a48213e201b0b6a1a47412c66b1f5d533de91}"
tls="$PLATFORM_WORK_DIR/tls"
es2_ip="$(kind_address 252)"
kc_ip="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["address"])' "$PLATFORM_WORK_DIR/keycloak.json")"
# Redacts every generated or supplied secret value from stdin (the run only masks them in the runner log, not in uploaded files).
restore_redact() {
  python3 -c '
import os, sys
secrets = [v for v in (os.environ.get(k, "") for k in ("ES2_PASSWORD", "REGISTRY_PASSWORD")) if len(v) >= 4]
secrets += [v for v in os.environ.get("RESTORE_REDACT_VALUES", "").split("\n") if len(v) >= 4]
text = sys.stdin.read()
for value in secrets:
    text = text.replace(value, "[REDACTED]")
sys.stdout.write(text)
'
}
# Capture the restore namespace before restore_cleanup deletes it, only when a check failed. Best effort: never changes a result.
restore_diagnostics() {
  local out="$PHASE_DIAG/restore-drill-namespace.txt" pod
  grep -q '^fail' "$PHASE_CHECKS" 2>/dev/null || return 0
  {
    echo "=== pods, jobs, deployments ==="; "${KCTL[@]}" -n "$RESTORE_NS" get pods,jobs,deploy -o wide
    echo "=== events ==="; "${KCTL[@]}" -n "$RESTORE_NS" get events --sort-by=.lastTimestamp
    echo "=== describe api pod ==="; "${KCTL[@]}" -n "$RESTORE_NS" describe pod -l app.kubernetes.io/component=api
    for pod in $("${KCTL[@]}" -n "$RESTORE_NS" get pods -o name); do
      echo "=== logs $pod ==="; "${KCTL[@]}" -n "$RESTORE_NS" logs "$pod" --all-containers --tail=200
    done
    echo "=== readyz body (a 503 is expected while not ready) ==="
    "${KCTL[@]}" -n "$RESTORE_NS" get --raw "/api/v1/namespaces/${RESTORE_NS}/services/http:${PLATFORM_RELEASE}-dataobs-api:8080/proxy/readyz"
    echo
  } 2>&1 | restore_redact >"$out" || true
}
restore_cleanup() {
  restore_diagnostics || true
  helm --kube-context "$ctx" -n "$RESTORE_NS" uninstall "$PLATFORM_RELEASE" >/dev/null 2>&1 || true
  "${KCTL[@]}" delete namespace "$RESTORE_NS" --wait=false >/dev/null 2>&1 || true
  docker rm -f "$ES2_CONTAINER" >/dev/null 2>&1 || true
}
trap 'restore_cleanup; cleanup' EXIT

start_new_es() {
  openssl req -newkey rsa:3072 -nodes -keyout "$tls/es-restore.key" -out "$tls/es-restore.csr" -subj "/CN=es-restore" 2>/dev/null \
    && printf 'subjectAltName=IP:%s,DNS:localhost\nextendedKeyUsage=serverAuth\nkeyUsage=critical,digitalSignature,keyEncipherment\nauthorityKeyIdentifier=keyid,issuer\n' "$es2_ip" >"$tls/es-restore.ext" \
    && openssl x509 -req -in "$tls/es-restore.csr" -CA "$tls/ca.crt" -CAkey "$tls/ca.key" -CAcreateserial -out "$tls/es-restore.crt" -days 2 -extfile "$tls/es-restore.ext" 2>/dev/null \
    && chmod 644 "$tls/es-restore.crt" "$tls/es-restore.key" || return 1
  docker rm -f "$ES2_CONTAINER" >/dev/null 2>&1 || true
  docker run -d --name "$ES2_CONTAINER" --network "$KIND_NETWORK" --ip "$es2_ip" \
    -e discovery.type=single-node -e xpack.security.enabled=true -e xpack.security.http.ssl.enabled=true \
    -e xpack.security.http.ssl.key=certs/es.key -e xpack.security.http.ssl.certificate=certs/es.crt \
    -e xpack.security.http.ssl.certificate_authorities=certs/ca.crt -e ELASTIC_PASSWORD="$ES2_PASSWORD" -e ES_JAVA_OPTS="-Xms1g -Xmx1g" \
    -e path.repo=/snapshots -v "$PLATFORM_WORK_DIR/snapshots:/snapshots:ro" \
    -v "$tls/es-restore.key:/usr/share/elasticsearch/config/certs/es.key:ro" -v "$tls/es-restore.crt:/usr/share/elasticsearch/config/certs/es.crt:ro" \
    -v "$tls/ca.crt:/usr/share/elasticsearch/config/certs/ca.crt:ro" "$ES_IMAGE_PINNED" >/dev/null || return 1
  for _ in $(seq 1 90); do
    version="$(tls_curl -fsS -u "elastic:${ES2_PASSWORD}" "https://${es2_ip}:9200" 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"]["number"])' 2>/dev/null || true)"
    [[ -n "$version" ]] && break
    sleep 2
  done
  [[ "${version:-}" == "9.5.7" ]]
}
# Generate and mask the password in this shell: run_check captures its command's output, so a mask emitted inside it
# would never reach the runner and could land in the failure detail written to the phase checks.
ES2_PASSWORD="$(random_secret)"; mask "$ES2_PASSWORD"; export ES2_PASSWORD
(umask 077 && printf '%s' "$ES2_PASSWORD" >"$PLATFORM_WORK_DIR/es-restore-password")
run_check "a new Elasticsearch 9.5.7 with TLS and authentication starts" start_new_es

live_py scripts.platform_certification.dr restore-drill --es-url "https://${es2_ip}:9200" --password-file "$PLATFORM_WORK_DIR/es-restore-password" \
  --ca-file "$tls/ca.crt" --checks "$PHASE_CHECKS" --state "$PLATFORM_WORK_DIR/dr-state.json" --run-id "${GITHUB_RUN_ID:-0}" \
  --work-dir "$PLATFORM_WORK_DIR" --manifest "$PLATFORM_WORK_DIR/backup-manifest.json"

reinstall() {
  local fingerprint secret es2_password
  # Read the file written before start_new_es; never rely on variables set inside another run_check subshell.
  [[ -s "$PLATFORM_WORK_DIR/es-restore-password" ]] || { echo "restore Elasticsearch password file is missing" >&2; return 1; }
  es2_password="$(<"$PLATFORM_WORK_DIR/es-restore-password")"
  fingerprint="$(openssl x509 -in "$tls/es-restore.crt" -noout -fingerprint -sha256 | cut -d= -f2 | tr -d : | tr 'A-F' 'a-f')"
  "${KCTL[@]}" create namespace "$RESTORE_NS" --dry-run=client -o yaml | "${KCTL[@]}" apply -f - >/dev/null || return 1
  apply() { "${KCTL[@]}" -n "$RESTORE_NS" create secret generic "$@" --dry-run=client -o yaml | "${KCTL[@]}" apply -f - >/dev/null; }
  apply dataobs-elasticsearch --from-literal=username=elastic --from-literal=password="$es2_password" \
    && apply dataobs-elasticsearch-ca --from-file=ca.crt="$tls/ca.crt" \
    && apply dataobs-elasticsearch-fingerprint --from-literal=fingerprint="$fingerprint" \
    && apply dataobs-oidc --from-literal=client-id=dataobs-console || return 1
  # api_args holds the generated cursor/signing/encryption secrets, created and masked at top level below.
  apply dataobs-api "${api_args[@]}" || return 1
  if [[ -n "${REGISTRY_PASSWORD:-}" ]]; then
    "${KCTL[@]}" -n "$RESTORE_NS" create secret docker-registry dataobs-registry --docker-server=ghcr.io --docker-username="${REGISTRY_USERNAME:?}" \
      --docker-password="$REGISTRY_PASSWORD" --dry-run=client -o yaml | "${KCTL[@]}" apply -f - >/dev/null || return 1
  else
    apply dataobs-registry || return 1
  fi
  python3 "$PHASE_ROOT/scripts/platform_certification/render.py" overlay --supply-chain "$SUPPLY_CHAIN" --elasticsearch-ip "$es2_ip" --keycloak-ip "$kc_ip" \
    --output "$PLATFORM_WORK_DIR/overlay-restore.yaml" || return 1
  helm upgrade --install "$PLATFORM_RELEASE" "$PHASE_ROOT/helm/dataobs" --kube-context "$ctx" -n "$RESTORE_NS" \
    -f "$PHASE_ROOT/helm/dataobs/values-production.yaml" -f "$PLATFORM_WORK_DIR/overlay-restore.yaml" --set-string "telemetry.releaseSha=${TARGET_SHA}" --wait --timeout 12m
}
# Generate and mask every secret here, outside run_check: its output is captured into the uploaded check detail.
api_args=(); RESTORE_REDACT_VALUES=""
for secret in cursor-secret signing-secret encryption-key; do
  value="$(random_secret)"; mask "$value"; RESTORE_REDACT_VALUES+="${value}"$'\n'; export RESTORE_REDACT_VALUES; api_args+=(--from-literal="${secret}=${value}")
done
[[ -z "${REGISTRY_PASSWORD:-}" ]] || mask "$REGISTRY_PASSWORD"
run_check "DataObs reinstalls from the staged digests against the restored Elasticsearch" reinstall
run_check "migration job on the restored data succeeded" "${KCTL[@]}" -n "$RESTORE_NS" wait --for=condition=complete job -l app.kubernetes.io/component=migration --timeout=180s
ready_after_restore() {
  local body
  body="$("${KCTL[@]}" -n "$RESTORE_NS" get --raw "/api/v1/namespaces/${RESTORE_NS}/services/http:${PLATFORM_RELEASE}-dataobs-api:8080/proxy/readyz")" || return 1
  python3 -c 'import json,sys; d=json.loads(sys.argv[1]); assert d["status"]=="ok" and d["migration_status"]["ready"] is True, d' "$body"
}
run_check "reinstalled API is ready and migrations are ready on the restored data" ready_after_restore
python3 - "$PHASE_DETAILS" "$(cat "$PLATFORM_WORK_DIR/dr-state.json" 2>/dev/null || echo '{}')" <<'PY'
import json, sys
state = json.loads(sys.argv[2])
json.dump({"scope": "bounded restore-to-clean-environment drill on ephemeral-ci", "snapshot": state.get("snapshot"), "snapshot_indices": state.get("snapshot_indices"), "marker_digest": state.get("digest"), "migration_records": len(state.get("migration_ids", []))}, open(sys.argv[1], "w"))
PY
