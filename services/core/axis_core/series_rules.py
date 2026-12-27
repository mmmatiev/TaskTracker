"""Calendar rules for personal series. Dates are labels, not instants."""

import re
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


FREQUENCIES = ("daily", "weekly", "monthly")
WINDOW_DAYS = 31
HORIZON_DAYS = 30


def _as_date(value, label="date"):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        raise ValueError(label)
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(label) from exc
    if parsed.isoformat() != value:
        raise ValueError(label)
    return parsed


def _match(frequency, day, weekdays, month_day):
    if frequency == "daily":
        return True
    if frequency == "weekly":
        return day.isoweekday() in weekdays
    if frequency == "monthly":
        return day.day == month_day
    return False


def expand_dates(
    frequency,
    start_date,
    end_date,
    from_date,
    until_date,
    weekdays=None,
    month_day=None,
    skip_dates=(),
):
    """Dates in the half-open window that the rule includes. `end_date` is inclusive."""
    start_date = _as_date(start_date, "start_date")
    from_date = _as_date(from_date, "from_date")
    until_date = _as_date(until_date, "until_date")
    end_date = None if end_date is None else _as_date(end_date, "end_date")
    span = (until_date - from_date).days
    if span < 1 or span > WINDOW_DAYS:
        raise ValueError("window")
    if frequency not in FREQUENCIES:
        raise ValueError("frequency")
    if frequency == "weekly":
        if not weekdays or len(set(weekdays)) != len(weekdays):
            raise ValueError("weekdays")
        if any(
            not isinstance(day, int) or isinstance(day, bool) or day < 1 or day > 7
            for day in weekdays
        ):
            raise ValueError("weekdays")
    elif frequency == "monthly":
        if (
            not isinstance(month_day, int)
            or isinstance(month_day, bool)
            or not 1 <= month_day <= 31
        ):
            raise ValueError("month_day")
    skips = {_as_date(item, "skip") for item in skip_dates}
    found = []
    day = from_date
    while day < until_date:
        if (
            day >= start_date
            and (end_date is None or day <= end_date)
            and day not in skips
            and _match(frequency, day, weekdays, month_day)
        ):
            found.append(day)
        day += timedelta(days=1)
    return found


def first_date(rule):
    """First matching day on or after start_date, or None when the rule never fires."""
    start = rule["start_date"]
    end = rule["end_date"]
    horizon = start + timedelta(days=366 * 8)
    if end is not None and end + timedelta(days=1) < horizon:
        horizon = end + timedelta(days=1)
    if horizon <= start:
        return None
    day = start
    while day < horizon:
        until = min(day + timedelta(days=WINDOW_DAYS), horizon)
        found = expand_dates(
            rule["frequency"],
            start,
            end,
            day,
            until,
            rule.get("weekdays"),
            rule.get("month_day"),
            rule.get("skip_dates") or (),
        )
        if found:
            return found[0]
        day = until
    return None


def normalize_rule(body, previous=None):
    """Merge a partial rule onto `previous` and reject incompatible fields."""
    if not isinstance(body, dict):
        raise ValueError("rule")
    allowed = {"frequency", "weekdays", "month_day", "start_date", "end_date", "timezone"}
    if set(body) - allowed:
        raise ValueError("rule")
    base = {
        "frequency": None,
        "weekdays": None,
        "month_day": None,
        "start_date": None,
        "end_date": None,
        "timezone": None,
    }
    if previous:
        base.update(
            {
                "frequency": previous["frequency"],
                "weekdays": list(previous["weekdays"]) if previous.get("weekdays") else None,
                "month_day": previous.get("month_day"),
                "start_date": previous["start_date"],
                "end_date": previous.get("end_date"),
                "timezone": previous["timezone"],
            }
        )
    for key, value in body.items():
        base[key] = value
    if "frequency" in body and body["frequency"] != "weekly" and "weekdays" not in body:
        base["weekdays"] = None
    if "frequency" in body and body["frequency"] != "monthly" and "month_day" not in body:
        base["month_day"] = None
    if base["frequency"] not in FREQUENCIES:
        raise ValueError("frequency")
    try:
        ZoneInfo(base["timezone"] if isinstance(base["timezone"], str) else "")
    except ZoneInfoNotFoundError as exc:
        raise ValueError("timezone") from exc
    if not isinstance(base["timezone"], str) or len(base["timezone"]) > 64:
        raise ValueError("timezone")
    start = _as_date(base["start_date"], "start_date")
    if "end_date" in body and body["end_date"] is None:
        end = None
    elif base["end_date"] is None:
        end = None
    else:
        end = _as_date(base["end_date"], "end_date")
    if end is not None and end < start:
        raise ValueError("end_date")
    weekdays = base["weekdays"]
    month_day = base["month_day"]
    if base["frequency"] == "daily":
        if weekdays not in (None, []) or month_day is not None:
            raise ValueError("frequency")
        weekdays = None
        month_day = None
    elif base["frequency"] == "weekly":
        if month_day is not None or not isinstance(weekdays, list) or not weekdays:
            raise ValueError("weekdays")
        if any(
            isinstance(day, bool) or not isinstance(day, int) or day < 1 or day > 7
            for day in weekdays
        ):
            raise ValueError("weekdays")
        if len(weekdays) != len(set(weekdays)):
            raise ValueError("weekdays")
        weekdays = sorted(weekdays)
    else:
        if (
            weekdays not in (None, [])
            or isinstance(month_day, bool)
            or not isinstance(month_day, int)
        ):
            raise ValueError("month_day")
        if not 1 <= month_day <= 31:
            raise ValueError("month_day")
        weekdays = None
    return {
        "frequency": base["frequency"],
        "weekdays": weekdays,
        "month_day": month_day,
        "start_date": start,
        "end_date": end,
        "timezone": base["timezone"],
    }


