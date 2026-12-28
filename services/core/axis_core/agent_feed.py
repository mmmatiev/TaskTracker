"""Agent get_my_tasks snapshot and delta over the workspace change feed."""

import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from axis_core.policy import allowed
from axis_core.projects import can_read_project, due_json, fail, grants_for, int_ok
from axis_core.tasks import redact_parents, summary_dto, task_visible_sql

ACTIVE = ("assigned", "accepted", "working", "waiting", "paused", "review", "rework")
PAGE_BYTES, FEED_TTL, SCAN_LIMIT = 256 * 1024, timedelta(days=30), 500
LIVE = " AND task.archived_at IS NULL AND task.deleted_at IS NULL"
SECTIONS = {
    "assignment": "assignment",
    "attempt": "attempt",
    "checklist_item": "checklist",
    "task_comment": "comments",
    "project_context": "context",
    "task": "task",
}

TERMS_SQL = """(EXISTS (SELECT 1 FROM access_grant g WHERE g.user_id=%s AND g.permission='read_terms'
 AND g.effect='allow' AND g.scope_kind='task' AND g.task_id=task.id) AND NOT EXISTS (
 SELECT 1 FROM access_grant g WHERE g.user_id=%s AND g.permission='read_terms' AND g.effect='deny'
 AND g.scope_kind='task' AND g.task_id=task.id))"""


def reset():
    raise HTTPException(410, detail="RESET_REQUIRED")


def encode_cursor(payload, secret):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    mac = hmac.new(secret.encode(), raw, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac + raw).decode()


def decode_cursor(value, secret):
    try:
        if not secret or not isinstance(value, str) or not value or len(value) > 4096:
            raise ValueError()
        data = base64.b64decode(value.encode(), altchars=b"-_", validate=True)
        if not hmac.compare_digest(
            data[:32], hmac.new(secret.encode(), data[32:], hashlib.sha256).digest()
        ):
            raise ValueError()
        payload = json.loads(data[32:])
        return payload if isinstance(payload, dict) else reset()
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        reset()


def parse_args(args):
    if not isinstance(args, dict):
        fail(422, "VALIDATION_ERROR")
    mode, limit, cursor = args.get("mode", "snapshot"), args.get("limit", 20), args.get("cursor")
    if (
        mode not in ("snapshot", "delta")
        or (cursor is not None and not isinstance(cursor, str))
        or (mode == "delta" and not cursor)
    ):
        reset()
    limit = 20 if limit is None else limit
    if not int_ok(limit, 1, 100) or (
        args.get("as_of") is not None and not isinstance(args.get("as_of"), str)
    ):
        fail(422, "VALIDATION_ERROR")
    return mode, limit, cursor, args.get("as_of")


def require_agent(actor):
    if actor["role"] not in ("viewer", "executor"):
        fail(403, "FORBIDDEN")
    if actor["state"] != "active" or actor["agents_suspended"]:
        fail(403, "ACCOUNT_SUSPENDED")


def iso(value):
    return None if value is None else value if isinstance(value, str) else value.isoformat()


def uid(value):
    return str(value) if value is not None else None


def scope(actor, task):
    return dict(
        workspace_id=str(actor["workspace_id"]),
        project_id=uid(task["project_id"]),
        task_id=str(task["id"]),
        role=actor["role"],
        personal=task["project_id"] is None and str(task["created_by"]) == str(actor["owner_id"]),
    )


def card_ok(actor, grants, task):
    if task["project_id"] is None and str(task["created_by"]) == str(actor["owner_id"]):
        return False
    if any(
        g["permission"] == "read_task"
        and g["effect"] == "deny"
        and (
            (g["scope"]["type"] == "task" and g["scope"]["id"] == str(task["id"]))
            or (
                g["scope"]["type"] == "project"
                and task["project_id"]
                and g["scope"]["id"] == str(task["project_id"])
            )
        )
        for g in grants
    ):
        return False
    if task["project_id"] is None and str(task["created_by"]) == str(actor["id"]):
        return True
    return allowed(grants, "read_task", **scope(actor, task))


def terms_ok(actor, grants, task):
    return allowed(grants, "read_terms", **scope(actor, task))


def live(task):
    return bool(task) and task["archived_at"] is None and task["deleted_at"] is None


def terms_summary(task, attempt_id):
    return {
        "id": str(task["id"]),
        "version": task["version"],
        "status": task["status"],
        "due": due_json(task),
        "active_attempt_id": uid(attempt_id),
    }


