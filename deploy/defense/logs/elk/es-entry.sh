#!/bin/bash
# Копирует учебные сертификаты и запускает Elasticsearch от uid 1000.
set -euo pipefail
src=/certs-src
dst=/usr/share/elasticsearch/config/certs
mkdir -p "$dst" /usr/share/elasticsearch/data
cp "$src/ca.crt" "$src/elasticsearch.crt" "$src/elasticsearch.key" "$dst/"
chmod 644 "$dst/ca.crt" "$dst/elasticsearch.crt"
chmod 640 "$dst/elasticsearch.key"
chown -R 1000:0 "$dst" /usr/share/elasticsearch/data
if [ -x /bin/tini ]; then
  tini=/bin/tini
elif [ -x /usr/bin/tini ]; then
  tini=/usr/bin/tini
else
  tini=$(command -v tini)
fi
exec runuser -u elasticsearch -- "$tini" -- /usr/local/bin/docker-entrypoint.sh eswrapper
