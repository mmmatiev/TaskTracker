"""MCP create_task and update_task writes. Caller owns the transaction and receipt."""

import uuid
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from axis_core.policy import allowed
from axis_core.projects import (
    can_read_project,
    check_version,
    fail,
    grants_for,
    parse_due,
    parse_sources,
    parse_uuid,
    text_ok,
    version_ok,
)
from axis_core.tasks import (
    OPEN,
    bump_task,
    can_read_task,
    checklist_dto,
    children_progress,
    comment_dto,
    current_links,
    load_task,
    next_order,
    parse_plan_date,
    parse_priority,
    redact_parents,
    replace_links,
    require_live,
    require_project_open,
    require_section,
    task_fields,
    validate_create,
    write_history,
)

CREATE_FIELDS = {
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
    "idempotency_key",
}
UPDATE_COMMON = {"task_id", "expected_version", "idempotency_key", "action"}
UPDATE_FIELDS = {
    "patch": UPDATE_COMMON | {"patch"},
    "comment": UPDATE_COMMON | {"body_md", "links", "attempt_id"},
    "checklist": UPDATE_COMMON | {"item_id", "checked", "attempt_id"},
    "assign": UPDATE_COMMON | {"agent_id", "terms", "reason"},
}
PATCH_FORBIDDEN = {"assignee_id", "status", "author_id", "reviewer_id", "terms"}
TERMS_FIELDS = {
    "expected_result_md",
    "acceptance_criteria",
    "restrictions_md",
    "materials",
    "review_duration_minutes",
    "update_interval_minutes",
}
TERMS_CARD = ("id", "version", "status", "due", "active_attempt_id")


def _id(value):
    return str(value) if value is not None else None


def _require_actor(actor):
    if not isinstance(actor, dict) or actor.get("role") not in ("owner", "viewer", "executor"):
        fail(403, "FORBIDDEN")
    if actor.get("state") != "active":
        fail(403, "ACCOUNT_SUSPENDED")
    if actor["role"] != "owner" and actor.get("agents_suspended"):
        fail(403, "ACCOUNT_SUSPENDED")


def _uuid_arg(value, missing=422):
    if value is None:
        fail(missing, "VALIDATION_ERROR" if missing == 422 else "NOT_FOUND")
    return parse_uuid(value, missing)


def _key_ok(args):
    if "idempotency_key" in args and args["idempotency_key"] is not None:
        _uuid_arg(args["idempotency_key"])


def _positive_or_null(value):
    return value is None or (isinstance(value, int) and not isinstance(value, bool) and value >= 1)


def _validate_terms(terms, actor_id):
    if not isinstance(terms, dict) or set(terms) - TERMS_FIELDS:
        fail(422, "VALIDATION_ERROR")
    if not {"expected_result_md", "acceptance_criteria", "restrictions_md", "materials"} <= set(
        terms
    ):
        fail(422, "VALIDATION_ERROR")
    if not text_ok(terms["expected_result_md"], empty=False):
        fail(422, "VALIDATION_ERROR")
    if not text_ok(terms["restrictions_md"]):
        fail(422, "VALIDATION_ERROR")
    criteria = terms["acceptance_criteria"]
    if (
        not isinstance(criteria, list)
        or not criteria
        or any(not text_ok(item, empty=False) for item in criteria)
    ):
        fail(422, "VALIDATION_ERROR")
    parse_sources(terms["materials"], actor_id)
    for field in ("review_duration_minutes", "update_interval_minutes"):
        if field in terms and not _positive_or_null(terms[field]):
            fail(422, "VALIDATION_ERROR")


def _validate_create(args):
    if not isinstance(args, dict) or set(args) - CREATE_FIELDS:
        fail(422, "VALIDATION_ERROR")
    _key_ok(args)
    body = {key: args[key] for key in args if key != "idempotency_key"}
    validate_create(body)
    return body


