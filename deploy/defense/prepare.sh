#!/bin/sh
# Учебная PKI и пароли только в deploy/defense/.local.
# Не читает и не копирует deploy/.local Daily. Ключ CA в контейнеры не монтируется.
# Неполный уже существующий defense/.local не удаляется: скрипт отказывается.
# Пароль Grafana — отдельный файл, не копия другого пароля.
set -eu
HERE=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
DEPLOY=$(CDPATH= cd -- "$HERE/.." && pwd)
cd "$DEPLOY"
LOCAL=defense/.local
if [ -e "$LOCAL" ]; then
  if [ -f "$LOCAL/.complete" ]; then
    echo "already prepared: $LOCAL"
    exit 0
  fi
  echo "refusing to replace incomplete $LOCAL" >&2
  exit 1
fi
umask 077
root=$(mktemp -d "$HERE/.bootstrap.XXXXXX")
trap 'rm -rf "$root"' EXIT
trap 'exit 1' INT TERM HUP
mkdir -p "$root/install/ca" "$root/install/client-ca"
for service in edge web core mcp worker postgres redis rabbitmq grafana metrics; do
  mkdir -p "$root/install/$service"
done
(
  cd "$root/install"
  openssl req -new -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
    -nodes -days 400 -sha256 -subj "/CN=Axis Vector defense local ca" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -keyout ca/ca.key -out ca/ca.crt >/dev/null 2>&1
  openssl req -new -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
    -nodes -days 400 -sha256 -subj "/CN=Axis Vector defense local client-ca" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -keyout client-ca/ca.key -out client-ca/ca.crt >/dev/null 2>&1
  issue() {
    name=$1 dest=$2 ca=$3 purpose=$4 san=$5
    openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
      -nodes -subj "/CN=$name" -keyout "$dest.key" -out "$root/leaf.csr" >/dev/null 2>&1
    printf '%s\n' 'basicConstraints=critical,CA:FALSE' 'keyUsage=critical,digitalSignature' \
      "extendedKeyUsage=$purpose" "subjectAltName=$san" > "$root/extensions"
    openssl x509 -req -in "$root/leaf.csr" -CA "$ca/ca.crt" -CAkey "$ca/ca.key" \
      -set_serial "0x$(openssl rand -hex 16)" -days 365 -sha256 \
      -extfile "$root/extensions" -out "$dest.crt" >/dev/null 2>&1
    openssl verify -CAfile "$ca/ca.crt" "$dest.crt" >/dev/null
  }
  for service in edge web core mcp postgres redis rabbitmq; do
    cp ca/ca.crt "$service/ca.crt"
    issue "$service" "$service/tls" ca serverAuth "DNS:$service,DNS:localhost,IP:127.0.0.1"
  done
  cp ca/ca.crt worker/ca.crt
  cp ca/ca.crt ca.crt
  issue mcp mcp/client client-ca clientAuth DNS:mcp
  cp client-ca/ca.crt core/client-ca.crt
  openssl rand -hex 32 > postgres/admin.password
  openssl rand -hex 32 > core/postgres.password
  openssl rand -hex 32 > core/redis.password
  openssl rand -hex 32 > core/rabbitmq.password
  cp core/postgres.password postgres/postgres.password
  cp core/redis.password redis/redis.password
  cp core/rabbitmq.password rabbitmq/core.password
  openssl rand -hex 32 > worker/rabbitmq.password
  cp worker/rabbitmq.password rabbitmq/worker.password
  openssl rand -hex 32 > grafana/admin.password
  openssl rand -hex 32 > metrics/pg.password
  chmod 755 ca client-ca edge web core mcp worker postgres redis rabbitmq grafana metrics
  chmod 444 ca.crt ca/ca.crt client-ca/ca.crt \
    edge/* web/* core/* mcp/* worker/* postgres/* redis/* rabbitmq/* \
    grafana/* metrics/*
  chmod 600 ca/ca.key client-ca/ca.key
  touch .complete
)
mv "$root/install" "$LOCAL"
trap - EXIT
rm -rf "$root"
echo "prepared $LOCAL"
