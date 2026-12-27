"""Short-lived MCP contexts. Caller owns routing, tools and arguments."""

import hashlib
import hmac
import uuid

from fastapi import HTTPException

from axis_core import tokens
from axis_core.projects import load_actor

IDENTITY = "mcp"


def _deny(status, code):
    raise HTTPException(status, detail=code)


def _context(conn, raw_context_id):
    return conn.execute(
        """SELECT workspace_id, token_id, user_id, service_identity, requested_operation
           FROM mcp_auth_context WHERE context_verifier=%s AND expires_at > clock_timestamp()""",
        (tokens.verifier(raw_context_id),),
    ).fetchone()


def _bound(conn, user_id, token_id, workspace_id, write):
    conn.execute(
        "SELECT id FROM workspace WHERE id=%s " + ("FOR UPDATE" if write else "FOR SHARE"),
        (workspace_id,),
    )
    workspace = conn.execute(
        "SELECT access_revision, agents_suspended FROM workspace WHERE id=%s",
        (workspace_id,),
    ).fetchone()
    token = conn.execute(
        """SELECT id, secret_verifier FROM agent_token
           WHERE id=%s AND user_id=%s AND workspace_id=%s AND revoked_at IS NULL
             AND secret_verifier IS NOT NULL
             AND (expires_at IS NULL OR expires_at > clock_timestamp())""",
        (token_id, user_id, workspace_id),
    ).fetchone()
    if not workspace or not token:
        _deny(401, "TOKEN_REVOKED")
    actor = dict(load_actor(conn, user_id))
    if (
        actor["role"] not in ("viewer", "executor")
        or actor["state"] != "active"
        or actor["agents_suspended"]
        or workspace["agents_suspended"]
    ):
        _deny(403, "ACCOUNT_SUSPENDED")
    actor["access_revision"] = workspace["access_revision"]
    return actor, token


def issue(conn, secret: str, operation: str):
    if not isinstance(operation, str) or not operation:
        _deny(422, "VALIDATION_ERROR")
    if not isinstance(secret, str) or not secret:
        _deny(401, "TOKEN_REVOKED")
    principal = tokens.authenticate(conn, secret)
    actor, token = _bound(
        conn, principal["user_id"], principal["token_id"], principal["workspace_id"], False
    )
    conn.execute(
        "DELETE FROM mcp_auth_context WHERE user_id=%s AND expires_at <= now()",
        (actor["id"],),
    )
    raw = tokens.issue_secret()
    expires_at = conn.execute(
        """INSERT INTO mcp_auth_context(id,workspace_id,token_id,user_id,context_verifier,
           service_identity,requested_operation,expires_at)
           VALUES(%s,%s,%s,%s,%s,%s,%s,now()+interval '60 seconds') RETURNING expires_at""",
        (
            uuid.uuid4(),
            actor["workspace_id"],
            token["id"],
            actor["id"],
            tokens.verifier(raw),
            f"{IDENTITY}:{actor['access_revision']}",
            operation,
        ),
    ).fetchone()["expires_at"]
    return raw, expires_at, actor


def resolve(conn, raw_context_id: str, operation: str, write: bool):
    if not isinstance(raw_context_id, str) or not raw_context_id:
        _deny(401, "UNAUTHENTICATED")
    if not isinstance(operation, str) or not operation:
        _deny(422, "VALIDATION_ERROR")
    ctx = _context(conn, raw_context_id)
    if not ctx or ctx["requested_operation"] != operation:
        _deny(401, "UNAUTHENTICATED")
    actor, token = _bound(conn, ctx["user_id"], ctx["token_id"], ctx["workspace_id"], write)
    ctx = _context(conn, raw_context_id)
    if (
        not ctx
        or ctx["requested_operation"] != operation
        or ctx["service_identity"] != f"{IDENTITY}:{actor['access_revision']}"
        or ctx["token_id"] != token["id"]
        or ctx["user_id"] != actor["id"]
    ):
        _deny(401, "UNAUTHENTICATED")
    cursor_secret = hmac.new(
        token["secret_verifier"].encode(),
        f"{token['id']}:{actor['access_revision']}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return actor, cursor_secret
