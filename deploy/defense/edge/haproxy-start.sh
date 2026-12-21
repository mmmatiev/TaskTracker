#!/bin/sh
# Certs are the Daily installation files mounted read-only.
# tls.pem is the edge certificate: DNS:edge, DNS:localhost, IP:127.0.0.1.
# client.pem is the MCP client certificate signed by the Daily client CA.
set -eu
cat /run/axis/tls.crt /run/axis/tls.key > /tmp/tls.pem
cat /run/axis/client.crt /run/axis/client.key > /tmp/client.pem
cp /run/axis/ca.crt /tmp/ca-bundle.crt
exec haproxy -W -db -f /usr/local/etc/haproxy/haproxy.cfg
