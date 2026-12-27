#!/bin/sh
# Синтаксис, py_compile и docker compose config --format json. Без sudo, без up/down и без чтения секретов.
set -eu
if (set -o pipefail) 2>/dev/null; then set -o pipefail; fi
HERE=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
DEPLOY=$(CDPATH= cd -- "$HERE/.." && pwd)
ROOT=$(CDPATH= cd -- "$DEPLOY/.." && pwd)

# find -exec, не подстановка $(find): путь с пробелом остаётся одним аргументом.
# set -e снаружи видит код find. sh -n только у sh; у bash — bash -n.
find "$HERE" -name '*.sh' -exec sh -c '
  set -eu
  for file do
    case "$file" in
      */.local/*|*/edge/run/*) continue ;;
    esac
    shebang=$(head -n 1 "$file" || true)
    case "$shebang" in
      *bash*) bash -n "$file" ;;
      *) sh -n "$file" ;;
    esac
  done
' sh {} +

python3 -m py_compile \
  "$HERE/base/demo.py" \
  "$HERE/base/firewall.py" \
  "$HERE/ha/postgres/admit.py" \
  "$HERE/ha/postgres/render_patroni.py" \
  "$HERE/metrics/textfile/firewall.py" \
  "$HERE/metrics/textfile/backup-age.py" \
  "$HERE/logs/alert/receiver.py" \
  "$HERE/logs/alert/redact.py" \
  "$HERE/logs/alert/watcher.py" \
  "$HERE/logs/graylog/bootstrap.py" \
  "$HERE/edge/waf.py" \
  "$ROOT/services/core/axis_core/metrics.py" \
  "$ROOT/services/worker/axis_worker/metrics.py"

export AXIS_PROFILE=defense
export AXIS_ORIGIN=https://127.0.0.1:19464
export AXIS_CACHE_GENERATION=defense-fixture
export AXIS_METRICS_PG_PASSWORD=fixture-not-a-secret
export AXIS_METRICS_REDIS_PASSWORD=fixture-not-a-secret
export GRAFANA_ADMIN_PASSWORD=fixture-not-a-secret
export GRAYLOG_PASSWORD_SECRET=fixture-secret-value
export GRAYLOG_ROOT_PASSWORD_SHA2=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
export ELASTIC_PASSWORD=fixtureelastic
export SPLUNK_PASSWORD=fixturesplunk
export SPLUNK_HEC_TOKEN=fixturehec
export AXIS_DOCKER_LOG_DIR=./defense/logs/inbox/docker
export AXIS_HOST_LOG_DIR=./defense/logs/inbox/host
export AXIS_RECOVERY_TARGET_NAME=marker-demo
export AXIS_RECOVERY_TARGET_TIME=
export AXIS_RECOVERY_ACTION=pause
unset COMPOSE_FILE || true
unset COMPOSE_PROFILES || true
export COMPOSE_PROJECT_NAME=axis-defense
cd "$DEPLOY"

stack="-p axis-defense -f compose.yaml -f defense/base/compose.yaml -f defense/ha/compose.yaml -f defense/edge/compose.yaml -f defense/metrics/compose.yaml -f defense/logs/compose.yaml"

check_profile() {
  export AXIS_LOG_PROFILE="$1"
  # shellcheck disable=SC2086
  docker compose $stack -f "defense/logs/profiles/${1}.yaml" -f defense/wire.yaml config --format json | python3 -c '
import json
import sys

profile = sys.argv[1]
doc = json.load(sys.stdin)
services = doc.get("services") or {}
required = [
    "edge", "web", "core", "mcp", "worker", "haproxy", "waf",
    "postgres", "redis", "rabbitmq", "pg1", "pg2", "mq1", "mq2", "mq3",
    "etcd1", "etcd2", "etcd3", "prometheus", "grafana",
    "fluent-bit", "alert-receiver", "logs-proxy",
]
extra = {
    "graylog": ["logs-graylog", "logs-mongodb", "logs-datanode"],
    "elk": ["logs-elasticsearch", "logs-logstash", "logs-kibana"],
    "splunk": ["logs-splunk"],
}[profile]
missing = [name for name in required + extra if name not in services]
if missing:
    sys.exit("missing services: " + ", ".join(missing))
if doc.get("name") != "axis-defense":
    sys.exit("project name is not axis-defense")

mcp = services["mcp"]
if mcp["environment"].get("AXIS_MCP_BALANCED") != "1" or "haproxy_front" not in mcp["networks"] or "mcp_core" in mcp["networks"]:
    sys.exit("MCP must use HAProxy without a direct Core network")

found = []

def walk(node):
    if isinstance(node, str):
        found.append(node)
    elif isinstance(node, dict):
        for value in node.values():
            walk(value)
    elif isinstance(node, list):
        for value in node:
            walk(value)

walk(doc)
if not any("defense/.local" in item for item in found):
    sys.exit("isolated defense/.local path missing")
for item in found:
    if ".local" not in item:
        continue
    if "defense/.local" in item or "defense/logs/.local" in item:
        continue
    sys.exit("daily .local path: " + item)

published = []

def note(host, port):
    if host != "127.0.0.1":
        sys.exit("published port " + port + " is not loopback")
    published.append(port)

for service in services.values():
    for item in service.get("ports") or []:
        if isinstance(item, dict):
            mode = str(item.get("mode") or "")
            if mode not in ("", "ingress"):
                continue
            port = str(item.get("published") or "")
            if port == "":
                continue
            note(str(item.get("host_ip") or ""), port)
        elif isinstance(item, str):
            body = item.split("/", 1)[0]
            parts = body.split(":")
            if len(parts) == 3:
                note(parts[0], parts[1])
            elif len(parts) == 2:
                note("", parts[0])

if services["edge"].get("ports") or "19465" in published:
    sys.exit("direct ingress bypasses WAF")
ingress = [item for item in services["waf"]["ports"] if item.get("published") == "19464"]
if len(ingress) != 1 or ingress[0]["target"] != 8447 or published.count("19464") != 1:
    sys.exit("expected one WAF entry on port 19464")
if "443" in published:
    sys.exit("daily port 443 is published")
for port in ("19464", "9090", "3000", "9444"):
    if port not in published:
        sys.exit("expected loopback port " + port)
print(profile, "config ok", "ports", ",".join(sorted(set(published), key=int)))
' "$1"
}

check_profile graylog
check_profile elk
check_profile splunk
echo "defense check ok"
