#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mode=${1:-base}
compose=(docker compose -f docker-compose.yml)
case "$mode" in
  base) ;;
  ha) compose+=(-f docker-compose.ha.yml);;
  *) echo 'Укажите base или ha' >&2; exit 2;;
esac
target=172.29.82.10
# Feed just the TCP probe to Python. Distinguish network denial from exec failure.
tcp_api() {
  "${compose[@]}" exec -T api python -c 'import socket,sys; socket.create_connection((sys.argv[1], 5432), timeout=2).close()' "$target"
}
db_counter() {
  iptables -w 5 -nvxL TRACKER_FILTER | awk '/tracker-db-fault/{print $1}'
}
request() {
  curl -sS --max-time 10 -o "$body" -w '%{http_code}' "$@"
}

ip=${TRACKER_URL:-http://127.0.0.1:8080}
body=$(mktemp)
cleanup() {
  ./scripts/firewall.sh unblock-db "$mode"
  rm -f "$body"
}
trap cleanup EXIT
./scripts/firewall.sh apply "$mode"
tcp_api
echo "PASS TCP API → $target:5432"

# Run nc in the web container. Exit 7 identifies a completed probe that was denied.
set +e
"${compose[@]}" exec -T web sh -c 'command -v nc >/dev/null || exit 8; nc -z -w 2 "$1" 5432 || exit 7' sh "$target"
status=$?
set -e
[[ "$status" == 7 ]] || { echo "FAIL TCP web → DB (status=$status)" >&2; exit 1; }
echo "PASS TCP Nginx → $target:5432 заблокирован"

./scripts/firewall.sh block-db "$mode"
data='{"title":"Проверка сетевых правил"}'
code=$(request -H 'Content-Type: application/json' -d "$data" "$ip/api/tasks")
[[ "$code" == 503 ]] || { echo "FAIL ожидался HTTP 503, получен $code" >&2; exit 1; }
hits=$(db_counter)
[[ "$hits" =~ ^[0-9]+$ && "$hits" -gt 0 ]] || { echo 'FAIL счётчик временного правила пуст' >&2; exit 1; }
echo "PASS запись при блокировке HTTP $code, пакетов в счётчике: $hits"
./scripts/firewall.sh show "$mode"
./scripts/firewall.sh unblock-db "$mode"
tcp_api
code=$(request -H 'Content-Type: application/json' -d "$data" "$ip/api/tasks")
[[ "$code" == 201 ]] || { echo "FAIL ожидался HTTP 201, получен $code" >&2; exit 1; }
echo "PASS запись после снятия блокировки HTTP $code"
