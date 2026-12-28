#!/bin/sh
# Run from deploy/: ../tests/schema.sh path/to/initial-schema.sql
set -eu
if [ "$#" -ne 1 ] || [ ! -f "$1" ]; then
  echo "Usage: ../tests/schema.sh path/to/initial-schema.sql" >&2
  exit 2
fi
sql_file=$1
tmp_dir=$(mktemp -d "${TMPDIR:-/tmp}/axis-schema.XXXXXXXX")
db_name="axis_schema_$(date +%s)_$$"
created=0
cleanup() {
  status=$?
  trap - EXIT HUP INT TERM
  if [ "$created" = 1 ]; then
    if ! docker compose exec -T postgres dropdb -U axis_admin --if-exists "$db_name"; then
      echo "Could not remove temporary database $db_name" >&2
      status=1
    fi
  fi
  rm -rf "$tmp_dir"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

# An already-current migration must be a no-op.
docker compose run --rm --no-deps core alembic upgrade head

# The generated identifier contains only ASCII letters, digits and underscores.
# Only mark the database for removal after CREATE DATABASE has succeeded.
printf 'CREATE DATABASE %s OWNER axis_core;\n' "$db_name" |
  docker compose exec -T postgres psql -X -v ON_ERROR_STOP=1 -U axis_admin -d postgres
created=1

# The imported objects have the same owning role as the migrated objects.
{ printf '%s\n' 'SET ROLE axis_core;'; cat "$sql_file" "$(dirname "$sql_file")/002_access.sql" "$(dirname "$sql_file")/003_projects.sql" "$(dirname "$sql_file")/004_tasks.sql" "$(dirname "$sql_file")/005_calendar.sql" "$(dirname "$sql_file")/006_series.sql" "$(dirname "$sql_file")/007_readmission.sql" "$(dirname "$sql_file")/008_assignments.sql" "$(dirname "$sql_file")/009_reviews.sql"; printf "UPDATE alembic_version SET version_num='009';\n"; } |
  docker compose exec -T postgres psql -X -v ON_ERROR_STOP=1 -U axis_admin -d "$db_name"

for db in axis "$db_name"; do
  if [ "$db" = axis ]; then label=migrated; else label=sql; fi
  docker compose exec -T postgres pg_dump -U axis_admin -d "$db" --schema-only -O -x > "$tmp_dir/$label.raw"
  sed '/^\\restrict /d; /^\\unrestrict /d' "$tmp_dir/$label.raw" > "$tmp_dir/$label.schema"
  docker compose exec -T postgres psql -X -A -t -v ON_ERROR_STOP=1 -U axis_admin -d "$db" \
    -c 'SELECT version_num FROM alembic_version ORDER BY version_num' > "$tmp_dir/$label.version"
done

diff -u "$tmp_dir/migrated.version" "$tmp_dir/sql.version"
diff -u "$tmp_dir/migrated.schema" "$tmp_dir/sql.schema"
echo 'Schema and Alembic revision match.'
