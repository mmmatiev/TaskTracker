"""Stateless MCP transport; authorization is delegated to Core over mTLS."""

import ssl

import httpx
from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

server = FastMCP("Axis Vector", stateless_http=True)
app = server.streamable_http_app()


async def live(request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.middleware("http")
async def require_agent_context(request: Request, call_next):
    if request.url.path == "/live":
        return await call_next(request)
    authorization = request.headers.get("authorization", "")
    if not authorization.startswith("Bearer ") or not authorization[7:].strip():
        return JSONResponse({"detail": "Bearer token required"}, status_code=401)
    # Only initialization is used to exercise the internal authorization boundary.
    # No operation is exposed until Core implements and enforces the full contract.
    try:
        body = await request.json()
        if not isinstance(body, dict) or body.get("method") != "initialize":
            return JSONResponse({"detail": "Operation unavailable"}, status_code=503)
        context = ssl.create_default_context(cafile="/run/axis/ca.crt")
        context.load_cert_chain("/run/axis/client.crt", "/run/axis/client.key")
        async with httpx.AsyncClient(verify=context, timeout=5.0, trust_env=False) as client:
            response = await client.post(
                "https://core:8446/internal/v1/auth/agent-context",
                headers={"Authorization": authorization},
                json={"requested_operation": "initialize"},
            )
        if response.status_code in (401, 403):
            return JSONResponse({"detail": "Access denied"}, status_code=response.status_code)
    except (ValueError, OSError, httpx.HTTPError):
        pass
    return JSONResponse({"detail": "Operation unavailable"}, status_code=503)


app.routes.insert(0, Route("/live", live, methods=["GET"]))
