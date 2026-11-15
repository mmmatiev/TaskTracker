#!/usr/bin/env python3
"""Run and record PostgreSQL failover, RabbitMQ failover and restore checks."""

import argparse
import json
import os
import re
import select
import statistics
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from lab import ROOT, baseline, completed_history, compose, expect, http, preserved, utc, wait_for

NODES = ("pg1", "pg2", "pg3")
BROKERS = ("rabbit", "rabbit2", "rabbit3")
RTO = 60
API_ROUTES = {
    "GET": re.compile(r"/api/(hello|tasks|history)"),
    "POST": re.compile(r"/api/tasks(?:/[0-9a-f-]{36}/complete)?"),
    "PATCH": re.compile(r"/api/tasks/[0-9a-f-]{36}"),
    "DELETE": re.compile(r"/api/tasks/[0-9a-f-]{36}"),
}


def cluster():
    for node in NODES:
        try:
            description = compose("exec", "-T", node, "patronictl", "-c", "/etc/patroni.yml",
                                  "list", "-f", "json", ha=True, timeout=6, check=False)
        except subprocess.TimeoutExpired:
            continue
        if description:
            return json.loads(description)
    return []


def primary():
    return next((member["Member"] for member in cluster() if member["Role"] == "Leader"), None)


def rabbit_queues():
    for broker in BROKERS:
        try:
            output = compose(
                "exec", "-T", broker, "rabbitmqctl", "-q", "list_queues", "-p", "tracker",
                "name", "type", "leader", "members", "online", "--formatter", "json",
                ha=True, timeout=10, check=False,
            )
        except subprocess.TimeoutExpired:
            continue
        if output.startswith("["):
            queues = json.loads(output)
            if len(queues) == 2 and all(queue.get("leader") for queue in queues):
                return queues
    return []


def completed_queue(queues):
    return next(queue for queue in queues if queue["name"] == "task.completed")


def rabbit_node(leader):
    return leader.split("@", 1)[-1]


def register_fault(service, record):
    record["failed_node"] = service
    record["fault_at_utc"] = utc()
    started = time.monotonic()
    compose("kill", "-s", "SIGKILL", service, ha=True, timeout=15)
    return started


def register_recovery(started, record):
    record["recovered_at_utc"] = utc()
    record["recovery_seconds"] = round(time.monotonic() - started, 3)


def healthy_postgres():
    members = cluster()
    replicas = [
        node for node in members
        if node["Role"] in {"Replica", "Sync Standby"} and node["State"] == "streaming"
    ]
    leader = any(node["Role"] == "Leader" and node["State"] == "running" for node in members)
    return members if leader and len(replicas) == 2 and any(node["Role"] == "Sync Standby" for node in replicas) else None


def check_postgres(record):
    members = wait_for(healthy_postgres, 24, "primary, синхронный standby и потоковый standby")
    before = next(node["Member"] for node in members if node["Role"] == "Leader")
    record["before"] = members
    task, row = baseline("RPO PostgreSQL")
    title = f"После переключения PostgreSQL {uuid4().hex[:8]}"
    try:
        started = register_fault(before, record)

        def new_write():
            code, value = http("/tasks", "POST", {"title": title})
            return value if code == 201 else None

        created = wait_for(new_write, max(0, RTO - (time.monotonic() - started)), "новая запись через HAProxy")
        register_recovery(started, record)
        record["new_task_id"] = created["id"]
        record["after"] = cluster()
        after = next((node["Member"] for node in record["after"] if node["Role"] == "Leader"), None)
        if after not in NODES or after == before:
            raise RuntimeError(f"Повышение standby не подтверждено: {after}")
        record["new_primary"] = after
        record["control_task_id"] = task["id"]
        record["control_event_id"] = row["event_id"]
        record["control_preserved"] = preserved(task, row)
        if not record["control_preserved"]:
            raise RuntimeError("Контрольная задача или история изменилась")
    finally:
        compose("start", before, ha=True)
    record["rejoined"] = wait_for(healthy_postgres, 35, "возврат всех узлов PostgreSQL")


def healthy_rabbit():
    queues = rabbit_queues()
    expected = {f"rabbit@{name}" for name in BROKERS}
    if len(queues) != 2 or any(
        queue["type"] != "quorum" or set(queue["members"]) != expected or set(queue["online"]) != expected
        for queue in queues
    ):
        return None
    return queues


