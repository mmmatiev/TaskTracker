#!/bin/sh
# Place two Core pods on two nodes. A single node does not meet stage 6.1.
set -eu
cd "$(dirname "$0")"
kubectl apply -f core.yaml
kubectl -n axis-defense rollout status deployment/axis-core --timeout=180s
kubectl -n axis-defense rollout status deployment/axis-haproxy --timeout=180s
kubectl -n axis-defense get pods -o wide -l app=axis-core
