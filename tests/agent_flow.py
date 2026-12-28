"""Private, synthetic rehearsal of agent access through the public MCP entrance."""

import http.client
import json
import os
import ssl
import uuid
from access import call
from smoke import require, compose


def rpc(token, method, params=None, expected=200, *, discard_body=False):
    origin = os.environ["AXIS_ORIGIN"]
    conn = http.client.HTTPSConnection(
        origin.removeprefix("https://"),
        timeout=15,
        context=ssl.create_default_context(cafile=".local/ca.crt"),
    )
    message = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if not method.startswith("notifications/"):
        message["id"] = str(uuid.uuid4())
    try:
        conn.request(
            "POST",
            "/mcp",
            json.dumps(message),
            {
                "Origin": origin,
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
                "Authorization": "Bearer " + token,
            },
        )
        response = conn.getresponse()
        require(
            response.status == expected, f"MCP {method}: {response.status}, expected {expected}"
        )
        if discard_body:
            response.close()
            return
        data = response.read()
        require(len(data) <= 262144, "MCP response too large")
        if expected == 429:
            require(response.getheader("Retry-After") == "60", "missing Retry-After")
        if expected != 200:
            return
        payload = json.loads(data)
        require(payload.get("id") == message["id"], "wrong JSON-RPC id")
        require("error" not in payload, f"{method} failed: {payload.get('error', {}).get('code')}")
        return payload["result"]
    finally:
        conn.close()


def agent(send, role, grants=None):
    account = send("POST", "/agents", {"role": role, "name": "M4 " + str(uuid.uuid4())[:8]}, 201)
    path = "/agents/" + account["id"]
    if grants:
        send("PATCH", path, {"expected_version": 1, "patch": {"grants": grants}})
    token = send("POST", path + "/token", {"expected_version": send("GET", path)["version"]})[
        "secret"
    ]
    return account["id"], token


def owner(cookie, csrf):
    def send(method, path, body=None, status=200):
        result, _ = call(method, path, status, cookie=cookie, csrf=csrf, body=body)
        return result.get("data", result)

    return send


def handshake(send):
    uid, token = agent(send, "viewer")
    rpc(
        token,
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "axis-test", "version": "1"},
        },
    )
    rpc(token, "notifications/initialized", expected=202)
    rpc(token, "ping")
    tools = rpc(token, "tools/list")["tools"]
    require(not any(t["name"] == "report_progress" for t in tools), "viewer progress")
    path = "/agents/" + uid
    new = send("POST", path + "/token", {"expected_version": 2})["secret"]
    rpc(token, "ping", expected=401)
    rpc(new, "ping")
    other = agent(send, "executor")[1]
    version = send("GET", "/settings")["workspace_version"]
    pause = send("POST", "/agents/access", {"expected_version": version, "suspended": True})
    for current in (new, other):
        rpc(current, "ping", expected=403)
    send(
        "POST",
        "/agents/access",
        {"expected_version": pause["workspace_version"], "suspended": False},
    )
    rpc(other, "ping")
    send("POST", path + "/access", {"expected_version": 3, "state": "suspended"})
    rpc(new, "ping", expected=403)
    print("MCP negotiation, role, credential rotation and suspension OK")


# SDK and its CA live in the MCP container. No credentials in arguments or logs.
SDK_CLIENT = """
import sys, asyncio, json, os
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
os.environ["SSL_CERT_FILE"]="/run/axis/ca.crt"
async def run():
    async with streamablehttp_client("https://edge/mcp",headers={"Authorization":"Bearer "+sys.stdin.read()}) as (read,write,_):
        async with ClientSession(read,write) as session:
            await session.initialize()
            await session.send_ping()
            tools=await session.list_tools()
            names={tool.name for tool in tools.tools}
            if "get_my_tasks" in names:
                response=await session.call_tool("get_my_tasks",{"limit":1})
                assert not response.isError and json.loads(response.content[0].text)["mode"]=="snapshot"
            print("ok",len(names))
asyncio.run(run())
"""


