#!/bin/sh
# Мини-проверка этапа 9: синтаксис, свои ряды, JSON панелей и docker compose config.
# Контейнеры не запускаются. Пароли в команде фиктивные.
set -eu
METRICS=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
DEPLOY=$(CDPATH= cd -- "$METRICS/../.." && pwd)
ROOT=$(CDPATH= cd -- "$DEPLOY/.." && pwd)

python3 -m py_compile \
  "$ROOT/services/core/axis_core/metrics.py" \
  "$ROOT/services/core/axis_core/http.py" \
  "$ROOT/services/core/axis_core/__main__.py" \
  "$ROOT/services/worker/axis_worker/metrics.py" \
  "$ROOT/services/worker/axis_worker/consumer.py" \
  "$ROOT/services/worker/axis_worker/__main__.py" \
  "$METRICS/textfile/firewall.py" \
  "$METRICS/textfile/backup-age.py"

python3 - "$ROOT" "$METRICS" <<'PY'
import json, pathlib, sys
root, metrics = sys.argv[1], sys.argv[2]
sys.path.insert(0, root + "/services/core")
sys.path.insert(0, root + "/services/worker")
from axis_core.metrics import note_acceptance_conflict, observe_http, render as core_render

class Req:
    method = "GET"
    scope = {"route": type("R", (), {"path": "/api/v1/tasks/{task_id}"})()}
    class url:
        path = "/api/v1/tasks/should-not-appear"

class Resp:
    status_code = 200

observe_http(Req(), Resp(), 0.02)
note_acceptance_conflict()
text = core_render()
if "axis_acceptance_conflicts_total 1" not in text:
    sys.exit("conflict counter missing")
if 'route="/api/v1/tasks/{task_id}"' not in text:
    sys.exit("route template missing")
if "should-not-appear" in text:
    sys.exit("raw id leaked into metrics")
if "axis_outbox_scrape_errors_total" not in text and "axis_outbox_oldest_unsent_seconds" not in text:
    sys.exit("outbox series missing")

from axis_worker.metrics import note_error, note_retry, render as worker_render
note_retry("job")
note_error("invalid")
worker = worker_render()
if 'axis_worker_retries_total{kind="job"} 1' not in worker:
    sys.exit("worker retry missing")
if 'axis_worker_errors_total{kind="invalid"} 1' not in worker:
    sys.exit("worker error missing")
if 'axis_worker_retries_total{kind="session"} 0' not in worker:
    sys.exit("worker session series missing")

for path in pathlib.Path(metrics, "grafana/dashboards").glob("*.json"):
    json.loads(path.read_text())
    print("json", path.name)
print("metrics ok")
PY

printf 'F14 accept 3\nF21 deny 1\n' | python3 "$METRICS/textfile/firewall.py" >/dev/null
python3 "$METRICS/textfile/backup-age.py" 1700000000 >/dev/null

cd "$DEPLOY"
export AXIS_PROFILE=defense
export AXIS_METRICS_PG_PASSWORD=fixture-not-a-secret
export AXIS_METRICS_REDIS_PASSWORD=fixture-not-a-secret
export GRAFANA_ADMIN_PASSWORD=fixture-not-a-secret
docker compose --env-file "$METRICS/fixtures.env" -p axis-defense \
  -f compose.yaml -f defense/edge/compose.yaml -f defense/metrics/compose.yaml config --format json \
  | python3 -c '
import json, sys
doc = json.loads(sys.stdin.read())
if doc.get("name") != "axis-defense":
    sys.exit("project name missing")
services = doc.get("services") or {}
for name in ("prometheus", "grafana", "node-exporter", "postgres-exporter", "postgres-exporter-pg1", "postgres-exporter-pg2", "redis-exporter"):
    if name not in services:
        sys.exit("missing " + name)
if "fixture-not-a-secret" not in json.dumps(doc):
    sys.exit("fixture password missing")

def published(port):
    return str(port.get("published", ""))

def host_ip(port):
    return str(port.get("host_ip") or "")

def ports_of(service):
    return service.get("ports") or []

for name, service in services.items():
    for port in ports_of(service):
        if host_ip(port) in ("", "0.0.0.0", "::", "[::]"):
            sys.exit("bind on all interfaces: " + name)

def has_loopback(service, number):
    return any(published(port) == number and host_ip(port) == "127.0.0.1" for port in ports_of(service))

if not has_loopback(services["prometheus"], "9090") or not has_loopback(services["grafana"], "3000"):
    sys.exit("loopback ports missing")
print("compose config ok", len(services))
'
echo "stage 9 check ok"
