"""Owner-only agent administration."""

import base64
import hashlib
import hmac
import json
import re
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Request, Response

from axis_core import db, sessions, tokens
from axis_core.policy import SCOPES

router = APIRouter()


def fail(status, code):
    raise HTTPException(status, detail=code)


def owner(conn, request, lock=False):
    principal = sessions.require_owner(request, conn)
    if lock:
        conn.execute(
            "SELECT id FROM workspace WHERE id=%s FOR UPDATE", (principal["workspace_id"],)
        )
    return principal


def work_hours(conn, uid):
    rows = conn.execute(
        "SELECT weekday,left(starts_local::text,5) AS starts_local, left(ends_local::text,5) AS ends_local FROM work_hours WHERE settings_user_id=%s ORDER BY weekday,starts_local",
        (uid,),
    ).fetchall()
    return [
        {
            "weekday": r["weekday"],
            "start_local": r["starts_local"],
            "end_local": r["ends_local"],
        }
        for r in rows
    ]


def serialize(conn, row):
    uid, wid = row["id"], row["workspace_id"]
    grants = conn.execute("SELECT * FROM access_grant WHERE user_id=%s", (uid,)).fetchall()
    token = conn.execute(
        "SELECT id,created_at FROM agent_token WHERE user_id=%s AND revoked_at IS NULL", (uid,)
    ).fetchone()
    settings = conn.execute(
        "SELECT timezone FROM user_settings WHERE user_id=%s", (uid,)
    ).fetchone()
    result = {
        "id": str(uid),
        "name": row["display_name"],
        "role": row["role"],
        "state": row["state"],
        "version": row["version"],
        "grants": [],
        "token_id": str(token["id"]) if token else None,
        "token_created_at": token["created_at"].isoformat() if token else None,
        "timezone": settings["timezone"] if settings else "UTC",
        "work_hours": work_hours(conn, uid),
        "update_interval_minutes": row["update_interval_minutes"],
        "last_progress_at": None,
        "last_contact_at": row["last_contact_at"].isoformat() if row["last_contact_at"] else None,
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }
    for grant in grants:
        kind = grant["scope_kind"]
        scope_id = wid if kind == "workspace" else grant[kind + "_id"]
        result["grants"].append(
            {
                "permission": grant["permission"],
                "effect": grant["effect"],
                "scope": {"type": kind, "id": str(scope_id)},
            }
        )
    return result


