#!/usr/bin/env python3
import json
import os
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

NAME = os.environ.get("PATRONI_NAME", "")
ADMIT = os.environ.get("ADMIT_FILE", "/admit/current")
PATRONI = "http://127.0.0.1:8008"
FLAG = "/var/lib/postgresql/data/.axis-init-complete"


def patroni():
    with urllib.request.urlopen(PATRONI + "/patroni", timeout=2) as response:
        return json.load(response)


def read_admit():
    try:
        parts = open(ADMIT).read().split()
    except FileNotFoundError:
        return None
    if len(parts) != 3:
        return None
    return parts


def snapshot():
    info = patroni()
    role = info.get("role") or ""
    return {
        "name": NAME,
        "role": role,
        "primary": role in ("master", "primary"),
        "timeline": str(info.get("timeline")),
        "sysid": str(info.get("database_system_identifier")),
    }


def write_admit(snap):
    os.makedirs(os.path.dirname(ADMIT), exist_ok=True)
    text = f"{snap['sysid']} {snap['timeline']} {snap['name']}\n"
    temporary = ADMIT + ".tmp"
    with open(temporary, "w") as handle:
        handle.write(text)
    os.replace(temporary, ADMIT)


def maybe_bootstrap():
    if os.path.exists(ADMIT) or not os.path.exists(FLAG):
        return
    try:
        snap = snapshot()
    except Exception:
        return
    if not snap["primary"] or snap["sysid"] in ("", "None"):
        return
    try:
        fd = os.open(ADMIT, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        return
    os.write(fd, f"{snap['sysid']} {snap['timeline']} {snap['name']}\n".encode())
    os.close(fd)
    print(f"admit bootstrap {snap['name']} timeline {snap['timeline']}", flush=True)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?", 1)[0] != "/admit":
            self.send_response(404)
            self.end_headers()
            return
        try:
            snap = snapshot()
        except Exception:
            self.send_response(503)
            self.end_headers()
            return
        ok = snap["primary"] and read_admit() == [snap["sysid"], snap["timeline"], NAME]
        self.send_response(200 if ok else 503)
        self.end_headers()
        self.wfile.write(b"ok\n" if ok else b"closed\n")

    def log_message(self, fmt, *args):
        return


def serve():
    def loop():
        while True:
            try:
                maybe_bootstrap()
            except Exception:
                pass
            time.sleep(2)

    threading.Thread(target=loop, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8018), Handler).serve_forever()


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if cmd == "serve":
        serve()
        return
    try:
        snap = snapshot()
    except Exception as exc:
        print("patroni unavailable", file=sys.stderr)
        raise SystemExit(1) from exc
    if cmd == "status":
        kind = "primary" if snap["primary"] else "replica"
        print(f"{kind} {snap['name']} {snap['timeline']} {snap['sysid']}")
        raise SystemExit(0 if snap["primary"] else 2)
    if cmd == "force":
        expected = f"{snap['sysid']} {snap['timeline']} {snap['name']}"
        if not snap["primary"] or len(sys.argv) != 3 or sys.argv[2] != expected:
            raise SystemExit(2)
        write_admit(snap)
        print(f"admit {snap['name']} timeline {snap['timeline']}")
        return
    raise SystemExit("usage: admit.py [serve|status|force]")


if __name__ == "__main__":
    main()
