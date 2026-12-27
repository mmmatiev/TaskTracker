"""Post-restore quarantine check. Run only against a disposable axis-test database."""

import json
import os
import secrets

from access import call, verify_token
from smoke import compose, execute, readiness, require

REDIS_STATE = r"""
import json
import sys
from axis_core.cache import _client, generation
action = sys.stdin.read().strip()
client = _client()
if action == "seed":
    client.set("other:keep", "1")
    client.set(f"axis:v1:{generation()}:stale:old", '{"title":"stale-cache"}')
    print("seeded")
elif action == "inspect":
    axis = sum(1 for _ in client.scan_iter(match="axis:v1:*", count=200))
    print(json.dumps({"axis": axis, "other": client.get("other:keep")}))
else:
    raise SystemExit("unknown cache action")
"""


def db(sql):
    return execute(
        "postgres",
        "psql",
        "-XAt",
        "-U",
        "axis_admin",
        "-d",
        "axis",
        "-v",
        "ON_ERROR_STOP=1",
        "-c",
        sql,
    ).strip()


def cli(module, action, password, login=None):
    args = ["run", "--rm", "--no-deps", "-T", "core", "python", "-m", module, action]
    if login:
        args.append(login)
    return compose(*args, stdin=f"{password}\n{password}\n")


def cache_cmd(action):
    return compose("exec", "-T", "core", "python", "-c", REDIS_STATE, stdin=action).strip()


def login(password):
    data, headers = call("POST", "/session", body={"login": "owner", "password": password})
    cookie = headers["set-cookie"].split(";", 1)[0]
    return cookie, data["csrf_token"], data


def send(cookie, csrf, method, path, body=None, status=200):
    data, _ = call(method, path, status, body=body, cookie=cookie, csrf=csrf)
    return data.get("data", data)


