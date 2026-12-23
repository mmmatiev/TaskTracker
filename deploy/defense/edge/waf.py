#!/usr/bin/env python3
"""WAF in front of Caddy. Stdlib only. The TCP peer is the client address."""

import json
import os
import socket
import ssl
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTEN = os.environ.get("WAF_LISTEN", "0.0.0.0:8447")
UPSTREAM_HOST = os.environ.get("WAF_UPSTREAM_HOST", "edge")
UPSTREAM_PORT = int(os.environ.get("WAF_UPSTREAM_PORT", "443"))
CA = os.environ.get("WAF_CA", "/run/axis/ca.crt")
CERT = os.environ.get("WAF_CERT", "/run/axis/tls.crt")
KEY = os.environ.get("WAF_KEY", "/run/axis/tls.key")
SNI = os.environ.get("WAF_SNI", "edge")
ALLOW_PATH = os.environ.get("WAF_ALLOW", "/opt/axis/policy/allow-ips.txt")
DENY_PATH = os.environ.get("WAF_DENY", "/opt/axis/policy/deny-ips.txt")
LIMIT = int(os.environ.get("WAF_LIMIT", "10"))
WINDOW = float(os.environ.get("WAF_WINDOW", "60"))
MAX_BYTES = int(os.environ.get("WAF_MAX_BYTES", "1048576"))
METRICS_LISTEN = os.environ.get("METRICS_LISTEN", "0.0.0.0:2019")
METRICS_SOCK = os.environ.get("METRICS_SOCK", "/run/caddy-admin/admin.sock")

IDENTITY = {"x-actor", "x-role", "x-user-id"}
HOP = {
    "connection",
    "keep-alive",
    "proxy-connection",
    "transfer-encoding",
    "upgrade",
    "te",
    "trailer",
}
RATE = {}
RATE_LOCK = threading.Lock()


def load_ips(path):
    found = set()
    try:
        handle = open(path, encoding="utf-8")
    except OSError:
        return found
    with handle:
        for line in handle:
            line = line.split("#", 1)[0].strip()
            if line:
                found.add(line)
    return found


HOST_LABELS = {"host.docker.internal", "gateway.docker.internal"}


def ipv4_ok(ip):
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    try:
        nums = [int(part) for part in parts]
    except ValueError:
        return False
    return all(0 <= part <= 255 for part in nums)


def parse_host_allow(text, labels=HOST_LABELS):
    found = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2 or not ipv4_ok(parts[0]):
            continue
        names = {label.rstrip(".") for label in parts[1:]}
        if names & labels:
            found.add(parts[0])
    return found


def parse_default_gateways(text):
    found = set()
    for line in text.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 3 or fields[1] != "00000000":
            continue
        try:
            raw = int(fields[2], 16)
        except ValueError:
            continue
        if raw == 0:
            continue
        ip = ".".join(str((raw >> (8 * i)) & 255) for i in range(4))
        if ipv4_ok(ip):
            found.add(ip)
    return found


def read_text(path):
    try:
        handle = open(path, encoding="utf-8")
    except OSError:
        return ""
    with handle:
        return handle.read()


def local_host_ips():
    # Docker Desktop does not present the Mac as 127.0.0.1. The published-port
    # peer is the host name in /etc/hosts or the bridge default gateway.
    found = parse_host_allow(read_text("/etc/hosts"))
    found.update(parse_default_gateways(read_text("/proc/net/route")))
    return found


def is_private(ip):
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    try:
        nums = [int(part) for part in parts]
    except ValueError:
        return False
    if any(part < 0 or part > 255 for part in nums):
        return False
    if nums[0] == 10 or (nums[0] == 192 and nums[1] == 168):
        return True
    return nums[0] == 172 and 16 <= nums[1] <= 31


def acl_allows(peer, allow, deny):
    if peer in deny:
        return False
    if peer in allow or peer.startswith("127."):
        return True
    return is_private(peer)


def rate_ok(table, ip, now, limit=LIMIT, window=WINDOW):
    start, count = table.get(ip, (now, 0))
    if now - start >= window:
        start, count = now, 0
    if count >= limit:
        table[ip] = (start, count)
        return False
    table[ip] = (start, count + 1)
    return True


def method_blocked(method, path):
    return path == "/api/v1/today" and method not in ("GET", "HEAD")


def json_command(method, path, content_type):
    if not (path == "/mcp" or path == "/api/v1" or path.startswith("/api/v1/")):
        return False
    if method in ("POST", "PUT", "PATCH", "DELETE"):
        return True
    return content_type.lower().split(";", 1)[0].strip() == "application/json"


def size_blocked(method, path, content_type, length, max_bytes=MAX_BYTES):
    if length is None or not json_command(method, path, content_type):
        return False
    return length > max_bytes


