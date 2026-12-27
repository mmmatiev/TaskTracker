"""Owner planning smoke scenarios for a disposable database only."""

import json
import os
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode

from access import call
from smoke import compose, execute, readiness, require


def replay_expansion(series_id, second_date):
    """Recalculate the same job after edits. The initial delivery used the real broker."""
    retrieve = """
import json, sys
from axis_core.db import connection
from axis_core.series_queue import _body
with connection() as conn:
    job = conn.execute('''SELECT o.* FROM outbox_event o
        JOIN series_window w ON w.id=o.window_id
        JOIN inbox_event i ON i.event_id=o.id AND i.window_id=w.id
        WHERE w.series_id=%s AND w.from_date<=%s AND w.until_date>%s AND i.outcome='applied' ''',
        json.load(sys.stdin)).fetchone()
    print(json.dumps(_body(job)))
"""
    expand = """
import json, sys
from axis_worker.messages import expanded_message, validate_job
print(json.dumps(expanded_message(validate_job(json.load(sys.stdin)))))
"""
    apply = """
import json, sys
from axis_core.series_queue import _apply
print(_apply(json.load(sys.stdin)))
"""
    params = json.dumps([series_id, second_date, second_date])
    job = execute("core", "python", "-c", retrieve, stdin=params)
    result = execute("worker", "python", "-c", expand, stdin=job)
    request, response = json.loads(job), json.loads(result)
    require(response["causation_id"] == request["event_id"], "wrong original job")
    require(response["correlation_id"] == request["correlation_id"], "wrong correlation")
    require(second_date in response["payload"]["dates"], "wrong expansion window")
    outcome = execute("core", "python", "-c", apply, stdin=result)
    require(outcome.strip() == "duplicate", "replayed result was not deduplicated")


