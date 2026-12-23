#!/bin/sh
# Учебные события и пороги без Docker. Секрет в примере — фиктивная строка фильтра.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
INBOX="$ROOT/inbox"
CMD=${1:-all}

rewrite() {
  node="$1"
  service="$2"
  shift 2
  mkdir -p "$INBOX/$node"
  file="$INBOX/$node/$service.jsonl"
  : >"$file"
  for line in "$@"; do
    printf '%s\n' "$line" >>"$file"
  done
}

case "$CMD" in
  clean)
    find "$INBOX" -name '*.jsonl' -delete
    echo "cleaned $INBOX"
    ;;
  sources|alert|warning|redact|rules|all)
    ;;
  search)
    cat <<'EOF'
Graylog, после входа через https://127.0.0.1:19000 (CA: deploy/defense/logs/.local/certs/ca.crt):
  curl -sk --cacert defense/logs/.local/certs/ca.crt -u "admin:$(cat defense/logs/.local/graylog.password)" \
    "https://127.0.0.1:19000/api/search/universal/relative?query=service:haproxy&range=3600&limit=20"
ELK, после индексации:
  curl -sk --cacert defense/logs/.local/certs/ca.crt -u "elastic:$(cat <(awk -F= '$1=="ELASTIC_PASSWORD"{print $2}' defense/logs/.local/env))" \
    "https://127.0.0.1:15601/"
Splunk, только если оператор сам принял лицензию:
  открыть https://127.0.0.1:18000 и выполнить index=main sourcetype=axis:log
Приёмник:
  curl -sk --cacert defense/logs/.local/certs/ca.crt https://127.0.0.1:9444/received
EOF
    exit 0
    ;;
  *)
    echo "usage: ./defense/logs/demo.sh [sources|alert|warning|redact|rules|search|all|clean]" >&2
    exit 2
    ;;
esac

if [ "$CMD" = "sources" ] || [ "$CMD" = "all" ]; then
  python3 - "$INBOX" <<'PY'
