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
if [ "$(compose exec -T "$other" psql -XAt -U axis_admin -d axis -c "SELECT pg_is_in_recovery() AND EXISTS (SELECT FROM pg_stat_wal_receiver WHERE status='streaming')")" != t ]; then
  echo "Реплика ${other} не получает WAL. Дождитесь streaming." >&2
  exit 1
fi
marker="before-$(date +%s)-$$"
compose exec -T "$primary" psql -h /var/run/postgresql -U axis_admin -d axis -v ON_ERROR_STOP=1 \
  -c "CREATE TABLE IF NOT EXISTS public.ha_marker(id int primary key, note text NOT NULL);
      GRANT SELECT ON public.ha_marker TO axis_core;
      INSERT INTO public.ha_marker VALUES (1, '$marker') ON CONFLICT (id) DO UPDATE SET note = EXCLUDED.note;"
read_marker() {
  compose exec -T "$1" sh -c 'PGPASSWORD="$(cat /run/axis/postgres.password)" PGCONNECT_TIMEOUT=3 PGSSLMODE=verify-full PGSSLROOTCERT=/run/axis/ca.crt psql -X -h postgres -U axis_core -d axis -Atc "SELECT note FROM public.ha_marker WHERE id=1"'
}
if [ "$(read_marker "$primary")" != "$marker" ]; then
  echo "Контрольная запись до аварии недоступна через прокси." >&2
  exit 1
fi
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
if read_marker "$other" >/dev/null 2>&1; then
  echo "Прокси пустил трафик до допуска." >&2
  exit 1
fi
echo "promotion_seconds=$((promoted - start))"
echo "Новый primary: $other. В другом терминале пройдите карантин, сверку прав и допуск по инструкции HA (admit.sh quarantine, затем admit.sh readmit)."
deadline=$((promoted + 300))
until note=$(read_marker "$other" 2>/dev/null); do
  if [ "$(date +%s)" -ge "$deadline" ]; then
    echo "Прокси не открыл чтение за 5 минут. Проверьте допуск и состояние HAProxy." >&2
    exit 1
  fi
  sleep 2
done
access=$(date +%s)
echo "marker=${note}"
echo "access_seconds=$((access - start))"
echo "Вернуть узел: docker compose -p axis-defense -f compose.yaml -f defense/base/compose.yaml -f defense/ha/compose.yaml start ${primary}"
if [ "$note" != "$marker" ]; then
  echo "Маркер не совпал. Зафиксируйте потерю записи при асинхронном переключении." >&2
  exit 1
fi
echo "Маркер прочитан через прокси. Эту транзакцию асинхронная реплика сохранила."
