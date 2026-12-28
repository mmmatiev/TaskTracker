"""Owner task API and internal reads with visibility filters."""

import hashlib
import hmac
import json
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Request, Response
from psycopg.types.json import Jsonb

from axis_core import cache, db
from axis_core.http import OpenDependents
from axis_core.policy import allowed
from axis_core.projects import (
    NAME_LIMIT,
    _decode_cursor,
    _encode_cursor,
    check_version,
    due_json,
    fail,
    grants_for,
    int_ok,
    like_pattern,
    name_ok,
    owner,
    page_limit,
    parse_due,
    parse_sources,
    parse_uuid,
    prepare_actor,
    record,
    text_ok,
    version_ok,
)

router = APIRouter()
STATUSES = ("planned", "working", "paused", "blocked", "review", "done", "cancelled")
OPEN = ("planned", "working", "paused", "blocked", "review")
PRIORITIES = {"P1": 1, "P2": 2, "P3": 3, "P4": 4}
PRIORITY_NAME = {1: "P1", 2: "P2", 3: "P3", 4: "P4"}
LIFECYCLES = ("active", "archived", "trash")
MOVE_TTL = 900
TASK_META = """id, workspace_id, title, status, priority, project_id, section_id, parent_id,
 assignee_id, plan_date, due_date, due_at, due_timezone, version, created_by, created_at,
 updated_at, archived_at, deleted_at,
 (SELECT active_attempt_id FROM assignment WHERE task_id=task.id) AS active_attempt_id"""


def parse_priority(value, default=None):
    if value is None and default is not None:
        return default
    if not isinstance(value, str) or value not in PRIORITIES:
        fail(422, "VALIDATION_ERROR")
    return PRIORITIES[value]


def parse_plan_date(value):
    if value is None:
        return None
    if not isinstance(value, str):
        fail(422, "VALIDATION_ERROR")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        fail(422, "VALIDATION_ERROR")
    if parsed.isoformat() != value:
        fail(422, "VALIDATION_ERROR")
    return parsed


def parse_timezone(value):
    if value is None:
        return None
    if not isinstance(value, str) or not value or "\x00" in value or len(value) > 64:
        fail(422, "VALIDATION_ERROR")
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        fail(422, "VALIDATION_ERROR")
    return value


def parse_bound(value):
    if value is None:
        return None
    if not isinstance(value, str) or "\x00" in value:
        fail(422, "VALIDATION_ERROR")
    try:
        if "T" in value:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                fail(422, "VALIDATION_ERROR")
            return parsed
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            fail(422, "VALIDATION_ERROR")
        return parsed
    except ValueError:
        fail(422, "VALIDATION_ERROR")


def available_json(row):
    if row.get("available_from_date") is not None:
        return {
            "kind": "date",
            "date": row["available_from_date"].isoformat(),
            "timezone": row["available_from_timezone"],
        }
    if row.get("available_from_at") is not None:
        return {"kind": "datetime", "at": row["available_from_at"].isoformat()}
    return None


def live_sql(lifecycle):
    if lifecycle == "archived":
        return " AND archived_at IS NOT NULL AND deleted_at IS NULL"
    if lifecycle == "trash":
        return " AND deleted_at IS NOT NULL"
    return " AND archived_at IS NULL AND deleted_at IS NULL"


def task_visible_sql(actor):
    if actor["role"] == "owner" and actor["state"] == "active":
        return "", []
    if (
        actor["role"] not in ("viewer", "executor")
        or actor["state"] != "active"
        or actor["agents_suspended"]
    ):
        return " AND false", []
    owner_id = actor["owner_id"]
    sql = """ AND NOT (task.project_id IS NULL AND task.created_by=%s)
        AND (
          (task.project_id IS NULL AND task.created_by=%s)
          OR EXISTS (
            SELECT 1 FROM access_grant g
            WHERE g.user_id=%s AND g.permission='read_task' AND g.effect='allow'
              AND (
                (g.scope_kind='task' AND g.task_id=task.id)
                OR (g.scope_kind='project' AND g.project_id=task.project_id)
              )
          )
        )
        AND NOT EXISTS (
          SELECT 1 FROM access_grant g
          WHERE g.user_id=%s AND g.permission='read_task' AND g.effect='deny'
            AND (
              (g.scope_kind='task' AND g.task_id=task.id)
              OR (g.scope_kind='project' AND task.project_id IS NOT NULL AND g.project_id=task.project_id)
            )
        )"""
    return sql, [owner_id, actor["id"], actor["id"], actor["id"]]


def can_read_task(conn, actor, row):
    if actor["role"] == "owner" and actor["state"] == "active":
        return True
    if (
        actor["role"] not in ("viewer", "executor")
        or actor["state"] != "active"
        or actor["agents_suspended"]
    ):
        return False
    if row["project_id"] is None and row["created_by"] == actor["owner_id"]:
        return False
    grants = grants_for(conn, actor["id"])
    if any(
        g["permission"] == "read_task"
        and g["effect"] == "deny"
        and (
            (g["scope"]["type"] == "task" and g["scope"]["id"] == str(row["id"]))
            or (
                g["scope"]["type"] == "project"
                and row["project_id"] is not None
                and g["scope"]["id"] == str(row["project_id"])
            )
        )
        for g in grants
    ):
        return False
    if row["project_id"] is None and row["created_by"] == actor["id"]:
        return True
    return allowed(
        grants,
        "read_task",
        workspace_id=str(actor["workspace_id"]),
        project_id=str(row["project_id"]) if row["project_id"] else None,
        task_id=str(row["id"]),
        personal=row["project_id"] is None,
        role=actor["role"],
    )


def load_task(conn, actor, task_id, lock=False, hidden=True):
    task_id = parse_uuid(task_id)
    row = conn.execute(
        "SELECT * FROM task WHERE workspace_id=%s AND id=%s" + (" FOR UPDATE" if lock else ""),
        (actor["workspace_id"], task_id),
    ).fetchone()
    if not row or (hidden and not can_read_task(conn, actor, row)):
        fail(404, "NOT_FOUND")
    return row


def require_live(row):
    if row["deleted_at"] is not None or row["archived_at"] is not None:
        fail(409, "INVALID_TRANSITION")


def is_live(row):
    return row["deleted_at"] is None and row["archived_at"] is None


def membership_parents(old_parent_id, new_parent_id):
    if old_parent_id == new_parent_id:
        return []
    parents = []
    if old_parent_id is not None:
        parents.append(old_parent_id)
    if new_parent_id is not None:
        parents.append(new_parent_id)
    return parents


def archive_targets(tree):
    return [item for item in tree if is_live(item)]


def trash_targets(tree):
    return [item for item in tree if item["deleted_at"] is None]


def restore_ready(row, parent):
    if is_live(row):
        return False
    if row["parent_id"] is None:
        return True
    return parent is not None and is_live(parent)


def version_entry(row):
    return dict(resource_type="task", id=str(row["id"]), version=row["version"])


def bump_membership(conn, actor_id, parent_id, child_id):
    if parent_id is None:
        return None
    locked = conn.execute("SELECT id FROM task WHERE id=%s FOR UPDATE", (parent_id,)).fetchone()
    if not locked:
        fail(404, "NOT_FOUND")
    bumped = bump_task(conn, parent_id)
    write_history(conn, actor_id, bumped, "task.child", {"child_id": str(child_id)})
    return bumped


