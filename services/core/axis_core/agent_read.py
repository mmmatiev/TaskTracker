"""MCP reads for M4: get_task, get_task_context, get_project_context, search."""

import json
from datetime import datetime, timezone

from fastapi import HTTPException

from axis_core.policy import allowed
from axis_core.projects import (
    CONTEXT_META,
    _decode_cursor,
    _encode_cursor,
    cached_context,
    can_read_project,
    fail,
    grants_for,
    load_actor,
    page_limit,
    parse_uuid,
    require_project_meta,
    version_ok,
)
from axis_core.tasks import (
    cached_task,
    can_read_task,
    page_children,
    parse_bound,
    redact_parents,
    search_items,
    summary_dto,
)

INCLUDES = ("checklist", "assignment", "attempts", "comments", "history")
PAGED = ("checklist", "attempts", "comments", "history")
PARTS = ("terms", "context", "previous_attempts", "materials")
SKIP_PARTS = ("decisions", "review_reservation", "eligible_agents")
SKIP_INCLUDE = ("decisions", "results")
HISTORY_IDS = ("child_id", "parent_id", "task_id")
HISTORY_TEXT = ("content_md", "markdown", "instructions", "body_md", "description_md")
TERMS_SUMMARY = ("id", "version", "status", "due", "active_attempt_id")


def read(conn, actor, operation, args, secret):
    actor = current_actor(conn, actor)
    args = parse_args(args)
    secret = secret if isinstance(secret, str) and secret else str(actor["id"])
    if operation == "get_task":
        return get_task(conn, actor, args, secret)
    if operation == "get_task_context":
        return get_task_context(conn, actor, args, secret)
    if operation == "get_project_context":
        return get_project_context(conn, actor, args)
    if operation == "search":
        return search(conn, actor, args, secret)
    fail(422, "VALIDATION_ERROR")


def parse_args(args):
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            fail(422, "VALIDATION_ERROR")
    if not isinstance(args, dict):
        fail(422, "VALIDATION_ERROR")
    return args


def current_actor(conn, actor):
    if not isinstance(actor, dict) or not actor.get("id"):
        fail(401, "UNAUTHENTICATED")
    fresh = load_actor(conn, actor["id"])
    conn.execute("SELECT id FROM workspace WHERE id=%s FOR SHARE", (fresh["workspace_id"],))
    fresh = load_actor(conn, actor["id"])
    if fresh["role"] == "owner" and fresh["state"] == "active":
        return fresh
    if fresh["state"] != "active" or fresh["agents_suspended"]:
        fail(403, "ACCOUNT_SUSPENDED")
    if fresh["role"] not in ("viewer", "executor"):
        fail(403, "FORBIDDEN")
    return fresh


def iso(value):
    return value.isoformat() if value is not None else None


def as_list(value):
    if value is None:
        return None
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return value
    fail(422, "VALIDATION_ERROR")


def page_args(args):
    limit = 20 if args.get("limit") is None else args.get("limit")
    page_limit(limit)
    cursor = args.get("cursor")
    if cursor is not None and not isinstance(cursor, str):
        fail(422, "VALIDATION_ERROR")
    return limit, cursor


def personal_task(actor, row):
    return row["project_id"] is None and row["created_by"] == actor["owner_id"]


def can_read_terms(conn, actor, row):
    if actor["role"] == "owner" and actor["state"] == "active":
        return True
    if actor["role"] not in ("viewer", "executor") or actor["state"] != "active":
        return False
    if actor["agents_suspended"]:
        return False
    return allowed(
        grants_for(conn, actor["id"]),
        "read_terms",
        workspace_id=str(actor["workspace_id"]),
        project_id=str(row["project_id"]) if row["project_id"] else None,
        task_id=str(row["id"]),
        personal=personal_task(actor, row),
        role=actor["role"],
    )


