"""Stateless MCP Streamable HTTP adapter; authorization stays in Core over mTLS."""

from __future__ import annotations

import json
import logging
import os
import ssl
from typing import Any
from uuid import UUID, uuid4
import httpx
from mcp import types
from mcp.shared.version import SUPPORTED_PROTOCOL_VERSIONS
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

logger = logging.getLogger("axis.mcp")

MAX_BODY = 256 * 1024
BALANCED = os.environ.get("AXIS_MCP_BALANCED") == "1"
CORE_URL = "https://haproxy:8446" if BALANCED else "https://core:8446"
ENABLED_TOOLS = frozenset(
    {
        "get_my_tasks",
        "get_task",
        "get_task_context",
        "get_project_context",
        "get_schedule",
        "find_free_time",
        "search",
        "create_task",
        "update_task",
        "accept_task",
        "report_progress",
        "request_input",
        "submit_result",
    }
)
CONTEXT_OPS = {
    "initialize": "initialize",
    "notifications/initialized": "notifications/initialized",
    "ping": "ping",
    "tools/list": "list_tools",
}
AUTH_CODES = frozenset({"ACCOUNT_SUSPENDED", "TOKEN_REVOKED", "UNAUTHENTICATED"})


def origin_allowed() -> str:
    return os.environ.get("AXIS_ORIGIN", "https://localhost")


def request_id_of(request: Request) -> str:
    raw = request.headers.get("x-request-id", "").strip()
    try:
        return str(UUID(raw))
    except ValueError:
        return str(uuid4())


def response_headers(rid: str) -> dict[str, str]:
    return {"X-Request-ID": rid, "Cache-Control": "no-store"}


def rest_error(status: int, code: str, rid: str, message: str) -> JSONResponse:
    return JSONResponse(
        {
            "error": {
                "code": code,
                "message": message,
                "retryable": status in (429, 503),
                "details": {},
            },
            "request_id": rid,
        },
        status_code=status,
        headers=response_headers(rid),
    )


def tls_context() -> ssl.SSLContext:
    context = ssl.create_default_context(cafile="/run/axis/ca.crt")
    context.load_cert_chain("/run/axis/client.crt", "/run/axis/client.key")
    return context


async def core_post(path: str, headers: dict[str, str], payload: dict[str, Any]) -> httpx.Response:
    async with httpx.AsyncClient(verify=tls_context(), timeout=10.0, trust_env=False) as client:
        return await client.post(
            CORE_URL + path,
            headers=headers,
            json=payload,
            extensions={"sni_hostname": "edge"} if BALANCED else {},
        )


