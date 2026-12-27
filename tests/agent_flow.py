"""Private, synthetic rehearsal of agent access through the public MCP entrance."""

import http.client
import json
import os
import ssl
import uuid
from access import call
from smoke import require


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
