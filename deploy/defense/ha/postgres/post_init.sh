#!/bin/bash
set -eu
unset PGHOSTADDR || true
export PGHOST=/var/run/postgresql
export PGUSER=axis_admin
export AXIS_DB_PASSWORD
AXIS_DB_PASSWORD=$(cat /run/axis/postgres.password)
metrics_file=/run/axis-metrics/pg.password
if [ ! -f "$metrics_file" ] || [ ! -r "$metrics_file" ] || [ ! -s "$metrics_file" ]; then
  echo "axis_metrics password file is missing or unreadable" >&2
  exit 1
fi
python3 - "$metrics_file" <<'PY'
import pathlib, sys
raw = pathlib.Path(sys.argv[1]).read_text().strip()
if not raw or any(c not in "0123456789abcdef" for c in raw):
    raise SystemExit("axis_metrics password file is not a hex line")
PY
export AXIS_METRICS_PASSWORD
AXIS_METRICS_PASSWORD=$(cat "$metrics_file")
trap 'unset AXIS_DB_PASSWORD AXIS_METRICS_PASSWORD' EXIT
psql --dbname template1 --set ON_ERROR_STOP=1 <<'SQL'
SELECT 'CREATE DATABASE axis OWNER axis_admin'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'axis')\gexec
SQL
psql --dbname axis --set ON_ERROR_STOP=1 --no-psqlrc <<'SQL'
\getenv axis_password AXIS_DB_PASSWORD
CREATE ROLE axis_core LOGIN PASSWORD :'axis_password';
GRANT ALL ON SCHEMA public TO axis_core;
\getenv metrics_password AXIS_METRICS_PASSWORD
SELECT NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'axis_metrics') AS need \gset
\if :need
SET log_statement TO 'none';
SET log_min_error_statement TO panic;
CREATE ROLE axis_metrics LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD :'metrics_password';
\endif
GRANT pg_monitor TO axis_metrics;
GRANT CONNECT ON DATABASE axis TO axis_metrics;
SQL
unset AXIS_DB_PASSWORD AXIS_METRICS_PASSWORD
touch "${PGDATA:-/var/lib/postgresql/data}/.axis-init-complete"