def _validate_update(args, actor_id):
    if not isinstance(args, dict) or args.get("action") not in UPDATE_FIELDS:
        fail(422, "VALIDATION_ERROR")
    action = args["action"]
    if set(args) - UPDATE_FIELDS[action] or not {"task_id", "expected_version", "action"} <= set(
        args
    ):
        fail(422, "VALIDATION_ERROR")
    _key_ok(args)
    _uuid_arg(args["task_id"])
    if not version_ok(args["expected_version"]):
        fail(422, "VALIDATION_ERROR")
    if action == "patch":
        patch = args.get("patch")
        if not isinstance(patch, dict) or set(patch) != {"due"} or set(patch) & PATCH_FORBIDDEN:
            fail(422, "VALIDATION_ERROR")
        parse_due(patch["due"])
    elif action == "comment":
        if "attempt_id" not in args or not text_ok(args.get("body_md"), empty=False):
            fail(422, "VALIDATION_ERROR")
        _uuid_arg(args["attempt_id"])
        parse_sources(args.get("links"), actor_id)
    elif action == "checklist":
        if (
            "attempt_id" not in args
            or "item_id" not in args
            or type(args.get("checked")) is not bool
        ):
            fail(422, "VALIDATION_ERROR")
        _uuid_arg(args["attempt_id"])
        _uuid_arg(args["item_id"])
    else:
        if "agent_id" not in args:
            fail(422, "VALIDATION_ERROR")
        _uuid_arg(args["agent_id"])
        if "terms" in args and args["terms"] is not None:
            _validate_terms(args["terms"], actor_id)
        if (
            "reason" in args
            and args["reason"] is not None
            and not text_ok(args["reason"], empty=False)
        ):
            fail(422, "VALIDATION_ERROR")
    return action


def _grant_ok(conn, actor, permission, project_id=None, task_id=None, personal=False):
    if actor["role"] == "owner":
        return True
    return allowed(
        grants_for(conn, actor["id"]),
        permission,
        workspace_id=_id(actor["workspace_id"]),
        project_id=_id(project_id),
        task_id=_id(task_id),
        personal=personal,
        role=actor["role"],
    )


def can_read_terms(conn, actor, row):
    if actor["role"] == "owner" and actor["state"] == "active":
        return True
    if (
        actor["role"] not in ("viewer", "executor")
        or actor["state"] != "active"
        or actor["agents_suspended"]
    ):
        return False
    return allowed(
        grants_for(conn, actor["id"]),
        "read_terms",
        workspace_id=_id(actor["workspace_id"]),
        project_id=_id(row["project_id"]),
        task_id=_id(row["id"]),
        personal=row["project_id"] is None,
        role=actor["role"],
    )


