"""Calendar instants, work windows, overlap tokens and page boundaries.

Pure helpers. Routes in axis_core.calendar apply them under the owner transaction.
"""

import base64
import hashlib
import hmac
import json
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException

from axis_core.projects import fail, int_ok, name_ok, parse_uuid, text_ok, version_ok

PAGE_BYTES = 256 * 1024
TOKEN_TTL = 900
MAX_RANGE = timedelta(days=31)
CURSOR_KEYS = frozenset(
    {
        "actor",
        "as_of",
        "duration",
        "from_at",
        "hours",
        "kind",
        "last_end",
        "last_id",
        "last_start",
        "participant_id",
        "revision",
        "timezone",
        "until_at",
        "view",
        "workspace",
    }
)
_HHMM = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


def http_error(status, code, details=None):
    raise HTTPException(status, detail={"code": code, "details": details or {}})


def raise_reset():
    http_error(410, "RESET_REQUIRED")


def parse_hhmm(value):
    if value == "24:00":
        return 24 * 60
    if not isinstance(value, str) or not _HHMM.fullmatch(value):
        return None
    hour, minute = value.split(":")
    return int(hour) * 60 + int(minute)


def parse_instant(value):
    if not isinstance(value, str) or "\x00" in value or "T" not in value:
        fail(422, "VALIDATION_ERROR")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        fail(422, "VALIDATION_ERROR")
    if parsed.tzinfo is None:
        fail(422, "VALIDATION_ERROR")
    return parsed


def instant_iso(value):
    return value.astimezone(timezone.utc).isoformat()


def zone_or_fail(name):
    if not isinstance(name, str) or "\x00" in name:
        fail(422, "VALIDATION_ERROR")
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        fail(422, "VALIDATION_ERROR")
    return name


def parse_moment(value, zone_name):
    """Accept an explicit offset only when it is the zone's offset at that instant."""
    parsed = parse_instant(value)
    zone = ZoneInfo(zone_or_fail(zone_name))
    local = parsed.astimezone(zone)
    written = parsed.replace(tzinfo=None)
    shown = local.replace(tzinfo=None)
    if written != shown or local.utcoffset() != parsed.utcoffset():
        fail(422, "VALIDATION_ERROR")
    return parsed


def parse_range(start_value, end_value):
    start, end = parse_instant(start_value), parse_instant(end_value)
    if end <= start or end - start > MAX_RANGE:
        fail(422, "VALIDATION_ERROR")
    return start, end


def parse_day(value):
    if not isinstance(value, str):
        fail(422, "VALIDATION_ERROR")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        fail(422, "VALIDATION_ERROR")
    if parsed.isoformat() != value:
        fail(422, "VALIDATION_ERROR")
    return parsed


def covered_dates(start, end, zone):
    if end <= start:
        return []
    zone = ZoneInfo(zone) if isinstance(zone, str) else zone
    first = start.astimezone(zone).date()
    last = (end - timedelta(microseconds=1)).astimezone(zone).date()
    days = []
    current = first
    while current <= last and len(days) < 40:
        days.append(current)
        current += timedelta(days=1)
    return days


def _instants_at(day, hour, minute, zone, offsets):
    target = (day.year, day.month, day.day, hour, minute)
    base = datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)
    found = []
    for offset in offsets:
        instant = base - timedelta(minutes=offset)
        shown = instant.astimezone(zone)
        if (shown.year, shown.month, shown.day, shown.hour, shown.minute) == target:
            found.append(instant)
    found.sort()
    unique = []
    for item in found:
        if not unique or unique[-1] != item:
            unique.append(item)
    return unique