def require_project_open(conn, actor, project_id, lock=False):
    if project_id is None:
        return None
    project_id = parse_uuid(project_id, 422)
    row = conn.execute(
        "SELECT * FROM project WHERE workspace_id=%s AND id=%s" + (" FOR UPDATE" if lock else ""),
        (actor["workspace_id"], project_id),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    if row["status"] == "archived":
        fail(409, "INVALID_TRANSITION")
    return row


def require_section(conn, wid, project_id, section_id):
    if section_id is None:
        return None
    if project_id is None:
        fail(422, "VALIDATION_ERROR")
    section_id = parse_uuid(section_id, 422)
    row = conn.execute(
        """SELECT * FROM project_section WHERE workspace_id=%s AND project_id=%s AND id=%s
           AND archived_at IS NULL""",
        (wid, project_id, section_id),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    return row


def current_links(conn, task_id):
    rows = conn.execute(
        """SELECT url, label, source_kind, author_id, source_id, source_revision
           FROM task_link WHERE task_id=%s AND retired_at IS NULL ORDER BY created_at, id""",
        (task_id,),
    ).fetchall()
    result = []
    for row in rows:
        item = {
            "url": row["url"],
            "source_kind": row["source_kind"],
            "author_id": str(row["author_id"]),
            "source_id": str(row["source_id"]) if row["source_id"] else None,
            "revision": row["source_revision"],
        }
        if row["label"] is not None:
            item["label"] = row["label"]
        result.append(item)
    return result


def replace_links(conn, wid, task_id, author_id, links):
    conn.execute(
        "UPDATE task_link SET retired_at=now() WHERE task_id=%s AND retired_at IS NULL",
        (task_id,),
    )
    for item in links:
        conn.execute(
            """INSERT INTO task_link(id,workspace_id,task_id,author_id,url,label,source_kind,
               source_id,source_revision) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                uuid.uuid4(),
                wid,
                task_id,
                author_id,
                item["url"],
                item.get("label"),
                item["source_kind"],
                item.get("source_id"),
                item.get("revision"),
            ),
        )


def children_progress(conn, task_id, actor=None):
    visible, args = task_visible_sql(actor) if actor else ("", [])
    row = conn.execute(
        f"""SELECT count(*) AS total, count(*) FILTER (WHERE status='done') AS done
           FROM task WHERE parent_id=%s AND deleted_at IS NULL AND archived_at IS NULL{visible}""",
        (task_id, *args),
    ).fetchone()
    return {"done": row["done"], "total": row["total"]}


def summary_dto(row):
    return {
        "id": str(row["id"]),
        "title": row["title"],
        "status": row["status"],
        "priority": PRIORITY_NAME[row["priority"]],
        "project_id": str(row["project_id"]) if row["project_id"] else None,
        "section_id": str(row["section_id"]) if row["section_id"] else None,
        "parent_id": str(row["parent_id"]) if row["parent_id"] else None,
        "assignee_id": str(row["assignee_id"]) if row["assignee_id"] else None,
        "plan_date": row["plan_date"].isoformat() if row["plan_date"] else None,
        "due": due_json(row),
        "version": row["version"],
        "active_attempt_id": str(row["active_attempt_id"])
        if row.get("active_attempt_id")
        else None,
        "updated_at": row["updated_at"].isoformat(),
    }


def task_fields(row, links):
    data = summary_dto(row)
    data.update(
        {
            "description_md": row["description_md"],
            "blocked_reason": row["blocked_reason"],
            "completed_at": row["completed_at"].isoformat() if row["completed_at"] else None,
            "available_from": available_json(row),
            "links": links,
            "series_id": str(row["series_id"]) if row.get("series_id") else None,
            "series_local_date": (
                row["series_local_date"].isoformat() if row.get("series_local_date") else None
            ),
            "archived_at": row["archived_at"].isoformat() if row["archived_at"] else None,
            "trashed_at": row["deleted_at"].isoformat() if row["deleted_at"] else None,
            "created_by": str(row["created_by"]),
            "created_at": row["created_at"].isoformat(),
            "plan_interval": None,
        }
    )
    return data


def task_dto(conn, row, include=None):
    from axis_core.calendar import attach_plan

    from axis_core.assignments import active_attempt_id, load_assignment, assignment_dto

    data = task_fields(row, current_links(conn, row["id"]))
    current = active_attempt_id(conn, row["id"])
    data["active_attempt_id"] = str(current) if current else None
    attach_plan(conn, data, row["workspace_id"], row["id"])
    data["children_progress"] = children_progress(conn, row["id"])
    wanted = set()
    if include:
        wanted = {part.strip() for part in include.split(",") if part.strip()}
        if wanted - {"checklist", "assignment"}:
            fail(422, "VALIDATION_ERROR")
    if "checklist" in wanted:
        items = conn.execute(
            """SELECT * FROM checklist_item WHERE task_id=%s ORDER BY sort_order, id LIMIT 100""",
            (row["id"],),
        ).fetchall()
        data["checklist"] = [checklist_dto(item) for item in items]
    if "assignment" in wanted:
        assignment = load_assignment(conn, row["workspace_id"], row["id"])
        data["assignment"] = assignment_dto(assignment) if assignment else None
    return data


def cached_task(conn, actor, row, include=None):
    key = cache.task_key(row["workspace_id"], row["id"], row["version"])
    cached = cache.get_json(key)
    if (
        isinstance(cached, dict)
        and cached.get("id") == str(row["id"])
        and cached.get("version") == row["version"]
        and cached.get("title") == row["title"]
        and cached.get("status") == row["status"]
    ):
        data = dict(cached)
    else:
        full = conn.execute(
            "SELECT * FROM task WHERE id=%s AND version=%s", (row["id"], row["version"])
        ).fetchone()
        if not full:
            fail(404, "NOT_FOUND")
        data = task_fields(full, current_links(conn, full["id"]))
        cache.set_json(key, data, cache.TASK_TTL)
        data = dict(data)
    data["children_progress"] = children_progress(conn, row["id"], actor)
    redact_parents(conn, actor, [data])
    if actor["role"] == "owner":
        from axis_core.calendar import attach_plan
        from axis_core.assignments import active_attempt_id

        current = active_attempt_id(conn, row["id"])
        data["active_attempt_id"] = str(current) if current else None
        attach_plan(conn, data, row["workspace_id"], row["id"])
    if include:
        extra = task_dto(conn, row, include)
        if "checklist" in extra:
            data["checklist"] = extra["checklist"]
        if "assignment" in extra:
            data["assignment"] = extra["assignment"]
    return data


def checklist_dto(row):
    return {
        "id": str(row["id"]),
        "task_id": str(row["task_id"]),
        "text": row["title"],
        "checked": row["checked"],
        "position": row["sort_order"],
        "checked_by": str(row["checked_by"]) if row["checked_by"] else None,
        "checked_at": row["checked_at"].isoformat() if row["checked_at"] else None,
    }


def comment_dto(row):
    return {
        "id": str(row["id"]),
        "task_id": str(row["task_id"]),
        "author_id": str(row["author_id"]),
        "created_at": row["created_at"].isoformat(),
        "body_md": row["body_md"],
        "links": row["links"] if isinstance(row["links"], list) else [],
    }


def history_dto(row):
    return {
        "id": str(row["id"]),
        "kind": row["action"],
        "actor": {
            "type": row["actor_type"],
            "id": str(row["actor_id"]) if row["actor_id"] else None,
        },
        "at": row["occurred_at"].isoformat(),
        "operation_id": str(row["operation_id"]) if row["operation_id"] else None,
        "task_id": str(row["task_id"]) if row["task_id"] else None,
        "task_version": row["task_version"],
        "attempt_id": str(row["attempt_id"]) if row["attempt_id"] else None,
        "decision_id": str(row["decision_id"]) if row["decision_id"] else None,
        "result_version_id": str(row["result_version_id"]) if row["result_version_id"] else None,
        "data": row["data"] if isinstance(row["data"], dict) else {},
    }


def write_history(conn, actor_id, task, action, data=None):
    conn.execute(
        """INSERT INTO history_event(workspace_id,entity_kind,entity_id,action,actor_type,actor_id,
           task_id,task_version,operation_id,data,attempt_id,decision_id,result_version_id)
           VALUES(%s,'task',%s,%s,'user',%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            task["workspace_id"],
            task["id"],
            action,
            actor_id,
            task["id"],
            task["version"],
            db.operation_id.get(),
            Jsonb(data or {}),
            (data or {}).get("attempt_id"),
            (data or {}).get("decision_id"),
            (data or {}).get("result_version_id"),
        ),
    )
    record(conn, actor_id, action, task["id"], "task", task["version"])


def bump_task(conn, task_id, **fields):
    sets = ["version=version+1", "updated_at=now()"]
    args = []
    for key, value in fields.items():
        sets.append(f"{key}=%s")
        args.append(value)
    args.append(task_id)
    updated = conn.execute(
        f"UPDATE task SET {', '.join(sets)} WHERE id=%s RETURNING *", args
    ).fetchone()
    if updated["series_id"] and "plan_date" in fields:
        from axis_core.series_apply import note_plan_override

        note_plan_override(conn, updated)
    return updated


def next_order(conn, wid, parent_id):
    row = conn.execute(
        """SELECT coalesce(max(sort_order),0) AS n FROM task
           WHERE workspace_id=%s AND parent_id IS NOT DISTINCT FROM %s""",
        (wid, parent_id),
    ).fetchone()
    position = row["n"] + 1
    if not int_ok(position):
        fail(422, "VALIDATION_ERROR")
    return position


def subtree(conn, wid, root_id, lock=False):
    ids = [
        row["id"]
        for row in conn.execute(
            """WITH RECURSIVE tree AS (
                 SELECT id FROM task WHERE workspace_id=%s AND id=%s
                 UNION ALL
                 SELECT t.id FROM task t JOIN tree ON t.parent_id=tree.id AND t.workspace_id=%s
               ) SELECT id FROM tree ORDER BY id""",
            (wid, root_id, wid),
        ).fetchall()
    ]
    if not ids:
        return []
    return conn.execute(
        "SELECT * FROM task WHERE workspace_id=%s AND id = ANY(%s) ORDER BY id"
        + (" FOR UPDATE" if lock else ""),
        (wid, ids),
    ).fetchall()


def project_cards(conn, actor, rows):
    from axis_core.projects import project_dto

    if not rows:
        return []
    visible, args = task_visible_sql(actor)
    counts = conn.execute(
        f"""SELECT project_id, count(*) AS total,
                   count(*) FILTER (WHERE status='done') AS done,
                   count(*) FILTER (WHERE status NOT IN ('done','cancelled')) AS open
            FROM task WHERE workspace_id=%s AND project_id=ANY(%s)
              AND deleted_at IS NULL AND archived_at IS NULL{visible}
            GROUP BY project_id""",
        (actor["workspace_id"], [row["id"] for row in rows], *args),
    ).fetchall()
    by_id = {row.pop("project_id"): row for row in counts}
    cards = []
    for row in rows:
        card = project_dto(row)
        if row["id"] in by_id:
            card["task_counts"] = by_id[row["id"]]
        cards.append(card)
    return cards


def project_task_counts(conn, actor, project_id):
    visible, vis_args = task_visible_sql(actor)
    row = conn.execute(
        f"""SELECT count(*) AS total,
                   count(*) FILTER (WHERE status='done') AS done,
                   count(*) FILTER (WHERE status NOT IN ('done','cancelled')) AS open
            FROM task WHERE workspace_id=%s AND project_id=%s
              AND deleted_at IS NULL AND archived_at IS NULL{visible}""",
        (actor["workspace_id"], parse_uuid(project_id), *vis_args),
    ).fetchone()
    return {"total": row["total"], "done": row["done"], "open": row["open"]}


def project_active_tasks(conn, actor, project_id, limit=100):
    visible, vis_args = task_visible_sql(actor)
    rows = conn.execute(
        f"""SELECT {TASK_META} FROM task
            WHERE workspace_id=%s AND project_id=%s AND deleted_at IS NULL AND archived_at IS NULL
              AND status NOT IN ('done','cancelled'){visible}
            ORDER BY created_at, id LIMIT %s""",
        (actor["workspace_id"], parse_uuid(project_id), *vis_args, limit),
    ).fetchall()
    return [summary_dto(row) for row in rows]


def move_section_tasks(conn, actor_id, wid, project_id, section_id, target, expected):
    rows = conn.execute(
        """SELECT id, version FROM task
           WHERE workspace_id=%s AND project_id=%s AND section_id=%s AND deleted_at IS NULL
           ORDER BY id FOR UPDATE""",
        (wid, project_id, section_id),
    ).fetchall()
    if len(rows) > 100:
        fail(422, "VALIDATION_ERROR")
    wanted = {str(item["id"]): item["version"] for item in expected}
    actual = {str(row["id"]): row["version"] for row in rows}
    if wanted != actual:
        fail(409, "VERSION_CONFLICT")
    dest = parse_uuid(target, 422) if target is not None else None
    versions = []
    for row in rows:
        updated = bump_task(conn, row["id"], section_id=dest)
        write_history(
            conn,
            actor_id,
            updated,
            "task.move",
            {"section_id": str(dest) if dest else None},
        )
        versions.append(
            dict(resource_type="task", id=str(updated["id"]), version=updated["version"])
        )
    return {"count": len(rows), "versions": versions}


def validate_create(body):
    allowed_fields = {
        "title",
        "description_md",
        "project_id",
        "section_id",
        "parent_id",
        "expected_parent_version",
        "plan_date",
        "available_from",
        "due",
        "priority",
        "links",
    }
    if not isinstance(body, dict) or set(body) - allowed_fields or not name_ok(body.get("title")):
        fail(422, "VALIDATION_ERROR")
    if (
        "description_md" in body
        and body["description_md"] is not None
        and not text_ok(body["description_md"])
    ):
        fail(422, "VALIDATION_ERROR")
    if "priority" in body:
        parse_priority(body["priority"])
    if "plan_date" in body:
        parse_plan_date(body["plan_date"])
    if "available_from" in body:
        parse_due(body["available_from"])
    if "due" in body:
        parse_due(body["due"])
    if body.get("parent_id") is not None:
        parse_uuid(body["parent_id"], 422)
        if "expected_parent_version" not in body or not version_ok(body["expected_parent_version"]):
            fail(422, "VALIDATION_ERROR")
    elif "expected_parent_version" in body:
        fail(422, "VALIDATION_ERROR")
    for field in ("project_id", "section_id"):
        if body.get(field) is not None:
            parse_uuid(body[field], 422)


def validate_patch(patch):
    allowed_fields = {
        "title",
        "description_md",
        "priority",
        "due",
        "available_from",
        "plan_date",
        "links",
    }
    if not isinstance(patch, dict) or not patch or set(patch) - allowed_fields:
        fail(422, "VALIDATION_ERROR")
    if "title" in patch and not name_ok(patch["title"]):
        fail(422, "VALIDATION_ERROR")
    if (
        "description_md" in patch
        and patch["description_md"] is not None
        and not text_ok(patch["description_md"])
    ):
        fail(422, "VALIDATION_ERROR")
    if "priority" in patch:
        parse_priority(patch["priority"])
    if "plan_date" in patch:
        parse_plan_date(patch["plan_date"])
    if "available_from" in patch:
        parse_due(patch["available_from"])
    if "due" in patch:
        parse_due(patch["due"])


def list_filters(
    project_id,
    section_id,
    parent_id,
    assignee_id,
    status,
    q,
    due_from,
    due_until,
    lifecycle,
    priority,
    day=None,
    timezone_name=None,
):
    if lifecycle is None:
        lifecycle = "active"
    if lifecycle not in LIFECYCLES:
        fail(422, "VALIDATION_ERROR")
    if status is not None and status not in STATUSES:
        fail(422, "VALIDATION_ERROR")
    if q is not None and (not isinstance(q, str) or "\x00" in q or len(q) > NAME_LIMIT):
        fail(422, "VALIDATION_ERROR")
    if priority is not None:
        parse_priority(priority)
    if project_id not in (None, "inbox"):
        parse_uuid(project_id, 422)
    if section_id is not None:
        parse_uuid(section_id, 422)
    if parent_id not in (None, "root"):
        parse_uuid(parent_id, 422)
    if assignee_id is not None:
        parse_uuid(assignee_id, 422)
    parse_bound(due_from)
    parse_bound(due_until)
    if day is not None:
        parse_plan_date(day)
        parse_timezone(timezone_name or "UTC")
    elif timezone_name is not None:
        parse_timezone(timezone_name)
    return lifecycle


def apply_task_filters(sql, args, filters):
    project_id = filters.get("project_id")
    if project_id == "inbox":
        sql += " AND task.project_id IS NULL"
    elif project_id is not None:
        sql += " AND task.project_id=%s"
        args.append(parse_uuid(project_id, 422))
    if filters.get("section_id") is not None:
        sql += " AND task.section_id=%s"
        args.append(parse_uuid(filters["section_id"], 422))
    parent_id = filters.get("parent_id")
    if parent_id == "root":
        sql += " AND task.parent_id IS NULL"
    elif parent_id is not None:
        sql += " AND task.parent_id=%s"
        args.append(parse_uuid(parent_id, 422))
    if filters.get("assignee_id") is not None:
        sql += " AND task.assignee_id=%s"
        args.append(parse_uuid(filters["assignee_id"], 422))
    if filters.get("status") is not None:
        sql += " AND task.status=%s"
        args.append(filters["status"])
    if filters.get("priority") is not None:
        sql += " AND task.priority=%s"
        args.append(parse_priority(filters["priority"]))
    if filters.get("q"):
        sql += " AND (task.title ILIKE %s ESCAPE '\\' OR coalesce(task.description_md,'') ILIKE %s ESCAPE '\\')"
        pattern = like_pattern(filters["q"])
        args.extend((pattern, pattern))
    due_from = parse_bound(filters.get("due_from"))
    due_until = parse_bound(filters.get("due_until"))
    if due_from is not None:
        if isinstance(due_from, datetime):
            sql += " AND ((task.due_at IS NOT NULL AND task.due_at>=%s) OR (task.due_date IS NOT NULL AND task.due_date>=%s))"
            args.extend((due_from, due_from.date()))
        else:
            sql += " AND ((task.due_date IS NOT NULL AND task.due_date>=%s) OR (task.due_at IS NOT NULL AND task.due_at>=%s))"
            args.extend((due_from, datetime.combine(due_from, datetime.min.time(), timezone.utc)))
    if due_until is not None:
        if isinstance(due_until, datetime):
            sql += " AND ((task.due_at IS NOT NULL AND task.due_at<%s) OR (task.due_date IS NOT NULL AND task.due_date<%s))"
            args.extend((due_until, due_until.date()))
        else:
            sql += " AND ((task.due_date IS NOT NULL AND task.due_date<%s) OR (task.due_at IS NOT NULL AND task.due_at<%s))"
            args.extend((due_until, datetime.combine(due_until, datetime.min.time(), timezone.utc)))
    day = parse_plan_date(filters.get("day")) if filters.get("day") else None
    if day is not None:
        zone = parse_timezone(filters.get("timezone") or "UTC")
        today = datetime.now(timezone.utc).astimezone(ZoneInfo(zone)).date()
        due_day = "coalesce(task.due_date, (task.due_at AT TIME ZONE %s)::date)"
        sql += f" AND (task.plan_date = %s OR {due_day} = %s"
        args.extend((day, zone, day))
        if day == today:
            sql += f" OR (task.status NOT IN ('done','cancelled') AND (task.plan_date < %s OR {due_day} < %s))"
            args.extend((today, zone, today))
        sql += ")"
    return sql, args


def redact_parents(conn, actor, items):
    if actor["role"] == "owner":
        return items
    parents = {uuid.UUID(item["parent_id"]) for item in items if item["parent_id"]}
    if parents:
        visible, args = task_visible_sql(actor)
        allowed_ids = {
            str(r["id"])
            for r in conn.execute(
                f"SELECT id FROM task WHERE workspace_id=%s AND id=ANY(%s){visible}",
                (actor["workspace_id"], list(parents), *args),
            )
        }
        for item in items:
            if item["parent_id"] not in allowed_ids:
                item["parent_id"] = None
    return items


def read_task(conn, actor_id, task_id, include=None):
    actor = prepare_actor(conn, actor_id, True)
    row = load_task(conn, actor, task_id)
    return cached_task(conn, actor, row, include)


def list_tasks(
    conn,
    actor_id,
    limit=20,
    cursor=None,
    project_id=None,
    section_id=None,
    parent_id=None,
    assignee_id=None,
    status=None,
    q=None,
    due_from=None,
    due_until=None,
    lifecycle="active",
    priority=None,
    secret="",
    day=None,
    timezone_name=None,
):
    page_limit(limit)
    lifecycle = list_filters(
        project_id,
        section_id,
        parent_id,
        assignee_id,
        status,
        q,
        due_from,
        due_until,
        lifecycle,
        priority,
        day,
        timezone_name,
    )
    if day is not None and timezone_name is None:
        timezone_name = "UTC"
    actor = prepare_actor(conn, actor_id, True)
    secret = secret or str(actor["id"])
    wid = actor["workspace_id"]
    snapshot = conn.execute(
        "SELECT access_revision, clock_timestamp() AS now FROM workspace WHERE id=%s", (wid,)
    ).fetchone()
    keys = {
        "actor",
        "after_created",
        "after_id",
        "as_of",
        "assignee_id",
        "day",
        "due_from",
        "due_until",
        "lifecycle",
        "parent_id",
        "priority",
        "project_id",
        "q",
        "revision",
        "section_id",
        "status",
        "timezone",
        "workspace",
    }
    filters = {
        "project_id": project_id,
        "section_id": section_id,
        "parent_id": parent_id,
        "assignee_id": assignee_id,
        "status": status,
        "q": q,
        "due_from": due_from,
        "due_until": due_until,
        "lifecycle": lifecycle,
        "priority": priority,
        "day": day,
        "timezone": timezone_name if day is not None else None,
    }
    if cursor:
        payload = _decode_cursor(cursor, secret, keys)
        if (
            payload["revision"] != snapshot["access_revision"]
            or payload["workspace"] != str(wid)
            or payload["actor"] != str(actor["id"])
            or any(payload[key] != filters[key] for key in filters)
        ):
            fail(422, "INVALID_CURSOR")
        as_of, after_created, after_id = (
            payload["as_of"],
            payload["after_created"],
            payload["after_id"],
        )
    else:
        as_of, after_created, after_id = snapshot["now"].isoformat(), None, None
    visible, vis_args = task_visible_sql(actor)
    args = [wid, as_of, *vis_args]
    sql = f"SELECT {TASK_META} FROM task WHERE workspace_id=%s AND created_at<=%s{live_sql(lifecycle)}{visible}"
    sql, args = apply_task_filters(sql, args, filters)
    if after_id:
        sql += " AND (created_at, id) > (%s, %s)"
        args.extend((after_created, after_id))
    rows = conn.execute(sql + " ORDER BY created_at, id LIMIT %s", (*args, limit + 1)).fetchall()
    truncated = len(rows) > limit
    next_cursor = (
        _encode_cursor(
            {
                "actor": str(actor["id"]),
                "after_created": rows[limit - 1]["created_at"].isoformat(),
                "after_id": str(rows[limit - 1]["id"]),
                "as_of": as_of,
                "revision": snapshot["access_revision"],
                "workspace": str(wid),
                **filters,
            },
            secret,
        )
        if truncated
        else None
    )
    return {
        "items": redact_parents(conn, actor, [summary_dto(row) for row in rows[:limit]]),
        "next_cursor": next_cursor,
        "truncated": truncated,
        "as_of": as_of,
    }


def page_children(conn, actor, task_id, kind, limit, cursor, secret, extra=None, *, as_of=None):
    page_limit(limit)
    row = load_task(conn, actor, task_id)
    wid = actor["workspace_id"]
    snapshot = conn.execute(
        "SELECT access_revision, clock_timestamp() AS now FROM workspace WHERE id=%s", (wid,)
    ).fetchone()
    keys = {"actor", "after", "after_id", "as_of", "kind", "revision", "task", "workspace"}
    if extra:
        keys |= set(extra)
    if cursor:
        payload = _decode_cursor(cursor, secret, keys)
        if (
            payload["revision"] != snapshot["access_revision"]
            or payload["task"] != str(row["id"])
            or payload["workspace"] != str(wid)
            or payload["actor"] != str(actor["id"])
            or payload["kind"] != kind
            or (extra and any(payload[key] != extra[key] for key in extra))
        ):
            fail(422, "INVALID_CURSOR")
        as_of, after, after_id = payload["as_of"], payload["after"], payload["after_id"]
    else:
        as_of, after, after_id = as_of or snapshot["now"].isoformat(), None, None
    if kind == "checklist":
        sql = """SELECT * FROM checklist_item WHERE workspace_id=%s AND task_id=%s AND created_at<=%s"""
        args = [wid, row["id"], as_of]
        order = " ORDER BY sort_order, id"
        if after_id:
            sql += " AND (sort_order, id) > (%s, %s)"
            args.extend((after, after_id))
        mapper = checklist_dto

        def after_value(item):
            return item["sort_order"]
    elif kind == "comments":
        sql = (
            """SELECT * FROM task_comment WHERE workspace_id=%s AND task_id=%s AND created_at<=%s"""
        )
        args = [wid, row["id"], as_of]
        order = " ORDER BY created_at, id"
        if after_id:
            sql += " AND (created_at, id) > (%s, %s)"
            args.extend((after, after_id))
        mapper = comment_dto

        def after_value(item):
            return item["created_at"].isoformat()
    else:
        sql = """SELECT * FROM history_event WHERE workspace_id=%s AND task_id=%s AND occurred_at<=%s"""
        args = [wid, row["id"], as_of]
        if extra and extra.get("kind_filter"):
            sql += " AND action=%s"
            args.append(extra["kind_filter"])
        order = " ORDER BY occurred_at DESC, id DESC"
        if after_id:
            sql += " AND (occurred_at, id) < (%s, %s)"
            args.extend((after, after_id))
        mapper = history_dto

        def after_value(item):
            return item["occurred_at"].isoformat()

    rows = conn.execute(sql + order + " LIMIT %s", (*args, limit + 1)).fetchall()
    truncated = len(rows) > limit
    next_cursor = None
    if truncated:
        last = rows[limit - 1]
        payload = {
            "actor": str(actor["id"]),
            "after": after_value(last),
            "after_id": str(last["id"]),
            "as_of": as_of,
            "kind": kind,
            "revision": snapshot["access_revision"],
            "task": str(row["id"]),
            "workspace": str(wid),
        }
        if extra:
            payload.update(extra)
        next_cursor = _encode_cursor(payload, secret)
    return {
        "items": [mapper(item) for item in rows[:limit]],
        "next_cursor": next_cursor,
        "truncated": truncated,
        "as_of": as_of,
    }


def search_items(
    conn,
    actor_id,
    q,
    types=None,
    project_id=None,
    assignee_id=None,
    status=None,
    due_from=None,
    due_until=None,
    limit=20,
    cursor=None,
    secret="",
):
    page_limit(limit)
    if not isinstance(q, str) or not q.strip() or "\x00" in q or len(q) > NAME_LIMIT:
        fail(422, "VALIDATION_ERROR")
    wanted = ["task", "project"]
    if types is not None:
        if not isinstance(types, str):
            fail(422, "VALIDATION_ERROR")
        wanted = [part.strip() for part in types.split(",") if part.strip()]
        if not wanted or set(wanted) - {"task", "project"}:
            fail(422, "VALIDATION_ERROR")
    if status is not None and status not in STATUSES:
        fail(422, "VALIDATION_ERROR")
    if project_id is not None:
        parse_uuid(project_id, 422)
    if assignee_id is not None:
        parse_uuid(assignee_id, 422)
    parse_bound(due_from)
    parse_bound(due_until)
    actor = prepare_actor(conn, actor_id, True)
    secret = secret or str(actor["id"])
    wid = actor["workspace_id"]
    snapshot = conn.execute(
        "SELECT access_revision, clock_timestamp() AS now FROM workspace WHERE id=%s", (wid,)
    ).fetchone()
    keys = {
        "actor",
        "after_id",
        "after_type",
        "as_of",
        "assignee_id",
        "due_from",
        "due_until",
        "project_id",
        "q",
        "revision",
        "status",
        "types",
        "workspace",
    }
    filters = {
        "assignee_id": assignee_id,
        "due_from": due_from,
        "due_until": due_until,
        "project_id": project_id,
        "q": q,
        "status": status,
        "types": ",".join(wanted),
    }
    if cursor:
        payload = _decode_cursor(cursor, secret, keys)
        if (
            payload["revision"] != snapshot["access_revision"]
            or payload["workspace"] != str(wid)
            or payload["actor"] != str(actor["id"])
            or any(payload[key] != filters[key] for key in filters)
        ):
            fail(422, "INVALID_CURSOR")
        as_of, after_type, after_id = payload["as_of"], payload["after_type"], payload["after_id"]
    else:
        as_of, after_type, after_id = snapshot["now"].isoformat(), None, None
    items = []
    pattern = like_pattern(q)
    if "project" in wanted and after_type != "task":
        from axis_core.projects import project_visible_sql

        visible, vis_args = project_visible_sql(actor)
        sql = f"""SELECT * FROM project WHERE workspace_id=%s AND created_at<=%s
            AND (name ILIKE %s OR coalesce(goal,'') ILIKE %s
                 OR coalesce(description_md,'') ILIKE %s){visible}"""
        args = [wid, as_of, pattern, pattern, pattern, *vis_args]
        if project_id:
            sql += " AND id=%s"
            args.append(project_id)
        if after_id:
            sql += " AND id>%s"
            args.append(after_id)
        rows = conn.execute(sql + " ORDER BY id LIMIT %s", (*args, limit + 1)).fetchall()
        items.extend(
            {"type": "project", "project": card} for card in project_cards(conn, actor, rows)
        )
    if "task" in wanted and len(items) <= limit:
        visible, vis_args = task_visible_sql(actor)
        sql = f"""SELECT {TASK_META} FROM task WHERE workspace_id=%s AND created_at<=%s
                  AND deleted_at IS NULL AND archived_at IS NULL{visible}"""
        sql, args = apply_task_filters(sql, [wid, as_of, *vis_args], filters)
        if after_type == "task":
            sql += " AND id>%s"
            args.append(after_id)
        rows = conn.execute(
            sql + " ORDER BY id LIMIT %s", (*args, limit + 1 - len(items))
        ).fetchall()
        for item in redact_parents(conn, actor, [summary_dto(row) for row in rows]):
            items.append({"type": "task", "task": item})
    truncated = len(items) > limit
    page = items[:limit]
    next_cursor = (
        _encode_cursor(
            {
                "actor": str(actor["id"]),
                "after_id": page[-1][page[-1]["type"]]["id"],
                "after_type": page[-1]["type"],
                "as_of": as_of,
                "revision": snapshot["access_revision"],
                "workspace": str(wid),
                **filters,
            },
            secret,
        )
        if truncated
        else None
    )
    return {"items": page, "next_cursor": next_cursor, "truncated": truncated, "as_of": as_of}


def tree_digest(affected):
    # Keep the signed preview small even for large subtrees ordered by UUID.
    return hashlib.sha256(json.dumps(affected, sort_keys=True).encode()).hexdigest()


def preview_secret(request):
    return request.cookies.get("__Host-axis_session") or ""


def encode_preview(payload, secret):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    mac = hmac.new(secret.encode(), raw, hashlib.sha256).digest()
    import base64

    return base64.urlsafe_b64encode(mac + raw).decode()


def decode_preview(token, secret):
    import base64

    try:
        if not secret or not isinstance(token, str) or len(token) > 8192:
            raise ValueError()
        data = base64.urlsafe_b64decode(token.encode())
        mac, raw = data[:32], data[32:]
        if not hmac.compare_digest(mac, hmac.new(secret.encode(), raw, hashlib.sha256).digest()):
            raise ValueError()
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError()
        return payload
    except (ValueError, TypeError, KeyError):
        fail(409, "VERSION_CONFLICT")


def collect_move(conn, actor, row, project_id, section_id, parent_id, lock=False):
    tree = subtree(conn, actor["workspace_id"], row["id"], lock)
    ids = {item["id"] for item in tree}
    parent = None
    requested_project = parse_uuid(project_id, 422) if project_id is not None else None
    if parent_id is not None:
        parent = load_task(conn, actor, parent_id, lock)
        require_live(parent)
        if parent["id"] in ids:
            fail(409, "CYCLE_DETECTED")
        if requested_project is not None and requested_project != parent["project_id"]:
            fail(422, "VALIDATION_ERROR")
        project_id = parent["project_id"]
        if section_id is None and parent["project_id"] != row["project_id"]:
            section_id = parent["section_id"]
    project = (
        require_project_open(conn, actor, project_id, lock) if project_id is not None else None
    )
    if project_id is None:
        section_id = None
        if parent_id is not None and parent["project_id"] is not None:
            fail(422, "VALIDATION_ERROR")
    require_section(conn, actor["workspace_id"], project["id"] if project else None, section_id)
    if parent is not None and parent["project_id"] != (project["id"] if project else None):
        fail(422, "VALIDATION_ERROR")
    if lock and row["parent_id"] is not None:
        load_task(conn, actor, row["parent_id"], True)
    warnings = []
    if (row["project_id"] or None) != (project["id"] if project else None):
        warnings.append({"code": "project_changed", "message": "Задача перейдёт в другой проект."})
        warnings.append(
            {
                "code": "visibility_changed",
                "message": "Проектные права будут пересчитаны для всего дерева. Индивидуальные правила сохранятся."
                if project
                else "Во входящих владельца агенты потеряют доступ к дереву.",
            }
        )
    return tree, project, section_id, parent, warnings


@router.get("/tasks")
def get_tasks(
    request: Request,
    limit: int = 20,
    cursor: str | None = None,
    project_id: str | None = None,
    section_id: str | None = None,
    parent_id: str | None = None,
    assignee_id: str | None = None,
    status: str | None = None,
    q: str | None = None,
    due_from: str | None = None,
    due_until: str | None = None,
    lifecycle: str | None = None,
    priority: str | None = None,
    day: str | None = None,
    timezone: str | None = None,
):
    with db.connection() as conn:
        user = owner(conn, request)
        if day and not cursor:
            from axis_core.series_apply import materialize_visible

            visible_day = parse_plan_date(day)
            if visible_day == date.max:
                fail(422, "VALIDATION_ERROR")
            materialize_visible(
                conn, user["workspace_id"], visible_day, visible_day + timedelta(days=1)
            )
        return list_tasks(
            conn,
            user["user_id"],
            limit,
            cursor,
            project_id,
            section_id,
            parent_id,
            assignee_id,
            status,
            q,
            due_from,
            due_until,
            lifecycle,
            priority,
            request.cookies["__Host-axis_session"],
            day,
            timezone,
        )


@router.post("/tasks", status_code=201)
def create_task(request: Request, response: Response, body: dict):
    validate_create(body)
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor_id, wid = user["user_id"], user["workspace_id"]
        links = parse_sources(body.get("links"), actor_id)

        def execute():
            actor = prepare_actor(conn, actor_id, False)
            parent = None
            project_id = body.get("project_id")
            section_id = body.get("section_id")
            if body.get("parent_id") is not None:
                parent = load_task(conn, actor, body["parent_id"], True)
                require_live(parent)
                check_version(parent, body["expected_parent_version"])
                if project_id is not None and parse_uuid(project_id, 422) != parent["project_id"]:
                    fail(422, "VALIDATION_ERROR")
                project_id = parent["project_id"]
                if section_id is None:
                    section_id = parent["section_id"]
            project = (
                require_project_open(conn, actor, project_id, True)
                if project_id is not None
                else None
            )
            if project is None:
                section_id = None
            require_section(conn, wid, project["id"] if project else None, section_id)
            due_date, due_at, due_timezone = parse_due(body.get("due"))
            avail_date, avail_at, avail_tz = parse_due(body.get("available_from"))
            tid = uuid.uuid4()
            conn.execute(
                """INSERT INTO task(id,workspace_id,title,description_md,status,priority,project_id,
                   section_id,parent_id,assignee_id,sort_order,plan_date,available_from_date,
                   available_from_at,available_from_timezone,due_date,due_at,due_timezone,created_by)
                   VALUES(%s,%s,%s,%s,'planned',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    tid,
                    wid,
                    body["title"].strip(),
                    body.get("description_md"),
                    parse_priority(body.get("priority"), 3),
                    project["id"] if project else None,
                    parse_uuid(section_id, 422) if section_id else None,
                    parent["id"] if parent else None,
                    actor_id,
                    next_order(conn, wid, parent["id"] if parent else None),
                    parse_plan_date(body.get("plan_date")),
                    avail_date,
                    avail_at,
                    avail_tz,
                    due_date,
                    due_at,
                    due_timezone,
                    actor_id,
                ),
            )
            replace_links(conn, wid, tid, actor_id, links)
            created = conn.execute("SELECT * FROM task WHERE id=%s", (tid,)).fetchone()
            write_history(conn, actor_id, created, "task.create", {"title": created["title"]})
            versions = [dict(resource_type="task", id=str(tid), version=1)]
            if parent:
                bumped = bump_membership(conn, actor_id, parent["id"], tid)
                versions.append(version_entry(bumped))
            data = task_dto(conn, created)
            data["_versions"] = versions
            return data

        result = db.command(conn, actor_id, request, body, execute)
        response.headers["Location"] = "/api/v1/tasks/" + str(result["data"]["id"])
        return result


@router.get("/tasks/{task_id}")
def get_task(task_id: str, request: Request, include: str | None = None):
    with db.connection() as conn:
        user = owner(conn, request)
        return read_task(conn, user["user_id"], task_id, include)


@router.patch("/tasks/{task_id}")
def patch_task(task_id: str, request: Request, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) != {"expected_version", "patch"}
        or not isinstance(body.get("patch"), dict)
    ):
        fail(422, "VALIDATION_ERROR")
    validate_patch(body["patch"])
    if not version_ok(body["expected_version"]):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor_id = user["user_id"]

        def execute():
            actor = prepare_actor(conn, actor_id, False)
            row = load_task(conn, actor, task_id, True)
            require_live(row)
            check_version(row, body["expected_version"])
            patch = body["patch"]
            if "plan_date" in patch:
                from axis_core.calendar import ensure_plan_released

                ensure_plan_released(conn, row)
            due_date, due_at, due_timezone = (
                parse_due(patch["due"])
                if "due" in patch
                else (row["due_date"], row["due_at"], row["due_timezone"])
            )
            avail = (
                parse_due(patch["available_from"])
                if "available_from" in patch
                else (
                    row["available_from_date"],
                    row["available_from_at"],
                    row["available_from_timezone"],
                )
            )
            updated = bump_task(
                conn,
                row["id"],
                title=patch.get("title", row["title"]).strip(),
                description_md=patch["description_md"]
                if "description_md" in patch
                else row["description_md"],
                priority=parse_priority(patch["priority"])
                if "priority" in patch
                else row["priority"],
                due_date=due_date,
                due_at=due_at,
                due_timezone=due_timezone,
                available_from_date=avail[0],
                available_from_at=avail[1],
                available_from_timezone=avail[2],
                plan_date=parse_plan_date(patch["plan_date"])
                if "plan_date" in patch
                else row["plan_date"],
            )
            if "links" in patch:
                replace_links(
                    conn,
                    actor["workspace_id"],
                    row["id"],
                    actor_id,
                    parse_sources(patch["links"], actor_id),
                )
            write_history(conn, actor_id, updated, "task.update", {"fields": sorted(patch)})
            return task_dto(conn, updated)

        return db.command(conn, actor_id, request, body, execute)


@router.post("/tasks/{task_id}/move/preview")
def preview_move(task_id: str, request: Request, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) != {"expected_version", "project_id", "section_id", "parent_id"}
        or not version_ok(body.get("expected_version"))
    ):
        fail(422, "VALIDATION_ERROR")
    for field in ("project_id", "section_id", "parent_id"):
        if body[field] is not None:
            parse_uuid(body[field], 422)
    with db.connection() as conn:
        user = owner(conn, request)
        actor = prepare_actor(conn, user["user_id"], True)
        row = load_task(conn, actor, task_id)
        require_live(row)
        check_version(row, body["expected_version"])
        tree, project, section_id, parent, warnings = collect_move(
            conn, actor, row, body["project_id"], body["section_id"], body["parent_id"]
        )
        old_parent = (
            load_task(conn, actor, row["parent_id"]) if row["parent_id"] is not None else None
        )
        snapshot = conn.execute(
            "SELECT access_revision FROM workspace WHERE id=%s", (actor["workspace_id"],)
        ).fetchone()
        expires = datetime.now(timezone.utc) + timedelta(seconds=MOVE_TTL)
        affected = [{"id": str(item["id"]), "version": item["version"]} for item in tree]
        payload = {
            "access_revision": snapshot["access_revision"],
            "tree_digest": tree_digest(affected),
            "expires_at": expires.isoformat(),
            "old_parent_id": str(old_parent["id"]) if old_parent else None,
            "old_parent_version": old_parent["version"] if old_parent else None,
            "parent_id": str(parent["id"]) if parent else None,
            "parent_version": parent["version"] if parent else None,
            "project_id": str(project["id"]) if project else None,
            "section_id": str(section_id) if section_id else None,
            "task_id": str(row["id"]),
            "version": row["version"],
        }
        return {
            "affected_tasks": affected,
            "warnings": warnings,
            "preview_token": encode_preview(payload, preview_secret(request)),
            "expires_at": payload["expires_at"],
        }


@router.post("/tasks/{task_id}/move")
def move_task(task_id: str, request: Request, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) != {"expected_version", "preview_token", "confirm"}
        or body.get("confirm") is not True
        or not version_ok(body.get("expected_version"))
        or not isinstance(body.get("preview_token"), str)
    ):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor_id = user["user_id"]

        def execute():
            actor = prepare_actor(conn, actor_id, False)
            row = load_task(conn, actor, task_id, True)
            require_live(row)
            check_version(row, body["expected_version"])
            payload = decode_preview(body["preview_token"], preview_secret(request))
            snapshot = conn.execute(
                "SELECT access_revision FROM workspace WHERE id=%s", (actor["workspace_id"],)
            ).fetchone()
            try:
                expires = datetime.fromisoformat(payload["expires_at"])
            except (KeyError, TypeError, ValueError):
                fail(409, "VERSION_CONFLICT")
            if (
                payload.get("task_id") != str(row["id"])
                or payload.get("version") != row["version"]
                or payload.get("access_revision") != snapshot["access_revision"]
                or expires <= datetime.now(timezone.utc)
            ):
                fail(409, "VERSION_CONFLICT")
            tree, project, section_id, parent, _warnings = collect_move(
                conn,
                actor,
                row,
                payload.get("project_id"),
                payload.get("section_id"),
                payload.get("parent_id"),
                True,
            )
            current = [{"id": str(item["id"]), "version": item["version"]} for item in tree]
            if tree_digest(current) != payload.get("tree_digest"):
                fail(409, "VERSION_CONFLICT")
            old_parent_id = row["parent_id"]
            new_parent_id = parent["id"] if parent else None
            shifted = membership_parents(old_parent_id, new_parent_id)
            if shifted:
                old_parent = load_task(conn, actor, old_parent_id, True) if old_parent_id else None
                if payload.get("old_parent_id") != (
                    str(old_parent_id) if old_parent_id else None
                ) or payload.get("old_parent_version") != (
                    old_parent["version"] if old_parent else None
                ):
                    fail(409, "VERSION_CONFLICT")
                if payload.get("parent_id") != (
                    str(new_parent_id) if new_parent_id else None
                ) or payload.get("parent_version") != (parent["version"] if parent else None):
                    fail(409, "VERSION_CONFLICT")
            versions = []
            new_project = project["id"] if project else None
            if new_project != row["project_id"]:
                conn.execute(
                    "UPDATE workspace SET access_revision=access_revision+1 WHERE id=%s",
                    (actor["workspace_id"],),
                )
            new_section = parse_uuid(section_id, 422) if section_id else None
            for item in tree:
                fields = {"project_id": new_project}
                if item["id"] == row["id"]:
                    fields["parent_id"] = parent["id"] if parent else None
                    fields["section_id"] = new_section
                elif item["section_id"] is not None and new_project != item["project_id"]:
                    fields["section_id"] = None
                elif new_project is None:
                    fields["section_id"] = None
                updated = bump_task(conn, item["id"], **fields)
                write_history(
                    conn,
                    actor_id,
                    updated,
                    "task.move",
                    {
                        "project_id": str(new_project) if new_project else None,
                        "parent_id": str(parent["id"])
                        if parent and item["id"] == row["id"]
                        else (str(updated["parent_id"]) if updated["parent_id"] else None),
                    },
                )
                versions.append(version_entry(updated))
            for parent_id in shifted:
                versions.append(
                    version_entry(bump_membership(conn, actor_id, parent_id, row["id"]))
                )
            moved = conn.execute("SELECT * FROM task WHERE id=%s", (row["id"],)).fetchone()
            data = task_dto(conn, moved)
            data["_versions"] = versions
            return data

        return db.command(conn, actor_id, request, body, execute)


def open_children(conn, task_id):
    return conn.execute(
        """WITH RECURSIVE tree AS (
             SELECT id FROM task WHERE parent_id=%s
             UNION ALL
             SELECT t.id FROM task t JOIN tree ON t.parent_id=tree.id
           )
           SELECT task.* FROM task JOIN tree ON task.id=tree.id
           WHERE task.deleted_at IS NULL AND task.archived_at IS NULL
             AND task.status NOT IN ('done','cancelled')
           ORDER BY task.created_at, task.id""",
        (task_id,),
    ).fetchall()


@router.post("/tasks/{task_id}/lifecycle")
def lifecycle_task(task_id: str, request: Request, body: dict):
    allowed_fields = {
        "expected_version",
        "action",
        "reason",
        "active_children_policy",
        "cancel_attempt",
    }
    if (
        not isinstance(body, dict)
        or set(body) - allowed_fields
        or not {"expected_version", "action"} <= set(body)
        or body.get("action")
        not in (
            "complete",
            "reopen",
            "start",
            "pause",
            "block",
            "cancel",
            "archive",
            "restore",
            "trash",
        )
        or not version_ok(body.get("expected_version"))
    ):
        fail(422, "VALIDATION_ERROR")
    if "reason" in body and body["reason"] is not None and not text_ok(body["reason"], empty=False):
        fail(422, "VALIDATION_ERROR")
    if "active_children_policy" in body and body["active_children_policy"] not in (
        "leave_open",
        "complete_parent_only",
    ):
        fail(422, "VALIDATION_ERROR")
    if "cancel_attempt" in body and type(body["cancel_attempt"]) is not bool:
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor_id = user["user_id"]

        def execute():
            actor = prepare_actor(conn, actor_id, False)
            row = load_task(conn, actor, task_id, True)
            check_version(row, body["expected_version"])
            action = body["action"]
            if action != "restore":
                from axis_core.assignments import active_attempt_id, cancel_attempt

                live = active_attempt_id(conn, row["id"])
                if live:
                    if (
                        action not in {"trash", "cancel"}
                        or not body.get("cancel_attempt")
                        or not body.get("reason")
                    ):
                        fail(409, "ACTIVE_ATTEMPT")
                    cancel_attempt(
                        conn,
                        actor,
                        row["id"],
                        live,
                        {"expected_version": row["version"], "reason": body["reason"]},
                    )
                    row = load_task(conn, actor, task_id, True)
            if action == "restore":
                parent = (
                    load_task(conn, actor, row["parent_id"], True)
                    if row["parent_id"] is not None
                    else None
                )
                if not restore_ready(row, parent):
                    fail(409, "INVALID_TRANSITION")
                updated = bump_task(
                    conn,
                    row["id"],
                    archived_at=None,
                    deleted_at=None,
                    status="paused" if row["status"] == "working" else row["status"],
                )
                write_history(conn, actor_id, updated, "task.restore", {})
                versions = [version_entry(updated)]
                bumped = bump_membership(conn, actor_id, row["parent_id"], row["id"])
                if bumped:
                    versions.append(version_entry(bumped))
                data = task_dto(conn, updated)
                data["_versions"] = versions
                return data
            if action == "archive":
                require_live(row)
                tree = subtree(conn, actor["workspace_id"], row["id"], True)
                if conn.execute(
                    "SELECT 1 FROM assignment WHERE task_id=ANY(%s) AND active_attempt_id IS NOT NULL LIMIT 1",
                    ([item["id"] for item in tree],),
                ).fetchone():
                    fail(409, "ACTIVE_ATTEMPT")
                stamp = datetime.now(timezone.utc)
                versions = []
                updated = None
                for item in archive_targets(tree):
                    archived = bump_task(conn, item["id"], archived_at=stamp)
                    write_history(conn, actor_id, archived, "task.archive", {})
                    versions.append(version_entry(archived))
                    if item["id"] == row["id"]:
                        updated = archived
                bumped = bump_membership(conn, actor_id, row["parent_id"], row["id"])
                if bumped:
                    versions.append(version_entry(bumped))
                data = task_dto(conn, updated)
                data["_versions"] = versions
                return data
            if action == "trash":
                if row["deleted_at"] is not None:
                    fail(409, "INVALID_TRANSITION")
                if body.get("cancel_attempt") and not body.get("reason"):
                    fail(422, "VALIDATION_ERROR")
                tree = subtree(conn, actor["workspace_id"], row["id"], True)
                if conn.execute(
                    "SELECT 1 FROM assignment WHERE task_id=ANY(%s) AND active_attempt_id IS NOT NULL LIMIT 1",
                    ([item["id"] for item in tree],),
                ).fetchone():
                    fail(409, "ACTIVE_ATTEMPT")
                stamp = datetime.now(timezone.utc)
                versions = []
                updated = None
                for item in trash_targets(tree):
                    trashed = bump_task(conn, item["id"], deleted_at=stamp)
                    write_history(
                        conn, actor_id, trashed, "task.trash", {"reason": body.get("reason")}
                    )
                    versions.append(version_entry(trashed))
                    if item["id"] == row["id"]:
                        updated = trashed
                bumped = bump_membership(conn, actor_id, row["parent_id"], row["id"])
                if bumped:
                    versions.append(version_entry(bumped))
                data = task_dto(conn, updated)
                data["_versions"] = versions
                return data
            require_live(row)
            status = row["status"]
            fields = {}
            if action == "start" and status in ("planned", "paused", "blocked"):
                fields = {"status": "working", "blocked_reason": None}
                if status == "blocked" and row["assignee_id"] not in (None, actor_id):
                    from axis_core.calendar import ensure_plan_released

                    ensure_plan_released(conn, row)
                    fields["assignee_id"] = actor_id
            elif action == "pause" and status == "working":
                fields = {"status": "paused"}
            elif action == "block" and status in ("planned", "working", "paused"):
                if not body.get("reason"):
                    fail(422, "VALIDATION_ERROR")
                fields = {"status": "blocked", "blocked_reason": body["reason"]}
            elif action == "cancel" and status in OPEN:
                fields = {"status": "cancelled", "blocked_reason": None, "completed_at": None}
            elif action == "reopen" and status in ("done", "cancelled"):
                fields = {"status": "planned", "completed_at": None, "blocked_reason": None}
            elif action == "complete" and status in OPEN:
                kids = open_children(conn, row["id"])
                policy = body.get("active_children_policy")
                if kids and policy is None:
                    raise OpenDependents([summary_dto(child) for child in kids])
                if kids and policy == "leave_open":
                    return task_dto(conn, row)
                fields = {
                    "status": "done",
                    "completed_at": datetime.now(timezone.utc),
                    "blocked_reason": None,
                }
            else:
                fail(409, "INVALID_TRANSITION")
            updated = bump_task(conn, row["id"], **fields)
            write_history(conn, actor_id, updated, "task." + action, {"reason": body.get("reason")})
            return task_dto(conn, updated)

        return db.command(conn, actor_id, request, body, execute)


@router.get("/tasks/{task_id}/checklist")
def get_checklist(task_id: str, request: Request, limit: int = 20, cursor: str | None = None):
    with db.connection() as conn:
        user = owner(conn, request)
        actor = prepare_actor(conn, user["user_id"], True)
        return page_children(
            conn, actor, task_id, "checklist", limit, cursor, request.cookies["__Host-axis_session"]
        )


@router.post("/tasks/{task_id}/checklist", status_code=201)
def create_checklist(task_id: str, request: Request, response: Response, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) - {"expected_version", "text", "position"}
        or not {"expected_version", "text"} <= set(body)
        or not text_ok(body.get("text"), empty=False)
        or not version_ok(body.get("expected_version"))
    ):
        fail(422, "VALIDATION_ERROR")
    if "position" in body and not int_ok(body["position"]):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor_id, wid = user["user_id"], user["workspace_id"]

        def execute():
            actor = prepare_actor(conn, actor_id, False)
            row = load_task(conn, actor, task_id, True)
            require_live(row)
            check_version(row, body["expected_version"])
            if "position" in body:
                position = body["position"]
            else:
                current = conn.execute(
                    "SELECT coalesce(max(sort_order),0) AS n FROM checklist_item WHERE task_id=%s",
                    (row["id"],),
                ).fetchone()
                position = current["n"] + 1
            item_id = uuid.uuid4()
            if (
                not int_ok(position)
                or conn.execute(
                    "SELECT 1 FROM checklist_item WHERE task_id=%s AND sort_order=%s",
                    (row["id"], position),
                ).fetchone()
            ):
                fail(422, "VALIDATION_ERROR")
            conn.execute(
                """INSERT INTO checklist_item(id,workspace_id,task_id,title,sort_order)
                   VALUES(%s,%s,%s,%s,%s)""",
                (item_id, wid, row["id"], body["text"].strip(), position),
            )
            updated = bump_task(conn, row["id"])
            write_history(conn, actor_id, updated, "checklist.create", {"id": str(item_id)})
            item = conn.execute("SELECT * FROM checklist_item WHERE id=%s", (item_id,)).fetchone()
            data = checklist_dto(item)
            data["task_version"] = updated["version"]
            return data

        result = db.command(conn, actor_id, request, body, execute)
        response.headers["Location"] = (
            "/api/v1/tasks/" + task_id + "/checklist/" + str(result["data"]["id"])
        )
        return result


@router.patch("/tasks/{task_id}/checklist/{item_id}")
def patch_checklist(task_id: str, item_id: str, request: Request, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) - {"expected_version", "attempt_id", "patch"}
        or not {"expected_version", "patch"} <= set(body)
        or not isinstance(body.get("patch"), dict)
        or not body["patch"]
        or set(body["patch"]) - {"text", "checked", "position"}
        or not version_ok(body.get("expected_version"))
    ):
        fail(422, "VALIDATION_ERROR")
    patch = body["patch"]
    if "text" in patch and not text_ok(patch["text"], empty=False):
        fail(422, "VALIDATION_ERROR")
    if "checked" in patch and type(patch["checked"]) is not bool:
        fail(422, "VALIDATION_ERROR")
    if "position" in patch and not int_ok(patch["position"]):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor_id = user["user_id"]

        def execute():
            actor = prepare_actor(conn, actor_id, False)
            row = load_task(conn, actor, task_id, True)
            require_live(row)
            check_version(row, body["expected_version"])
            item = conn.execute(
                "SELECT * FROM checklist_item WHERE task_id=%s AND id=%s FOR UPDATE",
                (row["id"], parse_uuid(item_id)),
            ).fetchone()
            if not item:
                fail(404, "NOT_FOUND")
            checked = patch.get("checked", item["checked"])
            checked_by, checked_at = item["checked_by"], item["checked_at"]
            if "checked" in patch:
                if checked:
                    checked_by, checked_at = actor_id, datetime.now(timezone.utc)
                else:
                    checked_by, checked_at = None, None
            if "position" in patch and patch["position"] != item["sort_order"]:
                # Both positions are protected by the same locked task version.
                conn.execute(
                    "UPDATE checklist_item SET sort_order=%s WHERE task_id=%s AND sort_order=%s",
                    (item["sort_order"], row["id"], patch["position"]),
                )
            conn.execute(
                """UPDATE checklist_item SET title=%s, checked=%s, sort_order=%s,
                   checked_by=%s, checked_at=%s WHERE id=%s""",
                (
                    patch.get("text", item["title"]).strip(),
                    checked,
                    patch.get("position", item["sort_order"]),
                    checked_by,
                    checked_at,
                    item["id"],
                ),
            )
            updated = bump_task(conn, row["id"])
            write_history(conn, actor_id, updated, "checklist.update", {"id": str(item["id"])})
            fresh = conn.execute(
                "SELECT * FROM checklist_item WHERE id=%s", (item["id"],)
            ).fetchone()
            data = checklist_dto(fresh)
            data["task_version"] = updated["version"]
            return data

        return db.command(conn, actor_id, request, body, execute)


@router.delete("/tasks/{task_id}/checklist/{item_id}")
def delete_checklist(task_id: str, item_id: str, request: Request, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) != {"expected_version"}
        or not version_ok(body.get("expected_version"))
    ):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor_id = user["user_id"]

        def execute():
            actor = prepare_actor(conn, actor_id, False)
            row = load_task(conn, actor, task_id, True)
            require_live(row)
            check_version(row, body["expected_version"])
            item = conn.execute(
                "SELECT * FROM checklist_item WHERE task_id=%s AND id=%s FOR UPDATE",
                (row["id"], parse_uuid(item_id)),
            ).fetchone()
            if not item:
                fail(404, "NOT_FOUND")
            conn.execute("DELETE FROM checklist_item WHERE id=%s", (item["id"],))
            updated = bump_task(conn, row["id"])
            write_history(conn, actor_id, updated, "checklist.delete", {"id": str(item["id"])})
            return {
                "id": str(item["id"]),
                "deleted": True,
                "task_id": str(row["id"]),
                "task_version": updated["version"],
            }

        return db.command(conn, actor_id, request, body, execute)


@router.get("/tasks/{task_id}/comments")
def get_comments(task_id: str, request: Request, limit: int = 20, cursor: str | None = None):
    with db.connection() as conn:
        user = owner(conn, request)
        actor = prepare_actor(conn, user["user_id"], True)
        return page_children(
            conn, actor, task_id, "comments", limit, cursor, request.cookies["__Host-axis_session"]
        )


@router.post("/tasks/{task_id}/comments", status_code=201)
def create_comment(task_id: str, request: Request, response: Response, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) - {"expected_version", "attempt_id", "body_md", "links"}
        or not {"expected_version", "body_md"} <= set(body)
        or not text_ok(body.get("body_md"), empty=False)
        or not version_ok(body.get("expected_version"))
    ):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor_id, wid = user["user_id"], user["workspace_id"]
        links = parse_sources(body.get("links"), actor_id)

        def execute():
            actor = prepare_actor(conn, actor_id, False)
            row = load_task(conn, actor, task_id, True)
            require_live(row)
            check_version(row, body["expected_version"])
            cid = uuid.uuid4()
            conn.execute(
                """INSERT INTO task_comment(id,workspace_id,task_id,author_id,body_md,links)
                   VALUES(%s,%s,%s,%s,%s,%s)""",
                (cid, wid, row["id"], actor_id, body["body_md"], Jsonb(links)),
            )
            updated = bump_task(conn, row["id"])
            write_history(conn, actor_id, updated, "comment.create", {"id": str(cid)})
            comment = conn.execute("SELECT * FROM task_comment WHERE id=%s", (cid,)).fetchone()
            data = comment_dto(comment)
            data["task_version"] = updated["version"]
            return data

        result = db.command(conn, actor_id, request, body, execute)
        response.headers["Location"] = (
            "/api/v1/tasks/" + task_id + "/comments/" + str(result["data"]["id"])
        )
        return result


@router.get("/tasks/{task_id}/history")
def get_history(
    task_id: str,
    request: Request,
    kind: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
):
    if kind is not None and (not isinstance(kind, str) or "\x00" in kind or len(kind) > NAME_LIMIT):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request)
        actor = prepare_actor(conn, user["user_id"], True)
        return page_children(
            conn,
            actor,
            task_id,
            "history",
            limit,
            cursor,
            request.cookies["__Host-axis_session"],
            {"kind_filter": kind},
        )


@router.get("/search")
def get_search(
    request: Request,
    q: str,
    types: str | None = None,
    project_id: str | None = None,
    assignee_id: str | None = None,
    status: str | None = None,
    due_from: str | None = None,
    due_until: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
):
    with db.connection() as conn:
        user = owner(conn, request)
        return search_items(
            conn,
            user["user_id"],
            q,
            types,
            project_id,
            assignee_id,
            status,
            due_from,
            due_until,
            limit,
            cursor,
            request.cookies["__Host-axis_session"],
        )
