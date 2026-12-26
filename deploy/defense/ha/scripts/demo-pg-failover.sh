#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname "$0")/../../.." && pwd)"
# shellcheck disable=SC1091
. ./defense/ha/scripts/guard.sh
guard_project

compose() {
  docker compose -p axis-defense -f compose.yaml -f defense/base/compose.yaml -f defense/ha/compose.yaml "$@"
}

primary=
for n in pg1 pg2; do
  if compose exec -T "$n" python3 /opt/axis/admit.py status >/dev/null; then
    primary=$n
    break
  fi
done
if [ -z "$primary" ]; then
  echo "Нет primary." >&2
  exit 1
fi
other=pg2
if [ "$primary" = pg2 ]; then
  other=pg1
fi
if [ -z "$(compose ps -q "$other")" ]; then
  echo "Второй узел ${other} не запущен." >&2
  exit 1
fi
compose exec -T "$primary" psql -h /var/run/postgresql -U axis_admin -d axis -v ON_ERROR_STOP=1 \
  -c "CREATE TABLE IF NOT EXISTS ha_marker(id int primary key, note text); INSERT INTO ha_marker VALUES (1, 'before-failover') ON CONFLICT (id) DO UPDATE SET note = EXCLUDED.note;"
cid=$(compose ps -q "$primary")
guard_container "$cid" "$primary"
start=$(date +%s)
compose kill -s KILL "$primary"
promoted=0
i=0
while [ "$i" -lt 45 ]; do
  i=$((i + 1))
  if compose exec -T "$other" python3 /opt/axis/admit.py status >/dev/null; then
    promoted=$(date +%s)
    break
  fi
  sleep 2
done
if [ "$promoted" -eq 0 ]; then
  echo "Новый primary не появился за 90 с." >&2
  exit 1
fi
if compose exec -T "$other" sh -c 'PGPASSWORD="$(cat /run/axis/postgres.password)" PGSSLMODE=verify-full PGSSLROOTCERT=/run/axis/ca.crt psql -h postgres -U axis_core -d axis -Atc "SELECT 1"' >/dev/null 2>&1; then
  echo "Прокси пустил трафик до допуска." >&2
  exit 1
fi
./defense/ha/scripts/admit.sh
note=$(compose exec -T "$other" sh -c 'PGPASSWORD="$(cat /run/axis/postgres.password)" PGSSLMODE=verify-full PGSSLROOTCERT=/run/axis/ca.crt psql -h postgres -U axis_core -d axis -Atc "SELECT note FROM ha_marker WHERE id=1"')
access=$(date +%s)
echo "marker=${note}"
if [ "$note" = "before-failover" ]; then
  echo "Маркер прочитан через прокси. Эту транзакцию асинхронная реплика сохранила."
else
  echo "Маркер не совпал. Для асинхронного режима это допустимая потеря, её нужно записать в протокол."
fi
echo "promotion_seconds=$((promoted - start))"
echo "access_seconds=$((access - start))"
echo "Вернуть узел: docker compose -p axis-defense -f compose.yaml -f defense/base/compose.yaml -f defense/ha/compose.yaml start ${primary}"