def wall_to_instants(day, minutes, zone):
    """Real instants whose wall clock in `zone` is this local minute. Empty in a DST gap."""
    if minutes == 1440:
        day = day + timedelta(days=1)
        minutes = 0
    hour, minute = divmod(minutes, 60)
    noon = datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc).astimezone(zone)
    center = int((noon.utcoffset() or timedelta(0)).total_seconds() // 60)
    found = _instants_at(day, hour, minute, zone, range(center - 180, center + 181))
    if found:
        return found
    return _instants_at(day, hour, minute, zone, range(-14 * 60, 14 * 60 + 1))


def _advance(day, minutes, direction):
    minutes += direction
    if minutes >= 1440:
        return day + timedelta(days=1), minutes - 1440
    if minutes < 0:
        return day - timedelta(days=1), minutes + 1440
    return day, minutes


def first_existing(day, minutes, zone, direction):
    for _ in range(241):
        found = wall_to_instants(day, minutes, zone)
        if found:
            return found[0] if direction > 0 else found[-1]
        day, minutes = _advance(day, minutes, direction)
    return None


def local_window(day, start_min, end_min, zone):
    """Half-open local work window. A DST gap contributes no extra time."""
    start_found = wall_to_instants(day, start_min, zone)
    start = start_found[0] if start_found else first_existing(day, start_min, zone, 1)
    if start is None:
        return None
    end_found = wall_to_instants(day, end_min, zone)
    if end_found:
        later = [item for item in end_found if item > start]
        end = later[0] if later else None
    else:
        end = first_existing(day, end_min, zone, 1)
        if end is not None and end <= start:
            end = None
    if end is None:
        return None
    return (start, end)


def work_windows(days, hours, zone):
    zone = ZoneInfo(zone) if isinstance(zone, str) else zone
    windows = []
    for day in days:
        weekday = day.isoweekday()
        for item in hours:
            try:
                item_day = int(item["weekday"])
            except (KeyError, TypeError, ValueError):
                continue
            if item_day != weekday:
                continue
            start_min = parse_hhmm(item.get("start_local"))
            end_min = parse_hhmm(item.get("end_local"))
            if start_min is None or end_min is None or start_min >= end_min:
                continue
            window = local_window(day, start_min, end_min, zone)
            if window:
                windows.append(window)
    return merge_ranges(windows)


def merge_ranges(ranges):
    ordered = sorted((start, end) for start, end in ranges if start < end)
    if not ordered:
        return []
    merged = [list(ordered[0])]
    for start, end in ordered[1:]:
        if start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def overlaps(start, end, other_start, other_end):
    return start < other_end and other_start < end


def subtract_ranges(windows, busy):
    result = []
    occupied = merge_ranges(busy)
    for start, end in merge_ranges(windows):
        cursor = start
        for busy_start, busy_end in occupied:
            if busy_end <= cursor:
                continue
            if busy_start >= end:
                break
            if cursor < busy_start:
                result.append((cursor, min(busy_start, end)))
            cursor = max(cursor, busy_end)
            if cursor >= end:
                break
        if cursor < end:
            result.append((cursor, end))
    return result


def clip_ranges(ranges, start, end):
    clipped = []
    for begin, finish in ranges:
        lower, upper = max(begin, start), min(finish, end)
        if lower < upper:
            clipped.append((lower, upper))
    return clipped


def free_slots(windows, busy, duration_minutes):
    need = timedelta(minutes=duration_minutes)
    return [(start, end) for start, end in subtract_ranges(windows, busy) if end - start >= need]


def range_dicts(ranges):
    return [{"start_at": instant_iso(start), "end_at": instant_iso(end)} for start, end in ranges]


def placement_warnings(task, start):
    if not task:
        return []
    warnings = []
    if task.get("available_from_at") is not None and start < task["available_from_at"]:
        warnings.append({"code": "before_available"})
    elif task.get("available_from_date") is not None:
        opening = wall_to_instants(
            task["available_from_date"], 0, ZoneInfo(task["available_from_timezone"])
        )
        if opening and start < opening[0]:
            warnings.append({"code": "before_available"})
    if task.get("due_at") is not None and start >= task["due_at"]:
        warnings.append({"code": "after_due"})
    elif task.get("due_date") is not None:
        deadline_day = task["due_date"] + timedelta(days=1)
        deadline = wall_to_instants(deadline_day, 0, ZoneInfo(task["due_timezone"]))
        if deadline and start >= deadline[0]:
            warnings.append({"code": "after_due"})
    return warnings


def _sign(payload, secret):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    mac = hmac.new(secret.encode(), raw, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac + raw).decode()


def _unsign(token, secret, limit):
    try:
        if not secret or not isinstance(token, str) or len(token) > limit:
            return None
        data = base64.b64decode(token.encode(), altchars=b"-_", validate=True)
        if base64.urlsafe_b64encode(data).decode() != token:
            return None
        mac, raw = data[:32], data[32:]
        if not hmac.compare_digest(mac, hmac.new(secret.encode(), raw, hashlib.sha256).digest()):
            return None
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return None
        return payload
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def conflict_keys(conflicts):
    return sorted(f"{item['id']}:{item['version']}" for item in conflicts)


def make_conflict_token(secret, participant_id, start, end, interval_id, conflicts, now):
    payload = {
        "v": 1,
        "participant_id": str(participant_id),
        "start_at": instant_iso(start),
        "end_at": instant_iso(end),
        "interval_id": str(interval_id) if interval_id else "",
        "conflicts": conflict_keys(conflicts),
        "expires_at": instant_iso(now + timedelta(seconds=TOKEN_TTL)),
    }
    return _sign(payload, secret)


def token_matches(token, secret, participant_id, start, end, interval_id, conflicts, now):
    payload = _unsign(token, secret, 16000)
    if not payload or payload.get("v") != 1:
        return False
    try:
        expires = datetime.fromisoformat(payload["expires_at"])
    except (TypeError, ValueError):
        return False
    expected_id = str(interval_id) if interval_id else ""
    return (
        expires.tzinfo is not None
        and now < expires
        and payload.get("participant_id") == str(participant_id)
        and payload.get("start_at") == instant_iso(start)
        and payload.get("end_at") == instant_iso(end)
        and payload.get("interval_id") == expected_id
        and payload.get("conflicts") == conflict_keys(conflicts)
    )


def fresh_conflict_token(
    secret, participant_id, start, end, interval_id, conflicts, allow_overlap, token, now
):
    if not conflicts:
        return None
    if allow_overlap and token_matches(
        token, secret, participant_id, start, end, interval_id, conflicts, now
    ):
        return None
    return make_conflict_token(secret, participant_id, start, end, interval_id, conflicts, now)


def hours_fingerprint(zone_name, hours):
    canonical = []
    for item in hours:
        canonical.append(
            {
                "end_local": item["end_local"],
                "start_local": item["start_local"],
                "weekday": int(item["weekday"]),
            }
        )
    canonical.sort(key=lambda item: (item["weekday"], item["start_local"], item["end_local"]))
    raw = json.dumps(
        {"hours": canonical, "timezone": zone_name},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(raw).hexdigest()[:32]


def encode_cursor(payload, secret):
    if set(payload) != CURSOR_KEYS:
        raise ValueError("cursor")
    return _sign(payload, secret)


def decode_cursor(value, secret):
    payload = _unsign(value, secret, 4096)
    if not payload or set(payload) != CURSOR_KEYS:
        raise_reset()
    return payload


def json_size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str).encode())


