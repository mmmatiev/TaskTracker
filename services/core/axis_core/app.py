import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

from axis_core import (
    agents,
    assignments,
    today,
    attention,
    decisions,
    calendar,
    http,
    mcp_api,
    preferences,
    projects,
    series,
    sessions,
    tasks,
)
from axis_core.dependencies import status
from axis_core.series_queue import serve


@asynccontextmanager
async def _lifespan(_app):
    stop = asyncio.Event()
    worker = asyncio.create_task(serve(stop))
    try:
        yield
    finally:
        stop.set()
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


public_app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
internal_app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


http.install(internal_app, internal=True)
internal_app.include_router(mcp_api.router)
http.install(public_app)
public_app.include_router(calendar.router, prefix="/api/v1")
public_app.include_router(preferences.router, prefix="/api/v1")
public_app.include_router(sessions.router, prefix="/api/v1")
public_app.include_router(agents.router, prefix="/api/v1")
public_app.include_router(projects.router, prefix="/api/v1")
public_app.include_router(today.router, prefix="/api/v1")
public_app.include_router(attention.router, prefix="/api/v1")
public_app.include_router(decisions.router, prefix="/api/v1")
public_app.include_router(assignments.router, prefix="/api/v1")
public_app.include_router(tasks.router, prefix="/api/v1")
public_app.include_router(series.router, prefix="/api/v1")


@public_app.get("/live")
async def live():
    return {"status": "live"}


@public_app.get("/ready")
async def ready():
    result = await status()
    return JSONResponse(result, status_code=503 if result["status"] == "not_ready" else 200)


@public_app.get("/api/v1/demo/hello")
async def hello():
    if os.environ.get("AXIS_PROFILE", "local") not in ("local", "defense"):
        raise HTTPException(status_code=404)
    return {"message": "hello-world"}
