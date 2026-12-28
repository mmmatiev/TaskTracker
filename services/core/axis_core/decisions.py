"""Questions and versioned submissions share the task's optimistic lock."""

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from axis_core import assignments as a, db, tasks
from axis_core.http import OpenDependents
from axis_core.projects import (
    _decode_cursor,
    _encode_cursor,
    check_version,
    fail,
    load_actor,
    owner,
    page_limit,
    parse_due,
    parse_sources,
    parse_uuid,
    text_ok,
)

from axis_core import reservations, calendar

router = APIRouter()
STATES = {
    "answer": "answered",
    "accept": "accepted",
    "reject": "rejected",
    "cancel": "cancelled",
    "rework": "rework",
}


def decision_dto(row):
    return jsonable_encoder(row, exclude={"workspace_id", "interval_id"})


def result_dto(row):
    return jsonable_encoder(row, exclude={"workspace_id"})


def changed(conn, actor, task, row, action):
    db.record_change(
        conn,
        "decision",
        row["id"],
        task["version"],
        task_id=task["id"],
        attempt_id=row["attempt_id"],
    )
    refs = {k: str(row[k]) for k in ("attempt_id", "result_version_id") if row[k]}
    tasks.write_history(conn, actor["id"], task, action, {**refs, "decision_id": str(row["id"])})


def respond(conn, actor, row, outcome, **details):
    response = dict(
        actor_id=str(actor["id"]),
        at=datetime.now(timezone.utc).isoformat(),
        outcome=outcome,
        text_md=details.get("text_md"),
        option_id=details.get("option_id"),
        reason=details.get("reason"),
    )
    return conn.execute(
        """UPDATE decision SET status=%s,response=%s
                        WHERE id=%s AND status='open' RETURNING *""",
        (STATES[outcome], Jsonb(response), row["id"]),
    ).fetchone()


def cancel_pending(conn, actor, task, attempt_id, reason, kind=None):
    rows = conn.execute(
        """SELECT * FROM decision WHERE task_id=%s AND attempt_id=%s AND status='open'
                             AND (%s::text IS NULL OR kind=%s) FOR UPDATE""",
        (task["id"], attempt_id, kind, kind),
    ).fetchall()
    for row in rows:
        cancelled = respond(conn, actor, row, "cancel", reason=reason)
        changed(conn, actor, task, cancelled, row["kind"] + ".cancel")