def project_revision(conn, workspace_id, project_id):
    row = (
        None
        if project_id is None
        else conn.execute(
            "SELECT current_context_revision FROM project WHERE workspace_id=%s AND id=%s",
            (workspace_id, project_id),
        ).fetchone()
    )
    return row["current_context_revision"] if row else None


def pair_ok(conn, actor, project_id, revision):
    return (
        (project_id is None and revision is None)
        if project_id is None or revision is None
        else can_read_project(conn, actor, project_id)
    )


def attempt_view(conn, actor, task, attempt):
    used_id, used_ver = attempt.get("used_project_id"), attempt.get("project_context_version")
    if not pair_ok(conn, actor, used_id, used_ver):
        used_id = used_ver = None
    view = {
        "id": str(attempt["id"]),
        "state": attempt["state"],
        "sequence_no": attempt["sequence_no"],
        "assigned_at": iso(attempt["assigned_at"]),
        "used_project_id": uid(used_id),
        "project_context_version": used_ver,
        "current_result_version_id": uid(attempt.get("current_result_version_id")),
    }
    changed = None
    if attempt.get("accepted_at") is not None:
        current_id = task["project_id"]
        used_ok = pair_ok(
            conn, actor, attempt.get("used_project_id"), attempt.get("project_context_version")
        )
        current_ok = current_id is None or can_read_project(conn, actor, current_id)
        if used_ok and current_ok:
            changed = uid(attempt.get("used_project_id")) != uid(current_id) or (
                attempt.get("project_context_version")
                != project_revision(conn, actor["workspace_id"], current_id)
            )
        elif attempt.get("used_project_id") is None and current_id is None:
            changed = False
    return view, changed


def load_attempt(conn, workspace_id, attempt_id):
    return (
        None
        if not attempt_id
        else conn.execute(
            "SELECT * FROM attempt WHERE workspace_id=%s AND id=%s", (workspace_id, attempt_id)
        ).fetchone()
    )


def snapshot_item(conn, actor, grants, task, attempt, as_of=None):
    visible_card = card_ok(actor, grants, task)
    attempt_id = attempt["id"] if attempt and attempt.get("ended_at") is None else None
    if actor["role"] == "viewer":
        row = conn.execute(
            "SELECT active_attempt_id FROM assignment WHERE workspace_id=%s AND task_id=%s",
            (actor["workspace_id"], task["id"]),
        ).fetchone()
        attempt_id = row["active_attempt_id"] if row else None
        attempt = attempt or load_attempt(conn, actor["workspace_id"], attempt_id)
    summary = summary_dto(task) if visible_card else terms_summary(task, attempt_id)
    if visible_card:
        summary["active_attempt_id"] = uid(attempt_id)
        redact_parents(conn, actor, [summary])
    item = {"task": summary}
    if attempt and (visible_card or str(attempt["agent_id"]) == str(actor["id"])):
        view, changed = attempt_view(conn, actor, task, attempt)
        if attempt.get("ended_at") is None or visible_card:
            item["attempt"] = view
        if changed is not None:
            item["context_changed"] = changed
        if as_of and terms_ok(actor, grants, task):
            rows = conn.execute(
                """SELECT id,kind,blocking,to_user_id,status FROM decision
                WHERE workspace_id=%s AND attempt_id=%s AND status='open' AND created_at<=%s ORDER BY created_at,id""",
                (actor["workspace_id"], attempt["id"], as_of),
            ).fetchall()
            item["open_decisions"] = [
                dict(r, id=str(r["id"]), to_user_id=str(r["to_user_id"])) for r in rows
            ]
    return item


def fetch_snapshot(conn, actor, as_of, after_at, after_id, limit):
    visible, vis_args = task_visible_sql(actor)
    if actor["role"] == "executor":
        sql = f"""SELECT task.*, a.id AS attempt_row_id, a.state, a.sequence_no, a.assigned_at,
 a.used_project_id, a.project_context_version, a.current_result_version_id, a.agent_id, a.ended_at, a.accepted_at
 FROM attempt a JOIN task ON task.workspace_id=a.workspace_id AND task.id=a.task_id
 WHERE a.workspace_id=%s AND a.agent_id=%s AND a.ended_at IS NULL AND a.state = ANY(%s)
 AND a.assigned_at<=%s{LIVE} AND (TRUE {visible} OR {TERMS_SQL})"""
        args = [
            actor["workspace_id"],
            actor["id"],
            list(ACTIVE),
            as_of,
            *vis_args,
            actor["id"],
            actor["id"],
        ]
        order, key = "a.assigned_at, a.id", "(a.assigned_at, a.id)"
    else:
        sql = f"SELECT task.* FROM task WHERE task.workspace_id=%s AND task.created_at<=%s{LIVE}{visible}"
        args = [actor["workspace_id"], as_of, *vis_args]
        order, key = "task.created_at, task.id", "(task.created_at, task.id)"
    if after_id:
        sql += f" AND {key} > (%s, %s)"
        args.extend((after_at, after_id))
    return conn.execute(sql + f" ORDER BY {order} LIMIT %s", (*args, limit)).fetchall()