def page_whole(items, limit, budget, size_of):
    """Keep every item whole. The first item is returned even if it alone exceeds the budget."""
    chosen = []
    size = 2
    for item in items:
        item_size = size_of(item) + 1
        if len(chosen) >= limit or (chosen and size + item_size > budget):
            return chosen, True
        chosen.append(item)
        size += item_size
    return chosen, False


def calendar_day_key(task):
    """Stable day key: plan date, otherwise the due date. Due-only tasks still page."""
    if task.get("plan_date"):
        return task["plan_date"]
    due = task.get("due") or {}
    if due.get("kind") == "date" and due.get("date"):
        return due["date"]
    at = due.get("at") or ""
    return at[:10] if len(at) >= 10 else ""


def apply_calendar_cursor(intervals, tasks, cursor):
    """Intervals stay ahead of day tasks. A day-task cursor has already passed the intervals."""
    if not cursor:
        return list(intervals), list(tasks)
    if cursor["kind"] == "day_task":
        key = (cursor["last_start"], cursor["last_id"])
        return [], [row for row in tasks if (calendar_day_key(row), row["id"]) > key]
    if cursor["kind"] == "interval":
        key = (cursor["last_start"], cursor["last_id"])
        return [row for row in intervals if (row["start_at"], row["id"]) > key], list(tasks)
    raise_reset()


def paginate_calendar(intervals, tasks, limit, budget=PAGE_BYTES):
    sequence = [("interval", item) for item in intervals] + [("day_task", item) for item in tasks]
    chosen, truncated = page_whole(sequence, limit, budget, lambda pair: json_size(pair[1]))
    page_intervals = [item for kind, item in chosen if kind == "interval"]
    page_tasks = [item for kind, item in chosen if kind == "day_task"]
    position = None
    if truncated and chosen:
        kind, last = chosen[-1]
        position = {
            "kind": kind,
            "last_end": "",
            "last_id": last["id"],
            "last_start": last["start_at"] if kind == "interval" else calendar_day_key(last),
        }
    return page_intervals, page_tasks, truncated, position


def apply_range_cursor(ranges, cursor):
    if not cursor:
        return list(ranges)
    if cursor["kind"] != "range":
        raise_reset()
    key = (cursor["last_start"], cursor["last_end"])
    return [item for item in ranges if (item["start_at"], item["end_at"]) > key]


def paginate_ranges(ranges, limit, budget=PAGE_BYTES):
    chosen, truncated = page_whole(ranges, limit, budget, json_size)
    position = None
    if truncated and chosen:
        last = chosen[-1]
        position = {
            "kind": "range",
            "last_end": last["end_at"],
            "last_id": "",
            "last_start": last["start_at"],
        }
    return chosen, truncated, position


