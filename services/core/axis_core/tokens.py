"""Agent token verification. Every call consults current database state."""

import hashlib
import secrets

from fastapi import HTTPException


def issue_secret():
    return secrets.token_urlsafe(32)


def verifier(secret):
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def authenticate(conn, secret):
    row = conn.execute(
        """SELECT u.id AS user_id, u.workspace_id, u.role, u.state, t.id AS token_id,
                  w.agents_suspended, t.revoked_at, t.expires_at
           FROM agent_token t JOIN app_user u ON (u.id=t.user_id AND u.workspace_id=t.workspace_id)
           JOIN workspace w ON w.id=t.workspace_id
           WHERE t.secret_verifier=%s AND (t.expires_at IS NULL OR t.expires_at>now())""",
        (verifier(secret),),
    ).fetchone()
    if not row or row["revoked_at"]:
        raise HTTPException(401, detail="TOKEN_REVOKED")
    if row["state"] != "active" or row["agents_suspended"]:
        raise HTTPException(403, detail="ACCOUNT_SUSPENDED")
    return row
