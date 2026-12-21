"""Owner planning settings and resumable workspace updates."""

import asyncio
import base64
import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from axis_core import agents, db, sessions

router = APIRouter()

PATCH_FIELDS = {"timezone", "week_start", "work_hours"}
CURSOR_KEYS = {"at", "position", "revision", "user", "workspace"}
CURSOR_LIMIT = 2048
CURSOR_TTL = timedelta(days=30)
STREAM_RETRY_MS = 15000
INVALIDATE_VIEWS = ["today", "tasks", "calendar", "attention"]
SETTINGS_SQL = """SELECT w.id,w.owner_id,w.version AS workspace_version,w.agents_suspended,
            s.version,s.timezone,s.week_start FROM workspace w JOIN user_settings s ON s.user_id=w.owner_id
            WHERE w.id=%s"""


def fail(status, code):
    raise HTTPException(status, detail=code)


def require_owner_stream(conn, request):
    """Authorize the owner without extending the idle timeout.

    Heartbeat and background polling must not refresh last_seen_at.
    """
    secret = request.cookies.get(sessions.COOKIE, "")
    if not secret or len(secret) > 256:
        fail(401, "UNAUTHENTICATED")
    row = conn.execute(
        """SELECT s.id AS session_id, s.workspace_id, s.user_id
           FROM user_session s JOIN app_user u ON u.id=s.user_id AND u.workspace_id=s.workspace_id
           WHERE s.secret_verifier=%s AND s.revoked_at IS NULL
             AND s.expires_at > now() AND s.last_seen_at > now()-interval '2 hours'
             AND u.role='owner' AND u.state='active'""",
        (sessions.digest(secret),),
    ).fetchone()
    if not row:
        fail(401, "SESSION_EXPIRED")
    return row


def settings_dto(conn, workspace_id):
    row = conn.execute(SETTINGS_SQL, (workspace_id,)).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    return {
        "workspace_id": str(row["id"]),
        "owner_id": str(row["owner_id"]),
        "workspace_version": row["workspace_version"],
        "version": row["version"],
        "timezone": row["timezone"],
        "week_start": row["week_start"],
        "work_hours": agents.work_hours(conn, row["owner_id"]),
        "agents_suspended": row["agents_suspended"],
    }


def validate_settings_body(body):
    if (
        not isinstance(body, dict)
        or set(body) != {"expected_version", "patch"}
        or not isinstance(body["patch"], dict)
        or not body["patch"]
    ):
        fail(422, "VALIDATION_ERROR")
    patch = body["patch"]
    if set(patch) - PATCH_FIELDS:
        fail(422, "VALIDATION_ERROR")
    profile = {key: patch[key] for key in ("timezone", "work_hours") if key in patch}
    if profile:
        agents.validate_profile(profile, True)
    if "week_start" in patch:
        week_start = patch["week_start"]
        if (
            not isinstance(week_start, int)
            or isinstance(week_start, bool)
            or week_start not in range(1, 8)
        ):
            fail(422, "VALIDATION_ERROR")
    if "timezone" in patch and patch["timezone"] is None:
        fail(422, "VALIDATION_ERROR")
    if "work_hours" in patch and patch["work_hours"] is None:
        fail(422, "VALIDATION_ERROR")
    return patch


def encode_change_cursor(payload, secret):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    mac = hmac.new(secret.encode(), raw, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac + raw).decode()


def decode_change_cursor(value, secret):
    try:
        if not isinstance(value, str) or not value or len(value) > CURSOR_LIMIT:
            raise ValueError()
        data = base64.b64decode(value.encode(), altchars=b"-_", validate=True)
        mac, raw = data[:32], data[32:]
        if not hmac.compare_digest(mac, hmac.new(secret.encode(), raw, hashlib.sha256).digest()):
            raise ValueError()
        payload = json.loads(raw)
        if not isinstance(payload, dict) or set(payload) != CURSOR_KEYS:
            raise ValueError()
        if type(payload["position"]) is not int or payload["position"] < 0:
            raise ValueError()
        if type(payload["revision"]) is not int or payload["revision"] < 1:
            raise ValueError()
        uuid.UUID(payload["workspace"])
        uuid.UUID(payload["user"])
        issued = datetime.fromisoformat(payload["at"])
        if issued.tzinfo is None:
            raise ValueError()
        return payload
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        return None


def make_change_cursor(workspace_id, user_id, position, revision, secret, issued_at=None):
    issued = issued_at or datetime.now(timezone.utc)
    return encode_change_cursor(
        {
            "at": issued.isoformat(),
            "position": int(position),
            "revision": int(revision),
            "user": str(user_id),
            "workspace": str(workspace_id),
        },
        secret,
    )