def log_event(rule, action, status, peer, method, path, upstream):
    print(
        json.dumps(
            {
                "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "component": "waf",
                "rule": rule,
                "action": action,
                "status": status,
                "peer": peer,
                "method": method,
                "path": path[:200],
                "upstream": upstream,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


def parse_headers(blob):
    lines = blob.decode("iso-8859-1").split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3:
        raise ValueError("request")
    method, target, version = parts
    headers = []
    for line in lines[1:]:
        if not line:
            continue
        if ":" not in line:
            raise ValueError("header")
        name, value = line.split(":", 1)
        headers.append((name.strip(), value.strip()))
    return method.upper(), target, version, headers


def header_values(headers, name):
    want = name.lower()
    return [value for key, value in headers if key.lower() == want]


def content_length(headers):
    values = header_values(headers, "content-length")
    if not values:
        return None
    if len(values) != 1 or not values[0].isdigit():
        raise ValueError("length")
    return int(values[0])


def send_block(conn, status, rule):
    body = (rule + "\n").encode()
    reason = {
        400: "Bad Request",
        403: "Forbidden",
        411: "Length Required",
        413: "Payload Too Large",
        429: "Too Many Requests",
        502: "Bad Gateway",
    }.get(status, "Error")
    head = (
        f"HTTP/1.1 {status} {reason}\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        f"X-WAF-Rule: {rule}\r\n"
        "Cache-Control: no-store\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode()
    try:
        conn.sendall(head + body)
    except OSError:
        pass


def read_headers(conn):
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = conn.recv(1024)
        if not chunk:
            return None, b""
        buf += chunk
        if len(buf) > 16384:
            return "too-large", b""
    head, rest = buf.split(b"\r\n\r\n", 1)
    return head, rest


def read_exact(conn, buf, count):
    while len(buf) < count:
        chunk = conn.recv(min(65536, count - len(buf)))
        if not chunk:
            break
        buf += chunk
    return buf


def forward(conn, method, target, headers, body):
    drop = IDENTITY | HOP | {"expect", "content-length"}
    kept = [(name, value) for name, value in headers if name.lower() not in drop]
    if not any(name.lower() == "host" for name, _value in kept):
        kept.append(("Host", UPSTREAM_HOST))
    kept.append(("Content-Length", str(len(body))))
    kept.append(("Connection", "close"))
    payload = (
        f"{method} {target} HTTP/1.1\r\n"
        + "".join(f"{name}: {value}\r\n" for name, value in kept)
        + "\r\n"
    ).encode("iso-8859-1") + body
    context = ssl.create_default_context(cafile=CA)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    raw = socket.create_connection((UPSTREAM_HOST, UPSTREAM_PORT), 5)
    try:
        upstream = context.wrap_socket(raw, server_hostname=SNI)
        upstream.settimeout(60)
        upstream.sendall(payload)
        while True:
            chunk = upstream.recv(65536)
            if not chunk:
                break
            conn.sendall(chunk)
    finally:
        raw.close()


def handle_connection(conn, peer):
    allow = load_ips(ALLOW_PATH) | local_host_ips()
    deny = load_ips(DENY_PATH)
    head, rest = read_headers(conn)
    if head is None:
        return
    if head == "too-large":
        send_block(conn, 400, "headers")
        log_event("headers", "block", 400, peer, "", "", False)
        return
    try:
        method, target, _version, headers = parse_headers(head)
    except ValueError:
        send_block(conn, 400, "headers")
        log_event("headers", "block", 400, peer, "", "", False)
        return
    path = target.split("?", 1)[0]
    if path == "/waf/live":
        conn.sendall(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 3\r\nConnection: close\r\n\r\nok\n"
        )
        return
    if not acl_allows(peer, allow, deny):
        send_block(conn, 403, "acl")
        log_event("acl", "block", 403, peer, method, path, False)
        return
    if method_blocked(method, path):
        send_block(conn, 403, "method")
        log_event("method", "block", 403, peer, method, path, False)
        return
    content_type = header_values(headers, "content-type")
    content_type = content_type[0] if content_type else ""
    try:
        length = content_length(headers)
    except ValueError:
        send_block(conn, 400, "size")
        log_event("size", "block", 400, peer, method, path, False)
        return
    if any("chunked" in value.lower() for value in header_values(headers, "transfer-encoding")):
        send_block(conn, 411, "size")
        log_event("size", "block", 411, peer, method, path, False)
        return
    if size_blocked(method, path, content_type, length):
        send_block(conn, 413, "size")
        log_event("size", "block", 413, peer, method, path, False)
        return
    if length is None:
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            body = read_exact(conn, rest, MAX_BYTES + 1)
            if len(body) > MAX_BYTES and json_command(method, path, content_type):
                send_block(conn, 413, "size")
                log_event("size", "block", 413, peer, method, path, False)
                return
        else:
            body = b""
    else:
        body = read_exact(conn, rest, length)
        if len(body) < length:
            send_block(conn, 400, "size")
            log_event("size", "block", 400, peer, method, path, False)
            return
        body = body[:length]
    with RATE_LOCK:
        if not rate_ok(RATE, peer, time.monotonic()):
            send_block(conn, 429, "rate")
            log_event("rate", "block", 429, peer, method, path, False)
            return
    try:
        forward(conn, method, target, headers, body)
    except OSError:
        send_block(conn, 502, "upstream")
        log_event("upstream", "error", 502, peer, method, path, False)
        return
    log_event("pass", "allow", 0, peer, method, path, True)


def decode_chunked(body):
    out = b""
    while body:
        line, sep, body = body.partition(b"\r\n")
        if not sep:
            break
        size = int(line.split(b";", 1)[0] or b"0", 16)
        if size == 0:
            return out
        out += body[:size]
        body = body[size + 2 :]
    return out


def fetch_metrics():
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(3)
    try:
        sock.connect(METRICS_SOCK)
        sock.sendall(b"GET /metrics HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
        data = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
    finally:
        sock.close()
    head, _, body = data.partition(b"\r\n\r\n")
    if b"transfer-encoding: chunked" in head.lower():
        return decode_chunked(body)
    return body


class MetricsHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?", 1)[0] != "/metrics":
            self.send_error(404)
            return
        try:
            body = fetch_metrics()
            status = 200
            ctype = "text/plain; version=0.0.4"
        except OSError:
            body = b"metrics unavailable\n"
            status = 502
            ctype = "text/plain; charset=utf-8"
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        return


def serve_metrics():
    host, port = METRICS_LISTEN.rsplit(":", 1)
    ThreadingHTTPServer((host, int(port)), MetricsHandler).serve_forever()


def safe_handle(conn, peer):
    try:
        conn.settimeout(30)
        handle_connection(conn, peer)
    except Exception as exc:
        log_event("internal", "error", 500, peer, "", type(exc).__name__, False)
    finally:
        try:
            conn.close()
        except OSError:
            pass


def serve_waf():
    host, port = LISTEN.rsplit(":", 1)
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((host, int(port)))
    server.listen(64)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(CERT, KEY)
    print(json.dumps({"component": "waf", "listen": LISTEN, "metrics": METRICS_LISTEN}), flush=True)
    while True:
        raw, addr = server.accept()
        try:
            tls = context.wrap_socket(raw, server_side=True)
        except ssl.SSLError:
            raw.close()
            continue
        threading.Thread(target=safe_handle, args=(tls, addr[0]), daemon=True).start()


def self_test():
    allow = {"10.214.61.10"}
    deny = {"10.214.61.20"}
    assert acl_allows("10.214.61.10", allow, deny)
    assert not acl_allows("10.214.61.20", allow, deny)
    assert acl_allows("10.1.1.1", set(), deny)
    assert acl_allows("127.0.0.1", set(), deny)
    assert not acl_allows("8.8.8.8", set(), set())
    host = parse_host_allow(
        "192.0.2.10 host.docker.internal\n"
        "192.0.2.11 gateway.docker.internal\n"
        "8.8.8.8 example.test\n"
    )
    assert host == {"192.0.2.10", "192.0.2.11"}
    assert acl_allows("192.0.2.10", host, set())
    assert not acl_allows("8.8.8.8", host, set())
    assert not acl_allows("192.0.2.10", host, {"192.0.2.10"})
    gates = parse_default_gateways(
        "Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
        "eth0 00000000 010011AC 0003 0 0 0 00000000 0 0 0\n"
        "eth1 00000000 00000000 0003 0 0 0 00000000 0 0 0\n"
    )
    assert gates == {"172.17.0.1"}
    assert acl_allows("172.17.0.1", gates, deny)
    assert not acl_allows("10.214.61.20", gates | host, deny)
    assert method_blocked("POST", "/api/v1/today")
    assert not method_blocked("GET", "/api/v1/today")
    assert not method_blocked("POST", "/api/v1/tasks")
    assert size_blocked("POST", "/api/v1/tasks", "application/json", 1048577)
    assert not size_blocked("POST", "/api/v1/tasks", "application/json", 1048576)
    assert not size_blocked("GET", "/", "", 1048577)
    table = {}
    for _ in range(10):
        assert rate_ok(table, "10.0.0.1", 1000.0, 10, 60)
    assert not rate_ok(table, "10.0.0.1", 1010.0, 10, 60)
    assert rate_ok(table, "10.0.0.1", 1060.0, 10, 60)
    assert decode_chunked(b"5\r\nhello\r\n0\r\n\r\n") == b"hello"
    print("waf self-test OK")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
    else:
        threading.Thread(target=serve_metrics, daemon=True).start()
        serve_waf()
