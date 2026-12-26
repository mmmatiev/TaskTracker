#!/bin/sh
# Стенд уже поднят: sh deploy/defense/run.sh up. Каталог команд — deploy.
# Файлы те же, что у up, wire.yaml последний. CA — defense/.local, не Daily .local.
set -eu
cd "$(dirname "$0")/../.."
unset COMPOSE_FILE || true
unset COMPOSE_PROFILES || true
export COMPOSE_PROJECT_NAME=axis-defense
export AXIS_PROFILE=defense
export AXIS_ORIGIN=https://localhost:19464
CA=defense/.local/ca.crt
WAF=https://localhost:19464

compose() {
    docker compose -p axis-defense \
        -f compose.yaml \
        -f defense/base/compose.yaml \
        -f defense/edge/compose.yaml \
        -f defense/wire.yaml \
        "$@"
}

# Start with a quiet WAF window. Use the same quota for static, API and MCP.
probe() {
    expected=$1
    rule=$2
    shift 2
    actual=$(curl -sS --max-time 10 --cacert "$CA" -o /dev/null -w '%{http_code}' -D "$tmp/headers" "$@")
    echo "HTTP $actual ($rule)"
    test "$actual" = "$expected"
    if [ "$rule" != pass ]; then
        grep -qi "^X-WAF-Rule: $rule" "$tmp/headers"
    fi
}
tmp=$(mktemp -d)
trap 'rm -f "$tmp/headers" "$tmp/body" "$tmp/replicas"; rmdir "$tmp"' EXIT
probe 403 method -X POST "$WAF/api/v1/today"
python3 -c 'import sys; sys.stdout.buffer.write(b"a"*1048577)' >"$tmp/body"
probe 413 size -H 'Content-Type: application/json' --data-binary @"$tmp/body" "$WAF/api/v1/tasks"
probe 200 pass "$WAF/"
probe 401 pass -H 'Content-Type: application/json' -d '{}' "$WAF/mcp"
for i in 1 2 3 4 5 6 7 8; do
    probe 200 pass "$WAF/api/v1/demo/hello"
    awk 'tolower($1) == "x-axis-replica:" {print $2}' "$tmp/headers" >>"$tmp/replicas"
done
test "$(sort -u "$tmp/replicas" | grep -c '^core')" -eq 2
probe 429 rate "$WAF/api/v1/demo/hello"
compose logs --since 2m waf
compose --profile demo up -d acl-allow acl-deny
for client in acl-allow acl-deny; do
    compose --profile demo exec -T "$client" python - "$client" <<'PYTHON'
import socket, ssl, sys
from http.client import HTTPResponse

ctx = ssl.create_default_context(cafile="/run/axis/ca.crt")
for path, ok in [("/", 200), ("/mcp", 401)]:
    for host, port in [("waf", 8447), ("edge", 443)]:
        with socket.create_connection((host, port), 5) as raw:
            with ctx.wrap_socket(raw, server_hostname="localhost") as client:
                client.sendall(f"GET {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n".encode())
                reply = HTTPResponse(client)
                reply.begin()
                print(sys.argv[1], host, path, reply.status)
                assert reply.status == (ok if host == "waf" and sys.argv[1] == "acl-allow" else 403)
PYTHON
done
