#!/bin/sh
# Учебные сертификаты и пароли только в deploy/defense/logs/.local. В git не входят.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
LOCAL="$ROOT/.local"
CERTS="$LOCAL/certs"
if [ -f "$LOCAL/env" ] && [ "${1:-}" != "--force" ]; then
  echo "already prepared: $LOCAL"
  exit 0
fi
mkdir -p "$CERTS"
LOCAL="$LOCAL" python3 - <<'PY'
import hashlib
import os
import secrets
import string
from pathlib import Path

alphabet = string.ascii_letters + string.digits

def gen(size):
    return "".join(secrets.choice(alphabet) for _ in range(size))

root = Path(os.environ["LOCAL"])
graylog_password = gen(24)
secret = gen(32)
text = "\n".join(
    [
        f"GRAYLOG_PASSWORD_SECRET={secret}",
        f"GRAYLOG_ROOT_PASSWORD={graylog_password}",
        f"GRAYLOG_ROOT_PASSWORD_SHA2={hashlib.sha256(graylog_password.encode()).hexdigest()}",
        f"ELASTIC_PASSWORD={gen(24)}",
        f"SPLUNK_PASSWORD={gen(24)}",
        f"SPLUNK_HEC_TOKEN={gen(32)}",
        "",
    ]
)
(root / "env").write_text(text, encoding="utf-8")
(root / "graylog.password").write_text(graylog_password + "\n", encoding="utf-8")
PY
openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout "$CERTS/ca.key" -out "$CERTS/ca.crt" -days 30 \
  -subj "/CN=axis-defense-local-ca" >/dev/null 2>&1
issue() {
  name="$1"
  san="$2"
  ext=$(mktemp)
  printf 'subjectAltName=%s\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\n' "$san" >"$ext"
  openssl req -newkey rsa:2048 -nodes \
    -keyout "$CERTS/$name.key" -out "$CERTS/$name.csr" \
    -subj "/CN=$name" >/dev/null 2>&1
  openssl x509 -req -in "$CERTS/$name.csr" \
    -CA "$CERTS/ca.crt" -CAkey "$CERTS/ca.key" -CAcreateserial \
    -out "$CERTS/$name.crt" -days 30 -extfile "$ext" >/dev/null 2>&1
  rm -f "$ext" "$CERTS/$name.csr"
}
issue gelf "DNS:logs-graylog"
issue receiver "DNS:alert-receiver,IP:127.0.0.1"
issue proxy "DNS:localhost,IP:127.0.0.1"
issue elasticsearch "DNS:logs-elasticsearch,DNS:localhost"
issue logstash "DNS:logs-logstash"
rm -f "$CERTS/ca.srl"
chmod 755 "$LOCAL" "$CERTS"
chmod 644 "$LOCAL/env" "$LOCAL/graylog.password" "$CERTS"/*
echo "prepared $LOCAL"
