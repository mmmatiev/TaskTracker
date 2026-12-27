"""Read-only checks by default. Run against the local Compose stack only."""

import http.client
import json
import errno
import os
from pathlib import Path
import ssl
import subprocess
import sys
import time

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"
os.chdir(DEPLOY)
HTTPS_PORT = int(os.environ.get("AXIS_HTTPS_PORT", "443"))


def compose(*args, capture=True, stdin=None):
    command = ["docker", "compose", *args]
    return subprocess.run(
        command, input=stdin, text=True, check=True, stdout=subprocess.PIPE if capture else None
    ).stdout


def execute(service, *args, **kwargs):
    return compose("exec", "-T", service, *args, **kwargs)


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def request(path, status, *, data=None, headers=None):
    conn = http.client.HTTPSConnection(
        "localhost",
        HTTPS_PORT,
        timeout=10,
        context=ssl.create_default_context(cafile=".local/ca.crt"),
    )
    try:
        conn.request("GET" if data is None else "POST", path, data, headers or {})
        response = conn.getresponse()
        body = response.read()
        require(response.status == status, f"{path}: HTTP {response.status}, expected {status}")
        print(f"HTTPS {path} → {status}")
        return body
    finally:
        conn.close()


def home_page():
    # A healthy in-container listener can precede the host port forward on Docker Desktop.
    deadline = time.monotonic() + 15
    retries = {errno.ECONNRESET, errno.ECONNREFUSED, errno.EPIPE, errno.ETIMEDOUT}
    while True:
        try:
            return request("/", 200).decode()
        except OSError as error:
            if isinstance(error, ssl.SSLCertVerificationError):
                raise
            if error.errno not in retries and not isinstance(
                error, (ssl.SSLEOFError, TimeoutError, http.client.RemoteDisconnected)
            ):
                raise
            if time.monotonic() >= deadline:
                raise
            print(f"Waiting for localhost:{HTTPS_PORT} ({type(error).__name__})")
            time.sleep(0.5)


def routes(profile):
    home = home_page()
    require("Axis Vector" in home and "/assets/" in home, "Web bundle missing")
    result = request("/api/v1/demo/hello", 404 if profile == "daily" else 200)
    if profile != "daily":
        require(json.loads(result) == {"message": "hello-world"}, "Unexpected hello")
    payload = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}'
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    request("/mcp", 401, data=payload, headers=headers)
    request(
        "/mcp", 401, data=payload, headers={**headers, "Authorization": "Bearer synthetic-test"}
    )
    for path in ["/internal/v1/auth/agent-context", "/ready", "/live"]:
        request(path, 404)


def check_mtls():
    # Only the MCP client reaches the HTTP-level Bearer check.
    print(
        execute(
            "mcp",
            "python",
            "-",
            stdin="""
import http.client, ssl
for identity in ['client', None, 'tls']:
    context = ssl.create_default_context(cafile='/run/axis/ca.crt')
    if identity:
        context.load_cert_chain(f'/run/axis/{identity}.crt', f'/run/axis/{identity}.key')
    conn = http.client.HTTPSConnection('core', 8446, timeout=5, context=context)
    try:
        conn.request('POST', '/internal/v1/auth/agent-context', '{}', {'Content-Type':'application/json'})
        code = conn.getresponse().status
    except (ssl.SSLError, ConnectionResetError, http.client.RemoteDisconnected):
        if identity == 'client':
            raise
        print('8446 rejected', identity or 'no certificate')
    else:
        if identity != 'client' or code != 401:
            raise RuntimeError(f'unexpected mTLS response for {identity}: {code}')
        print('8446 accepted MCP client certificate')
    finally:
        conn.close()
""",
        ).strip()
    )


def readiness(failed=None):
    code = 503 if failed == "postgres" else 200
    state = "not_ready" if failed == "postgres" else ("degraded" if failed else "ready")
    expected = {name: name != failed for name in ("postgres", "redis", "rabbitmq")}
    for _ in range(25):
        out = execute(
            "core",
            "python",
            "-c",
            """
import ssl, http.client
conn = http.client.HTTPSConnection('localhost', 8445, timeout=8,
    context=ssl.create_default_context(cafile='/run/axis/ca.crt'))
conn.request('GET', '/ready')
r = conn.getresponse()
print(r.status, r.read().decode())
""",
        ).strip()
        http_code, raw = out.split(" ", 1)
        if int(http_code) == code and json.loads(raw) == {
            "status": state,
            "dependencies": expected,
        }:
            print(out)
            return
        time.sleep(1)
    raise RuntimeError(f"Expected {state}, failed dependency {failed}, observed {out}")


def inspect_stack():
    ids = compose("ps", "-q").split()
    containers = json.loads(subprocess.check_output(["docker", "inspect", *ids]))
    services = {c["Config"]["Labels"]["com.docker.compose.service"]: c for c in containers}
    require(
        set(services) == {"core", "worker", "mcp", "web", "edge", "postgres", "redis", "rabbitmq"},
        "Expected eight running services",
    )
    nets = {}
    for name, c in services.items():
        bindings = c["HostConfig"]["PortBindings"] or {}
        allowed = (
            {"443/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(HTTPS_PORT)}]}
            if name == "edge"
            else {}
        )
        require(bindings == allowed, f"Unexpected published ports for {name}: {bindings}")
        require(c["State"]["Health"]["Status"] == "healthy", f"{name} unhealthy")
        for network in c["NetworkSettings"]["Networks"]:
            nets.setdefault(network, []).append(name)
    expected = [
        "core edge",
        "edge mcp",
        "edge web",
        "edge",
        "core mcp",
        "core postgres",
        "core redis",
        "core rabbitmq",
        "rabbitmq worker",
    ]
    require(
        sorted(" ".join(sorted(pair)) for pair in nets.values()) == sorted(expected),
        f"Network membership mismatch: {nets}",
    )
    print(f"8 services, 9 networks, only 127.0.0.1:{HTTPS_PORT} published")
    return execute("core", "printenv", "AXIS_PROFILE").strip()


def smoke():
    profile = inspect_stack()
    require(profile in ("local", "defense", "daily"), f"Unexpected profile: {profile}")
    readiness()
    routes(profile)
    check_mtls()
    print("Smoke OK", profile)


if __name__ == "__main__":
    if len(sys.argv) != 1:
        sys.exit("Usage: python3 tests/smoke.py")
    smoke()
