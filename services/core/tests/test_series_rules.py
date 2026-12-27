import unittest
from datetime import date

from fastapi import HTTPException

from axis_core.series import _merge_template
from axis_core.series_apply import MAX_RESULT_RECOVERIES, inbox_complete, next_recovery
from axis_core.series_queue import RETRY_SLOTS, backoff_seconds, retry_key
from axis_core.series_rules import (
    emits_section,
    expand_dates,
    first_date,
    job_payload,
    materialized_until,
    normalize_rule,
    pristine_instance,
    revision_for,
    split_windows,
)


WEEKLY = {
    "frequency": "weekly",
    "weekdays": [1, 3, 5],
    "month_day": None,
    "start_date": "2026-12-14",
    "end_date": None,
    "timezone": "Europe/Moscow",
}


class SeriesRuleTests(unittest.TestCase):
    def test_section_patch_uses_existing_project(self):
        template = {"title": "Plan", "priority": 2, "project_id": "project"}
        merged = _merge_template(template, {"section_id": "section"}, None)
        self.assertEqual((merged["project_id"], merged["section_id"]), ("project", "section"))
        moved = _merge_template(merged, {"project_id": "other"}, None)
        self.assertIsNone(moved["section_id"])
        personal = _merge_template(merged, {"project_id": None}, None)
        self.assertIsNone(personal["section_id"])
        with self.assertRaises(HTTPException) as error:
            _merge_template(personal, {"section_id": "section"}, None)
        self.assertEqual(error.exception.status_code, 422)

    def test_weekly_example_skips_wednesday(self):
        rule = normalize_rule(WEEKLY)
        dates = expand_dates(
            rule["frequency"],
            rule["start_date"],
            rule["end_date"],
            "2026-12-21",
            "2026-12-28",
            rule["weekdays"],
            rule["month_day"],
            ["2026-12-23"],
        )
        self.assertEqual([day.isoformat() for day in dates], ["2026-12-21", "2026-12-25"])

    def test_monthly_skips_a_short_month(self):
        january = expand_dates("monthly", "2026-01-01", None, "2026-01-01", "2026-02-01", None, 31)
        february = expand_dates("monthly", "2026-01-01", None, "2026-02-01", "2026-03-01", None, 31)
        march = expand_dates("monthly", "2026-01-01", None, "2026-03-01", "2026-04-01", None, 31)
        self.assertEqual(january, [date(2026, 1, 31)])
        self.assertEqual(february, [])
        self.assertEqual(march, [date(2026, 3, 31)])

    def test_window_limits_and_empty_rule(self):
        with self.assertRaises(ValueError):
            expand_dates("daily", "2026-01-01", None, "2026-01-01", "2026-02-02")
        rule = normalize_rule(
            {
                "frequency": "weekly",
                "weekdays": [1],
                "month_day": None,
                "start_date": "2026-12-18",
                "end_date": "2026-12-18",
                "timezone": "Europe/Moscow",
            }
        )
        self.assertIsNone(first_date(rule))
        self.assertEqual(first_date(normalize_rule(WEEKLY)), date(2026, 12, 14))

    def test_rule_shape(self):
        with self.assertRaises(ValueError):
            normalize_rule(dict(WEEKLY, agent="x"))
        with self.assertRaises(ValueError):
            normalize_rule(dict(WEEKLY, weekdays=[1, 1]))
        with self.assertRaises(ValueError):
            normalize_rule(dict(WEEKLY, frequency="daily", weekdays=[1]))
        with self.assertRaises(ValueError):
            normalize_rule(dict(WEEKLY, frequency="monthly", month_day=32, weekdays=None))
        with self.assertRaises(ValueError):
            normalize_rule(dict(WEEKLY, timezone="Not/AZone"))
        weekly = normalize_rule(WEEKLY)
        daily = normalize_rule({"frequency": "daily"}, weekly)
        self.assertIsNone(daily["weekdays"])
        self.assertIsNone(daily["month_day"])
        self.assertEqual(daily["timezone"], "Europe/Moscow")

    def test_revision_boundary_and_stop(self):
        revisions = [
            {"version": 1, "effective_from": date(2026, 12, 1)},
            {"version": 2, "effective_from": date(2026, 12, 21)},
        ]
        self.assertEqual(revision_for(revisions, date(2026, 12, 20), None)["version"], 1)
        self.assertEqual(revision_for(revisions, date(2026, 12, 21), None)["version"], 2)
        self.assertIsNone(revision_for(revisions, date(2026, 12, 21), date(2026, 12, 21)))
        self.assertEqual(
            split_windows(revisions, None, date(2026, 12, 14), date(2026, 12, 28)),
            [
                (1, date(2026, 12, 14), date(2026, 12, 21)),
                (2, date(2026, 12, 21), date(2026, 12, 28)),
            ],
        )
        self.assertEqual(
            split_windows(revisions, date(2026, 12, 21), date(2026, 12, 14), date(2026, 12, 28)),
            [(1, date(2026, 12, 14), date(2026, 12, 21))],
        )
        self.assertEqual(
            split_windows(revisions[:1], None, date(2026, 12, 1), date(2027, 1, 15)),
            [
                (1, date(2026, 12, 1), date(2027, 1, 1)),
                (1, date(2027, 1, 1), date(2027, 1, 15)),
            ],
        )

    def test_materialized_until_stops_at_a_gap(self):
        self.assertEqual(
            materialized_until(
                date(2026, 12, 1),
                None,
                [(date(2026, 12, 1), date(2026, 12, 10)), (date(2026, 12, 12), date(2026, 12, 20))],
            ),
            date(2026, 12, 10),
        )

    def test_section_still_receives_a_future_monday(self):
        revision = {
            "version": 1,
            "effective_from": date(2026, 12, 1),
            "frequency": "weekly",
            "weekdays": [1],
            "month_day": None,
            "start_date": date(2026, 12, 1),
            "end_date": None,
            "skip_dates": [],
            "template": {"section_id": "abc"},
        }
        self.assertTrue(emits_section([revision], None, "abc", date(2026, 12, 21), 7))
        self.assertFalse(
            emits_section([revision], date(2026, 12, 21), "abc", date(2026, 12, 21), 7)
        )
        self.assertFalse(emits_section([revision], None, "other", date(2026, 12, 21), 14))

    def test_job_omits_fields_that_do_not_apply(self):
        rule = normalize_rule(WEEKLY)
        payload = job_payload(
            "333e2d4b-69a5-4046-8c83-bffad8981d06",
            3,
            rule,
            date(2026, 12, 21),
            date(2026, 12, 28),
            [date(2026, 12, 23)],
        )
        self.assertEqual(payload["weekdays"], [1, 3, 5])
        self.assertNotIn("month_day", payload)
        self.assertEqual(payload["skip_dates"], ["2026-12-23"])
        self.assertIsNone(payload["end_date"])
        daily = job_payload(
            "333e2d4b-69a5-4046-8c83-bffad8981d06",
            1,
            normalize_rule({"frequency": "daily"}, rule),
            date(2026, 12, 21),
            date(2026, 12, 22),
            [],
        )
        self.assertNotIn("weekdays", daily)
        self.assertNotIn("month_day", daily)

    def test_checklist_is_not_part_of_the_instance_identity(self):
        occurrence = {
            "override": False,
            "state": "generated",
            "occurrence_date": date(2026, 12, 21),
        }
        template = {
            "title": "Обзор",
            "description_md": None,
            "priority": 3,
            "project_id": None,
            "section_id": None,
            "links": [],
        }
        task = {
            "title": "Обзор",
            "description_md": None,
            "priority": 3,
            "project_id": None,
            "section_id": None,
            "status": "planned",
            "plan_date": date(2026, 12, 21),
            "archived_at": None,
            "deleted_at": None,
            "checklist": [{"text": "Пункт", "checked": True}],
        }
        self.assertTrue(pristine_instance(task, occurrence, template, []))
        self.assertTrue(pristine_instance(dict(task, checklist=[]), occurrence, template, []))
        self.assertFalse(pristine_instance(dict(task, title="Другое"), occurrence, template, []))
        self.assertFalse(pristine_instance(task, dict(occurrence, override=True), template, []))
        self.assertFalse(
            pristine_instance(dict(task, plan_date=date(2026, 12, 22)), occurrence, template, [])
        )
        self.assertFalse(pristine_instance(task, occurrence, template, [], True))

    def test_retry_schedule(self):
        self.assertEqual(retry_key("jobs", 1), "jobs.15")
        self.assertEqual(retry_key("results", 2), "results.60")
        self.assertEqual(retry_key("jobs", 3), "jobs.300")
        self.assertEqual(retry_key("results", 4), "results.dlq")
        self.assertEqual(retry_key("results", len(RETRY_SLOTS) + 1), "results.dlq")
        for attempt in range(1, 6):
            self.assertGreater(backoff_seconds(attempt), 0)

    def test_rejected_inbox_can_retry_and_recoveries_are_bounded(self):
        self.assertFalse(inbox_complete("rejected"))
        self.assertTrue(inbox_complete("applied"))
        self.assertTrue(inbox_complete("obsolete"))
        self.assertEqual(next_recovery(None), (1, False))
        self.assertEqual(next_recovery("LOST:1"), (2, False))
        self.assertEqual(next_recovery("LOST:" + str(MAX_RESULT_RECOVERIES)), (4, True))
        self.assertEqual(
            split_windows(
                [{"version": 1, "effective_from": date(2026, 12, 1)}],
                date(2026, 12, 21),
                date(2026, 12, 14),
                date(2026, 12, 28),
            ),
            [(1, date(2026, 12, 14), date(2026, 12, 21))],
        )


if __name__ == "__main__":
    unittest.main()


class ResultContractTest(unittest.TestCase):
    def test_closed_result_including_empty_dates(self):
        from datetime import datetime, timezone
        from uuid import uuid4
        from axis_core.series_rules import envelope, validate_result

        payload = dict(
            series_id=str(uuid4()),
            series_version=1,
            from_date="2027-01-01",
            until_date="2027-01-03",
            dates=[],
        )
        result = envelope(
            "series.expanded", uuid4(), uuid4(), uuid4(), payload, datetime.now(timezone.utc)
        )
        validate_result(result)
        for bad in (
            dict(result, schema_version=True),
            dict(result, extra=1),
            dict(result, occurred_at="bad"),
            dict(result, correlation_id="bad"),
            dict(result, payload=dict(payload, dates=["2027-01-03"])),
            dict(result, payload={k: v for k, v in payload.items() if k != "dates"}),
        ):
            with self.assertRaises(ValueError):
                validate_result(bad)