def decide_stream(cursor, snapshot, now=None):
    """Return ready, idle, invalidate, or reset for one short stream response.

    A missing cursor starts a new snapshot and must not emit invalidate.
    """
    if cursor is None:
        return "ready"
    moment = now or datetime.now(timezone.utc)
    issued = datetime.fromisoformat(cursor["at"])
    if issued.tzinfo is None:
        issued = issued.replace(tzinfo=timezone.utc)
    if (
        cursor["workspace"] != str(snapshot["workspace_id"])
        or cursor["user"] != str(snapshot["user_id"])
        or cursor["revision"] != snapshot["access_revision"]
        or moment - issued > CURSOR_TTL
        or cursor["position"] > snapshot["change_position"]
    ):
        return "reset"
    if cursor["position"] == snapshot["change_position"]:
        return "idle"
    oldest = snapshot["oldest_position"]
    if oldest is None or cursor["position"] + 1 < oldest:
        return "reset"
    return "invalidate"


def render_stream(kind, cursor_id):
    lines = [f"retry: {STREAM_RETRY_MS}"]
    if kind == "invalidate":
        lines.extend(
            [
                f"id: {cursor_id}",
                "event: invalidate",
                "data: " + json.dumps({"views": INVALIDATE_VIEWS}, separators=(",", ":")),
                "",
            ]
        )
    elif kind == "reset":
        lines.extend(
            [
                f"id: {cursor_id}",
                "event: reset",
                "data: {}",
                "",
            ]
        )
    else:
        lines.extend([f"id: {cursor_id}", ""])
    lines.extend([": heartbeat", ""])
    return "\n".join(lines) + "\n"


def resume_token(request, cursor):
    header = request.headers.get("last-event-id")
    if header:
        return header
    if cursor:
        return cursor
    return None


def read_tape(conn, workspace_id):
    workspace = conn.execute(
        """SELECT change_position, access_revision FROM workspace WHERE id=%s""",
        (workspace_id,),
    ).fetchone()
    bounds = conn.execute(
        """SELECT MIN(position) AS oldest_position
           FROM change_entry
           WHERE workspace_id=%s AND occurred_at > now() - interval '30 days'""",
        (workspace_id,),
    ).fetchone()
    return {
        "change_position": workspace["change_position"],
        "access_revision": workspace["access_revision"],
        "oldest_position": bounds["oldest_position"],
    }


@router.patch("/settings")
def patch_settings(request: Request, body: dict):
    patch = validate_settings_body(body)
    with db.connection() as conn:
        user = sessions.require_owner(request, conn)
        conn.execute("SELECT id FROM workspace WHERE id=%s FOR UPDATE", (user["workspace_id"],))
        wid, actor = user["workspace_id"], user["user_id"]

        def execute():
            row = conn.execute(
                """SELECT * FROM user_settings
                   WHERE user_id=%s AND workspace_id=%s FOR UPDATE""",
                (actor, wid),
            ).fetchone()
            if not row:
                fail(404, "NOT_FOUND")
            agents.check_version(row, body["expected_version"])
            updated = conn.execute(
                """UPDATE user_settings
                   SET timezone=%s, week_start=%s, version=version+1, updated_at=now()
                   WHERE user_id=%s
                   RETURNING version""",
                (
                    patch.get("timezone", row["timezone"]),
                    patch.get("week_start", row["week_start"]),
                    actor,
                ),
            ).fetchone()
            if "work_hours" in patch:
                agents.update_profile(conn, wid, actor, {"work_hours": patch["work_hours"]})
            db.audit(conn, actor, "settings.update", actor)
            db.record_change(conn, "settings", actor, updated["version"])
            data = settings_dto(conn, wid)
            data["_versions"] = [
                {"resource_type": "settings", "id": str(actor), "version": data["version"]}
            ]
            return data

        return db.command(conn, actor, request, body, execute)


def snapshot_event(request, token):
    secret = request.cookies.get(sessions.COOKIE, "")
    with db.connection() as conn:
        user = require_owner_stream(conn, request)
        tape = read_tape(conn, user["workspace_id"])
        snapshot = {
            "workspace_id": user["workspace_id"],
            "user_id": user["user_id"],
            "change_position": tape["change_position"],
            "access_revision": tape["access_revision"],
            "oldest_position": tape["oldest_position"],
        }
        decoded = decode_change_cursor(token, secret) if token else None
        if token and decoded is None:
            kind = "reset"
        else:
            kind = decide_stream(decoded, snapshot)
        # Recheck the session immediately before the body is written.
        require_owner_stream(conn, request)
        cursor_id = make_change_cursor(
            user["workspace_id"],
            user["user_id"],
            tape["change_position"],
            tape["access_revision"],
            secret,
        )
        return kind, cursor_id


@router.get("/events")
async def workspace_events(request: Request, cursor: str | None = None):
    first = await asyncio.to_thread(snapshot_event, request, resume_token(request, cursor))

    async def stream():
        kind, token = first
        yield render_stream(kind, token)
        while not await request.is_disconnected():
            await asyncio.sleep(4)
            try:
                kind, token = await asyncio.to_thread(snapshot_event, request, token)
            except HTTPException:
                return
            yield render_stream(kind, token)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