def exercise(cookie, csrf, session):
    require(os.environ["COMPOSE_PROJECT_NAME"].startswith("axis-test-"), "isolated test only")

    def send(method, path, body=None, status=200):
        data, _ = call(method, path, status, body=body, cookie=cookie, csrf=csrf)
        return data.get("data", data)

    settings = send("GET", "/settings")
    hours = [{"weekday": n, "start_local": "08:00", "end_local": "18:00"} for n in range(1, 8)]
    patch = {
        "expected_version": settings["version"],
        "patch": {"week_start": 2, "timezone": "UTC", "work_hours": hours},
    }
    send("PATCH", "/settings", patch)
    send("PATCH", "/settings", patch, 409)
    require(send("GET", "/settings")["work_hours"] == hours, "hours not saved")
    today = datetime.now(timezone.utc).date()
    probe = "Список дня " + str(uuid.uuid4())
    rows = [
        send(
            "POST",
            "/tasks",
            {"title": probe, "plan_date": (today + timedelta(days=n)).isoformat()},
            201,
        )
        for n in (-1, 0, 1)
    ]
    path = "/tasks?" + urlencode(
        {"day": today.isoformat(), "timezone": "UTC", "q": probe, "limit": 1}
    )
    first_page = send("GET", path)
    cursor = first_page["next_cursor"]
    following = send("GET", path + "&cursor=" + cursor)
    require(
        {item["id"] for item in first_page["items"] + following["items"]}
        == {rows[0]["id"], rows[1]["id"]}
        and not following["truncated"],
        "day filter or cursor mismatch",
    )
    send("GET", path.replace("UTC", "Europe/Moscow") + "&cursor=" + cursor, status=422)
    send("GET", path.replace("UTC", "No/SuchZone"), status=422)
    print("Today, overdue, pagination and timezone OK")
    day = date.today() + timedelta(days=2)
    day_str = day.isoformat()
    owner = session["user_id"]
    title = "Планирование " + str(uuid.uuid4())
    task = send("POST", "/tasks", {"title": title, "plan_date": day_str}, 201)
    path = "/tasks/" + task["id"]
    interval = {
        "participant_id": owner,
        "kind": "task_plan",
        "task_id": task["id"],
        "expected_version": task["version"],
        "start_at": day_str + "T10:00:00Z",
        "end_at": day_str + "T11:00:00Z",
        "timezone": "UTC",
    }
    plan = send("POST", "/calendar/intervals", interval, 201)
    current = send("GET", path)
    require(
        current["plan_date"] is None and current["plan_interval"]["id"] == plan["id"],
        "interval link",
    )
    send(
        "PATCH",
        path,
        {"expected_version": current["version"], "patch": {"plan_date": day_str}},
        409,
    )
    event = {k: v for k, v in interval.items() if k not in ("expected_version", "task_id")}
    event.update(kind="event", title="Встреча")
    conflict = send("POST", "/calendar/intervals", event, 409)["error"]
    require(conflict["code"] == "SCHEDULE_CONFLICT", "overlap protection")
    params = {
        "participant_id": owner,
        "from_at": day_str + "T08:00:00Z",
        "until_at": day_str + "T18:00:00Z",
        "timezone": "UTC",
    }
    schedule = send("GET", "/calendar?" + urlencode(params))
    shown = next(i for i in schedule["intervals"] if i["id"] == plan["id"])
    require(shown["task_version"] == current["version"], "calendar task version")
    lifecycle = path + "/lifecycle"
    finish = {"expected_version": shown["task_version"], "action": "complete"}
    send("POST", lifecycle, finish)
    send("POST", lifecycle, finish, 409)
    schedule = send("GET", "/calendar?" + urlencode(params))
    done = next(i for i in schedule["intervals"] if i["id"] == plan["id"])
    require(done["task_status"] == "done", "calendar lost completion")
    send("POST", lifecycle, {"expected_version": done["task_version"], "action": "reopen"})
    current = send("GET", path)
    busy = send("GET", "/calendar/busy?" + urlencode(params))
    require(
        len(busy["busy"]) == 1 and set(busy["busy"][0]) == {"start_at", "end_at"}, "busy privacy"
    )
    slots = send("GET", "/calendar/free?" + urlencode(dict(params, duration_minutes=30)))
    require(len(slots["slots"]) == 2, "free slots")
    send(
        "POST",
        "/calendar/intervals/" + plan["id"] + "/release",
        {
            "expected_version": current["version"],
            "expected_interval_version": plan["version"],
            "plan_date": day_str,
        },
    )
    current = send("GET", path)
    require(current["plan_date"] == day_str and current["plan_interval"] is None, "release")
    print("Planning, overlaps, work hours and release OK", flush=True)
    rule = {
        "frequency": "weekly",
        "weekdays": [day.isoweekday()],
        "month_day": None,
        "start_date": day_str,
        "end_date": (day + timedelta(days=8)).isoformat(),
        "timezone": "UTC",
    }
    try:
        compose("stop", "rabbitmq")
        readiness(failed="rabbitmq")
        send("POST", path + "/series", {"expected_version": current["version"], "rule": rule}, 201)
        first = send("GET", path)
        require(first["series_id"] and first["series_local_date"] == day_str, "first occurrence")
    finally:
        compose("start", "rabbitmq")
    readiness()
    for _ in range(60):
        items = send("GET", "/tasks?" + urlencode({"q": title, "limit": 100}))["items"]
        if any(row["plan_date"] == (day + timedelta(days=7)).isoformat() for row in items):
            break
        time.sleep(1)
    else:
        raise AssertionError("Worker did not expand the next week")
    require(len(items) == 2, "expected exactly two occurrences after broker recovery")
    other = next(row for row in items if row["id"] != first["id"])
    other_path = "/tasks/" + other["id"]
    second = send("GET", other_path)
    require(second["series_id"] == first["series_id"], "wrong series")
    one = send(
        "POST", path + "/checklist", {"expected_version": first["version"], "text": "Первый"}, 201
    )
    send(
        "POST",
        other_path + "/checklist",
        {"expected_version": second["version"], "text": "Следующий"},
        201,
    )
    changed = send(
        "PATCH",
        path,
        {
            "expected_version": one["task_version"],
            "patch": {"plan_date": (day + timedelta(days=1)).isoformat()},
        },
    )
    send(
        "PATCH",
        path + "/checklist/" + one["id"],
        {"expected_version": changed["version"], "patch": {"checked": True}},
    )
    replay_expansion(first["series_id"], second["series_local_date"])
    send("GET", "/calendar?" + urlencode(params))
    repeated = send("GET", "/tasks?" + urlencode({"q": title, "limit": 100}))["items"]
    require(
        sorted(row["id"] for row in repeated) == sorted([first["id"], other["id"]]),
        "occurrences changed after replay",
    )
    require(
        send("GET", other_path)["series_local_date"] == second["series_local_date"],
        "neighbour occurrence date changed",
    )
    require(send("GET", path)["series_local_date"] == day_str, "lost original date")
    require(send("GET", path)["plan_date"] == changed["plan_date"], "override lost")
    require(send("GET", path + "/checklist")["items"][0]["checked"], "own check lost")
    require(not send("GET", other_path + "/checklist")["items"][0]["checked"], "shared checklist")
    require(send("GET", other_path)["plan_date"] == second["plan_date"], "shared plan")
    series = send("GET", "/series/" + first["series_id"])
    send(
        "POST",
        "/series/" + first["series_id"] + "/stop",
        {"expected_version": series["version"], "effective_from": second["series_local_date"]},
    )
    require(send("GET", other_path)["archived_at"] is None, "checklist-only exception archived")
    print("Series expansion, independent occurrences and checklist-only exception OK")
    stop_generated_series(send, day, day_str)
    retry_rejected_and_lost_result(send)
    expand_beyond_twenty_series(send, day_str)