def get_agent(conn, wid, agent_id, lock=False):
    try:
        agent_id = uuid.UUID(str(agent_id))
    except ValueError:
        fail(404, "NOT_FOUND")
    row = conn.execute(
        "SELECT * FROM app_user WHERE workspace_id=%s AND id=%s AND role IN ('viewer','executor')"
        + (" FOR UPDATE" if lock else ""),
        (wid, agent_id),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    return row


def check_version(row, value):
    if not isinstance(value, int) or isinstance(value, bool):
        fail(422, "VALIDATION_ERROR")
    if row["version"] != value:
        fail(409, "VERSION_CONFLICT")


def validate_grants(conn, wid, grants):
    if not isinstance(grants, list) or len(grants) > 100:
        fail(422, "VALIDATION_ERROR")
    found = set()
    for grant in grants:
        if not isinstance(grant, dict) or set(grant) != {"permission", "effect", "scope"}:
            fail(422, "VALIDATION_ERROR")
        scope = grant.get("scope")
        if not isinstance(scope, dict) or set(scope) != {"type", "id"}:
            fail(422, "VALIDATION_ERROR")
        kind, perm = scope["type"], grant["permission"]
        if (
            not isinstance(perm, str)
            or not isinstance(kind, str)
            or kind not in SCOPES.get(perm, set())
            or grant["effect"] not in ("allow", "deny")
        ):
            fail(422, "VALIDATION_ERROR")
        try:
            sid = uuid.UUID(str(scope["id"]))
        except (ValueError, TypeError):
            fail(422, "VALIDATION_ERROR")
        if kind == "workspace" and sid != wid:
            fail(422, "VALIDATION_ERROR")
        if (
            kind == "task"
            and not conn.execute(
                "SELECT 1 FROM task WHERE id=%s AND workspace_id=%s", (sid, wid)
            ).fetchone()
        ):
            fail(422, "VALIDATION_ERROR")
        if (
            kind == "project"
            and not conn.execute(
                "SELECT 1 FROM project WHERE id=%s AND workspace_id=%s", (sid, wid)
            ).fetchone()
        ):
            fail(422, "VALIDATION_ERROR")
        if (
            kind == "participant"
            and not conn.execute(
                "SELECT 1 FROM app_user WHERE id=%s AND workspace_id=%s", (sid, wid)
            ).fetchone()
        ):
            fail(422, "VALIDATION_ERROR")
        key = (perm, kind, sid)
        if key in found:
            fail(422, "VALIDATION_ERROR")
        found.add(key)
    return grants


def replace_grants(conn, wid, uid, actor, grants):
    validate_grants(conn, wid, grants)
    conn.execute("DELETE FROM access_grant WHERE workspace_id=%s AND user_id=%s", (wid, uid))
    for g in grants:
        kind, sid = g["scope"]["type"], g["scope"]["id"]
        args = [
            str(uuid.uuid4()),
            wid,
            uid,
            g["permission"],
            g["effect"],
            kind,
            sid if kind == "project" else None,
            sid if kind == "task" else None,
            sid if kind == "participant" else None,
            actor,
        ]
        conn.execute(
            """INSERT INTO access_grant(id,workspace_id,user_id,permission,effect,scope_kind,
            project_id,task_id,participant_id,created_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            args,
        )


def validate_profile(data, partial=False):
    allowed = {"name", "role", "grants", "timezone", "work_hours", "update_interval_minutes"}
    if set(data) - allowed:
        fail(422, "VALIDATION_ERROR")
    if (not partial or "name" in data) and (
        not isinstance(data.get("name"), str)
        or not data["name"].strip()
        or "\x00" in data["name"]
        or len(data["name"]) > 120
    ):
        fail(422, "VALIDATION_ERROR")
    if (not partial or "role" in data) and data.get("role") not in ("viewer", "executor"):
        fail(422, "VALIDATION_ERROR")
    if "timezone" in data:
        try:
            ZoneInfo(data["timezone"])
        except (TypeError, ValueError, ZoneInfoNotFoundError):
            fail(422, "VALIDATION_ERROR")
    n = data.get("update_interval_minutes")
    if n is not None and (
        not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= 2147483647
    ):
        fail(422, "VALIDATION_ERROR")
    if "work_hours" in data:
        if not isinstance(data["work_hours"], list):
            fail(422, "VALIDATION_ERROR")
        intervals = {}
        for item in data["work_hours"]:
            if not isinstance(item, dict) or set(item) != {"weekday", "start_local", "end_local"}:
                fail(422, "VALIDATION_ERROR")
            weekday, start, end = item["weekday"], item["start_local"], item["end_local"]
            if (
                not isinstance(weekday, int)
                or isinstance(weekday, bool)
                or weekday not in range(1, 8)
                or not isinstance(start, str)
                or not isinstance(end, str)
                or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", start)
                or not (end == "24:00" or re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", end))
                or start >= end
            ):
                fail(422, "VALIDATION_ERROR")
            if any(
                start < prev_end and end > prev_start
                for prev_start, prev_end in intervals.setdefault(weekday, [])
            ):
                fail(422, "VALIDATION_ERROR")
            intervals[weekday].append((start, end))


def update_profile(conn, wid, uid, data):
    if "timezone" in data:
        conn.execute(
            "UPDATE user_settings SET timezone=%s,version=version+1,updated_at=now() WHERE user_id=%s",
            (data["timezone"], uid),
        )
    if "work_hours" in data:
        conn.execute("DELETE FROM work_hours WHERE settings_user_id=%s", (uid,))
        for item in data["work_hours"]:
            conn.execute(
                "INSERT INTO work_hours(workspace_id,settings_user_id,weekday,starts_local,ends_local) VALUES(%s,%s,%s,%s,%s)",
                (wid, uid, item["weekday"], item["start_local"], item["end_local"]),
            )


def _encode_cursor(payload, secret):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    mac = hmac.new(secret.encode(), raw, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac + raw).decode()


def _decode_cursor(value, secret):
    try:
        if len(value) > 2048:
            raise ValueError()
        data = base64.b64decode(value.encode(), altchars=b"-_", validate=True)
        mac, raw = data[:32], data[32:]
        if not hmac.compare_digest(mac, hmac.new(secret.encode(), raw, hashlib.sha256).digest()):
            raise ValueError()
        payload = json.loads(raw)
        if not isinstance(payload, dict) or set(payload) != {
            "after",
            "as_of",
            "revision",
            "state",
            "workspace",
        }:
            raise ValueError()
        uuid.UUID(payload["after"])
        return payload
    except (ValueError, TypeError, KeyError):
        fail(422, "INVALID_CURSOR")


@router.get("/agents")
def list_agents(
    request: Request, limit: int = 20, cursor: str | None = None, state: str | None = None
):
    if (
        limit < 1
        or limit > 100
        or (state is not None and state not in ("active", "suspended", "revoked"))
    ):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request)
        wid = user["workspace_id"]
        snapshot = conn.execute(
            "SELECT access_revision, clock_timestamp() AS now FROM workspace WHERE id=%s", (wid,)
        ).fetchone()
        secret = request.cookies["__Host-axis_session"]
        if cursor:
            payload = _decode_cursor(cursor, secret)
            if (
                payload["revision"] != snapshot["access_revision"]
                or payload["state"] != state
                or payload["workspace"] != str(wid)
            ):
                fail(422, "INVALID_CURSOR")
            as_of = payload["as_of"]
            after = payload["after"]
        else:
            as_of, after = snapshot["now"].isoformat(), None
        args = [wid, as_of]
        sql = "SELECT * FROM app_user WHERE workspace_id=%s AND role IN ('viewer','executor') AND created_at<=%s"
        if state is not None:
            sql += " AND state=%s"
            args.append(state)
        if after:
            sql += " AND id>%s"
            args.append(after)
        rows = conn.execute(sql + " ORDER BY id LIMIT %s", (*args, limit + 1)).fetchall()
        truncated = len(rows) > limit
        next_cursor = (
            _encode_cursor(
                {
                    "after": str(rows[limit - 1]["id"]),
                    "as_of": as_of,
                    "revision": snapshot["access_revision"],
                    "state": state,
                    "workspace": str(wid),
                },
                secret,
            )
            if truncated
            else None
        )
        return {
            "items": [serialize(conn, r) for r in rows[:limit]],
            "next_cursor": next_cursor,
            "truncated": truncated,
            "as_of": as_of,
        }


@router.post("/agents", status_code=201)
def create_agent(request: Request, response: Response, body: dict):
    if not isinstance(body, dict):
        fail(422, "VALIDATION_ERROR")
    validate_profile(body)
    with db.connection() as conn:
        user = owner(conn, request, True)
        wid, actor = user["workspace_id"], user["user_id"]

        def execute():
            uid = uuid.uuid4()
            conn.execute(
                "INSERT INTO app_user(id,workspace_id,display_name,role,state,update_interval_minutes) VALUES(%s,%s,%s,%s,'active',%s)",
                (uid, wid, body["name"].strip(), body["role"], body.get("update_interval_minutes")),
            )
            conn.execute(
                "INSERT INTO user_settings(user_id,workspace_id,timezone,week_start) VALUES(%s,%s,%s,1)",
                (uid, wid, body.get("timezone", "UTC")),
            )
            update_profile(conn, wid, uid, body)
            replace_grants(conn, wid, uid, actor, body.get("grants", []))
            conn.execute(
                "UPDATE workspace SET access_revision=access_revision+1 WHERE id=%s", (wid,)
            )
            db.audit(conn, actor, "agent.create", uid)
            return serialize(conn, get_agent(conn, wid, uid))

        result = db.command(conn, actor, request, body, execute)
        response.headers["Location"] = "/api/v1/agents/" + str(result["data"]["id"])
        return result


@router.post("/agents/access")
def access_all(request: Request, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) != {"expected_version", "suspended"}
        or type(body["suspended"]) is not bool
    ):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        wid, actor = user["workspace_id"], user["user_id"]

        def execute():
            row = conn.execute("SELECT version FROM workspace WHERE id=%s", (wid,)).fetchone()
            check_version(row, body["expected_version"])
            row = conn.execute(
                "UPDATE workspace SET agents_suspended=%s,version=version+1,access_revision=access_revision+1 WHERE id=%s RETURNING version",
                (body["suspended"], wid),
            ).fetchone()
            db.audit(conn, actor, "agents.suspend" if body["suspended"] else "agents.resume", wid)
            return {"suspended": body["suspended"], "workspace_version": row["version"]}

        return db.command(conn, actor, request, body, execute)


@router.get("/agents/{agent_id}")
def read_agent(agent_id: str, request: Request):
    with db.connection() as conn:
        user = owner(conn, request)
        return serialize(conn, get_agent(conn, user["workspace_id"], agent_id))


@router.patch("/agents/{agent_id}")
def patch_agent(agent_id: str, request: Request, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) != {"expected_version", "patch"}
        or not isinstance(body["patch"], dict)
        or not body["patch"]
    ):
        fail(422, "VALIDATION_ERROR")
    patch = body["patch"]
    validate_profile(patch, True)
    with db.connection() as conn:
        user = owner(conn, request, True)
        wid, actor = user["workspace_id"], user["user_id"]

        def execute():
            row = get_agent(conn, wid, agent_id, True)
            check_version(row, body["expected_version"])
            if row["state"] == "revoked":
                fail(403, "ACCOUNT_SUSPENDED")
            if "role" in patch and row["role"] != patch["role"]:
                conn.execute(
                    "UPDATE agent_token SET revoked_at=now(),secret_verifier=NULL WHERE user_id=%s AND revoked_at IS NULL",
                    (row["id"],),
                )
            conn.execute(
                """UPDATE app_user SET display_name=%s,role=%s,update_interval_minutes=%s,version=version+1,updated_at=now() WHERE id=%s""",
                (
                    patch.get("name", row["display_name"]).strip(),
                    patch.get("role", row["role"]),
                    patch.get("update_interval_minutes", row["update_interval_minutes"]),
                    row["id"],
                ),
            )
            update_profile(conn, wid, row["id"], patch)
            if "grants" in patch:
                replace_grants(conn, wid, row["id"], actor, patch["grants"])
            conn.execute(
                "UPDATE workspace SET access_revision=access_revision+1 WHERE id=%s", (wid,)
            )
            db.audit(conn, actor, "agent.update", row["id"])
            return serialize(conn, get_agent(conn, wid, agent_id))

        return db.command(conn, actor, request, body, execute)


@router.post("/agents/{agent_id}/access")
def access_agent(agent_id: str, request: Request, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) != {"expected_version", "state"}
        or body["state"] not in ("active", "suspended")
    ):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        wid, actor = user["workspace_id"], user["user_id"]

        def execute():
            row = get_agent(conn, wid, agent_id, True)
            check_version(row, body["expected_version"])
            if row["state"] == "revoked":
                fail(403, "ACCOUNT_SUSPENDED")
            conn.execute(
                "UPDATE app_user SET state=%s,version=version+1,updated_at=now() WHERE id=%s",
                (body["state"], row["id"]),
            )
            conn.execute(
                "UPDATE workspace SET access_revision=access_revision+1 WHERE id=%s", (wid,)
            )
            db.audit(conn, actor, "agent.access", row["id"])
            return serialize(conn, get_agent(conn, wid, agent_id))

        return db.command(conn, actor, request, body, execute)


@router.api_route("/agents/{agent_id}/token", methods=["POST", "DELETE"])
def agent_token(agent_id: str, request: Request, body: dict):
    if not isinstance(body, dict) or set(body) != {"expected_version"}:
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        wid, actor = user["workspace_id"], user["user_id"]

        def execute():
            row = get_agent(conn, wid, agent_id, True)
            check_version(row, body["expected_version"])
            if row["state"] == "revoked":
                fail(403, "ACCOUNT_SUSPENDED")
            old = conn.execute(
                "UPDATE agent_token SET revoked_at=now(),secret_verifier=NULL WHERE user_id=%s AND revoked_at IS NULL RETURNING id,revoked_at",
                (row["id"],),
            ).fetchone()
            conn.execute(
                "UPDATE app_user SET version=version+1,updated_at=now() WHERE id=%s", (row["id"],)
            )
            conn.execute(
                "UPDATE workspace SET access_revision=access_revision+1 WHERE id=%s", (wid,)
            )
            db.audit(conn, actor, "agent.token." + request.method.lower(), row["id"])
            if request.method == "DELETE":
                if not old:
                    fail(404, "NOT_FOUND")
                return {
                    "agent_id": str(row["id"]),
                    "token_id": str(old["id"]),
                    "revoked_at": old["revoked_at"].isoformat(),
                    "agent_version": row["version"] + 1,
                }
            secret, token_id = tokens.issue_secret(), uuid.uuid4()
            created = conn.execute(
                "INSERT INTO agent_token(id,workspace_id,user_id,agent_role,secret_verifier) VALUES(%s,%s,%s,%s,%s) RETURNING created_at",
                (token_id, wid, row["id"], row["role"], tokens.verifier(secret)),
            ).fetchone()
            return {
                "agent_id": str(row["id"]),
                "token_id": str(token_id),
                "secret": secret,
                "created_at": created["created_at"].isoformat(),
                "agent_version": row["version"] + 1,
            }

        return db.command(conn, actor, request, body, execute)


@router.get("/settings")
def get_settings(request: Request):
    with db.connection() as conn:
        user = owner(conn, request)
        row = conn.execute(
            """SELECT w.id,w.owner_id,w.version AS workspace_version,w.agents_suspended,
            s.version,s.timezone,s.week_start FROM workspace w JOIN user_settings s ON s.user_id=w.owner_id
            WHERE w.id=%s""",
            (user["workspace_id"],),
        ).fetchone()
        return {
            "workspace_id": str(row["id"]),
            "owner_id": str(row["owner_id"]),
            "workspace_version": row["workspace_version"],
            "version": row["version"],
            "timezone": row["timezone"],
            "week_start": row["week_start"],
            "inbox_open_count": conn.execute(
                """SELECT count(*) AS n FROM task WHERE workspace_id=%s AND project_id IS NULL
                   AND deleted_at IS NULL AND archived_at IS NULL AND status NOT IN ('done','cancelled')""",
                (user["workspace_id"],),
            ).fetchone()["n"],
            "work_hours": work_hours(conn, row["owner_id"]),
            "agents_suspended": row["agents_suspended"],
        }
