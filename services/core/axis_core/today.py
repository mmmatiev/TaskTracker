"""Owner GET /today snapshot: schedule, day lists, free time, lanes, attention."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, Request

from axis_core import attention, db
from axis_core.agents import work_hours
from axis_core.calendar import load_day_tasks, load_participant, present_all, session_secret
from axis_core.calendar_time import (
    PAGE_BYTES,
    _sign,
    _unsign,
    clip_ranges,
    covered_dates,
    first_existing,
    hours_fingerprint,
    instant_iso,
    json_size,
    merge_ranges,
    parse_day,
    parse_instant,
    raise_reset,
    range_dicts,
    subtract_ranges,
    work_windows,
    zone_or_fail,
)
from axis_core.preferences import make_change_cursor, require_owner_stream
from axis_core.projects import fail, due_json, page_limit, parse_uuid, prepare_actor
from axis_core.tasks import OPEN, summary_dto

router = APIRouter()
SECTIONS = ("schedule", "day_tasks", "overdue", "free_slots", "attention", "agent_lanes")


TASKS = """SELECT t.*, a.active_attempt_id FROM task t
 LEFT JOIN assignment a ON a.workspace_id=t.workspace_id AND a.task_id=t.id
 WHERE t.workspace_id=%s AND t.deleted_at IS NULL AND t.archived_at IS NULL"""
INTERVALS = """SELECT * FROM calendar_interval
 WHERE workspace_id=%s AND participant_id=%s AND state='active'
 AND starts_at < %s AND ends_at > %s ORDER BY starts_at,id"""


def parse_agents(values):
    if not values:
        return []
    ids = []
    for value in values:
        for part in str(value).split(","):
            part = part.strip()
            if not part:
                fail(422, "VALIDATION_ERROR")
            ids.append(str(parse_uuid(part, 422)))
    if len(ids) > 10 or len(set(ids)) != len(ids):
        fail(422, "VALIDATION_ERROR")
    return ids


def day_bounds(day, zone_name):
    zone = ZoneInfo(zone_name)
    start = first_existing(day, 0, zone, 1)
    end = first_existing(day + timedelta(days=1), 0, zone, 1)
    if start is None or end is None or end <= start:
        fail(422, "VALIDATION_ERROR")
    return start, end


def pack(items, limit, ctx, section, participant, budget=None, payload=None):
    scope = dict(ctx["filters"], section=section, participant=str(participant))
    if payload and payload.get("scope") != scope:
        raise_reset()

    def key(item):
        if section == "free_slots":
            return [item["start_at"], item["end_at"]]
        return item.get("id") or item["subject_id"]

    if payload and payload["last"]:
        index = next((i for i, item in enumerate(items) if key(item) == payload["last"]), None)
        if index is None:
            raise_reset()
        items = items[index + 1 :]
    if budget is None:
        budget = {"left": 100, "bytes": PAGE_BYTES - 4096}
    chosen = []
    for item in items[: min(limit, budget["left"])]:
        cost = json_size(item) + 1
        if cost > budget["bytes"]:
            break
        chosen.append(item)
        budget["bytes"] -= cost
        budget["left"] -= 1
    nxt = None
    if len(chosen) < len(items):
        nxt = _sign(
            dict(scope=scope, as_of=ctx["as_of"], last=key(chosen[-1]) if chosen else None),
            ctx["secret"],
        )
    return dict(items=chosen, next_cursor=nxt, truncated=bool(nxt), as_of=ctx["as_of"])


def load_schedule(conn, workspace_id, participant_id, start, end):
    rows = conn.execute(INTERVALS, (workspace_id, participant_id, end, start)).fetchall()
    return present_all(conn, rows)


def load_lists(conn, actor, day, moment, start, end):
    wid, uid = actor["workspace_id"], actor["id"]
    planned = [summary_dto(r) for r in load_day_tasks(conn, wid, uid, [day], start, end, True)]
    planned.sort(key=lambda i: (i["priority"], i["id"]))
    rows = conn.execute(
        TASKS
        + """ AND t.status=ANY(%s) AND t.assignee_id=%s
        AND (t.due_at<=%s OR t.due_date IS NOT NULL)""",
        (wid, list(OPEN), uid, moment),
    ).fetchall()
    overdue = [summary_dto(r) for r in rows if attention.deadline(due_json(r)) <= moment]
    overdue.sort(key=lambda i: (attention.deadline(i["due"]), i["id"]))
    return planned, overdue


def load_free(conn, owner_id, owner_zone, hours, start, end):
    zone = ZoneInfo(owner_zone)
    days = covered_dates(start, end, zone)
    windows = clip_ranges(work_windows(days, hours, zone), start, end)
    busy = merge_ranges(
        (row["starts_at"], row["ends_at"])
        for row in conn.execute(
            """SELECT starts_at, ends_at FROM calendar_interval
               WHERE participant_id=%s AND state='active' AND starts_at < %s AND ends_at > %s""",
            (owner_id, end, start),
        ).fetchall()
    )
    return range_dicts(subtract_ranges(windows, busy))


def require_agents(conn, workspace_id, agent_ids):
    for agent_id in agent_ids:
        row = conn.execute(
            "SELECT role FROM app_user WHERE workspace_id=%s AND id=%s",
            (workspace_id, agent_id),
        ).fetchone()
        if not row or row["role"] == "owner":
            fail(404, "NOT_FOUND")


def read_today(conn, request, date, timezone_name, agent_ids, limit, section, cursor, agent_id):
    page_limit(limit)
    if section is not None and section not in SECTIONS:
        fail(422, "VALIDATION_ERROR")
    if cursor and not section:
        raise_reset()
    if section == "agent_lanes" and not agent_id:
        fail(422, "VALIDATION_ERROR")
    if agent_id and section != "agent_lanes":
        fail(422, "VALIDATION_ERROR")
    user = require_owner_stream(conn, request)
    secret = session_secret(request)
    agents = parse_agents(agent_ids)
    lane = str(parse_uuid(agent_id, 422)) if agent_id else ""
    if lane and lane not in agents:
        fail(422, "VALIDATION_ERROR")
    home = load_participant(conn, user["workspace_id"], user["user_id"])
    display = zone_or_fail(timezone_name) if timezone_name else home["timezone"]
    clock = conn.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
    day = parse_day(date) if date else clock.astimezone(ZoneInfo(display)).date()
    if day.year not in range(2, 9999):
        fail(422, "VALIDATION_ERROR")
    if cursor is None:
        from axis_core.series_apply import materialize_visible

        materialize_visible(conn, user["workspace_id"], day, day + timedelta(days=1))

    actor = prepare_actor(conn, user["user_id"], True)
    hours = work_hours(conn, home["id"])
    snap = conn.execute(
        """SELECT access_revision, change_position, clock_timestamp() AS now
           FROM workspace WHERE id=%s""",
        (user["workspace_id"],),
    ).fetchone()
    require_agents(conn, user["workspace_id"], agents)
    payload = None
    as_of = instant_iso(snap["now"])
    if cursor:
        payload = _unsign(cursor, secret, 4096)
        if (
            not payload
            or not isinstance(payload.get("scope"), dict)
            or not {"as_of", "last"} <= payload.keys()
        ):
            raise_reset()
        as_of = payload["as_of"]
        if not date:
            day = parse_day(payload["scope"]["date"])

    start, end = day_bounds(day, display)
    filters = {
        "actor": str(user["user_id"]),
        "agent_ids": agents,
        "date": day.isoformat(),
        "hours": hours_fingerprint(home["timezone"], hours),
        "position": int(snap["change_position"]),
        "revision": int(snap["access_revision"]),
        "timezone": display,
        "workspace": str(user["workspace_id"]),
    }

    moment = parse_instant(as_of)
    ctx = {"as_of": as_of, "filters": filters, "secret": secret}
    wid, uid = user["workspace_id"], home["id"]
    if section in (None, "schedule"):
        schedule = load_schedule(conn, wid, uid, start, end)
    if section in (None, "day_tasks", "overdue"):
        day_tasks, overdue = load_lists(conn, actor, day, moment, start, end)
    if section in (None, "free_slots"):
        free = load_free(conn, uid, home["timezone"], hours, start, end)
    if section in (None, "attention"):
        attention_items = attention.items(conn, actor, moment)
    if section:
        if section == "agent_lanes":
            source = load_schedule(conn, wid, lane, start, end)
        elif section == "attention":
            source = attention_items
        elif section == "schedule":
            source = schedule
        elif section == "day_tasks":
            source = day_tasks
        elif section == "overdue":
            source = overdue
        else:
            source = free
        return pack(source, limit, ctx, section, lane or uid, payload=payload)

    # Include space for signed continuations, repeated snapshot metadata and lane IDs.
    budget = {"left": 100, "bytes": PAGE_BYTES - 2048 - (5 + len(agents)) * 2048}
    lanes = {item: load_schedule(conn, wid, item, start, end) for item in agents}

    body = {
        "date": day.isoformat(),
        "timezone": display,
        "as_of": as_of,
        "change_cursor": make_change_cursor(
            user["workspace_id"],
            user["user_id"],
            snap["change_position"],
            snap["access_revision"],
            secret,
            moment,
        ),
        "schedule": pack(schedule, limit, ctx, "schedule", home["id"], budget),
        "day_tasks": pack(day_tasks, limit, ctx, "day_tasks", home["id"], budget),
        "overdue": pack(overdue, limit, ctx, "overdue", home["id"], budget),
        "free_slots": pack(free, limit, ctx, "free_slots", home["id"], budget),
        "agent_lanes": [
            {
                "agent_id": item,
                "schedule": pack(lanes[item], limit, ctx, "agent_lanes", item, budget),
            }
            for item in agents
        ],
        "attention": pack(attention_items, limit, ctx, "attention", home["id"], budget),
    }
    return body


@router.get("/today")
def get_today(
    request: Request,
    date: str | None = None,
    timezone: str | None = None,
    agent_ids: list[str] | None = Query(default=None),
    limit: int = 20,
    section: str | None = None,
    cursor: str | None = None,
    agent_id: str | None = None,
):
    with db.connection() as conn:
        return read_today(
            conn, request, date, timezone, agent_ids, limit, section, cursor, agent_id
        )