def _optional_text(body, field):
    if field not in body:
        return None
    value = body[field]
    if value is None:
        return None
    if not text_ok(value):
        fail(422, "VALIDATION_ERROR")
    stripped = value.strip()
    return stripped or None


def _flag(body, field):
    if field not in body:
        return False
    if type(body[field]) is not bool:
        fail(422, "VALIDATION_ERROR")
    return body[field]


def validate_create_body(body):
    allowed = {
        "allow_overlap",
        "attempt_id",
        "conflict_token",
        "description_md",
        "end_at",
        "expected_version",
        "kind",
        "participant_id",
        "result_version_id",
        "start_at",
        "task_id",
        "timezone",
        "title",
    }
    if (
        not isinstance(body, dict)
        or set(body) - allowed
        or body.get("kind")
        not in (
            "event",
            "block",
            "task_plan",
        )
    ):
        fail(422, "VALIDATION_ERROR")
    if body.get("attempt_id") is not None or body.get("result_version_id") is not None:
        fail(422, "VALIDATION_ERROR")
    zone = zone_or_fail(body.get("timezone"))
    start = parse_moment(body.get("start_at"), zone)
    end = parse_moment(body.get("end_at"), zone)
    if end <= start:
        fail(422, "VALIDATION_ERROR")
    allow_overlap = _flag(body, "allow_overlap")
    token = body.get("conflict_token")
    if token is not None and (not isinstance(token, str) or len(token) > 16000 or "\x00" in token):
        fail(422, "VALIDATION_ERROR")
    if token and not allow_overlap:
        fail(422, "VALIDATION_ERROR")
    kind = body["kind"]
    title = body.get("title")
    task_id = body.get("task_id")
    expected = body.get("expected_version")
    if kind in ("event", "block"):
        if not name_ok(title) or task_id is not None or expected is not None:
            fail(422, "VALIDATION_ERROR")
        title = title.strip()
        task_id = None
        expected = None
    else:
        if title is not None and not name_ok(title):
            fail(422, "VALIDATION_ERROR")
        if task_id is None or not version_ok(expected):
            fail(422, "VALIDATION_ERROR")
        title = title.strip() if isinstance(title, str) else None
        task_id = parse_uuid(task_id, 422)
    return {
        "allow_overlap": allow_overlap,
        "conflict_token": token,
        "description_md": _optional_text(body, "description_md"),
        "end": end,
        "expected_version": expected,
        "kind": kind,
        "participant_id": parse_uuid(body.get("participant_id"), 422),
        "start": start,
        "task_id": task_id,
        "timezone": zone,
        "title": title,
    }


def validate_patch_body(body):
    allowed = {
        "allow_overlap",
        "conflict_token",
        "expected_interval_version",
        "expected_version",
        "patch",
    }
    if (
        not isinstance(body, dict)
        or set(body) - allowed
        or "expected_version" not in body
        or "patch" not in body
        or not version_ok(body.get("expected_version"))
    ):
        fail(422, "VALIDATION_ERROR")
    patch = body["patch"]
    fields = {"description_md", "end_at", "start_at", "timezone", "title"}
    if not isinstance(patch, dict) or not patch or set(patch) - fields:
        fail(422, "VALIDATION_ERROR")
    interval_version = body.get("expected_interval_version")
    if "expected_interval_version" in body and not version_ok(interval_version):
        fail(422, "VALIDATION_ERROR")
    if "title" in patch and not name_ok(patch["title"]):
        fail(422, "VALIDATION_ERROR")
    if "description_md" in patch and patch["description_md"] is not None:
        if not text_ok(patch["description_md"]):
            fail(422, "VALIDATION_ERROR")
    zone = zone_or_fail(patch["timezone"]) if "timezone" in patch else None
    allow_overlap = _flag(body, "allow_overlap")
    token = body.get("conflict_token")
    if token is not None and (not isinstance(token, str) or len(token) > 16000 or "\x00" in token):
        fail(422, "VALIDATION_ERROR")
    if token and not allow_overlap:
        fail(422, "VALIDATION_ERROR")
    return {
        "allow_overlap": allow_overlap,
        "conflict_token": token,
        "expected_interval_version": interval_version,
        "expected_version": body["expected_version"],
        "patch": patch,
        "zone": zone,
    }


def resolved_span(row, patch):
    zone = patch["timezone"] if "timezone" in patch else row["timezone"]
    zone_or_fail(zone)
    start = (
        parse_moment(patch["start_at"], zone)
        if "start_at" in patch
        else _stored_moment(row["starts_at"], zone)
    )
    end = (
        parse_moment(patch["end_at"], zone)
        if "end_at" in patch
        else _stored_moment(row["ends_at"], zone)
    )
    if end <= start:
        fail(422, "VALIDATION_ERROR")
    return start, end, zone


