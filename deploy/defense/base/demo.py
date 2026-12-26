#!/usr/bin/env python3
"""Показ hello, CRUD, SQL, Redis, серии и прав на проекте axis-defense.

Запуск из любого каталога:
  python3 deploy/defense/base/demo.py hello
Нужен стенд sh deploy/defense/run.sh up: те же файлы Compose, последним defense/wire.yaml.
Вход https://localhost:19464, CA deploy/defense/.local/ca.crt. Daily deploy/.local не используется.
Задайте AXIS_OWNER_LOGIN. Пароль запрашивается в терминале или читается из AXIS_OWNER_PASSWORD.
"""

import getpass
import json
import os
import ssl
import subprocess
import sys
import time
import uuid
from http.client import HTTPSConnection
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[2]
ORIGIN = "https://localhost:19464"
CA = DEPLOY / "defense" / ".local" / "ca.crt"
# Тот же набор, что sh deploy/defense/run.sh up. wire.yaml последний.
STACK = (
    "compose.yaml",
    "defense/base/compose.yaml",
    "defense/edge/compose.yaml",
    "defense/wire.yaml",
)


def compose_argv(*args):
    command = ["docker", "compose", "-p", "axis-defense"]
    for path in STACK:
        command.extend(["-f", path])
    command.extend(args)
    return command


