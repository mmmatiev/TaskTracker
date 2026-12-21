"""Owner project, section and context API plus internal reads for future MCP."""

import base64
import hashlib
import hmac
import json
import uuid
from datetime import date, datetime
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Request, Response
from psycopg.types.json import Jsonb

from axis_core import cache, db, sessions
from axis_core.policy import allowed

router = APIRouter()
TEXT_LIMIT = 64 * 1024
NAME_LIMIT = 200
SOURCE_LIMIT = 50
URL_LIMIT = 2048
BIGINT_MIN = -(2**63)
BIGINT_MAX = 2**63 - 1
PROJECT_META = """id, workspace_id, name, status, status_before_archive, due_date, due_at,
 due_timezone, current_context_revision, version, created_at, updated_at"""
CONTEXT_META = "project_id, revision, author_id, created_at"


def fail(status, code):
    raise HTTPException(status, detail=code)


def owner(conn, request, lock=False):
    principal = sessions.require_owner(request, conn)
    if lock:
        conn.execute(
            "SELECT id FROM workspace WHERE id=%s FOR UPDATE", (principal["workspace_id"],)
        )
    return principal


def parse_uuid(value, missing=404):
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        fail(missing, "NOT_FOUND" if missing == 404 else "VALIDATION_ERROR")


def int_ok(value, minimum=BIGINT_MIN, maximum=BIGINT_MAX):
    return isinstance(value, int) and not isinstance(value, bool) and minimum <= value <= maximum


def version_ok(value):
    return int_ok(value, 1, BIGINT_MAX)


def check_version(row, value):
    if not version_ok(value):
        fail(422, "VALIDATION_ERROR")
    if row["version"] != value:
        fail(409, "VERSION_CONFLICT")


def text_ok(value, limit=TEXT_LIMIT, empty=True):
    return (
        isinstance(value, str)
        and "\x00" not in value
        and (empty or value.strip())
        and len(value.encode("utf-8")) <= limit
    )


def name_ok(value):
    return (
        isinstance(value, str)
        and value.strip()
        and "\x00" not in value
        and len(value.strip()) <= NAME_LIMIT
    )


def parse_due(value):
    if value is None:
        return None, None, None
    if not isinstance(value, dict):
        fail(422, "VALIDATION_ERROR")
    kind = value.get("kind")
    if kind == "date":
        if set(value) != {"kind", "date", "timezone"}:
            fail(422, "VALIDATION_ERROR")
        try:
            due_date = date.fromisoformat(value["date"])
            ZoneInfo(value["timezone"])
        except (TypeError, ValueError, ZoneInfoNotFoundError):
            fail(422, "VALIDATION_ERROR")
        if due_date.isoformat() != value["date"]:
            fail(422, "VALIDATION_ERROR")
        return due_date, None, value["timezone"]
    if kind == "datetime":
        if set(value) != {"kind", "at"} or not isinstance(value["at"], str):
            fail(422, "VALIDATION_ERROR")
        try:
            due_at = datetime.fromisoformat(value["at"].replace("Z", "+00:00"))
        except ValueError:
            fail(422, "VALIDATION_ERROR")
        if due_at.tzinfo is None:
            fail(422, "VALIDATION_ERROR")
        return None, due_at, None
    fail(422, "VALIDATION_ERROR")


def due_json(row):
    if row["due_date"] is not None:
        return {
            "kind": "date",
            "date": row["due_date"].isoformat(),
            "timezone": row["due_timezone"],
        }
    if row["due_at"] is not None:
        return {"kind": "datetime", "at": row["due_at"].isoformat()}
    return None


def grants_for(conn, user_id):
    rows = conn.execute("SELECT * FROM access_grant WHERE user_id=%s", (user_id,)).fetchall()
    grants = []
    for grant in rows:
        kind = grant["scope_kind"]
        scope_id = grant["workspace_id"] if kind == "workspace" else grant[kind + "_id"]
        grants.append(
            {
                "permission": grant["permission"],
                "effect": grant["effect"],
                "scope": {"type": kind, "id": str(scope_id)},
            }
        )
    return grants


def load_actor(conn, actor_id):
    try:
        actor_id = uuid.UUID(str(actor_id))
    except (ValueError, TypeError, AttributeError):
        fail(404, "NOT_FOUND")
    row = conn.execute(
        """SELECT u.id, u.workspace_id, u.role, u.state, w.agents_suspended, w.owner_id
           FROM app_user u JOIN workspace w ON w.id=u.workspace_id WHERE u.id=%s""",
        (actor_id,),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    return row


def prepare_actor(conn, actor_id, share=True):
    actor = load_actor(conn, actor_id)
    if share:
        conn.execute("SELECT id FROM workspace WHERE id=%s FOR SHARE", (actor["workspace_id"],))
    return load_actor(conn, actor_id)


def can_read_project(conn, actor, project_id):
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
        "read_project",
        workspace_id=str(actor["workspace_id"]),
        project_id=str(project_id),
        role=actor["role"],
    )


