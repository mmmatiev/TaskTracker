#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname "$0")/../../.." && pwd)"
# shellcheck disable=SC1091
. ./defense/ha/scripts/guard.sh
guard_project
for n in pg1 pg2; do
  if docker compose -p axis-defense -f compose.yaml -f defense/base/compose.yaml -f defense/ha/compose.yaml exec -T "$n" python3 /opt/axis/admit.py force; then
    exit 0
  fi
done
echo "Нет primary. Допуск не записан." >&2
exit 1
