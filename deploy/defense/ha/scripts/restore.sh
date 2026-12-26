#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname "$0")/../../.." && pwd)"
# shellcheck disable=SC1091
. ./defense/ha/scripts/guard.sh
guard_project
if [ -z "${AXIS_RECOVERY_TARGET_NAME:-}${AXIS_RECOVERY_TARGET_TIME:-}" ]; then
  echo "Задайте AXIS_RECOVERY_TARGET_NAME или AXIS_RECOVERY_TARGET_TIME." >&2
  exit 1
fi
AXIS_RECOVERY_TARGET_NAME=${AXIS_RECOVERY_TARGET_NAME:-} \
AXIS_RECOVERY_TARGET_TIME=${AXIS_RECOVERY_TARGET_TIME:-} \
AXIS_RECOVERY_ACTION=${AXIS_RECOVERY_ACTION:-pause} \
docker compose -p axis-defense -f compose.yaml -f defense/base/compose.yaml -f defense/ha/compose.yaml --profile restore up -d --no-deps pgrestore
echo "Изолированный экземпляр pgrestore запущен. К кластеру он не подключается."
echo "Проверка: docker compose -p axis-defense -f compose.yaml -f defense/base/compose.yaml -f defense/ha/compose.yaml --profile restore exec pgrestore psql -h /var/run/postgresql -U axis_admin -d axis"