def project_visible_sql(actor):
    if actor["role"] == "owner" and actor["state"] == "active":
        return "", []
    if (
        actor["role"] not in ("viewer", "executor")
        or actor["state"] != "active"
        or actor["agents_suspended"]
    ):
        return " AND false", []
    return (
        """ AND EXISTS (
              SELECT 1 FROM access_grant g
              WHERE g.user_id=%s AND g.permission='read_project' AND g.effect='allow'
                AND g.scope_kind='project' AND g.project_id=project.id)
            AND NOT EXISTS (
              SELECT 1 FROM access_grant g
              WHERE g.user_id=%s AND g.permission='read_project' AND g.effect='deny'
                AND g.scope_kind='project' AND g.project_id=project.id)""",
        [actor["id"], actor["id"]],
    )


def require_project_meta(conn, actor, project_id, lock=False):
    project_id = parse_uuid(project_id)
    row = conn.execute(
        f"SELECT {PROJECT_META} FROM project WHERE workspace_id=%s AND id=%s"
        + (" FOR UPDATE" if lock else ""),
        (actor["workspace_id"], project_id),
    ).fetchone()
    if not row or not can_read_project(conn, actor, project_id):
        fail(404, "NOT_FOUND")
    return row


def require_project_row(conn, actor, project_id, lock=False):
    project_id = parse_uuid(project_id)
    row = conn.execute(
        "SELECT * FROM project WHERE workspace_id=%s AND id=%s" + (" FOR UPDATE" if lock else ""),
        (actor["workspace_id"], project_id),
    ).fetchone()
    if not row or not can_read_project(conn, actor, project_id):
        fail(404, "NOT_FOUND")
    return row


def project_fields(row):
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "goal": row["goal"],
        "description_md": row["description_md"],
        "status": row["status"],
        "due": due_json(row),
        "version": row["version"],
        "context_version": row["current_context_revision"],
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }


def project_dto(row):
    data = project_fields(row)
    data["task_counts"] = {"total": 0, "done": 0, "open": 0}
    return data


def with_task_counts(conn, actor, data):
    from axis_core.tasks import project_task_counts

    data = dict(data)
    data["task_counts"] = project_task_counts(conn, actor, data["id"])
    return data


def cached_project_hit(meta):
    cached = cache.get_json(cache.project_key(meta["workspace_id"], meta["id"], meta["version"]))
    if (
        isinstance(cached, dict)
        and cached.get("id") == str(meta["id"])
        and cached.get("version") == meta["version"]
        and cached.get("name") == meta["name"]
        and cached.get("status") == meta["status"]
        and cached.get("context_version") == meta["current_context_revision"]
    ):
        data = dict(cached)
        data["task_counts"] = {"total": 0, "done": 0, "open": 0}
        return data
    return None


