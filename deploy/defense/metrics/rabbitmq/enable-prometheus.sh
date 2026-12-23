#!/bin/sh
# Не entrypoint сервиса rabbitmq в полном стенде: там это HAProxy.
# Плагин на mq1..mq3 включает их start.sh. Этот файл остаётся для одиночного брокера.
if [ -f /opt/axis/start.sh ]; then
  if rabbitmq-plugins enable --offline rabbitmq_prometheus; then
    mkdir -p /etc/rabbitmq/conf.d 2>/dev/null || true
    cp /opt/axis-metrics/prometheus.conf /etc/rabbitmq/conf.d/99-prometheus.conf \
      || echo "axis-metrics: prometheus config was not copied" >&2
  else
    echo "axis-metrics: prometheus plugin was not enabled" >&2
  fi
  exec /bin/sh /opt/axis/start.sh "$@"
fi
if [ -x /docker-entrypoint.sh ]; then
  exec /docker-entrypoint.sh "$@"
fi
exec "$@"
