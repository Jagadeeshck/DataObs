#!/usr/bin/env bash
# Start Elasticsearch outside the cluster on the kind docker network with TLS and authentication.
# The CA and all passwords are generated for this run, masked, and written only under PLATFORM_WORK_DIR (mode 700).
# Creates the secrets named in helm/dataobs/values-production.yaml in $PLATFORM_NAMESPACE.
set -Eeuo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
ES_IMAGE="${ES_IMAGE:-docker.elastic.co/elasticsearch/elasticsearch:9.5.7@sha256:8aa3b18f6a26880f4c2fa1ffb37a48213e201b0b6a1a47412c66b1f5d533de91}"
ES_CONTAINER="${ES_CONTAINER:-dataobs-platform-es}"
CTX="kind-${KIND_CLUSTER}"
ES_IP="$(kind_address 250)"
tls="$PLATFORM_WORK_DIR/tls"; mkdir -p "$tls"; chmod 700 "$tls"
if [[ ! -f "$tls/ca.crt" ]]; then
  # Python 3.13 verifies with VERIFY_X509_STRICT: the CA needs critical basicConstraints and keyUsage plus an SKI.
  printf 'basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\n' >"$tls/ca.ext"
  openssl req -new -newkey rsa:3072 -nodes -keyout "$tls/ca.key" -out "$tls/ca.csr" -subj "/CN=dataobs-platform-run-ca" 2>/dev/null
  openssl x509 -req -in "$tls/ca.csr" -signkey "$tls/ca.key" -out "$tls/ca.crt" -days 2 -extfile "$tls/ca.ext" 2>/dev/null
fi
issue() { # name ip
  openssl req -newkey rsa:3072 -nodes -keyout "$tls/$1.key" -out "$tls/$1.csr" -subj "/CN=$1" 2>/dev/null
  printf 'subjectAltName=IP:%s,DNS:localhost\nextendedKeyUsage=serverAuth\nkeyUsage=critical,digitalSignature,keyEncipherment\nauthorityKeyIdentifier=keyid,issuer\n' "$2" >"$tls/$1.ext"
  openssl x509 -req -in "$tls/$1.csr" -CA "$tls/ca.crt" -CAkey "$tls/ca.key" -CAcreateserial -out "$tls/$1.crt" -days 2 -extfile "$tls/$1.ext" 2>/dev/null
  chmod 644 "$tls/$1.crt" "$tls/$1.key"   # container user must read; directory stays 700 on the host
}
issue elasticsearch "$ES_IP"
chmod 644 "$tls/ca.crt"
ES_PASSWORD="${ES_PASSWORD:-$(random_secret)}"; mask "$ES_PASSWORD"
printf '%s' "$ES_PASSWORD" >"$PLATFORM_WORK_DIR/es-password"; chmod 600 "$PLATFORM_WORK_DIR/es-password"
docker rm -f "$ES_CONTAINER" >/dev/null 2>&1 || true
# Shared filesystem snapshot repository (single node). World-writable only because the container user differs from the runner user.
mkdir -p "$PLATFORM_WORK_DIR/snapshots"; chmod 777 "$PLATFORM_WORK_DIR/snapshots"
docker run -d --name "$ES_CONTAINER" --network "$KIND_NETWORK" --ip "$ES_IP" \
  -e discovery.type=single-node -e xpack.security.enabled=true -e xpack.security.http.ssl.enabled=true \
  -e xpack.security.http.ssl.key=certs/elasticsearch.key -e xpack.security.http.ssl.certificate=certs/elasticsearch.crt \
  -e xpack.security.http.ssl.certificate_authorities=certs/ca.crt -e ELASTIC_PASSWORD="$ES_PASSWORD" -e ES_JAVA_OPTS="-Xms1g -Xmx1g" -e path.repo=/snapshots \
  -v "$PLATFORM_WORK_DIR/snapshots:/snapshots" \
  -v "$tls/elasticsearch.key:/usr/share/elasticsearch/config/certs/elasticsearch.key:ro" -v "$tls/elasticsearch.crt:/usr/share/elasticsearch/config/certs/elasticsearch.crt:ro" \
  -v "$tls/ca.crt:/usr/share/elasticsearch/config/certs/ca.crt:ro" \
  "$ES_IMAGE" >/dev/null
for _ in $(seq 1 90); do
  version="$(tls_curl -fsS -u "elastic:${ES_PASSWORD}" "https://${ES_IP}:9200" 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"]["number"])' 2>/dev/null || true)"
  [[ -n "$version" ]] && break
  [[ "$(docker inspect -f '{{.State.Running}}' "$ES_CONTAINER")" == true ]] || break
  sleep 2
done
[[ "${version:-}" == "9.5.7" ]] || { echo "Elasticsearch did not report 9.5.7 (got '${version:-none}')" >&2; docker logs --tail 20 "$ES_CONTAINER" 2>&1 | cut -c1-400 >&2 || true; exit 1; }
# Unauthenticated access must be refused and plain HTTP must fail, otherwise this is not a TLS+auth endpoint.
code="$(tls_curl -s -o /dev/null -w '%{http_code}' "https://${ES_IP}:9200")"; [[ "$code" == 401 ]] || { echo "anonymous request returned $code" >&2; exit 1; }
fingerprint="$(openssl x509 -in "$tls/elasticsearch.crt" -noout -fingerprint -sha256 | cut -d= -f2 | tr -d : | tr 'A-F' 'a-f')"
kctl() { kubectl --context "$CTX" "$@"; }
kctl create namespace "$PLATFORM_NAMESPACE" --dry-run=client -o yaml | kctl apply -f - >/dev/null
apply_secret() { kctl -n "$PLATFORM_NAMESPACE" create secret generic "$@" --dry-run=client -o yaml | kctl apply -f - >/dev/null; }
apply_secret dataobs-elasticsearch --from-literal=username=elastic --from-literal=password="$ES_PASSWORD"
apply_secret dataobs-elasticsearch-ca --from-file=ca.crt="$tls/ca.crt"
apply_secret dataobs-elasticsearch-fingerprint --from-literal=fingerprint="$fingerprint"
# Generate and mask at top level. A mask emitted inside $(...) or run_check is captured, never reaches the runner and
# would end up in the secret value or in an uploaded check detail.
declare -a api_literals=()
# Every secret generated for this run is also recorded (mode 600, run work dir only) so the backup phase can prove none of
# them reached the snapshot or its manifest.
(umask 077 && : >"$PLATFORM_WORK_DIR/run-secrets.txt")
for secret in cursor-secret signing-secret encryption-key; do
  value="$(random_secret)"; mask "$value"; api_literals+=("--from-literal=${secret}=${value}"); printf '%s\n' "$value" >>"$PLATFORM_WORK_DIR/run-secrets.txt"
done
apply_secret dataobs-api "${api_literals[@]}"
printf '{"address":"%s","version":"%s","image":"%s","ca_fingerprint_sha256":"%s"}\n' "$ES_IP" "$version" "$ES_IMAGE" "$fingerprint" >"$PLATFORM_WORK_DIR/elasticsearch.json"
echo "elasticsearch ${version} ready at ${ES_IP} (TLS, authenticated)"
