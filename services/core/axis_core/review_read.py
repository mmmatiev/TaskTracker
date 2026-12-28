"""MCP reads for decisions, result versions, closed-attempt answers and review reservation."""

from datetime import datetime

from fastapi import HTTPException

from axis_core.decisions import decision_dto, result_dto
from axis_core.assignments import can_read_terms
from axis_core.projects import (
    _decode_cursor,
    _encode_cursor,
    fail,
    page_limit,
    parse_uuid,
)
from axis_core.tasks import can_read_task

CLOSED = ("done", "closed")


def _iso(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _uid(value):
    return str(value) if value is not None else None


def _reset():
    raise HTTPException(410, detail="RESET_REQUIRED")


def _own_attempt(attempt, actor):
    return bool(attempt) and str(attempt["agent_id"]) == str(actor["id"])


def closed_own(attempt, actor):
    return _own_attempt(attempt, actor) and attempt.get("state") in CLOSED


def _snap(conn, workspace_id):
    return conn.execute(
        "SELECT access_revision, clock_timestamp() AS now FROM workspace WHERE id=%s",
        (workspace_id,),
    ).fetchone()


def _as_of(value, fallback):
    if value is None:
        return _iso(fallback)
    return _iso(value)


def _page(conn, actor, task, kind, limit, cursor, secret, as_of, extra, fetch, reset):
    page_limit(limit)
    snap = _snap(conn, actor["workspace_id"])
    keys = {
        "actor",
        "after",
        "after_id",
        "as_of",
        "attempt",
        "kind",
        "own",
        "revision",
        "task",
        "workspace",
    }
    own = extra["own"]
    attempt = extra["attempt"]
    if cursor:
        try:
            payload = _decode_cursor(cursor, secret, keys)
        except HTTPException:
            if reset:
                _reset()
            raise
        if (
            payload["revision"] != snap["access_revision"]
            or payload["task"] != str(task["id"])
            or payload["workspace"] != str(actor["workspace_id"])
            or payload["actor"] != str(actor["id"])
            or payload["kind"] != kind
            or payload["attempt"] != attempt
            or payload["own"] != own
        ):
            if reset:
                _reset()
            fail(422, "INVALID_CURSOR")
        as_of, after, after_id = payload["as_of"], payload["after"], payload["after_id"]
    else:
        as_of, after, after_id = _as_of(as_of, snap["now"]), None, None
    rows = fetch(as_of, after, after_id, limit + 1)
    truncated = len(rows) > limit
    next_cursor = None
    if truncated:
        last = rows[limit - 1]
        next_cursor = _encode_cursor(
            {
                "actor": str(actor["id"]),
                "after": _iso(last["created_at"]),
                "after_id": str(last["id"]),
                "as_of": as_of,
                "attempt": attempt,
                "kind": kind,
                "own": own,
                "revision": snap["access_revision"],
                "task": str(task["id"]),
                "workspace": str(actor["workspace_id"]),
            },
            secret,
        )
    return rows[:limit], next_cursor, truncated, as_of


def _decision_rows(conn, actor, task, attempt_id, own, as_of, after, after_id, limit):
    sql = """SELECT d.* FROM decision d
             JOIN attempt a ON a.workspace_id=d.workspace_id AND a.id=d.attempt_id
             WHERE d.workspace_id=%s AND d.task_id=%s AND d.created_at<=%s"""
    args = [actor["workspace_id"], task["id"], as_of]
    if attempt_id:
        sql += " AND d.attempt_id=%s"
        args.append(attempt_id)
    if own:
        sql += " AND a.agent_id=%s AND (d.from_user_id=%s OR d.to_user_id=%s)"
        args.extend((actor["id"], actor["id"], actor["id"]))
    if after_id:
        sql += " AND (d.created_at, d.id) > (%s, %s)"
        args.extend((after, after_id))
    return conn.execute(sql + " ORDER BY d.created_at, d.id LIMIT %s", (*args, limit)).fetchall()


def _result_rows(conn, actor, task, attempt_id, as_of, after, after_id, limit):
    sql = """SELECT * FROM result_version
             WHERE workspace_id=%s AND task_id=%s AND created_at<=%s"""
    args = [actor["workspace_id"], task["id"], as_of]
    if attempt_id:
        sql += " AND attempt_id=%s"
        args.append(attempt_id)
    if after_id:
        sql += " AND (created_at, id) > (%s, %s)"
        args.extend((after, after_id))
    return conn.execute(sql + " ORDER BY created_at, id LIMIT %s", (*args, limit)).fetchall()


def page_decisions(
    conn,
    actor,
    task,
    limit,
    cursor,
    secret,
    as_of=None,
    attempt_id=None,
    own_only=False,
    reset=False,
):
    if not can_read_terms(conn, actor, task):
        fail(404, "NOT_FOUND")
    own = own_only or not can_read_task(conn, actor, task)
    if own and not attempt_id:
        fail(404, "NOT_FOUND")
    extra = {"own": own, "attempt": _uid(attempt_id)}
    rows, next_cursor, truncated, as_of = _page(
        conn,
        actor,
        task,
        "decisions",
        limit,
        cursor,
        secret,
        as_of,
        extra,
        lambda stamp, after, after_id, take: _decision_rows(
            conn, actor, task, attempt_id, own, stamp, after, after_id, take
        ),
        reset,
    )
    return {
        "items": [decision_dto(row) for row in rows],
        "next_cursor": next_cursor,
        "truncated": truncated,
        "as_of": as_of,
    }


def page_results(
    conn, actor, task, limit, cursor, secret, as_of=None, attempt_id=None, reset=False
):
    if not can_read_task(conn, actor, task):
        fail(404, "NOT_FOUND")
    extra = {"own": False, "attempt": _uid(attempt_id)}
    rows, next_cursor, truncated, as_of = _page(
        conn,
        actor,
        task,
        "results",
        limit,
        cursor,
        secret,
        as_of,
        extra,
        lambda stamp, after, after_id, take: _result_rows(
            conn, actor, task, attempt_id, stamp, after, after_id, take
        ),
        reset,
    )
    return {
        "items": [result_dto(row) for row in rows],
        "next_cursor": next_cursor,
        "truncated": truncated,
        "as_of": as_of,
    }


def exact_result(conn, actor, task, result_version_id):
    if not can_read_task(conn, actor, task):
        fail(404, "NOT_FOUND")
    row = conn.execute(
        """SELECT * FROM result_version
           WHERE workspace_id=%s AND task_id=%s AND id=%s""",
        (actor["workspace_id"], task["id"], parse_uuid(result_version_id)),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    return result_dto(row)


def wants_attempt_decisions(args, attempt, actor):
    parts = args.get("parts")
    if isinstance(parts, str):
        parts = [part.strip() for part in parts.split(",") if part.strip()]
    section = args.get("section")
    only = parts == ["decisions"] or (section == "decisions" and (parts in (None, ["decisions"])))
    return bool(only and closed_own(attempt, actor) and args.get("attempt_id"))
