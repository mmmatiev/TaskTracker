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


def connection():
    return psycopg.connect(
        host="postgres",
        dbname="axis",
        user="axis_core",
        password=password("postgres"),
        sslmode="verify-full",
        sslrootcert="/run/axis/ca.crt",
        connect_timeout=3,
        row_factory=dict_row,
    )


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


def command(conn, actor_id, request, body, execute):
    try:
        key = UUID(request.headers.get("idempotency-key", ""))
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
        return old["result"]
    oid = uuid4()
    token = operation_id.set(oid)
    try:
        data = jsonable_encoder(execute())
    finally:
        operation_id.reset(token)
    versions = []
    if "workspace_version" in data:
        wid = conn.execute("SELECT id FROM workspace").fetchone()["id"]
        versions.append(
            dict(resource_type="workspace", id=str(wid), version=data["workspace_version"])
        )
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
    status = 201 if operation == "POST /api/v1/agents" else 200
    conn.execute(
        """INSERT INTO command_receipt(workspace_id,actor_id,operation,idempotency_key,
        fingerprint,operation_id,result,response_status)
        SELECT id,%s,%s,%s,%s,%s,%s,%s FROM workspace""",
        (actor_id, operation, key, fingerprint, oid, Jsonb(saved), status),
    )
    return result