def client(token):
    result = compose("exec", "-T", "mcp", "python", "-c", SDK_CLIENT, stdin=token)
    require(result.startswith("ok "), "SDK did not connect")
    print("MCP Python SDK", result.strip())


def grant(permission, kind, uid, effect="allow"):
    return {"permission": permission, "effect": effect, "scope": {"type": kind, "id": uid}}


def tool(token, name, args, error=None):
    result = rpc(token, "tools/call", {"name": name, "arguments": args})
    data = result["structuredContent"]
    require(data == json.loads(result["content"][0]["text"]), "MCP text mismatch")
    code = data.get("error", {}).get("code")
    require(result["isError"] == bool(error) and code == error, f"{name}: {code}, expected {error}")
    return data


def permissions(send, uid, grants):
    path = "/agents/" + uid
    send(
        "PATCH",
        path,
        {"expected_version": send("GET", path)["version"], "patch": {"grants": grants}},
    )


def reads(send):
    tag = str(uuid.uuid4())[:8]
    project = send("POST", "/projects", {"name": "M4 " + tag}, 201)["id"]
    tasks = [
        send("POST", "/tasks", {"project_id": project, "title": tag + str(i)}, 201)
        for i in range(2)
    ]
    hidden = send("POST", "/tasks", {"title": tag + " private"}, 201)
    grants = [grant(permission, "project", project) for permission in ("read_task", "read_project")]
    uid, token = agent(send, "viewer", grants)
    require(
        tool(token, "get_project_context", {"project_id": project})["version"] == 1,
        "context version",
    )
    tool(token, "get_task", {"task_id": hidden["id"]}, "NOT_FOUND")
    found = tool(token, "search", {"q": tag, "types": ["task"]})["items"]
    require(
        {item["task"]["id"] for item in found} == {task["id"] for task in tasks},
        "search visibility",
    )
    first = tool(token, "get_my_tasks", {"limit": 1})
    require(first["next_cursor"] and not first["delta_cursor"], "snapshot watermark")
    task = tasks[0]
    send(
        "PATCH",
        "/tasks/" + task["id"],
        {"expected_version": 1, "patch": {"title": "changed " + tag}},
    )
    second = tool(token, "get_my_tasks", {"limit": 1, "cursor": first["next_cursor"]})
    require(not second["next_cursor"] and second["delta_cursor"], "end of snapshot")
    require(
        {p["items"][0]["task"]["id"] for p in (first, second)} == {t["id"] for t in tasks},
        "snapshot membership",
    )
    delta = tool(
        token, "get_my_tasks", {"mode": "delta", "limit": 1, "cursor": second["delta_cursor"]}
    )
    require(
        len(delta["items"]) == 1
        and delta["items"][0]["task"]["id"] == task["id"]
        and delta["items"][0]["task"]["version"] == 2,
        "wrong delta",
    )
    args = {"task_id": task["id"]}
    require(tool(token, "get_task", args)["version"] == 2, "updated task")
    tool(token, "get_task", args)
    tool(
        token,
        "update_task",
        dict(
            args,
            action="patch",
            patch={"due": None},
            expected_version=2,
            idempotency_key=str(uuid.uuid4()),
        ),
        "FORBIDDEN",
    )
    require(send("GET", "/tasks/" + task["id"])["version"] == 2, "viewer changed task")
    long_text = '"' * 64000 + "ёж"
    send(
        "PUT", "/projects/" + project + "/context", {"expected_version": 1, "content_md": long_text}
    )
    large = send(
        "POST", "/tasks", {"title": "big", "project_id": project, "description_md": long_text}, 201
    )
    card_args = {
        "task_id": large["id"],
        "include": ["history", "comments", "attempts", "checklist"],
    }
    chunk = tool(token, "get_task", card_args)
    pieces = [chunk["fragment"]]
    while chunk["next_content_cursor"]:
        chunk = tool(
            token, "get_task", dict(card_args, content_cursor=chunk["next_content_cursor"])
        )
        pieces.append(chunk["fragment"])
        require(len(pieces) < 8, "unbounded nested fragments")
    complete = json.loads("".join(pieces))
    require(
        complete["description_md"] == long_text and complete["sections"]["history"]["items"],
        "nested fragments",
    )
    first_part = tool(token, "get_project_context", {"project_id": project})
    require(first_part.get("truncated"), "expected content cursor")
    part = first_part
    fragments = [part["fragment"]]
    while part["next_content_cursor"]:
        part = tool(
            token,
            "get_project_context",
            {"project_id": project, "content_cursor": part["next_content_cursor"]},
        )
        fragments.append(part["fragment"])
        require(len(fragments) < 8, "unbounded fragments")
    require(json.loads("".join(fragments))["content_md"] == long_text, "UTF-8 content loss")
    permissions(send, uid, grants + [grant("read_task", "task", task["id"], "deny")])
    tool(token, "get_task", args, "NOT_FOUND")
    tool(
        token,
        "get_my_tasks",
        {"mode": "delta", "limit": 1, "cursor": delta["delta_cursor"]},
        "RESET_REQUIRED",
    )
    permissions(send, uid, [grants[0]])
    tool(
        token,
        "get_project_context",
        {"project_id": project, "content_cursor": first_part["next_content_cursor"]},
        "RESET_REQUIRED",
    )
    tool(token, "get_project_context", {"project_id": project}, "NOT_FOUND")
    print("MCP filtered search, snapshot watermark, delta, access revocation and reset OK")
    return token


