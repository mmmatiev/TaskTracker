#!/bin/bash
set -euo pipefail
if getent hosts etcd1 >/dev/null 2>&1 || getent hosts pg1 >/dev/null 2>&1; then
  echo "Контейнер восстановления видит живой кластер. Запуск остановлен." >&2
  exit 1
fi
test -f /backup/LATEST
stamp=$(tr -cd '0-9TZ' < /backup/LATEST)
test -n "$stamp"
src="/backup/base/${stamp}"
test -f "${src}/base.tar"
name=${AXIS_RECOVERY_TARGET_NAME:-}
time_target=${AXIS_RECOVERY_TARGET_TIME:-}
action=${AXIS_RECOVERY_ACTION:-pause}
case "$action" in
  pause|promote|shutdown) ;;
  *) echo "Некорректное AXIS_RECOVERY_ACTION" >&2; exit 1 ;;
esac
if [ -n "$name" ] && ! printf '%s' "$name" | grep -Eq '^[A-Za-z0-9_]+$'; then
  echo "Некорректное AXIS_RECOVERY_TARGET_NAME" >&2
  exit 1
fi
if [ -n "$time_target" ] && ! printf '%s' "$time_target" | grep -Eq '^[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9:.+-]+$'; then
  echo "Некорректное AXIS_RECOVERY_TARGET_TIME" >&2
  exit 1
fi
install -d -o postgres -g postgres -m 0700 /var/lib/postgresql/data /tmp/axis-pg
find /var/lib/postgresql/data -mindepth 1 -delete
tar -xf "${src}/base.tar" -C /var/lib/postgresql/data
if [ -f "${src}/pg_wal.tar" ]; then
  install -d -o postgres -g postgres /var/lib/postgresql/data/pg_wal
  tar -xf "${src}/pg_wal.tar" -C /var/lib/postgresql/data/pg_wal
fi
install -o postgres -g postgres -m 0600 /run/axis/tls.key /tmp/axis-pg/server.key
{
  printf "%s\n" "restore_command = 'cp /backup/wal/%f %p'"
  printf "%s\n" "recovery_target_timeline = 'current'"
  printf "%s\n" "recovery_target_action = '${action}'"
  if [ -n "$name" ]; then
    printf "%s\n" "recovery_target_name = '${name}'"
  fi
  if [ -n "$time_target" ]; then
    printf "%s\n" "recovery_target_time = '${time_target}'"
  fi
} > /var/lib/postgresql/data/postgresql.auto.conf
touch /var/lib/postgresql/data/recovery.signal
chown -R postgres:postgres /var/lib/postgresql/data
exec gosu postgres postgres \
  -D /var/lib/postgresql/data \
  -c listen_addresses=127.0.0.1 \
  -c port=5432 \
  -c ssl=on \
  -c ssl_cert_file=/run/axis/tls.crt \
  -c ssl_key_file=/tmp/axis-pg/server.key \
  -c hba_file=/opt/axis/pg_hba.conf \
  -c archive_mode=off \
  -c hot_standby=on