def load_project_text(conn, meta):
    row = conn.execute(
        """SELECT goal, description_md FROM project
           WHERE workspace_id=%s AND id=%s AND version=%s""",
        (meta["workspace_id"], meta["id"], meta["version"]),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    full = dict(meta)
    full["goal"] = row["goal"]
    full["description_md"] = row["description_md"]
    return full


def cached_project(conn, meta):
    hit = cached_project_hit(meta)
    if hit:
        return hit
    full = load_project_text(conn, meta)
    fields = project_fields(full)
    cache.set_json(
        cache.project_key(meta["workspace_id"], meta["id"], meta["version"]),
        fields,
        cache.PROJECT_TTL,
    )
    return project_dto(full)


def context_dto(row):
    return {
        "project_id": str(row["project_id"]),
        "version": row["revision"],
        "author_id": str(row["author_id"]),
        "created_at": row["created_at"].isoformat(),
        "content_md": row["markdown"],
        "sources": row["sources"] if isinstance(row["sources"], list) else [],
    }


def cached_context(conn, workspace_id, meta):
    key = cache.context_key(workspace_id, meta["project_id"], meta["revision"])
    cached = cache.get_json(key)
    if (
        isinstance(cached, dict)
        and cached.get("project_id") == str(meta["project_id"])
        and cached.get("version") == meta["revision"]
        and cached.get("author_id") == str(meta["author_id"])
    ):
        return cached
    row = conn.execute(
        """SELECT markdown, sources FROM project_context_revision
           WHERE workspace_id=%s AND project_id=%s AND revision=%s""",
        (workspace_id, meta["project_id"], meta["revision"]),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    full = dict(meta)
    full["markdown"] = row["markdown"]
    full["sources"] = row["sources"]
    data = context_dto(full)
    cache.set_json(key, data, cache.CONTEXT_TTL)
    return data


def section_dto(row):
    return {
        "id": str(row["id"]),
        "project_id": str(row["project_id"]),
        "name": row["name"],
        "position": row["sort_order"],
        "version": row["version"],
    }


def revision_meta_dto(row):
    return {
        "version": row["revision"],
        "author_id": str(row["author_id"]),
        "created_at": row["created_at"].isoformat(),
    }


def read_project(conn, actor_id, project_id):
    actor = prepare_actor(conn, actor_id, True)
    return with_task_counts(
        conn, actor, cached_project(conn, require_project_meta(conn, actor, project_id))
    )


def read_context(conn, actor_id, project_id, version=None):
    actor = prepare_actor(conn, actor_id, True)
    project = require_project_meta(conn, actor, project_id)
    revision = project["current_context_revision"] if version is None else version
    if not version_ok(revision):
        fail(422, "VALIDATION_ERROR")
    meta = conn.execute(
        f"""SELECT {CONTEXT_META} FROM project_context_revision
            WHERE workspace_id=%s AND project_id=%s AND revision=%s""",
        (actor["workspace_id"], project["id"], revision),
    ).fetchone()
    if not meta:
        fail(404, "NOT_FOUND")
    return cached_context(conn, actor["workspace_id"], meta)


def require_mutable(row):
    if row["status"] == "archived":
        fail(409, "INVALID_TRANSITION")


def validate_project_fields(data, partial=False):
    allowed_fields = {"name", "goal", "description_md", "due"}
    if set(data) - allowed_fields:
        fail(422, "VALIDATION_ERROR")
    if (not partial or "name" in data) and not name_ok(data.get("name")):
        fail(422, "VALIDATION_ERROR")
    for field in ("goal", "description_md"):
        if field in data and data[field] is not None and not text_ok(data[field]):
            fail(422, "VALIDATION_ERROR")
        if not partial and field not in data:
            data[field] = None
    if "due" in data:
        parse_due(data["due"])
    elif not partial:
        data["due"] = None


def parse_sources(sources, author_id):
    if sources is None:
        return []
    if not isinstance(sources, list) or len(sources) > SOURCE_LIMIT:
        fail(422, "VALIDATION_ERROR")
    result = []
    for item in sources:
        if not isinstance(item, dict) or "author_id" in item:
            fail(422, "VALIDATION_ERROR")
        if set(item) - {"url", "label", "source_kind"}:
            fail(422, "VALIDATION_ERROR")
        url = item.get("url")
        if not isinstance(url, str) or not url or "\x00" in url or len(url) > URL_LIMIT:
            fail(422, "VALIDATION_ERROR")
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            fail(422, "VALIDATION_ERROR")
        if "source_kind" in item and item["source_kind"] != "external_link":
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


def like_pattern(value):
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _encode_cursor(payload, secret):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    mac = hmac.new(secret.encode(), raw, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac + raw).decode()


def _decode_cursor(value, secret, keys):
    try:
        if not secret or len(value) > 2048:
            raise ValueError()
        data = base64.b64decode(value.encode(), altchars=b"-_", validate=True)
        mac, raw = data[:32], data[32:]
        if not hmac.compare_digest(mac, hmac.new(secret.encode(), raw, hashlib.sha256).digest()):
            raise ValueError()
        payload = json.loads(raw)
        if not isinstance(payload, dict) or set(payload) != keys:
            raise ValueError()
        return payload
    except (ValueError, TypeError, KeyError):
        fail(422, "INVALID_CURSOR")


def page_limit(limit):
    if not int_ok(limit, 1, 100):
        fail(422, "VALIDATION_ERROR")


def record(conn, actor_id, action, target_id, kind, version, change="upsert"):
    db.audit(conn, actor_id, action, target_id)
    db.record_change(conn, kind, target_id, version, change)


def list_filters(status, q):
    if status is not None and status not in ("active", "completed", "archived"):
        fail(422, "VALIDATION_ERROR")
    if q is not None and (not isinstance(q, str) or "\x00" in q or len(q) > NAME_LIMIT):
        fail(422, "VALIDATION_ERROR")


def list_projects(conn, actor_id, limit=20, cursor=None, status=None, q=None, secret=""):
    page_limit(limit)
    list_filters(status, q)
    actor = prepare_actor(conn, actor_id, True)
    secret = secret or str(actor["id"])
    wid = actor["workspace_id"]
    snapshot = conn.execute(
        "SELECT access_revision, clock_timestamp() AS now FROM workspace WHERE id=%s", (wid,)
    ).fetchone()
    keys = {"actor", "after_created", "after_id", "as_of", "q", "revision", "status", "workspace"}
    if cursor:
        payload = _decode_cursor(cursor, secret, keys)
        if (
            payload["revision"] != snapshot["access_revision"]
            or payload["status"] != status
            or payload["q"] != q
            or payload["workspace"] != str(wid)
            or payload["actor"] != str(actor["id"])
        ):
            fail(422, "INVALID_CURSOR")
        as_of, after_created, after_id = (
            payload["as_of"],
            payload["after_created"],
            payload["after_id"],
        )
    else:
        as_of, after_created, after_id = snapshot["now"].isoformat(), None, None
    visible, vis_args = project_visible_sql(actor)
    args = [wid, as_of, *vis_args]
    sql = (
        f"SELECT {PROJECT_META}, goal, description_md FROM project WHERE workspace_id=%s AND created_at<=%s"
        + visible
    )
    if status is not None:
        sql += " AND status=%s"
        args.append(status)
    if q:
        sql += " AND (name ILIKE %s ESCAPE '\\' OR coalesce(goal,'') ILIKE %s ESCAPE '\\' OR coalesce(description_md,'') ILIKE %s ESCAPE '\\')"
        pattern = like_pattern(q)
        args.extend((pattern, pattern, pattern))
    if after_id:
        sql += " AND (created_at, id) > (%s, %s)"
        args.extend((after_created, after_id))
    rows = conn.execute(sql + " ORDER BY created_at, id LIMIT %s", (*args, limit + 1)).fetchall()
    truncated = len(rows) > limit
    next_cursor = (
        _encode_cursor(
            {
                "actor": str(actor["id"]),
                "after_created": rows[limit - 1]["created_at"].isoformat(),
                "after_id": str(rows[limit - 1]["id"]),
                "as_of": as_of,
                "q": q,
                "revision": snapshot["access_revision"],
                "status": status,
                "workspace": str(wid),
            },
            secret,
        )
        if truncated
        else None
    )
    from axis_core.tasks import project_cards

    return {
        "items": project_cards(conn, actor, rows[:limit]),
        "next_cursor": next_cursor,
        "truncated": truncated,
        "as_of": as_of,
    }


def list_sections(conn, actor_id, project_id, limit=20, cursor=None, secret=""):
    page_limit(limit)
    actor = prepare_actor(conn, actor_id, True)
    secret = secret or str(actor["id"])
    project = require_project_meta(conn, actor, project_id)
    wid = actor["workspace_id"]
    snapshot = conn.execute(
        "SELECT access_revision, clock_timestamp() AS now FROM workspace WHERE id=%s", (wid,)
    ).fetchone()
    keys = {"actor", "after_id", "after_order", "as_of", "project", "revision", "workspace"}
    if cursor:
        payload = _decode_cursor(cursor, secret, keys)
        if (
            payload["revision"] != snapshot["access_revision"]
            or payload["project"] != str(project["id"])
            or payload["workspace"] != str(wid)
            or payload["actor"] != str(actor["id"])
        ):
            fail(422, "INVALID_CURSOR")
        as_of, after_order, after_id = payload["as_of"], payload["after_order"], payload["after_id"]
    else:
        as_of, after_order, after_id = snapshot["now"].isoformat(), None, None
    args = [wid, project["id"], as_of]
    sql = """SELECT id, project_id, name, sort_order, version FROM project_section
             WHERE workspace_id=%s AND project_id=%s AND archived_at IS NULL AND created_at<=%s"""
    if after_id:
        sql += " AND (sort_order, id) > (%s, %s)"
        args.extend((after_order, after_id))
    rows = conn.execute(sql + " ORDER BY sort_order, id LIMIT %s", (*args, limit + 1)).fetchall()
    truncated = len(rows) > limit
    next_cursor = (
        _encode_cursor(
            {
                "actor": str(actor["id"]),
                "after_id": str(rows[limit - 1]["id"]),
                "after_order": rows[limit - 1]["sort_order"],
                "as_of": as_of,
                "project": str(project["id"]),
                "revision": snapshot["access_revision"],
                "workspace": str(wid),
            },
            secret,
        )
        if truncated
        else None
    )
    return {
        "items": [section_dto(r) for r in rows[:limit]],
        "next_cursor": next_cursor,
        "truncated": truncated,
        "as_of": as_of,
    }


def list_revisions(conn, actor_id, project_id, limit=20, cursor=None, secret=""):
    page_limit(limit)
    actor = prepare_actor(conn, actor_id, True)
    secret = secret or str(actor["id"])
    project = require_project_meta(conn, actor, project_id)
    wid = actor["workspace_id"]
    snapshot = conn.execute(
        "SELECT access_revision, clock_timestamp() AS now FROM workspace WHERE id=%s", (wid,)
    ).fetchone()
    keys = {"actor", "after", "as_of", "project", "revision", "workspace"}
    if cursor:
        payload = _decode_cursor(cursor, secret, keys)
        if (
            payload["revision"] != snapshot["access_revision"]
            or payload["project"] != str(project["id"])
            or payload["workspace"] != str(wid)
            or payload["actor"] != str(actor["id"])
        ):
            fail(422, "INVALID_CURSOR")
        as_of, after = payload["as_of"], payload["after"]
        if after is not None and not version_ok(after):
            fail(422, "INVALID_CURSOR")
    else:
        as_of, after = snapshot["now"].isoformat(), None
    args = [wid, project["id"], as_of]
    sql = f"""SELECT {CONTEXT_META} FROM project_context_revision
              WHERE workspace_id=%s AND project_id=%s AND created_at<=%s"""
    if after is not None:
        sql += " AND revision>%s"
        args.append(after)
    rows = conn.execute(sql + " ORDER BY revision LIMIT %s", (*args, limit + 1)).fetchall()
    truncated = len(rows) > limit
    next_cursor = (
        _encode_cursor(
            {
                "actor": str(actor["id"]),
                "after": rows[limit - 1]["revision"],
                "as_of": as_of,
                "project": str(project["id"]),
                "revision": snapshot["access_revision"],
                "workspace": str(wid),
            },
            secret,
        )
        if truncated
        else None
    )
    return {
        "items": [revision_meta_dto(r) for r in rows[:limit]],
        "next_cursor": next_cursor,
        "truncated": truncated,
        "as_of": as_of,
    }


@router.get("/projects")
def get_projects(
    request: Request,
    limit: int = 20,
    cursor: str | None = None,
    status: str | None = None,
    q: str | None = None,
):
    with db.connection() as conn:
        user = owner(conn, request)
        return list_projects(
            conn,
            user["user_id"],
            limit,
            cursor,
            status,
            q,
            request.cookies["__Host-axis_session"],
        )


@router.post("/projects", status_code=201)
def create_project(request: Request, response: Response, body: dict):
    if not isinstance(body, dict):
        fail(422, "VALIDATION_ERROR")
    validate_project_fields(body)
    due_date, due_at, due_timezone = parse_due(body.get("due"))
    with db.connection() as conn:
        user = owner(conn, request, True)
        wid, actor = user["workspace_id"], user["user_id"]

        def execute():
            pid = uuid.uuid4()
            conn.execute(
                """INSERT INTO project(id,workspace_id,name,goal,description_md,status,
                   due_date,due_at,due_timezone,current_context_revision,created_by)
                   VALUES(%s,%s,%s,%s,%s,'active',%s,%s,%s,1,%s)""",
                (
                    pid,
                    wid,
                    body["name"].strip(),
                    body.get("goal"),
                    body.get("description_md"),
                    due_date,
                    due_at,
                    due_timezone,
                    actor,
                ),
            )
            conn.execute(
                """INSERT INTO project_context_revision(workspace_id,project_id,revision,author_id,markdown,sources)
                   VALUES(%s,%s,1,%s,'',%s)""",
                (wid, pid, actor, Jsonb([])),
            )
            record(conn, actor, "project.create", pid, "project", 1)
            db.record_change(conn, "project_context", pid, 1)
            return with_task_counts(
                conn,
                prepare_actor(conn, actor, False),
                project_dto(conn.execute("SELECT * FROM project WHERE id=%s", (pid,)).fetchone()),
            )

        result = db.command(conn, actor, request, body, execute)
        response.headers["Location"] = "/api/v1/projects/" + str(result["data"]["id"])
        return result


@router.get("/projects/{project_id}")
def get_project(project_id: str, request: Request):
    with db.connection() as conn:
        user = owner(conn, request)
        return read_project(conn, user["user_id"], project_id)


@router.patch("/projects/{project_id}")
def patch_project(project_id: str, request: Request, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) != {"expected_version", "patch"}
        or not isinstance(body["patch"], dict)
        or not body["patch"]
    ):
        fail(422, "VALIDATION_ERROR")
    patch = body["patch"]
    validate_project_fields(patch, True)
    if not version_ok(body["expected_version"]):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor = user["user_id"]

        def execute():
            row = require_project_row(conn, prepare_actor(conn, actor, False), project_id, True)
            require_mutable(row)
            check_version(row, body["expected_version"])
            due_date, due_at, due_timezone = (
                parse_due(patch["due"])
                if "due" in patch
                else (row["due_date"], row["due_at"], row["due_timezone"])
            )
            conn.execute(
                """UPDATE project SET name=%s, goal=%s, description_md=%s, due_date=%s, due_at=%s,
                   due_timezone=%s, version=version+1, updated_at=now() WHERE id=%s""",
                (
                    patch.get("name", row["name"]).strip(),
                    patch["goal"] if "goal" in patch else row["goal"],
                    patch["description_md"] if "description_md" in patch else row["description_md"],
                    due_date,
                    due_at,
                    due_timezone,
                    row["id"],
                ),
            )
            updated = conn.execute("SELECT * FROM project WHERE id=%s", (row["id"],)).fetchone()
            record(conn, actor, "project.update", row["id"], "project", updated["version"])
            return with_task_counts(conn, prepare_actor(conn, actor, False), project_dto(updated))

        return db.command(conn, actor, request, body, execute)


@router.post("/projects/{project_id}/lifecycle")
def lifecycle_project(project_id: str, request: Request, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) != {"expected_version", "action"}
        or body["action"] not in ("complete", "reopen", "archive", "restore")
    ):
        fail(422, "VALIDATION_ERROR")
    if not version_ok(body["expected_version"]):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor = user["user_id"]

        def execute():
            row = require_project_row(conn, prepare_actor(conn, actor, False), project_id, True)
            check_version(row, body["expected_version"])
            action, status = body["action"], row["status"]
            before = row["status_before_archive"]
            if action == "complete" and status == "active":
                status, before = "completed", None
            elif action == "reopen" and status == "completed":
                status, before = "active", None
            elif action == "archive" and status in ("active", "completed"):
                before, status = status, "archived"
            elif action == "restore" and status == "archived" and before in ("active", "completed"):
                status, before = before, None
            else:
                fail(409, "INVALID_TRANSITION")
            conn.execute(
                """UPDATE project SET status=%s, status_before_archive=%s, version=version+1, updated_at=now()
                   WHERE id=%s""",
                (status, before, row["id"]),
            )
            updated = conn.execute("SELECT * FROM project WHERE id=%s", (row["id"],)).fetchone()
            record(conn, actor, "project." + action, row["id"], "project", updated["version"])
            actor_row = prepare_actor(conn, actor, False)
            data = with_task_counts(conn, actor_row, project_dto(updated))
            from axis_core.tasks import project_active_tasks

            data["active_tasks"] = project_active_tasks(conn, actor_row, row["id"])
            return data

        return db.command(conn, actor, request, body, execute)


