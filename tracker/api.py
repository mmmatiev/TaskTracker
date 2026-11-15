"""HTTP input validation and routing for the personal task tracker."""

import logging
import threading
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, field_validator, model_validator

from tracker import events, mq, storage

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
log = logging.getLogger("tracker.http")


class TaskInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    deadline: AwareDatetime | None = None

    @field_validator("title")
    @classmethod
    def clean_title(cls, value):
        trimmed = value.strip()
        if not 1 <= len(trimmed) <= 200 or "\x00" in trimmed:
            raise ValueError("Название должно содержать от 1 до 200 символов")
        return trimmed

    @field_validator("deadline", mode="before")
    @classmethod
    def iso_deadline(cls, value):
        if value is not None and (not isinstance(value, str) or "T" not in value):
            raise ValueError("Укажите дату и время в ISO 8601 с часовым поясом")
        return value


class TaskPatch(TaskInput):
    # Omitted title is valid; explicitly submitted null is rejected by the str field.
    title: str = ""

    @model_validator(mode="after")
    def check_fields(self):
        if not self.model_fields_set:
            raise ValueError("Укажите хотя бы одно поле")
        return self


@asynccontextmanager
async def background(_app):
    stop = threading.Event()
    jobs = [
        threading.Thread(target=mq.run_loop, args=(job.__name__, job, stop), daemon=True)
        for job in (events.relay_outbox, events.collect_history)
    ]
    for job in jobs:
        job.start()
    yield
    stop.set()
    for job in jobs:
        job.join(timeout=2)


app = FastAPI(lifespan=background, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def log_operation(request: Request, call_next):
    request.state.operation_id = uuid4().hex
    response = await call_next(request)
    route = request.scope.get("route")
    log.info(
        "http operation=%s method=%s route=%s status=%s",
        request.state.operation_id, request.method, getattr(route, "path", "unknown"), response.status_code,
    )
    response.headers["X-Operation-ID"] = request.state.operation_id
    return response


async def database_unavailable(request: Request, exc: Exception):
    log.warning(
        "database_unavailable operation=%s reason=%s",
        request.state.operation_id, type(exc).__name__,
    )
    return JSONResponse({"detail": "База данных временно недоступна"}, status_code=503)


for error in storage.DATABASE_ERRORS:
    app.add_exception_handler(error, database_unavailable)


def require_task(task):
    if not task:
        raise HTTPException(404, "Задача не найдена")
    return task


@app.get("/hello")
def hello():
    return {"message": "hello-world"}


@app.get("/tasks")
def list_tasks(request: Request):
    return storage.tasks(request.state.operation_id)


@app.post("/tasks", status_code=201)
def create_task(task: TaskInput):
    return storage.create_task(task.title, task.deadline)


@app.patch("/tasks/{task_id}")
def edit_task(task_id: UUID, task: TaskPatch):
    return require_task(storage.edit_task(task_id, task.model_dump(exclude_unset=True)))


@app.post("/tasks/{task_id}/complete")
def complete_task(task_id: UUID, request: Request):
    task, event_id = storage.complete_task(task_id)
    if event_id is not None:
        log.info("completion_committed operation=%s event=%s", request.state.operation_id, event_id)
    return require_task(task)


@app.delete("/tasks/{task_id}", status_code=204)
def delete_task(task_id: UUID):
    require_task(storage.delete_task(task_id))
    return Response(status_code=204)


@app.get("/history")
def history():
    return storage.history()
