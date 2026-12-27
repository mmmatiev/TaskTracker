import unittest
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException

from axis_core.calendar import actor_ready, schedule_mode
from axis_core.calendar_time import (
    apply_calendar_cursor,
    busy_bounds,
    calendar_day_key,
    dated_in_range,
    hide_interval_text,
    paginate_calendar,
    terms_summary,
    validate_schedule_args,
)
from axis_core.policy import allowed

UTC = timezone.utc
OWNER = "00000000-0000-4000-8000-000000000001"
AGENT = "00000000-0000-4000-8000-000000000002"
OTHER = "00000000-0000-4000-8000-000000000003"
WORKSPACE = "00000000-0000-4000-8000-000000000010"


def actor(**fields):
    data = {
        "id": AGENT,
        "workspace_id": WORKSPACE,
        "role": "executor",
        "owner_id": OWNER,
        "agents_suspended": False,
        "state": "active",
    }
    data.update(fields)
    return data


class LaneHelperTests(unittest.TestCase):
    def test_busy_projection_keeps_only_bounds(self):
        busy = busy_bounds(
            [
                {
                    "start_at": "2026-12-21T10:00:00+00:00",
                    "end_at": "2026-12-21T11:00:00+00:00",
                    "title": "Личная встреча",
                    "id": str(uuid4()),
                }
            ]
        )
        self.assertEqual(
            busy,
            [{"start_at": "2026-12-21T10:00:00+00:00", "end_at": "2026-12-21T11:00:00+00:00"}],
        )
        self.assertNotIn("title", busy[0])
        self.assertNotIn("id", busy[0])

    def test_terms_summary_omits_title_and_keeps_assignment_fields(self):
        reduced = terms_summary(
            {
                "id": "task",
                "title": "Секретное название",
                "version": 3,
                "status": "planned",
                "due": {"kind": "date", "date": "2026-12-21", "timezone": "UTC"},
                "active_attempt_id": "attempt",
                "priority": "P1",
            }
        )
        self.assertEqual(
            set(reduced),
            {"id", "version", "status", "due", "active_attempt_id"},
        )
        self.assertNotIn("title", reduced)

    def test_hidden_interval_drops_title_and_description(self):
        hidden = hide_interval_text(
            {"id": "i1", "title": "Обзор", "description_md": "текст", "start_at": "x"}
        )
        self.assertIsNone(hidden["title"])
        self.assertIsNone(hidden["description_md"])
        self.assertEqual(hidden["id"], "i1")

    def test_dated_tasks_match_plan_or_due_without_interval(self):
        start = datetime(2026, 12, 21, tzinfo=UTC)
        end = start + timedelta(days=1)
        dates = [date(2026, 12, 21)]
        self.assertTrue(dated_in_range({"plan_date": "2026-12-21"}, dates, start, end))
        self.assertTrue(
            dated_in_range(
                {"plan_date": None, "due": {"kind": "date", "date": "2026-12-21"}},
                dates,
                start,
                end,
            )
        )
        self.assertTrue(
            dated_in_range(
                {
                    "plan_date": None,
                    "due": {"kind": "datetime", "at": "2026-12-21T18:00:00+00:00"},
                },
                dates,
                start,
                end,
            )
        )
        self.assertFalse(
            dated_in_range(
                {"plan_date": None, "due": {"kind": "date", "date": "2026-12-22"}},
                dates,
                start,
                end,
            )
        )

    def test_due_only_day_tasks_page_after_intervals(self):
        intervals = [{"id": "i1", "start_at": "2026-12-21T10:00:00+00:00"}]
        tasks = [
            {
                "id": "t-due",
                "plan_date": None,
                "due": {"kind": "date", "date": "2026-12-21", "timezone": "UTC"},
            }
        ]
        self.assertEqual(calendar_day_key(tasks[0]), "2026-12-21")
        page_i, page_t, truncated, position = paginate_calendar(intervals, tasks, 1, budget=10**9)
        self.assertEqual([item["id"] for item in page_i], ["i1"])
        self.assertEqual(page_t, [])
        self.assertTrue(truncated)
        rest_i, rest_t = apply_calendar_cursor(intervals, tasks, position)
        page_i, page_t, truncated, position = paginate_calendar(rest_i, rest_t, 1, budget=10**9)
        self.assertEqual(page_i, [])
        self.assertEqual([item["id"] for item in page_t], ["t-due"])
        self.assertFalse(truncated)

    def test_schedule_args_follow_mcp_contract(self):
        spec = validate_schedule_args(
            "get_schedule",
            {
                "participant_id": AGENT,
                "from_at": "2026-12-21T00:00:00+00:00",
                "until_at": "2026-12-22T00:00:00+00:00",
                "content_cursor": "part",
            },
        )
        self.assertEqual(spec["limit"], 20)
        self.assertEqual(str(spec["participant_id"]), AGENT)
        free = validate_schedule_args(
            "find_free_time",
            {
                "participant_id": OWNER,
                "from_at": "2026-12-21T00:00:00+00:00",
                "until_at": "2026-12-22T00:00:00+00:00",
                "duration_minutes": 30,
                "limit": 5,
            },
        )
        self.assertEqual(free["duration"], 30)
        for operation, payload in (
            ("get_schedule", {"participant_id": AGENT}),
            (
                "find_free_time",
                {
                    "participant_id": AGENT,
                    "from_at": "2026-12-21T00:00:00+00:00",
                    "until_at": "2026-12-22T00:00:00+00:00",
                },
            ),
            (
                "get_schedule",
                {
                    "participant_id": AGENT,
                    "from_at": "2026-12-21T00:00:00+00:00",
                    "until_at": "2026-12-22T00:00:00+00:00",
                    "title": "leak",
                },
            ),
        ):
            with self.subTest(operation=operation), self.assertRaises(HTTPException) as error:
                validate_schedule_args(operation, payload)
            self.assertEqual(error.exception.status_code, 422)