def wait_for_dates(send, title, expected):
    for _ in range(60):
        items = send("GET", "/tasks?" + urlencode({"q": title, "limit": 100}))["items"]
        if len(items) >= expected:
            return items
        time.sleep(1)
    raise AssertionError("Worker did not expand " + title)


def weekly_rule(day, day_str):
    return {
        "frequency": "weekly",
        "weekdays": [day.isoweekday()],
        "month_day": None,
        "start_date": day_str,
        "end_date": (day + timedelta(days=8)).isoformat(),
        "timezone": "UTC",
    }


def stop_generated_series(send, day, day_str):
    title = "Остановка " + str(uuid.uuid4())
    task = send("POST", "/tasks", {"title": title}, 201)
    created = send(
        "POST",
        "/tasks/" + task["id"] + "/series",
        {"expected_version": task["version"], "rule": weekly_rule(day, day_str)},
        201,
    )
    first = created["task"]
    items = wait_for_dates(send, title, 2)
    other = send("GET", "/tasks/" + next(row["id"] for row in items if row["id"] != first["id"]))
    series = send("GET", "/series/" + first["series_id"])
    stopped = send(
        "POST",
        "/series/" + first["series_id"] + "/stop",
        {
            "expected_version": series["version"],
            "effective_from": other["series_local_date"],
        },
    )
    require(stopped["state"] == "stopped", "series not stopped")
    require(send("GET", "/tasks/" + first["id"])["archived_at"] is None, "kept occurrence archived")
    retired = send("GET", "/tasks/" + other["id"])
    require(retired["archived_at"] is not None, "future generated occurrence still visible")
    active = send("GET", "/tasks?" + urlencode({"q": title, "limit": 100}))["items"]
    require(
        [row["id"] for row in active] == [first["id"]],
        "stopped series still lists future dates",
    )

    moved_title = "Перенос " + str(uuid.uuid4())
    moved_task = send("POST", "/tasks", {"title": moved_title}, 201)
    moved_created = send(
        "POST",
        "/tasks/" + moved_task["id"] + "/series",
        {"expected_version": moved_task["version"], "rule": weekly_rule(day, day_str)},
        201,
    )
    moved_first = moved_created["task"]
    moved_items = wait_for_dates(send, moved_title, 2)
    moved_other = send(
        "GET",
        "/tasks/" + next(row["id"] for row in moved_items if row["id"] != moved_first["id"]),
    )
    moved_card = moved_other
    send(
        "PATCH",
        "/tasks/" + moved_other["id"],
        {
            "expected_version": moved_card["version"],
            "patch": {"plan_date": (day + timedelta(days=8)).isoformat()},
        },
    )
    moved_series = send("GET", "/series/" + moved_first["series_id"])
    send(
        "POST",
        "/series/" + moved_first["series_id"] + "/stop",
        {
            "expected_version": moved_series["version"],
            "effective_from": moved_other["series_local_date"],
        },
    )
    kept = send("GET", "/tasks/" + moved_other["id"])
    require(kept["archived_at"] is None, "manual move lost after stop")
    require(
        kept["plan_date"] == (day + timedelta(days=8)).isoformat(),
        "moved plan lost after stop",
    )
    print("Series stop retired generated dates and kept a manual move OK")


