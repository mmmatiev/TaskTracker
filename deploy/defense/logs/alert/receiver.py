"""Локальный приёмник alert и warning. Слушает HTTPS и пишет только белый список полей."""

import json
import os
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import redact

ALLOW = {
    "kind",
    "rule",
    "node",
    "service",
    "instance",
    "outcome",
    "account",
    "count",
    "since",
    "at",
    "recovered_at",
    "correlation_id",
    "window_seconds",
    "replica",
    "message",
    "id",
}
KINDS = {"alert", "warning"}
MAX_BODY = 65536
STORE = Path(os.environ.get("AXIS_ALERT_STORE", "/data/received.jsonl"))


def accept(document):
    if not isinstance(document, dict):
        return None, "object required"
    if document.get("kind") not in KINDS:
        return None, "kind"
    if not document.get("rule") or not document.get("service"):
        return None, "rule"
    keys = redact.load_keys()
    for key in document:
        if key not in ALLOW or redact.key_forbidden(key, keys):
            return None, "field"
    cleaned = {}
    for key in ALLOW:
        if key not in document:
            continue
        value = document[key]
        if isinstance(value, str):
            filtered = redact.scrub(value, keys)
            if filtered != value:
                return None, "secret"
            cleaned[key] = value
        elif isinstance(value, int) and key in ("count", "window_seconds"):
            cleaned[key] = value
        elif key in ("count", "window_seconds") and isinstance(value, str) and value.isdigit():
            cleaned[key] = int(value)
        else:
            return None, "type"
    return cleaned, ""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send(200, b"ok\n", "text/plain; charset=utf-8")
            return
        if path == "/received":
            if STORE.exists():
                body = STORE.read_bytes()
            else:
                body = b""
            self._send(200, body, "application/x-ndjson")
            return
        self._send(404, b"not found\n", "text/plain; charset=utf-8")

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path != "/notify":
            self._send(404, b"not found\n", "text/plain; charset=utf-8")
            return
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0 or length > MAX_BODY:
            self._send(400, b"size\n", "text/plain; charset=utf-8")
            return
        raw = self.rfile.read(length)
        try:
            document = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            self._send(400, b"json\n", "text/plain; charset=utf-8")
            return
        cleaned, reason = accept(document)
        if cleaned is None:
            self._send(400, reason.encode("ascii") + b"\n", "text/plain; charset=utf-8")
            return
        STORE.parent.mkdir(parents=True, exist_ok=True)
        with STORE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(cleaned, ensure_ascii=False) + "\n")
        self._send(204, b"", "text/plain; charset=utf-8")

    def _send(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def log_message(self, fmt, *args):
        del fmt, args
        print(f"{self.command} {self.path.split('?', 1)[0]} {self.client_address[0]}")


def main():
    host = os.environ.get("AXIS_ALERT_HOST", "0.0.0.0")
    port = int(os.environ.get("AXIS_ALERT_PORT", "9444"))
    cert = os.environ["AXIS_ALERT_CERT"]
    key = os.environ["AXIS_ALERT_KEY"]
    server = ThreadingHTTPServer((host, port), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    print(f"alert receiver https://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
