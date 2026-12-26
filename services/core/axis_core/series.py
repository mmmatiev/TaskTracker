"""Owner recurrence series commands."""

from datetime import date, timedelta

from fastapi import APIRouter, Request, Response

from axis_core import db
from axis_core.projects import (
    check_version,
    fail,
    name_ok,
    owner,
    parse_sources,
    parse_uuid,
    prepare_actor,
    text_ok,
    version_ok,
)
from axis_core.series_apply import (
    create_series,
    load_series,
    materialize_visible,
    note_plan_override,
    patch_series,
    prepare_task,
    section_in_use,
    series_dto,
    skip_date,
    stop_series,
)
from axis_core.series_rules import local_today, normalize_rule
from axis_core.tasks import PRIORITIES, parse_priority, require_project_open, require_section

router = APIRouter()

__all__ = [
    "materialize_visible",
    "note_plan_override",
    "router",
    "section_in_use",
]


def _date(value, label="date"):
    if not isinstance(value, str):
        fail(422, "VALIDATION_ERROR")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        fail(422, "VALIDATION_ERROR")
    if parsed.isoformat() != value:
        fail(422, "VALIDATION_ERROR")
    return parsed


def _rule(body, previous=None):
    try:
        return normalize_rule(body, previous)
    except ValueError:
        fail(422, "VALIDATION_ERROR")


def _store_template(template):
    priority = template["priority"]
    if isinstance(priority, str):
        priority = parse_priority(priority)
    elif (
        isinstance(priority, bool) or not isinstance(priority, int) or priority not in (1, 2, 3, 4)
    ):
        fail(422, "VALIDATION_ERROR")
    links = []
    for item in template.get("links") or []:
        link = {"url": item["url"]}
        if item.get("label"):
            link["label"] = item["label"]
        links.append(link)
    project_id = template.get("project_id")
    section_id = template.get("section_id")
    return {
        "title": template["title"].strip(),
        "description_md": template.get("description_md"),
        "project_id": str(project_id) if project_id else None,
        "section_id": str(section_id) if section_id else None,
        "priority": priority,
        "links": links,
    }


def _merge_template(current, patch, actor_id):
    allowed = {"title", "description_md", "project_id", "section_id", "priority", "links"}
    if not isinstance(patch, dict) or not patch or set(patch) - allowed:
        fail(422, "VALIDATION_ERROR")
    merged = {
        "title": current["title"],
        "description_md": current.get("description_md"),
        "project_id": current.get("project_id"),
        "section_id": current.get("section_id"),
        "priority": current["priority"],
        "links": list(current.get("links") or []),
    }
    for key, value in patch.items():
        merged[key] = value
    if "title" in patch and not name_ok(patch["title"]):
        fail(422, "VALIDATION_ERROR")
    if (
        "description_md" in patch
        and patch["description_md"] is not None
        and not text_ok(patch["description_md"])
    ):
        fail(422, "VALIDATION_ERROR")
    if "priority" in patch:
        if patch["priority"] not in PRIORITIES and patch["priority"] not in PRIORITIES.values():
            parse_priority(patch["priority"])
    if "links" in patch:
        parsed = parse_sources(patch["links"], actor_id)
        merged["links"] = [
            {"url": item["url"], **({"label": item["label"]} if item.get("label") else {})}
            for item in parsed
        ]
    if "section_id" not in patch and merged["project_id"] != current.get("project_id"):
        merged["section_id"] = None
    if merged["project_id"] is None:
        if patch.get("section_id") is not None:
            fail(422, "VALIDATION_ERROR")
        merged["section_id"] = None
    return _store_template(merged)


def _check_template(conn, actor, template):
    project_id = template["project_id"]
    section_id = template["section_id"]
    if project_id is None:
        if section_id is not None:
            fail(422, "VALIDATION_ERROR")
        return
    require_project_open(conn, actor, project_id, True)
    require_section(conn, actor["workspace_id"], parse_uuid(project_id, 422), section_id)


@router.post("/tasks/{task_id}/series", status_code=201)
def post_series(task_id: str, request: Request, response: Response, body: dict):
    if not isinstance(body, dict) or set(body) != {"expected_version", "rule"}:
        fail(422, "VALIDATION_ERROR")
    if not version_ok(body.get("expected_version")):
        fail(422, "VALIDATION_ERROR")
    rule = _rule(body.get("rule"))
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor_id = user["user_id"]

        def execute():
            actor = prepare_actor(conn, actor_id, False)
            task = prepare_task(conn, actor, task_id)
            check_version(task, body["expected_version"])
            return create_series(conn, actor, task, rule)

        result = db.command(conn, actor_id, request, body, execute)
        response.headers["Location"] = "/api/v1/series/" + result["data"]["series"]["id"]
        return result