@router.get("/projects/{project_id}/sections")
def get_sections(project_id: str, request: Request, limit: int = 20, cursor: str | None = None):
    with db.connection() as conn:
        user = owner(conn, request)
        return list_sections(
            conn,
            user["user_id"],
            project_id,
            limit,
            cursor,
            request.cookies["__Host-axis_session"],
        )


@router.post("/projects/{project_id}/sections", status_code=201)
def create_section(project_id: str, request: Request, response: Response, body: dict):
    if not isinstance(body, dict) or set(body) - {"expected_version", "name", "position"}:
        fail(422, "VALIDATION_ERROR")
    if "expected_version" not in body or "name" not in body or not name_ok(body.get("name")):
        fail(422, "VALIDATION_ERROR")
    if not version_ok(body["expected_version"]):
        fail(422, "VALIDATION_ERROR")
    if "position" in body and not int_ok(body["position"]):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor = user["user_id"]
        wid = user["workspace_id"]

        def execute():
            project = require_project_row(conn, prepare_actor(conn, actor, False), project_id, True)
            require_mutable(project)
            check_version(project, body["expected_version"])
            if "position" in body:
                position = body["position"]
            else:
                current = conn.execute(
                    """SELECT coalesce(max(sort_order),0) AS n FROM project_section
                       WHERE workspace_id=%s AND project_id=%s AND archived_at IS NULL""",
                    (wid, project["id"]),
                ).fetchone()
                position = current["n"] + 1
                if not int_ok(position):
                    fail(422, "VALIDATION_ERROR")
            if occupied_position(conn, project["id"], position):
                fail(409, "VERSION_CONFLICT")
            sid = uuid.uuid4()
            conn.execute(
                """INSERT INTO project_section(id,workspace_id,project_id,name,sort_order)
                   VALUES(%s,%s,%s,%s,%s)""",
                (sid, wid, project["id"], body["name"].strip(), position),
            )
            conn.execute(
                "UPDATE project SET version=version+1, updated_at=now() WHERE id=%s",
                (project["id"],),
            )
            section = conn.execute("SELECT * FROM project_section WHERE id=%s", (sid,)).fetchone()
            updated = conn.execute(
                "SELECT version FROM project WHERE id=%s", (project["id"],)
            ).fetchone()
            record(conn, actor, "section.create", sid, "section", 1)
            db.record_change(conn, "project", project["id"], updated["version"])
            data = section_dto(section)
            data["project_version"] = updated["version"]
            return data

        result = db.command(conn, actor, request, body, execute)
        response.headers["Location"] = (
            "/api/v1/projects/"
            + str(result["data"]["project_id"])
            + "/sections/"
            + str(result["data"]["id"])
        )
        return result


