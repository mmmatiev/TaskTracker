#!/bin/sh
set -eu
umask 077
# Generate RabbitMQ's salted SHA-256 password_hash without exposing passwords
# in process arguments or writing plaintext to the definitions file.
erl -noshell -eval '
application:ensure_all_started(crypto),
Hash = fun(Path) ->
  {ok, Raw} = file:read_file(Path),
  Password = string:trim(Raw, trailing, "\n"),
  Salt = crypto:strong_rand_bytes(4),
  base64:encode(<<Salt/binary, (crypto:hash(sha256, <<Salt/binary, Password/binary>>))/binary>>)
end,
Core = Hash("/run/axis/core.password"),
Worker = Hash("/run/axis/worker.password"),
io:format("{\"users\":[{\"name\":\"axis_core\",\"password_hash\":\"~s\",\"hashing_algorithm\":\"rabbit_password_hashing_sha256\",\"tags\":[]},{\"name\":\"axis_worker\",\"password_hash\":\"~s\",\"hashing_algorithm\":\"rabbit_password_hashing_sha256\",\"tags\":[]}],\"vhosts\":[{\"name\":\"axis\"}],\"permissions\":[{\"user\":\"axis_core\",\"vhost\":\"axis\",\"configure\":\"^$\",\"write\":\"^axis[.]jobs$\",\"read\":\"^results$\"},{\"user\":\"axis_worker\",\"vhost\":\"axis\",\"configure\":\"^$\",\"write\":\"^axis[.]results$\",\"read\":\"^jobs$\"}]}", [Core, Worker]),
halt().' > /tmp/axis-rabbit/definitions.json
chown rabbitmq:rabbitmq /tmp/axis-rabbit/definitions.json
exec /usr/local/bin/docker-entrypoint.sh rabbitmq-server
