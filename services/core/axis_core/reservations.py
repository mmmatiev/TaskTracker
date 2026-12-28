"""M5 review reservations, binding hooks and reschedule proposals."""

import uuid

from axis_core.calendar_time import (
    http_error,
    parse_moment,
    placement_warnings,
    zone_or_fail,
)
from axis_core.policy import allowed
from axis_core.projects import (
    fail,
    grants_for,
    name_ok,
    parse_uuid,
    text_ok,
    version_ok,
)
from axis_core.tasks import bump_task, load_task, require_live

LIVE = ("provisional", "bound", "needs_confirmation")
CREATE_FIELDS = {
    "allow_overlap",
    "attempt_id",
    "conflict_token",
    "description_md",
    "end_at",
    "expected_version",
    "kind",
    "participant_id",
    "result_version_id",
    "start_at",
    "task_id",
    "timezone",
    "title",
}
ASSIGN_FIELDS = {"allow_overlap", "end_at", "start_at", "timezone"}
BIND_FIELDS = {
    "attempt_id",
    "expected_interval_version",
    "expected_version",
    "result_version_id",
}
PROPOSAL_FIELDS = {
    "attempt_id",
    "due",
    "expected_interval_version",
    "expected_version",
    "interval_id",
    "kind",
    "proposed",
    "reason",
    "task_id",
}


def _cal():
    from axis_core import calendar

    return calendar


def cancel_proposals(conn, actor, task, interval_id, reason):
    from axis_core.decisions import changed, respond

    rows = conn.execute(
        "SELECT * FROM decision WHERE interval_id=%s AND status='open' FOR UPDATE", (interval_id,)
    ).fetchall()
    for row in rows:
        cancelled = respond(conn, actor, row, "cancel", reason=reason)
        changed(conn, actor, task, cancelled, "reschedule.cancel")


def _flag(body, field, default=False):
    if field not in body:
        return default
    if type(body[field]) is not bool:
        fail(422, "VALIDATION_ERROR")
    return body[field]


def _text(body, field):
    if field not in body or body[field] is None:
        return None
    if not text_ok(body[field]):
        fail(422, "VALIDATION_ERROR")
    stripped = body[field].strip()
    return stripped or None


def _token(body, allow_overlap):
    token = body.get("conflict_token")
    if token is not None and (not isinstance(token, str) or len(token) > 16000 or "\x00" in token):
        fail(422, "VALIDATION_ERROR")
    if token and not allow_overlap:
        fail(422, "VALIDATION_ERROR")
    return token


def _owner(actor):
    if actor["role"] != "owner" or actor["state"] != "active":
        fail(403, "FORBIDDEN")


def _iso(value):
    return value.isoformat() if value is not None else None


def validate_create(body):
    if not isinstance(body, dict) or set(body) - CREATE_FIELDS or body.get("kind") != "review":
        fail(422, "VALIDATION_ERROR")
    zone = zone_or_fail(body.get("timezone"))
    start = parse_moment(body.get("start_at"), zone)
    end = parse_moment(body.get("end_at"), zone)
    if end <= start:
        fail(422, "VALIDATION_ERROR")
    allow_overlap = _flag(body, "allow_overlap")
    title = body.get("title")
    if title is not None and not name_ok(title):
        fail(422, "VALIDATION_ERROR")
    if body.get("task_id") is None or body.get("attempt_id") is None:
        fail(422, "VALIDATION_ERROR")
    if not version_ok(body.get("expected_version")):
        fail(422, "VALIDATION_ERROR")
    result_id = body.get("result_version_id")
    return {
        "allow_overlap": allow_overlap,
        "attempt_id": parse_uuid(body.get("attempt_id"), 422),
        "conflict_token": _token(body, allow_overlap),
        "description_md": _text(body, "description_md"),
        "end": end,
        "expected_version": body["expected_version"],
        "kind": "review",
        "participant_id": parse_uuid(body.get("participant_id"), 422),
        "result_version_id": parse_uuid(result_id, 422) if result_id is not None else None,
        "start": start,
        "task_id": parse_uuid(body.get("task_id"), 422),
        "timezone": zone,
        "title": title.strip() if isinstance(title, str) else None,
    }


