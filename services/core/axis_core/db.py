"""Transactional access operations. Callers authenticate before reading receipts."""

import hashlib
import hmac
import json
from contextvars import ContextVar
from datetime import datetime, timezone
from uuid import UUID, uuid4

import psycopg
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from axis_core.dependencies import password

request_id = ContextVar("request_id", default=None)
operation_id = ContextVar("operation_id", default=None)


def connection(*, recovery=False):
    conn = psycopg.connect(
        host="postgres",
        dbname="axis",
        user="axis_core",
        password=password("postgres"),
        sslmode="verify-full",
        sslrootcert="/run/axis/ca.crt",
        connect_timeout=3,
        row_factory=dict_row,
    )
    try:
        if (
            not recovery
            and conn.execute("SELECT 1 FROM workspace WHERE recovery_pending").fetchone()
        ):
            raise HTTPException(503, "UNAVAILABLE")
    except Exception:
        conn.close()
        raise
    return conn


def audit(conn, actor_id, action, target_id=None):
    conn.execute(
        """INSERT INTO audit_event (workspace_id,actor_id,actor_type,action,target_id,
        operation_id,correlation_id) SELECT id,%s,%s,%s,%s,%s,%s FROM workspace""",
        (
            actor_id,
            "user" if actor_id else "unknown",
            action,
            target_id,
            operation_id.get(),
            request_id.get(),
        ),
    )


def record_change(
    conn, entity_kind, entity_id, entity_version, action="upsert", *, task_id=None, attempt_id=None
):
    row = conn.execute(
        "UPDATE workspace SET change_position=change_position+1 RETURNING id, change_position"
    ).fetchone()
    conn.execute(
        """INSERT INTO change_entry(workspace_id,position,entity_kind,entity_id,entity_version,
        action,operation_id,task_id,attempt_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            row["id"],
            row["change_position"],
            entity_kind,
            entity_id,
            entity_version,
            action,
            operation_id.get(),
            task_id,
            attempt_id,
        ),
    )


def task_versions(operation, data):
    method, path = operation.split(" ", 1)
    if "task_version" in data:
        task_id = data.get("task_id")
        if task_id is None and "/tasks/" in path:
            task_id = path.split("/tasks/", 1)[1].split("/", 1)[0]
        return [dict(resource_type="task", id=task_id, version=data["task_version"])]
    if "id" in data and "version" in data:
        return [dict(resource_type="task", id=data["id"], version=data["version"])]
    return []


def project_versions(operation, data):
    method, path = operation.split(" ", 1)
    if path.endswith("/context"):
        return [
            dict(resource_type="project", id=data["project_id"], version=data["project_version"])
        ]
    if "/sections/" in path:
        return [dict(resource_type="section", id=data["id"], version=data["version"])]
    if path.endswith("/sections") and method == "POST":
        return [
            dict(resource_type="section", id=data["id"], version=data["version"]),
            dict(resource_type="project", id=data["project_id"], version=data["project_version"]),
        ]
    return [dict(resource_type="project", id=data["id"], version=data["version"])]


def command(conn, actor_id, request, body, execute, *, key=None, project_receipt=None):
    try:
        key = UUID(key or request.headers.get("idempotency-key", ""))
    except ValueError:
        raise HTTPException(400, "IDEMPOTENCY_KEY_REQUIRED") from None
    path = request.url.path
    operation = f"{request.method} {path}"
    normalized = json.dumps(jsonable_encoder(body), sort_keys=True, separators=(",", ":")).encode()
    # A password change invalidates this session. Never keep a reusable password oracle.
    if path.endswith("/session/password"):
        fingerprint = hmac.digest(
            request.cookies["__Host-axis_session"].encode(), normalized, "sha256"
        )
    else:
        fingerprint = hashlib.sha256(normalized).digest()
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (str(key),))
    conn.execute("DELETE FROM command_receipt WHERE expires_at <= now()")
    conn.execute(
        "UPDATE command_receipt SET result=NULL WHERE result_expires_at<=now() AND result IS NOT NULL"
    )
    old = conn.execute(
        """SELECT fingerprint,result FROM command_receipt
         WHERE actor_id=%s AND operation=%s AND idempotency_key=%s""",
        (actor_id, operation, key),
    ).fetchone()
    if old:
        if old["result"] is None:
            raise HTTPException(409, "IDEMPOTENCY_EXPIRED")
        if not hmac.compare_digest(old["fingerprint"], fingerprint):
            raise HTTPException(409, "IDEMPOTENCY_MISMATCH")
        result = old["result"]
        if project_receipt is not None:
            result.pop("_access_revision", None)  # receipts written by earlier Core versions
            result["data"] = project_receipt(result["data"])
        return result
    oid = uuid4()
    token = operation_id.set(oid)
    try:
        data = jsonable_encoder(execute())
    finally:
        operation_id.reset(token)
    versions = []
    if isinstance(data, dict) and "_versions" in data:
        versions = data.pop("_versions")
    elif "workspace_version" in data:
        wid = conn.execute("SELECT id FROM workspace").fetchone()["id"]
        versions.append(
            dict(resource_type="workspace", id=str(wid), version=data["workspace_version"])
        )
    elif "/api/v1/projects" in path:
        versions = project_versions(operation, data)
        if "/sections/" in path and "swap_with" in body:
            swap = body["swap_with"]
            versions.append(
                dict(resource_type="section", id=swap["id"], version=swap["expected_version"] + 1)
            )
    elif project_receipt is not None:
        versions = task_versions(operation, data)
    elif "/api/v1/tasks" in path:
        versions = task_versions(operation, data)
    elif "version" in data or "agent_version" in data:
        versions.append(
            dict(
                resource_type="agent",
                id=data.get("agent_id", data.get("id")),
                version=data.get("agent_version", data.get("version")),
            )
        )
    result = dict(
        operation_id=str(oid),
        committed_at=datetime.now(timezone.utc).isoformat(),
        data=data,
        versions=versions,
    )
    saved = result
    if "secret" in data:
        safe = data.copy()
        del safe["secret"]
        saved = dict(result, data=dict(safe, secret_already_issued=True))
    created = (
        operation
        in (
            "POST /api/v1/agents",
            "POST /api/v1/projects",
            "POST /api/v1/tasks",
            "POST /api/v1/calendar/intervals",
        )
        or (operation.startswith("POST /api/v1/projects/") and operation.endswith("/sections"))
        or (
            operation.startswith("POST /api/v1/tasks/")
            and (
                operation.endswith("/checklist")
                or operation.endswith("/comments")
                or operation.endswith("/series")
                or operation.endswith("/assign")
            )
        )
    )
    status = 201 if created else 200
    conn.execute(
        """INSERT INTO command_receipt(workspace_id,actor_id,operation,idempotency_key,
        fingerprint,operation_id,result,response_status)
        SELECT id,%s,%s,%s,%s,%s,%s,%s FROM workspace""",
        (actor_id, operation, key, fingerprint, oid, Jsonb(saved), status),
    )
    return result