@router.get("/series/{series_id}")
def get_series(series_id: str, request: Request):
    parse_uuid(series_id)
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor = prepare_actor(conn, user["user_id"], False)
        row = load_series(conn, actor["workspace_id"], parse_uuid(series_id), True)
        current = series_dto(conn, row)
        today = local_today(current["rule"]["timezone"])
        start = date.fromisoformat(current["rule"]["start_date"])
        begin = start if start > today else today
        materialize_visible(conn, actor["workspace_id"], begin, begin + timedelta(days=30))
        fresh = load_series(conn, actor["workspace_id"], row["id"])
        return series_dto(conn, fresh)


@router.patch("/series/{series_id}")
def patch_series_route(series_id: str, request: Request, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) != {"expected_version", "effective_from", "patch"}
        or not isinstance(body.get("patch"), dict)
    ):
        fail(422, "VALIDATION_ERROR")
    patch = body["patch"]
    if (
        set(patch) - {"rule", "template"}
        or not patch
        or not version_ok(body.get("expected_version"))
    ):
        fail(422, "VALIDATION_ERROR")
    effective = _date(body.get("effective_from"), "effective_from")
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor_id = user["user_id"]

        def execute():
            actor = prepare_actor(conn, actor_id, False)
            series = load_series(conn, actor["workspace_id"], parse_uuid(series_id), True)
            if series["state"] != "active":
                fail(409, "INVALID_TRANSITION")
            check_version(series, body["expected_version"])
            revisions = conn.execute(
                "SELECT * FROM series_revision WHERE series_id=%s AND version=%s",
                (series["id"], series["version"]),
            ).fetchone()
            from axis_core.series_apply import _rule_from_row

            current = _rule_from_row(revisions)
            rule = (
                _rule(patch["rule"], current)
                if "rule" in patch
                else {
                    "frequency": current["frequency"],
                    "weekdays": current["weekdays"],
                    "month_day": current["month_day"],
                    "start_date": current["start_date"],
                    "end_date": current["end_date"],
                    "timezone": current["timezone"],
                }
            )
            template = (
                _merge_template(current["template"], patch["template"], actor_id)
                if "template" in patch
                else current["template"]
            )
            if "template" in patch:
                _check_template(conn, actor, template)
            return patch_series(conn, actor_id, series, rule, template, effective)

        return db.command(conn, actor_id, request, body, execute)


@router.post("/series/{series_id}/skip")
def post_skip(series_id: str, request: Request, body: dict):
    if not isinstance(body, dict) or set(body) - {
        "expected_version",
        "date",
        "expected_task_version",
    }:
        fail(422, "VALIDATION_ERROR")
    if not {"expected_version", "date"} <= set(body) or not version_ok(
        body.get("expected_version")
    ):
        fail(422, "VALIDATION_ERROR")
    if "expected_task_version" in body and not version_ok(body["expected_task_version"]):
        fail(422, "VALIDATION_ERROR")
    day = _date(body.get("date"))
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor_id = user["user_id"]

        def execute():
            actor = prepare_actor(conn, actor_id, False)
            series = load_series(conn, actor["workspace_id"], parse_uuid(series_id), True)
            check_version(series, body["expected_version"])
            return skip_date(conn, actor_id, series, day, body.get("expected_task_version"))

        return db.command(conn, actor_id, request, body, execute)


@router.post("/series/{series_id}/stop")
def post_stop(series_id: str, request: Request, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) != {"expected_version", "effective_from"}
        or not version_ok(body.get("expected_version"))
    ):
        fail(422, "VALIDATION_ERROR")
    effective = _date(body.get("effective_from"), "effective_from")
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor_id = user["user_id"]

        def execute():
            actor = prepare_actor(conn, actor_id, False)
            series = load_series(conn, actor["workspace_id"], parse_uuid(series_id), True)
            check_version(series, body["expected_version"])
            return stop_series(conn, actor_id, series, effective)

        return db.command(conn, actor_id, request, body, execute)
