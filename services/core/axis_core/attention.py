"""The owner's queue is derived from live tasks and attempts. No notification jobs."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from uuid import uuid5

from fastapi import APIRouter, Request
from axis_core import db, preferences
from axis_core.calendar_time import _sign, _unsign, raise_reset
from axis_core.projects import due_json, fail, page_limit, prepare_actor

router = APIRouter()
NEVER = datetime.max.replace(tzinfo=timezone.utc)


def deadline(due):
    if not due:
        return NEVER
    if due["kind"] == "datetime":
        return datetime.fromisoformat(due["at"].replace("Z", "+00:00"))
    day = datetime.fromisoformat(due["date"])
    if day.date() == datetime.max.date():
        return NEVER
    return (day + timedelta(days=1)).replace(tzinfo=ZoneInfo(due["timezone"]))


def items(conn, actor, as_of):
    rows = conn.execute(
        """SELECT t.id,t.title,t.version,t.project_id,t.due_at,t.due_date,t.due_timezone,
       a.id AS attempt_id,a.agent_id,a.state,a.assigned_at,a.accepted_at,a.started_at,a.last_progress_at,a.ended_at,
       a.terms->>'update_interval_minutes' AS minutes,u.display_name,u.state AS account,
       d.id AS decision_id,d.kind,d.created_at,d.due,d.blocking,left(d.text_md,160) AS preview,
       CASE WHEN a.ended_at IS NOT NULL THEN (
         SELECT h.action FROM history_event h WHERE h.attempt_id=a.id AND h.action IN
           ('report_progress.fail','accept_task.decline','review.reject','attempt.cancel')
           ORDER BY h.occurred_at DESC LIMIT 1) END AS closed_by
       FROM task t JOIN assignment s ON s.task_id=t.id
       JOIN LATERAL (SELECT * FROM attempt WHERE assignment_id=s.id ORDER BY sequence_no DESC LIMIT 1) a ON true
       JOIN app_user u ON u.id=a.agent_id
       LEFT JOIN decision d ON d.attempt_id=a.id AND d.to_user_id=%s AND d.status='open' AND d.created_at<=%s
       WHERE t.workspace_id=%s AND t.deleted_at IS NULL AND t.archived_at IS NULL AND t.status NOT IN ('done','cancelled')
       AND (s.active_attempt_id=a.id OR (t.status='blocked' AND t.assignee_id=a.agent_id AND a.state='closed'))""",
        (actor["id"], as_of, actor["workspace_id"]),
    ).fetchall()
    queue = []
    seen = set()
    for r in rows:
        aid = r["attempt_id"]
        common = dict(
            task_id=str(r["id"]),
            attempt_id=str(aid),
            project_id=str(r["project_id"]) if r["project_id"] else None,
            title=r["title"],
            task_version=r["version"],
            agent_id=str(r["agent_id"]),
            agent_name=r["display_name"],
        )
        task_due = due_json(r)
        if r["decision_id"]:
            uid = str(r["decision_id"])
            kind = "result" if r["kind"] == "review" else r["kind"]
            queue.append(
                dict(
                    common,
                    kind=kind,
                    reason_code=kind,
                    decision_id=uid,
                    subject_id=uid,
                    blocking=r["blocking"],
                    waiting_since=r["created_at"].isoformat(),
                    due=r["due"] or task_due,
                    preview=r["preview"],
                )
            )
        if aid in seen or r["state"] == "review":
            continue
        seen.add(aid)
        last = r["last_progress_at"] or r["started_at"] or r["accepted_at"] or r["assigned_at"]
        problems = []
        if r["ended_at"]:
            reason = {
                "review.reject": "rejected",
                "accept_task.decline": "declined",
                "report_progress.fail": "failed",
            }.get(r["closed_by"], "cancelled")
            problems.append((reason, r["ended_at"]))
        else:
            if deadline(task_due) <= as_of:
                problems.append(("overdue", deadline(task_due)))
            if r["account"] != "active" or actor.get("agents_suspended"):
                problems.append(("unavailable", last))
            elif (
                r["minutes"]
                and r["state"] in ("working", "accepted")
                and (as_of - last).total_seconds() >= 60 * int(r["minutes"])
            ):
                problems.append(("stale", last))
        for reason, since in problems:
            queue.append(
                dict(
                    common,
                    kind="problem",
                    reason_code=reason,
                    subject_id=str(uuid5(aid, reason)),
                    decision_id=None,
                    waiting_since=since.isoformat(),
                    due=task_due,
                    blocking=False,
                )
            )
    return sorted(
        queue,
        key=lambda r: (
            not r["blocking"],
            deadline(r["due"]),
            datetime.fromisoformat(r["waiting_since"]),
            r["subject_id"],
        ),
    )


@router.get("/attention")
def attention(
    request: Request, kind: str | None = None, limit: int = 50, cursor: str | None = None
):
    if kind not in (None, "result", "question", "problem", "reschedule"):
        fail(422, "VALIDATION_ERROR")
    page_limit(limit)
    with db.connection() as conn:
        user = preferences.require_owner_stream(conn, request)
        actor = prepare_actor(conn, user["user_id"])
        secret = request.cookies["__Host-axis_session"]
        tape = preferences.read_tape(conn, actor["workspace_id"])
        scope = [
            "attention",
            str(actor["id"]),
            kind,
            tape["change_position"],
            tape["access_revision"],
        ]
        after = None
        if cursor:
            token = _unsign(cursor, secret, 4096)
            if not token or token.get("scope") != scope:
                raise_reset()
            as_of = datetime.fromisoformat(token["as_of"])
            after = token["after"]
        else:
            as_of = datetime.now(timezone.utc)
        queue = [i for i in items(conn, actor, as_of) if not kind or i["kind"] == kind]
        if after:
            index = next((n for n, item in enumerate(queue) if item["subject_id"] == after), None)
            if index is None:
                raise_reset()
            queue = queue[index + 1 :]
        nxt = None
        if len(queue) > limit:
            nxt = _sign(
                dict(scope=scope, as_of=as_of.isoformat(), after=queue[limit - 1]["subject_id"]),
                secret,
            )
        return dict(
            items=queue[:limit], next_cursor=nxt, truncated=bool(nxt), as_of=as_of.isoformat()
        )