def validate_assign(body):
    if body is None:
        return None
    if not isinstance(body, dict) or set(body) - ASSIGN_FIELDS:
        fail(422, "VALIDATION_ERROR")
    zone = zone_or_fail(body.get("timezone"))
    start = parse_moment(body.get("start_at"), zone)
    end = parse_moment(body.get("end_at"), zone)
    if end <= start:
        fail(422, "VALIDATION_ERROR")
    allow_overlap = _flag(body, "allow_overlap")
    if allow_overlap:
        fail(422, "VALIDATION_ERROR")
    return {
        "allow_overlap": False,
        "conflict_token": None,
        "description_md": None,
        "end": end,
        "result_version_id": None,
        "start": start,
        "timezone": zone,
        "title": None,
    }


def validate_bind(body):
    if (
        not isinstance(body, dict)
        or set(body) - BIND_FIELDS
        or not version_ok(body.get("expected_version"))
        or not version_ok(body.get("expected_interval_version"))
        or body.get("attempt_id") is None
    ):
        fail(422, "VALIDATION_ERROR")
    result_id = body.get("result_version_id")
    if "result_version_id" in body and result_id is not None:
        result_id = parse_uuid(result_id, 422)
    elif "result_version_id" in body:
        result_id = None
    return {
        "attempt_id": parse_uuid(body.get("attempt_id"), 422),
        "expected_interval_version": body["expected_interval_version"],
        "expected_version": body["expected_version"],
        "result_version_id": result_id,
        "result_set": "result_version_id" in body,
    }