def local_today(timezone_name, now=None):
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(ZoneInfo(timezone_name)).date()


def revision_for(revisions, day, stopped_from):
    """Newest revision whose effective date is on or before `day`. Stop excludes that day."""
    if stopped_from is not None and day >= stopped_from:
        return None
    chosen = None
    for revision in revisions:
        if revision["effective_from"] <= day and (
            chosen is None or revision["version"] > chosen["version"]
        ):
            chosen = revision
    return chosen


def window_version(revisions, stopped_from, from_date, until_date):
    """One revision must cover the whole window. None when the window is mixed or stopped."""
    versions = set()
    day = from_date
    while day < until_date:
        revision = revision_for(revisions, day, stopped_from)
        versions.add(None if revision is None else revision["version"])
        if len(versions) > 1:
            return None
        day += timedelta(days=1)
    if len(versions) != 1:
        return None
    return versions.pop()


def chunk_range(start, until, size=WINDOW_DAYS):
    chunks = []
    day = start
    while day < until:
        nxt = min(day + timedelta(days=size), until)
        chunks.append((day, nxt))
        day = nxt
    return chunks


def split_windows(revisions, stopped_from, start, until):
    """Windows of at most 31 days that do not cross a revision or stop boundary."""
    windows = []
    day = start
    while day < until:
        revision = revision_for(revisions, day, stopped_from)
        version = None if revision is None else revision["version"]
        nxt = min(day + timedelta(days=WINDOW_DAYS), until)
        probe = day + timedelta(days=1)
        while probe < nxt:
            other = revision_for(revisions, probe, stopped_from)
            other_version = None if other is None else other["version"]
            if other_version != version:
                nxt = probe
                break
            probe += timedelta(days=1)
        if version is not None:
            windows.append((version, day, nxt))
        day = nxt
    return windows


def materialized_until(start, end, windows):
    """First date not covered by a continuous chain of applied windows from `start`."""
    cursor = start
    limit = end + timedelta(days=1) if end is not None else None
    for frm, until in sorted(windows):
        if frm > cursor:
            break
        if until > cursor:
            cursor = until
        if limit is not None and cursor >= limit:
            return limit
    if limit is not None and cursor >= limit:
        return limit
    return cursor


def emits_section(revisions, stopped_from, section_id, today, horizon_days=366):
    """True when some applicable revision can still create a task in the section."""
    wanted = str(section_id)
    last = today + timedelta(days=horizon_days)
    day = today
    while day <= last:
        revision = revision_for(revisions, day, stopped_from)
        if revision is not None:
            template = revision["template"]
            section = template.get("section_id")
            if section is not None and str(section) == wanted:
                skips = set(revision.get("skip_dates") or ())
                if (
                    day >= revision["start_date"]
                    and (revision["end_date"] is None or day <= revision["end_date"])
                    and day not in skips
                    and _match(
                        revision["frequency"],
                        day,
                        revision.get("weekdays"),
                        revision.get("month_day"),
                    )
                ):
                    return True
        day += timedelta(days=1)
    return False


