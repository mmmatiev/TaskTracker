#!/usr/bin/env python3
import hashlib
import os
from pathlib import Path


def secret(path):
    raw = Path(path).read_text().strip()
    if not raw or any(c not in "0123456789abcdef" for c in raw):
        raise SystemExit("password file is not prepare.sh hex: " + path)
    return raw


name = os.environ["PATRONI_NAME"]
admin = secret("/run/axis/admin.password")
repl = hashlib.sha256(("replicator:" + admin).encode()).hexdigest()
text = f"""scope: axis
namespace: /axis/
name: {name}
restapi:
  listen: 0.0.0.0:8008
  connect_address: {name}:8008
etcd3:
  hosts:
    - etcd1:2379
    - etcd2:2379
    - etcd3:2379
bootstrap:
  dcs:
    ttl: 20
    loop_wait: 5
    retry_timeout: 5
    maximum_lag_on_failover: 10485760
    synchronous_mode: false
    postgresql:
      use_pg_rewind: true
      use_slots: true
      parameters:
        ssl: "on"
        ssl_cert_file: /run/axis/tls.crt
        ssl_key_file: /tmp/axis-pg/server.key
        ssl_ca_file: /run/axis/ca.crt
        password_encryption: scram-sha-256
        wal_level: replica
        hot_standby: "on"
        max_wal_senders: "10"
        max_replication_slots: "10"
        wal_keep_size: 128MB
        wal_log_hints: "on"
        archive_mode: "on"
        archive_timeout: "900"
        archive_command: "mkdir -p /backup/wal && cp %p /backup/wal/%f"
  initdb:
    - encoding: UTF8
    - locale: C.UTF-8
    - data-checksums
    - auth-local: trust
    - auth-host: scram-sha-256
  post_bootstrap: /usr/local/bin/axis-post-init.sh
postgresql:
  listen: 0.0.0.0:5432
  connect_address: {name}:5432
  data_dir: /var/lib/postgresql/data
  bin_dir: /usr/lib/postgresql/17/bin
  authentication:
    superuser:
      username: axis_admin
      password: "{admin}"
    replication:
      username: replicator
      password: "{repl}"
      sslmode: require
    rewind:
      username: axis_admin
      password: "{admin}"
  parameters:
    unix_socket_directories: /var/run/postgresql
  pg_hba:
    - local all axis_admin trust
    - local replication axis_admin trust
    - hostssl replication replicator 0.0.0.0/0 scram-sha-256
    - hostssl replication replicator ::/0 scram-sha-256
    - hostssl all axis_admin 0.0.0.0/0 scram-sha-256
    - hostssl all axis_admin ::/0 scram-sha-256
    - hostssl axis axis_core 0.0.0.0/0 scram-sha-256
    - hostssl axis axis_core ::/0 scram-sha-256
    - hostssl axis axis_metrics 0.0.0.0/0 scram-sha-256
    - hostssl axis axis_metrics ::/0 scram-sha-256
    - local all all reject
    - host all all 0.0.0.0/0 reject
    - host all all ::/0 reject
  remove_data_directory_on_rewind_failure: false
  remove_data_directory_on_diverged_timelines: false
"""
Path("/tmp/axis-pg/patroni.yml").write_text(text)
Path("/tmp/axis-pg/patroni.yml").chmod(0o600)
