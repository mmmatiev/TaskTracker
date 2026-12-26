"""Доводит учебный Graylog до приёма GELF TCP/TLS. Пароль читается из файла и не печатается."""

import json
import os
import ssl
import time
import urllib.error
import urllib.request
from pathlib import Path

INPUT_TITLE = "Axis GELF TCP TLS 12201"
INPUT_BODY = {
    "title": INPUT_TITLE,
    "type": "org.graylog2.inputs.gelf.tcp.GELFTCPInput",
    "global": True,
    "configuration": {
        "bind_address": "0.0.0.0",
        "port": 12201,
        "recv_buffer_size": 1048576,
        "tls_enable": True,
        "tls_cert_file": "/etc/graylog/tls/gelf.crt",
        "tls_key_file": "/etc/graylog/tls/gelf.key",
        "tls_client_auth": "disabled",
        "tls_client_auth_cert_file": "",
        "use_null_delimiter": True,
        "number_worker_threads": 2,
        "override_source": None,
        "charset_name": "UTF-8",
        "decompress_size_limit": 8388608,
    },
}
PREFLIGHT = (
    ("POST", "/api/ca", {"organization": "Axis Vector Local"}),
    ("POST", "/api/generate", {"organization": "Axis Vector Local"}),
    ("POST", "/api/certificates/ca/create", {"organization": "Axis Vector Local"}),
    ("POST", "/api/renewal_policy", {"mode": "Automatic", "certificate_lifetime": "P30D"}),
    ("POST", "/api/preflight/finish", {}),
)


def password():
    return Path(os.environ["GRAYLOG_ROOT_PASSWORD_FILE"]).read_text(encoding="utf-8").strip()


def request(url, method, path, user, secret, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    call = urllib.request.Request(url + path, data=data, method=method)
    token = urllib.request.base64.b64encode(f"{user}:{secret}".encode("utf-8")).decode("ascii")
    call.add_header("Authorization", f"Basic {token}")
    call.add_header("X-Requested-By", "axis-logs-bootstrap")
    call.add_header("Accept", "application/json")
    if data is not None:
        call.add_header("Content-Type", "application/json")
    context = ssl._create_unverified_context()
    try:
        with urllib.request.urlopen(call, context=context, timeout=10) as response:
            return response.status, response.read(2_000_000)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(2_000_000)


def alive(url, user, secret):
    status, body = request(url, "GET", "/api/system/lbstatus", user, secret)
    text = body.decode("utf-8", errors="replace").strip().upper()
    return status == 200 and "ALIVE" in text


def inputs_ready(url, user, secret):
    status, body = request(url, "GET", "/api/system/inputs", user, secret)
    if status != 200:
        return False
    try:
        document = json.loads(body.decode("utf-8", errors="replace") or "{}")
    except json.JSONDecodeError:
        return False
    inputs = document.get("inputs", []) if isinstance(document, dict) else []
    return any(isinstance(item, dict) and item.get("title") == INPUT_TITLE for item in inputs)


def main():
    url = os.environ.get("GRAYLOG_URL", "http://logs-graylog:9000").rstrip("/")
    user = os.environ.get("GRAYLOG_ROOT_USER", "admin")
    secret = password()
    deadline = time.monotonic() + 480
    preflight_done = False
    while time.monotonic() < deadline:
        if inputs_ready(url, user, secret):
            print("gelf input already present")
            return
        if alive(url, user, secret):
            status, _body = request(url, "POST", "/api/system/inputs", user, secret, INPUT_BODY)
            print(f"create input status={status}")
            if status in (201, 200) or inputs_ready(url, user, secret):
                print("gelf tcp tls input ready")
                return
        elif not preflight_done:
            for method, path, payload in PREFLIGHT:
                status, _body = request(url, method, path, user, secret, payload)
                print(f"preflight {method} {path} status={status}")
            preflight_done = True
        time.sleep(5)
    raise SystemExit(
        "graylog input was not created; finish Data Node preflight in the UI and rerun logs-bootstrap"
    )


if __name__ == "__main__":
    main()
