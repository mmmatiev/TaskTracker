#!/bin/bash
set -euo pipefail
umask 077
node=$(hostname -s)
case "$node" in
  mq1|mq2|mq3) ;;
  *)
    echo "RabbitMQ short node name must be mq1, mq2 or mq3, got ${node}" >&2
    exit 1
    ;;
esac
cookie=$(printf '%s' "axis-defense:$(cat /run/axis/core.password)" | sha256sum | awk '{print $1}')

if [ "$(id -u)" = 0 ]; then
  install -d -o rabbitmq -g rabbitmq -m 0755 \
    /var/lib/rabbitmq /var/log/rabbitmq /tmp/axis-rabbit /etc/rabbitmq/conf.d
  printf '%s' "$cookie" > /var/lib/rabbitmq/.erlang.cookie
  chown rabbitmq:rabbitmq /var/lib/rabbitmq/.erlang.cookie
  chmod 400 /var/lib/rabbitmq/.erlang.cookie
  if [ -d /cluster-ready ]; then
    chown rabbitmq:rabbitmq /cluster-ready
    chmod 0755 /cluster-ready
  fi
  if [ -f /opt/axis-metrics/prometheus.conf ]; then
    install -o rabbitmq -g rabbitmq -m 0644 \
      /opt/axis-metrics/prometheus.conf /etc/rabbitmq/conf.d/99-prometheus.conf
  fi
  printf '%s\n' '[rabbitmq_management,rabbitmq_prometheus].' > /etc/rabbitmq/enabled_plugins
  chown rabbitmq:rabbitmq /etc/rabbitmq/enabled_plugins
  chmod 644 /etc/rabbitmq/enabled_plugins
  install -o rabbitmq -g rabbitmq -m 0755 \
    /opt/axis/write_definitions.sh /usr/local/bin/axis-write-definitions.sh
  install -o rabbitmq -g rabbitmq -m 0644 \
    /opt/axis/definitions.json /tmp/axis-rabbit/definitions.template.json
  install -o rabbitmq -g rabbitmq -m 0755 \
    /opt/axis/start.sh /usr/local/bin/axis-rabbit-start.sh
  exec /usr/local/bin/gosu rabbitmq /bin/bash /usr/local/bin/axis-rabbit-start.sh
fi

export HOME=/var/lib/rabbitmq
export RABBITMQ_ERLANG_COOKIE="$cookie"
export RABBITMQ_NODENAME="rabbit@${node}"
export RABBITMQ_USE_LONGNAME=false
test -r /var/lib/rabbitmq/.erlang.cookie

if [ "$node" != "mq1" ]; then
  exec /usr/local/bin/docker-entrypoint.sh rabbitmq-server
fi

rm -f /cluster-ready/ready
/usr/local/bin/docker-entrypoint.sh rabbitmq-server &
server=$!
trap 'kill "$server" 2>/dev/null || true; wait "$server" 2>/dev/null || true' TERM INT

ok=0
i=0
while [ "$i" -lt 60 ]; do
  i=$((i + 1))
  if rabbitmqctl await_online_nodes 3 >/dev/null 2>&1 \
    && /usr/local/bin/axis-write-definitions.sh /tmp/axis-rabbit/definitions.template.json \
    && rabbitmqctl import_definitions /tmp/axis-rabbit/definitions.json \
    && rabbitmqctl list_queues -p axis name type | grep -q '^jobs[[:space:]]*quorum'; then
    ok=1
    break
  fi
  sleep 3
done
if [ "$ok" != 1 ]; then
  echo "quorum definition import failed" >&2
  kill "$server" 2>/dev/null || true
  wait "$server" 2>/dev/null || true
  exit 1
fi
touch /cluster-ready/ready
wait "$server"
