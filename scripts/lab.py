"""Shared HTTP and Compose operations for the acceptance scenarios."""

import json
import os
import subprocess
import time
from datetime import datetime, timezone
from itertools import repeat
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def compose(*args, ha=False, timeout=30, check=True):
    command = ["docker", "compose", "-f", "docker-compose.yml"]
    if ha:
        command += ["-f", "docker-compose.ha.yml"]
    completed = subprocess.run(
        [*command, *args], cwd=ROOT, text=True, capture_output=True, timeout=timeout,
    )
    if check and completed.returncode:
        raise RuntimeError(f"Compose {args[0]} завершился с кодом {completed.returncode}: {completed.stderr.strip()}")
    return completed.stdout.strip()


def http(path, method="GET", body=None):
    url = os.getenv("TRACKER_URL", "http://127.0.0.1:8080") + "/api" + path
    data = json.dumps(body).encode() if body is not None else None
    request = Request(url, data=data, headers={"Content-Type": "application/json"}, method=method)
    try:
        with urlopen(request, timeout=8) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
    except HTTPError as error:
        error.close()
        return error.code, None
    except (URLError, TimeoutError):
        return 0, None


def expect(status, path, method="GET", body=None):
    actual, data = http(path, method, body)
    if actual != status:
        raise RuntimeError(f"{method} {path} → {actual}; ожидался HTTP {status}")
    return data


def wait_for(check, timeout, description):
    until = time.monotonic() + timeout
    for _ in repeat(None):
        value = check()
        if value:
            return value
        delay = until - time.monotonic()
        if delay <= 0:
            raise RuntimeError(f"Не выполнено за {timeout:.1f} с: {description}")
        time.sleep(min(0.5, delay))


def completed_history(task_id):
    status, rows = http("/history")
    if status == 200:
        return next((item for item in rows if item["task_id"] == task_id), None)


def baseline(label):
    original = expect(201, "/tasks", "POST", {"title": f"{label} {uuid4().hex[:8]}"})
    task = expect(200, f"/tasks/{original['id']}/complete", "POST")
    row = wait_for(lambda: completed_history(task["id"]), 20, "контрольная история")
    return task, row


def preserved(task, row):
    tasks = expect(200, "/tasks")
    return task in tasks and completed_history(task["id"]) == row