def _attempt(conn, workspace_id, attempt_id, lock=False):
    row = conn.execute(
        "SELECT * FROM attempt WHERE workspace_id=%s AND id=%s" + (" FOR UPDATE" if lock else ""),
        (workspace_id, attempt_id),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    return row


def _result(conn, workspace_id, result_id):
    row = conn.execute(
        "SELECT * FROM result_version WHERE workspace_id=%s AND id=%s",
        (workspace_id, result_id),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    return row


def _live_review(conn, workspace_id, attempt_id, lock=False):
    return conn.execute(
        """SELECT * FROM calendar_interval
           WHERE workspace_id=%s AND attempt_id=%s AND kind='review' AND state='active'
             AND review_binding = ANY(%s)
           """
        + ("FOR UPDATE" if lock else ""),
        (workspace_id, attempt_id, list(LIVE)),
    ).fetchone()


def _interval(conn, workspace_id, interval_id, lock=False):
    row = conn.execute(
        "SELECT * FROM calendar_interval WHERE workspace_id=%s AND id=%s"
        + (" FOR UPDATE" if lock else ""),
        (workspace_id, interval_id),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    return row


def _require_review(row):
    if row["kind"] != "review":
        fail(409, "INVALID_TRANSITION")
    if row["state"] != "active":
        http_error(409, "INVALID_TRANSITION", {"state": row["state"]})


def _require_live_attempt(attempt, task):
    if attempt["task_id"] != task["id"]:
        fail(404, "NOT_FOUND")
    if attempt["ended_at"] is not None or attempt["state"] in ("done", "closed"):
        fail(409, "ATTEMPT_CLOSED")


def _bind_result(conn, attempt, result_id):
    if result_id is None:
        return None
    result = _result(conn, attempt["workspace_id"], result_id)
    if result["attempt_id"] != attempt["id"] or result["task_id"] != attempt["task_id"]:
        fail(404, "NOT_FOUND")
    current = attempt["current_result_version_id"]
    if attempt["state"] != "review" or result["id"] != current:
        fail(409, "STALE_RESULT")
    return result["id"]


def _place(conn, actor, secret, task, spec, assignment_id, attempt, bump):
    cal = _cal()
    if spec["participant_id"] != actor["owner_id"]:
        fail(422, "VALIDATION_ERROR")
    cal.load_participant(conn, actor["workspace_id"], spec["participant_id"])
    if _live_review(conn, actor["workspace_id"], attempt["id"], True):
        fail(409, "INVALID_TRANSITION")
    result_id = _bind_result(conn, attempt, spec.get("result_version_id"))
    binding = "bound" if result_id else "provisional"
    overlaps = cal.lock_overlaps(
        conn, actor["workspace_id"], spec["participant_id"], spec["start"], spec["end"]
    )
    cal.guard_overlap(
        conn,
        secret,
        spec["participant_id"],
        spec["start"],
        spec["end"],
        None,
        overlaps,
        spec,
        placement_warnings(task, spec["start"]),
    )
    interval_id = uuid.uuid4()
    conn.execute(
        """INSERT INTO calendar_interval(
             id, workspace_id, participant_id, kind, title, description_md, task_id,
             assignment_id, attempt_id, result_version_id, starts_at, ends_at, timezone,
             state, review_binding, created_by)
           VALUES (%s,%s,%s,'review',%s,%s,%s,%s,%s,%s,%s,%s,%s,'active',%s,%s)""",
        (
            interval_id,
            actor["workspace_id"],
            spec["participant_id"],
            spec["title"],
            spec["description_md"],
            task["id"],
            assignment_id,
            attempt["id"],
            result_id,
            spec["start"],
            spec["end"],
            spec["timezone"],
            binding,
            actor["id"],
        ),
    )
    created = conn.execute("SELECT * FROM calendar_interval WHERE id=%s", (interval_id,)).fetchone()
    updated = bump_task(conn, task["id"]) if bump else task
    cal.remember(conn, actor["id"], updated, "calendar.place", created)
    data = cal.present_all(conn, [created])[0]
    return cal.with_versions(data, created, updated if bump else None)


def create(conn, actor, secret, spec):
    _owner(actor)
    task = load_task(conn, actor, spec["task_id"], True)
    require_live(task)
    if task["status"] in ("done", "cancelled"):
        http_error(409, "INVALID_TRANSITION", {"status": task["status"]})
    _cal().expect_match(task, spec["expected_version"], {"current_version": task["version"]})
    attempt = _attempt(conn, actor["workspace_id"], spec["attempt_id"], True)
    _require_live_attempt(attempt, task)

    return _place(conn, actor, secret, task, spec, attempt["assignment_id"], attempt, True)


def create_on_assign(conn, actor, secret, task, attempt, reservation):
    spec = validate_assign(reservation)
    if spec is None:
        return None
    _owner(actor)
    spec["participant_id"] = actor["owner_id"]
    spec["attempt_id"] = attempt["id"]
    spec["task_id"] = task["id"]
    placed = _place(conn, actor, secret, task, spec, attempt["assignment_id"], attempt, False)
    placed.pop("_versions", None)
    return placed


def bind_review(conn, actor, interval_id, body):
    spec = validate_bind(body)
    _owner(actor)
    cal = _cal()
    peek = _interval(conn, actor["workspace_id"], interval_id)
    _require_review(peek)
    task = load_task(conn, actor, peek["task_id"], True)
    require_live(task)
    row = _interval(conn, actor["workspace_id"], interval_id, True)
    _require_review(row)
    if row["review_binding"] == "finished":
        fail(409, "INVALID_TRANSITION")
    cal.expect_match(task, spec["expected_version"], {"current_version": task["version"]})
    cal.expect_match(
        row,
        spec["expected_interval_version"],
        {"current_interval_version": row["version"], "current_version": task["version"]},
    )
    attempt = _attempt(conn, actor["workspace_id"], spec["attempt_id"], True)
    _require_live_attempt(attempt, task)
    other = _live_review(conn, actor["workspace_id"], attempt["id"], True)
    if other and other["id"] != row["id"]:
        fail(409, "INVALID_TRANSITION")
    result_id = (
        spec["result_version_id"] if spec["result_set"] else attempt["current_result_version_id"]
    )
    result_id = _bind_result(conn, attempt, result_id)
    binding = "bound" if result_id else "provisional"
    updated_interval = cal.save_interval(
        conn,
        row["id"],
        assignment_id=attempt["assignment_id"],
        attempt_id=attempt["id"],
        result_version_id=result_id,
        review_binding=binding,
        pending_attempt_id=None,
        pending_result_version_id=None,
    )
    cancel_proposals(conn, actor, task, row["id"], "binding_changed")
    updated_task = bump_task(conn, task["id"])
    cal.remember(conn, actor["id"], updated_task, "calendar.bind_review", updated_interval)
    data = cal.present_all(conn, [updated_interval])[0]
    return cal.with_versions(data, updated_interval, updated_task)


def on_submission(conn, actor, task, attempt, result_id):
    result = _result(conn, actor["workspace_id"], result_id)
    if result["attempt_id"] != attempt["id"] or result["task_id"] != task["id"]:
        fail(404, "NOT_FOUND")
    row = _live_review(conn, actor["workspace_id"], attempt["id"], True)
    if not row:
        return None
    cal = _cal()
    if row["review_binding"] == "provisional":
        updated = cal.save_interval(
            conn,
            row["id"],
            result_version_id=result["id"],
            review_binding="bound",
            pending_attempt_id=None,
            pending_result_version_id=None,
        )
        reason = "binding_changed"
    else:
        updated = cal.save_interval(
            conn,
            row["id"],
            review_binding="needs_confirmation",
            pending_attempt_id=attempt["id"],
            pending_result_version_id=result["id"],
        )
        reason = "result_replaced"
    cancel_proposals(conn, actor, task, row["id"], reason)
    cal.remember(conn, actor["id"], task, "calendar.bind_review", updated)
    return cal.present_all(conn, [updated])[0]


def finish_review(conn, actor, task, attempt):
    row = _live_review(conn, actor["workspace_id"], attempt["id"], True)
    if not row:
        return None
    cal = _cal()
    updated = cal.save_interval(
        conn,
        row["id"],
        review_binding="finished",
        pending_attempt_id=None,
        pending_result_version_id=None,
    )
    cancel_proposals(conn, actor, task, row["id"], "review_finished")
    cal.remember(conn, actor["id"], task, "calendar.finish_review", updated)
    return cal.present_all(conn, [updated])[0]


def on_close(conn, actor, task, attempt, next_attempt_id=None):
    row = _live_review(conn, actor["workspace_id"], attempt["id"], True)
    if not row:
        return None
    pending = next_attempt_id or attempt["id"]
    if next_attempt_id is not None:
        nxt = _attempt(conn, actor["workspace_id"], next_attempt_id)
        if nxt["task_id"] != task["id"]:
            fail(404, "NOT_FOUND")
    cal = _cal()
    updated = cal.save_interval(
        conn,
        row["id"],
        review_binding="needs_confirmation",
        pending_attempt_id=pending,
        pending_result_version_id=None,
    )
    cancel_proposals(conn, actor, task, row["id"], "attempt_closed")
    cal.remember(conn, actor["id"], task, "calendar.bind_review", updated)
    return cal.present_all(conn, [updated])[0]


def can_see_reservation(conn, actor, task, attempt):
    if actor["role"] == "owner" and actor["state"] == "active":
        return True
    if (
        actor["role"] != "executor"
        or actor["state"] != "active"
        or actor["agents_suspended"]
        or attempt is None
        or attempt["agent_id"] != actor["id"]
        or attempt["ended_at"] is not None
    ):
        return False
    grants = grants_for(conn, actor["id"])
    from axis_core.assignments import grant_kwargs

    kwargs = grant_kwargs(actor, task)
    return allowed(grants, "propose_reschedule", **kwargs) and allowed(
        grants, "read_terms", **kwargs
    )


def visible_reservation(conn, actor, task, attempt):
    if not can_see_reservation(conn, actor, task, attempt):
        return None
    row = _live_review(conn, actor["workspace_id"], attempt["id"])
    if not row:
        return None
    return {
        "interval_id": str(row["id"]),
        "version": row["version"],
        "start_at": _iso(row["starts_at"]),
        "end_at": _iso(row["ends_at"]),
        "timezone": row["timezone"],
        "review_binding_state": row["review_binding"],
    }


def proposal(conn, actor, task, attempt, body):
    if not isinstance(body, dict) or set(body) - PROPOSAL_FIELDS:
        fail(422, "VALIDATION_ERROR")
    if body.get("kind") not in (None, "reschedule"):
        fail(422, "VALIDATION_ERROR")
    if not can_see_reservation(conn, actor, task, attempt):
        fail(403, "FORBIDDEN")
    if not version_ok(body.get("expected_interval_version")):
        fail(422, "VALIDATION_ERROR")
    if not text_ok(body.get("reason"), empty=False):
        fail(422, "VALIDATION_ERROR")
    proposed = body.get("proposed")
    if not isinstance(proposed, dict) or set(proposed) != {"start_at", "end_at", "timezone"}:
        fail(422, "VALIDATION_ERROR")
    zone = zone_or_fail(proposed.get("timezone"))
    start = parse_moment(proposed.get("start_at"), zone)
    end = parse_moment(proposed.get("end_at"), zone)
    if end <= start:
        fail(422, "VALIDATION_ERROR")
    interval_id = parse_uuid(body.get("interval_id"), 422)
    row = _interval(conn, actor["workspace_id"], interval_id, True)
    _require_review(row)
    if (
        row["task_id"] != task["id"]
        or row["attempt_id"] != attempt["id"]
        or row["review_binding"] not in LIVE
    ):
        fail(404, "NOT_FOUND")
    _cal().expect_match(
        row,
        body["expected_interval_version"],
        {"current_interval_version": row["version"], "current_version": task["version"]},
    )
    return {
        "interval_id": str(row["id"]),
        "interval_version": row["version"],
        "original": {"start_at": _iso(row["starts_at"]), "end_at": _iso(row["ends_at"])},
        "proposed": {"start_at": _iso(start), "end_at": _iso(end), "timezone": zone},
        "task_version": task["version"],
        "reason": body["reason"].strip(),
    }


def accept_proposal(conn, actor, task, attempt, decision, body):
    _owner(actor)
    snap = decision["proposal"]
    interval_id = parse_uuid(snap.get("interval_id"), 422)
    row = _interval(conn, actor["workspace_id"], interval_id, True)
    _require_review(row)
    if row["task_id"] != task["id"] or row["attempt_id"] != attempt["id"]:
        fail(409, "INVALID_TRANSITION")
    if row["review_binding"] not in LIVE:
        fail(409, "INVALID_TRANSITION")
    expected = body.get("expected_interval_version")
    if not version_ok(expected):
        fail(422, "VALIDATION_ERROR")
    cal = _cal()
    if row["version"] != snap.get("interval_version") or row["version"] != expected:
        http_error(
            409,
            "VERSION_CONFLICT",
            {"current_interval_version": row["version"], "current_version": task["version"]},
        )
    if "expected_version" in body:
        cal.expect_match(task, body["expected_version"], {"current_version": task["version"]})
    proposed = snap.get("proposed") or {}
    zone = zone_or_fail(proposed.get("timezone") or row["timezone"])
    start = parse_moment(proposed.get("start_at"), zone)
    end = parse_moment(proposed.get("end_at"), zone)
    if end <= start:
        fail(422, "VALIDATION_ERROR")
    overlaps = cal.lock_overlaps(
        conn, actor["workspace_id"], row["participant_id"], start, end, row["id"]
    )
    if overlaps:
        http_error(
            409,
            "SCHEDULE_CONFLICT",
            {"conflicts": cal.present_all(conn, overlaps), "warnings": []},
        )
    updated = cal.save_interval(conn, row["id"], starts_at=start, ends_at=end, timezone=zone)
    return updated