def load_section(conn, wid, project_id, section_id, lock=False):
    section_id = parse_uuid(section_id)
    row = conn.execute(
        """SELECT * FROM project_section WHERE workspace_id=%s AND project_id=%s AND id=%s
           AND archived_at IS NULL"""
        + (" FOR UPDATE" if lock else ""),
        (wid, project_id, section_id),
    ).fetchone()
    if not row:
        fail(404, "NOT_FOUND")
    return row


def occupied_position(conn, project_id, position):
    # Call after locking the parent project, as for all mutations of its sections.
    return conn.execute(
        """SELECT * FROM project_section WHERE project_id=%s AND sort_order=%s
           AND archived_at IS NULL FOR UPDATE""",
        (project_id, position),
    ).fetchone()


@router.patch("/projects/{project_id}/sections/{section_id}")
def patch_section(project_id: str, section_id: str, request: Request, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) - {"expected_version", "patch", "swap_with"}
        or not {"expected_version", "patch"} <= set(body)
        or not isinstance(body["patch"], dict)
        or not body["patch"]
        or set(body["patch"]) - {"name", "position"}
    ):
        fail(422, "VALIDATION_ERROR")
    patch = body["patch"]
    swap = body.get("swap_with")
    if "swap_with" in body and (
        "position" not in patch
        or not isinstance(swap, dict)
        or set(swap) != {"id", "expected_version"}
        or not version_ok(swap["expected_version"])
    ):
        fail(422, "VALIDATION_ERROR")
    if "name" in patch and not name_ok(patch["name"]):
        fail(422, "VALIDATION_ERROR")
    if "position" in patch and not int_ok(patch["position"]):
        fail(422, "VALIDATION_ERROR")
    if not version_ok(body["expected_version"]):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor, wid = user["user_id"], user["workspace_id"]

        def execute():
            project = require_project_row(conn, prepare_actor(conn, actor, False), project_id, True)
            require_mutable(project)
            row = load_section(conn, wid, project["id"], section_id, True)
            check_version(row, body["expected_version"])
            if "position" in patch:
                other = occupied_position(conn, project["id"], patch["position"])
                if swap:
                    if not other or other["id"] == row["id"] or str(other["id"]) != swap["id"]:
                        fail(409, "VERSION_CONFLICT")
                    check_version(other, swap["expected_version"])
                    conn.execute(
                        """UPDATE project_section SET sort_order=%s, version=version+1,
                           updated_at=now() WHERE id=%s""",
                        (row["sort_order"], other["id"]),
                    )
                    record(
                        conn, actor, "section.update", other["id"], "section", other["version"] + 1
                    )
                elif other and other["id"] != row["id"]:
                    fail(409, "VERSION_CONFLICT")
            conn.execute(
                """UPDATE project_section SET name=%s, sort_order=%s, version=version+1, updated_at=now()
                   WHERE id=%s""",
                (
                    patch.get("name", row["name"]).strip(),
                    patch.get("position", row["sort_order"]),
                    row["id"],
                ),
            )
            updated = conn.execute(
                "SELECT * FROM project_section WHERE id=%s", (row["id"],)
            ).fetchone()
            record(conn, actor, "section.update", row["id"], "section", updated["version"])
            return section_dto(updated)

        return db.command(conn, actor, request, body, execute)


