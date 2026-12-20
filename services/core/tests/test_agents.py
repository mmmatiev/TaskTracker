import unittest
from unittest.mock import Mock
from uuid import uuid4

from fastapi import HTTPException

from axis_core.agents import _decode_cursor, _encode_cursor, validate_grants, validate_profile


class AgentValidationTests(unittest.TestCase):
    def test_hours_midnight_and_overlap(self):
        validate_profile(
            {"work_hours": [{"weekday": 1, "start_local": "23:00", "end_local": "24:00"}]}, True
        )
        for start, end in [
            ("9:00", "10:00"),
            ("09:00", "10:00:00"),
            ("24:00", "24:00"),
            ("11:00", "10:00"),
        ]:
            with self.subTest(start=start, end=end), self.assertRaises(HTTPException):
                validate_profile(
                    {"work_hours": [{"weekday": 1, "start_local": start, "end_local": end}]}, True
                )
        with self.assertRaises(HTTPException):
            validate_profile(
                {
                    "work_hours": [
                        {"weekday": 1, "start_local": "08:00", "end_local": "10:00"},
                        {"weekday": 1, "start_local": "09:00", "end_local": "11:00"},
                    ]
                },
                True,
            )

    def test_invalid_permission_type_is_validation_error(self):
        with self.assertRaises(HTTPException) as ex:
            validate_grants(
                Mock(),
                uuid4(),
                [
                    {
                        "permission": [],
                        "effect": "allow",
                        "scope": {"type": "workspace", "id": str(uuid4())},
                    }
                ],
            )
        self.assertEqual(ex.exception.status_code, 422)

    def test_cursor_signature(self):
        payload = {
            "after": str(uuid4()),
            "as_of": "2026-01-01",
            "revision": 2,
            "state": None,
            "workspace": str(uuid4()),
        }
        cursor = _encode_cursor(payload, "secret")
        self.assertEqual(_decode_cursor(cursor, "secret"), payload)
        with self.assertRaises(HTTPException):
            _decode_cursor(cursor, "different")
        with self.assertRaises(HTTPException):
            _decode_cursor("not valid", "secret")


if __name__ == "__main__":
    unittest.main()