class LaneAccessTests(unittest.TestCase):
    def test_suspended_agent_cannot_read_schedule(self):
        with self.assertRaises(HTTPException) as error:
            actor_ready(actor(agents_suspended=True))
        self.assertEqual(error.exception.status_code, 403)
        actor_ready(actor())

    def test_read_busy_grant_is_participant_scoped_and_deny_wins(self):
        grants = [
            {
                "permission": "read_busy",
                "effect": "allow",
                "scope": {"type": "participant", "id": OWNER},
            }
        ]
        self.assertTrue(
            allowed(
                grants,
                "read_busy",
                workspace_id=WORKSPACE,
                participant_id=OWNER,
                role="executor",
            )
        )
        self.assertFalse(
            allowed(
                grants,
                "read_busy",
                workspace_id=WORKSPACE,
                participant_id=OTHER,
                role="executor",
            )
        )
        denied = grants + [
            {
                "permission": "read_busy",
                "effect": "deny",
                "scope": {"type": "participant", "id": OWNER},
            }
        ]
        self.assertFalse(
            allowed(
                denied,
                "read_busy",
                workspace_id=WORKSPACE,
                participant_id=OWNER,
                role="executor",
            )
        )

    def test_other_participant_without_busy_is_hidden(self):
        class Conn:
            def execute(self, *_args, **_kwargs):
                return self

            def fetchall(self):
                return []

        with self.assertRaises(HTTPException) as error:
            schedule_mode(Conn(), actor(), OTHER)
        self.assertEqual(error.exception.status_code, 404)
        self.assertEqual(schedule_mode(Conn(), actor(), AGENT), "details")
        self.assertEqual(schedule_mode(Conn(), actor(role="owner", id=OWNER), OTHER), "details")

        class BusyConn:
            def execute(self, *_args, **_kwargs):
                return self

            def fetchall(self):
                return [
                    {
                        "permission": "read_busy",
                        "effect": "allow",
                        "scope_kind": "participant",
                        "workspace_id": WORKSPACE,
                        "project_id": None,
                        "task_id": None,
                        "participant_id": OWNER,
                    }
                ]

        self.assertEqual(schedule_mode(BusyConn(), actor(), OWNER), "busy")