def row_attempt(row):
    if "attempt_row_id" not in row:
        return None
    return {
        "id": row["attempt_row_id"],
        "state": row["state"],
        "sequence_no": row["sequence_no"],
        "assigned_at": row["assigned_at"],
        "used_project_id": row["used_project_id"],
        "project_context_version": row["project_context_version"],
        "current_result_version_id": row["current_result_version_id"],
        "agent_id": row["agent_id"],
        "ended_at": row["ended_at"],
        "accepted_at": row["accepted_at"],
    }


def row_key(actor, row):
    return (
        (iso(row["assigned_at"]), str(row["attempt_row_id"]))
        if actor["role"] == "executor"
        else (iso(row["created_at"]), str(row["id"]))
    )


def workspace_snap(conn, workspace_id):
    conn.execute("SELECT id FROM workspace WHERE id=%s FOR SHARE", (workspace_id,))
    row = conn.execute(
        "SELECT access_revision, change_position, clock_timestamp() AS now FROM workspace WHERE id=%s",
        (workspace_id,),
    ).fetchone()
    return row if row else fail(404, "NOT_FOUND")


def bind_cursor(payload, actor, snap, mode, limit):
    try:
        issued = datetime.fromisoformat(payload["at"])
    except (KeyError, TypeError, ValueError):
        reset()
    issued = issued if issued.tzinfo else issued.replace(tzinfo=timezone.utc)
    now = (
        snap["now"]
        if getattr(snap["now"], "tzinfo", None)
        else datetime.fromisoformat(iso(snap["now"]))
    )
    now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    if (
        payload.get("workspace") != str(actor["workspace_id"])
        or payload.get("actor") != str(actor["id"])
        or payload.get("mode") != mode
        or payload.get("limit") != limit
        or payload.get("revision") != snap["access_revision"]
        or now - issued > FEED_TTL
    ):
        reset()


def feed_gap(conn, workspace_id, position, current):
    if position >= current:
        return position > current
    row = conn.execute(
        """SELECT MIN(position) AS oldest FROM change_entry
           WHERE workspace_id=%s AND occurred_at > clock_timestamp() - interval '30 days'""",
        (workspace_id,),
    ).fetchone()
    oldest = row["oldest"] if row else None
    return oldest is None or position + 1 < oldest


def signed(actor, snap, secret, issued, **extra):
    return encode_cursor(
        {
            "actor": str(actor["id"]),
            "at": issued,
            "revision": snap["access_revision"],
            "workspace": str(actor["workspace_id"]),
            **extra,
        },
        secret,
    )


def page_bytes(page):
    return len(json.dumps(page, separators=(",", ":"), default=str).encode())


def collect_snapshot(conn, actor, grants, as_of, after_at, after_id, limit):
    items, keys, scanned_at, scanned_id = [], [], after_at, after_id
    while len(items) < limit + 1:
        rows = fetch_snapshot(conn, actor, as_of, scanned_at, scanned_id, limit + 1)
        if not rows:
            break
        for row in rows:
            scanned_at, scanned_id = row_key(actor, row)
            attempt = row_attempt(row)
            ok = (
                attempt
                and attempt["state"] in ACTIVE
                and (terms_ok(actor, grants, row) or card_ok(actor, grants, row))
                if actor["role"] == "executor"
                else card_ok(actor, grants, row)
            )
            if ok:
                items.append(snapshot_item(conn, actor, grants, row, attempt, as_of))
                keys.append((scanned_at, scanned_id))
            if len(items) == limit + 1:
                break
        if len(rows) < limit + 1:
            break
    return items, keys


