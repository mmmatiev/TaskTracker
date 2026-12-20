#!/bin/sh
# Local synthetic install only. Keep the existing identity across restarts.
set -eu
cd "$(dirname "$0")"
umask 077
if [ ! -e .env ]; then cp .env.example .env; fi
if [ -e .local ]; then
    if [ ! -f .local/.complete ]; then
        echo 'Incomplete .local installation. Restore the original directory before restarting.' >&2
        exit 1
    fi
    openssl x509 -in .local/edge/tls.crt -noout -checkend 0 >/dev/null
    echo 'Keeping existing installation, certificates and passwords.'
    exit 0
fi
root=$(mktemp -d .bootstrap.XXXXXXXX)
trap 'rm -rf "$root"' EXIT
trap 'exit 1' INT TERM HUP
mkdir "$root/install"
(
    cd "$root/install"
    for service in edge core web mcp postgres redis rabbitmq worker; do
        mkdir "$service"
    done
    # Signing keys never enter the installation or any container.
    for ca in ca client-ca; do
        openssl req -new -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
            -nodes -days 400 -sha256 -subj "/CN=Axis Vector local $ca" \
            -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
            -addext "keyUsage=critical,keyCertSign,cRLSign" \
            -keyout "../$ca.key" -out "$ca.crt"
    done
    issue() {
        name=$1 dest=$2 ca=$3 purpose=$4 san=$5
        openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
            -nodes -subj "/CN=$name" -keyout "$dest.key" -out ../leaf.csr
        printf '%s\n' 'basicConstraints=critical,CA:FALSE' 'keyUsage=critical,digitalSignature' \
            "extendedKeyUsage=$purpose" "subjectAltName=$san" > ../extensions
        openssl x509 -req -in ../leaf.csr -CA "$ca.crt" -CAkey "../$ca.key" \
            -set_serial "0x$(openssl rand -hex 16)" -days 365 -sha256 \
            -extfile ../extensions -out "$dest.crt"
        openssl verify -CAfile "$ca.crt" "$dest.crt"
    }
    for service in edge web core mcp postgres redis rabbitmq; do
        cp ca.crt "$service/"
        issue "$service" "$service/tls" ca serverAuth "DNS:$service,DNS:localhost,IP:127.0.0.1"
    done
    cp ca.crt worker/
    issue mcp mcp/client client-ca clientAuth DNS:mcp
    mv client-ca.crt core/
    openssl rand -hex 32 > postgres/admin.password
    for service in postgres redis rabbitmq; do
        openssl rand -hex 32 > "core/$service.password"
    done
    cp core/postgres.password postgres/
    cp core/redis.password redis/
    cp core/rabbitmq.password rabbitmq/core.password
    openssl rand -hex 32 > worker/rabbitmq.password
    cp worker/rabbitmq.password rabbitmq/worker.password
    # Parent stays 0700 on the host. Each container sees only its own read-only mount.
    chmod 755 */
    chmod 444 */* ca.crt
    touch .complete
)
mv "$root/install" .local
echo 'Prepared local installation. Keep deploy/.local with its matching volumes.'
