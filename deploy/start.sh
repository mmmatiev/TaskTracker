#!/bin/sh
set -eu
cd "$(dirname "$0")"
./prepare.sh
docker compose config --quiet
docker compose build
docker compose up -d --wait --wait-timeout 150 postgres redis rabbitmq
docker compose run --rm --no-deps core alembic upgrade head
docker compose up -d --wait --wait-timeout 150
docker compose ps
python3 ../tests/smoke.py