def load_task_row(conn, actor, task_id):
    task_id = parse_uuid(task_id)
    row = conn.execute(
        "SELECT * FROM task WHERE workspace_id=%s AND id=%s",
        (actor["workspace_id"], task_id),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    return row


def fetch_assignment(conn, workspace_id, task_id):
    return conn.execute(
        "SELECT * FROM assignment WHERE workspace_id=%s AND task_id=%s",
        (workspace_id, task_id),
    ).fetchone()


def fetch_attempt(conn, workspace_id, attempt_id):
    if not attempt_id:
        return None
    return conn.execute(
        "SELECT * FROM attempt WHERE workspace_id=%s AND id=%s",
        (workspace_id, parse_uuid(attempt_id)),
    ).fetchone()


def terms_of(row):
    if not row:
        return None
    terms = row["terms"] if isinstance(row.get("terms"), dict) else None
    return dict(terms) if terms else None


def assignment_dto(row):
    if not row:
        return None
    return {
        "id": str(row["id"]),
        "task_id": str(row["task_id"]),
        "terms": terms_of(row),
        "active_attempt_id": (
            str(row["active_attempt_id"]) if row.get("active_attempt_id") else None
        ),
        "created_at": iso(row.get("created_at")),
        "updated_at": iso(row.get("updated_at")),
    }


def attempt_dto(row):
    return {
        "id": str(row["id"]),
        "assignment_id": str(row["assignment_id"]),
        "task_id": str(row["task_id"]),
        "agent_id": str(row["agent_id"]),
        "state": row["state"],
        "sequence_no": row["sequence_no"],
        "terms": terms_of(row),
        "used_project_id": str(row["used_project_id"]) if row.get("used_project_id") else None,
        "project_context_version": row.get("project_context_version"),
        "assigned_at": iso(row.get("assigned_at")),
        "accepted_at": iso(row.get("accepted_at")),
        "started_at": iso(row.get("started_at")),
        "last_progress_at": iso(row.get("last_progress_at")),
        "ended_at": iso(row.get("ended_at")),
        "progress_percent": row.get("progress_percent"),
        "progress_md": row.get("progress_md"),
        "stop_reason": row.get("stop_reason"),
        "current_result_version_id": (
            str(row["current_result_version_id"]) if row.get("current_result_version_id") else None
        ),
    }


def show_assignment(conn, actor, task, row):
    if not row:
        return None
    data = assignment_dto(row)
    if not can_read_terms(conn, actor, task):
        data.pop("terms", None)
    return scrub_assignment(conn, actor, data)


def show_attempt(conn, actor, task, row):
    data = attempt_dto(row)
    if not can_read_terms(conn, actor, task):
        data.pop("terms", None)
    return scrub_attempt(conn, actor, data)


def source_visible(conn, actor, source):
    if not isinstance(source, dict):
        return False
    kind = source.get("source_kind") or "external_link"
    source_id = source.get("source_id")
    if kind == "external_link" or not source_id:
        return True
    if kind == "agent_result":
        return False
    try:
        source_id = parse_uuid(source_id)
    except HTTPException:
        return False
    if kind == "owner_instruction":
        if can_read_project(conn, actor, source_id):
            return True
        project = conn.execute(
            """SELECT project_id FROM project_context_revision
               WHERE workspace_id=%s AND project_id=%s""",
            (actor["workspace_id"], source_id),
        ).fetchone()
        return bool(project and can_read_project(conn, actor, project["project_id"]))
    if kind == "user_comment":
        comment = conn.execute(
            "SELECT task_id FROM task_comment WHERE workspace_id=%s AND id=%s",
            (actor["workspace_id"], source_id),
        ).fetchone()
        if not comment:
            return False
        task = conn.execute(
            "SELECT * FROM task WHERE workspace_id=%s AND id=%s",
            (actor["workspace_id"], comment["task_id"]),
        ).fetchone()
        return bool(task and can_read_task(conn, actor, task))
    return False


def filter_sources(conn, actor, sources):
    if not isinstance(sources, list):
        return []
    return [item for item in sources if source_visible(conn, actor, item)]


def scrub_terms(conn, actor, terms):
    if not isinstance(terms, dict):
        return None
    data = dict(terms)
    if "materials" in data:
        data["materials"] = filter_sources(conn, actor, data.get("materials"))
    return data


def scrub_assignment(conn, actor, data):
    if not data:
        return None
    out = dict(data)
    if "terms" in out:
        out["terms"] = scrub_terms(conn, actor, out.get("terms"))
    return out


def scrub_attempt(conn, actor, data):
    out = dict(data)
    used = out.get("used_project_id")
    if used and not can_read_project(conn, actor, used):
        out.pop("used_project_id", None)
        out.pop("project_context_version", None)
    if "terms" in out:
        out["terms"] = scrub_terms(conn, actor, out.get("terms"))
    return out


def task_visible_id(conn, actor, task_id):
    if not task_id:
        return False
    row = conn.execute(
        "SELECT * FROM task WHERE workspace_id=%s AND id=%s",
        (actor["workspace_id"], parse_uuid(task_id)),
    ).fetchone()
    return bool(row and can_read_task(conn, actor, row))


def scrub_history(conn, actor, item, task):
    data = dict(item.get("data") or {})
    for key in HISTORY_IDS:
        if data.get(key) and not task_visible_id(conn, actor, data[key]):
            data.pop(key, None)
    if data.get("project_id") and not can_read_project(conn, actor, data["project_id"]):
        data.pop("project_id", None)
    if task.get("project_id") and not can_read_project(conn, actor, task["project_id"]):
        for key in HISTORY_TEXT:
            data.pop(key, None)
    item = dict(item)
    item["data"] = data
    return item


def fill_attempt_id(conn, actor, item, card=True):
    assignment = fetch_assignment(conn, actor["workspace_id"], item["id"])
    active = assignment["active_attempt_id"] if assignment else None
    if not card:
        attempt = fetch_attempt(conn, actor["workspace_id"], active) if active else None
        if not attempt or str(attempt["agent_id"]) != str(actor["id"]) or attempt.get("ended_at"):
            active = None
    item["active_attempt_id"] = str(active) if active else None
    return item


def reduced_summary(row, active_attempt_id):
    data = summary_dto(row)
    data["active_attempt_id"] = str(active_attempt_id) if active_attempt_id else None
    return {key: data[key] for key in TERMS_SUMMARY}


def card_dto(conn, actor, row):
    data = cached_task(conn, actor, row)
    data["links"] = filter_sources(conn, actor, data.get("links"))
    fill_attempt_id(conn, actor, data, True)
    return data


def own_attempts(conn, actor, task_id):
    return conn.execute(
        """SELECT * FROM attempt WHERE workspace_id=%s AND task_id=%s AND agent_id=%s
           ORDER BY sequence_no DESC, id DESC""",
        (actor["workspace_id"], task_id, actor["id"]),
    ).fetchall()


def pick_attempt(conn, actor, task, attempt_id, card):
    if attempt_id:
        row = fetch_attempt(conn, actor["workspace_id"], attempt_id)
        if not row or str(row["task_id"]) != str(task["id"]):
            fail(404, "NOT_FOUND")
        if not card and str(row["agent_id"]) != str(actor["id"]):
            fail(404, "NOT_FOUND")
        return row
    assignment = fetch_assignment(conn, actor["workspace_id"], task["id"])
    active = (
        fetch_attempt(conn, actor["workspace_id"], assignment["active_attempt_id"])
        if assignment
        else None
    )
    if card:
        return active
    if active and str(active["agent_id"]) == str(actor["id"]) and not active.get("ended_at"):
        return active
    mine = own_attempts(conn, actor, task["id"])
    return mine[0] if mine else None


def page_attempts(conn, actor, task, limit, cursor, secret, mine_only=False):
    page_limit(limit)
    wid = actor["workspace_id"]
    snapshot = conn.execute(
        "SELECT access_revision, clock_timestamp() AS now FROM workspace WHERE id=%s", (wid,)
    ).fetchone()
    keys = {"actor", "after", "after_id", "as_of", "kind", "revision", "task", "workspace"}
    if cursor:
        payload = _decode_cursor(cursor, secret, keys)
        if (
            payload["revision"] != snapshot["access_revision"]
            or payload["task"] != str(task["id"])
            or payload["workspace"] != str(wid)
            or payload["actor"] != str(actor["id"])
            or payload["kind"] != "attempts"
        ):
            fail(422, "INVALID_CURSOR")
        as_of, after, after_id = payload["as_of"], payload["after"], payload["after_id"]
    else:
        as_of, after, after_id = snapshot["now"].isoformat(), None, None
    sql = """SELECT * FROM attempt WHERE workspace_id=%s AND task_id=%s AND assigned_at<=%s"""
    args = [wid, task["id"], as_of]
    if mine_only:
        sql += " AND agent_id=%s"
        args.append(actor["id"])
    if after_id:
        sql += " AND (sequence_no, id) > (%s, %s)"
        args.extend((after, after_id))
    rows = conn.execute(sql + " ORDER BY sequence_no, id LIMIT %s", (*args, limit + 1)).fetchall()
    truncated = len(rows) > limit
    next_cursor = None
    if truncated:
        last = rows[limit - 1]
        next_cursor = _encode_cursor(
            {
                "actor": str(actor["id"]),
                "after": last["sequence_no"],
                "after_id": str(last["id"]),
                "as_of": as_of,
                "kind": "attempts",
                "revision": snapshot["access_revision"],
                "task": str(task["id"]),
                "workspace": str(wid),
            },
            secret,
        )
    return {
        "items": [show_attempt(conn, actor, task, row) for row in rows[:limit]],
        "next_cursor": next_cursor,
        "truncated": truncated,
        "as_of": as_of,
    }


def page_section(conn, actor, task, name, limit, cursor, secret):
    if name == "attempts":
        return page_attempts(conn, actor, task, limit, cursor, secret)
    kind = "comments" if name == "comments" else name
    page = page_children(conn, actor, task["id"], kind, limit, cursor, secret)
    if name == "comments":
        page["items"] = [
            dict(item, links=filter_sources(conn, actor, item.get("links")))
            for item in page["items"]
        ]
    elif name == "history":
        page["items"] = [scrub_history(conn, actor, item, task) for item in page["items"]]
    return page


def context_block(conn, actor, task, attempt):
    accepted = bool(attempt and attempt.get("accepted_at"))
    used_id = attempt.get("used_project_id") if attempt else None
    used_ver = attempt.get("project_context_version") if attempt else None
    current_id = task["project_id"]
    current_ver = None
    if current_id:
        project = conn.execute(
            """SELECT current_context_revision FROM project
               WHERE workspace_id=%s AND id=%s""",
            (actor["workspace_id"], current_id),
        ).fetchone()
        current_ver = project["current_context_revision"] if project else None
    used_ok = (not accepted) or used_id is None or can_read_project(conn, actor, used_id)
    current_ok = current_id is None or can_read_project(conn, actor, current_id)
    if not used_ok and not current_ok:
        return None
    block = {}
    if accepted and used_ok:
        block["used_project_id"] = str(used_id) if used_id else None
        block["used_version"] = used_ver if used_id else None
    elif not accepted:
        block["used_project_id"] = None
        block["used_version"] = None
    if current_ok:
        block["project_id"] = str(current_id) if current_id else None
        block["current_version"] = current_ver if current_id else None
    if accepted and used_ok and current_ok:
        used_pair = (block["used_project_id"], block["used_version"])
        current_pair = (block["project_id"], block["current_version"])
        block["changed_since_accept"] = used_pair != current_pair
    elif not accepted and current_ok:
        block["changed_since_accept"] = None
    return block


def materials_page(conn, actor, terms, limit, cursor, secret, task_id):
    items = filter_sources(conn, actor, (terms or {}).get("materials") or [])
    page_limit(limit)
    start = 0
    as_of = datetime.now(timezone.utc).isoformat()
    keys = {"actor", "after", "kind", "task", "workspace"}
    if cursor:
        payload = _decode_cursor(cursor, secret, keys)
        if (
            payload["actor"] != str(actor["id"])
            or payload["task"] != str(task_id)
            or payload["kind"] != "materials"
            or payload["workspace"] != str(actor["workspace_id"])
        ):
            fail(422, "INVALID_CURSOR")
        start = payload["after"]
        if not isinstance(start, int) or start < 0:
            fail(422, "INVALID_CURSOR")
    page = items[start : start + limit]
    nxt = start + limit
    truncated = nxt < len(items)
    next_cursor = (
        _encode_cursor(
            {
                "actor": str(actor["id"]),
                "after": nxt,
                "kind": "materials",
                "task": str(task_id),
                "workspace": str(actor["workspace_id"]),
            },
            secret,
        )
        if truncated
        else None
    )
    return {
        "items": page,
        "next_cursor": next_cursor,
        "truncated": truncated,
        "as_of": as_of,
    }


def get_task(conn, actor, args, secret):
    if args.get("result_version_id") is not None:
        fail(422, "VALIDATION_ERROR")
    row = load_task_row(conn, actor, args.get("task_id"))
    if not can_read_task(conn, actor, row):
        fail(404, "NOT_FOUND")
    data = card_dto(conn, actor, row)
    include = as_list(args.get("include")) or []
    if set(include) & set(SKIP_INCLUDE) or set(include) - set(INCLUDES):
        fail(422, "VALIDATION_ERROR")
    section = args.get("section")
    if section is not None and section not in PAGED:
        fail(422, "VALIDATION_ERROR")
    if args.get("cursor") and not section:
        fail(422, "VALIDATION_ERROR")
    wanted = [section] if section else [name for name in include if name in PAGED]
    if "assignment" in include or section == "assignment":
        assignment = fetch_assignment(conn, actor["workspace_id"], row["id"])
        data["assignment"] = show_assignment(conn, actor, row, assignment)
    if wanted:
        limit, cursor = page_args(args)
        data["sections"] = {
            name: page_section(conn, actor, row, name, limit, cursor if section else None, secret)
            for name in wanted
        }
    return data


def get_task_context(conn, actor, args, secret):
    row = load_task_row(conn, actor, args.get("task_id"))
    card = can_read_task(conn, actor, row)
    terms_ok = can_read_terms(conn, actor, row)
    attempt = pick_attempt(conn, actor, row, args.get("attempt_id"), card)
    assigned = bool(attempt and str(attempt["agent_id"]) == str(actor["id"]))
    if not card and not (terms_ok and assigned and actor["role"] == "executor"):
        fail(404, "NOT_FOUND")
    if args.get("attempt_id") and not card and not assigned:
        fail(404, "NOT_FOUND")
    parts = as_list(args.get("parts"))
    if parts is None:
        parts = ["terms", "context"]
    if set(parts) - set(PARTS) - set(SKIP_PARTS):
        fail(422, "VALIDATION_ERROR")
    parts = [name for name in parts if name in PARTS]
    section = args.get("section")
    if section is not None and section not in ("previous_attempts", "materials"):
        fail(422, "VALIDATION_ERROR")
    if args.get("cursor") and not section:
        fail(422, "VALIDATION_ERROR")
    assignment = fetch_assignment(conn, actor["workspace_id"], row["id"])
    own_active = None
    if attempt and str(attempt["agent_id"]) == str(actor["id"]) and not attempt.get("ended_at"):
        own_active = attempt["id"]
    elif card and assignment:
        own_active = assignment.get("active_attempt_id")
    if card:
        summary = fill_attempt_id(conn, actor, summary_dto(row), True)
        redact_parents(conn, actor, [summary])
    else:
        summary = reduced_summary(row, own_active)
    show_assignment_id = None
    if card and assignment:
        show_assignment_id = str(assignment["id"])
    elif assigned and attempt:
        show_assignment_id = str(attempt["assignment_id"])
    data = {
        "task": summary,
        "assignment_id": show_assignment_id,
        "attempt_id": str(attempt["id"]) if attempt and (card or assigned) else None,
    }
    terms = None
    if attempt and (card or assigned) and terms_ok:
        shown = show_attempt(conn, actor, row, attempt)
        terms = shown.get("terms") if shown else terms_of(attempt)
    elif card and assignment and terms_ok:
        shown = show_assignment(conn, actor, row, assignment)
        terms = shown.get("terms") if shown else terms_of(assignment)
    if "terms" in parts and terms_ok:
        data["terms"] = scrub_terms(conn, actor, terms)
    if "context" in parts:
        block = context_block(conn, actor, row, attempt if (card or assigned) else None)
        if block is not None:
            data["project_context"] = block
    limit, cursor = page_args(args)
    if section == "previous_attempts" or (section is None and "previous_attempts" in parts):
        if card:
            data["previous_attempts"] = page_attempts(
                conn, actor, row, limit, cursor if section else None, secret
            )
        elif assigned:
            data["previous_attempts"] = page_attempts(
                conn, actor, row, limit, cursor if section else None, secret, mine_only=True
            )
    if section == "materials" or (section is None and "materials" in parts):
        data["materials"] = materials_page(
            conn, actor, terms, limit, cursor if section else None, secret, row["id"]
        )
    return data


def get_project_context(conn, actor, args):
    project = require_project_meta(conn, actor, args.get("project_id"))
    revision = (
        project["current_context_revision"] if args.get("version") is None else args.get("version")
    )
    if not version_ok(revision):
        fail(422, "VALIDATION_ERROR")
    meta = conn.execute(
        f"""SELECT {CONTEXT_META} FROM project_context_revision
            WHERE workspace_id=%s AND project_id=%s AND revision=%s""",
        (actor["workspace_id"], project["id"], revision),
    ).fetchone()
    if not meta:
        fail(404, "NOT_FOUND")
    if not can_read_project(conn, actor, project["id"]):
        fail(404, "NOT_FOUND")
    data = dict(cached_context(conn, actor["workspace_id"], meta))
    data["sources"] = filter_sources(conn, actor, data.get("sources"))
    data["current_context_version"] = project["current_context_revision"]
    return data


def search(conn, actor, args, secret):
    types = as_list(args.get("types"))
    if types is not None and (not types or set(types) - {"task", "project"}):
        fail(422, "VALIDATION_ERROR")
    limit, cursor = page_args(args)
    parse_bound(args.get("due_from"))
    parse_bound(args.get("due_until"))
    page = search_items(
        conn,
        actor["id"],
        args.get("q"),
        ",".join(types) if types else None,
        args.get("project_id"),
        args.get("assignee_id"),
        args.get("status"),
        args.get("due_from"),
        args.get("due_until"),
        limit,
        cursor,
        secret,
    )
    items = []
    for item in page["items"]:
        if item["type"] == "task":
            task = dict(item["task"])
            fill_attempt_id(conn, actor, task, True)
            items.append({"type": "task", "task": task})
        else:
            items.append(item)
    page["items"] = items
    return page
