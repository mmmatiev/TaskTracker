import unittest
from uuid import uuid4

from fastapi import HTTPException

from axis_core.tool_schemas import TOOLS, validate

TASK = "10000000-0000-4000-8000-000000000001"
ATTEMPT = "20000000-0000-4000-8000-000000000001"
AGENT = "30000000-0000-4000-8000-000000000001"
KEY = "40000000-0000-4000-8000-000000000001"
ITEM = "50000000-0000-4000-8000-000000000001"
PROJECT = "60000000-0000-4000-8000-000000000001"
M5 = (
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
)
READ = {
    "get_my_tasks",
    "get_task",
    "get_task_context",
    "get_project_context",
    "get_schedule",
    "find_free_time",
    "search",
}


def write(**extra):
    body = {"task_id": TASK, "expected_version": 1, "idempotency_key": KEY}
    body.update(extra)
    return body


class ToolSchemaTests(unittest.TestCase):
    def invalid(self, name, arguments):
        with self.assertRaises(HTTPException) as error:
            validate(name, arguments)
        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(error.exception.detail, "VALIDATION_ERROR")

    def test_question_options_and_submit_version(self):
        question = write(
            attempt_id=ATTEMPT,
            kind="question",
            to_user_id=AGENT,
            blocking=True,
            text_md="?",
            options=[{"label": str(i)} for i in range(20)],
        )
        validate("request_input", question)
        self.invalid(
            "request_input", dict(question, options=question["options"] + [{"label": "extra"}])
        )
        self.invalid("request_input", dict(question, blocking="true"))
        self.invalid("request_input", dict(question, options=[{"id": ITEM, "label": "fake"}]))
        validate(
            "submit_result",
            write(attempt_id=ATTEMPT, body_md="review", replaces_result_version_id=ITEM),
        )
        self.invalid("submit_result", write(attempt_id=ATTEMPT, body_md=" "))

    def test_tools_metadata(self):
        self.assertEqual(tuple(TOOLS), M5)
        for name in M5:
            tool = TOOLS[name]
            self.assertEqual(
                set(tool), {"name", "description", "inputSchema", "annotations", "outputSchema"}
            )
            self.assertEqual(tool["name"], name)
            self.assertTrue(tool["description"])
            schema = tool["inputSchema"]
            self.assertEqual(schema["type"], "object")
            annotations = tool["annotations"]
            if name in READ:
                self.assertEqual(annotations, {"readOnlyHint": True, "destructiveHint": False})
            elif name == "create_task":
                self.assertEqual(annotations, {"readOnlyHint": False, "destructiveHint": False})
            else:
                self.assertEqual(annotations, {"readOnlyHint": False, "destructiveHint": True})
        include = TOOLS["get_task"]["inputSchema"]["properties"]["include"]
        parts = TOOLS["get_task_context"]["inputSchema"]["properties"]["parts"]
        self.assertIn("decisions", str(include))
        self.assertIn("results", str(include))
        self.assertIn("result_version_id", TOOLS["get_task"]["inputSchema"]["properties"])
        self.assertIn("decisions", str(parts))
        self.assertIn("review_reservation", str(parts))
        self.assertIn("oneOf", TOOLS["update_task"]["inputSchema"])

    def test_valid_reads_keep_raw_strings(self):
        samples = {
            "get_my_tasks": {"mode": "delta", "limit": 20, "cursor": "c1"},
            "get_task": {"task_id": TASK, "include": ["checklist", "comments"]},
            "get_task_context": {"task_id": TASK, "attempt_id": ATTEMPT, "parts": ["terms"]},
            "get_project_context": {"project_id": PROJECT, "version": 2},
            "get_schedule": {
                "participant_id": AGENT,
                "from_at": "2026-12-26T09:00:00+03:00",
                "until_at": "2026-12-27T09:00:00+03:00",
                "timezone": "Europe/Moscow",
            },
            "find_free_time": {
                "participant_id": AGENT,
                "from_at": "2026-12-26T09:00:00Z",
                "until_at": "2026-12-26T18:00:00Z",
                "duration_minutes": 30,
            },
            "search": {
                "q": "обзор",
                "types": ["task"],
                "due_from": "2026-12-01",
                "due_until": "2026-12-31T23:59:59+03:00",
            },
        }
        for name, arguments in samples.items():
            with self.subTest(name=name):
                result = validate(name, arguments)
                self.assertIs(result, arguments)
        self.assertIsInstance(samples["get_task"]["task_id"], str)
        self.assertIsInstance(samples["get_schedule"]["from_at"], str)
        self.assertIsInstance(samples["get_project_context"]["version"], int)

    def test_valid_writes(self):
        validate("create_task", {"title": "Обзор", "idempotency_key": KEY})
        validate(
            "create_task",
            {
                "title": "План",
                "idempotency_key": str(uuid4()),
                "parent_id": TASK,
                "expected_parent_version": 1,
                "due": {"kind": "date", "date": "2026-12-27", "timezone": "UTC"},
                "links": [{"url": "https://example.test/a", "label": "A"}],
            },
        )
        validate("update_task", write(action="patch", patch={"due": None}))
        validate(
            "update_task",
            write(action="comment", attempt_id=ATTEMPT, body_md="Готово к проверке"),
        )
        validate(
            "update_task",
            write(action="checklist", attempt_id=ATTEMPT, item_id=ITEM, checked=True),
        )
        validate(
            "update_task",
            write(
                action="assign",
                agent_id=AGENT,
                terms={
                    "expected_result_md": "Краткий обзор",
                    "acceptance_criteria": ["Есть источники"],
                    "restrictions_md": "",
                    "materials": [],
                },
            ),
        )
        validate(
            "accept_task",
            {
                "task_id": TASK,
                "attempt_id": ATTEMPT,
                "expected_version": 3,
                "idempotency_key": KEY,
                "action": "accept",
            },
        )
        validate(
            "report_progress",
            {
                "task_id": TASK,
                "attempt_id": ATTEMPT,
                "expected_version": 3,
                "idempotency_key": KEY,
                "action": "start",
            },
        )

    def test_rejects_invalid_and_m5(self):
        self.invalid("request_input", {"task_id": TASK})
        self.invalid("submit_result", {"task_id": TASK})
        validate("get_task", {"task_id": TASK, "include": ["decisions"]})
        validate("get_task", {"task_id": TASK, "result_version_id": ITEM})
        validate("get_task_context", {"task_id": TASK, "parts": ["review_reservation"]})
        self.invalid("get_task", "bad")
        self.invalid("get_task", {"task_id": 1})
        self.invalid("get_task", {"task_id": TASK, "extra": True})
        self.invalid("get_my_tasks", {"limit": 0})
        self.invalid("get_my_tasks", {"limit": 101})
        self.invalid("get_my_tasks", {"limit": True})
        self.invalid("search", {"q": ""})
        self.invalid("search", {"q": "x" * 201})
        self.invalid("create_task", {"title": "x" * 201, "idempotency_key": KEY})
        self.invalid("create_task", {"title": "Обзор"})
        self.invalid("create_task", {"title": "Обзор", "idempotency_key": KEY, "parent_id": TASK})
        self.invalid(
            "create_task",
            {"title": "Обзор", "idempotency_key": KEY, "section_id": ITEM},
        )
        self.invalid(
            "get_schedule",
            {
                "participant_id": AGENT,
                "from_at": "2026-12-26T09:00:00+03:00",
                "until_at": "2027-02-01T09:00:00+03:00",
            },
        )
        self.invalid(
            "find_free_time",
            {
                "participant_id": AGENT,
                "from_at": "2026-12-26T09:00:00Z",
                "until_at": "2026-12-26T18:00:00Z",
                "duration_minutes": 1441,
            },
        )
        self.invalid("update_task", write(action="patch", patch={"title": "Нет"}))
        self.invalid("update_task", write(action="comment", body_md="Текст"))
        self.invalid(
            "accept_task",
            {
                "task_id": TASK,
                "attempt_id": ATTEMPT,
                "expected_version": 3,
                "idempotency_key": KEY,
                "action": "decline",
            },
        )
        self.invalid(
            "report_progress",
            {
                "task_id": TASK,
                "attempt_id": ATTEMPT,
                "expected_version": 3,
                "idempotency_key": KEY,
                "action": "pause",
            },
        )
        self.invalid(
            "report_progress",
            {
                "task_id": TASK,
                "attempt_id": ATTEMPT,
                "expected_version": 3,
                "idempotency_key": KEY,
                "action": "update",
                "progress_percent": 101,
            },
        )
