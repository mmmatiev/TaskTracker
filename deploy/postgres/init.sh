#!/bin/bash
set -eu
export AXIS_DB_PASSWORD="$(cat /run/axis/postgres.password)"
psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set ON_ERROR_STOP=1 <<'SQL'
\getenv axis_password AXIS_DB_PASSWORD
CREATE ROLE axis_core LOGIN PASSWORD :'axis_password';
GRANT ALL ON SCHEMA public TO axis_core;
SQL
unset AXIS_DB_PASSWORD
touch "$PGDATA/.axis-init-complete"
