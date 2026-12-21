#!/bin/bash
set -euo pipefail
umask 077
install -d -m 0700 /tmp/axis-rabbit
template=${1:-/opt/axis/definitions.json}
test -r "$template"

hash_file() {
  erl -noshell -eval '
application:ensure_all_started(crypto),
{ok, Raw} = file:read_file("'"$1"'"),
Password = string:trim(Raw, trailing, "\n"),
Salt = crypto:strong_rand_bytes(4),
io:format("~s", [base64:encode(<<Salt/binary, (crypto:hash(sha256, <<Salt/binary, Password/binary>>))/binary>>)]),
halt().'
}

core=$(hash_file /run/axis/core.password)
worker=$(hash_file /run/axis/worker.password)
printf '%s' "$core" | grep -Eq '^[A-Za-z0-9+/=]+$'
printf '%s' "$worker" | grep -Eq '^[A-Za-z0-9+/=]+$'
awk -v c="$core" -v w="$worker" '{gsub(/CORE_HASH/, c); gsub(/WORKER_HASH/, w); print}' \
  "$template" > /tmp/axis-rabbit/definitions.json
if grep -q CORE_HASH /tmp/axis-rabbit/definitions.json || grep -q WORKER_HASH /tmp/axis-rabbit/definitions.json; then
  echo "definition placeholders were not replaced" >&2
  exit 1
fi
