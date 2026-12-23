#!/bin/sh
# Общий запуск Defense из корня репозитория: sh deploy/defense/run.sh <команда>
# Рабочий каталог Compose — deploy. Проект axis-defense. Daily (проект axis) не трогает.
# config не читает секреты. up и full сами вызывают prepare и не используют deploy/.local.
# wire.yaml всегда последний -f: include из metrics не слияние.
set -eu
HERE=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
DEPLOY=$(CDPATH= cd -- "$HERE/.." && pwd)
cd "$DEPLOY"

usage() {
  echo "usage: sh deploy/defense/run.sh {config|up|full|owner|ps|down} [graylog|elk|splunk]" >&2
  exit 2
}

runtime_env() {
  export AXIS_PROFILE="${AXIS_PROFILE:-defense}"
  export AXIS_ORIGIN="${AXIS_ORIGIN:-https://127.0.0.1:19464}"
  export AXIS_CACHE_GENERATION="${AXIS_CACHE_GENERATION:-defense-fixture}"
  export AXIS_DOCKER_LOG_DIR="${AXIS_DOCKER_LOG_DIR:-./defense/logs/inbox/docker}"
  export AXIS_HOST_LOG_DIR="${AXIS_HOST_LOG_DIR:-./defense/logs/inbox/host}"
  export AXIS_RECOVERY_TARGET_NAME="${AXIS_RECOVERY_TARGET_NAME:-}"
  export AXIS_RECOVERY_TARGET_TIME="${AXIS_RECOVERY_TARGET_TIME:-}"
  export AXIS_RECOVERY_ACTION="${AXIS_RECOVERY_ACTION:-pause}"
  unset COMPOSE_FILE || true
  unset COMPOSE_PROFILES || true
  export COMPOSE_PROJECT_NAME=axis-defense
}

fixtures() {
  runtime_env
  export AXIS_LOG_PROFILE=graylog
  export AXIS_METRICS_PG_PASSWORD=fixture-not-a-secret
  export AXIS_METRICS_REDIS_PASSWORD=fixture-not-a-secret
  export GRAFANA_ADMIN_PASSWORD=fixture-not-a-secret
  export GRAYLOG_PASSWORD_SECRET=fixture-secret-value
  export GRAYLOG_ROOT_PASSWORD_SHA2=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
  export ELASTIC_PASSWORD=fixtureelastic
  export SPLUNK_PASSWORD=fixturesplunk
  export SPLUNK_HEC_TOKEN=fixturehec
}

# Пароли up/full только из файлов prepare. Значения не печатать.
load_generated() {
  grafana="$HERE/.local/grafana/admin.password"
  metrics_pg="$HERE/.local/metrics/pg.password"
  redis_pw="$HERE/.local/redis/redis.password"
  for secret_file in "$grafana" "$metrics_pg" "$redis_pw"; do
    if [ ! -s "$secret_file" ]; then
      echo "missing generated credential" >&2
      exit 1
    fi
  done
  GRAFANA_ADMIN_PASSWORD=$(awk 'NR==1 { printf "%s", $0; exit }' "$grafana") || exit 1
  AXIS_METRICS_PG_PASSWORD=$(awk 'NR==1 { printf "%s", $0; exit }' "$metrics_pg") || exit 1
  AXIS_METRICS_REDIS_PASSWORD=$(awk 'NR==1 { printf "%s", $0; exit }' "$redis_pw") || exit 1
  if [ -z "$GRAFANA_ADMIN_PASSWORD" ] || [ -z "$AXIS_METRICS_PG_PASSWORD" ] || [ -z "$AXIS_METRICS_REDIS_PASSWORD" ]; then
    echo "empty generated credential" >&2
    exit 1
  fi
  export GRAFANA_ADMIN_PASSWORD AXIS_METRICS_PG_PASSWORD AXIS_METRICS_REDIS_PASSWORD
}

cmd=${1:-}
shift || true
profile=${1:-graylog}
case "$profile" in
  graylog|elk|splunk) ;;
  *) usage ;;
esac

project="-p axis-defense"
light="-f compose.yaml -f defense/base/compose.yaml -f defense/edge/compose.yaml"
full="-f compose.yaml -f defense/base/compose.yaml -f defense/ha/compose.yaml -f defense/edge/compose.yaml -f defense/metrics/compose.yaml -f defense/logs/compose.yaml"
wire="-f defense/wire.yaml"

# Сборка отдельно, затем up --wait базы, Redis и RabbitMQ, и только потом alembic.
# Иначе миграция стартует раньше, чем БД здорова.
bring_up() {
  # shellcheck disable=SC2086
  docker compose $project "$@" $wire build
  # shellcheck disable=SC2086
  docker compose $project "$@" $wire up --wait postgres redis rabbitmq
  # shellcheck disable=SC2086
  docker compose $project "$@" $wire run --rm --no-deps core alembic upgrade head
  # shellcheck disable=SC2086
  docker compose $project "$@" $wire up -d --scale core=2
}

case "$cmd" in
  config)
    fixtures
    for item in graylog elk splunk; do
      export AXIS_LOG_PROFILE="$item"
      # shellcheck disable=SC2086
      docker compose $project $full -f "defense/logs/profiles/${item}.yaml" $wire config --quiet
    done
    ;;
  up)
    runtime_env
    sh "$HERE/prepare.sh"
    load_generated
    bring_up $light
    ;;
  owner)
    # Только уже запущенный core. run --rm здесь не создаёт владельца.
    # init не вызывает reset и не меняет пароль, если запись уже есть.
    if [ ! -t 0 ] || [ ! -t 1 ]; then
      echo "owner init needs a terminal" >&2
      exit 1
    fi
    runtime_env
    # shellcheck disable=SC2086
    docker compose $project $light $wire exec --index 1 -it core python -m axis_core.owner init owner
    ;;
  full)
    runtime_env
    sh "$HERE/prepare.sh"
    sh "$HERE/logs/prepare.sh"
    load_generated
    set -a
    # shellcheck disable=SC1091
    . "$HERE/logs/.local/env"
    set +a
    export AXIS_LOG_PROFILE="$profile"
    bring_up $full -f "defense/logs/profiles/${profile}.yaml"
    ;;
  ps)
    # Один проект, без трёх профилей журналов в одной команде.
    runtime_env
    # shellcheck disable=SC2086
    docker compose $project $full $wire ps -a
    ;;
  down)
    # Тома не удалять: нет -v. Чужой проект axis не трогать.
    runtime_env
    # shellcheck disable=SC2086
    docker compose $project $full $wire down --remove-orphans --timeout 30
    ;;
  *)
    usage
    ;;
esac
