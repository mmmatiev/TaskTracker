import os

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

from axis_core import agents, http, projects, sessions, tasks
from axis_core.dependencies import status

public_app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
internal_app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


http.install(public_app)
public_app.include_router(sessions.router, prefix="/api/v1")
public_app.include_router(agents.router, prefix="/api/v1")
public_app.include_router(projects.router, prefix="/api/v1")
public_app.include_router(tasks.router, prefix="/api/v1")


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
