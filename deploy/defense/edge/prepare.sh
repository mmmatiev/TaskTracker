#!/bin/sh
# Synthetic PKI for the two-VM path only. Compose uses deploy/.local from
# deploy/prepare.sh. Daily does not keep the CA key, so this script cannot
# reissue the ingress certificate. No production material.
set -eu
cd "$(dirname "$0")"
umask 077
if [ -f run/.complete ]; then
    echo "Keeping existing defense edge PKI."
    exit 0
fi
root=$(mktemp -d "./.bootstrap.XXXXXX")
trap 'rm -rf "$root"' EXIT
trap 'exit 1' INT TERM HUP

write_cnf() {
    dir=$1 eku=$2
    cat > "$dir/openssl.cnf" <<EOF
[ca]
default_ca = CA_default
[CA_default]
dir = .
database = index.txt
crlnumber = crlnumber
default_crl_days = 30
default_md = sha256
certificate = ca.crt
private_key = ca.key
unique_subject = no
crl_extensions = crl_ext
policy = policy_any
serial = serial
[policy_any]
commonName = supplied
[crl_ext]
authorityKeyIdentifier = keyid:always
EOF
    : "$eku"
}

new_ca() {
    dir=$1 cn=$2
    mkdir -p "$dir"
    openssl req -new -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
        -nodes -days 400 -sha256 -subj "/CN=$cn" \
        -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
        -addext "keyUsage=critical,keyCertSign,cRLSign" \
        -keyout "$dir/ca.key" -out "$dir/ca.crt"
    touch "$dir/index.txt"
    echo 1000 > "$dir/crlnumber"
    echo 1001 > "$dir/serial"
    write_cnf "$dir" serverAuth
    (cd "$dir" && openssl ca -config openssl.cnf -gencrl -out crl.pem)
}

issue() {
    ca=$1 cn=$2 dest=$3 eku=$4 san=$5
    serial=$(cat "$ca/serial")
    next=$(printf '%d' "$((serial + 1))")
    printf '%s\n' "$next" > "$ca/serial"
    openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
        -nodes -subj "/CN=$cn" -keyout "$dest.key" -out "$root/leaf.csr"
    printf '%s\n' \
        "basicConstraints=critical,CA:FALSE" \
        "keyUsage=critical,digitalSignature" \
        "extendedKeyUsage=$eku" \
        "subjectAltName=$san" > "$root/extensions"
    openssl x509 -req -in "$root/leaf.csr" -CA "$ca/ca.crt" -CAkey "$ca/ca.key" \
        -set_serial "0x$serial" -days 365 -sha256 \
        -extfile "$root/extensions" -out "$dest.crt"
    openssl verify -CAfile "$ca/ca.crt" "$dest.crt" >/dev/null
    exp=$(date -u -v+364d +%y%m%d%H%M%SZ 2>/dev/null || date -u -d '+364 days' +%y%m%d%H%M%SZ)
    printf 'V\t%s\t\t%s\tunknown\t/CN=%s\n' "$exp" "$serial" "$cn" >> "$ca/index.txt"
    printf '%s\n' "$serial" > "$dest.serial"
}

new_ca "$root/server" "Axis Vector defense server CA"
new_ca "$root/client" "Axis Vector defense client CA"

mkdir -p "$root/out/edge" "$root/out/haproxy" "$root/out/waf" "$root/out/k6" \
    "$root/out/vm/core-a" "$root/out/vm/core-b" "$root/out/vm/haproxy" \
    "$root/out/ca" "$root/out/client-ca"

issue "$root/server" edge "$root/out/edge/tls" serverAuth \
    "DNS:edge,DNS:localhost,IP:127.0.0.1,IP:10.214.61.3"
issue "$root/server" haproxy "$root/out/haproxy/tls" serverAuth \
    "DNS:haproxy,DNS:localhost,IP:127.0.0.1"