def same_content(task, template, links):
    def ident(value):
        return None if value in (None, "") else str(value)

    def norm(items):
        rows = []
        for item in items or ():
            label = item.get("label") or ""
            rows.append((item.get("url") or "", label))
        return sorted(rows)

    return (
        task["title"] == template["title"]
        and (task.get("description_md") or None) == (template.get("description_md") or None)
        and task["priority"] == template["priority"]
        and ident(task.get("project_id")) == ident(template.get("project_id"))
        and ident(task.get("section_id")) == ident(template.get("section_id"))
        and norm(links) == norm(template.get("links"))
    )


def pristine_instance(task, occurrence, template, links, active_attempt=False):
    """Only pristine generated instances may be retired or rewritten."""
    if active_attempt or occurrence.get("override") or occurrence.get("state") == "skipped":
        return False
    if task is None:
        return occurrence.get("state") == "superseded"
    if task.get("status") != "planned" or task.get("deleted_at") is not None:
        return False
    if task.get("archived_at") is not None and occurrence.get("state") != "superseded":
        return False
    if task.get("has_notes") or any(
        task.get(key) is not None
        for key in ("parent_id", "due_date", "due_at", "available_from_date", "available_from_at")
    ):
        return False
    if task.get("plan_date") != occurrence.get("occurrence_date"):
        return False
    return same_content(task, template, links)


def job_payload(series_id, version, rule, from_date, until_date, skip_dates):
    """Worker message payload. Inapplicable recurrence fields are omitted, not null."""
    payload = {
        "series_id": str(series_id),
        "series_version": version,
        "from_date": from_date.isoformat(),
        "until_date": until_date.isoformat(),
        "frequency": rule["frequency"],
        "timezone": rule["timezone"],
        "start_date": rule["start_date"].isoformat(),
        "end_date": rule["end_date"].isoformat() if rule["end_date"] else None,
        "skip_dates": [day.isoformat() for day in skip_dates],
    }
    if rule["frequency"] == "weekly":
        payload["weekdays"] = list(rule["weekdays"])
    elif rule["frequency"] == "monthly":
        payload["month_day"] = rule["month_day"]
    return payload


def rfc3339(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def envelope(kind, event_id, correlation_id, causation_id, payload, occurred_at):
    return {
        "type": kind,
        "schema_version": 1,
        "event_id": str(event_id),
        "occurred_at": rfc3339(occurred_at),
        "correlation_id": str(correlation_id),
        "causation_id": str(causation_id),
        "payload": payload,
    }


def coverage_end(rule, today, first):
    """Exclusive end of the initial horizon, at least the day after the first instance."""
    start = max(today, rule["start_date"])
    horizon = start + timedelta(days=HORIZON_DAYS)
    if rule["end_date"] is not None:
        horizon = min(horizon, rule["end_date"] + timedelta(days=1))
    if first is not None:
        horizon = max(horizon, first + timedelta(days=1))
    if horizon <= rule["start_date"]:
        horizon = rule["start_date"] + timedelta(days=1)
    return horizon


def validate_result(message):
    """Check the closed v1 result contract before recording a delivery."""
    if (
        not isinstance(message, dict)
        or set(message)
        != {
            "type",
            "schema_version",
            "event_id",
            "occurred_at",
            "correlation_id",
            "causation_id",
            "payload",
        }
        or message["type"] != "series.expanded"
        or type(message["schema_version"]) is not int
        or message["schema_version"] != 1
    ):
        raise ValueError("result envelope")
    payload = message["payload"]
    if not isinstance(payload, dict) or set(payload) != {
        "series_id",
        "series_version",
        "from_date",
        "until_date",
        "dates",
    }:
        raise ValueError("result payload")
    for value in (
        message["event_id"],
        message["correlation_id"],
        message["causation_id"],
        payload["series_id"],
    ):
        if not isinstance(value, str) or str(uuid.UUID(value)) != value.lower():
            raise ValueError("result id")
    stamp = message["occurred_at"]
    if not isinstance(stamp, str) or not re.fullmatch(
        r"\d{4}-\d\d-\d\d[Tt]\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)", stamp
    ):
        raise ValueError("occurred_at")
    datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if type(payload["series_version"]) is not int or payload["series_version"] < 1:
        raise ValueError("series_version")
    start, end = (_as_date(payload[key]) for key in ("from_date", "until_date"))
    dates = payload["dates"]
    if (
        not 1 <= (end - start).days <= WINDOW_DAYS
        or not isinstance(dates, list)
        or len(dates) > WINDOW_DAYS
    ):
        raise ValueError("result window")
    if any(not start <= _as_date(day) < end for day in dates) or len(set(dates)) != len(dates):
        raise ValueError("result dates")