def assignments(send):
    from concurrent.futures import ThreadPoolExecutor

    task = send("POST", "/tasks", {"title": "M4 hidden " + str(uuid.uuid4())}, 201)
    tid = task["id"]
    path = "/tasks/" + tid
    grants = [grant("read_terms", "task", tid)]
    uid, token = agent(send, "executor", grants)
    uid2, second = agent(send, "executor", grants)
    terms = {
        "expected_result_md": "report",
        "acceptance_criteria": ["complete"],
        "restrictions_md": "local",
        "materials": [],
    }
    receipt = send(
        "POST", path + "/assign", {"agent_id": uid, "expected_version": 1, "terms": terms}, 201
    )
    attempt = receipt["attempt"]["id"]
    require(receipt["attempt"]["state"] == "assigned", "missing assigned state")
    args = {"task_id": tid, "attempt_id": attempt, "expected_version": receipt["task"]["version"]}
    snapshot = tool(token, "get_my_tasks", {})
    require(snapshot["items"][0]["task"]["active_attempt_id"] == attempt, "assigned task missing")
    require("title" not in snapshot["items"][0]["task"], "leaked task")
    detail = tool(token, "get_task_context", {"task_id": tid})
    require(
        detail["terms"]["expected_result_md"] == "report" and "title" not in detail["task"],
        "wrong terms scope",
    )
    tool(token, "get_task", {"task_id": tid}, "NOT_FOUND")
    require(
        send("GET", path + "/assignment")["attempt"]["state"] == "assigned", "read accepted task"
    )

    tool(
        token,
        "update_task",
        {
            "task_id": tid,
            "expected_version": args["expected_version"],
            "action": "patch",
            "patch": {"due": None},
            "idempotency_key": str(uuid.uuid4()),
        },
        "NOT_FOUND",
    )
    require(send("GET", path)["version"] == args["expected_version"], "personal due changed")

    def accept(key):
        return rpc(
            token,
            "tools/call",
            {"name": "accept_task", "arguments": dict(args, idempotency_key=key, action="accept")},
        )

    keys = [str(uuid.uuid4()) for _ in range(2)]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(accept, keys))
    require(sum(r["isError"] for r in results) == 1, "concurrent accepts")
    winner = next(i for i, r in enumerate(results) if not r["isError"])
    require(
        results[1 - winner]["structuredContent"]["error"]["code"] == "VERSION_CONFLICT",
        "expected accept conflict",
    )
    require(accept(keys[winner]) == results[winner], "accept replay")
    accepted = results[winner]["structuredContent"]["data"]
    require(
        accepted["attempt"]["state"] == "accepted" and not accepted["attempt"]["started_at"],
        "accept started work",
    )
    version = accepted["task"]["version"]
    for action, fields, expected in [
        ("start", {}, "working"),
        ("update", {"progress_percent": 35}, "working"),
        ("pause", {"reason": "wait"}, "paused"),
        ("resume", {}, "working"),
    ]:
        progress = dict(
            args,
            action=action,
            expected_version=version,
            idempotency_key=str(uuid.uuid4()),
            **fields,
        )
        change = tool(token, "report_progress", progress)
        require(tool(token, "report_progress", progress) == change, "progress replay")
        data = change["data"]
        require(
            data["attempt"]["state"] == expected and "title" not in data["task"], "progress rights"
        )
        version = data["task"]["version"]
    new = send(
        "POST",
        path + "/assign",
        {
            "expected_version": version,
            "agent_id": uid2,
            "previous_attempt_id": attempt,
            "reason": "transfer",
        },
        201,
    )
    tool(
        token,
        "report_progress",
        dict(progress, idempotency_key=str(uuid.uuid4())),
        "ATTEMPT_CLOSED",
    )
    attempts = send("GET", path + "/attempts")["items"]
    require(
        len(attempts) == 2 and {a["state"] for a in attempts} == {"closed", "assigned"},
        "attempt history",
    )
    require(send("GET", path)["version"] == new["task"]["version"], "late write succeeded")
    require(
        tool(second, "get_my_tasks", {})["items"][0]["attempt"]["id"] == new["attempt"]["id"],
        "new attempt",
    )
    send(
        "POST",
        path + "/attempts/" + new["attempt"]["id"] + "/cancel",
        {"expected_version": new["task"]["version"], "reason": "cancel"},
    )
    permissions(send, uid, [])
    tool(token, "report_progress", progress, "NOT_FOUND")
    print("MCP terms, concurrent accept, progress, reassignment, late write and cancellation OK")