issue "$root/server" waf "$root/out/waf/tls" serverAuth \
    "DNS:waf,DNS:localhost,IP:127.0.0.1,IP:10.214.61.4"
issue "$root/server" core-a "$root/out/vm/core-a/tls" serverAuth \
    "DNS:core,DNS:core-a,DNS:localhost,IP:127.0.0.1"
issue "$root/server" core-b "$root/out/vm/core-b/tls" serverAuth \
    "DNS:core,DNS:core-b,DNS:localhost,IP:127.0.0.1"
issue "$root/client" haproxy "$root/out/haproxy/client" clientAuth "DNS:haproxy"
issue "$root/client" k6 "$root/out/k6/client" clientAuth "DNS:k6"

cp "$root/server/ca.crt" "$root/out/edge/ca.crt"
cp "$root/server/ca.crt" "$root/out/haproxy/ca.crt"
cp "$root/server/ca.crt" "$root/out/waf/ca.crt"
cp "$root/server/ca.crt" "$root/out/k6/ca.crt"
cp "$root/server/ca.crt" "$root/out/vm/core-a/ca.crt"
cp "$root/server/ca.crt" "$root/out/vm/core-b/ca.crt"
cp "$root/client/ca.crt" "$root/out/vm/core-a/client-ca.crt"
cp "$root/client/ca.crt" "$root/out/vm/core-b/client-ca.crt"
cp "$root/server/ca.crt" "$root/out/vm/haproxy/ca.crt"
cp "$root/client/ca.crt" "$root/out/haproxy/client-ca.crt"
cp "$root/client/crl.pem" "$root/out/haproxy/client.crl"
cp "$root/server/crl.pem" "$root/out/edge/server.crl"
cat "$root/out/haproxy/tls.crt" "$root/out/haproxy/tls.key" > "$root/out/haproxy/tls.pem"
cat "$root/out/haproxy/client.crt" "$root/out/haproxy/client.key" > "$root/out/haproxy/client.pem"
cat "$root/out/haproxy/tls.crt" "$root/out/haproxy/tls.key" > "$root/out/vm/haproxy/tls.pem"
cp "$root/out/haproxy/client.pem" "$root/out/vm/haproxy/client.pem"
cp "$root/client/ca.crt" "$root/out/vm/haproxy/client-ca.crt"
cp "$root/client/crl.pem" "$root/out/vm/haproxy/client.crl"
cp -R "$root/server/." "$root/out/ca/"
cp -R "$root/client/." "$root/out/client-ca/"

# Public installation CA only. Never copy a key or a password.
if [ -f ../../.local/ca.crt ] && openssl x509 -in ../../.local/ca.crt -noout -subject >/dev/null 2>&1; then
    cp ../../.local/ca.crt "$root/out/haproxy/upstream-ca.crt"
    echo "Attached public installation CA for upstream Core."
else
    echo "No installation CA at deploy/.local/ca.crt. Upstream verify needs run/haproxy/upstream-ca.crt."
fi

chmod 755 "$root/out" "$root/out"/* "$root/out"/vm "$root/out"/vm/* 2>/dev/null || true
chmod 444 "$root/out"/edge/* "$root/out"/haproxy/* "$root/out"/waf/* "$root/out"/k6/* \
    "$root/out"/vm/core-a/* "$root/out"/vm/core-b/* "$root/out"/vm/haproxy/* \
    "$root/out"/ca/ca.crt "$root/out"/ca/crl.pem "$root/out"/client-ca/ca.crt \
    "$root/out"/client-ca/crl.pem 2>/dev/null || true
chmod 600 "$root/out"/ca/ca.key "$root/out"/client-ca/client-ca.key 2>/dev/null || true
chmod 600 "$root/out"/ca/ca.key "$root/out"/client-ca/ca.key
touch "$root/out/.complete"
mv "$root/out" run
trap - EXIT
rm -rf "$root"
echo "Prepared deploy/defense/edge/run for the two-VM path. Compose ingress stays on deploy/.local."