def check_rabbit(record):
    queues = wait_for(healthy_rabbit, 20, "у обеих очередей три онлайн-реплики quorum")
    before = rabbit_node(completed_queue(queues)["leader"])
    record["before"] = queues
    task, row = baseline("RPO RabbitMQ")
    try:
        started = register_fault(before, record)
        new = expect(201, "/tasks", "POST", {"title": f"После переключения RabbitMQ {uuid4().hex[:8]}"})
        expect(200, f"/tasks/{new['id']}/complete", "POST")
        result = wait_for(lambda: completed_history(new["id"]),
                          max(0, RTO - (time.monotonic() - started)), "новая запись истории")
        register_recovery(started, record)
        record["new_event_id"] = result["event_id"]
        record["after"] = wait_for(rabbit_queues, 15, "состояние очередей после выборов")
        after = rabbit_node(completed_queue(record["after"])["leader"])
        if after not in BROKERS or after == before or result["outcome"] != "no_deadline":
            raise RuntimeError("Не подтверждён новый лидер или результат обработки")
        record["new_queue_leader"] = after
        record["control_task_id"] = task["id"]
        record["control_event_id"] = row["event_id"]
        record["control_preserved"] = preserved(task, row)
        if not record["control_preserved"]:
            raise RuntimeError("Контрольная задача или история изменилась")
    finally:
        compose("start", before, ha=True)
    record["rejoined"] = wait_for(healthy_rabbit, 35, "возврат всех узлов RabbitMQ")


def pg_command(node, ha, *args):
    files = ["-f", "docker-compose.yml"]
    if ha:
        files += ["-f", "docker-compose.ha.yml"]
    return [
        "docker", "compose", *files, "exec", "-T", node, "sh", "-ec",
        'export PGPASSWORD="${POSTGRES_PASSWORD:-${PATRONI_SUPERUSER_PASSWORD:-}}"; '
        'export PGHOST=127.0.0.1 PGUSER=tracker_admin PGCONNECT_TIMEOUT=3; exec "$@"',
        "tracker-admin", *args,
    ]


def control_rows(node, ha, database, task, row):
    sql = """
SELECT jsonb_build_object(
    'task', (SELECT to_jsonb(t) FROM tasks t WHERE id = :'task_id'),
    'history', (SELECT to_jsonb(h) FROM task_history h WHERE event_id = :'event_id')
);
"""
    result = subprocess.run(
        pg_command(node, ha, "psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-d", database,
                   "-v", f"task_id={task['id']}", "-v", f"event_id={row['event_id']}"),
        input=sql, capture_output=True, text=True, check=True, cwd=ROOT, timeout=20,
    )
    return json.loads(result.stdout)


