#!/bin/sh
# Запуск только проекта axis-defense. Daily (проект axis, порт 443) эта команда не трогает.
set -eu
base=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
cd "$base/../.."
unset COMPOSE_FILE COMPOSE_PROFILES
export COMPOSE_PROJECT_NAME=axis-defense
exec docker compose -p axis-defense -f compose.yaml -f defense/base/compose.yaml "$@"
