import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import uuid4

from fastapi import HTTPException

from axis_core import attention, decisions, reservations, today
from axis_core.calendar_time import _unsign


class ReviewTests(unittest.TestCase):
    def test_calendar_date_expires_at_next_local_midnight(self):
        due = dict(kind="date", date="2026-03-29", timezone="Europe/Berlin")
        self.assertEqual(attention.deadline(due), datetime(2026, 3, 29, 22, tzinfo=timezone.utc))
        self.assertEqual(attention.deadline(None), attention.NEVER)

    def test_multiple_questions_only_add_one_problem_per_reason(self):
        now = datetime(2026, 3, 29, 12, tzinfo=timezone.utc)
        common = dict(
            id=uuid4(),
            attempt_id=uuid4(),
            agent_id=uuid4(),
            version=2,
            project_id=None,
            title="Task",
            display_name="Executor",
            due_date=None,
            due_at=now,
            kind="question",
            created_at=now,
            due=None,
            preview="Question",
            state="working",
            minutes="30",
            last_progress_at=now - timedelta(minutes=30),
            ended_at=None,
            account="active",
        )
        questions = [dict(common, decision_id=uuid4(), blocking=b) for b in (False, True)]
        conn = Mock()
        actor = dict(id=uuid4(), workspace_id=uuid4())
        conn.execute.return_value.fetchall.return_value = questions
        queue = attention.items(conn, actor, now)
        self.assertEqual(queue[0]["decision_id"], str(questions[1]["decision_id"]))
        self.assertCountEqual(
            [row["reason_code"] for row in queue], ["question", "question", "stale", "overdue"]
        )
        conn.execute.return_value.fetchall.return_value = [
            dict(questions[0], state="review", kind="review")
        ]
        self.assertEqual([row["kind"] for row in attention.items(conn, actor, now)], ["result"])

    def test_page_token_cannot_cross_participants_or_resume_after_removed_row(self):
        ctx = dict(filters={"date": "2026-01-01"}, secret="test", as_of="2026-01-01T00:00:00Z")
        rows = [dict(subject_id=str(uuid4())) for _ in range(2)]
        first = today.pack(rows, 1, ctx, "attention", "owner")
        token = _unsign(first["next_cursor"], ctx["secret"], 4096)
        next_page = today.pack(rows, 1, ctx, "attention", "owner", payload=token)
        self.assertEqual(next_page["items"], rows[1:])
        self.assertIsNone(next_page["next_cursor"])
        for participant, current in [("agent", rows), ("owner", rows[1:])]:
            with self.assertRaises(HTTPException) as exc:
                today.pack(current, 1, ctx, "attention", participant, payload=token)
            self.assertEqual(exc.exception.status_code, 410)
            self.assertEqual(exc.exception.detail["code"], "RESET_REQUIRED")

    def test_binding_requires_both_versions_and_explicit_replacement(self):
        body = dict(attempt_id=str(uuid4()), expected_interval_version=2, expected_version=5)
        self.assertFalse(reservations.validate_bind(body)["result_set"])
        self.assertTrue(
            reservations.validate_bind(dict(body, result_version_id=None))["result_set"]
        )
        for key in ("expected_version", "expected_interval_version"):
            with self.assertRaises(HTTPException) as exc:
                reservations.validate_bind(dict(body, **{key: True}))
            self.assertEqual(exc.exception.status_code, 422)

    def test_decision_projection_keeps_result_but_hides_internal_keys(self):
        row = dict(workspace_id=uuid4(), interval_id=uuid4(), result_version_id=uuid4())
        self.assertEqual(
            decisions.decision_dto(row), {"result_version_id": str(row["result_version_id"])}
        )
