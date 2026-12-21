#!/bin/bash
set -eu
install -d -o postgres -g postgres -m 2775 /var/run/postgresql
install -d -o postgres -g postgres -m 0700 /var/lib/postgresql/data
install -d -o postgres -g postgres -m 0775 /backup/wal /admit
install -d -m 0755 /tmp/axis-pg
install -o postgres -g postgres -m 0755 /opt/axis/post_init.sh /usr/local/bin/axis-post-init.sh
install -o postgres -g postgres -m 0644 /opt/axis/admit.py /usr/local/bin/axis-admit.py
install -o postgres -g postgres -m 0600 /run/axis/tls.key /tmp/axis-pg/server.key
python3 /opt/axis/render_patroni.py
chown postgres:postgres /tmp/axis-pg/patroni.yml

python3 - <<'PY'
import socket
import time

hosts = [("etcd1", 2379), ("etcd2", 2379), ("etcd3", 2379)]
deadline = time.time() + 180
while time.time() < deadline:
    up = 0
    for host, port in hosts:
        try:
            with socket.create_connection((host, port), 2):
                up += 1
        except OSError:
            pass
    if up >= 2:
        break
    time.sleep(2)
else:
    raise SystemExit("etcd quorum is not reachable")
PY

python3 /usr/local/bin/axis-admit.py serve &
admit_pid=$!
gosu postgres patroni /tmp/axis-pg/patroni.yml &
patroni_pid=$!
trap 'kill "$admit_pid" "$patroni_pid" 2>/dev/null || true; wait || true' TERM INT
set +e
wait -n "$admit_pid" "$patroni_pid"
status=$?
kill "$admit_pid" "$patroni_pid" 2>/dev/null || true
wait || true
exit "$status"
