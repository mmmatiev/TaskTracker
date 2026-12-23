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
WAF=https://localhost:19465

compose() {
    docker compose -p axis-defense \
        -f compose.yaml \
        -f defense/base/compose.yaml \
        -f defense/edge/compose.yaml \
        -f defense/wire.yaml \
        "$@"
}

echo "1. Обычный Web на https://localhost:19464, без квоты 10/мин"
curl --fail --silent --show-error --cacert "$CA" https://localhost:19464/ -o /dev/null
echo "web ok"

echo "2. Метрики HAProxy из сети контейнера; сторож WAF только с loopback"
compose exec -T edge wget -q -O - http://haproxy:8404/metrics | head -n 5
curl --fail --silent --show-error http://127.0.0.1:2019/metrics | head -n 5

echo "3. Две реплики, заголовок X-Axis-Replica"
i=0
while [ "$i" -lt 8 ]; do
    curl --silent --show-error --cacert "$CA" -D - https://localhost:19464/api/v1/demo/hello -o /dev/null | awk 'tolower($0) ~ /^x-axis-replica:/ { print }'
    i=$((i + 1))
done

echo "4. WAF: метод, размер, затем чистое окно и 11 запросов"
curl --silent --show-error --cacert "$CA" -D - -o /dev/null "$WAF/api/v1/today" | awk 'tolower($0) ~ /^http\/|^x-waf-rule:/ { print }'
curl --silent --show-error --cacert "$CA" -D - -o /dev/null -X POST "$WAF/api/v1/today" | awk 'tolower($0) ~ /^http\/|^x-waf-rule:/ { print }'
curl --silent --show-error --cacert "$CA" -D - -o /dev/null -X POST -H 'Content-Type: application/json' -d '{"probe":1}' "$WAF/api/v1/tasks" | awk 'tolower($0) ~ /^http\/|^x-waf-rule:/ { print }'
big=$(mktemp "${TMPDIR:-/tmp}/axis-defense-big.XXXXXX")
trap 'rm -f "$big"' EXIT
python3 -c 'import sys; open(sys.argv[1], "wb").write(b"{" + b"a"*1048576 + b"}")' "$big"
curl --silent --show-error --cacert "$CA" -D - -o /dev/null -X POST -H 'Content-Type: application/json' --data-binary @"$big" "$WAF/api/v1/tasks" | awk 'tolower($0) ~ /^http\/|^x-waf-rule:/ { print }'
rm -f "$big"
compose restart waf
i=1
while [ "$i" -le 11 ]; do
    code=$(curl --silent --show-error --cacert "$CA" -o /dev/null -w '%{http_code}' "$WAF/api/v1/demo/hello")
    echo "waf $i $code"
    if [ "$i" -eq 11 ] && [ "$code" != "429" ]; then
        echo "запрос 11: ожидался HTTP 429, получен $code" >&2
        exit 1
    fi
    i=$((i + 1))
done
compose logs --since 2m waf

echo "5. IP ACL с 10.214.61.10 и 10.214.61.20"
compose --profile demo up -d acl-allow acl-deny
compose exec -e SSL_CERT_FILE=/run/axis/ca.crt acl-allow wget -S -O /dev/null https://edge:444/ || true
compose exec -e SSL_CERT_FILE=/run/axis/ca.crt acl-deny wget -S -O /dev/null https://edge:444/ || true
compose exec -e SSL_CERT_FILE=/run/axis/ca.crt acl-allow wget -S -O /dev/null https://edge:444/mcp || true
compose exec -e SSL_CERT_FILE=/run/axis/ca.crt acl-deny wget -S -O /dev/null https://edge:444/mcp || true
