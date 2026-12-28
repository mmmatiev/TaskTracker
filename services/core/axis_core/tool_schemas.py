"""MCP tool metadata and strict argument checks for the M4 command set."""

import uuid
from datetime import date, datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    WithJsonSchema,
    model_validator,
)

from axis_core.projects import BIGINT_MAX, NAME_LIMIT, SOURCE_LIMIT, TEXT_LIMIT, URL_LIMIT

MAX_RANGE = timedelta(days=31)
READ = {"readOnlyHint": True, "destructiveHint": False}
WRITE = {"readOnlyHint": False, "destructiveHint": False}
CHANGE = {"readOnlyHint": False, "destructiveHint": True}


def _fail():
    raise HTTPException(422, "VALIDATION_ERROR")


def _uuid(value: str) -> str:
    if "\x00" in value:
        raise ValueError("uuid")
    try:
        uuid.UUID(value)
    except ValueError as exc:
        raise ValueError("uuid") from exc
    return value


def _date(value: str) -> str:
    if "\x00" in value:
        raise ValueError("date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("date") from exc
    if parsed.isoformat() != value:
        raise ValueError("date")
    return value


def _datetime(value: str) -> str:
    if "\x00" in value or "T" not in value:
        raise ValueError("datetime")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError("datetime") from exc
    if parsed.tzinfo is None:
        raise ValueError("datetime")
    return value


def _bound(value: str) -> str:
    if "T" in value:
        return _datetime(value)
    return _date(value)


def _zone(value: str) -> str:
    if "\x00" in value:
        raise ValueError("timezone")
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("timezone") from exc
    return value


def _cursor(value: str) -> str:
    if not value or "\x00" in value:
        raise ValueError("cursor")
    return value


def _title(value: str) -> str:
    if "\x00" in value or not value.strip() or len(value.strip()) > NAME_LIMIT:
        raise ValueError("title")
    return value


def _query(value: str) -> str:
    if "\x00" in value or not value.strip() or len(value) > NAME_LIMIT:
        raise ValueError("query")
    return value


def _text(value: str, empty=True) -> str:
    if "\x00" in value or (not empty and not value.strip()):
        raise ValueError("text")
    if len(value.encode("utf-8")) > TEXT_LIMIT:
        raise ValueError("text")
    return value


def _md(value: str) -> str:
    return _text(value)


def _filled(value: str) -> str:
    return _text(value, empty=False)


def _label(value: str) -> str:
    if "\x00" in value or len(value) > NAME_LIMIT:
        raise ValueError("label")
    return value


def _url(value: str) -> str:
    if not value or "\x00" in value or len(value) > URL_LIMIT:
        raise ValueError("url")
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("url")
    return value


UuidStr = Annotated[
    str, AfterValidator(_uuid), WithJsonSchema({"type": "string", "format": "uuid"})
]
DateStr = Annotated[
    str, AfterValidator(_date), WithJsonSchema({"type": "string", "format": "date"})
]
DateTimeStr = Annotated[
    str, AfterValidator(_datetime), WithJsonSchema({"type": "string", "format": "date-time"})
]
BoundStr = Annotated[str, AfterValidator(_bound), WithJsonSchema({"type": "string"})]
ZoneStr = Annotated[str, AfterValidator(_zone), WithJsonSchema({"type": "string"})]
Cursor = Annotated[str, AfterValidator(_cursor), WithJsonSchema({"type": "string"})]
Title = Annotated[str, AfterValidator(_title), WithJsonSchema({"type": "string", "maxLength": 200})]
Query = Annotated[str, AfterValidator(_query), WithJsonSchema({"type": "string", "maxLength": 200})]
Markdown = Annotated[str, AfterValidator(_md), WithJsonSchema({"type": "string"})]
Filled = Annotated[str, AfterValidator(_filled), WithJsonSchema({"type": "string"})]
Label = Annotated[str, AfterValidator(_label), WithJsonSchema({"type": "string", "maxLength": 200})]
Url = Annotated[str, AfterValidator(_url), WithJsonSchema({"type": "string", "maxLength": 2048})]
Limit = Annotated[int, Field(ge=1, le=100)]
Version = Annotated[int, Field(ge=1, le=BIGINT_MAX)]
Percent = Annotated[int, Field(ge=0, le=100)]
Duration = Annotated[int, Field(ge=1, le=1440)]
Positive = Annotated[int, Field(ge=1, le=BIGINT_MAX)]
Revision = Annotated[int, Field(ge=1, le=BIGINT_MAX)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Link(Strict):
    url: Url
    label: Label | None = None
    source_kind: (
        Literal["owner_instruction", "user_comment", "agent_result", "external_link"] | None
    ) = None
    source_id: UuidStr | None = None
    revision: Revision | None = None

    @model_validator(mode="after")
    def linked_source(self):
        if self.source_id is None and (self.source_kind not in (None, "external_link")):
            raise ValueError("source")
        if self.source_id is not None and self.source_kind is None:
            raise ValueError("source")
        return self


class DueDate(Strict):
    kind: Literal["date"]
    date: DateStr
    timezone: ZoneStr


class DueDateTime(Strict):
    kind: Literal["datetime"]
    at: DateTimeStr


Due = Annotated[DueDate | DueDateTime, Field(discriminator="kind")]
Links = Annotated[list[Link], Field(max_length=SOURCE_LIMIT)]


class Page(Strict):
    limit: Limit | None = None
    cursor: Cursor | None = None


class ContentPage(Page):
    content_cursor: Cursor | None = None


class GetMyTasks(ContentPage):
    mode: Literal["snapshot", "delta"] | None = None


class GetTask(ContentPage):
    result_version_id: UuidStr | None = None
    task_id: UuidStr
    include: (
        list[
            Literal[
                "checklist", "assignment", "attempts", "decisions", "results", "comments", "history"
            ]
        ]
        | None
    ) = None
    section: (
        Literal["checklist", "attempts", "decisions", "results", "comments", "history"] | None
    ) = None


class GetTaskContext(ContentPage):
    task_id: UuidStr
    attempt_id: UuidStr | None = None
    parts: (
        list[
            Literal[
                "terms",
                "context",
                "review_reservation",
                "decisions",
                "previous_attempts",
                "materials",
                "eligible_agents",
            ]
        ]
        | None
    ) = None
    section: Literal["decisions", "previous_attempts", "materials", "eligible_agents"] | None = None


class GetProjectContext(Strict):
    project_id: UuidStr
    version: Version | None = None
    content_cursor: Cursor | None = None


class TimeRange(Page):
    participant_id: UuidStr
    from_at: DateTimeStr
    until_at: DateTimeStr
    timezone: ZoneStr | None = None

    @model_validator(mode="after")
    def bounded_range(self):
        start = datetime.fromisoformat(self.from_at.replace("Z", "+00:00"))
        end = datetime.fromisoformat(self.until_at.replace("Z", "+00:00"))
        if end <= start or end - start > MAX_RANGE:
            raise ValueError("range")
        return self


class GetSchedule(TimeRange):
    content_cursor: Cursor | None = None


class FindFreeTime(TimeRange):
    duration_minutes: Duration


class Search(ContentPage):
    q: Query
    types: list[Literal["task", "project"]] | None = None
    project_id: UuidStr | None = None
    assignee_id: UuidStr | None = None
    status: (
        Literal["planned", "working", "paused", "blocked", "review", "done", "cancelled"] | None
    ) = None
    due_from: BoundStr | None = None
    due_until: BoundStr | None = None


class CreateTask(Strict):
    title: Title
    idempotency_key: UuidStr
    description_md: Markdown | None = None
    project_id: UuidStr | None = None
    section_id: UuidStr | None = None
    parent_id: UuidStr | None = None
    expected_parent_version: Version | None = None
    plan_date: DateStr | None = None
    available_from: Due | None = None
    due: Due | None = None
    priority: Literal["P1", "P2", "P3", "P4"] | None = None
    links: Links | None = None

    @model_validator(mode="after")
    def parent_and_section(self):
        if self.parent_id is not None and self.expected_parent_version is None:
            raise ValueError("parent")
        if self.parent_id is None and self.expected_parent_version is not None:
            raise ValueError("parent")
        if self.section_id is not None and self.project_id is None:
            raise ValueError("section")
        return self


class DuePatch(Strict):
    due: Due | None = None


class Terms(Strict):
    expected_result_md: Filled
    acceptance_criteria: Annotated[list[Filled], Field(min_length=1)]
    restrictions_md: Markdown
    materials: Links
    review_duration_minutes: Positive | None = None
    update_interval_minutes: Positive | None = None


class UpdateBase(Strict):
    task_id: UuidStr
    expected_version: Version
    idempotency_key: UuidStr
    attempt_id: UuidStr | None = None


class UpdatePatch(UpdateBase):
    action: Literal["patch"]
    patch: DuePatch


class UpdateComment(UpdateBase):
    action: Literal["comment"]
    attempt_id: UuidStr
    body_md: Filled
    links: Links | None = None


class UpdateChecklist(UpdateBase):
    action: Literal["checklist"]
    attempt_id: UuidStr
    item_id: UuidStr
    checked: bool


class UpdateAssign(UpdateBase):
    action: Literal["assign"]
    agent_id: UuidStr
    terms: Terms | None = None
    reason: Filled | None = None


UpdateTask = Annotated[
    UpdatePatch | UpdateComment | UpdateChecklist | UpdateAssign,
    Field(discriminator="action"),
]


class AcceptBase(Strict):
    task_id: UuidStr
    attempt_id: UuidStr
    expected_version: Version
    idempotency_key: UuidStr


class Option(Strict):
    label: Title


class Question(AcceptBase):
    kind: Literal["question"]
    to_user_id: UuidStr
    text_md: Filled
    blocking: bool
    options: list[Option] = Field(default_factory=list, max_length=100)
    due: Due | None = None


class ProposedTime(Strict):
    start_at: DateTimeStr
    end_at: DateTimeStr
    timezone: ZoneStr


class Reschedule(AcceptBase):
    kind: Literal["reschedule"]
    interval_id: UuidStr
    expected_interval_version: Version
    proposed: ProposedTime
    reason: Filled
    due: Due | None = None


class SubmitResult(AcceptBase):
    body_md: Filled
    links: Links = Field(default_factory=list)
    replaces_result_version_id: UuidStr | None = None


class AcceptYes(AcceptBase):
    action: Literal["accept"]
    reason: Filled | None = None


class AcceptNo(AcceptBase):
    action: Literal["decline"]
    reason: Filled


AcceptTask = Annotated[AcceptYes | AcceptNo, Field(discriminator="action")]


class ProgressBase(Strict):
    task_id: UuidStr
    attempt_id: UuidStr
    expected_version: Version
    idempotency_key: UuidStr
    progress_percent: Percent | None = None
    progress_md: Filled | None = None
    reason: Filled | None = None


class ProgressOpen(ProgressBase):
    action: Literal["start", "update", "resume"]


class ProgressStop(ProgressBase):
    action: Literal["pause", "fail"]
    reason: Filled


ReportProgress = Annotated[ProgressOpen | ProgressStop, Field(discriminator="action")]


def _schema(adapter):
    schema = adapter.json_schema()
    schema.pop("title", None)
    schema["type"] = "object"
    if "oneOf" not in schema and "anyOf" not in schema:
        schema["additionalProperties"] = False
    return schema


def _tool(name, description, adapter, annotations):
    return {
        "name": name,
        "description": description,
        "inputSchema": _schema(adapter),
        "annotations": annotations,
        "outputSchema": {
            "type": "object",
            "description": "Данные инструмента, часть ответа или объект ошибки",
            "additionalProperties": True,
        },
    }


ADAPTERS = {
    "get_my_tasks": TypeAdapter(GetMyTasks),
    "get_task": TypeAdapter(GetTask),
    "get_task_context": TypeAdapter(GetTaskContext),
    "get_project_context": TypeAdapter(GetProjectContext),
    "get_schedule": TypeAdapter(GetSchedule),
    "find_free_time": TypeAdapter(FindFreeTime),
    "search": TypeAdapter(Search),
    "create_task": TypeAdapter(CreateTask),
    "update_task": TypeAdapter(UpdateTask),
    "accept_task": TypeAdapter(AcceptTask),
    "report_progress": TypeAdapter(ReportProgress),
    "request_input": TypeAdapter(Annotated[Question | Reschedule, Field(discriminator="kind")]),
    "submit_result": TypeAdapter(SubmitResult),
}

TOOLS = {
    "get_my_tasks": _tool(
        "get_my_tasks",
        "Список доступных поручений или изменения с курсора.",
        ADAPTERS["get_my_tasks"],
        READ,
    ),
    "get_task": _tool(
        "get_task",
        "Карточка задачи и запрошенные разделы.",
        ADAPTERS["get_task"],
        READ,
    ),
    "get_task_context": _tool(
        "get_task_context",
        "Условия поручения и разрешённый контекст задачи.",
        ADAPTERS["get_task_context"],
        READ,
    ),
    "get_project_context": _tool(
        "get_project_context",
        "Редакция инструкций проекта.",
        ADAPTERS["get_project_context"],
        READ,
    ),
    "get_schedule": _tool(
        "get_schedule",
        "Расписание участника в ограниченном диапазоне.",
        ADAPTERS["get_schedule"],
        READ,
    ),
    "find_free_time": _tool(
        "find_free_time",
        "Свободные окна заданной длительности.",
        ADAPTERS["find_free_time"],
        READ,
    ),
    "search": _tool(
        "search",
        "Поиск доступных задач и проектов.",
        ADAPTERS["search"],
        READ,
    ),
    "create_task": _tool(
        "create_task",
        "Создать задачу в разрешённой области.",
        ADAPTERS["create_task"],
        WRITE,
    ),
    "update_task": _tool(
        "update_task",
        "Срок, комментарий, отметка чек-листа или назначение.",
        ADAPTERS["update_task"],
        CHANGE,
    ),
    "accept_task": _tool(
        "accept_task",
        "Принять назначение или отказаться с причиной.",
        ADAPTERS["accept_task"],
        CHANGE,
    ),
    "report_progress": _tool(
        "report_progress",
        "Начало, ход, пауза, возобновление или ошибка попытки.",
        ADAPTERS["report_progress"],
        CHANGE,
    ),
    "request_input": _tool(
        "request_input",
        "Запросить решение владельца для своей попытки.",
        ADAPTERS["request_input"],
        CHANGE,
    ),
    "submit_result": _tool(
        "submit_result",
        "Передать новую версию результата на проверку.",
        ADAPTERS["submit_result"],
        CHANGE,
    ),
}


def validate(name, arguments):
    adapter = ADAPTERS.get(name) if isinstance(name, str) else None
    if adapter is None or not isinstance(arguments, dict):
        _fail()
    try:
        adapter.validate_python(arguments)
    except ValidationError:
        _fail()
    return arguments