def compose(*args, input_text=None, check=True):
    env = os.environ.copy()
    env["COMPOSE_PROJECT_NAME"] = "axis-defense"
    env.pop("COMPOSE_FILE", None)
    env.pop("COMPOSE_PROFILES", None)
    command = compose_argv(*args)
    result = subprocess.run(
        command,
        cwd=DEPLOY,
        input=input_text,
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    if check and result.returncode != 0:
        sys.stderr.write(result.stderr)
        sys.stderr.write(result.stdout)
        raise SystemExit(result.returncode)
    return result


def project_is_defense():
    result = compose("ps", "-q", check=False)
    if result.returncode != 0:
        raise SystemExit(result.stderr.strip() or "compose ps не выполнен")
    ids = result.stdout.split()
    if not ids:
        raise SystemExit("Стенд axis-defense не запущен. Порядок — в README этого каталога.")
    raw = subprocess.check_output(["docker", "inspect", *ids], text=True)
    for item in json.loads(raw):
        project = item["Config"]["Labels"].get("com.docker.compose.project")
        if project != "axis-defense":
            raise SystemExit("Отказ: контейнер не из проекта axis-defense.")
    return ids


def https(method, path, body=None, cookie="", csrf=""):
    if not CA.is_file():
        raise SystemExit("Нет deploy/defense/.local/ca.crt. Сначала: sh deploy/defense/run.sh up")
    context = ssl.create_default_context(cafile=str(CA))
    payload = None if body is None else json.dumps(body)
    headers = {
        "Origin": ORIGIN,
        "Cookie": cookie,
        "X-CSRF-Token": csrf,
        "Idempotency-Key": str(uuid.uuid4()),
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    for attempt in range(2):
        connection = HTTPSConnection("localhost", 19464, timeout=20, context=context)
        connection.request(method, path, payload, headers)
        response = connection.getresponse()
        raw = response.read()
        if response.status != 429 or response.getheader("X-WAF-Rule") != "rate":
            break
        if attempt:
            raise SystemExit("Квота WAF занята. Закройте другие клиенты Defense.")
        print("Ожидание нового окна WAF (61 с)", flush=True)
        time.sleep(61)
    data = json.loads(raw) if raw else {}
    return response.status, data, response.getheader("Set-Cookie") or ""


def owner_env():
    login = os.environ.get("AXIS_OWNER_LOGIN", "")
    password = os.environ.get("AXIS_OWNER_PASSWORD", "")
    if login and not password and sys.stdin.isatty():
        password = getpass.getpass("Пароль учебного владельца: ")
    if not login or not password:
        raise SystemExit("Задайте AXIS_OWNER_LOGIN и AXIS_OWNER_PASSWORD в окружении процесса.")
    return login, password


def login():
    name, password = owner_env()
    status, data, cookie_header = https(
        "POST", "/api/v1/session", {"login": name, "password": password}
    )
    if status != 200:
        raise SystemExit(
            f"Вход не выполнен, HTTP {status}, код {data.get('error', {}).get('code', '')}"
        )
    marker = "__Host-axis_session="
    if marker not in cookie_header:
        raise SystemExit("Сессионная cookie не получена.")
    cookie = marker + cookie_header.split(marker, 1)[1].split(";", 1)[0]
    return cookie, data["csrf_token"]


def unwrap(data):
    if isinstance(data, dict) and "operation_id" in data and "data" in data:
        return data["data"]
    return data


def call(method, path, cookie, csrf, body=None, expected=200):
    status, data, _ = https(method, path, body, cookie, csrf)
    if status != expected:
        code = data.get("error", {}).get("code", "") if isinstance(data, dict) else ""
        raise SystemExit(f"{method} {path}: HTTP {status} {code}")
    return unwrap(data)


def cmd_hello():
    project_is_defense()
    status, data, _ = https("GET", "/api/v1/demo/hello")
    if status != 200 or data.get("message") != "hello-world":
        raise SystemExit(f"hello не получен: HTTP {status}")
    print("hello-world")


def cmd_crud():
    project_is_defense()
    source = r"""
import psycopg
from axis_core.dependencies import password
conn = psycopg.connect(
    host="postgres", dbname="axis", user="axis_core", password=password("postgres"),
    sslmode="verify-full", sslrootcert="/run/axis/ca.crt", connect_timeout=5, autocommit=True,
)
with conn.cursor() as cur:
    cur.execute("CREATE TEMP TABLE defense_probe (id integer PRIMARY KEY, note text NOT NULL)")
    cur.execute("INSERT INTO defense_probe (id, note) VALUES (1, 'probe')")
    print("INSERT", cur.rowcount)
    cur.execute("SELECT id, note FROM defense_probe")
    print("SELECT", cur.fetchall())
    cur.execute("UPDATE defense_probe SET note = 'changed' WHERE id = 1")
    print("UPDATE", cur.rowcount)
    cur.execute("SELECT note FROM defense_probe")
    print("SELECT_AFTER_UPDATE", cur.fetchall())
    cur.execute("DELETE FROM defense_probe WHERE id = 1")
    print("DELETE", cur.rowcount)
    cur.execute("SELECT count(*) FROM defense_probe")
    print("SELECT_AFTER_DELETE", cur.fetchone())
    cur.execute("DROP TABLE defense_probe")
print("CRUD_OK")
"""
    result = compose("run", "--rm", "--no-deps", "-T", "core", "python", "-", input_text=source)
    sys.stdout.write(result.stdout)
    if "CRUD_OK" not in result.stdout or "SELECT_AFTER_DELETE (0,)" not in result.stdout:
        raise SystemExit("Итоговая выборка контрольной записи не пуста.")


def cmd_sql():
    project_is_defense()
    env = os.environ.copy()
    env["COMPOSE_PROJECT_NAME"] = "axis-defense"
    env["COMPOSE_FILE"] = ":".join(STACK)
    env.pop("COMPOSE_PROFILES", None)
    result = subprocess.run(
        ["sh", "../tests/schema.sh", "../services/core/migrations/001_initial.sql"],
        cwd=DEPLOY,
        env=env,
        check=False,
    )
    if result.returncode != 0:
        raise SystemExit(result.returncode)
    print("SQL_OK")


def redis_value(expression):
    script = (
        'REDISCLI_AUTH="$(cat /run/axis/redis.password)" '
        "redis-cli --tls --cacert /run/axis/ca.crt -h redis " + expression
    )
    result = compose("exec", "-T", "redis", "sh", "-c", script)
    return result.stdout.strip()


def cmd_redis():
    cookie, csrf = login()
    project_is_defense()
    name = "defense-cache-" + uuid.uuid4().hex[:12]
    created = call("POST", "/api/v1/projects", cookie, csrf, {"name": name}, 201)
    path = "/api/v1/projects/" + created["id"]
    before = redis_value("INFO stats")
    call("GET", path, cookie, csrf)
    keys = redis_value('--scan --pattern "axis:v1:*' + created["id"] + '*"')
    call("GET", path, cookie, csrf)
    after = redis_value("INFO stats")

    def hits(text):
        for line in text.splitlines():
            if line.startswith("keyspace_hits:"):
                return int(line.split(":", 1)[1])
        return None

    print("redis_key", "yes" if keys else "no")
    print("keyspace_hits_before", hits(before))
    print("keyspace_hits_after", hits(after))
    if not keys:
        raise SystemExit("Ключ карточки в Redis не появился.")
    if hits(before) is None or hits(after) is None or hits(after) <= hits(before):
        raise SystemExit("Не зафиксировано попадание в Redis.")
    print("REDIS_OK")


def cmd_series():
    cookie, csrf = login()
    ids = compose("ps", "-q", "core").stdout.split()
    if len(ids) != 1:
        raise SystemExit("Для одной реплики Core запустите стенд без --scale core=2.")
    print("core_container", ids[0])
    from datetime import date, timedelta

    day = date.today()
    title = "defense-series-" + uuid.uuid4().hex[:12]
    task = call("POST", "/api/v1/tasks", cookie, csrf, {"title": title}, 201)
    rule = {
        "frequency": "weekly",
        "weekdays": [day.isoweekday()],
        "month_day": None,
        "start_date": day.isoformat(),
        "end_date": (day + timedelta(days=14)).isoformat(),
        "timezone": "UTC",
    }
    result = call(
        "POST",
        "/api/v1/tasks/" + task["id"] + "/series",
        cookie,
        csrf,
        {"expected_version": task["version"], "rule": rule},
        201,
    )
    series_id = uuid.UUID(result["series"]["id"])
    import time

    ready = False
    for _ in range(30):
        query = compose(
            "exec",
            "-T",
            "postgres",
            "psql",
            "-X",
            "-U",
            "axis_admin",
            "-d",
            "axis",
            "-At",
            "-c",
            "SELECT o.id::text || ' ' || o.correlation_id::text || ' ' || o.status || ' ' || "
            "COALESCE(i.event_id::text, '-') || ' ' || COALESCE(i.outcome, '-') "
            "FROM outbox_event o JOIN series_window w ON w.id = o.window_id "
            "LEFT JOIN inbox_event i ON i.event_id = o.id AND i.window_id = w.id "
            f"WHERE o.routing_key = 'series.expand' AND w.series_id = '{series_id}' "
            "ORDER BY o.occurred_at LIMIT 1",
        )
        line = query.stdout.strip()
        print("trace", line)
        parts = line.split()
        if (
            len(parts) == 5
            and parts[0] == parts[3]
            and parts[2] == "sent"
            and parts[4] == "applied"
        ):
            ready = True
            print("correlation_id", parts[1])
            print("job_event_id", parts[0])
            print("result_causation_id", parts[3])
            break
        time.sleep(1)
    queues = compose(
        "exec",
        "-T",
        "rabbitmq",
        "rabbitmqctl",
        "list_queues",
        "-p",
        "axis",
        "--quiet",
        "name",
        "messages",
    )
    sys.stdout.write(queues.stdout)
    if not ready:
        raise SystemExit("Нет применённого результата с causation_id, равным event_id задания.")
    print("SERIES_OK")


def core_can_read(user_id, project_id):
    source = f"""
from axis_core.db import connection
from axis_core.projects import can_read_project
uid = "{user_id}"
pid = "{project_id}"
with connection() as conn:
    row = conn.execute(
        '''SELECT u.id, u.workspace_id, u.role, u.state, w.agents_suspended
           FROM app_user u JOIN workspace w ON w.id = u.workspace_id WHERE u.id = %s''',
        (uid,),
    ).fetchone()
    actor = {{
        "id": row["id"],
        "workspace_id": row["workspace_id"],
        "role": row["role"],
        "state": row["state"],
        "agents_suspended": row["agents_suspended"],
    }}
    print("ALLOW" if can_read_project(conn, actor, pid) else "DENY")
"""
    if not all(ch in "0123456789abcdef-" for ch in user_id + project_id):
        raise SystemExit("Некорректный идентификатор.")
    result = compose("exec", "-T", "core", "python", "-", input_text=source)
    answer = result.stdout.strip().splitlines()[-1]
    print(user_id, answer)
    return answer


def token_status(secret):
    source = """import sys
import time
from fastapi import HTTPException
from axis_core.db import connection
from axis_core.tokens import authenticate
with connection() as conn:
    try:
        authenticate(conn, sys.stdin.read())
    except HTTPException as error:
        print(error.status_code)
    else:
        print(200)
"""
    env = os.environ.copy()
    env["COMPOSE_PROJECT_NAME"] = "axis-defense"
    env.pop("COMPOSE_FILE", None)
    env.pop("COMPOSE_PROFILES", None)
    proc = subprocess.run(
        compose_argv(
            "exec",
            "-T",
            "core",
            "python",
            "-c",
            source,
        ),
        cwd=DEPLOY,
        input=secret,
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr)
        raise SystemExit(proc.returncode)
    return proc.stdout.strip().splitlines()[-1]


def cmd_rights():
    def expect(label, observed, expected):
        print(label, observed)
        if observed != expected:
            raise SystemExit(f"{label}: ожидалось {expected}, получено {observed}")

    cookie, csrf = login()
    project_is_defense()
    project = call(
        "POST",
        "/api/v1/projects",
        cookie,
        csrf,
        {"name": "defense-rights-" + uuid.uuid4().hex[:12]},
        201,
    )
    allow = {
        "permission": "read_project",
        "effect": "allow",
        "scope": {"type": "project", "id": project["id"]},
    }
    viewer = call(
        "POST",
        "/api/v1/agents",
        cookie,
        csrf,
        {"name": "Viewer " + uuid.uuid4().hex[:8], "role": "viewer", "grants": [allow]},
        201,
    )
    executor = call(
        "POST",
        "/api/v1/agents",
        cookie,
        csrf,
        {"name": "Executor " + uuid.uuid4().hex[:8], "role": "executor"},
        201,
    )
    expect("viewer_before", core_can_read(viewer["id"], project["id"]), "ALLOW")
    expect("executor_before", core_can_read(executor["id"], project["id"]), "DENY")
    opened = call(
        "PATCH",
        "/api/v1/agents/" + executor["id"],
        cookie,
        csrf,
        {"expected_version": executor["version"], "patch": {"grants": [allow]}},
    )
    expect("executor_allowed", core_can_read(executor["id"], project["id"]), "ALLOW")
    closed = call(
        "PATCH",
        "/api/v1/agents/" + executor["id"],
        cookie,
        csrf,
        {"expected_version": opened["version"], "patch": {"grants": []}},
    )
    expect("executor_denied", core_can_read(executor["id"], project["id"]), "DENY")
    issued = call(
        "POST",
        "/api/v1/agents/" + viewer["id"] + "/token",
        cookie,
        csrf,
        {"expected_version": viewer["version"]},
    )
    secret = issued["secret"]
    expect("token_read", token_status(secret), "200")
    call(
        "DELETE",
        "/api/v1/agents/" + viewer["id"] + "/token",
        cookie,
        csrf,
        {"expected_version": issued["agent_version"]},
    )
    expect("token_revoked", token_status(secret), "401")
    if closed["version"] <= opened["version"]:
        raise SystemExit("Версия агента не выросла после смены прав.")
    print("RIGHTS_OK")


COMMANDS = {
    "hello": cmd_hello,
    "crud": cmd_crud,
    "sql": cmd_sql,
    "redis": cmd_redis,
    "series": cmd_series,
    "rights": cmd_rights,
}


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        names = " ".join(COMMANDS)
        raise SystemExit(f"Использование: python3 deploy/defense/base/demo.py {{{names}}}")
    COMMANDS[sys.argv[1]]()


if __name__ == "__main__":
    main()