def snapshot_page(conn, actor, grants, snap, secret, limit, cursor, replay_as_of):
    if cursor:
        payload = decode_cursor(cursor, secret)
        bind_cursor(payload, actor, snap, "snapshot", limit)
        if (
            payload.get("kind") != "snapshot"
            or type(payload.get("watermark")) is not int
            or payload["watermark"] < 0
        ):
            reset()
        as_of, watermark, issued = payload["as_of"], payload["watermark"], payload["at"]
        after_at, after_id = payload.get("after_at"), payload.get("after_id")
        if feed_gap(conn, actor["workspace_id"], watermark, snap["change_position"]):
            reset()
    else:
        as_of, watermark, issued = (
            replay_as_of or iso(snap["now"]),
            snap["change_position"],
            iso(snap["now"]),
        )
        after_at = after_id = None
    items, keys = collect_snapshot(conn, actor, grants, as_of, after_at, after_id, limit)
    page = {
        "mode": "snapshot",
        "items": items[:limit],
        "next_cursor": None,
        "delta_cursor": None,
        "truncated": len(items) > limit,
        "as_of": as_of,
    }
    keys = keys[:limit]
    while page["items"] and page_bytes(page) > PAGE_BYTES and len(page["items"]) > 1:
        page["items"].pop()
        keys.pop()
        page["truncated"] = True
    if page["truncated"] and keys:
        page["next_cursor"] = signed(
            actor,
            snap,
            secret,
            issued,
            limit=limit,
            mode="snapshot",
            kind="snapshot",
            as_of=as_of,
            watermark=watermark,
            after_at=keys[-1][0],
            after_id=keys[-1][1],
        )
    else:
        page.update(
            truncated=False,
            next_cursor=None,
            delta_cursor=signed(
                actor,
                snap,
                secret,
                issued,
                limit=limit,
                mode="delta",
                kind="delta",
                as_of=as_of,
                position=watermark,
                upper=None,
            ),
        )
    return page


def load_task(conn, workspace_id, task_id):
    return (
        None
        if task_id is None
        else conn.execute(
            "SELECT * FROM task WHERE workspace_id=%s AND id=%s", (workspace_id, task_id)
        ).fetchone()
    )


def own_attempt(conn, actor, task_id):
    return conn.execute(
        """SELECT * FROM attempt WHERE workspace_id=%s AND task_id=%s AND agent_id=%s
           ORDER BY sequence_no DESC LIMIT 1""",
        (actor["workspace_id"], task_id, actor["id"]),
    ).fetchone()


def entry_task_id(conn, workspace_id, entry):
    if entry.get("task_id"):
        return entry["task_id"]
    if entry["entity_kind"] == "task":
        return entry["entity_id"]
    if entry["entity_kind"] in ("attempt", "assignment"):
        row = conn.execute(
            f"SELECT task_id FROM {entry['entity_kind']} WHERE workspace_id=%s AND id=%s",
            (workspace_id, entry["entity_id"]),
        ).fetchone()
        return row["task_id"] if row else None
    return None


def change_item(conn, actor, grants, task, attempt, change_id, kind):
    item = snapshot_item(conn, actor, grants, task, attempt)
    out = {
        "change_id": change_id,
        "kind": "upsert",
        "task": item["task"],
        "changed_sections": [SECTIONS.get(kind, "task")],
    }
    if "attempt" in item:
        out["attempt"] = item["attempt"]
    return out


def emit_entry(conn, actor, grants, entry, since):
    change_id, kind = str(entry["position"]), entry["entity_kind"]
    if kind == "decision":
        from axis_core.decisions import decision_dto

        row = conn.execute(
            "SELECT * FROM decision WHERE workspace_id=%s AND id=%s",
            (actor["workspace_id"], entry["entity_id"]),
        ).fetchone()
        if not row or actor["id"] not in (row["from_user_id"], row["to_user_id"]):
            return []
        task = load_task(conn, actor["workspace_id"], row["task_id"])
        if not task or not terms_ok(actor, grants, task):
            reset()
        return [
            dict(
                change_id=change_id,
                kind=kind,
                task_id=str(task["id"]),
                task_version=task["version"],
                attempt_id=str(row["attempt_id"]),
                decision=decision_dto(row),
            )
        ]
    if kind == "project_context":
        if not can_read_project(conn, actor, entry["entity_id"]):
            return []
        revision = project_revision(conn, actor["workspace_id"], entry["entity_id"])
        return (
            []
            if revision is None
            else [
                {
                    "change_id": change_id,
                    "kind": "context_updated",
                    "project_id": str(entry["entity_id"]),
                    "current_context_version": revision,
                }
            ]
        )
    task_id = entry_task_id(conn, actor["workspace_id"], entry)
    if task_id is None:
        return []
    task = load_task(conn, actor["workspace_id"], task_id)
    if actor["role"] == "executor":
        attempt = load_attempt(conn, actor["workspace_id"], entry.get("attempt_id"))
        if not attempt or str(attempt["agent_id"]) != str(actor["id"]):
            attempt = own_attempt(conn, actor, task_id)
        if not attempt or str(attempt["agent_id"]) != str(actor["id"]):
            return []
        readable = bool(task) and (terms_ok(actor, grants, task) or card_ok(actor, grants, task))
        if live(task) and attempt["ended_at"] is None and attempt["state"] in ACTIVE and readable:
            return [change_item(conn, actor, grants, task, attempt, change_id, kind)]
        if readable:
            return [
                {
                    "change_id": change_id,
                    "kind": "remove",
                    "task_id": str(task_id),
                    "attempt_id": str(attempt["id"]),
                }
            ]
        reset()
    if task and live(task) and card_ok(actor, grants, task):
        return [change_item(conn, actor, grants, task, None, change_id, kind)]
    moved = conn.execute(
        """SELECT 1 AS hit FROM history_event WHERE workspace_id=%s AND task_id=%s
           AND action='task.move' AND occurred_at>=%s LIMIT 1""",
        (actor["workspace_id"], task_id, since),
    ).fetchone()
    if task and (card_ok(actor, grants, task) or moved):
        reset()
    return []