def retry_rejected_and_lost_result(send):
    title = "Повтор " + str(uuid.uuid4())
    day = date.today() + timedelta(days=3)
    day_str = day.isoformat()
    try:
        compose("stop", "rabbitmq")
        readiness(failed="rabbitmq")
        task = send("POST", "/tasks", {"title": title}, 201)
        created = send(
            "POST",
            "/tasks/" + task["id"] + "/series",
            {"expected_version": task["version"], "rule": weekly_rule(day, day_str)},
            201,
        )
        series_id = created["series"]["id"]
        lost = """
import json, sys
from axis_core.db import connection
from axis_core.series_apply import recover_unfinished
series_id = json.load(sys.stdin)
with connection() as conn:
    conn.execute(
        '''UPDATE outbox_event SET status='sent', sent_at=now() - interval '2 minutes'
           WHERE window_id IN (SELECT id FROM series_window WHERE series_id=%s)''',
        (series_id,),
    )
    recover_unfinished(conn)
    row = conn.execute(
        '''SELECT o.status, w.state, w.last_error FROM outbox_event o
           JOIN series_window w ON w.id=o.window_id WHERE w.series_id=%s''',
        (series_id,),
    ).fetchone()
    print(json.dumps(row, default=str))
"""
        recovered = json.loads(execute("core", "python", "-c", lost, stdin=json.dumps(series_id)))
        require(recovered["status"] == "pending", "lost result after sent was not republished")
        require(recovered["state"] == "queued", "lost window closed too early")
        retry = """
import json, sys
from datetime import datetime, timezone
from uuid import uuid4
from axis_core.db import connection
from axis_core.series_apply import accept_result
from axis_core.series_queue import _body
from axis_core.series_rules import envelope, expand_dates
series_id = json.load(sys.stdin)
with connection() as conn:
    job = conn.execute(
        '''SELECT o.* FROM outbox_event o JOIN series_window w ON w.id=o.window_id
           WHERE w.series_id=%s ORDER BY w.from_date LIMIT 1''',
        (series_id,),
    ).fetchone()
    payload = job["payload"]
    expected = [day.isoformat() for day in expand_dates(
        payload["frequency"], payload["start_date"], payload["end_date"],
        payload["from_date"], payload["until_date"], payload.get("weekdays"),
        payload.get("month_day"), payload.get("skip_dates") or (),
    )]
    bad = envelope(
        "series.expanded", uuid4(), job["correlation_id"], job["id"],
        {"series_id": payload["series_id"], "series_version": payload["series_version"],
         "from_date": payload["from_date"], "until_date": payload["until_date"], "dates": []},
        datetime.now(timezone.utc),
    )
    good = envelope(
        "series.expanded", uuid4(), job["correlation_id"], job["id"],
        {"series_id": payload["series_id"], "series_version": payload["series_version"],
         "from_date": payload["from_date"], "until_date": payload["until_date"], "dates": expected},
        datetime.now(timezone.utc),
    )
    print(json.dumps({
        "rejected": accept_result(conn, bad),
        "retried": accept_result(conn, good),
        "duplicate": accept_result(conn, good),
        "expected": expected,
    }))
"""
        outcomes = json.loads(execute("core", "python", "-c", retry, stdin=json.dumps(series_id)))
        require(outcomes["expected"], "retry window had no dates")
        require(outcomes["rejected"] == "rejected", "mismatched dates were not rejected")
        require(outcomes["retried"] == "applied", "retry after rejected was not applied")
        require(outcomes["duplicate"] == "duplicate", "applied retry was not idempotent")
        bound_title = "Предел " + str(uuid.uuid4())
        bound_task = send("POST", "/tasks", {"title": bound_title}, 201)
        bound = send(
            "POST",
            "/tasks/" + bound_task["id"] + "/series",
            {"expected_version": bound_task["version"], "rule": weekly_rule(day, day_str)},
            201,
        )
        exhaust = """
import json, sys
from axis_core.db import connection
from axis_core.series_apply import recover_unfinished
series_id = json.load(sys.stdin)
with connection() as conn:
    for _ in range(4):
        conn.execute(
            '''UPDATE outbox_event SET status='sent', sent_at=now() - interval '2 minutes'
               WHERE window_id IN (SELECT id FROM series_window WHERE series_id=%s)''',
            (series_id,),
        )
        recover_unfinished(conn)
    row = conn.execute(
        '''SELECT o.status, w.state FROM outbox_event o
           JOIN series_window w ON w.id=o.window_id WHERE w.series_id=%s''',
        (series_id,),
    ).fetchone()
    print(json.dumps(row, default=str))
"""
        exhausted = json.loads(
            execute("core", "python", "-c", exhaust, stdin=json.dumps(bound["series"]["id"]))
        )
        require(exhausted["state"] == "failed", "unbounded result recovery")
        require(exhausted["status"] == "failed", "outbox kept retrying after the bound")
    finally:
        compose("start", "rabbitmq")
    readiness()
    items = wait_for_dates(send, title, 2)
    require(len(items) == 2, "rejected retry did not keep one task per date")
    print("Rejected retry, lost result and bounded recovery OK")


