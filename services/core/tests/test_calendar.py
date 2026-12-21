import unittest
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from axis_core.calendar_time import (
    TOKEN_TTL,
    apply_calendar_cursor,
    covered_dates,
    decode_cursor,
    encode_cursor,
    free_slots,
    fresh_conflict_token,
    json_size,
    local_window,
    make_conflict_token,
    merge_ranges,
    overlaps,
    page_whole,
    paginate_calendar,
    parse_moment,
    placement_warnings,
    token_matches,
    validate_create_body,
    wall_to_instants,
    work_windows,
)

UTC = timezone.utc
BERLIN = ZoneInfo("Europe/Berlin")
MOSCOW = ZoneInfo("Europe/Moscow")


def at(day, hour, minute=0, zone=UTC):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)


class ZoneTests(unittest.TestCase):
    def test_offset_must_match_zone_including_dst(self):
        summer = parse_moment("2026-06-01T12:00:00+03:00", "Europe/Moscow")
        self.assertEqual(summer.utcoffset(), timedelta(hours=3))
        with self.assertRaises(HTTPException) as mismatch:
            parse_moment("2026-06-01T12:00:00Z", "Europe/Moscow")
        self.assertEqual(mismatch.exception.status_code, 422)

        spring = date(2026, 3, 29)
        with self.assertRaises(HTTPException):
            parse_moment("2026-03-29T02:30:00+01:00", "Europe/Berlin")
        kept = parse_moment("2026-03-29T03:30:00+02:00", "Europe/Berlin")
        self.assertEqual(kept.astimezone(UTC).hour, 1)

        first = parse_moment("2026-10-25T02:30:00+02:00", "Europe/Berlin")
        second = parse_moment("2026-10-25T02:30:00+01:00", "Europe/Berlin")
        self.assertEqual(second - first, timedelta(hours=1))
        with self.assertRaises(HTTPException):
            parse_moment("2026-10-25T02:30:00+00:00", "Europe/Berlin")
        self.assertEqual(spring.isoweekday(), 7)

    def test_local_dates_do_not_follow_utc(self):
        start = datetime(2026, 12, 21, 21, tzinfo=UTC)
        end = datetime(2026, 12, 22, 21, tzinfo=UTC)
        self.assertEqual(
            [day.isoformat() for day in covered_dates(start, end, MOSCOW)],
            ["2026-12-22"],
        )
        earlier = datetime(2026, 12, 21, 20, tzinfo=UTC)
        self.assertEqual(
            [day.isoformat() for day in covered_dates(earlier, end, MOSCOW)],
            ["2026-12-21", "2026-12-22"],
        )

    def test_work_windows_skip_dst_gaps_and_keep_repeated_hours(self):
        spring = local_window(date(2026, 3, 29), 60, 240, BERLIN)
        self.assertEqual(spring[1] - spring[0], timedelta(hours=2))
        self.assertIsNone(local_window(date(2026, 3, 29), 120, 180, BERLIN))
        gap_end = local_window(date(2026, 3, 29), 90, 150, BERLIN)
        self.assertEqual(gap_end[1] - gap_end[0], timedelta(minutes=30))

        fallback = local_window(date(2026, 10, 25), 60, 240, BERLIN)
        self.assertEqual(fallback[1] - fallback[0], timedelta(hours=4))
        repeated = local_window(date(2026, 10, 25), 135, 165, BERLIN)
        self.assertEqual(repeated[1] - repeated[0], timedelta(minutes=30))
        self.assertEqual(len(wall_to_instants(date(2026, 10, 25), 150, BERLIN)), 2)
        self.assertEqual(wall_to_instants(date(2026, 3, 29), 150, BERLIN), [])