def project_work(send):
    project = send("POST", "/projects", {"name": "P2 " + str(uuid.uuid4())[:8]}, 201)["id"]
    path = "/projects/" + project + "/context"
    send("PUT", path, {"expected_version": 1, "content_md": "v2 initial"})
    grants = [grant(p, "project", project) for p in ("read_task", "read_project")]
    first_user, one = agent(send, "executor", grants + [grant("create_task", "project", project)])
    uid, two = agent(send, "executor", grants)
    create = {"idempotency_key": str(uuid.uuid4()), "project_id": project, "title": "P2 exercise"}
    created = tool(one, "create_task", create)
    require(created == tool(one, "create_task", create), "create replay")
    task = created["data"]
    tid = task["id"]
    require(task["assignee_id"] == first_user, "creator missing")
    taskpath = "/tasks/" + tid
    terms = {"expected_result_md": "review", "acceptance_criteria": ["complete"], "materials": []}

    def accept(user, token, version, **extra):
        data = send(
            "POST",
            taskpath + "/assign",
            dict(agent_id=user, expected_version=version, terms=terms, **extra),
            201,
        )
        return tool(
            token,
            "accept_task",
            {
                "task_id": tid,
                "expected_version": data["task"]["version"],
                "attempt_id": data["attempt"]["id"],
                "idempotency_key": str(uuid.uuid4()),
                "action": "accept",
            },
        )["data"]

    first = accept(first_user, one, task["version"])
    comment = tool(
        one,
        "update_task",
        {
            "task_id": tid,
            "expected_version": first["task"]["version"],
            "attempt_id": first["attempt"]["id"],
            "idempotency_key": str(uuid.uuid4()),
            "action": "comment",
            "body_md": "note A",
        },
    )
    second = accept(
        uid,
        two,
        comment["data"]["task_version"],
        previous_attempt_id=first["attempt"]["id"],
        reason="handoff",
    )
    send("PUT", path, {"expected_version": 2, "content_md": "v3 updated"})
    context = tool(two, "get_task_context", {"task_id": tid})["project_context"]
    require(
        context["used_version"] == 2
        and context["current_version"] == 3
        and context["changed_since_accept"],
        "lost instructions",
    )
    require(
        tool(two, "get_project_context", {"project_id": project, "version": 2})["content_md"]
        == "v2 initial",
        "old instructions",
    )
    card = tool(two, "get_task", {"task_id": tid, "include": ["comments", "history"]})
    require(card["sections"]["comments"]["items"][0]["author_id"] == first_user, "wrong author")
    due = {
        "task_id": tid,
        "expected_version": second["task"]["version"],
        "idempotency_key": str(uuid.uuid4()),
        "action": "patch",
        "patch": {"due": None},
    }
    tool(two, "update_task", due, "FORBIDDEN")
    permissions(send, uid, [grants[0]])
    for version in (2, 3):
        tool(two, "get_project_context", {"project_id": project, "version": version}, "NOT_FOUND")
    require(
        "project_context" not in tool(two, "get_task_context", {"task_id": tid}),
        "context after revoke",
    )
    history = tool(
        two, "get_task", {"task_id": tid, "include": ["attempts", "history", "comments"]}
    )
    encoded = json.dumps(history)
    require(
        all(
            marker not in encoded
            for marker in ("v2 initial", "v3 updated", "project_context_version")
        ),
        "history leaked instructions",
    )
    print("MCP create, comment author, handoff, project revisions and revoked context OK")