def core_headers(authorization: str, rid: str) -> dict[str, str]:
    return {
        "Authorization": authorization,
        "X-Request-ID": rid,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def parse_core_body(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def error_code(body: Any) -> str | None:
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        code = body["error"].get("code")
        return code if isinstance(code, str) else None
    return None


def accept_ok(request: Request) -> bool:
    accept = request.headers.get("accept", "")
    parts = [part.split(";")[0].strip().lower() for part in accept.split(",") if part.strip()]
    return "application/json" in parts and "text/event-stream" in parts


def content_type_ok(request: Request) -> bool:
    media = request.headers.get("content-type", "").split(";")[0].strip().lower()
    return media == "application/json"


def auth_failure(status: int, rid: str, body: dict[str, Any] | None = None) -> JSONResponse:
    if status == 401:
        return rest_error(
            401, error_code(body) or "UNAUTHENTICATED", rid, "Authentication required."
        )
    if status == 403:
        return rest_error(403, error_code(body) or "FORBIDDEN", rid, "Access denied.")
    if status == 429:
        response = rest_error(429, error_code(body) or "RATE_LIMITED", rid, "Rate limited.")
        response.headers["Retry-After"] = "60"
        return response
    return rest_error(503, "TEMPORARILY_UNAVAILABLE", rid, "Authorization unavailable.")


def rpc_result(rid, mid, data):
    if isinstance(data, types.Result):
        data = data.model_dump(mode="json", by_alias=True, exclude_none=True)
    return JSONResponse(
        {"jsonrpc": "2.0", "id": mid, "result": data}, headers=response_headers(rid)
    )


def rpc_error(rid, mid, code, message):
    return JSONResponse(
        {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}},
        headers=response_headers(rid),
    )


async def handle(request: Request, rid: str):
    origin = request.headers.get("origin")
    if origin is not None and origin != origin_allowed():
        return rest_error(403, "FORBIDDEN", rid, "Invalid origin.")
    authorization = request.headers.get("authorization", "")
    if not authorization.startswith("Bearer ") or not authorization[7:].strip():
        return auth_failure(401, rid)
    if request.method != "POST":
        return Response(status_code=405, headers={**response_headers(rid), "Allow": "POST"})
    if not content_type_ok(request):
        return rest_error(415, "UNSUPPORTED_MEDIA_TYPE", rid, "Expected JSON.")
    if not accept_ok(request):
        return rest_error(406, "NOT_ACCEPTABLE", rid, "Accept JSON and event-stream.")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY:
            return rest_error(413, "PAYLOAD_TOO_LARGE", rid, "Body exceeds 256 KiB.")
        raw.extend(chunk)
    try:
        msg = json.loads(raw)
    except (ValueError, RecursionError):
        return rpc_error(rid, None, -32700, "Parse error")
    if (
        not isinstance(msg, dict)
        or msg.get("jsonrpc") != "2.0"
        or not isinstance(msg.get("method"), str)
    ):
        return rpc_error(rid, None, -32600, "Invalid request")
    mid, method, params = msg.get("id"), msg["method"], msg.get("params", {})
    if method == "notifications/initialized":
        if "id" in msg:
            return rpc_error(rid, None, -32600, "Invalid notification")
    elif type(mid) not in (str, int) or len(str(mid)) > 256:
        return rpc_error(rid, None, -32600, "Invalid request ID")
    version = request.headers.get("mcp-protocol-version")
    if version and method != "initialize" and version not in SUPPORTED_PROTOCOL_VERSIONS:
        return rest_error(400, "INVALID_REQUEST", rid, "Unsupported MCP version.")
    name = params.get("name") if isinstance(params, dict) else None
    operation = CONTEXT_OPS.get(method)
    if method == "tools/call" and isinstance(name, str) and name in ENABLED_TOOLS:
        operation = name
    response = await core_post(
        "/internal/v1/auth/agent-context",
        core_headers(authorization, rid),
        {"requested_operation": operation or "ping"},
    )
    context = parse_core_body(response)
    if (
        response.status_code != 200
        or not isinstance(context, dict)
        or not context.get("context_id")
    ):
        return auth_failure(response.status_code, rid, context)
    if operation is None:
        return rpc_error(
            rid, mid, -32602 if method == "tools/call" else -32601, "Unknown tool or method"
        )
    if not isinstance(params, dict):
        return rpc_error(rid, mid, -32602, "Invalid params")
    try:
        model = (
            types.ClientNotification
            if method == "notifications/initialized"
            else types.ClientRequest
        )
        model.model_validate(msg)
    except ValidationError:
        return rpc_error(rid, mid, -32602, "Invalid params")
    if method == "initialize":
        requested = params["protocolVersion"]
        return rpc_result(
            rid,
            mid,
            types.InitializeResult(
                protocolVersion=requested
                if requested in SUPPORTED_PROTOCOL_VERSIONS
                else types.LATEST_PROTOCOL_VERSION,
                serverInfo=types.Implementation(name="Axis Vector", version="1"),
                capabilities=types.ServerCapabilities(
                    tools=types.ToolsCapability(listChanged=False)
                ),
            ),
        )
    if method == "notifications/initialized":
        return Response(status_code=202, headers=response_headers(rid))
    if method == "ping":
        return rpc_result(rid, mid, {})
    if method == "tools/list":
        tools = [
            tool
            for tool in context.get("tools", [])
            if tool["name"] in ENABLED_TOOLS and tool["name"] in context["allowed_tools"]
        ]
        return rpc_result(rid, mid, {"tools": tools})
    arguments = params.get("arguments", {})
    if not isinstance(arguments, dict):
        return rpc_error(rid, mid, -32602, "Invalid arguments")
    response = await core_post(
        f"/internal/v1/commands/{operation}",
        core_headers("Context " + context["context_id"], rid),
        {"arguments": arguments},
    )
    data = parse_core_body(response)
    status = response.status_code
    if (
        status == 401
        or status == 429
        or status >= 500
        or (status == 403 and error_code(data) in AUTH_CODES)
        or not isinstance(data, dict)
    ):
        failure = auth_failure(status, rid, data)
        if status == 429:
            failure.headers["Retry-After"] = response.headers.get("retry-after", "60")
        return failure
    text = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    result = rpc_result(
        rid,
        mid,
        {
            "structuredContent": data,
            "isError": status >= 400,
            "content": [{"type": "text", "text": text}],
        },
    )
    if len(result.body) > MAX_BODY:
        return rpc_error(rid, mid, -32603, "Result too large")
    return result


async def transport(request: Request):
    rid = request_id_of(request)
    try:
        return await handle(request, rid)
    except (OSError, httpx.HTTPError):
        logger.warning("Core unavailable request_id=%s", rid)
        return auth_failure(503, rid)
    except (UnicodeError, ValueError, RecursionError):
        return rpc_error(rid, None, -32600, "Invalid request")


async def live(request: Request):
    return JSONResponse({"status": "ok"})


app = Starlette(
    routes=[Route("/live", live), Route("/mcp", transport, methods=["POST", "GET", "DELETE"])]
)
