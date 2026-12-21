#!/bin/sh
# Start one real VM role. Run on that machine, not inside Docker.
# core-a and core-b are two VMs. haproxy is node C.
set -eu
cd "$(dirname "$0")"
role=${1:-}
case "$role" in
core-a|core-b)
    src="../run/vm/$role"
    if [ ! -f "$src/tls.crt" ]; then
        echo "Missing $src. From deploy run ./defense/edge/prepare.sh first." >&2
        exit 1
    fi
    install -d -m 0755 /run/axis /opt/axis
    install -m 0444 "$src"/* /run/axis/
    install -m 0644 ./axis-core.service /etc/systemd/system/axis-core.service
    systemctl daemon-reload
    systemctl enable --now axis-core
    systemctl --no-pager --full status axis-core
    ;;
haproxy)
    src=../run/vm/haproxy
    if [ ! -f "$src/tls.pem" ] || [ ! -f "$src/ca.crt" ]; then
        echo "Missing $src. From deploy run ./defense/edge/prepare.sh first." >&2
        exit 1
    fi
    install -d -m 0755 /etc/axis /etc/haproxy
    install -m 0444 "$src/tls.pem" "$src/client.pem" "$src/ca.crt" "$src/client-ca.crt" "$src/client.crl" /etc/axis/
    install -m 0644 ./haproxy.cfg /etc/haproxy/haproxy.cfg
    haproxy -c -f /etc/haproxy/haproxy.cfg
    systemctl restart haproxy || haproxy -W -db -f /etc/haproxy/haproxy.cfg
    ;;
*)
    echo "usage: sh deploy/defense/edge/vms/start.sh core-a|core-b|haproxy" >&2
    exit 2
    ;;
esac
