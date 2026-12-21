#!/bin/sh
# Drop a stale admin socket left by a previous container on the shared volume.
set -eu
rm -f /run/caddy-admin/admin.sock
exec /usr/bin/caddy run --config /etc/caddy/Caddyfile --adapter caddyfile