def lanes(send, owner_id):
    from datetime import date, timedelta
    from urllib.parse import urlencode

    settings = send("GET", "/settings")
    hours = [{"weekday": n, "start_local": "09:00", "end_local": "18:00"} for n in range(1, 8)]
    send(
        "PATCH",
        "/settings",
        {
            "expected_version": settings["version"],
            "patch": {"timezone": "UTC", "work_hours": hours},
        },
    )
    day = (date.today() + timedelta(days=50 + uuid.uuid4().int % 260)).isoformat()
    title = "hidden " + str(uuid.uuid4())
    tid = send("POST", "/tasks", {"title": title}, 201)["id"]
    busy = grant("read_busy", "participant", owner_id)
    uid, token = agent(send, "executor", [grant("read_terms", "task", tid), busy])
    receipt = send(
        "POST",
        "/tasks/" + tid + "/assign",
        {
            "agent_id": uid,
            "expected_version": 1,
            "terms": {
                "expected_result_md": "report",
                "acceptance_criteria": ["complete"],
                "materials": [],
            },
        },
        201,
    )
    send(
        "POST",
        "/calendar/intervals",
        {
            "kind": "block",
            "participant_id": owner_id,
            "title": title,
            "timezone": "UTC",
            "start_at": day + "T14:00:00Z",
            "end_at": day + "T15:00:00Z",
        },
        201,
    )
    params = {
        "participant_id": owner_id,
        "from_at": day + "T09:00:00Z",
        "until_at": day + "T18:00:00Z",
        "timezone": "UTC",
    }
    public = tool(token, "get_schedule", params)
    require(
        len(public["busy"]) == 1
        and set(public["busy"][0]) == {"start_at", "end_at"}
        and title not in str(public)
        and "intervals" not in public,
        "busy disclosure",
    )

    def windows():
        return tool(token, "find_free_time", dict(params, duration_minutes=30))["slots"]

    before = windows()
    require(
        [(r["start_at"][11:16], r["end_at"][11:16]) for r in before]
        == [("09:00", "14:00"), ("15:00", "18:00")],
        "work windows",
    )
    send(
        "POST",
        "/calendar/intervals",
        {
            "participant_id": uid,
            "kind": "task_plan",
            "task_id": tid,
            "expected_version": receipt["task"]["version"],
            "start_at": day + "T10:00:00Z",
            "end_at": day + "T11:00:00Z",
            "timezone": "UTC",
        },
        201,
    )
    require(windows() == before, "agent consumed owner time")
    own = dict(params, participant_id=uid)
    require(
        send("GET", "/calendar?" + urlencode(own))["intervals"][0]["title"] == title,
        "owner cannot see lane",
    )
    schedule = tool(token, "get_schedule", own)
    require(len(schedule["intervals"]) == 1 and title not in str(schedule), "terms-only lane")
    permissions(send, uid, [])
    tool(token, "get_schedule", params, "NOT_FOUND")
    require(not tool(token, "get_schedule", own)["intervals"], "terms revoked")
    print("Agent lanes, busy redaction, free windows and revocation OK", flush=True)