def _stored_moment(value, zone):
    """A stored instant is already absolute. Re-check that the zone can display it."""
    if value.tzinfo is None:
        fail(422, "VALIDATION_ERROR")
    local = value.astimezone(ZoneInfo(zone))
    if local.utcoffset() is None:
        fail(422, "VALIDATION_ERROR")
    return value


def validate_release_body(body):
    allowed = {"expected_interval_version", "expected_version", "plan_date", "reason"}
    if (
        not isinstance(body, dict)
        or set(body) - allowed
        or not version_ok(body.get("expected_version"))
    ):
        fail(422, "VALIDATION_ERROR")
    interval_version = body.get("expected_interval_version")
    if "expected_interval_version" in body and not version_ok(interval_version):
        fail(422, "VALIDATION_ERROR")
    if "reason" in body and body["reason"] is not None and not text_ok(body["reason"], empty=False):
        fail(422, "VALIDATION_ERROR")
    has_plan = "plan_date" in body
    plan = parse_day(body["plan_date"]) if has_plan and body["plan_date"] is not None else None
    if has_plan and body["plan_date"] is not None and plan is None:
        fail(422, "VALIDATION_ERROR")
    return {
        "expected_interval_version": interval_version,
        "expected_version": body["expected_version"],
        "has_plan_date": has_plan,
        "plan_date": plan,
        "reason": body.get("reason"),
    }


def require_duration(value):
    if not int_ok(value, 1, 1440):
        fail(422, "VALIDATION_ERROR")
    return value


SCHEDULE_ARGS = {
    "get_schedule": {
        "participant_id",
        "from_at",
        "until_at",
        "timezone",
        "limit",
        "cursor",
        "content_cursor",
    },
    "find_free_time": {
        "participant_id",
        "from_at",
        "until_at",
        "duration_minutes",
        "timezone",
        "limit",
        "cursor",
    },
}


def busy_bounds(ranges):
    """Busy projection: merged bounds only, never titles or object ids."""
    return [{"start_at": item["start_at"], "end_at": item["end_at"]} for item in ranges]


def terms_summary(task):
    """Reduced TaskSummary when the caller may read terms but not the card."""
    return {
        "id": task["id"],
        "version": task["version"],
        "status": task["status"],
        "due": task.get("due"),
        "active_attempt_id": task.get("active_attempt_id"),
    }


def hide_interval_text(interval):
    hidden = dict(interval)
    hidden["title"] = None
    hidden["description_md"] = None
    return hidden


def _day_stamp(value):
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def dated_in_range(task, dates, start, end):
    """True when plan_date or due falls in the covered local dates or instant range."""
    wanted = {_day_stamp(day) for day in dates}
    plan = _day_stamp(task.get("plan_date"))
    if plan in wanted:
        return True
    due = task.get("due")
    if not due:
        due_date = _day_stamp(task.get("due_date"))
        if due_date in wanted:
            return True
        due_at = task.get("due_at")
        return bool(due_at is not None and start <= due_at < end)
    if due.get("kind") == "date":
        return due.get("date") in wanted
    at = due.get("at")
    if not at:
        return False
    moment = parse_instant(at) if isinstance(at, str) else at
    return start <= moment < end


def validate_schedule_args(operation, args):
    allowed = SCHEDULE_ARGS.get(operation)
    if allowed is None or not isinstance(args, dict) or set(args) - allowed:
        fail(422, "VALIDATION_ERROR")
    if "participant_id" not in args or "from_at" not in args or "until_at" not in args:
        fail(422, "VALIDATION_ERROR")
    limit = 20 if "limit" not in args or args.get("limit") is None else args.get("limit")
    if not int_ok(limit, 1, 100):
        fail(422, "VALIDATION_ERROR")
    cursor = args.get("cursor")
    if cursor is not None and (not isinstance(cursor, str) or "\x00" in cursor):
        fail(422, "VALIDATION_ERROR")
    timezone_name = args.get("timezone")
    if timezone_name is not None:
        zone_or_fail(timezone_name)
    duration = 0
    if operation == "find_free_time":
        duration = require_duration(args.get("duration_minutes"))
    start, end = parse_range(args.get("from_at"), args.get("until_at"))
    return {
        "cursor": cursor,
        "duration": duration,
        "end": end,
        "limit": limit,
        "participant_id": parse_uuid(args.get("participant_id"), 422),
        "start": start,
        "timezone": timezone_name,
    }
