#!/bin/sh
# Запуск одного профиля журналов из каталога deploy. Проект axis-defense.
# Не делает down и не удаляет тома. Не передаёт принятие лицензии Splunk.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
DEPLOY=$(CDPATH= cd -- "$ROOT/../.." && pwd)
PROFILE=${1:-graylog}
case "$PROFILE" in
  graylog|elk|splunk) ;;
  *)
    echo "usage: ./defense/logs/up.sh [graylog|elk|splunk]" >&2
    exit 2
    ;;
esac
if [ ! -f "$ROOT/.local/env" ]; then
  echo "сначала ./defense/logs/prepare.sh" >&2
  exit 2
fi
set -a
# shellcheck disable=SC1091
. "$ROOT/.local/env"
set +a
export AXIS_LOG_PROFILE="$PROFILE"
cd "$DEPLOY"

stop_profile() {
  name="$1"
  shift
  docker compose -p axis-defense --project-directory "$DEPLOY" \
    -f defense/logs/compose.yaml \
    -f "defense/logs/profiles/${name}.yaml" \
    stop "$@" || true
}

if [ "$PROFILE" != "graylog" ]; then
  stop_profile graylog logs-mongodb logs-datanode logs-graylog logs-bootstrap
fi
if [ "$PROFILE" != "elk" ]; then
  stop_profile elk logs-elasticsearch logs-logstash logs-kibana
fi
if [ "$PROFILE" != "splunk" ]; then
  stop_profile splunk logs-splunk
fi

if [ "$PROFILE" = "splunk" ]; then
  echo "Каталог не принимает лицензию Splunk."
  echo "Если образ требует SPLUNK_START_ARGS=--accept-license, прочитайте лицензию и задайте переменную сами. Повторно запустите уже с ней в своём окружении."
fi

docker compose -p axis-defense --project-directory "$DEPLOY" \
  -f defense/logs/compose.yaml \
  -f "defense/logs/profiles/${PROFILE}.yaml" \
  up -d --no-build
echo "profile=$PROFILE project=axis-defense"
