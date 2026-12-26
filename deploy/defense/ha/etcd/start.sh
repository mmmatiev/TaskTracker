#!/bin/sh
set -eu
name=${ETCD_NAME:?}
unset ETCD_NAME # etcd rejects duplicate configuration via environment and --name.
data=/etcd-data
mkdir -p "$data"
if [ -d "$data/member" ]; then
  state=existing
else
  state=new
fi
exec /usr/local/bin/etcd \
  --name="$name" \
  --data-dir="$data" \
  --listen-client-urls=http://0.0.0.0:2379 \
  --advertise-client-urls="http://${name}:2379" \
  --listen-peer-urls=http://0.0.0.0:2380 \
  --initial-advertise-peer-urls="http://${name}:2380" \
  --initial-cluster=etcd1=http://etcd1:2380,etcd2=http://etcd2:2380,etcd3=http://etcd3:2380 \
  --initial-cluster-token=axis-defense \
  --initial-cluster-state="$state" \
  --listen-metrics-urls=http://0.0.0.0:2381 \
  --metrics=basic