def _load_row(conn, actor, task_id, lock=False):
    task_id = parse_uuid(task_id)
    row = conn.execute(
        "SELECT * FROM task WHERE workspace_id=%s AND id=%s" + (" FOR UPDATE" if lock else ""),
        (actor["workspace_id"], task_id),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    return row


def _visible_row(conn, actor, task_id, lock=False):
    row = _load_row(conn, actor, task_id, lock)
    if not can_read_task(conn, actor, row) and not can_read_terms(conn, actor, row):
        fail(404, "NOT_FOUND")
    return row


def _live_attempt_id(conn, workspace_id, task_id):
    row = conn.execute(
        """SELECT id FROM attempt
           WHERE workspace_id=%s AND task_id=%s AND ended_at IS NULL""",
        (workspace_id, task_id),
    ).fetchone()
    return row["id"] if row else None


def _task_result(conn, actor, row):
    from axis_core.agent_read import filter_sources

    links = current_links(conn, row["id"])
    if actor["role"] != "owner":
        links = filter_sources(conn, actor, links)
    data = task_fields(row, links)
    data["children_progress"] = children_progress(conn, row["id"], actor)
    data["active_attempt_id"] = _id(_live_attempt_id(conn, row["workspace_id"], row["id"]))
    data["plan_interval"] = None
    if actor["role"] == "owner":
        from axis_core.calendar import attach_plan

        attach_plan(conn, data, row["workspace_id"], row["id"])
    redact_parents(conn, actor, [data])
    if can_read_task(conn, actor, row):
        return data
    return {key: data[key] for key in TERMS_CARD}


def project_receipt(conn, actor, operation, args, data):
    """Keep the original outcome and version. Never replay a revoked field."""
    from axis_core.agent_read import filter_sources, scrub_attempt

    if operation == "update_task" and args["action"] in ("checklist", "comment"):
        # authorize() has already checked the task and attempt.
        if "links" in data:
            data["links"] = filter_sources(conn, actor, data["links"])
        return data

    card = data.get("task", data)
    row = _load_row(conn, actor, card["id"])
    if not can_read_task(conn, actor, row):
        if not can_read_terms(conn, actor, row):
            if (
                operation == "create_task"
                and "title" not in card
                and row["created_by"] == actor["id"]
            ):
                return card
            fail(404, "NOT_FOUND")
        card = {key: card.get(key) for key in TERMS_CARD}
    elif "title" in card:
        current_project = _id(row["project_id"])
        if card.get("project_id") != current_project:
            # The stored card describes a different scope.
            card = {key: card.get(key) for key in TERMS_CARD}
        else:
            redact_parents(conn, actor, [card])
            if "links" in card:
                card["links"] = filter_sources(conn, actor, card["links"])
            if "children_progress" in card:
                card["children_progress"] = children_progress(conn, row["id"], actor)
    if "task" not in data:
        return card
    data["task"] = card
    if data.get("result") and "title" not in card:
        data["result"] = {"id": data["result"]["id"]}
    if data.get("attempt"):
        data["attempt"] = scrub_attempt(conn, actor, data["attempt"])
        if not can_read_terms(conn, actor, row):
            data["attempt"].pop("terms", None)
    return data


def _redact_transition(conn, actor, data):
    if not isinstance(data, dict) or "task" not in data or not isinstance(data["task"], dict):
        return data
    task_id = data["task"].get("id")
    if not task_id:
        return data
    row = _load_row(conn, actor, task_id)
    if can_read_task(conn, actor, row):
        return data
    redacted = dict(data)
    redacted["task"] = {key: data["task"].get(key) for key in TERMS_CARD}
    return redacted


def _create_scope(conn, actor, body):
    project_id = body.get("project_id")
    if body.get("parent_id") is not None:
        parent = load_task(conn, actor, body["parent_id"])
        if project_id is not None and parse_uuid(project_id, 422) != parent["project_id"]:
            fail(422, "VALIDATION_ERROR")
        project_id = parent["project_id"]
    elif project_id is not None:
        project_id = parse_uuid(project_id, 422)
    return project_id


def _require_create(conn, actor, project_id):
    if actor["role"] == "owner":
        return
    if project_id is None:
        if not _grant_ok(conn, actor, "create_task"):
            fail(403, "FORBIDDEN")
        return
    project = conn.execute(
        "SELECT id, status FROM project WHERE workspace_id=%s AND id=%s",
        (actor["workspace_id"], project_id),
    ).fetchone()
    if not project:
        fail(404, "NOT_FOUND")
    if not _grant_ok(conn, actor, "create_task", project_id=project_id):
        if not can_read_project(conn, actor, project_id):
            fail(404, "NOT_FOUND")
        fail(403, "FORBIDDEN")


def _require_change_due(conn, actor, row):
    if not can_read_task(conn, actor, row):
        fail(404, "NOT_FOUND")
    if not _grant_ok(
        conn,
        actor,
        "change_due",
        project_id=row["project_id"],
        task_id=row["id"],
        personal=row["project_id"] is None,
    ):
        fail(403, "FORBIDDEN")


def _require_assign(conn, actor, row):
    if not can_read_task(conn, actor, row):
        fail(404, "NOT_FOUND")
    if not _grant_ok(
        conn,
        actor,
        "assign_task",
        project_id=row["project_id"],
        task_id=row["id"],
        personal=row["project_id"] is None,
    ):
        fail(403, "FORBIDDEN")


def _require_attempt_write(conn, actor, row, attempt_id, live):
    if actor["role"] != "owner" and actor["role"] != "executor":
        fail(403, "FORBIDDEN")
    if not can_read_task(conn, actor, row):
        fail(404, "NOT_FOUND")
    attempt = conn.execute(
        "SELECT * FROM attempt WHERE workspace_id=%s AND id=%s" + (" FOR UPDATE" if live else ""),
        (actor["workspace_id"], parse_uuid(attempt_id)),
    ).fetchone()
    if not attempt or attempt["task_id"] != row["id"]:
        fail(404, "NOT_FOUND")
    if actor["role"] != "owner" and attempt["agent_id"] != actor["id"]:
        fail(403, "FORBIDDEN")
    if live and attempt["ended_at"] is not None:
        fail(409, "ATTEMPT_CLOSED")
    return attempt


def authorize(conn, actor, operation, args):
    """Recheck current rights. Replay uses this without matching expected_version."""
    _require_actor(actor)
    if operation == "create_task":
        body = _validate_create(args)
        project_id = _create_scope(conn, actor, body)
        _require_create(conn, actor, project_id)
        return {key: args[key] for key in args}
    if operation != "update_task":
        fail(422, "VALIDATION_ERROR")
    action = _validate_update(args, actor["id"])
    row = _visible_row(conn, actor, args["task_id"])
    if action == "patch":
        _require_change_due(conn, actor, row)
    elif action == "assign":
        _require_assign(conn, actor, row)
    if action in ("comment", "checklist"):
        _require_attempt_write(conn, actor, row, args["attempt_id"], False)
    return {key: args[key] for key in args}


def _execute_create(conn, actor, body):
    actor_id, wid = actor["id"], actor["workspace_id"]
    links = parse_sources(body.get("links"), actor_id)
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
        require_project_open(conn, actor, project_id, True) if project_id is not None else None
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
    if parent:
        bumped = bump_task(conn, parent["id"])
        write_history(conn, actor_id, bumped, "task.child", {"child_id": str(tid)})
    return _task_result(conn, actor, created)


def _execute_patch(conn, actor, args):
    row = load_task(conn, actor, args["task_id"], True)
    require_live(row)
    check_version(row, args["expected_version"])
    _require_change_due(conn, actor, row)
    due_date, due_at, due_timezone = parse_due(args["patch"]["due"])
    updated = bump_task(
        conn, row["id"], due_date=due_date, due_at=due_at, due_timezone=due_timezone
    )
    write_history(conn, actor["id"], updated, "task.update", {"fields": ["due"]})
    return _task_result(conn, actor, updated)


def _execute_comment(conn, actor, args):
    row = load_task(conn, actor, args["task_id"], True)
    require_live(row)
    check_version(row, args["expected_version"])
    _require_attempt_write(conn, actor, row, args["attempt_id"], True)
    links = parse_sources(args.get("links"), actor["id"])
    cid = uuid.uuid4()
    conn.execute(
        """INSERT INTO task_comment(id,workspace_id,task_id,author_id,body_md,links)
           VALUES(%s,%s,%s,%s,%s,%s)""",
        (cid, actor["workspace_id"], row["id"], actor["id"], args["body_md"], Jsonb(links)),
    )
    updated = bump_task(conn, row["id"])
    write_history(
        conn,
        actor["id"],
        updated,
        "comment.create",
        {"id": str(cid), "attempt_id": str(parse_uuid(args["attempt_id"]))},
    )
    comment = conn.execute("SELECT * FROM task_comment WHERE id=%s", (cid,)).fetchone()
    data = comment_dto(comment)
    data["task_version"] = updated["version"]
    return data


def _execute_checklist(conn, actor, args):
    row = load_task(conn, actor, args["task_id"], True)
    require_live(row)
    check_version(row, args["expected_version"])
    _require_attempt_write(conn, actor, row, args["attempt_id"], True)
    item = conn.execute(
        "SELECT * FROM checklist_item WHERE task_id=%s AND id=%s FOR UPDATE",
        (row["id"], parse_uuid(args["item_id"])),
    ).fetchone()
    if not item:
        fail(404, "NOT_FOUND")
    checked = args["checked"]
    if checked:
        checked_by, checked_at = actor["id"], datetime.now(timezone.utc)
    else:
        checked_by, checked_at = None, None
    conn.execute(
        """UPDATE checklist_item SET checked=%s, checked_by=%s, checked_at=%s WHERE id=%s""",
        (checked, checked_by, checked_at, item["id"]),
    )
    updated = bump_task(conn, row["id"])
    write_history(
        conn,
        actor["id"],
        updated,
        "checklist.update",
        {"id": str(item["id"]), "attempt_id": str(parse_uuid(args["attempt_id"]))},
    )
    fresh = conn.execute("SELECT * FROM checklist_item WHERE id=%s", (item["id"],)).fetchone()
    data = checklist_dto(fresh)
    data["task_version"] = updated["version"]
    return data


def _execute_assign(conn, actor, args):
    row = load_task(conn, actor, args["task_id"], True)
    require_live(row)
    check_version(row, args["expected_version"])
    _require_assign(conn, actor, row)
    if row["status"] not in OPEN:
        fail(409, "INVALID_TRANSITION")
    if _live_attempt_id(conn, actor["workspace_id"], row["id"]):
        fail(409, "INVALID_TRANSITION")
    existing = conn.execute(
        "SELECT id FROM assignment WHERE workspace_id=%s AND task_id=%s",
        (actor["workspace_id"], row["id"]),
    ).fetchone()
    if existing and args.get("terms") is not None:
        fail(422, "VALIDATION_ERROR")
    if not existing and args.get("terms") is None:
        fail(422, "VALIDATION_ERROR")
    from axis_core.assignments import assign

    body = {
        "expected_version": args["expected_version"],
        "agent_id": args["agent_id"],
    }
    if args.get("terms") is not None:
        body["terms"] = args["terms"]
    if args.get("reason") is not None:
        body["reason"] = args["reason"]
    return _redact_transition(conn, actor, assign(conn, actor, row["id"], body))


def execute(conn, actor, operation, args):
    """Apply one MCP write and return a plain DTO. Version is checked here."""
    authorize(conn, actor, operation, args)
    if operation == "create_task":
        body = {key: args[key] for key in args if key != "idempotency_key"}
        project_id = _create_scope(conn, actor, body)
        _require_create(conn, actor, project_id)
        return _execute_create(conn, actor, body)
    action = args["action"]
    if action == "patch":
        return _execute_patch(conn, actor, args)
    if action == "comment":
        return _execute_comment(conn, actor, args)
    if action == "checklist":
        return _execute_checklist(conn, actor, args)
    return _execute_assign(conn, actor, args)