def personal_move(send):
    tag = str(uuid.uuid4())[:8]
    project = send("POST", "/projects", {"name": "Private " + tag}, 201)["id"]
    task = send("POST", "/tasks", {"title": "hidden " + tag}, 201)
    tid = task["id"]
    path = "/tasks/" + tid
    viewers = [agent(send, role)[1] for role in ("viewer", "executor")]

    def private():
        for token in viewers:
            tool(token, "get_task", {"task_id": tid}, "NOT_FOUND")
            tool(token, "get_task_context", {"task_id": tid}, "NOT_FOUND")
            require(
                not tool(token, "search", {"q": tag, "types": ["task"]})["items"], "private search"
            )
            require(not tool(token, "get_my_tasks", {})["items"], "private snapshot")
        require(send("GET", path)["title"] == task["title"], "owner lost task")

    private()
    preview = send(
        "POST",
        path + "/move/preview",
        {
            "expected_version": task["version"],
            "project_id": project,
            "section_id": None,
            "parent_id": None,
        },
    )
    send(
        "POST",
        path + "/move",
        {
            "expected_version": task["version"],
            "preview_token": preview["preview_token"],
            "confirm": True,
        },
    )
    private()
    require(send("GET", path)["project_id"] == project, "move did not commit")
    print("Private task before and after transfer inaccessible to both roles OK")


def delegation(send):
    project = send("POST", "/projects", {"name": "Delegation " + str(uuid.uuid4())[:8]}, 201)["id"]
    path = "/projects/" + project + "/context"
    read = grant("read_task", "project", project)
    context = grant("read_project", "project", project)
    manager, one = agent(
        send,
        "executor",
        [read, grant("assign_task", "project", project), grant("create_task", "project", project)],
    )
    create = {
        "title": "Assignment test",
        "project_id": project,
        "idempotency_key": str(uuid.uuid4()),
    }
    created = tool(one, "create_task", create)
    tid = created["data"]["id"]
    worker, two = agent(send, "executor", [read])
    hidden, three = agent(send, "viewer", [read])
    require(created == tool(one, "create_task", create), "unrelated grant broke replay")
    query = {"task_id": tid, "parts": ["eligible_agents"], "limit": 1}

    def candidates(token):
        return tool(token, "get_task_context", query).get("eligible_agents")

    for token in (two, three):
        require(candidates(token) is None, "candidate directory disclosed")
    page = candidates(one)
    require(page["truncated"] and page["next_cursor"], "expected another executor")
    following = dict(query, section="eligible_agents", cursor=page["next_cursor"])
    more = tool(one, "get_task_context", following)["eligible_agents"]
    people = page["items"] + more["items"]
    require(
        all(set(person) == {"id", "name"} for person in people)
        and {person["id"] for person in people} == {manager, worker}
        and not more["next_cursor"],
        "executor filtering",
    )
    permissions(send, hidden, [])
    tool(one, "get_task_context", following, "RESET_REQUIRED")
    assigned = tool(
        one,
        "update_task",
        {
            "task_id": tid,
            "expected_version": 1,
            "idempotency_key": str(uuid.uuid4()),
            "action": "assign",
            "agent_id": worker,
            "terms": {
                "expected_result_md": "report",
                "acceptance_criteria": ["complete"],
                "materials": [],
                "restrictions_md": "local",
            },
        },
    )["data"]
    require(candidates(one) is None, "live assignment is not delegable")
    args = {
        "task_id": tid,
        "attempt_id": assigned["attempt"]["id"],
        "expected_version": assigned["task"]["version"],
        "idempotency_key": str(uuid.uuid4()),
        "action": "accept",
    }
    accepted = tool(two, "accept_task", args)
    require("project_context_version" not in accepted["data"]["attempt"], "hidden snapshot")
    send("PUT", path, {"expected_version": 1, "content_md": "v2"})
    permissions(send, worker, [read, context])
    block = tool(two, "get_task_context", {"task_id": tid})["project_context"]
    require(
        block["used_version"] == 1 and block["current_version"] == 2,
        "accept did not snapshot project",
    )
    start = dict(
        args,
        action="start",
        idempotency_key=str(uuid.uuid4()),
        expected_version=accepted["data"]["task"]["version"],
    )
    running = tool(two, "report_progress", start)
    require(running["data"]["attempt"]["project_context_version"] == 1, "missing project revision")
    permissions(send, worker, [read])
    replay = tool(two, "report_progress", start)
    require(
        replay["operation_id"] == running["operation_id"]
        and "project_context_version" not in replay["data"]["attempt"],
        "stale replay projection",
    )
    permissions(send, manager, [read])
    tool(one, "create_task", create, "NOT_FOUND")
    tool(one, "get_task", {"task_id": "invalid"}, "VALIDATION_ERROR")
    print("MCP candidate pages, selection, snapshot at acceptance and safe command replay OK")


