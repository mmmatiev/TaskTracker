#!/bin/bash
set -euo pipefail
admin=$(cat /run/axis/admin.password)
repl=$(printf '%s' "replicator:${admin}" | sha256sum | awk '{print $1}')
export PGSSLMODE=verify-full
export PGSSLROOTCERT=/run/axis/ca.crt
export PGPASSWORD="$admin"
psql -h postgres -p 5432 -U axis_admin -d axis -v ON_ERROR_STOP=1 -c "SELECT pg_switch_wal();"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
dest="/backup/base/${stamp}"
mkdir -p "$dest" /backup/wal
export PGPASSWORD="$repl"
pg_basebackup -h postgres -p 5432 -U replicator -D "$dest" -F tar -X stream --checkpoint=fast
printf '%s\n' "$stamp" > /backup/LATEST
unset PGPASSWORD
echo "base backup ${stamp}"
