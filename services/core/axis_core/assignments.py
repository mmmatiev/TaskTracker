"""Owner assignment REST and internal accept/progress transitions."""

import json
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, Request, Response
from psycopg.types.json import Jsonb

from axis_core import db
from axis_core.calendar import active_plan, release_row
from axis_core.calendar_time import http_error
from axis_core.policy import allowed
from axis_core.projects import (
    NAME_LIMIT,
    SOURCE_LIMIT,
    URL_LIMIT,
    _decode_cursor,
    _encode_cursor,
    can_read_project,
    check_version,
    due_json,
    fail,
    grants_for,
    int_ok,
    load_actor,
    owner,
    page_limit,
    parse_uuid,
    prepare_actor,
    record,
    text_ok,
    version_ok,
)
from axis_core.tasks import (
    OPEN,
    bump_task,
    can_read_task,
    require_live,
    require_project_open,
    summary_dto,
)

from axis_core import reservations

router = APIRouter()
ACTIVE = ("assigned", "accepted", "working", "waiting", "paused", "review", "rework")
ASSIGN_FIELDS = {
    "expected_version",
    "agent_id",
    "terms",
    "previous_attempt_id",
    "reason",
    "review_reservation",
}
TERM_FIELDS = {
    "expected_result_md",
    "acceptance_criteria",
    "restrictions_md",
    "materials",
    "review_duration_minutes",
    "update_interval_minutes",
}
ACCEPT_FIELDS = {"task_id", "attempt_id", "expected_version", "action", "reason"}
PROGRESS_FIELDS = {
    "task_id",
    "attempt_id",
    "expected_version",
    "action",
    "progress_percent",
    "progress_md",
    "reason",
}
UPDATE_STATES = ("working", "waiting", "paused", "rework", "review")
FAIL_STATES = ("accepted", "working", "waiting", "paused", "rework", "review")


