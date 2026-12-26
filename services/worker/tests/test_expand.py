import unittest
import uuid

from axis_worker.consumer import retry_key
from axis_worker.expand import expand_dates
from axis_worker.messages import expanded_message, validate_job


JOB = {
    "type": "series.expand",
    "schema_version": 1,
    "event_id": "d32026e0-0bec-43ba-983c-4be869aecda0",
    "occurred_at": "2026-12-19T06:30:00Z",
    "correlation_id": "28af82aa-da46-4b03-bbab-dfba5840eff8",
    "causation_id": "10184392-e343-491f-af6f-c6a3962bf35c",
    "payload": {
        "series_id": "333e2d4b-69a5-4046-8c83-bffad8981d06",
        "series_version": 3,
        "from_date": "2026-12-21",
        "until_date": "2026-12-28",
        "frequency": "weekly",
        "weekdays": [1, 3, 5],
        "timezone": "Europe/Moscow",
        "start_date": "2026-12-14",
        "end_date": None,
        "skip_dates": ["2026-12-23"],
    },
}


class ExpandTests(unittest.TestCase):
    def test_requires_valid_occurrence_with_offset(self):
        for stamp in ("Z", "2026-02-30T00:00:00Z", "2026-12-19T12:00:00+02:61", "2026-12-19"):
            with self.assertRaises(ValueError):
                validate_job(dict(JOB, occurred_at=stamp))
        validate_job(dict(JOB, occurred_at="2026-12-19T12:00:00.001+03:00"))

    def test_rejects_non_integer_schema_and_skips_outside_window(self):
        for version in (True, 1.0, "1"):
            with self.assertRaises(ValueError):
                validate_job(dict(JOB, schema_version=version))
        for day in ("2026-12-20", "2026-12-28", []):
            with self.assertRaises(ValueError):
                validate_job(dict(JOB, payload=dict(JOB["payload"], skip_dates=[day])))
        validate_job(dict(JOB, payload=dict(JOB["payload"], skip_dates=["2026-12-21"])))

    def test_published_week_keeps_monday_and_friday(self):
        dates = expand_dates(
            "weekly",
            "2026-12-14",
            None,
            "2026-12-21",
            "2026-12-28",
            [1, 3, 5],
            None,
            ["2026-12-23"],
        )
        self.assertEqual([day.isoformat() for day in dates], ["2026-12-21", "2026-12-25"])

    def test_february_without_the_31st_is_empty(self):
        self.assertEqual(
            expand_dates("monthly", "2026-01-01", None, "2026-02-01", "2026-03-01", None, 31),
            [],
        )

    def test_result_reuses_the_job_identity(self):
        validate_job(JOB)
        first = expanded_message(JOB)
        second = expanded_message(JOB)
        self.assertEqual(first["payload"]["dates"], ["2026-12-21", "2026-12-25"])
        self.assertEqual(first["causation_id"], JOB["event_id"])
        self.assertEqual(first["correlation_id"], JOB["correlation_id"])
        self.assertEqual(first["event_id"], second["event_id"])
        self.assertEqual(
            first["event_id"], str(uuid.uuid5(uuid.UUID(JOB["event_id"]), "series.expanded"))
        )
        self.assertNotIn("weekdays", first["payload"])

    def test_rejects_extra_and_inapplicable_fields(self):
        extra = dict(JOB, payload=dict(JOB["payload"], note="x"))
        with self.assertRaises(ValueError):
            validate_job(extra)
        daily = dict(
            JOB,
            payload={key: value for key, value in JOB["payload"].items() if key != "weekdays"}
            | {"frequency": "daily"},
        )
        validate_job(daily)
        with self.assertRaises(ValueError):
            validate_job(dict(JOB, payload=dict(daily["payload"], weekdays=[1])))

    def test_retry_slots(self):
        self.assertEqual(retry_key(1), "jobs.15")
        self.assertEqual(retry_key(2), "jobs.60")
        self.assertEqual(retry_key(3), "jobs.300")
        self.assertEqual(retry_key(4), "jobs.dlq")


if __name__ == "__main__":
    unittest.main()
