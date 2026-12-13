#!/usr/bin/env bash
# Start Keycloak outside the cluster on the kind docker network (TLS from the run CA) with the committed realm template.
# Passwords are generated for this run, masked, and written only under PLATFORM_WORK_DIR (mode 700/600).
set -Eeuo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
KC_IMAGE="${KC_IMAGE:-quay.io/keycloak/keycloak:26.0.7@sha256:4388e2379b7e870a447adbe7b80bd61f5fbf04e925832b19669fda4957f05a81}"
KC_CONTAINER="${KC_CONTAINER:-dataobs-platform-keycloak}"
CONSOLE_ORIGIN="${CONSOLE_ORIGIN:-https://console.dataobs-platform.invalid}"
CTX="kind-${KIND_CLUSTER}"
tls="$PLATFORM_WORK_DIR/tls"; [[ -f "$tls/ca.crt" ]] || { echo "run start_elasticsearch.sh first (it creates the run CA)" >&2; exit 2; }
KC_IP="$(kind_address 251)"
openssl req -newkey rsa:3072 -nodes -keyout "$tls/keycloak.key" -out "$tls/keycloak.csr" -subj "/CN=keycloak" 2>/dev/null
printf 'subjectAltName=IP:%s,DNS:localhost\nextendedKeyUsage=serverAuth\nkeyUsage=critical,digitalSignature,keyEncipherment\nauthorityKeyIdentifier=keyid,issuer\n' "$KC_IP" >"$tls/keycloak.ext"
openssl x509 -req -in "$tls/keycloak.csr" -CA "$tls/ca.crt" -CAkey "$tls/ca.key" -CAcreateserial -out "$tls/keycloak.crt" -days 2 -extfile "$tls/keycloak.ext" 2>/dev/null
chmod 644 "$tls/keycloak.crt" "$tls/keycloak.key"
admin_password="$(random_secret)"; mask "$admin_password"
(umask 077 && printf '%s\n' "$admin_password" >>"$PLATFORM_WORK_DIR/run-secrets.txt")
declare -a sets=("CONSOLE_ORIGIN=${CONSOLE_ORIGIN}")
: >"$PLATFORM_WORK_DIR/keycloak-users.env"; chmod 600 "$PLATFORM_WORK_DIR/keycloak-users.env"
for name in PLATFORM_ADMIN TENANT_A TENANT_B TENANT_C TENANT_A_REQUESTER TENANT_A_APPROVER_1 TENANT_A_APPROVER_2 TENANT_B_APPROVER; do
  value="$(random_secret)"; mask "$value"; sets+=("PASSWORD_${name}=${value}"); printf 'PASSWORD_%s=%s\n' "$name" "$value" >>"$PLATFORM_WORK_DIR/keycloak-users.env"
done
# TOTP secrets for the privileged-access step-up users (run-scoped, kept only under PLATFORM_WORK_DIR like the passwords).
for name in TENANT_A_REQUESTER TENANT_A_APPROVER_1 TENANT_A_APPROVER_2 TENANT_B_APPROVER; do
  value="$(random_secret)"; mask "$value"; sets+=("OTP_SECRET_${name}=${value}"); printf 'OTP_SECRET_%s=%s\n' "$name" "$value" >>"$PLATFORM_WORK_DIR/keycloak-users.env"
done
import_dir="$PLATFORM_WORK_DIR/keycloak-import"; mkdir -p "$import_dir"; chmod 755 "$import_dir"
args=(); for item in "${sets[@]}"; do args+=(--set "$item"); done
python3 "$ROOT/scripts/platform_certification/render.py" realm --template "$ROOT/tests/platform/keycloak-realm.json.tmpl" "${args[@]}" --output "$import_dir/dataobs-realm.json"
chmod 644 "$import_dir/dataobs-realm.json"
docker rm -f "$KC_CONTAINER" >/dev/null 2>&1 || true
docker run -d --name "$KC_CONTAINER" --network "$KIND_NETWORK" --ip "$KC_IP" \
  -e KC_BOOTSTRAP_ADMIN_USERNAME=admin -e KC_BOOTSTRAP_ADMIN_PASSWORD="$admin_password" \
  -v "$tls/keycloak.crt:/certs/tls.crt:ro" -v "$tls/keycloak.key:/certs/tls.key:ro" -v "$import_dir:/opt/keycloak/data/import:ro" \
  "$KC_IMAGE" start --import-realm --http-enabled=false --https-port=8443 \
  --https-certificate-file=/certs/tls.crt --https-certificate-key-file=/certs/tls.key --hostname="https://${KC_IP}:8443" --hostname-strict=true >/dev/null
issuer="https://${KC_IP}:8443/realms/dataobs"
for _ in $(seq 1 90); do
  [[ "$(docker inspect -f '{{.State.Running}}' "$KC_CONTAINER")" == true ]] || break
  if tls_curl -fsS "${issuer}/.well-known/openid-configuration" >"$PLATFORM_WORK_DIR/oidc-discovery.json" 2>/dev/null; then ready=1; break; fi; sleep 3
done
[[ "${ready:-0}" == 1 ]] || { echo "keycloak realm not ready" >&2; docker logs --tail 20 "$KC_CONTAINER" 2>&1 | cut -c1-400 >&2 || true; exit 1; }
rm -f "$import_dir/dataobs-realm.json"   # rendered file holds the user passwords
python3 - "$PLATFORM_WORK_DIR/oidc-discovery.json" "$issuer" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1]))
assert doc["issuer"] == sys.argv[2], doc["issuer"]
assert "S256" in doc.get("code_challenge_methods_supported", []), "PKCE S256 not advertised"
PY
kubectl --context "$CTX" create namespace "$PLATFORM_NAMESPACE" --dry-run=client -o yaml | kubectl --context "$CTX" apply -f - >/dev/null
kubectl --context "$CTX" -n "$PLATFORM_NAMESPACE" create secret generic dataobs-oidc --from-literal=client-id=dataobs-console --dry-run=client -o yaml | kubectl --context "$CTX" apply -f - >/dev/null
printf '{"address":"%s","issuer":"%s","image":"%s","client_id":"dataobs-console","audience":"dataobs-api"}\n' "$KC_IP" "$issuer" "$KC_IMAGE" >"$PLATFORM_WORK_DIR/keycloak.json"
echo "keycloak ready at ${issuer}"