@router.delete("/projects/{project_id}/sections/{section_id}")
def delete_section(project_id: str, section_id: str, request: Request, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) != {"expected_version", "move_tasks_to_section_id", "expected_task_versions"}
        or not isinstance(body["expected_task_versions"], list)
    ):
        fail(422, "VALIDATION_ERROR")
    if not version_ok(body["expected_version"]):
        fail(422, "VALIDATION_ERROR")
    target = body["move_tasks_to_section_id"]
    if target is not None:
        parse_uuid(target, 422)
    for item in body["expected_task_versions"]:
        if not isinstance(item, dict) or set(item) != {"id", "version"}:
            fail(422, "VALIDATION_ERROR")
        parse_uuid(item["id"], 422)
        if not version_ok(item["version"]):
            fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor, wid = user["user_id"], user["workspace_id"]

        def execute():
            project = require_project_row(conn, prepare_actor(conn, actor, False), project_id, True)
            require_mutable(project)
            row = load_section(conn, wid, project["id"], section_id, True)
            check_version(row, body["expected_version"])
            if target is not None:
                dest = load_section(conn, wid, project["id"], target)
                if dest["id"] == row["id"]:
                    fail(422, "VALIDATION_ERROR")
            from axis_core.tasks import move_section_tasks
            from axis_core.series_apply import section_in_use

            busy = section_in_use(conn, row["id"])
            if busy:
                raise HTTPException(
                    409, detail={"code": "SECTION_IN_USE", "details": {"series_id": busy}}
                )

            moved = move_section_tasks(
                conn,
                actor,
                wid,
                project["id"],
                row["id"],
                target,
                body["expected_task_versions"],
            )
            conn.execute(
                """UPDATE project_section SET archived_at=now(), version=version+1, updated_at=now()
                   WHERE id=%s""",
                (row["id"],),
            )
            updated = conn.execute(
                "SELECT * FROM project_section WHERE id=%s", (row["id"],)
            ).fetchone()
            record(
                conn, actor, "section.archive", row["id"], "section", updated["version"], "remove"
            )
            data = {
                "id": str(row["id"]),
                "project_id": str(project["id"]),
                "archived": True,
                "moved_tasks": moved["count"],
                "version": updated["version"],
            }
            data["_versions"] = [
                dict(resource_type="section", id=str(row["id"]), version=updated["version"]),
                *moved["versions"],
            ]
            return data

        return db.command(conn, actor, request, body, execute)


