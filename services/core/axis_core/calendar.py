"""Owner calendar intervals and availability."""

import uuid
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request, Response

from axis_core import db
from axis_core.agents import work_hours
from axis_core.calendar_time import (
    apply_calendar_cursor,
    apply_range_cursor,
    busy_bounds,
    calendar_day_key,
    clip_ranges,
    covered_dates,
    decode_cursor,
    encode_cursor,
    fresh_conflict_token,
    hide_interval_text,
    hours_fingerprint,
    http_error,
    instant_iso,
    merge_ranges,
    paginate_calendar,
    paginate_ranges,
    free_slots,
    parse_instant,
    parse_range,
    placement_warnings,
    raise_reset,
    range_dicts,
    require_duration,
    resolved_span,
    terms_summary,
    validate_create_body,
    validate_patch_body,
    validate_release_body,
    validate_schedule_args,
    work_windows,
    zone_or_fail,
)
from axis_core.policy import allowed
from axis_core.projects import fail, grants_for, owner, page_limit as limit_ok, record, version_ok
from axis_core.tasks import (
    bump_task,
    can_read_task,
    load_task,
    prepare_actor,
    redact_parents,
    require_live,
    summary_dto,
    write_history,
)

from axis_core import reservations

router = APIRouter()


def interval_dto(row, title=None):
    shown = row["title"] if row["title"] else title
    return {
        "id": str(row["id"]),
        "version": row["version"],
        "participant_id": str(row["participant_id"]),
        "kind": row["kind"],
        "state": row["state"],
        "title": shown,
        "description_md": row["description_md"],
        "start_at": row["starts_at"].isoformat(),
        "end_at": row["ends_at"].isoformat(),
        "timezone": row["timezone"],
        "task_id": str(row["task_id"]) if row["task_id"] else None,
        "assignment_id": str(row["assignment_id"]) if row["assignment_id"] else None,
        "attempt_id": str(row["attempt_id"]) if row["attempt_id"] else None,
        "result_version_id": str(row["result_version_id"]) if row["result_version_id"] else None,
        "review_binding_state": row["review_binding"],
        "pending_attempt_id": str(row["pending_attempt_id"]) if row["pending_attempt_id"] else None,
        "pending_result_version_id": (
            str(row["pending_result_version_id"]) if row["pending_result_version_id"] else None
        ),
        "released_at": row["released_at"].isoformat() if row["released_at"] else None,
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }


def present_all(conn, rows):
    missing = [row["task_id"] for row in rows if row["task_id"] and not row["title"]]
    titles = {}
    if missing:
        for item in conn.execute(
            "SELECT id, title FROM task WHERE id = ANY(%s)", (missing,)
        ).fetchall():
            titles[item["id"]] = item["title"]
    return [interval_dto(row, titles.get(row["task_id"])) for row in rows]


def plan_interval(conn, workspace_id, task_id):
    row = conn.execute(
        """SELECT * FROM calendar_interval
           WHERE workspace_id=%s AND task_id=%s AND kind='task_plan' AND state='active'""",
        (workspace_id, task_id),
    ).fetchone()
    if not row:
        return None
    return present_all(conn, [row])[0]


def attach_plan(conn, data, workspace_id, task_id):
    data["plan_interval"] = plan_interval(conn, workspace_id, task_id)
    return data


def ensure_plan_released(conn, task):
    """Refuse plan_date while an active task_plan still holds the task."""
    row = conn.execute(
        """SELECT id, version FROM calendar_interval
           WHERE workspace_id=%s AND task_id=%s AND kind='task_plan' AND state='active'
           FOR UPDATE""",
        (task["workspace_id"], task["id"]),
    ).fetchone()
    if row:
        http_error(
            409,
            "PLAN_RELEASE_REQUIRED",
            {
                "current_interval_version": row["version"],
                "current_version": task["version"],
                "interval_id": str(row["id"]),
            },
        )


def session_secret(request):
    return request.cookies.get("__Host-axis_session") or ""


