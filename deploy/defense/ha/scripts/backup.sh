#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname "$0")/../../.." && pwd)"
# shellcheck disable=SC1091
. ./defense/ha/scripts/guard.sh
guard_project
docker compose -p axis-defense -f compose.yaml -f defense/base/compose.yaml -f defense/ha/compose.yaml --profile backup run --rm --no-deps pgbackup
