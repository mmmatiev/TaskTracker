"""Owner sessions; agent credentials are never accepted here."""

import hashlib
import hmac
import os
import secrets
import uuid

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from axis_core.db import audit, command, connection
from axis_core.owner import password_hash, password_matches

router = APIRouter()
COOKIE = "__Host-axis_session"
DUMMY = "scrypt$32768$8$3$00000000000000000000000000000000$" + "00" * 64


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    login: str = Field(max_length=256)
    password: str = Field(max_length=1024)


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str = Field(max_length=1024)
    new_password: str = Field(min_length=12, max_length=1024)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def csrf(secret):
    return hmac.new(secret.encode(), b"axis-csrf-v1", hashlib.sha256).hexdigest()


def check_origin(request):
    if request.headers.get("origin") != os.environ.get("AXIS_ORIGIN", "https://localhost"):
        raise HTTPException(403, "CSRF_FAILED")


def clear_cookie(response):
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")


def require_owner(request, conn):
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        check_origin(request)
    secret = request.cookies.get(COOKIE, "")
    if not secret or len(secret) > 256:
        raise HTTPException(401, "UNAUTHENTICATED")
    with conn.cursor() as cur:
        cur.execute(
            """SELECT s.id AS session_id, s.workspace_id, s.user_id, s.csrf_verifier,
                      s.expires_at, u.display_name, u.role
               FROM user_session s JOIN app_user u ON u.id=s.user_id AND u.workspace_id=s.workspace_id
               WHERE s.secret_verifier=%s AND s.revoked_at IS NULL
                 AND s.expires_at > now() AND s.last_seen_at > now()-interval '2 hours'
                 AND u.role='owner' AND u.state='active' FOR UPDATE OF s""",
            (digest(secret),),
        )
        user = cur.fetchone()
        if not user:
            raise HTTPException(401, "SESSION_EXPIRED")
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            provided = request.headers.get("x-csrf-token", "")
            if not hmac.compare_digest(digest(provided), user["csrf_verifier"]):
                raise HTTPException(403, "CSRF_FAILED")
        cur.execute("UPDATE user_session SET last_seen_at=now() WHERE id=%s", (user["session_id"],))
        return user


def session_json(user, secret):
    return {
        "user_id": str(user["user_id"]),
        "name": user["display_name"],
        "role": user["role"],
        "workspace_id": str(user["workspace_id"]),
        "expires_at": user["expires_at"].isoformat(),
        "csrf_token": csrf(secret),
    }


@router.post("/session")
def login(body: Login, request: Request, response: Response):
    check_origin(request)
    login_name = body.login.strip().lower()
    if "\x00" in login_name or "\x00" in body.password:
        raise HTTPException(401, "UNAUTHENTICATED")
    login_hash = digest(login_name)
    ip_hash = digest(
        request.headers.get("x-forwarded-for", request.client.host if request.client else "unknown")
    )
    failed = False
    with connection() as conn:
        with conn.cursor() as cur:
            # Serializes concurrent attempts for the same account and IP.
            for lock in sorted({login_hash, ip_hash}):
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (lock,))
            cur.execute("DELETE FROM login_attempt WHERE attempted_at < now()-interval '1 day'")
            cur.execute(
                """SELECT count(*) FILTER (WHERE login_hash=%s) AS account_count,
                          count(*) FILTER (WHERE ip_hash=%s) AS ip_count
                   FROM login_attempt WHERE attempted_at > now()-interval '15 minutes'""",
                (login_hash, ip_hash),
            )
            counts = cur.fetchone()
            limited = counts["account_count"] >= 10 or counts["ip_count"] >= 30
            if limited:
                raise HTTPException(429, "RATE_LIMITED")
            cur.execute(
                """SELECT c.password_verifier, u.id AS user_id, u.workspace_id, u.display_name, u.role
                   FROM owner_credential c JOIN app_user u ON u.id=c.user_id
                   WHERE c.login=%s AND u.state='active' AND u.role='owner' FOR UPDATE OF c""",
                (login_name,),
            )
            user = cur.fetchone()
            valid = password_matches(body.password, user["password_verifier"] if user else DUMMY)
            if not user or not valid:
                cur.execute(
                    "INSERT INTO login_attempt (login_hash,ip_hash) VALUES (%s,%s)",
                    (login_hash, ip_hash),
                )
                failed = True
            else:
                secret = secrets.token_urlsafe(32)
                token = csrf(secret)
                cur.execute(
                    """INSERT INTO user_session (id,workspace_id,user_id,secret_verifier,csrf_verifier,last_seen_at,expires_at)
                       VALUES (%s,%s,%s,%s,%s,now(),now()+interval '24 hours') RETURNING expires_at""",
                    (
                        uuid.uuid4(),
                        user["workspace_id"],
                        user["user_id"],
                        digest(secret),
                        digest(token),
                    ),
                )
                user["expires_at"] = cur.fetchone()["expires_at"]
                cur.execute("DELETE FROM login_attempt WHERE login_hash=%s", (login_hash,))
    if failed:
        raise HTTPException(401, "UNAUTHENTICATED")
    response.set_cookie(
        COOKIE, secret, secure=True, httponly=True, samesite="strict", path="/", max_age=86400
    )
    return session_json(user, secret)


@router.get("/session")
def get_session(request: Request):
    with connection() as conn:
        user = require_owner(request, conn)
        return session_json(user, request.cookies[COOKIE])


@router.delete("/session")
def logout(request: Request, response: Response):
    check_origin(request)
    with connection() as conn:
        try:
            user = require_owner(request, conn)
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
        else:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE user_session SET revoked_at=now() WHERE id=%s", (user["session_id"],)
                )
    clear_cookie(response)
    return {"signed_out": True}


@router.post("/session/password")
def change_password(body: PasswordChange, request: Request, response: Response):
    check_origin(request)
    if "\x00" in body.current_password or "\x00" in body.new_password:
        raise HTTPException(422, "INVALID_PASSWORD")
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT user_id,password_verifier FROM owner_credential FOR UPDATE")
            row = cur.fetchone()
        user = require_owner(request, conn)

        def change():
            with conn.cursor() as cur:
                if not row or not password_matches(body.current_password, row["password_verifier"]):
                    raise HTTPException(401, "UNAUTHENTICATED")
                cur.execute(
                    "UPDATE owner_credential SET password_verifier=%s,changed_at=now() WHERE user_id=%s",
                    (password_hash(body.new_password), user["user_id"]),
                )
                cur.execute(
                    "UPDATE user_session SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL",
                    (user["user_id"],),
                )
                audit(conn, user["user_id"], "owner_password_changed")
                return {"signed_out": True}

        result = command(conn, user["user_id"], request, body.model_dump(), change)
    clear_cookie(response)
    return result
