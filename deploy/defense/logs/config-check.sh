#!/bin/sh
# Проверка слияния с deploy/compose.yaml. Контейнеры не запускает.
# Параметры ниже фиктивные и не являются паролями стенда.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
DEPLOY=$(CDPATH= cd -- "$ROOT/../.." && pwd)
cd "$DEPLOY"
export GRAYLOG_PASSWORD_SECRET=fixture-secret-value
export GRAYLOG_ROOT_PASSWORD_SHA2=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
export ELASTIC_PASSWORD=fixtureelastic
export SPLUNK_PASSWORD=fixturesplunk
export SPLUNK_HEC_TOKEN=fixturehec
export AXIS_DOCKER_LOG_DIR=./defense/logs/inbox/docker
export AXIS_HOST_LOG_DIR=./defense/logs/inbox/host
unset SPLUNK_START_ARGS || true

check_profile() {
  profile="$1"
  export AXIS_LOG_PROFILE="$profile"
  export CHECK_PROFILE="$profile"
  docker compose -p axis-defense --project-directory "$DEPLOY" \
    -f compose.yaml \
    -f defense/logs/compose.yaml \
    -f "defense/logs/profiles/${profile}.yaml" \
    config --format json | python3 -c '
import json
import os
import sys

profile = os.environ["CHECK_PROFILE"]
doc = json.load(sys.stdin)
services = doc.get("services") or {}
required = [
    "edge", "web", "core", "mcp", "worker",
    "postgres", "redis", "rabbitmq",
    "fluent-bit", "alert-receiver", "alert-watcher", "logs-proxy",
]
extra = {
    "graylog": ["logs-mongodb", "logs-datanode", "logs-graylog", "logs-bootstrap"],
    "elk": ["logs-elasticsearch", "logs-logstash", "logs-kibana"],
    "splunk": ["logs-splunk"],
}[profile]
missing = [name for name in required + extra if name not in services]
if missing:
    sys.exit("missing services: " + ", ".join(missing))
if doc.get("name") != "axis-defense":
    sys.exit("project name is not axis-defense")
blob = json.dumps(doc)
if "--accept-license" in blob or "accept-sgt" in blob:
    sys.exit("license acceptance flag is present")
needle = "defense/logs/fluent-bit/outputs/" + profile + ".conf"
sources = []
for vol in services["fluent-bit"].get("volumes") or []:
    if isinstance(vol, str):
        sources.append(vol)
    elif isinstance(vol, dict):
        sources.append(str(vol.get("source", "")))
if not any(needle in source for source in sources):
    sys.exit("fluent-bit output is not " + profile)
forbidden = {
    "2020", "9833", "9216", "9114", "9200", "27017", "12201", "8088",
    "8448", "8999", "9090", "3000", "5601", "8000", "9000", "19464",
}
published = []
for service in services.values():
    for item in service.get("ports") or []:
        if not isinstance(item, dict):
            continue
        host = str(item.get("host_ip") or "")
        port = str(item.get("published") or "")
        if not port:
            continue
        if host != "127.0.0.1":
            sys.exit("published port " + port + " is not loopback (" + (host or "empty") + ")")
        if port in forbidden:
            sys.exit("forbidden published port " + port)
        published.append(port)
if "443" not in published:
    sys.exit("daily edge port 443 missing")
for port in ("9444", "19000", "18000", "15601"):
    if port not in published:
        sys.exit("expected loopback port " + port)
print(profile + " ports=" + ",".join(sorted(set(published), key=int)))
'
}

check_profile graylog
check_profile elk
check_profile splunk
echo "config ok"
