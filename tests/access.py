"""Destructive access tests, called only inside a fresh rehearsal project."""

import http.client
import json
import os
import ssl
import uuid

import access_sessions
from smoke import compose, require


def call(
    method, path, expected=200, *, body=None, cookie="", csrf="", key=None, origin=None, bearer=None
):
    base = os.environ.get("AXIS_ORIGIN", "https://localhost")
    conn = http.client.HTTPSConnection(
        base.removeprefix("https://"),
        timeout=12,
        context=ssl.create_default_context(cafile=".local/ca.crt"),
    )
    headers = {
        "Origin": origin or base,
        "Cookie": cookie,
        "X-CSRF-Token": csrf,
        "Idempotency-Key": str(key or uuid.uuid4()),
        "Content-Type": "application/json",
    }
    if bearer:
        headers["Authorization"] = "Bearer " + bearer
    try:
        conn.request(method, "/api/v1" + path, None if body is None else json.dumps(body), headers)
        response = conn.getresponse()
        require(
            response.status == expected, f"{method} {path}: {response.status}, expected {expected}"
        )
        data = json.loads(response.read())
        require(
            response.getheader("Cache-Control") == "no-store", "personal response was cacheable"
        )
        uuid.UUID(response.getheader("X-Request-ID"))
        return data, {k.lower(): v for k, v in response.getheaders()}
    finally:
        conn.close()


def verify_token(secret, expected):
    # No public test endpoint and no secrets in argv.
    source = """import sys
from axis_core.tokens import authenticate
from axis_core.db import connection
from fastapi import HTTPException
with connection() as conn:
    try:
        authenticate(conn,sys.stdin.read())
    except HTTPException as error:
        print(error.status_code)
    else:
        print(200)
"""
    result = compose("exec", "-T", "core", "python", "-c", source, stdin=secret)
    require(result.strip() == str(expected), "unexpected agent token authorization")


def exercise(db):
    require(os.environ.get("COMPOSE_PROJECT_NAME", "").startswith("axis-test-"), "rehearsal only")
    cookie, csrf, session = access_sessions.exercise(call, db, compose)
    agents(cookie, csrf, session, db)
    return cookie, csrf, session


def agents(cookie, csrf, session, db):
    def send(method, path, body=None, status=200, key=None):
        data, _ = call(method, path, status, body=body, cookie=cookie, csrf=csrf, key=key)
        return data.get("data", data)

    call("GET", "/agents", 401)
    body = {"role": "viewer", "name": "Reader"}
    call("POST", "/agents", 403, body=body, cookie=cookie)
    key = str(uuid.uuid4())
    agent = send("POST", "/agents", body, 201, key)
    assert send("POST", "/agents", body, 201, key) == agent
    send("POST", "/agents", dict(body, name="Other"), 409, key)
    send("POST", "/agents", dict(body, role="owner"), 422)
    send("POST", "/agents", dict(body, role="executor", name="Writer"), 201)
    page = send("GET", "/agents?limit=1")
    assert page["next_cursor"]
    assert send("GET", "/agents?cursor=" + page["next_cursor"])["items"]
    path = "/agents/" + agent["id"]
    grant = {
        "permission": "read_busy",
        "effect": "allow",
        "scope": {"type": "participant", "id": session["user_id"]},
    }
    patch = {
        "expected_version": 1,
        "patch": {
            "grants": [grant],
            "work_hours": [{"weekday": 1, "start_local": "23:00", "end_local": "24:00"}],
        },
    }
    send("PATCH", path, patch)
    send("PATCH", path, patch, 409)
    current = send("GET", path)
    assert current["grants"] == [grant] and current["work_hours"] == patch["patch"]["work_hours"]
    send(
        "PATCH",
        path,
        {
            "expected_version": 2,
            "patch": {"role": "executor", "grants": [dict(grant, permission="read_project")]},
        },
        422,
    )
    assert send("GET", path)["role"] == "viewer"
    key = str(uuid.uuid4())
    token = send("POST", path + "/token", {"expected_version": 2}, key=key)
    replay = send("POST", path + "/token", {"expected_version": 2}, key=key)
    assert replay["secret_already_issued"] and "secret" not in replay
    verify_token(token["secret"], 200)
    call("GET", "/agents", 401, bearer=token["secret"])
    new = send("POST", path + "/token", {"expected_version": 3})["secret"]
    verify_token(token["secret"], 401)
    verify_token(new, 200)
    send("POST", "/agents/access", {"expected_version": 1, "suspended": True})
    verify_token(new, 403)
    send("POST", path + "/access", {"expected_version": 4, "state": "suspended"})
    send("POST", "/agents/access", {"expected_version": 2, "suspended": False})
    verify_token(new, 403)
    send("POST", path + "/access", {"expected_version": 5, "state": "active"})
    verify_token(new, 200)
    send("DELETE", path + "/token", {"expected_version": 6})
    verify_token(new, 401)
    send("PATCH", path, {"expected_version": 7, "patch": {"role": "executor"}})
    assert db("SELECT count(*) FROM command_receipt WHERE result->'data' ? 'secret'") == "0"
    print("Agent administration, retries, token rotation and suspension OK")
