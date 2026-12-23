"""Prometheus text for Core. Labels never carry task or user identifiers."""

import asyncio
import re
import threading

BUCKETS = (
    ("0.005", 0.005),
    ("0.01", 0.01),
    ("0.025", 0.025),
    ("0.05", 0.05),
    ("0.1", 0.1),
    ("0.25", 0.25),
    ("0.5", 0.5),
    ("1", 1.0),
    ("2", 2.0),
    ("5", 5.0),
)
_ROUTE = re.compile(r"/api/[A-Za-z0-9_./{}-]{0,80}")
_METHOD = re.compile(r"[A-Z]{1,10}")
_lock = threading.Lock()
_buckets = {}
_sums = {}
_conflicts = 0
_outbox_errors = 0
PORT = 9102


def note_acceptance_conflict():
    """Count one VERSION_CONFLICT. The series has no per-task labels."""
    global _conflicts
    with _lock:
        _conflicts += 1


def observe_http(request, response, elapsed):
    """Record public /api duration. Health probes and raw ids are dropped."""
    try:
        route = request.scope.get("route")
        template = getattr(route, "path", None)
        raw = request.url.path
        if template is None:
            if not raw.startswith("/api/"):
                return
            template = "unmatched"
        elif not str(template).startswith("/api/"):
            return
        template = str(template)
        if _ROUTE.fullmatch(template) is None:
            template = "unmatched"
        method = request.method if _METHOD.fullmatch(request.method or "") else "OTHER"
        status = getattr(response, "status_code", 0) or 0
        if not isinstance(status, int) or status < 0 or status > 599:
            status = 0
        seconds = float(elapsed)
        if seconds < 0:
            seconds = 0.0
        key = (method, template, str(status))
        with _lock:
            counts = _buckets.get(key)
            if counts is None:
                counts = [0] * (len(BUCKETS) + 1)
                _buckets[key] = counts
            for index, (_label, bound) in enumerate(BUCKETS):
                if seconds <= bound:
                    counts[index] += 1
            counts[-1] += 1
            _sums[key] = _sums.get(key, 0.0) + seconds
    except Exception:
        return


def _outbox():
    try:
        from axis_core.db import connection

        with connection() as conn:
            conn.execute("SET statement_timeout = '2s'")
            row = conn.execute(
                """SELECT COUNT(*) AS n,
                          EXTRACT(EPOCH FROM (clock_timestamp() - MIN(occurred_at))) AS age
                   FROM outbox_event
                   WHERE status IN ('pending', 'leased')"""
            ).fetchone()
        count = int(row["n"])
        age = 0.0 if row["age"] is None else max(0.0, float(row["age"]))
        return count, age, False
    except Exception:
        return None, None, True


def _esc(value):
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def render():
    global _outbox_errors
    count, age, failed = _outbox()
    with _lock:
        if failed:
            _outbox_errors += 1
        errors = _outbox_errors
        conflicts = _conflicts
        snapshot = {
            key: (list(counts), _sums.get(key, 0.0)) for key, counts in _buckets.items()
        }
    lines = [
        "# HELP axis_app_info Core metrics endpoint.",
        "# TYPE axis_app_info gauge",
        'axis_app_info{service="core"} 1',
        "# HELP axis_acceptance_conflicts_total VERSION_CONFLICT responses, including a lost concurrent accept.",
        "# TYPE axis_acceptance_conflicts_total counter",
        f"axis_acceptance_conflicts_total {conflicts}",
        "# HELP axis_outbox_scrape_errors_total Failed reads of outbox age.",
        "# TYPE axis_outbox_scrape_errors_total counter",
        f"axis_outbox_scrape_errors_total {errors}",
        "# HELP axis_http_request_duration_seconds Public API duration. Health probes are omitted.",
        "# TYPE axis_http_request_duration_seconds histogram",
    ]
    for (method, route, status), (counts, total) in sorted(snapshot.items()):
        labels = f'method="{_esc(method)}",route="{_esc(route)}",status="{_esc(status)}"'
        for (label, _bound), value in zip(BUCKETS, counts):
            lines.append(
                f'axis_http_request_duration_seconds_bucket{{{labels},le="{label}"}} {value}'
            )
        lines.append(
            f'axis_http_request_duration_seconds_bucket{{{labels},le="+Inf"}} {counts[-1]}'
        )
        lines.append(f"axis_http_request_duration_seconds_sum{{{labels}}} {total:.6f}")
        lines.append(
            f"axis_http_request_duration_seconds_count{{{labels}}} {counts[-1]}"
        )
    lines.append("# HELP axis_outbox_unsent_events Pending or leased outbox rows.")
    lines.append("# TYPE axis_outbox_unsent_events gauge")
    lines.append(
        "# HELP axis_outbox_oldest_unsent_seconds Age of the oldest pending or leased outbox event."
    )
    lines.append("# TYPE axis_outbox_oldest_unsent_seconds gauge")
    if count is not None:
        lines.append(f"axis_outbox_unsent_events {count}")
        lines.append(f"axis_outbox_oldest_unsent_seconds {age:.3f}")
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
