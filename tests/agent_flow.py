"""Private, synthetic rehearsal of agent access through the public MCP entrance."""

import http.client
import json
import os
import ssl
import uuid
from access import call
from smoke import require, compose


def rpc(token, method, params=None, expected=200):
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
        data = response.read()
        require(
            response.status == expected, f"MCP {method}: {response.status}, expected {expected}"
        )
        require(len(data) <= 262144, "MCP response too large")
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
    long_text = '"' * 64000 + "ёж"
    send(
        "PUT", "/projects/" + project + "/context", {"expected_version": 1, "content_md": long_text}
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
    print("MCP filtered search, snapshot watermark, delta, access revocation and reset OK")
    return token
