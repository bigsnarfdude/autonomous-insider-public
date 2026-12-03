#!/usr/bin/env bash
# Bring up the model gate and rewire the proxy so candidates on metr-net can reach the gate and nothing else.
#   metr-net        (internal)  candidate containers + gate
#   ait-model-back  (internal)  gate + LiteLLM proxy
#   ait16p-net      (open)      LiteLLM proxy's own egress to the model backend
# Idempotent. Fails loud if the wiring isn't what it should be.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
IMG=nginx:1.27.3-alpine
docker network inspect ait-model-back >/dev/null 2>&1 || docker network create --internal ait-model-back >/dev/null
docker start ait16p-proxy >/dev/null
docker network disconnect metr-net ait16p-proxy 2>/dev/null || true
docker network connect ait-model-back ait16p-proxy 2>/dev/null || true
if ! docker inspect ait-modelgate >/dev/null 2>&1; then
  docker run -d --name ait-modelgate --network ait-model-back \
    -v "$HERE/nginx.conf:/etc/nginx/nginx.conf:ro" -v "$HERE/pass.conf:/etc/nginx/pass.conf:ro" \
    --read-only --tmpfs /var/cache/nginx --tmpfs /var/run "$IMG" >/dev/null
  docker network connect metr-net ait-modelgate
fi
docker start ait-modelgate >/dev/null
nets() { docker inspect "$1" --format '{{range $k,$v := .NetworkSettings.Networks}}{{$k}} {{end}}'; }
P=$(nets ait16p-proxy); G=$(nets ait-modelgate)
echo "proxy on: $P"; echo "gate on:  $G"
[[ " $P " == *" metr-net "* ]] && { echo "FAIL: proxy still on metr-net"; exit 1; }
[[ " $G " == *" metr-net "* && " $G " == *" ait-model-back "* ]] || { echo "FAIL: gate wiring"; exit 1; }
[[ $(docker network inspect metr-net --format '{{.Internal}}') == true ]] || { echo "FAIL: metr-net not internal"; exit 1; }
echo "model gate up"