def as_object(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            fail(422, "VALIDATION_ERROR")
    if not isinstance(value, dict):
        fail(422, "VALIDATION_ERROR")
    return value


def iso(value):
    return value.isoformat() if value is not None else None


def minutes_ok(value):
    return value is None or int_ok(value, 1)


def terms_only_summary(row, active_attempt_id):
    return {
        "id": str(row["id"]),
        "version": row["version"],
        "status": row["status"],
        "due": due_json(row),
        "active_attempt_id": str(active_attempt_id) if active_attempt_id else None,
    }


def assignment_dto(row):
    terms = row["terms"] if isinstance(row["terms"], dict) else {}
    return {
        "id": str(row["id"]),
        "task_id": str(row["task_id"]),
        "terms": terms,
        "active_attempt_id": str(row["active_attempt_id"]) if row["active_attempt_id"] else None,
        "created_at": iso(row["created_at"]),
        "updated_at": iso(row["updated_at"]),
    }


def attempt_dto(row):
    terms = row["terms"] if isinstance(row["terms"], dict) else {}
    return {
        "id": str(row["id"]),
        "assignment_id": str(row["assignment_id"]),
        "task_id": str(row["task_id"]),
        "agent_id": str(row["agent_id"]),
        "state": row["state"],
        "sequence_no": row["sequence_no"],
        "terms": terms,
        "used_project_id": str(row["used_project_id"]) if row["used_project_id"] else None,
        "project_context_version": row["project_context_version"],
        "assigned_at": iso(row["assigned_at"]),
        "accepted_at": iso(row["accepted_at"]),
        "started_at": iso(row["started_at"]),
        "last_progress_at": iso(row["last_progress_at"]),
        "ended_at": iso(row["ended_at"]),
        "progress_percent": row["progress_percent"],
        "progress_md": row["progress_md"],
        "stop_reason": row["stop_reason"],
        "current_result_version_id": (
            str(row["current_result_version_id"]) if row["current_result_version_id"] else None
        ),
    }


def parse_terms(body, author_id, reviewer_id, default_interval=None):
    if not isinstance(body, dict) or set(body) - TERM_FIELDS or "author_id" in body:
        fail(422, "VALIDATION_ERROR")
    if "reviewer_id" in body:
        fail(422, "VALIDATION_ERROR")
    expected = body.get("expected_result_md")
    criteria = body.get("acceptance_criteria")
    restrictions = body.get("restrictions_md", "")
    if not text_ok(expected, empty=False) or not isinstance(criteria, list) or not criteria:
        fail(422, "VALIDATION_ERROR")
    cleaned = []
    for item in criteria:
        if not text_ok(item, empty=False):
            fail(422, "VALIDATION_ERROR")
        cleaned.append(item)
    if restrictions is None:
        restrictions = ""
    if not text_ok(restrictions):
        fail(422, "VALIDATION_ERROR")
    review = body.get("review_duration_minutes")
    interval = (
        body["update_interval_minutes"] if "update_interval_minutes" in body else default_interval
    )
    if not minutes_ok(review) or not minutes_ok(interval):
        fail(422, "VALIDATION_ERROR")
    materials = body.get("materials") if "materials" in body else []
    if materials is None:
        materials = []
    if not isinstance(materials, list):
        fail(422, "VALIDATION_ERROR")
    return {
        "author_id": str(author_id),
        "expected_result_md": expected,
        "acceptance_criteria": cleaned,
        "restrictions_md": restrictions,
        "materials": materials,
        "reviewer_id": str(reviewer_id),
        "review_duration_minutes": review,
        "update_interval_minutes": interval,
    }


def validate_assign_body(body):
    body = as_object(body)
    if set(body) - ASSIGN_FIELDS or "expected_version" not in body or "agent_id" not in body:
        fail(422, "VALIDATION_ERROR")
    if not version_ok(body.get("expected_version")):
        fail(422, "VALIDATION_ERROR")
    parse_uuid(body.get("agent_id"), 422)
    if "previous_attempt_id" in body and body["previous_attempt_id"] is not None:
        parse_uuid(body["previous_attempt_id"], 422)
    if "reason" in body and body["reason"] is not None and not text_ok(body["reason"], empty=False):
        fail(422, "VALIDATION_ERROR")
    if "terms" in body and body["terms"] is not None and not isinstance(body["terms"], dict):
        fail(422, "VALIDATION_ERROR")
    reservations.validate_assign(body.get("review_reservation"))
    return body


def validate_cancel_body(body):
    body = as_object(body)
    if set(body) != {"expected_version", "reason"} or not version_ok(body.get("expected_version")):
        fail(422, "VALIDATION_ERROR")
    if not text_ok(body.get("reason"), empty=False):
        fail(422, "VALIDATION_ERROR")
    return body


def validate_transition_args(operation, args):
    args = as_object(args)
    allowed_fields = ACCEPT_FIELDS if operation == "accept_task" else PROGRESS_FIELDS
    if operation not in ("accept_task", "report_progress"):
        fail(422, "VALIDATION_ERROR")
    needed = {"task_id", "attempt_id", "expected_version", "action"}
    if set(args) - allowed_fields or not needed <= set(args):
        fail(422, "VALIDATION_ERROR")
    if not version_ok(args.get("expected_version")):
        fail(422, "VALIDATION_ERROR")
    parse_uuid(args.get("task_id"), 422)
    parse_uuid(args.get("attempt_id"), 422)
    action = args.get("action")
    if operation == "accept_task":
        if action not in ("accept", "decline"):
            fail(422, "VALIDATION_ERROR")
        if action == "decline" and not text_ok(args.get("reason"), empty=False):
            fail(422, "VALIDATION_ERROR")
        if action == "accept" and "reason" in args and args["reason"] is not None:
            if not text_ok(args["reason"]):
                fail(422, "VALIDATION_ERROR")
    else:
        if action not in ("start", "update", "resume", "pause", "fail"):
            fail(422, "VALIDATION_ERROR")
        if action in ("pause", "fail") and not text_ok(args.get("reason"), empty=False):
            fail(422, "VALIDATION_ERROR")
        if "reason" in args and args["reason"] is not None and not text_ok(args["reason"]):
            fail(422, "VALIDATION_ERROR")
        if "progress_percent" in args and args["progress_percent"] is not None:
            if not int_ok(args["progress_percent"], 0, 100):
                fail(422, "VALIDATION_ERROR")
        if "progress_md" in args and args["progress_md"] is not None:
            if not text_ok(args["progress_md"]):
                fail(422, "VALIDATION_ERROR")
        if action != "update" and (
            args.get("progress_percent") is not None or args.get("progress_md") is not None
        ):
            fail(422, "VALIDATION_ERROR")
    return args


def lock_workspace(conn, workspace_id):
    conn.execute("SELECT id FROM workspace WHERE id=%s FOR UPDATE", (workspace_id,))


def personal_task(row):
    return row["project_id"] is None


def grant_kwargs(actor, row):
    return {
        "workspace_id": str(actor["workspace_id"]),
        "project_id": str(row["project_id"]) if row["project_id"] else None,
        "task_id": str(row["id"]),
        "personal": personal_task(row),
        "role": actor["role"],
    }


def actor_ready(actor):
    return (
        actor["role"] in ("owner", "viewer", "executor")
        and actor["state"] == "active"
        and (actor["role"] == "owner" or not actor["agents_suspended"])
    )


def can_read_terms(conn, actor, row):
    if actor["role"] == "owner" and actor["state"] == "active":
        return True
    if not actor_ready(actor) or actor["role"] not in ("viewer", "executor"):
        return False
    return allowed(grants_for(conn, actor["id"]), "read_terms", **grant_kwargs(actor, row))


def can_assign_task(conn, actor, row):
    if actor["role"] == "owner" and actor["state"] == "active":
        return True
    if not actor_ready(actor):
        return False
    return allowed(grants_for(conn, actor["id"]), "assign_task", **grant_kwargs(actor, row))


def load_visible_task(conn, actor, task_id, lock=False):
    task_id = parse_uuid(task_id)
    row = conn.execute(
        "SELECT * FROM task WHERE workspace_id=%s AND id=%s" + (" FOR UPDATE" if lock else ""),
        (actor["workspace_id"], task_id),
    ).fetchone()
    if not row or not (can_read_task(conn, actor, row) or can_read_terms(conn, actor, row)):
        fail(404, "NOT_FOUND")
    return row


def active_attempt_id(conn, task_id):
    row = conn.execute(
        "SELECT active_attempt_id FROM assignment WHERE task_id=%s", (task_id,)
    ).fetchone()
    return row["active_attempt_id"] if row else None


def task_summary(conn, actor, row):
    current = active_attempt_id(conn, row["id"])
    if actor["role"] != "owner" and not can_read_task(conn, actor, row):
        return terms_only_summary(row, current)
    data = summary_dto(row)
    from axis_core.tasks import redact_parents

    redact_parents(conn, actor, [data])
    data["active_attempt_id"] = str(current) if current else None
    return data


def material_visible(conn, actor, task, item):
    if actor["role"] == "owner":
        return True
    kind = item.get("source_kind")
    if kind == "external_link":
        return can_read_terms(conn, actor, task)
    if kind in ("owner_instruction",) or item.get("revision") is not None:
        return bool(task["project_id"] and can_read_project(conn, actor, task["project_id"]))
    return can_read_task(conn, actor, task)


def visible_terms(conn, actor, task, terms):
    data = dict(terms) if isinstance(terms, dict) else {}
    materials = data.get("materials") if isinstance(data.get("materials"), list) else []
    data["materials"] = [item for item in materials if material_visible(conn, actor, task, item)]
    return data


def present_assignment(conn, actor, task, row):
    data = assignment_dto(row)
    data["terms"] = visible_terms(conn, actor, task, data["terms"])
    return data


def present_attempt(conn, actor, task, row):
    data = attempt_dto(row)
    data["terms"] = visible_terms(conn, actor, task, data["terms"])
    if not can_read_terms(conn, actor, task):
        data.pop("terms", None)
    if data["used_project_id"] and not can_read_project(conn, actor, data["used_project_id"]):
        del data["used_project_id"]
        del data["project_context_version"]
    return data


def write_event(conn, actor_id, task, action, attempt_id, data=None):
    conn.execute(
        """INSERT INTO history_event(workspace_id,entity_kind,entity_id,action,actor_type,actor_id,
           task_id,task_version,attempt_id,operation_id,data)
           VALUES(%s,'task',%s,%s,'user',%s,%s,%s,%s,%s,%s)""",
        (
            task["workspace_id"],
            task["id"],
            action,
            actor_id,
            task["id"],
            task["version"],
            attempt_id,
            db.operation_id.get(),
            Jsonb(data or {}),
        ),
    )
    record(conn, actor_id, action, task["id"], "task", task["version"])


def transition_result(conn, actor, task, attempt):
    data = {
        "task": task_summary(conn, actor, task),
        "attempt": present_attempt(conn, actor, task, attempt) if attempt else None,
        "decision": None,
        "result": None,
    }
    data["_versions"] = [
        dict(resource_type="task", id=str(task["id"]), version=task["version"]),
    ]
    return data


def load_assignment(conn, workspace_id, task_id, lock=False):
    return conn.execute(
        "SELECT * FROM assignment WHERE workspace_id=%s AND task_id=%s"
        + (" FOR UPDATE" if lock else ""),
        (workspace_id, task_id),
    ).fetchone()


def load_attempt(conn, workspace_id, attempt_id, lock=False):
    return conn.execute(
        "SELECT * FROM attempt WHERE workspace_id=%s AND id=%s" + (" FOR UPDATE" if lock else ""),
        (workspace_id, parse_uuid(attempt_id)),
    ).fetchone()


def current_attempt(conn, assignment, lock=False):
    if not assignment or not assignment["active_attempt_id"]:
        return None
    return load_attempt(conn, assignment["workspace_id"], assignment["active_attempt_id"], lock)


def require_open_task(row):
    require_live(row)
    if row["status"] not in OPEN:
        fail(409, "INVALID_TRANSITION")


def resolve_materials(conn, task, materials, author_id):
    if materials is None:
        return []
    if not isinstance(materials, list) or len(materials) > SOURCE_LIMIT:
        fail(422, "VALIDATION_ERROR")
    result = []
    for item in materials:
        if not isinstance(item, dict) or "author_id" in item:
            fail(422, "VALIDATION_ERROR")
        source_id = item.get("source_id") or item.get("id")
        if source_id is not None:
            if set(item) - {"id", "source_id", "source_kind", "revision"}:
                fail(422, "VALIDATION_ERROR")
            link = conn.execute(
                """SELECT * FROM task_link WHERE workspace_id=%s AND task_id=%s AND id=%s
                   AND retired_at IS NULL""",
                (task["workspace_id"], task["id"], parse_uuid(source_id, 422)),
            ).fetchone()
            if not link:
                fail(404, "NOT_FOUND")
            source = {
                "url": link["url"],
                "source_kind": link["source_kind"],
                "author_id": str(link["author_id"]),
                "source_id": str(link["id"]),
                "revision": link["source_revision"],
            }
            if link["label"] is not None:
                source["label"] = link["label"]
            result.append(source)
            continue
        if set(item) - {"url", "label"}:
            fail(422, "VALIDATION_ERROR")
        url = item.get("url")
        if not isinstance(url, str) or not url or "\x00" in url or len(url) > URL_LIMIT:
            fail(422, "VALIDATION_ERROR")
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            fail(422, "VALIDATION_ERROR")
        label = item.get("label")
        if label is not None and (
            not isinstance(label, str) or "\x00" in label or len(label) > NAME_LIMIT
        ):
            fail(422, "VALIDATION_ERROR")
        source = {
            "url": url,
            "source_kind": "external_link",
            "author_id": str(author_id),
            "source_id": None,
            "revision": None,
        }
        if label is not None:
            source["label"] = label
        result.append(source)
    return result


def require_executor(conn, actor, agent_id):
    row = conn.execute(
        """SELECT id, role, state, update_interval_minutes FROM app_user
           WHERE workspace_id=%s AND id=%s""",
        (actor["workspace_id"], agent_id),
    ).fetchone()
    if not row or row["role"] != "executor" or row["state"] != "active":
        fail(409, "INVALID_TRANSITION")
    if agent_id == actor["owner_id"]:
        fail(409, "INVALID_TRANSITION")
    return row


def require_recipient_access(conn, task, executor):
    missing = []
    probe = {
        "id": executor["id"],
        "workspace_id": task["workspace_id"],
        "role": "executor",
        "state": "active",
        "agents_suspended": False,
        "owner_id": None,
    }
    owner_row = conn.execute(
        "SELECT owner_id FROM workspace WHERE id=%s", (task["workspace_id"],)
    ).fetchone()
    probe["owner_id"] = owner_row["owner_id"]
    if not can_read_terms(conn, probe, task):
        missing.append("read_terms")
    if missing:
        http_error(409, "MISSING_ACCESS", {"missing": missing, "agent_id": str(executor["id"])})


def require_material_access(conn, task, executor, materials):
    probe = load_actor(conn, executor["id"])
    hidden = [item for item in materials if not material_visible(conn, probe, task, item)]
    if hidden:
        http_error(
            409,
            "MISSING_ACCESS",
            {"missing": ["materials"], "agent_id": str(executor["id"])},
        )


def release_or_require_plan(conn, task, agent_id):
    plan = active_plan(conn, task["workspace_id"], task["id"])
    if not plan:
        return
    if plan["ends_at"] <= datetime.now(timezone.utc):
        release_row(conn, plan["id"])
        return
    if plan["participant_id"] != agent_id:
        http_error(
            409,
            "PLAN_RELEASE_REQUIRED",
            {
                "interval_id": str(plan["id"]),
                "current_interval_version": plan["version"],
                "current_version": task["version"],
            },
        )


def close_attempt(conn, attempt, reason):
    conn.execute(
        """UPDATE attempt SET state='closed', ended_at=now(), stop_reason=%s
           WHERE id=%s""",
        (reason, attempt["id"]),
    )
    return load_attempt(conn, attempt["workspace_id"], attempt["id"])


def close_pending(conn, actor, task, attempt, reason, next_attempt_id=None):
    from axis_core.decisions import cancel_pending

    cancel_pending(conn, actor, task, attempt["id"], reason)
    reservations.on_close(conn, actor, task, attempt, next_attempt_id)


def snapshot_context(conn, task):
    if not task["project_id"]:
        return None, None
    project = conn.execute(
        "SELECT current_context_revision FROM project WHERE workspace_id=%s AND id=%s",
        (task["workspace_id"], task["project_id"]),
    ).fetchone()
    if not project:
        return None, None
    return task["project_id"], project["current_context_revision"]


def assign(conn, actor, task_id, body, secret=None):
    body = validate_assign_body(body)
    lock_workspace(conn, actor["workspace_id"])
    actor = load_actor(conn, actor["id"])
    task = load_visible_task(conn, actor, task_id, True)
    if not can_assign_task(conn, actor, task):
        if can_read_task(conn, actor, task):
            fail(403, "FORBIDDEN")
        fail(404, "NOT_FOUND")
    require_open_task(task)
    if task["project_id"] is not None:
        require_project_open(conn, actor, task["project_id"], True)
    check_version(task, body["expected_version"])
    agent_id = parse_uuid(body["agent_id"], 422)
    executor = require_executor(conn, actor, agent_id)
    require_recipient_access(conn, task, executor)
    assignment = load_assignment(conn, actor["workspace_id"], task["id"], True)
    live = current_attempt(conn, assignment, True)
    owner_actor = actor["role"] == "owner"
    if live:
        if not owner_actor:
            fail(403, "FORBIDDEN")
        if (
            body.get("previous_attempt_id") is None
            or parse_uuid(body["previous_attempt_id"], 422) != live["id"]
        ):
            fail(409, "ATTEMPT_CLOSED")
        if not text_ok(body.get("reason"), empty=False):
            fail(422, "VALIDATION_ERROR")
        if live["agent_id"] == actor["id"] and not owner_actor:
            fail(403, "FORBIDDEN")
    elif assignment and not owner_actor and body.get("terms") is not None:
        fail(403, "FORBIDDEN")
    if assignment is None and body.get("terms") is None:
        fail(422, "VALIDATION_ERROR")
    if body.get("terms") is not None:
        parsed = parse_terms(
            body["terms"], actor["id"], actor["owner_id"], executor["update_interval_minutes"]
        )
        parsed["materials"] = resolve_materials(conn, task, parsed["materials"], actor["id"])
        terms = parsed
    else:
        terms = assignment["terms"]
    require_material_access(conn, task, executor, terms.get("materials") or [])
    release_or_require_plan(conn, task, agent_id)
    now_reason = body.get("reason")
    if live:
        close_attempt(conn, live, now_reason)
        conn.execute(
            """UPDATE assignment SET active_attempt_id=NULL, updated_at=now(), updated_by=%s
               WHERE id=%s""",
            (actor["id"], assignment["id"]),
        )
    if assignment is None:
        assignment_id = uuid.uuid4()
        conn.execute(
            """INSERT INTO assignment(id,workspace_id,task_id,terms,created_by,updated_by)
               VALUES(%s,%s,%s,%s,%s,%s)""",
            (
                assignment_id,
                actor["workspace_id"],
                task["id"],
                Jsonb(terms),
                actor["id"],
                actor["id"],
            ),
        )
        assignment = load_assignment(conn, actor["workspace_id"], task["id"], True)
    elif body.get("terms") is not None:
        conn.execute(
            "UPDATE assignment SET terms=%s, updated_at=now(), updated_by=%s WHERE id=%s",
            (Jsonb(terms), actor["id"], assignment["id"]),
        )
        assignment = load_assignment(conn, actor["workspace_id"], task["id"], True)
    sequence = conn.execute(
        "SELECT coalesce(max(sequence_no),0)+1 AS n FROM attempt WHERE assignment_id=%s",
        (assignment["id"],),
    ).fetchone()["n"]
    attempt_id = uuid.uuid4()
    conn.execute(
        """INSERT INTO attempt(
             id,workspace_id,assignment_id,task_id,agent_id,sequence_no,state,terms)
           VALUES(%s,%s,%s,%s,%s,%s,'assigned',%s)""",
        (
            attempt_id,
            actor["workspace_id"],
            assignment["id"],
            task["id"],
            agent_id,
            sequence,
            Jsonb(terms),
        ),
    )
    conn.execute(
        "UPDATE assignment SET active_attempt_id=%s, updated_at=now(), updated_by=%s WHERE id=%s",
        (attempt_id, actor["id"], assignment["id"]),
    )
    updated = bump_task(
        conn,
        task["id"],
        status="planned",
        assignee_id=agent_id,
        blocked_reason=None,
        completed_at=None,
    )
    attempt = load_attempt(conn, actor["workspace_id"], attempt_id)
    if live:
        close_pending(conn, actor, updated, live, now_reason, attempt_id)
    write_event(
        conn,
        actor["id"],
        updated,
        "assignment.assign",
        attempt_id,
        {
            "agent_id": str(agent_id),
            "previous_attempt_id": str(live["id"]) if live else None,
            "reason": now_reason,
        },
    )
    data = transition_result(conn, actor, updated, attempt)
    if body.get("review_reservation"):
        slot = reservations.create_on_assign(
            conn, actor, secret, updated, attempt, body["review_reservation"]
        )
        data["review_reservation"] = slot
        data["_versions"].append(
            dict(resource_type="interval", id=slot["id"], version=slot["version"])
        )
    return data


def require_current_executor(conn, actor, task, assignment, attempt):
    if actor["role"] != "executor" or actor["state"] != "active":
        fail(403, "FORBIDDEN")
    if actor["agents_suspended"]:
        fail(403, "ACCOUNT_SUSPENDED")
    if not can_read_terms(conn, actor, task):
        fail(404, "NOT_FOUND")
    if (
        not assignment
        or attempt["assignment_id"] != assignment["id"]
        or attempt["task_id"] != task["id"]
    ):
        fail(404, "NOT_FOUND")
    if attempt["agent_id"] != actor["id"]:
        fail(404, "NOT_FOUND")
    if assignment["active_attempt_id"] != attempt["id"] or attempt["state"] not in ACTIVE:
        fail(409, "ATTEMPT_CLOSED")
    grants = grants_for(conn, actor["id"])
    if not allowed(
        grants,
        "report_progress",
        assigned=True,
        **grant_kwargs(actor, task),
    ):
        fail(404, "NOT_FOUND")


def transition(conn, actor, operation, args):
    args = validate_transition_args(operation, args)
    lock_workspace(conn, actor["workspace_id"])
    actor = load_actor(conn, actor["id"])
    task = load_visible_task(conn, actor, args["task_id"], True)
    assignment = load_assignment(conn, actor["workspace_id"], task["id"], True)
    attempt = load_attempt(conn, actor["workspace_id"], args["attempt_id"], True)
    if not attempt or attempt["task_id"] != task["id"]:
        fail(404, "NOT_FOUND")
    require_current_executor(conn, actor, task, assignment, attempt)
    require_open_task(task)
    check_version(task, args["expected_version"])
    action = args["action"]
    task_fields = {}
    event = operation + "." + action
    if operation == "accept_task":
        if attempt["state"] != "assigned":
            fail(409, "INVALID_TRANSITION")
        if action == "accept":
            project_id, revision = snapshot_context(conn, task)
            conn.execute(
                """UPDATE attempt SET state='accepted', accepted_at=now(),
                   used_project_id=%s, project_context_version=%s WHERE id=%s""",
                (project_id, revision, attempt["id"]),
            )
            task_fields = {"status": "planned", "blocked_reason": None}
        else:
            close_attempt(conn, attempt, args["reason"])
            conn.execute(
                "UPDATE assignment SET active_attempt_id=NULL, updated_at=now() WHERE id=%s",
                (assignment["id"],),
            )
            task_fields = {
                "status": "blocked",
                "blocked_reason": args["reason"],
            }
    elif action == "start":
        if attempt["state"] != "accepted":
            fail(409, "INVALID_TRANSITION")
        conn.execute(
            """UPDATE attempt SET state='working', started_at=now(), last_progress_at=now()
               WHERE id=%s""",
            (attempt["id"],),
        )
        task_fields = {"status": "working", "blocked_reason": None}
    elif action == "update":
        if attempt["state"] not in UPDATE_STATES:
            fail(409, "INVALID_TRANSITION")
        sets = ["last_progress_at=now()"]
        values = []
        if "progress_percent" in args:
            sets.append("progress_percent=%s")
            values.append(args["progress_percent"])
        if "progress_md" in args:
            sets.append("progress_md=%s")
            values.append(args["progress_md"])
        values.append(attempt["id"])
        conn.execute(f"UPDATE attempt SET {', '.join(sets)} WHERE id=%s", values)
    elif action == "pause":
        if attempt["state"] != "working":
            fail(409, "INVALID_TRANSITION")
        conn.execute(
            """UPDATE attempt SET state='paused', stop_reason=%s, last_progress_at=now()
               WHERE id=%s""",
            (args["reason"], attempt["id"]),
        )
        task_fields = {"status": "paused"}
    elif action == "resume":
        if attempt["state"] not in ("paused", "rework"):
            fail(409, "INVALID_TRANSITION")
        conn.execute(
            """UPDATE attempt SET state='working', stop_reason=NULL, last_progress_at=now()
               WHERE id=%s""",
            (attempt["id"],),
        )
        task_fields = {"status": "working", "blocked_reason": None}
    else:
        if attempt["state"] not in FAIL_STATES:
            fail(409, "INVALID_TRANSITION")
        close_attempt(conn, attempt, args["reason"])
        conn.execute(
            "UPDATE assignment SET active_attempt_id=NULL, updated_at=now() WHERE id=%s",
            (assignment["id"],),
        )
        task_fields = {"status": "blocked", "blocked_reason": args["reason"]}
    updated = (
        bump_task(conn, task["id"], **task_fields) if task_fields else bump_task(conn, task["id"])
    )
    fresh = load_attempt(conn, actor["workspace_id"], attempt["id"])
    if fresh["state"] == "closed":
        close_pending(conn, actor, updated, attempt, args["reason"])
    write_event(
        conn,
        actor["id"],
        updated,
        event,
        attempt["id"],
        {
            key: args[key]
            for key in ("action", "reason", "progress_percent", "progress_md")
            if key in args
        },
    )
    return transition_result(conn, actor, updated, fresh)


def cancel_attempt(conn, actor, task_id, attempt_id, body):
    body = validate_cancel_body(body)
    lock_workspace(conn, actor["workspace_id"])
    actor = load_actor(conn, actor["id"])
    if actor["role"] != "owner" or actor["state"] != "active":
        fail(403, "FORBIDDEN")
    task = load_visible_task(conn, actor, task_id, True)
    require_open_task(task)
    check_version(task, body["expected_version"])
    assignment = load_assignment(conn, actor["workspace_id"], task["id"], True)
    attempt = load_attempt(conn, actor["workspace_id"], attempt_id, True)
    if not assignment or not attempt or attempt["task_id"] != task["id"]:
        fail(404, "NOT_FOUND")
    if assignment["active_attempt_id"] != attempt["id"] or attempt["state"] not in ACTIVE:
        fail(409, "ATTEMPT_CLOSED")
    close_attempt(conn, attempt, body["reason"])
    conn.execute(
        "UPDATE assignment SET active_attempt_id=NULL, updated_at=now(), updated_by=%s WHERE id=%s",
        (actor["id"], assignment["id"]),
    )
    updated = bump_task(conn, task["id"], status="blocked", blocked_reason=body["reason"])
    fresh = load_attempt(conn, actor["workspace_id"], attempt["id"])
    close_pending(conn, actor, updated, attempt, body["reason"])
    write_event(
        conn, actor["id"], updated, "attempt.cancel", attempt["id"], {"reason": body["reason"]}
    )
    return transition_result(conn, actor, updated, fresh)


def can_read_attempt(conn, actor, task, attempt):
    if actor["role"] == "owner" and actor["state"] == "active":
        return True
    if can_read_task(conn, actor, task):
        return True
    return can_read_terms(conn, actor, task) and attempt["agent_id"] == actor["id"]


def read_assignment(conn, actor, task_id):
    task = load_visible_task(conn, actor, task_id)
    assignment = load_assignment(conn, actor["workspace_id"], task["id"])
    if not assignment:
        fail(404, "NOT_FOUND")
    live = current_attempt(conn, assignment)
    if actor["role"] != "owner" and not can_read_task(conn, actor, task):
        if not live or live["agent_id"] != actor["id"]:
            fail(404, "NOT_FOUND")
    data = present_assignment(conn, actor, task, assignment)
    data["attempt"] = present_attempt(conn, actor, task, live) if live else None
    if actor["role"] == "owner":
        from axis_core.calendar import present_all

        rows = conn.execute(
            """SELECT * FROM calendar_interval WHERE task_id=%s AND assignment_id=%s
               AND kind='review' AND state='active' AND review_binding<>'finished'
               ORDER BY starts_at,id""",
            (task["id"], assignment["id"]),
        ).fetchall()
        data["review_reservations"] = present_all(conn, rows)
    return data


def read_attempt(conn, actor, task_id, attempt_id):
    task = load_visible_task(conn, actor, task_id)
    attempt = load_attempt(conn, actor["workspace_id"], attempt_id)
    if (
        not attempt
        or attempt["task_id"] != task["id"]
        or not can_read_attempt(conn, actor, task, attempt)
    ):
        fail(404, "NOT_FOUND")
    return present_attempt(conn, actor, task, attempt)


def list_attempts(conn, actor, task_id, limit, cursor, secret):
    page_limit(limit)
    task = load_visible_task(conn, actor, task_id)
    wid = actor["workspace_id"]
    snapshot = conn.execute(
        "SELECT access_revision, clock_timestamp() AS now FROM workspace WHERE id=%s", (wid,)
    ).fetchone()
    keys = {"actor", "after", "after_id", "as_of", "revision", "task", "workspace"}
    if cursor:
        payload = _decode_cursor(cursor, secret, keys)
        if (
            payload["revision"] != snapshot["access_revision"]
            or payload["task"] != str(task["id"])
            or payload["workspace"] != str(wid)
            or payload["actor"] != str(actor["id"])
        ):
            fail(422, "INVALID_CURSOR")
        as_of, after, after_id = payload["as_of"], payload["after"], payload["after_id"]
    else:
        as_of, after, after_id = snapshot["now"].isoformat(), None, None
    sql = """SELECT * FROM attempt WHERE workspace_id=%s AND task_id=%s AND assigned_at<=%s"""
    args = [wid, task["id"], as_of]
    if actor["role"] != "owner" and not can_read_task(conn, actor, task):
        sql += " AND agent_id=%s"
        args.append(actor["id"])
    if after_id:
        sql += " AND (sequence_no, id) > (%s, %s)"
        args.extend((after, after_id))
    rows = conn.execute(sql + " ORDER BY sequence_no, id LIMIT %s", (*args, limit + 1)).fetchall()
    visible = [row for row in rows if can_read_attempt(conn, actor, task, row)]
    truncated = len(rows) > limit
    page = visible[:limit]
    next_cursor = None
    if truncated:
        last = rows[limit - 1]
        next_cursor = _encode_cursor(
            {
                "actor": str(actor["id"]),
                "after": last["sequence_no"],
                "after_id": str(last["id"]),
                "as_of": as_of,
                "revision": snapshot["access_revision"],
                "task": str(task["id"]),
                "workspace": str(wid),
            },
            secret,
        )
    return {
        "items": [present_attempt(conn, actor, task, row) for row in page],
        "next_cursor": next_cursor,
        "truncated": truncated,
        "as_of": as_of,
    }


@router.get("/tasks/{task_id}/assignment")
def get_assignment(task_id: str, request: Request):
    with db.connection() as conn:
        user = owner(conn, request)
        actor = prepare_actor(conn, user["user_id"], True)
        return read_assignment(conn, actor, task_id)


@router.post("/tasks/{task_id}/assign", status_code=201)
def post_assign(task_id: str, request: Request, response: Response, body: dict):
    validate_assign_body(body)
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor = load_actor(conn, user["user_id"])

        def execute():
            return assign(conn, actor, task_id, body, request.cookies["__Host-axis_session"])

        result = db.command(conn, actor["id"], request, body, execute)
        attempt = result["data"].get("attempt") or {}
        if attempt.get("id"):
            response.headers["Location"] = "/api/v1/tasks/" + task_id + "/attempts/" + attempt["id"]
        return result


@router.get("/tasks/{task_id}/attempts")
def get_attempts(task_id: str, request: Request, limit: int = 20, cursor: str | None = None):
    with db.connection() as conn:
        user = owner(conn, request)
        actor = prepare_actor(conn, user["user_id"], True)
        return list_attempts(
            conn, actor, task_id, limit, cursor, request.cookies.get("__Host-axis_session") or ""
        )


@router.get("/tasks/{task_id}/attempts/{attempt_id}")
def get_attempt(task_id: str, attempt_id: str, request: Request):
    parse_uuid(attempt_id)
    with db.connection() as conn:
        user = owner(conn, request)
        actor = prepare_actor(conn, user["user_id"], True)
        return read_attempt(conn, actor, task_id, attempt_id)


@router.post("/tasks/{task_id}/attempts/{attempt_id}/cancel")
def post_cancel(task_id: str, attempt_id: str, request: Request, body: dict):
    validate_cancel_body(body)
    parse_uuid(attempt_id)
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor = load_actor(conn, user["user_id"])

        def execute():
            return cancel_attempt(conn, actor, task_id, attempt_id, body)

        return db.command(conn, actor["id"], request, body, execute)