def transition(conn, actor, operation, body):
    task = a.load_visible_task(conn, actor, body["task_id"], True)
    assignment = a.load_assignment(conn, actor["workspace_id"], task["id"], True)
    attempt = a.load_attempt(conn, actor["workspace_id"], body["attempt_id"], True)
    a.require_current_executor(conn, actor, task, assignment, attempt)
    a.require_open_task(task)
    check_version(task, body["expected_version"])
    aid = attempt["id"]
    proposal = None
    result = None
    fields = {}
    options = []
    if operation == "submit_result":
        kind = "review"
        replacing = body.get("replaces_result_version_id")
        if attempt["state"] == "review":
            if str(attempt["current_result_version_id"]) != replacing:
                fail(409, "STALE_RESULT")
        elif attempt["state"] != "working" or replacing is not None:
            fail(409, "INVALID_TRANSITION")
        result = conn.execute(
            """INSERT INTO result_version(workspace_id,task_id,attempt_id,author_id,number,body_md,links)
           SELECT %s,%s,%s,%s,coalesce(max(number),0)+1,%s,%s FROM result_version WHERE attempt_id=%s RETURNING *""",
            (
                actor["workspace_id"],
                task["id"],
                aid,
                actor["id"],
                body["body_md"],
                Jsonb(parse_sources(body.get("links"), actor["id"])),
                aid,
            ),
        ).fetchone()
        conn.execute(
            """UPDATE attempt SET state='review',current_result_version_id=%s,last_progress_at=now() WHERE id=%s""",
            (result["id"], aid),
        )
        fields = dict(status="review", blocked_reason=None)
    elif body["kind"] == "reschedule":
        kind = "reschedule"
        proposal = reservations.proposal(conn, actor, task, attempt, body)
    else:
        kind = body["kind"]
        if parse_uuid(body["to_user_id"], 422) != actor["owner_id"]:
            fail(403, "FORBIDDEN")
        if attempt["state"] not in ("accepted", "working", "waiting", "paused", "rework"):
            fail(409, "INVALID_TRANSITION")
        if body["blocking"]:
            if attempt["state"] not in ("working", "waiting"):
                fail(409, "INVALID_TRANSITION")
            conn.execute("UPDATE attempt SET state='waiting' WHERE id=%s", (aid,))
            fields = dict(status="blocked", blocked_reason="Ожидается ответ владельца")
        options = [dict(id=str(uuid4()), label=item["label"]) for item in body.get("options", [])]
    task = tasks.bump_task(conn, task["id"], **fields)
    if result and replacing:
        cancel_pending(conn, actor, task, aid, "result_replaced", "review")
    if result:
        reservations.on_submission(conn, actor, task, attempt, result["id"])
    due = body.get("due")
    if due:
        parse_due(due)
    row = conn.execute(
        """INSERT INTO decision(workspace_id,task_id,attempt_id,kind,from_user_id,to_user_id,
                        blocking,text_md,options,due,result_version_id,interval_id,proposal)
                        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (
            actor["workspace_id"],
            task["id"],
            aid,
            kind,
            actor["id"],
            actor["owner_id"],
            body.get("blocking", False),
            body.get("text_md"),
            Jsonb(options),
            Jsonb(due) if due else None,
            result["id"] if result else None,
            body.get("interval_id"),
            Jsonb(proposal) if proposal else None,
        ),
    ).fetchone()
    changed(conn, actor, task, row, "submit_result" if result else kind + ".open")
    data = a.transition_result(conn, actor, task, a.load_attempt(conn, actor["workspace_id"], aid))
    data["decision"] = decision_dto(row)
    if result:
        data["result"] = (
            result_dto(result)
            if tasks.can_read_task(conn, actor, task)
            else {"id": str(result["id"])}
        )
    return data


def get_row(conn, user, uid, lock=False):
    row = conn.execute(
        "SELECT * FROM decision WHERE workspace_id=%s AND id=%s" + (" FOR UPDATE" if lock else ""),
        (user["workspace_id"], parse_uuid(uid)),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    return row


def resolve(conn, actor, uid, body):
    row = get_row(conn, actor, uid, True)
    aid = row["attempt_id"]
    if row["to_user_id"] != actor["id"] or aid != parse_uuid(body.get("attempt_id"), 422):
        fail(404, "NOT_FOUND")
    task = a.load_visible_task(conn, actor, row["task_id"], True)
    assignment = a.load_assignment(conn, actor["workspace_id"], task["id"], True)
    attempt = a.load_attempt(conn, actor["workspace_id"], aid, True)
    kind = row["kind"]
    if kind == "review":
        rid = parse_uuid(body.get("result_version_id"), 422)
        if rid != row["result_version_id"] or rid != attempt["current_result_version_id"]:
            fail(409, "STALE_RESULT")
    if row["status"] != "open":
        fail(409, "DECISION_CLOSED")
    if assignment["active_attempt_id"] != aid or attempt["state"] not in a.ACTIVE:
        fail(409, "ATTEMPT_CLOSED")
    a.require_open_task(task)
    check_version(task, body.get("expected_version"))
    outcome = body.get("outcome")
    text, option, reason = body.get("text_md"), body.get("option_id"), body.get("reason")
    extra = {
        "answer": {"text_md", "option_id"},
        "cancel": {"reason"},
        "accept": {"active_children_policy"},
        "rework": {"text_md"},
        "reject": {"reason"},
    }
    allowed = {"expected_version", "attempt_id", "outcome"}
    if kind == "review":
        allowed.add("result_version_id")
    elif kind == "reschedule" and outcome == "accept":
        extra["accept"] = {"expected_interval_version"}
    if not isinstance(outcome, str) or outcome not in extra or set(body) - allowed - extra[outcome]:
        fail(422, "VALIDATION_ERROR")
    if (
        outcome in ("reject", "cancel")
        and (kind != "reschedule" or reason is not None)
        and not text_ok(reason, empty=False)
    ):
        fail(422, "VALIDATION_ERROR")
    fields = {}
    terminal = False
    moved = None
    if kind == "question":
        if outcome == "answer":
            if option is None and not text_ok(text, empty=False):
                fail(422, "VALIDATION_ERROR")
            if option is not None and (
                text is not None or not any(o["id"] == option for o in row["options"])
            ):
                fail(422, "VALIDATION_ERROR")
        elif outcome != "cancel":
            fail(422, "VALIDATION_ERROR")
        if (
            row["blocking"]
            and not conn.execute(
                """SELECT 1 FROM decision WHERE attempt_id=%s AND id<>%s
                      AND status='open' AND blocking LIMIT 1""",
                (aid, row["id"]),
            ).fetchone()
        ):
            conn.execute("UPDATE attempt SET state='paused' WHERE id=%s", (aid,))
            fields = dict(status="paused", blocked_reason=None)
    elif kind == "reschedule":
        if outcome == "accept":
            if not reservations.can_see_reservation(
                conn, load_actor(conn, row["from_user_id"]), task, attempt
            ):
                fail(403, "FORBIDDEN")
            moved = reservations.accept_proposal(conn, actor, task, attempt, row, body)
        elif outcome not in ("reject", "cancel"):
            fail(422, "VALIDATION_ERROR")
    elif kind == "review":
        if attempt["state"] != "review":
            fail(409, "INVALID_TRANSITION")
        if outcome == "rework":
            if not text_ok(text, empty=False):
                fail(422, "VALIDATION_ERROR")
            conn.execute("UPDATE attempt SET state='rework' WHERE id=%s", (aid,))
            fields = dict(status="paused", blocked_reason=None)
        elif outcome in ("accept", "reject"):
            terminal = True
            if outcome == "accept":
                kids = tasks.open_children(conn, task["id"])
                policy = body.get("active_children_policy")
                if policy not in (None, "complete_parent_only", "leave_open"):
                    fail(422, "VALIDATION_ERROR")
                if kids and policy is None:
                    raise OpenDependents([tasks.summary_dto(child) for child in kids])
                if kids and policy == "leave_open":
                    return dict(
                        a.transition_result(conn, actor, task, attempt), decision=decision_dto(row)
                    )
                conn.execute("UPDATE attempt SET state='done',ended_at=now() WHERE id=%s", (aid,))
                fields = dict(
                    status="done", completed_at=datetime.now(timezone.utc), blocked_reason=None
                )
            else:
                a.close_attempt(conn, attempt, reason)
                fields = dict(status="blocked", blocked_reason=reason)
            conn.execute(
                "UPDATE assignment SET active_attempt_id=NULL,updated_at=now(),updated_by=%s WHERE id=%s",
                (actor["id"], assignment["id"]),
            )
        else:
            fail(422, "VALIDATION_ERROR")
    else:
        fail(409, "INVALID_TRANSITION")
    task = tasks.bump_task(conn, task["id"], **fields)
    row = respond(conn, actor, row, outcome, text_md=text, option_id=option, reason=reason)
    changed(conn, actor, task, row, kind + "." + outcome)
    if kind == "review":
        reservations.finish_review(conn, actor, task, attempt)
    if moved:
        calendar.remember(conn, actor["id"], task, "calendar.update", moved)
        reservations.cancel_proposals(conn, actor, task, moved["id"], "interval_changed")
    if terminal:
        cancel_pending(conn, actor, task, aid, "attempt_finished")
    return dict(
        a.transition_result(conn, actor, task, a.load_attempt(conn, actor["workspace_id"], aid)),
        decision=decision_dto(row),
    )


@router.post("/decisions/{decision_id}/resolve")
def post_resolution(decision_id: str, request: Request, body: dict):
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor = load_actor(conn, user["user_id"])
        return db.command(
            conn, actor["id"], request, body, lambda: resolve(conn, actor, decision_id, body)
        )


@router.get("/decisions/{decision_id}")
def get_decision(decision_id: str, request: Request):
    with db.connection() as conn:
        return decision_dto(get_row(conn, owner(conn, request), decision_id))


def page(conn, request, table, filters, limit, cursor):
    page_limit(limit)
    user = owner(conn, request)
    secret = request.cookies["__Host-axis_session"]
    scope = [table, str(user["user_id"]), filters]
    conditions = ["workspace_id=%s"]
    args = [user["workspace_id"]]
    for key, value in filters.items():
        if value is not None:
            if key.endswith("_id"):
                parse_uuid(value)
            conditions.append(key + "=%s")
            args.append(value)
    if cursor:
        token = _decode_cursor(cursor, secret, {"scope", "after", "id", "as_of"})
        if token["scope"] != scope:
            fail(422, "INVALID_CURSOR")
        conditions.append("(created_at,id)<(%s,%s)")
        args.extend([token["after"], token["id"]])
        now = token["as_of"]
    else:
        now = conn.execute("SELECT clock_timestamp() AS t").fetchone()["t"].isoformat()
    rows = conn.execute(
        f"SELECT * FROM {table} WHERE "
        + " AND ".join(conditions)
        + " AND created_at<=%s ORDER BY created_at DESC,id DESC LIMIT %s",
        (*args, now, limit + 1),
    ).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    nxt = None
    if more:
        nxt = _encode_cursor(
            dict(
                scope=scope,
                after=rows[-1]["created_at"].isoformat(),
                id=str(rows[-1]["id"]),
                as_of=now,
            ),
            secret,
        )
    present = decision_dto if table == "decision" else result_dto
    return dict(items=[present(r) for r in rows], next_cursor=nxt, truncated=more, as_of=now)


@router.get("/decisions")
def decisions(
    request: Request,
    kind: str | None = None,
    status: str | None = None,
    to_user_id: str | None = None,
    task_id: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
):
    if kind not in (None, "question", "review", "reschedule") or status not in (
        None,
        "open",
        *STATES.values(),
    ):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        return page(
            conn,
            request,
            "decision",
            dict(kind=kind, status=status, to_user_id=to_user_id, task_id=task_id),
            limit,
            cursor,
        )


RESULTS = "/tasks/{task_id}/attempts/{attempt_id}/results"


@router.get(RESULTS)
def results(
    request: Request, task_id: str, attempt_id: str, limit: int = 50, cursor: str | None = None
):
    with db.connection() as conn:
        user = owner(conn, request)
        attempt = a.load_attempt(conn, user["workspace_id"], parse_uuid(attempt_id))
        if not attempt or attempt["task_id"] != parse_uuid(task_id):
            fail(404, "NOT_FOUND")
        return page(
            conn,
            request,
            "result_version",
            dict(task_id=task_id, attempt_id=attempt_id),
            limit,
            cursor,
        )


@router.get(RESULTS + "/{result_id}")
def result(request: Request, task_id: str, attempt_id: str, result_id: str):
    with db.connection() as conn:
        user = owner(conn, request)
        row = conn.execute(
            "SELECT * FROM result_version WHERE workspace_id=%s AND task_id=%s AND attempt_id=%s AND id=%s",
            (
                user["workspace_id"],
                parse_uuid(task_id),
                parse_uuid(attempt_id),
                parse_uuid(result_id),
            ),
        ).fetchone()
        if not row:
            fail(404, "NOT_FOUND")
        return result_dto(row)
