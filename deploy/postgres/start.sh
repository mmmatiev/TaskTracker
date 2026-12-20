#!/bin/bash
set -eu
install -o postgres -g postgres -m 0600 /run/axis/tls.key /tmp/axis-pg/server.key
exec /usr/local/bin/docker-entrypoint.sh "$@"
