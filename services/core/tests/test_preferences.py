import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException

from axis_core.preferences import (
    INVALIDATE_VIEWS,
    decide_stream,
    decode_change_cursor,
    encode_change_cursor,
    make_change_cursor,
    render_stream,
    validate_settings_body,
)


class SettingsValidationTests(unittest.TestCase):
    def invalid(self, body):
        with self.assertRaises(HTTPException) as error:
            validate_settings_body(body)
        self.assertEqual(error.exception.status_code, 422)

    def test_accepts_timezone_week_start_and_midnight_end(self):
        patch = validate_settings_body(
            {
                "expected_version": 1,
                "patch": {
                    "timezone": "Europe/Moscow",
                    "week_start": 1,
                    "work_hours": [
                        {"weekday": 1, "start_local": "09:00", "end_local": "18:00"},
                        {"weekday": 1, "start_local": "23:00", "end_local": "24:00"},
                    ],
                },
            }
        )
        self.assertEqual(patch["week_start"], 1)

    def test_rejects_unknown_empty_and_null_fields(self):
        self.invalid({"expected_version": 1, "patch": {}})
        self.invalid({"expected_version": 1, "patch": {"agents_suspended": True}})
        self.invalid({"expected_version": 1, "patch": {"timezone": None}})
        self.invalid({"expected_version": 1, "patch": {"week_start": None}})
        self.invalid({"expected_version": 1, "patch": {"work_hours": None}})
        self.invalid({"expected_version": 1, "patch": {"week_start": True}})
        self.invalid({"expected_version": 1, "patch": {"week_start": 0}})
        self.invalid({"expected_version": 1, "patch": {"week_start": 8}})
        self.invalid({"expected_version": True, "patch": {"week_start": 1}, "extra": 1})
        self.invalid({"patch": {"week_start": 1}})

    def test_rejects_invalid_zone_and_overlapping_hours(self):
        self.invalid({"expected_version": 1, "patch": {"timezone": "Not/AZone"}})
        self.invalid(
            {
                "expected_version": 1,
                "patch": {
                    "work_hours": [{"weekday": 1, "start_local": "24:00", "end_local": "24:00"}]
                },
            }
        )
        self.invalid(
            {
                "expected_version": 1,
                "patch": {
                    "work_hours": [
                        {"weekday": 2, "start_local": "08:00", "end_local": "12:00"},
                        {"weekday": 2, "start_local": "11:00", "end_local": "13:00"},
                    ]
                },
            }
        )


class ChangeCursorTests(unittest.TestCase):
    def payload(self, **overrides):
        data = {
            "at": datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc).isoformat(),
            "position": 4,
            "revision": 2,
            "user": str(uuid4()),
            "workspace": str(uuid4()),
        }
        data.update(overrides)
        return data

    def test_round_trip_and_signature(self):
        payload = self.payload()
        cursor = encode_change_cursor(payload, "session-secret")
        self.assertEqual(decode_change_cursor(cursor, "session-secret"), payload)
        self.assertIsNone(decode_change_cursor(cursor, "other-secret"))
        self.assertIsNone(decode_change_cursor("not-a-cursor", "session-secret"))
        self.assertIsNone(decode_change_cursor(cursor[:-2] + "zz", "session-secret"))

    def test_make_cursor_is_opaque(self):
        workspace, user = uuid4(), uuid4()
        cursor = make_change_cursor(workspace, user, 7, 3, "secret")
        decoded = decode_change_cursor(cursor, "secret")
        self.assertEqual(decoded["position"], 7)
        self.assertEqual(decoded["revision"], 3)
        self.assertEqual(decoded["workspace"], str(workspace))
        self.assertNotIn(str(workspace), cursor)


class StreamDecisionTests(unittest.TestCase):
    def setUp(self):
        self.workspace = uuid4()
        self.user = uuid4()
        self.now = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
        self.snapshot = {
            "workspace_id": self.workspace,
            "user_id": self.user,
            "change_position": 10,
            "access_revision": 3,
            "oldest_position": 1,
        }

    def cursor(self, **overrides):
        data = {
            "at": self.now.isoformat(),
            "position": 10,
            "revision": 3,
            "user": str(self.user),
            "workspace": str(self.workspace),
        }
        data.update(overrides)
        return data

    def test_missing_cursor_starts_snapshot_without_invalidate(self):
        self.assertEqual(decide_stream(None, self.snapshot, self.now), "ready")

    def test_later_position_invalidates_and_caught_up_is_idle(self):
        self.assertEqual(decide_stream(self.cursor(position=10), self.snapshot, self.now), "idle")
        self.assertEqual(
            decide_stream(self.cursor(position=8), self.snapshot, self.now), "invalidate"
        )

    def test_reset_on_access_expiry_gap_and_future_position(self):
        self.assertEqual(
            decide_stream(self.cursor(revision=2, position=8), self.snapshot, self.now),
            "reset",
        )
        expired = self.cursor(at=(self.now - timedelta(days=31)).isoformat(), position=8)
        self.assertEqual(decide_stream(expired, self.snapshot, self.now), "reset")
        gapped = dict(self.snapshot, oldest_position=6)
        self.assertEqual(decide_stream(self.cursor(position=3), gapped, self.now), "reset")
        self.assertEqual(decide_stream(self.cursor(position=11), self.snapshot, self.now), "reset")
        purged = dict(self.snapshot, oldest_position=None, change_position=10)
        self.assertEqual(decide_stream(self.cursor(position=4), purged, self.now), "reset")


class StreamRenderTests(unittest.TestCase):
    def test_invalidate_has_views_id_and_heartbeat(self):
        body = render_stream("invalidate", "opaque-id")
        self.assertIn("retry: 15000", body)
        self.assertIn("id: opaque-id", body)
        self.assertIn("event: invalidate", body)
        self.assertIn('"views":["today","tasks","calendar","attention"]', body)
        self.assertIn(": heartbeat", body)
        self.assertEqual(INVALIDATE_VIEWS, ["today", "tasks", "calendar", "attention"])
        self.assertNotIn("title", body)

    def test_ready_sets_resume_id_without_change_event(self):
        body = render_stream("ready", "opaque-id")
        self.assertIn("id: opaque-id", body)
        self.assertNotIn("event: invalidate", body)
        self.assertNotIn("event: reset", body)
        self.assertIn(": heartbeat", body)

    def test_reset_asks_for_a_new_snapshot(self):
        body = render_stream("reset", "opaque-id")
        self.assertIn("event: reset", body)
        self.assertIn("data: {}", body)
        self.assertIn(": heartbeat", body)


if __name__ == "__main__":
    unittest.main()
