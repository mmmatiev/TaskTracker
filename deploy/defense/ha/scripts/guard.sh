#!/bin/sh
guard_project() {
  project=${COMPOSE_PROJECT_NAME:-axis-defense}
  if [ "$project" != "axis-defense" ]; then
    echo "Отказ: действия HA только для проекта axis-defense." >&2
    exit 1
  fi
  export COMPOSE_PROJECT_NAME=axis-defense
}

guard_container() {
  cid=$1
  expected=$2
  if [ -z "$cid" ]; then
    echo "Отказ: узел ${expected} не запущен." >&2
    exit 1
  fi
  proj=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }}' "$cid")
  svc=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.service" }}' "$cid")
  if [ "$proj" != "axis-defense" ] || [ "$svc" != "$expected" ]; then
    echo "Отказ: контейнер ${cid} это ${proj}/${svc}, ожидался axis-defense/${expected}." >&2
    exit 1
  fi
  case "$svc" in
    pg1|pg2|mq1|mq2|mq3) ;;
    *)
      echo "Отказ: останавливать можно только pg1, pg2, mq1, mq2 или mq3." >&2
      exit 1
      ;;
  esac
}
