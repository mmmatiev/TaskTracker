#!/bin/sh
# Replace a certificate under run/ and revoke the previous serial.
# This does not rotate deploy/.local: Daily prepare.sh discards the CA key.
# Default Defense ingress keeps its own certificate without rotation.yaml.
set -eu
cd "$(dirname "$0")"
umask 077
kind=${1:-}
if [ "$kind" != server ] && [ "$kind" != client ]; then
    echo "usage: ./tls-rotate.sh server|client" >&2
    exit 2
fi
if [ ! -f run/.complete ]; then
    echo "Run ./defense/edge/prepare.sh first." >&2
    exit 1
fi

exp=$(date -u -v+364d +%y%m%d%H%M%SZ 2>/dev/null || date -u -d '+364 days' +%y%m%d%H%M%SZ)
rev=$(date -u +%y%m%d%H%M%SZ)

gencrl() {
    ca=$1 dest=$2
    (cd "$ca" && openssl ca -config openssl.cnf -gencrl -out crl.new && mv -f crl.new crl.pem)
    install -m 0444 "$ca/crl.pem" "$dest"
}

issue_leaf() {
    ca=$1 cn=$2 dest=$3 eku=$4 san=$5
    serial=$(cat "$ca/serial")
    printf '%s\n' "$((serial + 1))" > "$ca/serial"
    work=$(mktemp -d "./.bootstrap.XXXXXX")
    openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
        -nodes -subj "/CN=$cn" -keyout "$work/leaf.key" -out "$work/leaf.csr"
    printf '%s\n' \
        "basicConstraints=critical,CA:FALSE" \
        "keyUsage=critical,digitalSignature" \
        "extendedKeyUsage=$eku" \
        "subjectAltName=$san" > "$work/extensions"
    openssl x509 -req -in "$work/leaf.csr" -CA "$ca/ca.crt" -CAkey "$ca/ca.key" \
        -set_serial "0x$serial" -days 365 -sha256 \
        -extfile "$work/extensions" -out "$work/leaf.crt"
    printf 'V\t%s\t\t%s\tunknown\t/CN=%s\n' "$exp" "$serial" "$cn" >> "$ca/index.txt"
    printf '%s\n' "$serial" > "$work/leaf.serial"
    mv -f "$work/leaf.crt" "$dest.crt"
    mv -f "$work/leaf.key" "$dest.key"
    mv -f "$work/leaf.serial" "$dest.serial"
    rm -rf "$work"
}

mark_revoked() {
    ca=$1 serial=$2
    tmp=$(mktemp "./.bootstrap.index.XXXXXX")
    awk -F '\t' -v serial="$serial" -v rev="$rev" '
        BEGIN { OFS = "\t" }
        $1 == "V" && $4 == serial { $1 = "R"; $3 = rev }
        { print }
    ' "$ca/index.txt" > "$tmp"
    mv "$tmp" "$ca/index.txt"
}

verify_pair() {
    ca=$1 crl=$2 old=$3 new=$4
    bundle=$(mktemp "./.bootstrap.bundle.XXXXXX")
    cat "$ca" "$crl" > "$bundle"
    set +e
    openssl verify -crl_check -CAfile "$bundle" "$old" >/dev/null 2>&1
    old_status=$?
    openssl verify -crl_check -CAfile "$bundle" "$new" >/dev/null 2>&1
    new_status=$?
    set -e
    rm -f "$bundle"
    if [ "$old_status" -eq 0 ] || [ "$new_status" -ne 0 ]; then
        echo "CRL check failed: old=$old_status new=$new_status (want old nonzero, new 0)." >&2
        exit 1
    fi
}

if [ "$kind" = server ]; then
    old_serial=$(cat run/edge/tls.serial)
    install -m 0444 run/edge/tls.crt run/edge/old.crt
    mark_revoked run/ca "$old_serial"
    issue_leaf run/ca edge run/edge/tls serverAuth \
        "DNS:edge,DNS:localhost,IP:127.0.0.1,IP:10.214.61.3"
    install -m 0444 run/ca/ca.crt run/edge/ca.crt
    gencrl run/ca run/edge/server.crl
    verify_pair run/ca/ca.crt run/edge/server.crl run/edge/old.crt run/edge/tls.crt
    echo "Edge certificate replaced. Old serial $old_serial is revoked. New serial $(cat run/edge/tls.serial)."
    echo "With rotation.yaml restart waf, then from repository root: openssl s_client -connect 127.0.0.1:19464 -servername localhost -CAfile deploy/defense/edge/run/ca/ca.crt </dev/null | openssl x509 -noout -serial"
    exit 0
fi

old_serial=$(cat run/k6/client.serial)
install -m 0444 run/k6/client.crt run/k6/old.crt
mark_revoked run/client-ca "$old_serial"
issue_leaf run/client-ca k6 run/k6/client clientAuth "DNS:k6"
gencrl run/client-ca run/haproxy/client.crl
install -m 0444 run/haproxy/client.crl run/vm/haproxy/client.crl
verify_pair run/client-ca/ca.crt run/haproxy/client.crl run/k6/old.crt run/k6/client.crt
echo "k6 client replaced. Old serial $old_serial is revoked. New serial $(cat run/k6/client.serial)."
echo "Restart haproxy so the CRL is reloaded. The old client certificate must be rejected on :9443."
