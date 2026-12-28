"""Public HTTP response contract. Never echo input values or database exceptions."""

import time
from uuid import UUID, uuid4

import psycopg
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from axis_core.db import request_id
from axis_core.metrics import note_acceptance_conflict, observe_http

MESSAGES = {
    "STALE_RESULT": "Версия результата изменилась. Откройте новую сдачу.",
    "DECISION_CLOSED": "Запрос уже закрыт.",
    "ATTEMPT_CLOSED": "Попытка уже закрыта. Обновите карточку.",
    "MISSING_ACCESS": "Исполнителю не хватает доступа к условиям или материалам.",
    "ACTIVE_ATTEMPT": "Сначала отмените действующее поручение.",
    "TOKEN_REVOKED": "Токен отозван или недействителен.",
    "ACCOUNT_SUSPENDED": "Доступ агента приостановлен.",
    "UNAUTHENTICATED": "Неверный логин или пароль.",
    "SESSION_EXPIRED": "Сессия истекла. Войдите снова.",
    "CSRF_FAILED": "Проверка сессии не пройдена. Обновите страницу.",
    "RATE_LIMITED": "Слишком много попыток. Попробуйте позже.",
    "VERSION_CONFLICT": "Данные изменились. Обновите страницу.",
    "VALIDATION_ERROR": "Проверьте введённые данные.",
    "UNAVAILABLE": "Сервис временно недоступен.",
    "NOT_FOUND": "Объект не найден.",
    "FORBIDDEN": "Недостаточно прав для этого действия.",
    "INVALID_REQUEST": "Проверьте запрос.",
    "IDEMPOTENCY_KEY_REQUIRED": "Нужен ключ повтора команды.",
    "IDEMPOTENCY_MISMATCH": "Повтор команды не совпадает с исходным запросом.",
    "IDEMPOTENCY_EXPIRED": "Срок повтора команды истёк. Сверьте состояние.",
    "INVALID_TRANSITION": "Это действие сейчас недоступно.",
    "DEPENDENTS_OPEN": "Есть открытые подзадачи. Выберите, как завершить родителя.",
    "CYCLE_DETECTED": "Нельзя создать цикл во вложенности задач.",
    "INVALID_CURSOR": "Список изменился. Откройте его заново.",
    "SCHEDULE_CONFLICT": "Выбранное время пересекается с другим интервалом или выходит за ограничения.",
    "PLAN_RELEASE_REQUIRED": "Сначала освободите интервал в календаре.",
    "RESET_REQUIRED": "Обновите данные календаря.",
    "SECTION_IN_USE": "Раздел ещё используется будущими повторами.",
}


class OpenDependents(HTTPException):
    def __init__(self, children):
        super().__init__(409, "DEPENDENTS_OPEN")
        self.children = children


def error(status, code, details=None):
    if code == "VERSION_CONFLICT":
        note_acceptance_conflict()
    return JSONResponse(
        {
            "error": {
                "code": code,
                "message": MESSAGES.get(code, "Не удалось выполнить запрос."),
                "retryable": status in (429, 503),
                "details": details or {},
            },
            "request_id": str(request_id.get()),
        },
        status_code=status,
    )


def install(app, *, internal=False):
    @app.middleware("http")
    async def headers(request, call_next):
        rid = uuid4()
        if internal:
            try:
                rid = UUID(request.headers.get("x-request-id", ""))
            except ValueError:
                pass
        token = request_id.set(rid)
        started = time.perf_counter()
        response = None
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
            if response.status_code == 429:
                response.headers["Retry-After"] = "60"
            return response
        finally:
            observe_http(request, response, time.perf_counter() - started)
            request_id.reset(token)

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        if isinstance(exc, OpenDependents):
            return error(409, exc.detail, {"open_children": exc.children})
        if isinstance(exc.detail, dict) and isinstance(exc.detail.get("code"), str):
            return error(exc.status_code, exc.detail["code"], exc.detail.get("details"))
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, exc.detail)
        return error(exc.status_code, code)

    @app.exception_handler(RequestValidationError)
    async def validation(request, exc):
        return error(422, "VALIDATION_ERROR")

    @app.exception_handler(psycopg.Error)
    async def database(request, exc):
        return error(503, "UNAVAILABLE")
