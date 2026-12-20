"""Public HTTP response contract. Never echo input values or database exceptions."""

from uuid import uuid4

import psycopg
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from axis_core.db import request_id

MESSAGES = {
    "UNAUTHENTICATED": "Неверный логин или пароль.",
    "SESSION_EXPIRED": "Сессия истекла. Войдите снова.",
    "CSRF_FAILED": "Проверка сессии не пройдена. Обновите страницу.",
    "RATE_LIMITED": "Слишком много попыток. Попробуйте позже.",
    "VERSION_CONFLICT": "Данные изменились. Обновите страницу.",
    "VALIDATION_ERROR": "Проверьте введённые данные.",
    "UNAVAILABLE": "Сервис временно недоступен.",
}


def error(status, code):
    return JSONResponse(
        {
            "error": {
                "code": code,
                "message": MESSAGES.get(code, "Не удалось выполнить запрос."),
                "retryable": status in (429, 503),
                "details": {},
            },
            "request_id": str(request_id.get()),
        },
        status_code=status,
    )


def install(app):
    @app.middleware("http")
    async def headers(request, call_next):
        rid = uuid4()
        token = request_id.set(rid)
        try:
            if (
                request.method in ("POST", "PATCH", "PUT", "DELETE")
                and request.headers.get("content-length") != "0"
                and not (request.method == "DELETE" and request.url.path == "/api/v1/session")
                and request.headers.get("content-type", "").split(";")[0].strip().lower()
                != "application/json"
            ):
                response = error(415, "UNSUPPORTED_MEDIA_TYPE")
            else:
                response = await call_next(request)
            response.headers["X-Request-ID"] = str(rid)
            response.headers["Cache-Control"] = "no-store"
            return response
        finally:
            request_id.reset(token)

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, exc.detail)
        return error(exc.status_code, code)

    @app.exception_handler(RequestValidationError)
    async def validation(request, exc):
        return error(422, "VALIDATION_ERROR")

    @app.exception_handler(psycopg.Error)
    async def database(request, exc):
        return error(503, "UNAVAILABLE")
