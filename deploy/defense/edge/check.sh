#!/bin/sh
# Syntax and config only. Does not start containers or contact the network.
set -eu
cd "$(dirname "$0")"
sh -n prepare.sh
sh -n tls-rotate.sh
sh -n haproxy-start.sh
sh -n edge-start.sh
sh -n demo.sh
sh -n check.sh
sh -n vms/start.sh
sh -n pods/apply.sh
python3 -m py_compile waf.py
python3 waf.py --self-test
cd ../..
COMPOSE_PROJECT_NAME=axis-defense \
AXIS_PROFILE=defense \
AXIS_ORIGIN=https://localhost:19464 \
AXIS_CACHE_GENERATION=defense-v1 \
docker compose -f compose.yaml -f defense/edge/compose.yaml config --quiet
COMPOSE_PROJECT_NAME=axis-defense \
AXIS_PROFILE=defense \
AXIS_ORIGIN=https://localhost:19464 \
AXIS_CACHE_GENERATION=defense-v1 \
docker compose --profile demo -f compose.yaml -f defense/edge/compose.yaml config --quiet
COMPOSE_PROJECT_NAME=axis-defense \
AXIS_PROFILE=defense \
AXIS_ORIGIN=https://localhost:19464 \
docker compose -f compose.yaml -f defense/base/compose.yaml -f defense/edge/compose.yaml \
    -f defense/wire.yaml -f defense/edge/rotation.yaml config --quiet
echo "edge check OK"
