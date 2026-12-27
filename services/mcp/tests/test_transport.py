import json
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from starlette.testclient import TestClient
import main as mcp_main

ACCEPT = "application/json, text/event-stream"
TOKEN = "Bearer test-agent-secret"
TOOL = {
    "name": "get_task",
    "description": "Read one task",
    "inputSchema": {"type": "object", "additionalProperties": False, "properties": {}},
}


def rpc_payload(response):
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        for line in response.text.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
        raise AssertionError("SSE response contained no data")
    return response.json()


def mcp_headers(**extra):
    headers = {
        "Authorization": TOKEN,
        "Content-Type": "application/json",
        "Accept": ACCEPT,
    }
    headers.update(extra)
    return headers


class McpTransportTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.core = self.default_core

    async def default_core(self, path, headers, payload):
        self.calls.append((path, headers, payload))
        if path == "/internal/v1/auth/agent-context":
            operation = payload["requested_operation"]
            body = {
                "context_id": "ctx-" + operation,
                "expires_at": "2026-12-26T20:00:00Z",
                "effective_role": "executor",
                "allowed_tools": ["get_task", "create_task"],
                "access_revision": 1,
            }
            if operation == "list_tools":
                body["tools"] = [
                    TOOL,
                    {
                        "name": "submit_result",
                        "inputSchema": {"type": "object"},
                    },
                    {
                        "name": "search",
                        "inputSchema": {"type": "object"},
                    },
                ]
            return httpx.Response(200, json=body)
        if path == "/internal/v1/commands/get_task":
            return httpx.Response(200, json={"id": "task-1", "version": 1})
        if path == "/internal/v1/commands/create_task":
            return httpx.Response(
                422,
                json={
                    "error": {
                        "code": "VALIDATION_ERROR",
                        "message": "Проверьте введённые данные.",
                        "retryable": False,
                        "details": {},
                    },
                    "request_id": headers["X-Request-ID"],
                },
            )
        return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})

    def post(self, client, payload, **extra):
        return client.post("/mcp", headers=mcp_headers(**extra), json=payload)

    def test_missing_bearer_is_401(self):
        with TestClient(mcp_main.app) as client:
            response = client.post(
                "/mcp",
                headers={"Content-Type": "application/json", "Accept": ACCEPT},
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            )
        self.assertEqual(response.status_code, 401)

    def test_initialize_list_and_call(self):
        request_id = str(uuid4())
        with patch.object(mcp_main, "core_post", self.core), TestClient(mcp_main.app) as client:
            init = self.post(
                client,
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "0"},
                    },
                },
                **{"X-Request-ID": request_id},
            )
            self.assertEqual(init.status_code, 200)
            self.assertEqual(init.headers["X-Request-ID"], request_id)
            initialized = self.post(
                client,
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
            self.assertEqual(initialized.status_code, 202)
            listed = self.post(client, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            self.assertEqual(listed.status_code, 200)
            names = [tool["name"] for tool in rpc_payload(listed)["result"]["tools"]]
            self.assertEqual(names, ["get_task"])
            called = self.post(
                client,
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "get_task", "arguments": {"task_id": "task-1"}},
                },
            )
            self.assertEqual(called.status_code, 200)
            result = rpc_payload(called)["result"]
            self.assertFalse(result["isError"])
            self.assertEqual(result["structuredContent"]["id"], "task-1")
            self.assertEqual(json.loads(result["content"][0]["text"])["id"], "task-1")

        command = [call for call in self.calls if call[0] == "/internal/v1/commands/get_task"][0]
        self.assertEqual(command[1]["Authorization"], "Context ctx-get_task")
        self.assertEqual(command[2], {"arguments": {"task_id": "task-1"}})
        schemes = [call[1]["Authorization"].split(" ", 1)[0] for call in self.calls]
        self.assertTrue(schemes)
        self.assertTrue(all(scheme in ("Bearer", "Context") for scheme in schemes))
        self.assertNotIn(TOKEN, json.dumps([call[0] for call in self.calls]))

    def test_field_validation_is_a_tool_error(self):
        with patch.object(mcp_main, "core_post", self.core), TestClient(mcp_main.app) as client:
            response = self.post(
                client,
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "create_task", "arguments": {"title": ""}},
                },
            )
        self.assertEqual(response.status_code, 200)
        result = rpc_payload(response)["result"]
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["error"]["code"], "VALIDATION_ERROR")

    def test_non_object_arguments_are_protocol_errors(self):
        with patch.object(mcp_main, "core_post", self.core), TestClient(mcp_main.app) as client:
            response = self.post(
                client,
                {
                    "jsonrpc": "2.0",
                    "id": 9,
                    "method": "tools/call",
                    "params": {"name": "create_task", "arguments": []},
                },
            )
        self.assertEqual(rpc_payload(response)["error"]["code"], -32602)

    def test_core_forbidden_and_auth_failures(self):
        async def forbidden(path, headers, payload):
            if path.endswith("/agent-context") and payload["requested_operation"] == "search":
                return httpx.Response(
                    403,
                    json={"error": {"code": "FORBIDDEN"}, "request_id": headers["X-Request-ID"]},
                )
            if path.endswith("/agent-context"):
                return httpx.Response(
                    200,
                    json={
                        "context_id": "ctx",
                        "allowed_tools": ["get_task"],
                        "tools": [TOOL],
                    },
                )
            return httpx.Response(403, json={"error": {"code": "FORBIDDEN"}, "request_id": "x"})

        async def suspended(path, headers, payload):
            return httpx.Response(403, json={"error": {"code": "ACCOUNT_SUSPENDED"}})

        with patch.object(mcp_main, "core_post", forbidden), TestClient(mcp_main.app) as client:
            denied = self.post(
                client,
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {"name": "search", "arguments": {"q": "x"}},
                },
            )
            self.assertEqual(denied.status_code, 403)
        with patch.object(mcp_main, "core_post", suspended), TestClient(mcp_main.app) as client:
            paused = self.post(client, {"jsonrpc": "2.0", "id": 6, "method": "ping"})
            self.assertEqual(paused.status_code, 403)

    def test_transport_rejections(self):
        with TestClient(mcp_main.app) as client:
            get = client.get("/mcp", headers=mcp_headers())
            self.assertEqual(get.status_code, 405)
            origin = self.post(
                client,
                {"jsonrpc": "2.0", "id": 7, "method": "ping"},
                Origin="https://evil.example",
            )
            self.assertEqual(origin.status_code, 403)
            huge = client.post(
                "/mcp",
                headers=mcp_headers(),
                content=b"{" + b"a" * (256 * 1024) + b"}",
            )
            self.assertEqual(huge.status_code, 413)


if __name__ == "__main__":
    unittest.main()
