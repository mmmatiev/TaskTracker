#!/usr/bin/env bash
set -euo pipefail
export PGPASSWORD="$DB_ADMIN_PASSWORD" PGCONNECT_TIMEOUT=3
ready='SELECT true'
if [[ ${DB_REQUIRE_SYNC:-false} == true ]]; then
  ready="SELECT EXISTS (SELECT FROM pg_stat_replication WHERE state = 'streaming' AND sync_state = 'sync')"
fi
for ((attempt=1; attempt<=45; attempt++)); do
  if [[ $(psql -X -qAt --host=db --dbname=postgres --username=tracker_admin -c "$ready" 2>/dev/null) == t ]]; then
    break
  fi
  if (( attempt == 45 )); then
    echo 'database_init_failed reason=primary_unavailable' >&2
    exit 1
  fi
  sleep 2
done
psql -X -q -v ON_ERROR_STOP=1 --host=db --dbname=postgres --username=tracker_admin <<'SQL'
SELECT 'CREATE DATABASE tracker' WHERE NOT EXISTS
    (SELECT FROM pg_database WHERE datname = 'tracker') \gexec
SQL
# Pass the application password through the environment, never through argv.
psql -X -q -v ON_ERROR_STOP=1 --host=db --dbname=tracker --username=tracker_admin <<'SQL'
\getenv app_password DB_APP_PASSWORD
BEGIN;
SELECT 'CREATE ROLE tracker_api LOGIN' WHERE NOT EXISTS
    (SELECT FROM pg_roles WHERE rolname = 'tracker_api') \gexec
ALTER ROLE tracker_api PASSWORD :'app_password';
REVOKE ALL ON DATABASE tracker FROM PUBLIC;
GRANT CONNECT ON DATABASE tracker TO tracker_api;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO tracker_api;
\i /db/schema.sql
GRANT SELECT, INSERT, UPDATE, DELETE ON tasks TO tracker_api;
GRANT SELECT, UPDATE(version) ON task_cache_version TO tracker_api;
GRANT SELECT, INSERT, UPDATE(published_at) ON outbox TO tracker_api;
GRANT SELECT, INSERT ON task_history TO tracker_api;
COMMIT;
SQL
