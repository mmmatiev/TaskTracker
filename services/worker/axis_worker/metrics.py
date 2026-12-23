"""Prometheus text for Worker. Labels are only the bounded kind."""

import asyncio
import threading

_RETRIES = ("job", "session")
_ERRORS = ("invalid", "republish")
_lock = threading.Lock()
_retries = {kind: 0 for kind in _RETRIES}
_errors = {kind: 0 for kind in _ERRORS}
PORT = 9104


def note_retry(kind):
    if kind not in _retries:
        return
    with _lock:
        _retries[kind] += 1


def note_error(kind):
    if kind not in _errors:
        return
    with _lock:
        _errors[kind] += 1


def render():
    with _lock:
        retries = dict(_retries)
        errors = dict(_errors)
    lines = [
        "# HELP axis_app_info Worker metrics endpoint.",
        "# TYPE axis_app_info gauge",
        'axis_app_info{service="worker"} 1',
        "# HELP axis_worker_retries_total Job republish or consumer session retry.",
        "# TYPE axis_worker_retries_total counter",
    ]
    for kind in _RETRIES:
        lines.append(f'axis_worker_retries_total{{kind="{kind}"}} {retries[kind]}')
    lines.append("# HELP axis_worker_errors_total Invalid jobs and republish failures.")
    lines.append("# TYPE axis_worker_errors_total counter")
    for kind in _ERRORS:
        lines.append(f'axis_worker_errors_total{{kind="{kind}"}} {errors[kind]}')
    return "\n".join(lines) + "\n"


async def serve(port=PORT):
    """Plain HTTP /metrics on the container network. Daily does not publish it."""

    async def handle(reader, writer):
        body = b""
        status = b"404 Not Found"
        try:
            raw = await asyncio.wait_for(reader.read(2048), 2)
            parts = raw.split(b"\r\n", 1)[0].split()
            if len(parts) >= 2 and parts[0] == b"GET" and parts[1] == b"/metrics":
                body = (await asyncio.to_thread(render)).encode()
                status = b"200 OK"
        except Exception:
            body = b""
            status = b"500 Internal Server Error"
        try:
            writer.write(
                b"HTTP/1.0 "
                + status
                + b"\r\nContent-Type: text/plain; version=0.0.4; charset=utf-8\r\n"
                b"Cache-Control: no-store\r\nContent-Length: "
                + str(len(body)).encode("ascii")
                + b"\r\nConnection: close\r\n\r\n"
                + body
            )
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    server = await asyncio.start_server(handle, "0.0.0.0", port)
    async with server:
        await server.serve_forever()