def daily_limits(send):
    """Run only on synthetic data after Core has been switched to Daily."""
    require(os.environ.get("AXIS_PROFILE") == "daily", "expected Daily")
    _, reader = agent(send, "viewer")
    _, other = agent(send, "viewer")
    for _ in range(60):
        rpc(reader, "ping")
    rpc(reader, "ping", expected=429)
    rpc(other, "ping")
    project = send("POST", "/projects", {"name": "Quota " + str(uuid.uuid4())[:8]}, 201)["id"]
    _, writer = agent(
        send,
        "executor",
        [grant(p, "project", project) for p in ("create_task", "read_task", "change_due")],
    )
    for i in range(5):
        task = tool(
            writer,
            "create_task",
            {"title": f"Quota {i}", "project_id": project, "idempotency_key": str(uuid.uuid4())},
        )["data"]
    rpc(
        writer,
        "tools/call",
        {
            "name": "create_task",
            "arguments": {
                "title": "sixth",
                "project_id": project,
                "idempotency_key": str(uuid.uuid4()),
            },
        },
        429,
    )
    for _ in range(5):
        args = {
            "action": "patch",
            "task_id": task["id"],
            "expected_version": task["version"],
            "idempotency_key": str(uuid.uuid4()),
            "patch": {"due": None},
        }
        task = tool(writer, "update_task", args)["data"]
    rpc(writer, "tools/call", {"name": "update_task", "arguments": args}, 429)
    rpc(writer, "ping")
    require(send("GET", "/tasks/" + task["id"])["version"] == task["version"], "owner blocked")
    print("Daily per-agent limits 60 total, 5 creates, 10 writes and shared-IP isolation OK")


def reset_history(send, cookie):
    import secrets

    require(os.environ.get("COMPOSE_PROJECT_NAME", "").startswith("axis-test-"), "rehearsal only")
    task = send("POST", "/tasks", {"title": "History marker"}, 201)
    path = "/tasks/" + task["id"] + "/history"
    items = send("GET", path)["items"]
    password = secrets.token_urlsafe(24)
    compose(
        "exec",
        "-T",
        "core",
        "python",
        "-m",
        "axis_core.owner",
        "reset",
        stdin=(password + "\n") * 2,
    )
    call("GET", "/session", 401, cookie=cookie)
    session, headers = call("POST", "/session", body={"login": "owner", "password": password})
    current = owner(headers["set-cookie"].split(";", 1)[0], session["csrf_token"])
    require(items and current("GET", path)["items"] == items, "history lost after reset")
    print("Owner reset revoked old session and preserved task history OK")