def load_participant(conn, workspace_id, participant_id):
    row = conn.execute(
        """SELECT u.id, s.timezone, s.version AS settings_version
           FROM app_user u
           JOIN user_settings s ON s.user_id=u.id AND s.workspace_id=u.workspace_id
           WHERE u.workspace_id=%s AND u.id=%s""",
        (workspace_id, participant_id),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    return row


def snapshot(conn, workspace_id):
    return conn.execute(
        "SELECT access_revision, clock_timestamp() AS now FROM workspace WHERE id=%s",
        (workspace_id,),
    ).fetchone()


def expect_match(row, expected, details):
    if not version_ok(expected):
        fail(422, "VALIDATION_ERROR")
    if row["version"] != expected:
        http_error(409, "VERSION_CONFLICT", details)


def conflict_items(rows):
    return [{"id": str(row["id"]), "version": row["version"]} for row in rows]


def guard_overlap(conn, secret, participant_id, start, end, interval_id, rows, body, warnings):
    token = fresh_conflict_token(
        secret,
        participant_id,
        start,
        end,
        interval_id,
        conflict_items(rows),
        body["allow_overlap"],
        body.get("conflict_token"),
        datetime.now(timezone.utc),
    )
    if token:
        http_error(
            409,
            "SCHEDULE_CONFLICT",
            {
                "conflict_token": token,
                "conflicts": present_all(conn, rows),
                "warnings": warnings,
            },
        )


def lock_overlaps(conn, workspace_id, participant_id, start, end, exclude_id=None):
    sql = """SELECT * FROM calendar_interval
             WHERE workspace_id=%s AND participant_id=%s AND state='active'
               AND starts_at < %s AND ends_at > %s"""
    args = [workspace_id, participant_id, end, start]
    if exclude_id is not None:
        sql += " AND id <> %s"
        args.append(exclude_id)
    return conn.execute(sql + " ORDER BY id FOR UPDATE", args).fetchall()


def remember(conn, actor_id, task, action, interval, reason=None, plan_date=None, planned=False):
    data = {
        "end_at": interval["ends_at"].isoformat(),
        "interval_id": str(interval["id"]),
        "kind": interval["kind"],
        "start_at": interval["starts_at"].isoformat(),
        "timezone": interval["timezone"],
    }
    if reason:
        data["reason"] = reason
    if interval["kind"] == "review":
        data.update(
            {
                k: str(interval[k])
                for k in (
                    "attempt_id",
                    "result_version_id",
                    "pending_attempt_id",
                    "pending_result_version_id",
                )
                if interval[k]
            }
        )
        data["binding"] = interval["review_binding"]
    if planned:
        data["plan_date"] = plan_date.isoformat() if plan_date else None
    write_history(conn, actor_id, task, action, data)
    record(conn, actor_id, action, interval["id"], "interval", interval["version"])


def with_versions(data, interval, task=None):
    versions = [
        {"resource_type": "interval", "id": str(interval["id"]), "version": interval["version"]}
    ]
    if task is not None:
        versions.append(
            {"resource_type": "task", "id": str(task["id"]), "version": task["version"]}
        )
    data["_versions"] = versions
    return data


def insert_interval(conn, workspace_id, actor_id, spec):
    interval_id = uuid.uuid4()
    conn.execute(
        """INSERT INTO calendar_interval(
             id, workspace_id, participant_id, kind, title, description_md, task_id,
             starts_at, ends_at, timezone, state, created_by)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s)""",
        (
            interval_id,
            workspace_id,
            spec["participant_id"],
            spec["kind"],
            spec["title"],
            spec["description_md"],
            spec["task_id"],
            spec["start"],
            spec["end"],
            spec["timezone"],
            actor_id,
        ),
    )
    return conn.execute("SELECT * FROM calendar_interval WHERE id=%s", (interval_id,)).fetchone()


def save_interval(conn, interval_id, **fields):
    sets = ["version=version+1", "updated_at=now()"]
    args = []
    for key, value in fields.items():
        sets.append(f"{key}=%s")
        args.append(value)
    args.append(interval_id)
    conn.execute(f"UPDATE calendar_interval SET {', '.join(sets)} WHERE id=%s", args)
    return conn.execute("SELECT * FROM calendar_interval WHERE id=%s", (interval_id,)).fetchone()


def release_row(conn, interval_id):
    conn.execute(
        """UPDATE calendar_interval
           SET state='released', released_at=now(), version=version+1, updated_at=now()
           WHERE id=%s""",
        (interval_id,),
    )
    return conn.execute("SELECT * FROM calendar_interval WHERE id=%s", (interval_id,)).fetchone()


def active_plan(conn, workspace_id, task_id):
    return conn.execute(
        """SELECT * FROM calendar_interval
           WHERE workspace_id=%s AND task_id=%s AND kind='task_plan' AND state='active'
           FOR UPDATE""",
        (workspace_id, task_id),
    ).fetchone()


def perform_create(conn, actor_id, workspace_id, secret, spec):
    if spec["kind"] == "review":
        return reservations.create(conn, prepare_actor(conn, actor_id, False), secret, spec)
    load_participant(conn, workspace_id, spec["participant_id"])
    task = None
    if spec["kind"] == "task_plan":
        actor = prepare_actor(conn, actor_id, False)
        task = load_task(conn, actor, spec["task_id"], True)
        require_live(task)
        if task["status"] in ("done", "cancelled"):
            http_error(409, "INVALID_TRANSITION", {"status": task["status"]})
        expect_match(
            task,
            spec["expected_version"],
            {"current_version": task["version"]},
        )
        assignee = task["assignee_id"] or task["created_by"]
        if spec["participant_id"] != assignee:
            http_error(
                409,
                "PLAN_RELEASE_REQUIRED",
                {"assignee_id": str(assignee), "current_version": task["version"]},
            )
        existing = active_plan(conn, workspace_id, task["id"])
        if existing:
            http_error(
                409,
                "INVALID_TRANSITION",
                {
                    "current_interval_version": existing["version"],
                    "current_version": task["version"],
                    "interval_id": str(existing["id"]),
                },
            )
    overlaps = lock_overlaps(conn, workspace_id, spec["participant_id"], spec["start"], spec["end"])
    guard_overlap(
        conn,
        secret,
        spec["participant_id"],
        spec["start"],
        spec["end"],
        None,
        overlaps,
        spec,
        placement_warnings(task, spec["start"]),
    )
    created = insert_interval(conn, workspace_id, actor_id, spec)
    updated = None
    if task is not None:
        updated = bump_task(conn, task["id"], plan_date=None)
        remember(conn, actor_id, updated, "calendar.place", created)
    else:
        record(conn, actor_id, "calendar.place", created["id"], "interval", created["version"])
    data = present_all(conn, [created])[0]
    return with_versions(data, created, updated)


def same_instant(left, right):
    return left.astimezone(timezone.utc) == right.astimezone(timezone.utc)


def perform_patch(conn, actor_id, workspace_id, secret, interval_id, spec):
    peek = conn.execute(
        "SELECT id, kind, task_id FROM calendar_interval WHERE workspace_id=%s AND id=%s",
        (workspace_id, interval_id),
    ).fetchone()
    if not peek:
        fail(404, "NOT_FOUND")
    task = None
    actor = prepare_actor(conn, actor_id, False)
    if peek["kind"] in ("review", "task_plan"):
        if spec["expected_interval_version"] is None:
            fail(422, "VALIDATION_ERROR")
        task = load_task(conn, actor, peek["task_id"], True)
        require_live(task)
        if task["status"] in ("done", "cancelled"):
            http_error(409, "INVALID_TRANSITION", {"status": task["status"]})
    elif spec["expected_interval_version"] is not None:
        fail(422, "VALIDATION_ERROR")
    row = conn.execute(
        "SELECT * FROM calendar_interval WHERE id=%s FOR UPDATE", (interval_id,)
    ).fetchone()
    if not row or row["state"] != "active":
        http_error(409, "INVALID_TRANSITION", {"state": row["state"] if row else "missing"})
    if task is not None:
        expect_match(task, spec["expected_version"], {"current_version": task["version"]})
        expect_match(
            row,
            spec["expected_interval_version"],
            {
                "current_interval_version": row["version"],
                "current_version": task["version"],
            },
        )
    else:
        expect_match(row, spec["expected_version"], {"current_version": row["version"]})
    start, end, zone = resolved_span(row, spec["patch"])
    moved = not same_instant(start, row["starts_at"]) or not same_instant(end, row["ends_at"])
    if moved:
        overlaps = lock_overlaps(conn, workspace_id, row["participant_id"], start, end, row["id"])
        guard_overlap(
            conn,
            secret,
            row["participant_id"],
            start,
            end,
            row["id"],
            overlaps,
            spec,
            placement_warnings(task, start),
        )
    fields = {}
    patch = spec["patch"]
    if "title" in patch:
        fields["title"] = patch["title"].strip()
    if "description_md" in patch:
        text = patch["description_md"]
        fields["description_md"] = text.strip() if isinstance(text, str) and text.strip() else None
    if moved or "timezone" in patch:
        fields["starts_at"] = start
        fields["ends_at"] = end
        fields["timezone"] = zone
    if row["review_binding"] == "finished":
        fail(409, "INVALID_TRANSITION")
    updated_interval = save_interval(conn, row["id"], **fields)
    updated_task = None
    if task is not None:
        updated_task = bump_task(conn, task["id"])
        if row["kind"] == "review":
            reservations.cancel_proposals(conn, actor, updated_task, row["id"], "interval_changed")
        remember(conn, actor_id, updated_task, "calendar.update", updated_interval)
    else:
        record(
            conn,
            actor_id,
            "calendar.update",
            updated_interval["id"],
            "interval",
            updated_interval["version"],
        )
    data = present_all(conn, [updated_interval])[0]
    return with_versions(data, updated_interval, updated_task)


def perform_release(conn, actor_id, workspace_id, interval_id, spec):
    peek = conn.execute(
        "SELECT id, kind, task_id FROM calendar_interval WHERE workspace_id=%s AND id=%s",
        (workspace_id, interval_id),
    ).fetchone()
    if not peek:
        fail(404, "NOT_FOUND")
    task = None
    if peek["kind"] in ("review", "task_plan"):
        if spec["expected_interval_version"] is None:
            fail(422, "VALIDATION_ERROR")
        actor = prepare_actor(conn, actor_id, False)
        task = load_task(conn, actor, peek["task_id"], True)
    elif spec["expected_interval_version"] is not None or spec["has_plan_date"]:
        fail(422, "VALIDATION_ERROR")
    row = conn.execute(
        "SELECT * FROM calendar_interval WHERE id=%s FOR UPDATE", (interval_id,)
    ).fetchone()
    if not row or row["state"] != "active":
        http_error(409, "INVALID_TRANSITION", {"state": row["state"] if row else "missing"})
    if task is not None:
        expect_match(task, spec["expected_version"], {"current_version": task["version"]})
        expect_match(
            row,
            spec["expected_interval_version"],
            {
                "current_interval_version": row["version"],
                "current_version": task["version"],
            },
        )
    else:
        expect_match(row, spec["expected_version"], {"current_version": row["version"]})
    if row["kind"] == "review" and spec["has_plan_date"]:
        fail(422, "VALIDATION_ERROR")
    released = release_row(conn, row["id"])
    updated = None
    if task is not None:
        fields = {}
        if spec["has_plan_date"]:
            fields["plan_date"] = spec["plan_date"]
        updated = bump_task(conn, task["id"], **fields)
        if row["kind"] == "review":
            reservations.cancel_proposals(conn, actor, updated, row["id"], "interval_released")
        remember(
            conn,
            actor_id,
            updated,
            "calendar.release",
            released,
            spec.get("reason"),
            spec["plan_date"] if spec["has_plan_date"] else None,
            spec["has_plan_date"],
        )
    else:
        record(conn, actor_id, "calendar.release", released["id"], "interval", released["version"])
    data = present_all(conn, [released])[0]
    return with_versions(data, released, updated)


def can_read_terms(conn, actor, row):
    if actor["role"] == "owner" and actor["state"] == "active":
        return True
    if (
        actor["role"] not in ("viewer", "executor")
        or actor["state"] != "active"
        or actor["agents_suspended"]
    ):
        return False
    grants = grants_for(conn, actor["id"])
    personal = row["project_id"] is None and row["created_by"] == actor["owner_id"]
    return allowed(
        grants,
        "read_terms",
        workspace_id=str(actor["workspace_id"]),
        project_id=str(row["project_id"]) if row["project_id"] else None,
        task_id=str(row["id"]),
        personal=personal,
        role=actor["role"],
    )


def can_read_busy(conn, actor, participant_id):
    if actor["role"] == "owner" and actor["state"] == "active":
        return True
    grants = grants_for(conn, actor["id"])
    return allowed(
        grants,
        "read_busy",
        workspace_id=str(actor["workspace_id"]),
        participant_id=str(participant_id),
        role=actor["role"],
    )


def load_day_tasks(conn, workspace_id, participant_id, dates, start, end, include_due):
    return conn.execute(
        """SELECT t.*, a.active_attempt_id FROM task t
           LEFT JOIN assignment a ON a.workspace_id=t.workspace_id AND a.task_id=t.id
           WHERE t.workspace_id=%s AND t.assignee_id=%s
             AND t.deleted_at IS NULL AND t.archived_at IS NULL
             AND NOT EXISTS (
               SELECT 1 FROM calendar_interval i
               WHERE i.workspace_id=t.workspace_id AND i.task_id=t.id
                 AND i.kind='task_plan' AND i.state='active')
             AND (
               t.plan_date = ANY(%s)
               OR (%s AND (t.due_date = ANY(%s) OR (t.due_at >= %s AND t.due_at < %s)))
             )""",
        (workspace_id, participant_id, dates, include_due, dates, start, end),
    ).fetchall()


def actor_ready(actor):
    if actor["role"] == "owner":
        if actor["state"] != "active":
            fail(403, "FORBIDDEN")
        return
    if actor["state"] != "active" or actor["agents_suspended"]:
        fail(403, "ACCOUNT_SUSPENDED")


def schedule_mode(conn, actor, participant_id):
    own = str(participant_id) == str(actor["id"])
    if actor["role"] == "owner" and actor["state"] == "active":
        return "details"
    if own:
        return "details"
    if can_read_busy(conn, actor, participant_id):
        return "busy"
    fail(404, "NOT_FOUND")


def own_assignment(conn, actor, task_id):
    return bool(
        conn.execute(
            """SELECT 1 FROM attempt
               WHERE workspace_id=%s AND task_id=%s AND agent_id=%s AND ended_at IS NULL
               LIMIT 1""",
            (actor["workspace_id"], task_id, actor["id"]),
        ).fetchone()
    )


def permitted_task(conn, actor, row):
    if can_read_task(conn, actor, row):
        return "task"
    if (
        actor["role"] == "executor"
        and can_read_terms(conn, actor, row)
        and own_assignment(conn, actor, row["id"])
    ):
        return "terms"
    return None


def present_lane_interval(conn, actor, row):
    item = interval_dto(row, row["task_title"] if "task_title" in row else None)
    if row["task_version"] is not None:
        item.update(task_status=row["task_status"], task_version=row["task_version"])
    if actor["role"] == "owner":
        return item
    if not row["task_id"]:
        return item
    task = conn.execute(
        "SELECT * FROM task WHERE workspace_id=%s AND id=%s",
        (row["workspace_id"], row["task_id"]),
    ).fetchone()
    if not task:
        return None
    access = permitted_task(conn, actor, task)
    if access is None:
        return None
    if access == "terms":
        item = hide_interval_text(item)
        item.pop("task_status", None)
        item.pop("task_version", None)
    return item


def present_lane_task(conn, actor, row):
    data = summary_dto(row)
    if actor["role"] == "owner":
        return data
    access = permitted_task(conn, actor, row)
    if access is None:
        return None
    if access == "terms":
        return terms_summary(data)
    return redact_parents(conn, actor, [data])[0]


def schedule_context(conn, actor, spec, secret, view):
    participant = load_participant(conn, actor["workspace_id"], spec["participant_id"])
    display = spec["timezone"] or participant["timezone"]
    zone_or_fail(participant["timezone"])
    hours = work_hours(conn, participant["id"])
    fingerprint = hours_fingerprint(participant["timezone"], hours)
    if view == "calendar" and not spec["cursor"] and actor["role"] == "owner":
        from axis_core.series_apply import materialize_visible

        days = covered_dates(spec["start"], spec["end"], ZoneInfo(display))
        if days:
            materialize_visible(conn, actor["workspace_id"], days[0], days[-1] + timedelta(days=1))
    snap = snapshot(conn, actor["workspace_id"])
    filters = cursor_filters(
        actor["id"],
        actor["workspace_id"],
        participant["id"],
        spec["start"],
        spec["end"],
        display,
        view,
        spec["duration"],
        snap["access_revision"],
        fingerprint,
    )
    position = None
    as_of = instant_iso(snap["now"])
    if spec["cursor"]:
        payload = decode_cursor(spec["cursor"], secret)
        for key, want in filters.items():
            if payload.get(key) != want:
                raise_reset()
        try:
            moment = parse_instant(payload["as_of"])
        except Exception as exc:
            from fastapi import HTTPException

            if isinstance(exc, HTTPException) and exc.status_code == 422:
                raise_reset()
            raise
        assert_current(conn, actor["workspace_id"], participant["id"], moment, view)
        as_of = payload["as_of"]
        position = payload
    return {
        "as_of": as_of,
        "display": display,
        "end": spec["end"],
        "filters": filters,
        "hours": hours,
        "limit": spec["limit"],
        "participant": participant,
        "position": position,
        "secret": secret,
        "start": spec["start"],
    }


def schedule(conn, actor, operation, args, secret):
    """MCP get_schedule / find_free_time. Returns a plain JSONable DTO."""
    actor_ready(actor)
    args = dict(args)
    as_of = args.pop("as_of", None)
    spec = validate_schedule_args(operation, args)
    mode = schedule_mode(conn, actor, spec["participant_id"])
    if operation == "find_free_time":
        view = "free"
    elif mode == "busy":
        view = "busy"
    else:
        view = "calendar"
    ctx = schedule_context(conn, actor, spec, secret or "", view)
    if as_of:
        assert_current(
            conn, actor["workspace_id"], ctx["participant"]["id"], parse_instant(as_of), view
        )
        ctx["as_of"] = as_of
    return schedule_page(conn, actor, ctx, view, spec["duration"])


def schedule_page(conn, actor, ctx, view, duration):
    if view in ("busy", "free"):
        raw = conn.execute(
            """SELECT starts_at, ends_at FROM calendar_interval
               WHERE workspace_id=%s AND participant_id=%s AND state='active'
                 AND starts_at < %s AND ends_at > %s
               ORDER BY starts_at, ends_at""",
            (actor["workspace_id"], ctx["participant"]["id"], ctx["end"], ctx["start"]),
        ).fetchall()
        busy = merge_ranges((row["starts_at"], row["ends_at"]) for row in raw)
        if view == "busy":
            ranges = range_dicts(clip_ranges(busy, ctx["start"], ctx["end"]))
        else:
            zone = ZoneInfo(ctx["participant"]["timezone"])
            days = covered_dates(ctx["start"], ctx["end"], zone)
            windows = clip_ranges(work_windows(days, ctx["hours"], zone), ctx["start"], ctx["end"])
            ranges = range_dicts(free_slots(windows, busy, duration))
        ranges = apply_range_cursor(ranges, ctx["position"])
        page, truncated, position = paginate_ranges(ranges, ctx["limit"])
        body = {
            "timezone": ctx["display"],
            "next_cursor": finish_cursor(ctx["secret"], ctx["filters"], ctx["as_of"], position),
            "truncated": truncated,
            "as_of": ctx["as_of"],
        }
        if view == "busy":
            body["from_at"] = instant_iso(ctx["start"])
            body["until_at"] = instant_iso(ctx["end"])
            body["busy"] = busy_bounds(page)
        else:
            body["slots"] = page
        return body

    rows = conn.execute(
        """SELECT i.*, t.title AS task_title, t.status AS task_status, t.version AS task_version
           FROM calendar_interval i
           LEFT JOIN task t ON i.kind='task_plan' AND t.workspace_id=i.workspace_id
                             AND t.id=i.task_id
           WHERE i.workspace_id=%s AND i.participant_id=%s
             AND i.starts_at < %s AND i.ends_at > %s
           ORDER BY i.starts_at, i.id""",
        (actor["workspace_id"], ctx["participant"]["id"], ctx["end"], ctx["start"]),
    ).fetchall()
    dates = covered_dates(ctx["start"], ctx["end"], ZoneInfo(ctx["display"]))
    include_due = str(ctx["participant"]["id"]) != str(actor["owner_id"])
    tasks = load_day_tasks(
        conn,
        actor["workspace_id"],
        ctx["participant"]["id"],
        dates,
        ctx["start"],
        ctx["end"],
        include_due,
    )
    intervals = []
    for row in rows:
        item = present_lane_interval(conn, actor, row)
        if item is not None:
            intervals.append(item)
    day_tasks = []
    for row in tasks:
        item = present_lane_task(conn, actor, row)
        if item is not None:
            day_tasks.append(item)
    day_tasks.sort(key=lambda item: (calendar_day_key(item), item["id"]))
    intervals, day_tasks = apply_calendar_cursor(intervals, day_tasks, ctx["position"])
    page_intervals, page_tasks, truncated, position = paginate_calendar(
        intervals, day_tasks, ctx["limit"]
    )
    return {
        "participant_id": str(ctx["participant"]["id"]),
        "timezone": ctx["display"],
        "intervals": page_intervals,
        "day_tasks": page_tasks,
        "next_cursor": finish_cursor(ctx["secret"], ctx["filters"], ctx["as_of"], position),
        "truncated": truncated,
        "as_of": ctx["as_of"],
    }


def cursor_filters(
    actor_id,
    workspace_id,
    participant_id,
    start,
    end,
    display,
    view,
    duration,
    revision,
    fingerprint,
):
    return {
        "actor": str(actor_id),
        "duration": duration,
        "from_at": instant_iso(start),
        "hours": fingerprint,
        "participant_id": str(participant_id),
        "revision": int(revision),
        "timezone": display,
        "until_at": instant_iso(end),
        "view": view,
        "workspace": str(workspace_id),
    }


def assert_current(conn, workspace_id, participant_id, moment, view):
    row = conn.execute(
        """SELECT
             (SELECT max(updated_at) FROM calendar_interval
               WHERE workspace_id=%s AND participant_id=%s) AS interval_at,
             (SELECT max(updated_at) FROM task WHERE workspace_id=%s) AS task_at""",
        (workspace_id, participant_id, workspace_id),
    ).fetchone()
    if row["interval_at"] is not None and row["interval_at"] > moment:
        raise_reset()
    if view == "calendar" and row["task_at"] is not None and row["task_at"] > moment:
        raise_reset()


def finish_cursor(secret, filters, as_of, position):
    if not position:
        return None
    payload = dict(filters)
    payload.update(
        {
            "as_of": as_of,
            "kind": position["kind"],
            "last_end": position["last_end"],
            "last_id": position["last_id"],
            "last_start": position["last_start"],
        }
    )
    return encode_cursor(payload, secret)


def prepare_read(
    conn, request, participant_id, from_at, until_at, timezone_name, limit, cursor, view, duration
):
    limit_ok(limit)
    user = owner(conn, request)
    start, end = parse_range(from_at, until_at)
    actor = {
        "id": user["user_id"],
        "workspace_id": user["workspace_id"],
        "owner_id": user["user_id"],
        "role": "owner",
    }
    spec = {
        "participant_id": participant_id,
        "start": start,
        "end": end,
        "timezone": zone_or_fail(timezone_name) if timezone_name else None,
        "limit": limit,
        "cursor": cursor,
        "duration": duration,
    }
    ctx = schedule_context(conn, actor, spec, session_secret(request), view)
    return schedule_page(conn, actor, ctx, view, duration)


@router.get("/calendar")
def get_calendar(
    request: Request,
    participant_id: str,
    from_at: str,
    until_at: str,
    timezone: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
):
    participant_id = parse_participant(participant_id)
    with db.connection() as conn:
        return prepare_read(
            conn, request, participant_id, from_at, until_at, timezone, limit, cursor, "calendar", 0
        )


@router.get("/calendar/busy")
def get_busy(
    request: Request,
    participant_id: str,
    from_at: str,
    until_at: str,
    timezone: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
):
    return read_ranges(
        request, participant_id, from_at, until_at, timezone, limit, cursor, "busy", 0
    )


@router.get("/calendar/free")
def get_free(
    request: Request,
    participant_id: str,
    from_at: str,
    until_at: str,
    duration_minutes: int | None = None,
    timezone: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
):
    duration = require_duration(duration_minutes)
    return read_ranges(
        request, participant_id, from_at, until_at, timezone, limit, cursor, "free", duration
    )


def read_ranges(
    request, participant_id, from_at, until_at, timezone_name, limit, cursor, view, duration
):
    participant_id = parse_participant(participant_id)
    with db.connection() as conn:
        return prepare_read(
            conn,
            request,
            participant_id,
            from_at,
            until_at,
            timezone_name,
            limit,
            cursor,
            view,
            duration,
        )


def parse_participant(value):
    from axis_core.projects import parse_uuid

    return parse_uuid(value, 422)


@router.get("/calendar/intervals/{interval_id}")
def get_interval(interval_id: str, request: Request):
    interval_id = parse_participant(interval_id)
    with db.connection() as conn:
        user = owner(conn, request)
        row = conn.execute(
            "SELECT * FROM calendar_interval WHERE workspace_id=%s AND id=%s",
            (user["workspace_id"], interval_id),
        ).fetchone()
        if not row:
            fail(404, "NOT_FOUND")
        return present_all(conn, [row])[0]


@router.post("/calendar/intervals", status_code=201)
def create_interval(request: Request, response: Response, body: dict):
    spec = (
        reservations.validate_create(body)
        if body.get("kind") == "review"
        else validate_create_body(body)
    )
    with db.connection() as conn:
        user = owner(conn, request, True)
        result = db.command(
            conn,
            user["user_id"],
            request,
            body,
            lambda: perform_create(
                conn, user["user_id"], user["workspace_id"], session_secret(request), spec
            ),
        )
        response.headers["Location"] = "/api/v1/calendar/intervals/" + result["data"]["id"]
        return result


@router.patch("/calendar/intervals/{interval_id}")
def patch_interval(interval_id: str, request: Request, body: dict):
    interval_id = parse_participant(interval_id)
    spec = validate_patch_body(body)
    with db.connection() as conn:
        user = owner(conn, request, True)
        return db.command(
            conn,
            user["user_id"],
            request,
            body,
            lambda: perform_patch(
                conn,
                user["user_id"],
                user["workspace_id"],
                session_secret(request),
                interval_id,
                spec,
            ),
        )


@router.post("/calendar/intervals/{interval_id}/release")
def release_interval(interval_id: str, request: Request, body: dict):
    interval_id = parse_participant(interval_id)
    spec = validate_release_body(body)
    with db.connection() as conn:
        user = owner(conn, request, True)
        return db.command(
            conn,
            user["user_id"],
            request,
            body,
            lambda: perform_release(conn, user["user_id"], user["workspace_id"], interval_id, spec),
        )


@router.post("/calendar/intervals/{interval_id}/bind_review")
def bind_review(interval_id: str, request: Request, body: dict):
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor = prepare_actor(conn, user["user_id"], False)
        return db.command(
            conn,
            actor["id"],
            request,
            body,
            lambda: reservations.bind_review(conn, actor, parse_participant(interval_id), body),
        )