class ScheduleTests(unittest.TestCase):
    def test_overlap_is_half_open_and_busy_merges_touching_edges(self):
        start = at(date(2026, 12, 21), 10)
        self.assertFalse(
            overlaps(
                start,
                at(date(2026, 12, 21), 11),
                at(date(2026, 12, 21), 11),
                at(date(2026, 12, 21), 12),
            )
        )
        self.assertTrue(
            overlaps(
                start,
                at(date(2026, 12, 21), 11),
                at(date(2026, 12, 21), 10, 30),
                at(date(2026, 12, 21), 12),
            )
        )
        merged = merge_ranges(
            [
                (at(date(2026, 12, 21), 10), at(date(2026, 12, 21), 11)),
                (at(date(2026, 12, 21), 11), at(date(2026, 12, 21), 12)),
                (at(date(2026, 12, 21), 13), at(date(2026, 12, 21), 14)),
            ]
        )
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0][1], at(date(2026, 12, 21), 12))

    def test_free_slots_subtract_each_owner_interval_once(self):
        day = date(2026, 12, 21)
        windows = work_windows(
            [day],
            [{"weekday": 1, "start_local": "09:00", "end_local": "18:00"}],
            UTC,
        )
        block = (at(day, 14), at(day, 15))
        review = (at(day, 12, 30), at(day, 13))
        self.assertEqual(
            free_slots(windows, [block], 30),
            [(at(day, 9), at(day, 14)), (at(day, 15), at(day, 18))],
        )
        self.assertEqual(free_slots(windows, [block], 300), [(at(day, 9), at(day, 14))])
        self.assertEqual(free_slots(windows, [block], 330), [])
        free = free_slots(windows, [review], 1)
        owned = sum((end - start for start, end in free), timedelta())
        self.assertEqual(owned, timedelta(hours=8, minutes=30))

    def test_due_warning_uses_the_end_of_the_local_day(self):
        task = {"due_date": date(2026, 12, 21), "due_timezone": "UTC"}
        self.assertEqual(placement_warnings(task, at(date(2026, 12, 21), 23)), [])
        self.assertEqual(
            placement_warnings(task, at(date(2026, 12, 22), 0)),
            [{"code": "after_due"}],
        )


class ConflictTokenTests(unittest.TestCase):
    def test_token_is_bound_to_the_range_and_conflict_versions(self):
        now = datetime(2026, 12, 21, 9, tzinfo=UTC)
        start, end = now, now + timedelta(hours=1)
        conflicts = [{"id": "a", "version": 3}, {"id": "b", "version": 1}]
        token = make_conflict_token(
            "secret", "person", start, end, None, list(reversed(conflicts)), now
        )
        self.assertTrue(token_matches(token, "secret", "person", start, end, None, conflicts, now))
        self.assertTrue(
            token_matches(
                token,
                "secret",
                "person",
                start,
                end,
                None,
                conflicts,
                now + timedelta(seconds=TOKEN_TTL - 1),
            )
        )
        self.assertFalse(
            token_matches(
                token,
                "secret",
                "person",
                start,
                end,
                None,
                conflicts,
                now + timedelta(seconds=TOKEN_TTL),
            )
        )
        changed = [{"id": "a", "version": 4}, {"id": "b", "version": 1}]
        self.assertFalse(token_matches(token, "secret", "person", start, end, None, changed, now))
        self.assertFalse(
            token_matches(
                token, "secret", "person", start, end + timedelta(minutes=5), None, conflicts, now
            )
        )
        self.assertFalse(
            token_matches(token, "secret", "person", start, end, "interval", conflicts, now)
        )
        self.assertIsNone(
            fresh_conflict_token("secret", "person", start, end, None, conflicts, True, token, now)
        )
        self.assertIsNotNone(
            fresh_conflict_token("secret", "person", start, end, None, conflicts, False, token, now)
        )
        self.assertIsNone(
            fresh_conflict_token("secret", "person", start, end, None, [], True, None, now)
        )


