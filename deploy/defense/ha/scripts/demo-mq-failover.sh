#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname "$0")/../../.." && pwd)"
# shellcheck disable=SC1091
. ./defense/ha/scripts/guard.sh
guard_project

compose() {
  docker compose -p axis-defense -f compose.yaml -f defense/base/compose.yaml -f defense/ha/compose.yaml "$@"
}

leader=$(compose exec -T mq1 gosu rabbitmq rabbitmqctl list_queues -p axis name leader | awk '$1=="jobs" {print $2}')
node=${leader#rabbit@}
case "$node" in
  mq1|mq2|mq3) ;;
  *)
    echo "Не удалось определить лидера jobs: ${leader:-пусто}" >&2
    exit 1
    ;;
esac
cid=$(compose ps -q "$node")
guard_container "$cid" "$node"
echo "Лидер jobs до аварии: ${leader}"
compose kill -s KILL "$node"
sleep 5
survivor=mq2
for n in mq1 mq2 mq3; do
  if [ "$n" != "$node" ]; then
    survivor=$n
    break
  fi
done
echo "Кластер после остановки только контейнера ${node}:"
compose exec -T "$survivor" gosu rabbitmq rabbitmqctl cluster_status
compose exec -T "$survivor" gosu rabbitmq rabbitmqctl list_queues -p axis name leader type
health=$(compose exec -T rabbitmq sh -c "printf 'GET /health HTTP/1.0\r\n\r\n' | nc -w 2 127.0.0.1 8091" || true)
printf '%s\n' "$health"
printf '%s\n' "$health" | grep -q ' 200 ' || {
  echo "Прокси очереди не видит большинство из двух узлов." >&2
  exit 1
}
newleader=$(compose exec -T "$survivor" gosu rabbitmq rabbitmqctl list_queues -p axis name leader type | awk '$1=="jobs" && $3=="quorum" {print $2}')
echo "Лидер jobs после аварии: ${newleader}"
case "$newleader" in
  rabbit@mq1|rabbit@mq2|rabbit@mq3) ;;
  *) echo "Нет подтверждённого лидера кворумной очереди jobs." >&2; exit 1 ;;
esac
if [ "$newleader" = "$leader" ]; then
  echo "Лидер jobs не сменился." >&2
  exit 1
fi
echo "Вернуть узел: docker compose -p axis-defense -f compose.yaml -f defense/base/compose.yaml -f defense/ha/compose.yaml start ${node}"
