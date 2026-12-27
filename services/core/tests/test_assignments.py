import json
import unittest
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException

from axis_core.assignments import (
    as_object,
    assignment_dto,
    attempt_dto,
    parse_terms,
    terms_only_summary,
    validate_assign_body,
    validate_cancel_body,
    validate_transition_args,
)


def attempt_row(**extra):
    now = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
    row = {
        "id": uuid4(),
        "assignment_id": uuid4(),
        "task_id": uuid4(),
        "agent_id": uuid4(),
        "state": "assigned",
        "sequence_no": 1,
        "terms": {
            "author_id": str(uuid4()),
            "expected_result_md": "Обзор",
            "acceptance_criteria": ["Есть вывод"],
            "restrictions_md": "",
            "materials": [],
            "reviewer_id": str(uuid4()),
            "review_duration_minutes": 30,
            "update_interval_minutes": None,
        },
        "used_project_id": None,
        "project_context_version": None,
        "assigned_at": now,
        "accepted_at": None,
        "started_at": None,
        "last_progress_at": None,
        "ended_at": None,
        "progress_percent": None,
        "progress_md": None,
        "stop_reason": None,
        "current_result_version_id": None,
    }
    row.update(extra)
    return row


class AssignmentDtoTests(unittest.TestCase):
    def test_attempt_dto_uses_contract_fields(self):
        project_id = uuid4()
        row = attempt_row(
            state="paused",
            used_project_id=project_id,
            project_context_version=2,
            accepted_at=datetime(2026, 12, 20, 9, 5, tzinfo=timezone.utc),
            started_at=datetime(2026, 12, 20, 9, 6, tzinfo=timezone.utc),
            last_progress_at=datetime(2026, 12, 20, 9, 7, tzinfo=timezone.utc),
            progress_percent=40,
            progress_md="Черновик",
            stop_reason="Жду источники",
        )
        data = attempt_dto(row)
        self.assertEqual(data["id"], str(row["id"]))
        self.assertEqual(data["task_id"], str(row["task_id"]))
        self.assertEqual(data["agent_id"], str(row["agent_id"]))
        self.assertEqual(data["sequence_no"], 1)
        self.assertEqual(data["state"], "paused")
        self.assertEqual(data["used_project_id"], str(project_id))
        self.assertEqual(data["project_context_version"], 2)
        self.assertEqual(data["stop_reason"], "Жду источники")
        self.assertIsNone(data["ended_at"])
        self.assertEqual(data["terms"]["expected_result_md"], "Обзор")

    def test_assignment_dto_and_terms_only_summary(self):
        now = datetime(2026, 12, 20, 8, 0, tzinfo=timezone.utc)
        assignment_id, task_id, attempt_id = uuid4(), uuid4(), uuid4()
        data = assignment_dto(
            {
                "id": assignment_id,
                "task_id": task_id,
                "terms": {"expected_result_md": "Обзор"},
                "active_attempt_id": attempt_id,
                "created_at": now,
                "updated_at": now,
            }
        )
        self.assertEqual(
            set(data),
            {"id", "task_id", "terms", "active_attempt_id", "created_at", "updated_at"},
        )
        self.assertEqual(data["active_attempt_id"], str(attempt_id))
        summary = terms_only_summary(
            {
                "id": task_id,
                "version": 3,
                "status": "planned",
                "due_date": None,
                "due_at": None,
                "due_timezone": None,
                "title": "Личное дело",
            },
            attempt_id,
        )
        self.assertEqual(set(summary), {"id", "version", "status", "due", "active_attempt_id"})
        self.assertNotIn("title", summary)
        self.assertEqual(summary["active_attempt_id"], str(attempt_id))


class AssignmentValidationTests(unittest.TestCase):
    def invalid(self, fn, *args):
        with self.assertRaises(HTTPException) as error:
            fn(*args)
        self.assertEqual(error.exception.status_code, 422)

    def test_terms_reject_author_and_empty_criteria(self):
        author, reviewer = uuid4(), uuid4()
        terms = parse_terms(
            {
                "expected_result_md": "Обзор источников",
                "acceptance_criteria": ["Есть вывод"],
                "restrictions_md": "Без внешних писем",
            },
            author,
            reviewer,
            15,
        )
        self.assertEqual(terms["author_id"], str(author))
        self.assertEqual(terms["reviewer_id"], str(reviewer))
        self.assertEqual(terms["update_interval_minutes"], 15)
        self.invalid(
            parse_terms,
            {
                "author_id": str(author),
                "expected_result_md": "Обзор",
                "acceptance_criteria": ["Готово"],
            },
            author,
            reviewer,
        )
        self.invalid(
            parse_terms,
            {"expected_result_md": "Обзор", "acceptance_criteria": []},
            author,
            reviewer,
        )

    def test_assign_and_cancel_bodies(self):
        agent = str(uuid4())
        body = validate_assign_body(
            {"expected_version": 1, "agent_id": agent, "terms": {"expected_result_md": "x"}}
        )
        self.assertEqual(body["agent_id"], agent)
        self.invalid(validate_assign_body, {"expected_version": 1})
        self.invalid(
            validate_assign_body,
            {
                "expected_version": 1,
                "agent_id": agent,
                "review_reservation": {
                    "start_at": "2026-12-21T10:00:00Z",
                    "end_at": "2026-12-21T10:30:00Z",
                    "timezone": "UTC",
                    "allow_overlap": False,
                },
            },
        )
        validate_cancel_body({"expected_version": 2, "reason": "Смена исполнителя"})
        self.invalid(validate_cancel_body, {"expected_version": 2})

    def test_transition_args_from_json_and_uuids(self):
        task_id, attempt_id = uuid4(), uuid4()
        args = validate_transition_args(
            "accept_task",
            json.dumps(
                {
                    "task_id": str(task_id),
                    "attempt_id": str(attempt_id),
                    "expected_version": 2,
                    "action": "accept",
                }
            ),
        )
        self.assertEqual(args["action"], "accept")
        self.invalid(
            validate_transition_args,
            "accept_task",
            {
                "task_id": str(task_id),
                "attempt_id": str(attempt_id),
                "expected_version": 2,
                "action": "decline",
            },
        )
        validate_transition_args(
            "report_progress",
            {
                "task_id": task_id,
                "attempt_id": attempt_id,
                "expected_version": 3,
                "action": "update",
                "progress_percent": 100,
                "progress_md": "Почти готово",
            },
        )
        self.invalid(
            validate_transition_args,
            "report_progress",
            {
                "task_id": str(task_id),
                "attempt_id": str(attempt_id),
                "expected_version": 3,
                "action": "pause",
            },
        )
        self.invalid(
            validate_transition_args,
            "report_progress",
            {
                "task_id": str(task_id),
                "attempt_id": str(attempt_id),
                "expected_version": 3,
                "action": "start",
                "progress_percent": 10,
            },
        )
        self.assertEqual(as_object('{"action":"accept"}')["action"], "accept")