def compact_units(units):
    latest = {}
    for index, (_pos, items) in enumerate(units):
        for item in items:
            if item["kind"] in ("upsert", "remove"):
                latest[item["task"]["id"] if item["kind"] == "upsert" else item["task_id"]] = index
    return [
        (
            pos,
            [
                item
                for item in items
                if item["kind"] not in ("upsert", "remove")
                or latest.get(item["task"]["id"] if item["kind"] == "upsert" else item["task_id"])
                == index
            ],
        )
        for index, (pos, items) in enumerate(units)
    ]


def take_page(units, start, limit):
    items, marks, scanned = [], [], start
    for pos, produced in units:
        if items and len(items) + len(produced) > limit:
            break
        for offset, item in enumerate(produced):
            items.append(item)
            marks.append(pos if offset == len(produced) - 1 else pos - 1)
        scanned = pos
        if len(items) >= limit:
            break
    return items, marks, scanned


def delta_page(conn, actor, grants, snap, secret, limit, cursor):
    payload = decode_cursor(cursor, secret)
    bind_cursor(payload, actor, snap, "delta", limit)
    position, upper = payload.get("position"), payload.get("upper")
    if payload.get("kind") != "delta" or type(position) is not int or position < 0:
        reset()
    if upper is None:
        upper, as_of, issued = snap["change_position"], iso(snap["now"]), iso(snap["now"])
    elif type(upper) is not int or upper < position or upper > snap["change_position"]:
        reset()
    else:
        as_of, issued = payload["as_of"], payload["at"]
    if feed_gap(conn, actor["workspace_id"], position, snap["change_position"]):
        reset()
    rows = conn.execute(
        """SELECT position, entity_kind, entity_id, entity_version, task_id, action,
                  occurred_at, subject_user_id, attempt_id FROM change_entry
           WHERE workspace_id=%s AND position>%s AND position<=%s ORDER BY position LIMIT %s""",
        (actor["workspace_id"], position, upper, SCAN_LIMIT),
    ).fetchall()
    if not rows and position < upper:
        reset()
    since = payload.get("since") or issued
    items, marks, scanned = take_page(
        compact_units(
            [(row["position"], emit_entry(conn, actor, grants, row, since)) for row in rows]
        ),
        position,
        limit,
    )
    window_end = rows[-1]["position"] if rows else position
    page = {
        "mode": "delta",
        "items": items,
        "next_cursor": None,
        "delta_cursor": None,
        "truncated": False,
        "as_of": as_of,
    }
    while page["items"] and page_bytes(page) > PAGE_BYTES and len(page["items"]) > 1:
        page["items"].pop()
        marks.pop()
        scanned = marks[-1]
    if scanned < window_end or window_end < upper:
        page.update(
            truncated=True,
            next_cursor=signed(
                actor,
                snap,
                secret,
                issued,
                limit=limit,
                mode="delta",
                kind="delta",
                as_of=as_of,
                position=scanned,
                since=since,
                upper=upper,
            ),
        )
    else:
        page["delta_cursor"] = signed(
            actor,
            snap,
            secret,
            issued,
            limit=limit,
            mode="delta",
            kind="delta",
            as_of=as_of,
            position=upper,
            since=since,
            upper=None,
        )
    return page


def my_tasks(conn, actor, args, secret):
    require_agent(actor)
    if not isinstance(secret, str) or not secret:
        fail(422, "VALIDATION_ERROR")
    mode, limit, cursor, as_of = parse_args(args)
    grants, snap = grants_for(conn, actor["id"]), workspace_snap(conn, actor["workspace_id"])
    if mode == "snapshot":
        return snapshot_page(conn, actor, grants, snap, secret, limit, cursor, as_of)
    return delta_page(conn, actor, grants, snap, secret, limit, cursor)