def check_backup(ha, out, record):
    node = primary() if ha else "db"
    if node is None:
        raise RuntimeError("Primary недоступен")
    archive = (out / f"tracker-{uuid4().hex[:8]}.dump").resolve()
    restored_db = f"tracker_restore_{uuid4().hex[:8]}"
    task, row = baseline("Контроль резервной копии")
    source = control_rows(node, ha, "tracker", task, row)
    exporter = subprocess.Popen(
        pg_command(node, ha, "psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-d", "tracker"),
        cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    try:
        exporter.stdin.write("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\n")
        exporter.stdin.write("SELECT clock_timestamp() || '|' || pg_export_snapshot();\n")
        exporter.stdin.flush()
        readable, _, _ = select.select([exporter.stdout], [], [], 12)
        if not readable:
            raise RuntimeError("Истекло время ожидания снимка PostgreSQL")
        snapshot_line = exporter.stdout.readline().strip()
        if "|" not in snapshot_line:
            raise RuntimeError("PostgreSQL не вернул идентификатор снимка")
        snapshot_at, snapshot = snapshot_line.split("|", 1)
        # The second control transaction really occurs after the exported snapshot.
        after_task, after_row = baseline("После снимка")
        fd = os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as dump:
            subprocess.run(
                pg_command(node, ha, "pg_dump", "-Fc", "--no-owner", "--no-acl",
                           "--snapshot", snapshot, "-d", "tracker"),
                cwd=ROOT, stdout=dump, check=True, timeout=90,
            )
    finally:
        exporter.stdin.close()
        try:
            exporter.wait(timeout=8)
        except subprocess.TimeoutExpired:
            exporter.kill()
            exporter.wait()
        exporter.stdout.close()
    record.update(snapshot_at=snapshot_at, archive=archive.name, bytes=archive.stat().st_size,
                  control_task_id=task["id"], control_event_id=row["event_id"],
                  post_snapshot_task_id=after_task["id"], post_snapshot_event_id=after_row["event_id"])
    subprocess.run(pg_command(node, ha, "createdb", restored_db), cwd=ROOT, check=True, timeout=20)
    try:
        with archive.open("rb") as dump:
            subprocess.run(
                pg_command(node, ha, "pg_restore", "--exit-on-error", "--single-transaction",
                           "--no-owner", "--no-acl", "-d", restored_db),
                cwd=ROOT, stdin=dump, check=True, timeout=90,
            )
        restored = control_rows(node, ha, restored_db, task, row)
        original_changes = control_rows(node, ha, "tracker", after_task, after_row)
        restored_changes = control_rows(node, ha, restored_db, after_task, after_row)
        record["restored_database"] = restored_db
        record["control_preserved"] = bool(source["task"] and source["history"] and source == restored)
        record["post_snapshot_present_in_source"] = bool(original_changes["task"] and original_changes["history"])
        record["post_snapshot_present_in_backup"] = any(restored_changes.values())
        if not record["control_preserved"] or not record["post_snapshot_present_in_source"] or record["post_snapshot_present_in_backup"]:
            raise RuntimeError("Восстановленные данные не соответствуют снимку")
    finally:
        subprocess.run(pg_command(node, ha, "dropdb", "--if-exists", restored_db),
                       cwd=ROOT, check=True, timeout=20)


def metrics(out, ha):
    log_file = out / "checks.jsonl"
    records = [json.loads(line) for line in log_file.read_text().splitlines()] if log_file.exists() else []
    for check in ("postgres", "rabbit"):
        samples = [
            record["recovery_seconds"] for record in records
            if record["check"] == check and record["status"] == "PASS" and "recovery_seconds" in record
        ]
        average = f"{statistics.mean(samples):.3f} с" if samples else "недостаточно данных"
        print(f"MTTR {check} = {average}, наблюдений: {len(samples)}")
    print("MTBF = недостаточно данных. Учитываются реальные отказы за объявленный период.")
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=7)
    statuses = []
    timestamps = []
    logs = compose("logs", "--since", start.isoformat(), "--no-log-prefix", "--no-color", "web", ha=ha)
    for line in logs.splitlines():
        if not line.startswith('{"epoch":'):
            continue
        item = json.loads(line)
        route = API_ROUTES.get(item["method"])
        if route and route.fullmatch(item["path"]):
            if 200 <= item["status"] < 300 or 500 <= item["status"] < 600:
                statuses.append(item["status"])
                timestamps.append(item["epoch"])
    successes = sum(status < 300 for status in statuses)
    rate = f"{100 * successes / len(statuses):.3f}%" if statuses else "недостаточно данных"
    print(f"SLO 99% / 7 дней. Период {start.isoformat()} — {end.isoformat()}")
    print(f"Доступная выборка (2xx / [2xx + 5xx]): {successes}/{len(statuses)} = {rate}")
    if timestamps:
        begin, finish = (datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds")
                         for value in (min(timestamps), max(timestamps)))
        print(f"Первый и последний учтённые запросы: {begin} — {finish}")
    print("Оценка SLO требует полных логов Nginx за весь период.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=["postgres", "rabbit", "backup", "metrics"])
    parser.add_argument("--ha", action="store_true", help="Использовать кластерную конфигурацию")
    parser.add_argument("--out", type=Path, default=ROOT / "runs")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.check == "metrics":
        metrics(args.out, args.ha)
        return 0
    record = {"check": args.check, "started_at_utc": utc(), "status": "FAIL"}
    try:
        if args.check == "backup":
            check_backup(args.ha, args.out, record)
        elif args.check == "postgres":
            check_postgres(record)
        else:
            check_rabbit(record)
        if record.get("recovery_seconds", 0) > RTO:
            raise RuntimeError(f"Превышено RTO {RTO} с")
        record["status"] = "PASS"
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError, KeyError, StopIteration) as exc:
        record["error"] = str(exc)
    record["finished_at_utc"] = utc()
    with (args.out / "checks.jsonl").open("a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(json.dumps(record, ensure_ascii=False, indent=2))
    return 0 if record["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
