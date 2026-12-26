"""Validate a series.expand delivery and build the matching series.expanded body."""

import re
import uuid
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from axis_worker.expand import expand_dates

_ID = re.compile(r"^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")
_DAY = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


def _uuid(value):
    if not isinstance(value, str) or not _ID.match(value):
        raise ValueError("id")
    return value


def _date_text(value):
    if not isinstance(value, str) or not _DAY.match(value):
        raise ValueError("date")
    if date_only(value).isoformat() != value:
        raise ValueError("date")
    return value


def date_only(value):
    return date.fromisoformat(value)


def _keys(body, required, optional=()):
    if not isinstance(body, dict):
        raise ValueError("object")
    allowed = set(required) | set(optional)
    if set(body) - allowed or not set(required) <= set(body):
        raise ValueError("fields")


def validate_job(document):
    _keys(
        document,
        [
            "type",
            "schema_version",
            "event_id",
            "occurred_at",
            "correlation_id",
            "causation_id",
            "payload",
        ],
    )
    version = document["schema_version"]
    if document["type"] != "series.expand" or type(version) is not int or version != 1:
        raise ValueError("schema")
    _uuid(document["event_id"])
    _uuid(document["correlation_id"])
    _uuid(document["causation_id"])
    occurred = document["occurred_at"]
    if not isinstance(occurred, str) or not re.fullmatch(
        r"\d{4}-\d\d-\d\d[Tt]\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)", occurred
    ):
        raise ValueError("occurred_at")
    datetime.fromisoformat(occurred.replace("Z", "+00:00"))
    payload = document["payload"]
    if not isinstance(payload, dict):
        raise ValueError("payload")
    frequency = payload.get("frequency")
    required = [
        "series_id",
        "series_version",
        "from_date",
        "until_date",
        "frequency",
        "timezone",
        "start_date",
        "end_date",
        "skip_dates",
    ]
    if frequency == "weekly":
        _keys(payload, required + ["weekdays"])
    elif frequency == "monthly":
        _keys(payload, required + ["month_day"])
    elif frequency == "daily":
        _keys(payload, required)
    else:
        raise ValueError("frequency")
    _uuid(payload["series_id"])
    if isinstance(payload["series_version"], bool) or not isinstance(
        payload["series_version"], int
    ):
        raise ValueError("series_version")
    if payload["series_version"] < 1:
        raise ValueError("series_version")
    for field in ("from_date", "until_date", "start_date"):
        _date_text(payload[field])
    if payload["end_date"] is not None:
        _date_text(payload["end_date"])
    timezone_name = payload["timezone"]
    if not isinstance(timezone_name, str) or not timezone_name or len(timezone_name) > 64:
        raise ValueError("timezone")
    try:
        ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError("timezone") from exc
    skips = payload["skip_dates"]
    if not isinstance(skips, list) or len(skips) > 31:
        raise ValueError("skip_dates")
    for item in skips:
        if not payload["from_date"] <= _date_text(item) < payload["until_date"]:
            raise ValueError("skip_dates")
    if len(set(skips)) != len(skips):
        raise ValueError("skip_dates")
    if frequency == "weekly":
        days = payload["weekdays"]
        if (
            not isinstance(days, list)
            or not days
            or len(days) > 7
            or len(set(days)) != len(days)
            or any(
                isinstance(day, bool) or not isinstance(day, int) or day < 1 or day > 7
                for day in days
            )
        ):
            raise ValueError("weekdays")
    if frequency == "monthly":
        month_day = payload["month_day"]
        if (
            isinstance(month_day, bool)
            or not isinstance(month_day, int)
            or not 1 <= month_day <= 31
        ):
            raise ValueError("month_day")
    return document


def expanded_message(job):
    payload = job["payload"]
    dates = expand_dates(
        payload["frequency"],
        payload["start_date"],
        payload["end_date"],
        payload["from_date"],
        payload["until_date"],
        payload.get("weekdays"),
        payload.get("month_day"),
        payload.get("skip_dates") or (),
    )
    event_id = uuid.uuid5(uuid.UUID(job["event_id"]), "series.expanded")
    return {
        "type": "series.expanded",
        "schema_version": 1,
        "event_id": str(event_id),
        "occurred_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "correlation_id": job["correlation_id"],
        "causation_id": job["event_id"],
        "payload": {
            "series_id": payload["series_id"],
            "series_version": payload["series_version"],
            "from_date": payload["from_date"],
            "until_date": payload["until_date"],
            "dates": [day.isoformat() for day in dates],
        },
    }