import json
import pathlib
import sys
inbox = pathlib.Path(sys.argv[1])
rows = [
    ("A", "core", "core-1", "ok"),
    ("A", "patroni", "pg1", "ok"),
    ("A", "postgres", "pg1", "ok"),
    ("A", "etcd", "etcd1", "ok"),
    ("A", "rabbitmq", "mq1", "ok"),
    ("A", "linux", "A", "ok"),
    ("A", "docker", "A", "ok"),
    ("A", "firewall", "A", "allow"),
    ("A", "fluent-bit", "A", "ok"),
    ("B", "core", "core-2", "ok"),
    ("B", "patroni", "pg2", "ok"),
    ("B", "postgres", "pg2", "ok"),
    ("B", "etcd", "etcd2", "ok"),
    ("B", "rabbitmq", "mq2", "ok"),
    ("B", "linux", "B", "ok"),
    ("B", "docker", "B", "ok"),
    ("B", "firewall", "B", "allow"),
    ("B", "fluent-bit", "B", "ok"),
    ("C", "edge", "edge", "ok"),
    ("C", "haproxy", "http", "ok"),
    ("C", "haproxy-db", "db", "ok"),
    ("C", "web", "web", "ok"),
    ("C", "mcp", "mcp", "ok"),
    ("C", "worker", "worker", "ok"),
    ("C", "redis", "redis", "ok"),
    ("C", "etcd", "etcd3", "ok"),
    ("C", "rabbitmq", "mq3", "ok"),
    ("C", "linux", "C", "ok"),
    ("C", "docker", "C", "ok"),
    ("C", "firewall", "C", "allow"),
    ("C", "fluent-bit", "C", "ok"),
    ("D", "prometheus", "prometheus", "ok"),
    ("D", "grafana", "grafana", "ok"),
    ("D", "graylog", "graylog", "ok"),
    ("D", "mongodb", "mongodb", "ok"),
    ("D", "datanode", "datanode", "ok"),
    ("D", "elasticsearch", "elasticsearch", "ok"),
    ("D", "logstash", "logstash", "ok"),
    ("D", "kibana", "kibana", "ok"),
    ("D", "splunk", "splunk", "ok"),
    ("D", "alert-receiver", "alert-receiver", "ok"),
    ("D", "fluent-bit", "D", "ok"),
    ("D", "linux", "D", "ok"),
    ("D", "docker", "D", "ok"),
    ("D", "firewall", "D", "allow"),
]
for node, service, instance, outcome in rows:
    path = inbox / node / f"{service}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    event = {
        "ts": "2026-12-21T09:00:00Z",
        "node": node,
        "service": service,
        "instance": instance,
        "outcome": outcome,
        "correlation_id": f"src-{node}-{service}-{instance}",
        "message": f"{service} {instance} on {node}",
    }
    path.write_text(json.dumps(event, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"sources={len(rows)}")
PY
fi

if [ "$CMD" = "alert" ] || [ "$CMD" = "all" ]; then
  rewrite C haproxy-checks \
    '{"ts":"2026-12-21T10:00:00Z","node":"C","service":"haproxy","instance":"http","check":"core","replica":"core-1","outcome":"down","correlation_id":"demo-down-1","message":"Server core_api/core-1 is DOWN, reason: Layer4 timeout"}' \
    '{"ts":"2026-12-21T10:02:00Z","node":"C","service":"haproxy","instance":"http","check":"core","replica":"core-1","outcome":"down","correlation_id":"demo-down-2","message":"Server core_api/core-1 is DOWN, reason: Layer4 timeout"}' \
    '{"ts":"2026-12-21T10:03:00Z","node":"C","service":"haproxy","instance":"http","check":"core","replica":"core-1","outcome":"up","correlation_id":"demo-up-1","message":"Server core_api/core-1 is UP"}' \
    '{"ts":"2026-12-21T10:00:30Z","node":"C","service":"haproxy","instance":"http","check":"core","replica":"core-2","outcome":"down","correlation_id":"demo-down-core-2","message":"Server core_api/core-2 is DOWN, reason: Layer4 timeout"}'
  echo "alert fixture written"
fi

if [ "$CMD" = "warning" ] || [ "$CMD" = "all" ]; then
  python3 - "$INBOX/A/auth.jsonl" <<'PY'
import json
import pathlib
import sys
path = pathlib.Path(sys.argv[1])
path.parent.mkdir(parents=True, exist_ok=True)
lines = []
for index, second in enumerate((0, 10, 20, 30, 40), 1):
    lines.append(json.dumps({
        "ts": f"2026-12-21T10:05:{second:02d}Z",
        "node": "A",
        "service": "core",
        "instance": "core-1",
        "event": "auth_failure",
        "account": "demo-owner",
        "outcome": "deny",
        "correlation_id": f"demo-auth-{index}",
        "message": "authentication denied",
    }))
for index, second in enumerate((0, 15), 1):
    lines.append(json.dumps({
        "ts": f"2026-12-21T10:06:{second:02d}Z",
        "node": "B",
        "service": "core",
        "instance": "core-2",
        "event": "auth_failure",
        "account": "other-account",
        "outcome": "deny",
        "correlation_id": f"demo-auth-other-{index}",
        "message": "authentication denied",
    }))
path.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("warning fixture written")
PY
fi

if [ "$CMD" = "redact" ] || [ "$CMD" = "all" ]; then
  python3 - "$ROOT" "$INBOX/D/redact.jsonl" <<'PY'
import json
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(sys.argv[1]) / "alert"))
import redact
raw = '{"service":"core","message":"login password=fixture-secret-value token=fixture-token-value","authorization":"Bearer fixture-token-value"}'
filtered = redact.scrub(raw)
for secret in ("fixture-secret-value", "fixture-token-value", "Bearer fixture-token-value"):
    if secret in filtered:
        raise SystemExit("redact kept " + secret)
path = pathlib.Path(sys.argv[2])
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps({
    "ts": "2026-12-21T10:07:00Z",
    "node": "D",
    "service": "core",
    "instance": "core-1",
    "outcome": "deny",
    "correlation_id": "demo-redact",
    "message": "login password=fixture-secret-value token=fixture-token-value",
    "authorization": "Bearer fixture-token-value",
}, ensure_ascii=False) + "\n", encoding="utf-8")
print(filtered)
PY
fi

if [ "$CMD" = "rules" ] || [ "$CMD" = "all" ]; then
  found=$(python3 "$ROOT/alert/watcher.py" --once --dry-run --inbox "$INBOX" --state "$ROOT/.local/rules-empty.jsonl")
  printf '%s\n' "$found"
  printf '%s\n' "$found" | python3 -c '
import json, sys
rules = set()
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    rules.add(json.loads(line)["rule"])
need = {"core_check_down_2m", "core_check_recovered", "auth_failure_5_per_minute"}
missing = need - rules
if missing:
    raise SystemExit("missing rules: " + ", ".join(sorted(missing)))
print("rules ok")
'
fi
