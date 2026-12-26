"""Owner planning smoke scenarios for a disposable database only."""

import json
import os
import time
import uuid
from datetime import date, timedelta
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
    print("Series expansion and independent occurrences OK")
