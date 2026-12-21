#!/bin/bash
set -eu
unset PGHOSTADDR || true
export PGHOST=/var/run/postgresql
export PGUSER=axis_admin
export AXIS_DB_PASSWORD
AXIS_DB_PASSWORD=$(cat /run/axis/postgres.password)
psql --dbname template1 --set ON_ERROR_STOP=1 <<'SQL'
SELECT 'CREATE DATABASE axis OWNER axis_admin'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'axis')\gexec
SQL
psql --dbname axis --set ON_ERROR_STOP=1 <<'SQL'
\getenv axis_password AXIS_DB_PASSWORD
CREATE ROLE axis_core LOGIN PASSWORD :'axis_password';
GRANT ALL ON SCHEMA public TO axis_core;
SQL
touch "${PGDATA:-/var/lib/postgresql/data}/.axis-init-complete"