@router.get("/projects/{project_id}/context")
def get_context(project_id: str, request: Request, version: int | None = None):
    with db.connection() as conn:
        user = owner(conn, request)
        return read_context(conn, user["user_id"], project_id, version)


@router.get("/projects/{project_id}/context/revisions")
def get_revisions(project_id: str, request: Request, limit: int = 20, cursor: str | None = None):
    with db.connection() as conn:
        user = owner(conn, request)
        return list_revisions(
            conn,
            user["user_id"],
            project_id,
            limit,
            cursor,
            request.cookies["__Host-axis_session"],
        )


@router.put("/projects/{project_id}/context")
def put_context(project_id: str, request: Request, body: dict):
    if (
        not isinstance(body, dict)
        or set(body) - {"expected_version", "content_md", "sources"}
        or "expected_version" not in body
        or "content_md" not in body
        or not text_ok(body.get("content_md"))
    ):
        fail(422, "VALIDATION_ERROR")
    if not version_ok(body["expected_version"]):
        fail(422, "VALIDATION_ERROR")
    with db.connection() as conn:
        user = owner(conn, request, True)
        actor, wid = user["user_id"], user["workspace_id"]
        sources = parse_sources(body.get("sources"), actor)

        def execute():
            project = require_project_row(conn, prepare_actor(conn, actor, False), project_id, True)
            require_mutable(project)
            check_version(project, body["expected_version"])
            revision = project["current_context_revision"] + 1
            if not version_ok(revision):
                fail(422, "VALIDATION_ERROR")
            conn.execute(
                """INSERT INTO project_context_revision(workspace_id,project_id,revision,author_id,markdown,sources)
                   VALUES(%s,%s,%s,%s,%s,%s)""",
                (wid, project["id"], revision, actor, body["content_md"], Jsonb(sources)),
            )
            conn.execute(
                """UPDATE project SET current_context_revision=%s, version=version+1, updated_at=now()
                   WHERE id=%s""",
                (revision, project["id"]),
            )
            row = conn.execute(
                """SELECT * FROM project_context_revision
                   WHERE workspace_id=%s AND project_id=%s AND revision=%s""",
                (wid, project["id"], revision),
            ).fetchone()
            updated = conn.execute(
                "SELECT version FROM project WHERE id=%s", (project["id"],)
            ).fetchone()
            record(conn, actor, "project.context", project["id"], "project", updated["version"])
            db.record_change(conn, "project_context", project["id"], revision)
            data = context_dto(row)
            data["project_version"] = updated["version"]
            return data

        return db.command(conn, actor, request, body, execute)
