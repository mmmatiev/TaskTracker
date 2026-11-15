#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

action=${1:-}
mode=${2:-base}
chain=TRACKER_FILTER
project=task-tracker
subnets=(172.29.81.0/24 172.29.82.0/24 172.29.83.0/24 172.29.84.0/24 172.29.85.0/24)
networks=(web db cache mq db_cluster)
fault=(-s 172.29.82.20 -d 172.29.82.10 -p tcp --dport 5432 -m comment --comment tracker-db-fault -j REJECT --reject-with tcp-reset)

case "$mode" in base|ha) ;; *) echo 'Укажите base или ha' >&2; exit 2;; esac
if [[ $(uname -s) != Linux || $EUID != 0 ]]; then
  echo 'Запустите от root на Linux-хосте Docker Engine' >&2
  exit 2
fi

ipt() { iptables -w 5 "$@"; }

remove() {
  for subnet in "${subnets[@]}"; do
    for direction in -s -d; do
      while ipt -C DOCKER-USER "$direction" "$subnet" -j "$chain" 2>/dev/null; do
        ipt -D DOCKER-USER "$direction" "$subnet" -j "$chain"
      done
    done
  done
  if ipt -S "$chain" >/dev/null 2>&1; then
    ipt -F "$chain"
    ipt -X "$chain"
  fi
}

allow() {
  ipt -A "$chain" -s "$1" -d "$2" -p tcp --dport "$3" \
      -m conntrack --ctstate NEW -m comment --comment "$4" -j ACCEPT
}

case "$action" in
  apply)
    if [[ $(sysctl -n net.bridge.bridge-nf-call-iptables 2>/dev/null || true) != 1 ]]; then
      echo 'Требуется br_netfilter и net.bridge.bridge-nf-call-iptables=1' >&2
      exit 1
    fi
    ipt -C FORWARD -j DOCKER-USER
    count=4
    [[ "$mode" != ha ]] || count=5
    for ((i=0; i<count; i++)); do
      actual=$(docker network inspect --format '{{index .Labels "com.docker.compose.project"}} {{(index .IPAM.Config 0).Subnet}}' "${project}_${networks[i]}")
      [[ "$actual" == "$project ${subnets[i]}" ]] || { echo "Неожиданная сеть: $actual" >&2; exit 1; }
    done
    remove
    trap 'remove' ERR
    ipt -N "$chain"
    ipt -A "$chain" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    allow 172.29.81.10 172.29.81.20 8000 web-api
    allow 172.29.82.20 172.29.82.10 5432 api-db
    allow 172.29.82.30 172.29.82.10 5432 init-db
    allow 172.29.83.20 172.29.83.10 6379 api-cache
    brokers=(172.29.84.10)
    [[ "$mode" != ha ]] || brokers+=(172.29.84.11 172.29.84.12)
    for broker in "${brokers[@]}"; do
      allow 172.29.84.20 "$broker" 5672 api-amqp
      allow 172.29.84.21 "$broker" 5672 worker-amqp
      allow 172.29.84.30 "$broker" 5672 init-amqp
      for peer in "${brokers[@]}"; do
        [[ "$peer" != "$broker" ]] || continue
        allow "$broker" "$peer" 4369 erlang-epmd
        allow "$broker" "$peer" 25672 rabbit-cluster
        allow "$broker" "$peer" 35672:35682 rabbit-cli-replies
      done
    done
    if [[ "$mode" == ha ]]; then
      pg_nodes=(172.29.85.11 172.29.85.12 172.29.85.13)
      for node in "${pg_nodes[@]}"; do
        allow 172.29.85.10 "$node" 5432 proxy-postgres
        allow 172.29.85.10 "$node" 8008 proxy-health
        allow "$node" 172.29.85.14 2379 patroni-etcd
        for peer in "${pg_nodes[@]}"; do
          [[ "$peer" != "$node" ]] || continue
          allow "$node" "$peer" 5432 postgres-replication
          allow "$node" "$peer" 8008 patroni-peer
        done
      done
    fi
    ipt -A "$chain" -m comment --comment tracker-default-deny -j DROP
    for ((i=0; i<count; i++)); do
      ipt -I DOCKER-USER 1 -s "${subnets[i]}" -j "$chain"
      ipt -I DOCKER-USER 1 -d "${subnets[i]}" -j "$chain"
    done
    trap - ERR
    echo "Применены правила ($mode)"
    ;;
  show)
    ipt -nvxL DOCKER-USER --line-numbers
    ipt -nvxL "$chain" --line-numbers
    ;;
  remove)
    remove
    ;;
  block-db)
    ipt -C "$chain" "${fault[@]}" 2>/dev/null || ipt -I "$chain" 1 "${fault[@]}"
    ;;
  unblock-db)
    if ipt -C "$chain" "${fault[@]}" 2>/dev/null; then
      ipt -D "$chain" "${fault[@]}"
    fi
    ;;
  *) echo "Использование: $0 {apply|show|remove|block-db|unblock-db} [base|ha]" >&2; exit 2;;
esac
