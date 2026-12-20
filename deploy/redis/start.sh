#!/bin/sh
set -eu
password=$(cat /run/axis/redis.password)
case "$password" in ''|*[!0-9a-f]*) exit 1;; esac
umask 077
cat > /tmp/axis-redis/redis.conf <<CONFIG
port 0
tls-port 6379
tls-cert-file /run/axis/tls.crt
tls-key-file /run/axis/tls.key
tls-ca-cert-file /run/axis/ca.crt
tls-auth-clients no
requirepass $password
maxmemory 64mb
maxmemory-policy allkeys-lru
save ""
appendonly no
CONFIG
unset password
chown redis:redis /tmp/axis-redis/redis.conf
exec /usr/local/bin/docker-entrypoint.sh redis-server /tmp/axis-redis/redis.conf
