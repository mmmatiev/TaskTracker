#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname "$0")/../../.." && pwd)"
AXIS_PROFILE=defense \
AXIS_ORIGIN=https://defense.invalid \
AXIS_CACHE_GENERATION=stage5-local \
AXIS_RECOVERY_TARGET_NAME=marker_demo \
docker compose -p axis-defense -f compose.yaml -f defense/base/compose.yaml -f defense/ha/compose.yaml config --quiet
echo "compose config: ok"