def exercise():
    require(
        os.environ.get("COMPOSE_PROJECT_NAME", "").startswith("axis-test-"),
        "recovery check needs a disposable axis-test project",
    )
    require(db("SELECT count(*) FROM workspace") == "0", "recovery check needs an empty database")
    first = secrets.token_urlsafe(24)
    second = secrets.token_urlsafe(24)
    require("Owner created" in cli("axis_core.owner", "init", first, "owner"), "owner init failed")
    cookie, csrf, session = login(first)
    project = send(cookie, csrf, "POST", "/projects", {"name": "Recovery"}, 201)
    reader = send(cookie, csrf, "POST", "/agents", {"role": "viewer", "name": "Reader"}, 201)
    writer = send(cookie, csrf, "POST", "/agents", {"role": "executor", "name": "Writer"}, 201)
    grant = {
        "permission": "read_project",
        "effect": "allow",
        "scope": {"type": "project", "id": project["id"]},
    }
    send(
        cookie,
        csrf,
        "PATCH",
        "/agents/" + reader["id"],
        {"expected_version": 1, "patch": {"grants": [grant]}},
    )
    reader_token = send(
        cookie, csrf, "POST", "/agents/" + reader["id"] + "/token", {"expected_version": 2}
    )["secret"]
    writer_token = send(
        cookie, csrf, "POST", "/agents/" + writer["id"] + "/token", {"expected_version": 1}
    )["secret"]
    verify_token(reader_token, 200)
    verify_token(writer_token, 200)
    send(cookie, csrf, "GET", "/projects/" + project["id"])
    db(
        """INSERT INTO mcp_auth_context
           (id,workspace_id,token_id,user_id,context_verifier,service_identity,
            requested_operation,expires_at)
           SELECT gen_random_uuid(), t.workspace_id, t.id, t.user_id, 'recovery-context',
                  'mcp', 'initialize', now()+interval '50 seconds'
           FROM agent_token t WHERE t.revoked_at IS NULL LIMIT 1"""
    )
    require(db("SELECT count(*) FROM mcp_auth_context") == "1", "mcp context was not stored")
    cache_cmd("seed")
    before = json.loads(cache_cmd("inspect"))
    require(before["axis"] >= 1 and before["other"] == "1", "cache was not warmed")
    call("GET", "/session", cookie=cookie)

    # Restore a snapshot taken BEFORE the revocation, with application traffic offline.
    execute("postgres", "pg_dump", "-U", "axis_admin", "-Fc", "-f", "/tmp/recovery.dump", "axis")
    send(cookie, csrf, "DELETE", "/agents/" + reader["id"] + "/token", {"expected_version": 3})
    verify_token(reader_token, 401)
    compose("stop", "core")
    execute(
        "postgres",
        "pg_restore",
        "-U",
        "axis_admin",
        "--clean",
        "--single-transaction",
        "-d",
        "axis",
        "/tmp/recovery.dump",
    )
    execute("postgres", "rm", "/tmp/recovery.dump")
    require(
        db("SELECT count(*) FROM agent_token WHERE revoked_at IS NULL") == "2",
        "expected restored pre-revocation token",
    )
    output = cli("axis_core.recovery", "quarantine", second)
    require("Quarantine complete" in output, "quarantine did not finish")
    compose("up", "-d", "--no-deps", "--wait", "core")

    readiness("postgres")
    call("GET", "/session", 503, cookie=cookie)
    print("Quarantine blocked premature Core startup OK")
    readmit = compose(
        "run", "--rm", "--no-deps", "-T", "core", "python", "-m", "axis_core.recovery", "readmit"
    )
    require("Readmission recorded" in readmit, "readmit did not finish")
    os.environ["AXIS_CACHE_GENERATION"] = secrets.token_hex(16)
    compose("up", "-d", "--no-deps", "--wait", "core")
    call("GET", "/session", 401, cookie=cookie)
    call("POST", "/session", 401, body={"login": "owner", "password": first})
    verify_token(reader_token, 401)
    verify_token(writer_token, 401)
    require(db("SELECT count(*) FROM mcp_auth_context") == "0", "mcp context survived quarantine")
    require(db("SELECT agents_suspended FROM workspace") == "t", "agents were not paused")
    require(
        db("SELECT count(*) FROM app_user WHERE role<>'owner' AND state='active'") == "0",
        "an agent stayed active",
    )
    after = json.loads(cache_cmd("inspect"))
    require(after["axis"] == 0, "old axis cache values remained")
    require(after["other"] == "1", "unrelated redis data was flushed")
    require(
        db("SELECT count(*) FROM access_grant WHERE user_id='%s'" % reader["id"]) == "1",
        "grants were removed before owner review",
    )

    cookie, csrf, session = login(second)
    settings = send(cookie, csrf, "GET", "/settings")
    require(settings["agents_suspended"] is True, "workspace pause was lifted automatically")
    restored = send(cookie, csrf, "GET", "/projects/" + project["id"])
    require(
        restored["id"] == project["id"] and restored["name"] == "Recovery", "owner lost project"
    )
    current = send(cookie, csrf, "GET", "/agents/" + reader["id"])
    require(
        current["state"] == "suspended" and current["grants"] == [grant], "rights were not kept"
    )
    send(
        cookie,
        csrf,
        "POST",
        "/agents/access",
        {"expected_version": settings["workspace_version"], "suspended": False},
    )
    current = send(cookie, csrf, "GET", "/agents/" + reader["id"])
    send(
        cookie,
        csrf,
        "POST",
        "/agents/" + reader["id"] + "/access",
        {"expected_version": current["version"], "state": "active"},
    )
    current = send(cookie, csrf, "GET", "/agents/" + reader["id"])
    fresh = send(
        cookie,
        csrf,
        "POST",
        "/agents/" + reader["id"] + "/token",
        {"expected_version": current["version"]},
    )["secret"]
    verify_token(reader_token, 401)
    verify_token(fresh, 200)
    other = send(cookie, csrf, "GET", "/agents/" + writer["id"])
    require(other["state"] == "suspended", "unselected agent was resumed")
    leftover = send(
        cookie,
        csrf,
        "POST",
        "/agents/" + writer["id"] + "/token",
        {"expected_version": other["version"]},
    )["secret"]
    verify_token(leftover, 403)
    print("Recovery quarantine, old credentials, cache, fresh sign-in and rights OK")


if __name__ == "__main__":
    exercise()
