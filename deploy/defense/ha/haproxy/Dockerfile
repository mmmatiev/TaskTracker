FROM haproxy:2.8.14-alpine
USER root
# haproxy:alpine keeps its entrypoint at /usr/local/bin/docker-entrypoint.sh.
# /docker-entrypoint.sh is only a compatibility link. If a tag omits the
# official script, fall back to foreground haproxy (-W -db).
RUN apk add --no-cache netcat-openbsd \
 && if [ ! -x /usr/local/bin/docker-entrypoint.sh ]; then \
      printf '%s\n' '#!/bin/sh' 'set -e' \
        'if [ "${1:-}" = haproxy ]; then shift; fi' \
        'exec haproxy -W -db "$@"' \
        > /usr/local/bin/docker-entrypoint.sh; \
      chmod 755 /usr/local/bin/docker-entrypoint.sh; \
    fi \
 && ln -sf /usr/local/bin/docker-entrypoint.sh /docker-entrypoint.sh
USER haproxy