def expand_beyond_twenty_series(send, day_str):
    day = date.fromisoformat(day_str)
    last_id = None
    for index in range(21):
        title = "Горизонт %s %s" % (index, uuid.uuid4())
        task = send("POST", "/tasks", {"title": title}, 201)
        created = send(
            "POST",
            "/tasks/" + task["id"] + "/series",
            {"expected_version": task["version"], "rule": weekly_rule(day, day_str)},
            201,
        )
        last_id = created["series"]["id"]
        wait_for_dates(send, title, 2)
    refill = """
import json, sys
from axis_core.db import connection
from axis_core.series_apply import enqueue_horizon
series_id = json.load(sys.stdin)
with connection() as conn:
    conn.execute(
        '''DELETE FROM outbox_event WHERE window_id IN
           (SELECT id FROM series_window WHERE series_id=%s)''',
        (series_id,),
    )
    conn.execute(
        '''DELETE FROM inbox_event WHERE window_id IN
           (SELECT id FROM series_window WHERE series_id=%s)''',
        (series_id,),
    )
    conn.execute("DELETE FROM series_window WHERE series_id=%s", (series_id,))
    enqueue_horizon(conn)
    row = conn.execute(
        "SELECT count(*) AS n FROM series_window WHERE series_id=%s",
        (series_id,),
    ).fetchone()
    print(row["n"])
"""
    restored = execute("core", "python", "-c", refill, stdin=json.dumps(last_id)).strip()
    require(int(restored) >= 1, "21st series horizon was not extended")
    print("Horizon expansion reached the 21st series OK")