class PageTests(unittest.TestCase):
    def test_intervals_precede_day_tasks_and_ranges_stay_whole(self):
        intervals = [
            {"id": f"{index:02}", "start_at": f"2026-12-21T{index:02}:00:00+00:00"}
            for index in range(3)
        ]
        tasks = [
            {"id": "t1", "plan_date": "2026-12-21"},
            {"id": "t2", "plan_date": "2026-12-22"},
        ]
        page_i, page_t, truncated, position = paginate_calendar(intervals, tasks, 2, budget=10**9)
        self.assertEqual([item["id"] for item in page_i], ["00", "01"])
        self.assertEqual(page_t, [])
        self.assertTrue(truncated)
        self.assertEqual(position["kind"], "interval")
        rest_i, rest_t = apply_calendar_cursor(intervals, tasks, position)
        page_i, page_t, truncated, position = paginate_calendar(rest_i, rest_t, 2, budget=10**9)
        self.assertEqual([item["id"] for item in page_i], ["02"])
        self.assertEqual([item["id"] for item in page_t], ["t1"])
        self.assertEqual(position["kind"], "day_task")
        rest_i, rest_t = apply_calendar_cursor(intervals, tasks, position)
        self.assertEqual(rest_i, [])
        self.assertEqual([item["id"] for item in rest_t], ["t2"])

        huge = {"id": "a", "blob": "x" * 500}
        small = {"id": "b", "blob": "y"}
        chosen, more = page_whole([huge, small], 10, 100, json_size)
        self.assertEqual([item["id"] for item in chosen], ["a"])
        self.assertTrue(more)
        chosen, more = page_whole([small], 10, 100, json_size)
        self.assertEqual(chosen[0]["id"], "b")
        self.assertFalse(more)

    def test_cursor_rejects_a_different_filter(self):
        payload = {
            "actor": "user",
            "as_of": "2026-12-21T09:00:00+00:00",
            "duration": 0,
            "from_at": "2026-12-21T00:00:00+00:00",
            "hours": "abc",
            "kind": "interval",
            "last_end": "",
            "last_id": "00",
            "last_start": "2026-12-21T01:00:00+00:00",
            "participant_id": "person",
            "revision": 1,
            "timezone": "UTC",
            "until_at": "2026-12-22T00:00:00+00:00",
            "view": "calendar",
            "workspace": "workspace",
        }
        token = encode_cursor(payload, "secret")
        self.assertEqual(decode_cursor(token, "secret")["kind"], "interval")
        with self.assertRaises(HTTPException) as stale:
            decode_cursor(token + "x", "secret")
        self.assertEqual(stale.exception.status_code, 410)
        self.assertEqual(stale.exception.detail, {"code": "RESET_REQUIRED", "details": {}})


class BodyTests(unittest.TestCase):
    def test_create_accepts_event_and_rejects_review_or_bad_overlap(self):
        body = validate_create_body(
            {
                "participant_id": "00000000-0000-4000-8000-000000000001",
                "kind": "event",
                "title": "Встреча",
                "start_at": "2026-12-21T10:00:00+00:00",
                "end_at": "2026-12-21T11:00:00+00:00",
                "timezone": "UTC",
            }
        )
        self.assertEqual(body["title"], "Встреча")
        self.assertIsNone(body["task_id"])
        for extra in (
            {"kind": "review"},
            {"title": ""},
            {"start_at": "2026-12-21T10:00:00"},
            {"conflict_token": "token"},
            {"task_id": "00000000-0000-4000-8000-000000000002"},
            {"attempt_id": "00000000-0000-4000-8000-000000000003"},
            {"unknown": True},
        ):
            payload = {
                "participant_id": "00000000-0000-4000-8000-000000000001",
                "kind": "event",
                "title": "Встреча",
                "start_at": "2026-12-21T10:00:00+00:00",
                "end_at": "2026-12-21T11:00:00+00:00",
                "timezone": "UTC",
            }
            payload.update(extra)
            with self.subTest(extra=extra), self.assertRaises(HTTPException) as error:
                validate_create_body(payload)
            self.assertEqual(error.exception.status_code, 422)

        plan = validate_create_body(
            {
                "participant_id": "00000000-0000-4000-8000-000000000001",
                "kind": "task_plan",
                "task_id": "00000000-0000-4000-8000-000000000002",
                "expected_version": 4,
                "start_at": "2026-12-21T10:00:00+00:00",
                "end_at": "2026-12-21T11:00:00+00:00",
                "timezone": "UTC",
            }
        )
        self.assertEqual(plan["expected_version"], 4)
        self.assertIsNone(plan["title"])
